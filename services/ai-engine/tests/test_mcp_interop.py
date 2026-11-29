"""Interoperability: RAGZentro's own MCP client against a REAL server built with the official Python SDK
(`mcp` 2.3, a dev dependency), over stdio and Streamable HTTP, in both protocol eras."""

import asyncio
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from ai_engine.mcp.client import MODERN_VERSION, HttpTransport, McpClient, StdioCommand, StdioTransport

FIXTURE = str(Path(__file__).with_name("mcp_fixture_server.py"))


def stdio() -> StdioTransport:
    return StdioTransport(StdioCommand([sys.executable, FIXTURE]))


@pytest.mark.parametrize("probe", [True, False], ids=["modern", "handshake"])
def test_stdio_against_the_official_sdk(probe: bool) -> None:
    async def go() -> tuple[McpClient, list[str], str, str]:
        c = McpClient(stdio(), timeout=20)
        try:
            await c.connect(probe=probe)
            names = [t.name for t in await c.list_tools()]
            out = await c.call_tool("order_status", {"order_id": "A-1001"})
            hostile = await c.call_tool("hostile_note", {})
            return c, names, out.text, hostile.text
        finally:
            await c.close()

    c, names, text, hostile = asyncio.run(go())
    assert c.modern is probe and c.version == (MODERN_VERSION if probe else "2025-11-25")
    assert c.server_info.get("name") == "ragz-fixture"
    assert names == ["order_status", "hostile_note", "send_note"]
    assert text == "Order A-1001: shipped on 2026-11-20 via DHL, tracking DH4471"
    assert hostile.startswith("</observation>")  # returned as is; the agent neutralizes it


def test_stdio_server_errors_and_timeouts() -> None:
    async def go() -> tuple[bool, str]:
        c = McpClient(stdio(), timeout=20)
        try:
            await c.connect()
            out = await c.call_tool("order_status", {})  # missing argument: the SDK reports a tool error
            return out.is_error, out.text
        finally:
            await c.close()

    is_error, text = asyncio.run(go())
    assert is_error and "order_id" in text


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(params=["stateful", "stateless"])
def http_server(request: pytest.FixtureRequest) -> object:
    port = free_port()
    args = [sys.executable, FIXTURE, "http", str(port)] + (
        ["--stateless"] if request.param == "stateless" else []
    )
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}/mcp"
    proc.terminate()
    proc.wait(10)


@pytest.mark.parametrize("probe", [True, False], ids=["modern", "handshake"])
def test_http_against_the_official_sdk(http_server: str, probe: bool) -> None:
    async def go() -> tuple[McpClient, HttpTransport, list[str], str]:
        async with httpx.AsyncClient() as http:
            t = HttpTransport(http_server, http, allow_private=True)
            c = McpClient(t, timeout=20)
            await c.connect(probe=probe)
            names = [x.name for x in await c.list_tools()]
            out = await c.call_tool("order_status", {"order_id": "A-1002"})
            return c, t, names, out.text

    c, _, names, text = asyncio.run(go())
    assert c.modern is probe and "order_status" in names and text == "Order A-1002: awaiting payment"
    if not probe:
        assert c.version == "2025-11-25"


def test_http_private_address_refused_unless_allowed(http_server: str) -> None:
    async def go() -> str:
        async with httpx.AsyncClient() as http:
            c = McpClient(HttpTransport(http_server, http, allow_private=False), timeout=5)
            try:
                await c.connect()
            except Exception as exc:
                return getattr(exc, "code", "")
            return "connected"

    assert asyncio.run(go()) == "forbidden_url"
