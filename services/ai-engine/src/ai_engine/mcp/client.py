"""A minimal Model Context Protocol client: tools only (`tools/list`, `tools/call`).

Both protocol eras are spoken:
- **modern** (2026-07-28): stateless, every request carries its version and client info in `_meta`, and
  `server/discover` advertises what the server supports;
- **handshake** (2025-06-18 / 2025-11-25): `initialize` + `notifications/initialized`, then requests, with
  the `Mcp-Session-Id` the server may assign (HTTP).

The client first probes `server/discover`; a server that does not know it is spoken to with `initialize`.

Transports:
- Streamable HTTP: every message is a POST; the response is JSON or an SSE stream scoped to the request.
  The URL is re-checked by the provider URL guard before every request (no redirects are followed).
- stdio: a subprocess started from a command the *operator* configured (never from tenant input), with
  resource limits, a minimal environment, newline-delimited JSON-RPC and a bounded line length.

Everything a server returns is untrusted: sizes are capped, unknown shapes are rejected, and tool output is
reduced to text for the agent (which neutralizes it).
"""

import asyncio
import base64
import contextlib
import json
import os
import re
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from ai_engine import __version__
from ai_engine.llm.url_guard import Resolver, UnsafeProviderUrl, system_resolver, validate_provider_url
from ai_engine.media.sandbox import LAUNCHER

MODERN_VERSION = "2026-07-28"
HANDSHAKE_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
CLIENT_INFO = {"name": "RAGZentro AI", "version": __version__}
MAX_MESSAGE_BYTES = 2 * 1024 * 1024
MAX_TOOLS = 200
MAX_LIST_PAGES = 10
MAX_TOOL_NAME = 128
TOOL_NAME = re.compile(r"^[A-Za-z0-9_.\-/]{1,128}$")
HEADER_SAFE = re.compile(r"^[\x21-\x7e]([\x20-\x7e]*[\x21-\x7e])?$")
# JSON-RPC errors a modern server uses for version/method/header problems (MCP 2026-07-28)
MODERN_ERRORS = {-32020, -32021, -32022, -32601, -32602, -32600}


class McpError(Exception):
    """A failure talking to an MCP server. `message` is ours (safe to show); server text is never echoed
    except a bounded, single-line excerpt of a JSON-RPC error message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class RpcError(McpError):
    def __init__(self, rpc_code: int, message: str, data: Any = None) -> None:
        super().__init__("rpc_error", f"The MCP server returned an error ({rpc_code}): {_excerpt(message)}")
        self.rpc_code = rpc_code
        self.data = data


def _excerpt(text: Any, limit: int = 200) -> str:
    return " ".join(str(text).split())[:limit]


@dataclass
class ToolInfo:
    name: str
    description: str
    input_schema: dict[str, Any]
    annotations: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolOutput:
    text: str
    is_error: bool
    structured: Any = None


class Transport(Protocol):
    async def request(self, message: dict[str, Any], timeout: float) -> dict[str, Any]: ...

    async def notify(self, message: dict[str, Any]) -> None: ...

    async def close(self) -> None: ...

    def set_version(self, version: str, modern: bool) -> None: ...


def _header_value(value: str) -> str:
    """MCP header value encoding: plain when header-safe, otherwise the Base64 sentinel form."""
    if HEADER_SAFE.match(value) and not (value.startswith("=?base64?") and value.endswith("?=")):
        return value
    return "=?base64?" + base64.b64encode(value.encode()).decode() + "?="


class HttpTransport:
    def __init__(
        self,
        url: str,
        client: httpx.AsyncClient,
        *,
        token: str | None = None,
        allow_private: bool = False,
        resolver: Resolver = system_resolver,
    ) -> None:
        self.url, self.client, self.token = url, client, token
        self.allow_private, self.resolver = allow_private, resolver
        self.version = MODERN_VERSION
        self.modern = True
        self.session_id: str | None = None

    def set_version(self, version: str, modern: bool) -> None:
        self.version, self.modern = version, modern

    def _headers(self, message: dict[str, Any]) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": self.version,
        }
        if self.modern and "method" in message:
            headers["Mcp-Method"] = message["method"]
            params = message.get("params") or {}
            if message["method"] == "tools/call" and isinstance(params.get("name"), str):
                headers["Mcp-Name"] = _header_value(params["name"])
        if self.session_id and not self.modern:
            headers["Mcp-Session-Id"] = self.session_id
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def _post(self, message: dict[str, Any], timeout: float) -> httpx.Response:
        try:
            await validate_provider_url(self.url, self.allow_private, self.resolver)
        except UnsafeProviderUrl as exc:
            raise McpError("forbidden_url", "This MCP server URL is not allowed.") from exc
        try:
            req = self.client.build_request(
                "POST", self.url, json=message, headers=self._headers(message), timeout=timeout
            )
            return await self.client.send(req, stream=True, follow_redirects=False)
        except httpx.TimeoutException as exc:
            raise McpError("timeout", "The MCP server did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise McpError("unreachable", "The MCP server could not be reached.") from exc

    async def request(self, message: dict[str, Any], timeout: float) -> dict[str, Any]:
        resp = await self._post(message, timeout)
        try:
            if resp.status_code in (401, 403):
                raise McpError("unauthorized", "The MCP server refused the credentials.")
            if 300 <= resp.status_code < 400:
                raise McpError("redirect", "The MCP server answered with a redirect, which is not followed.")
            body = await _read_capped(resp)
            session = resp.headers.get("mcp-session-id")
            if session and not self.modern and HEADER_SAFE.match(session) and len(session) <= 200:
                self.session_id = session
            kind = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if kind == "text/event-stream":
                return _from_sse(body, message.get("id"))
            try:
                data = json.loads(body) if body else None
            except ValueError as exc:
                raise McpError(
                    "bad_response", f"The MCP server sent invalid JSON (HTTP {resp.status_code})."
                ) from exc
            if isinstance(data, dict) and ("result" in data or "error" in data):
                return data
            raise McpError(
                "bad_response", f"The MCP server sent an unexpected response (HTTP {resp.status_code})."
            )
        finally:
            await resp.aclose()

    async def notify(self, message: dict[str, Any]) -> None:
        resp = await self._post(message, 10)
        await resp.aclose()

    async def close(self) -> None:
        return None


async def _read_capped(resp: httpx.Response) -> bytes:
    data = bytearray()
    async for part in resp.aiter_bytes():
        data += part
        if len(data) > MAX_MESSAGE_BYTES:
            raise McpError("too_large", "The MCP server sent more data than allowed.")
    return bytes(data)


def _from_sse(body: bytes, request_id: Any) -> dict[str, Any]:
    """The JSON-RPC response with our id from an SSE stream (notifications before it are ignored)."""
    for block in body.decode("utf-8", "replace").replace("\r\n", "\n").split("\n\n"):
        data = "\n".join(line[5:].lstrip() for line in block.split("\n") if line.startswith("data:"))
        if not data:
            continue
        try:
            msg = json.loads(data)
        except ValueError:
            continue
        if isinstance(msg, dict) and msg.get("id") == request_id and ("result" in msg or "error" in msg):
            return msg
    raise McpError("bad_response", "The MCP server's stream ended without a response.")


@dataclass(frozen=True)
class StdioCommand:
    """A local server the operator configured (RAGZ_MCP_STDIO_SERVERS). Tenants pick one by key."""

    argv: list[str]
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    memory_mb: int = 512
    cpu_seconds: int = 300


class StdioTransport:
    def __init__(self, command: StdioCommand) -> None:
        self.command = command
        self.proc: asyncio.subprocess.Process | None = None
        self.pending: dict[Any, asyncio.Future[dict[str, Any]]] = {}
        self.reader: asyncio.Task[None] | None = None
        self.stderr_task: asyncio.Task[None] | None = None

    def set_version(self, version: str, modern: bool) -> None:
        return None

    async def start(self) -> None:
        argv = self.command.argv
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LC_ALL": "C.UTF-8", **self.command.env}
        caps = [
            str(self.command.memory_mb * 1024 * 1024),
            str(self.command.cpu_seconds),
            str(64 * 1024 * 1024),
        ]
        exe = argv[0] if os.path.isabs(argv[0]) else (__import__("shutil").which(argv[0]) or argv[0])
        try:
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-S",
                "-c",
                LAUNCHER,
                *caps,
                exe,
                *argv[1:],
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=self.command.cwd,
                limit=MAX_MESSAGE_BYTES,
            )
        except OSError as exc:
            raise McpError("start_failed", "The local MCP server could not be started.") from exc
        self.reader = asyncio.create_task(self._read())
        self.stderr_task = asyncio.create_task(self._drain_stderr())

    async def _drain_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        with contextlib.suppress(Exception):
            while await self.proc.stderr.read(65536):
                pass  # servers log to stderr; it is discarded (it can contain anything)

    async def _read(self) -> None:
        assert self.proc and self.proc.stdout
        try:
            while True:
                line = await self.proc.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict) and "id" in msg and ("result" in msg or "error" in msg):
                    fut = self.pending.pop(msg["id"], None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                elif isinstance(msg, dict) and "id" in msg and "method" in msg:
                    # a server-initiated request (sampling, roots…): not supported, answered with an error
                    await self._write(
                        {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "error": {"code": -32601, "message": "Not supported by this client"},
                        }
                    )
        except (ValueError, asyncio.LimitOverrunError):
            pass  # an over-long line: the connection is unusable
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(McpError("closed", "The local MCP server stopped."))
            self.pending.clear()

    async def _write(self, message: dict[str, Any]) -> None:
        if self.proc is None or self.proc.stdin is None or self.proc.returncode is not None:
            raise McpError("closed", "The local MCP server is not running.")
        try:
            self.proc.stdin.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
            await self.proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise McpError("closed", "The local MCP server stopped.") from exc

    async def request(self, message: dict[str, Any], timeout: float) -> dict[str, Any]:
        if self.proc is None:
            await self.start()
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self.pending[message["id"]] = fut
        await self._write(message)
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError as exc:
            self.pending.pop(message["id"], None)
            with contextlib.suppress(McpError):
                await self._write(
                    {
                        "jsonrpc": "2.0",
                        "method": "notifications/cancelled",
                        "params": {"requestId": message["id"], "reason": "timeout"},
                    }
                )
            raise McpError("timeout", "The MCP server did not answer in time.") from exc

    async def notify(self, message: dict[str, Any]) -> None:
        if self.proc is None:
            await self.start()
        await self._write(message)

    async def close(self) -> None:
        if self.proc is None:
            return
        with contextlib.suppress(Exception):
            if self.proc.stdin:
                self.proc.stdin.close()
        try:
            await asyncio.wait_for(self.proc.wait(), 2)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                self.proc.kill()
            with contextlib.suppress(Exception):
                await self.proc.wait()
        for task in (self.reader, self.stderr_task):
            if task:
                task.cancel()
        self.proc = None


class McpClient:
    def __init__(self, transport: Transport, timeout: float = 30.0) -> None:
        self.transport = transport
        self.timeout = timeout
        self.next_id = 0
        self.version: str | None = None
        self.modern = True
        self.server_info: dict[str, Any] = {}

    def _id(self) -> int:
        self.next_id += 1
        return self.next_id

    def _params(self, params: dict[str, Any] | None) -> dict[str, Any]:
        out = dict(params or {})
        if self.modern:
            out["_meta"] = {
                "io.modelcontextprotocol/protocolVersion": self.version or MODERN_VERSION,
                "io.modelcontextprotocol/clientInfo": CLIENT_INFO,
                "io.modelcontextprotocol/clientCapabilities": {},
            }
        return out

    async def _call(
        self, method: str, params: dict[str, Any] | None = None, timeout: float | None = None
    ) -> Any:
        msg = {"jsonrpc": "2.0", "id": self._id(), "method": method, "params": self._params(params)}
        reply = await self.transport.request(msg, timeout or self.timeout)
        if "error" in reply:
            err = reply["error"] if isinstance(reply["error"], dict) else {}
            code = err.get("code")
            raise RpcError(code if isinstance(code, int) else 0, str(err.get("message", "")), err.get("data"))
        result = reply.get("result")
        if not isinstance(result, dict):
            raise McpError("bad_response", "The MCP server sent a result of the wrong shape.")
        return result

    async def connect(self, probe: bool = True) -> None:
        """Pick the protocol era: `server/discover` first, then the `initialize` handshake.
        `probe=False` goes straight to the handshake (servers known to be older; tests)."""
        if probe and await self._discover():
            return
        await self._handshake()

    async def _discover(self) -> bool:
        self.modern, self.version = True, MODERN_VERSION
        self.transport.set_version(MODERN_VERSION, True)
        try:
            found = await self._call("server/discover", {}, timeout=min(self.timeout, 15))
            versions = found.get("supportedVersions") or found.get("protocolVersions") or []
            if isinstance(versions, list) and MODERN_VERSION in versions:
                info = found.get("serverInfo") or (found.get("_meta") or {}).get(
                    "io.modelcontextprotocol/serverInfo"
                )
                self.server_info = info if isinstance(info, dict) else {}
                return True
        except RpcError as exc:
            if exc.rpc_code == -32022:  # UnsupportedProtocolVersion: modern server without our version
                supported = (exc.data or {}).get("supported") if isinstance(exc.data, dict) else None
                if not (isinstance(supported, list) and set(supported) & set(HANDSHAKE_VERSIONS)):
                    raise McpError(
                        "unsupported_version", "The MCP server supports no protocol version we speak."
                    ) from exc
        except McpError as exc:
            if exc.code in (
                "unauthorized",
                "forbidden_url",
                "unreachable",
                "timeout",
                "start_failed",
                "too_large",
            ):
                raise
        return False

    async def _handshake(self) -> None:
        self.modern = False
        self.transport.set_version(HANDSHAKE_VERSIONS[0], False)
        init = await self._call(
            "initialize",
            {"protocolVersion": HANDSHAKE_VERSIONS[0], "capabilities": {}, "clientInfo": CLIENT_INFO},
        )
        version = init.get("protocolVersion")
        if version not in HANDSHAKE_VERSIONS:
            raise McpError("unsupported_version", "The MCP server supports no protocol version we speak.")
        self.version = str(version)
        self.transport.set_version(self.version, False)
        info = init.get("serverInfo")
        self.server_info = info if isinstance(info, dict) else {}
        await self.transport.notify({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def list_tools(self) -> list[ToolInfo]:
        tools: list[ToolInfo] = []
        cursor: str | None = None
        for _ in range(MAX_LIST_PAGES):
            result = await self._call("tools/list", {"cursor": cursor} if cursor else {})
            for raw in result.get("tools") or []:
                tool = parse_tool(raw)
                if tool is not None and all(t.name != tool.name for t in tools):
                    tools.append(tool)
                if len(tools) >= MAX_TOOLS:
                    return tools
            nxt = result.get("nextCursor")
            if not isinstance(nxt, str) or not nxt:
                break
            cursor = nxt
        return tools

    async def call_tool(
        self, name: str, arguments: dict[str, Any], timeout: float | None = None
    ) -> ToolOutput:
        result = await self._call("tools/call", {"name": name, "arguments": arguments}, timeout)
        if result.get("resultType") == "input_required":
            return ToolOutput("The tool asked for more input, which this client does not support.", True)
        return ToolOutput(
            content_text(result.get("content")), bool(result.get("isError")), result.get("structuredContent")
        )

    async def close(self) -> None:
        await self.transport.close()


def parse_tool(raw: Any) -> ToolInfo | None:
    """Keep well-formed tools only: a safe name, an object input schema, bounded text."""
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    schema = raw.get("inputSchema") or {"type": "object"}
    if not isinstance(name, str) or not TOOL_NAME.match(name) or not isinstance(schema, dict):
        return None
    if schema.get("type", "object") != "object":
        return None
    if len(json.dumps(schema)) > 20_000:
        return None
    raw_annotations = raw.get("annotations")
    annotations: dict[str, Any] = raw_annotations if isinstance(raw_annotations, dict) else {}
    raw_description = raw.get("description")
    description = raw_description if isinstance(raw_description, str) else ""
    return ToolInfo(
        name, description[:2000], schema, {k: v for k, v in annotations.items() if isinstance(k, str)}
    )


def content_text(content: Any, limit: int = 20_000) -> str:
    """Tool result content reduced to text (images and audio are named, not passed on)."""
    parts: list[str] = []
    for item in content if isinstance(content, list) else []:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text" and isinstance(item.get("text"), str):
            parts.append(item["text"])
        elif kind == "resource" and isinstance(item.get("resource"), dict):
            text = item["resource"].get("text")
            if isinstance(text, str):
                parts.append(text)
        elif kind in ("image", "audio"):
            parts.append(f"[{kind} omitted]")
        elif kind == "resource_link":
            parts.append(f"[resource link: {_excerpt(item.get('uri', ''), 300)}]")
    return "\n".join(parts)[:limit]


@contextlib.asynccontextmanager
async def session(transport: Transport, timeout: float = 30.0) -> AsyncIterator[McpClient]:
    client = McpClient(transport, timeout)
    try:
        await client.connect()
        yield client
    finally:
        await client.close()


Opener = Callable[[], Awaitable[Transport]]
