"""Tenant-scoped persistence for MCP servers and their tools (V12)."""

from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from ai_engine.db import Database
from ai_engine.mcp.client import ToolInfo

SERVER_COLUMNS = """id, name, transport, url, command_key, token_hint, enabled, status, error_code, error_message,
    protocol_version, server_info, tools_synced_at, created_at, updated_at"""
TOOL_COLUMNS = """t.id, t.server_id, t.name, t.description, t.input_schema, t.annotations, t.enabled, t.read_only,
    t.created_at, t.updated_at"""


class DuplicateServer(Exception):
    pass


class McpStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create_server(
        self,
        org: UUID,
        server_id: UUID,
        name: str,
        transport: str,
        url: str | None,
        command_key: str | None,
        token: tuple[bytes, bytes, str] | None,
    ) -> dict[str, Any]:
        try:
            async with self.db.tenant(org) as conn:
                await conn.execute(
                    """INSERT INTO mcp_servers (id, organization_id, name, transport, url, command_key,
                         token_ciphertext, token_nonce, token_hint) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (server_id, org, name, transport, url, command_key, *(token or (None, None, None))),
                )
        except UniqueViolation as exc:
            raise DuplicateServer(name) from exc
        server = await self.get_server(org, server_id)
        assert server is not None
        return server

    async def get_server(self, org: UUID, server_id: UUID) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {SERVER_COLUMNS} FROM mcp_servers WHERE id = %s", (server_id,))  # noqa: S608
            return await cur.fetchone()

    async def token(self, org: UUID, server_id: UUID) -> tuple[bytes, bytes] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT token_ciphertext, token_nonce FROM mcp_servers WHERE id = %s AND token_ciphertext IS NOT NULL",
                (server_id,),
            )
            row = await cur.fetchone()
            return (bytes(row["token_ciphertext"]), bytes(row["token_nonce"])) if row else None

    async def list_servers(self, org: UUID) -> list[dict[str, Any]]:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(f"SELECT {SERVER_COLUMNS} FROM mcp_servers ORDER BY name")  # noqa: S608
            servers = list(await cur.fetchall())
            cur = await conn.execute(f"SELECT {TOOL_COLUMNS} FROM mcp_tools t ORDER BY t.name")  # noqa: S608
            tools = list(await cur.fetchall())
        for s in servers:
            s["tools"] = [t for t in tools if t["server_id"] == s["id"]]
        return servers

    async def update_server(self, org: UUID, server_id: UUID, **fields: Any) -> None:
        allowed = {
            "enabled",
            "status",
            "error_code",
            "error_message",
            "protocol_version",
            "server_info",
            "tools_synced_at",
        }
        sets = [k for k in fields if k in allowed]
        if not sets:
            return
        values = [Jsonb(fields[k]) if k == "server_info" else fields[k] for k in sets]
        assignments = ", ".join(f"{k} = %s" for k in sets)
        async with self.db.tenant(org) as conn:
            await conn.execute(
                f"UPDATE mcp_servers SET {assignments}, updated_at = now() WHERE id = %s",  # noqa: S608
                (*values, server_id),
            )

    async def replace_tools(self, org: UUID, server_id: UUID, tools: list[ToolInfo]) -> None:
        """Upsert the server's tools; administrator choices (enabled, read_only) survive a refresh. A tool
        whose input schema changed goes back to needing approval: what was reviewed is no longer what runs."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                "SELECT name, input_schema FROM mcp_tools WHERE server_id = %s", (server_id,)
            )
            existing = {r["name"]: r["input_schema"] for r in await cur.fetchall()}
            for t in tools:
                if t.name in existing:
                    await conn.execute(
                        """UPDATE mcp_tools SET description = %s, input_schema = %s, annotations = %s,
                             read_only = CASE WHEN input_schema = %s THEN read_only ELSE false END,
                             updated_at = now() WHERE server_id = %s AND name = %s""",
                        (
                            t.description,
                            Jsonb(t.input_schema),
                            Jsonb(t.annotations),
                            Jsonb(t.input_schema),
                            server_id,
                            t.name,
                        ),
                    )
                else:
                    await conn.execute(
                        """INSERT INTO mcp_tools (organization_id, server_id, name, description, input_schema,
                             annotations) VALUES (%s, %s, %s, %s, %s, %s)""",
                        (org, server_id, t.name, t.description, Jsonb(t.input_schema), Jsonb(t.annotations)),
                    )
            gone = [n for n in existing if n not in {t.name for t in tools}]
            if gone:
                await conn.execute(
                    "DELETE FROM mcp_tools WHERE server_id = %s AND name = ANY(%s)", (server_id, gone)
                )

    async def update_tool(
        self, org: UUID, tool_id: UUID, enabled: bool | None, read_only: bool | None
    ) -> dict[str, Any] | None:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""UPDATE mcp_tools t SET enabled = coalesce(%s, enabled), read_only = coalesce(%s, read_only),
                      updated_at = now() WHERE t.id = %s RETURNING {TOOL_COLUMNS}""",  # noqa: S608
                (enabled, read_only, tool_id),
            )
            return await cur.fetchone()

    async def delete_server(self, org: UUID, server_id: UUID) -> bool:
        async with self.db.tenant(org) as conn:
            cur = await conn.execute("DELETE FROM mcp_servers WHERE id = %s", (server_id,))
            return cur.rowcount > 0

    async def active_tools(self, org: UUID) -> list[dict[str, Any]]:
        """Enabled tools of enabled, working servers, with their server's connection details."""
        async with self.db.tenant(org) as conn:
            cur = await conn.execute(
                f"""SELECT {TOOL_COLUMNS}, s.name AS server_name, s.transport, s.url, s.command_key
                    FROM mcp_tools t JOIN mcp_servers s ON s.id = t.server_id
                    WHERE t.enabled AND s.enabled AND s.status = 'ok' ORDER BY s.name, t.name"""  # noqa: S608
            )
            return list(await cur.fetchall())
