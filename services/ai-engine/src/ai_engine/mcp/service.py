"""MCP servers per organization: connect, list tools, call them, and offer them to the agent.

Security model:
- remote servers are reached only through the provider URL guard (checked on every request, no redirects);
- local (stdio) servers are only those the operator configured in RAGZ_MCP_STDIO_SERVERS: a tenant picks a
  key, never a command;
- every tool needs a human approval in the agent (side_effects=True) until an administrator marks it
  read-only; the server's own `readOnlyHint` is shown but never trusted; a changed input schema resets it;
- tool descriptions and output are untrusted: neutralized before they reach a prompt, bounded in size.
"""

import json
import logging
import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import httpx
from pydantic import RootModel

from ai_engine.agents.tools import EVIDENCE_CHARS, Tool, ToolResult
from ai_engine.llm.secrets import SecretBox, SecretsUnavailable
from ai_engine.llm.url_guard import Resolver, UnsafeProviderUrl, validate_provider_url
from ai_engine.mcp.client import HttpTransport, McpClient, McpError, StdioCommand, StdioTransport, Transport
from ai_engine.mcp.schema import describe_params, validate
from ai_engine.mcp.store import McpStore
from ai_engine.rag.prompt import neutralize

log = logging.getLogger(__name__)
PURPOSE = "mcp-token"
OBSERVATION_CHARS = 4000
NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class Arguments(RootModel[dict[str, Any]]):
    """MCP tool input: a JSON object, checked against the tool's schema by `McpTool.parse`."""


class SchemaInvalid(ValueError):
    pass


@dataclass
class StdioChoice:
    key: str
    description: str
    command: StdioCommand


def parse_stdio_servers(raw: str | None) -> dict[str, StdioChoice]:
    """The operator's allow-list of local servers. Invalid entries are skipped (and logged)."""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        log.warning("RAGZ_MCP_STDIO_SERVERS is not valid JSON; local MCP servers are off")
        return {}
    out: dict[str, StdioChoice] = {}
    for key, spec in data.items() if isinstance(data, dict) else []:
        argv = spec.get("command") if isinstance(spec, dict) else None
        if not (
            isinstance(key, str)
            and re.fullmatch(r"[a-z0-9_-]{1,64}", key)
            and isinstance(argv, list)
            and argv
            and all(isinstance(a, str) and a for a in argv)
        ):
            log.warning("skipping invalid local MCP server %r", key)
            continue
        env = spec.get("env") if isinstance(spec.get("env"), dict) else {}
        out[key] = StdioChoice(
            key,
            str(spec.get("description") or key)[:200],
            StdioCommand(
                argv,
                {str(k): str(v) for k, v in env.items()},
                spec.get("cwd") if isinstance(spec.get("cwd"), str) else None,
            ),
        )
    return out


def agent_name(server: str, tool: str, used: set[str]) -> str:
    base = f"mcp_{server}_{re.sub(r'[^a-z0-9]+', '_', tool.lower()).strip('_')}"[:64]
    name, n = base, 2
    while name in used:
        name = f"{base[:60]}_{n}"
        n += 1
    used.add(name)
    return name


class McpTool(Tool):
    """An agent tool backed by an MCP server tool."""

    schema: dict[str, Any]
    label: str

    def describe(self) -> str:
        approval = "" if not self.side_effects else " Needs the user's approval before it runs."
        return f"- {self.name}: {self.description}{approval} Input: {{{describe_params(self.schema)}}}"

    def parse(self, raw: Any) -> Arguments:
        args = raw if isinstance(raw, dict) else {}
        errors = validate(self.schema, args)
        if errors:
            raise SchemaInvalid("; ".join(errors[:5]))
        return Arguments(args)


class McpService:
    def __init__(
        self,
        store: McpStore,
        box: SecretBox,
        client: httpx.AsyncClient,
        resolver: Resolver,
        allow_private: bool,
        stdio: dict[str, StdioChoice],
        timeout: float = 30.0,
        max_tools: int = 40,
    ) -> None:
        self.store, self.box, self.client, self.resolver = store, box, client, resolver
        self.allow_private, self.stdio, self.timeout, self.max_tools = (
            allow_private,
            stdio,
            timeout,
            max_tools,
        )

    # ------------------------------------------------------------------ servers
    async def create(
        self,
        org: UUID,
        name: str,
        transport: str,
        url: str | None,
        command_key: str | None,
        token: str | None,
    ) -> dict[str, Any]:
        if not NAME.match(name):
            raise McpError(
                "invalid_name", "Use 1-40 lower-case letters, digits or underscores, starting with a letter."
            )
        if transport == "http":
            if not url:
                raise McpError("invalid_url", "A server URL is required.")
            try:
                await validate_provider_url(url, self.allow_private, self.resolver)
            except UnsafeProviderUrl as exc:
                raise McpError("forbidden_url", "This MCP server URL is not allowed.") from exc
            command_key = None
        else:
            if command_key not in self.stdio:
                raise McpError("unknown_command", "No such local MCP server is configured on this platform.")
            url, token = None, None
        server_id = uuid4()
        secret = None
        if token:
            try:
                enc = self.box.encrypt(token, org, str(server_id), PURPOSE)
            except SecretsUnavailable as exc:
                raise McpError("secrets_unavailable", "Set RAGZ_SECRETS_KEY to store MCP tokens.") from exc
            secret = (enc.ciphertext, enc.nonce, enc.hint)
        await self.store.create_server(org, server_id, name, transport, url, command_key, secret)
        return await self.refresh(org, server_id)

    async def _transport(self, org: UUID, server: dict[str, Any]) -> Transport:
        if server["transport"] == "stdio":
            choice = self.stdio.get(server["command_key"])
            if choice is None:
                raise McpError(
                    "unknown_command", "This local MCP server is no longer configured on the platform."
                )
            return StdioTransport(choice.command)
        token = None
        secret = await self.store.token(org, server["id"])
        if secret:
            try:
                token = self.box.decrypt(secret[0], secret[1], org, str(server["id"]), PURPOSE)
            except SecretsUnavailable as exc:
                raise McpError("secrets_unavailable", "The stored token cannot be decrypted.") from exc
        return HttpTransport(
            server["url"], self.client, token=token, allow_private=self.allow_private, resolver=self.resolver
        )

    async def refresh(self, org: UUID, server_id: UUID) -> dict[str, Any]:
        """Connect, list the tools and store them. Failures are recorded on the server, never raised."""
        server = await self.store.get_server(org, server_id)
        if server is None:
            raise LookupError(server_id)
        try:
            client = McpClient(await self._transport(org, server), self.timeout)
            try:
                await client.connect()
                tools = await client.list_tools()
            finally:
                await client.close()
        except McpError as exc:
            await self.store.update_server(
                org, server_id, status="failed", error_code=exc.code, error_message=exc.message
            )
        else:
            await self.store.replace_tools(org, server_id, tools)
            info = {
                k: str(v)[:200] for k, v in client.server_info.items() if k in ("name", "title", "version")
            }
            await self.store.update_server(
                org,
                server_id,
                status="ok",
                error_code=None,
                error_message=None,
                protocol_version=client.version,
                server_info=info,
                tools_synced_at=_now(),
            )
        servers = await self.store.list_servers(org)
        return next(s for s in servers if s["id"] == server_id)

    # ------------------------------------------------------------------ calls
    async def call(self, org: UUID, row: dict[str, Any], arguments: dict[str, Any]) -> ToolResult:
        server = {
            "id": row["server_id"],
            "transport": row["transport"],
            "url": row["url"],
            "command_key": row["command_key"],
        }
        label = f"{row['server_name']}.{row['name']}"
        try:
            client = McpClient(await self._transport(org, server), self.timeout)
            try:
                await client.connect()
                out = await client.call_tool(row["name"], arguments, self.timeout)
            finally:
                await client.close()
        except McpError as exc:
            return ToolResult(f"The {label} tool could not be called: {exc.message}")
        text = out.text.strip() or "(no output)"
        observation = neutralize(text[:OBSERVATION_CHARS], "observation")
        if out.is_error:
            return ToolResult(f"The {label} tool reported an error: {observation}")
        evidence = [
            {
                "kind": "tool",
                "chunk_id": "",
                "document_id": "",
                "document_version": 0,
                "title": f"Tool result: {label}",
                "chunk_index": 0,
                "page": None,
                "headings": [],
                "content": text[:EVIDENCE_CHARS],
                "score": 1.0,
                "knowledge_base_id": None,
                "url": None,
                "modality": "text",
                "asset_id": None,
                "tool": label,
                "arguments": arguments,
            }
        ]
        return ToolResult(f"{label} returned:\n{observation}", evidence)

    async def agent_tools(self, org: UUID) -> list[Tool]:
        used: set[str] = set()
        tools: list[Tool] = []
        for row in (await self.store.active_tools(org))[: self.max_tools]:
            name = agent_name(row["server_name"], row["name"], used)

            async def run(args: Any, row: dict[str, Any] = row) -> ToolResult:
                return await self.call(org, row, args.root if isinstance(args, Arguments) else dict(args))

            description = neutralize(" ".join(str(row["description"]).split())[:300], "observation")
            tool = McpTool(
                name,
                f"[MCP {row['server_name']}] {description or row['name']}",
                Arguments,
                run,
                side_effects=not row["read_only"],
            )
            tool.schema = row["input_schema"]
            tool.label = f"{row['server_name']}.{row['name']}"
            tools.append(tool)
        return tools


def _now() -> Any:
    import datetime

    return datetime.datetime.now(datetime.UTC)
