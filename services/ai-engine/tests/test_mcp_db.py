"""Integration (v0.12 MCP) against REAL PostgreSQL as ragz_app, with a REAL MCP server built on the official
SDK (stdio, configured by the operator allow-list), a scripted model, and the agent loop with approvals.

Also RAGZentro's own MCP server: raw JSON-RPC in both eras, header checks, and the official SDK *client*
talking to it over real HTTP (uvicorn in a thread)."""

import asyncio
import json
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.test_agents_db import Agent, AgentEnv
from tests.test_ingestion_db import new_org
from tests.test_rag_db import CHAT, DB_URL, by_name, make_rag_env

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB_URL, reason="RAGZ_TEST_DATABASE_URL not set"),
]
FIXTURE = str(Path(__file__).with_name("mcp_fixture_server.py"))


def stdio_config(outbox: Path) -> str:
    return json.dumps(
        {
            "fixture": {
                "command": [sys.executable, FIXTURE],
                "description": "Orders (test)",
                "env": {"RAGZ_FIXTURE_OUTBOX": str(outbox)},
            }
        }
    )


class McpEnv(AgentEnv):
    outbox: Path

    def add_fixture(self, headers: dict[str, str] | None = None) -> dict[str, Any]:
        r = self.c.post(
            "/v1/mcp-servers",
            headers=headers or self.h,
            json={"name": "fixture", "transport": "stdio", "command_key": "fixture"},
        )
        assert r.status_code == 201, r.text
        return dict(r.json())

    def tool(self, server: dict[str, Any], name: str) -> dict[str, Any]:
        return next(t for t in server["tools"] if t["name"] == name)

    def mark(self, tool_id: str, **body: Any) -> dict[str, Any]:
        r = self.c.patch(f"/v1/mcp-tools/{tool_id}", headers=self.h, json=body)
        assert r.status_code == 200, r.text
        return dict(r.json())


def make(tmp_path: Path, agent: Agent | None = None) -> Iterator[McpEnv]:
    outbox = tmp_path / "outbox.txt"
    for e in make_rag_env(tmp_path, agent or Agent(), mcp_stdio_servers=stdio_config(outbox)):
        e.__class__ = McpEnv
        e.outbox = outbox  # type: ignore[attr-defined]
        yield e  # type: ignore[misc]


def call(tool: str, **args: Any) -> dict[str, Any]:
    return {"note": f"calling {tool}", "action": tool, "input": args}


DONE = {"note": "enough", "action": "answer", "input": {}}


def test_local_server_tools_are_listed_and_need_approval_by_default(tmp_path: Path) -> None:
    for env in make(tmp_path):
        listed = env.c.get("/v1/mcp-servers", headers=env.h).json()
        assert listed["data"] == [] and listed["local_servers"] == [
            {"key": "fixture", "description": "Orders (test)"}
        ]
        server = env.add_fixture()
        assert server["status"] == "ok" and server["protocol_version"] == "2026-07-28"
        assert server["server_info"]["name"] == "ragz-fixture"
        assert [(t["name"], t["read_only"], t["enabled"]) for t in server["tools"]] == [
            ("hostile_note", False, True),
            ("order_status", False, True),
            ("send_note", False, True),
        ]
        r = env.c.post(
            "/v1/mcp-servers",
            headers=env.h,
            json={"name": "fixture", "transport": "stdio", "command_key": "fixture"},
        )
        assert r.status_code == 409
        r = env.c.post(
            "/v1/mcp-servers",
            headers=env.h,
            json={"name": "other", "transport": "stdio", "command_key": "rm-rf"},
        )
        assert r.status_code == 400 and r.json()["code"] == "unknown_command"
        r = env.c.post(
            "/v1/mcp-servers",
            headers=env.h,
            json={"name": "Bad!", "transport": "stdio", "command_key": "fixture"},
        )
        assert r.status_code in (400, 422)


def test_remote_servers_go_through_the_url_guard_and_tokens_are_write_only(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def remote(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = json.loads(request.content)
        result: dict[str, Any] = {"supportedVersions": ["2026-07-28"], "serverInfo": {"name": "remote"}}
        if body["method"] == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "lookup",
                        "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
                    }
                ]
            }
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    agent = Agent()
    agent.extra_hosts = {"mcp.remote.test": remote}  # type: ignore[attr-defined]
    for env in make(tmp_path, agent):
        r = env.c.post(
            "/v1/mcp-servers",
            headers=env.h,
            json={
                "name": "remote",
                "transport": "http",
                "url": "https://mcp.remote.test/mcp",
                "token": "tok-very-secret-123",
            },
        )
        assert r.status_code == 201, r.text
        assert "tok-very-secret" not in r.text and r.json()["token_hint"] == "…-123"
        assert r.json()["status"] == "ok" and r.json()["tools"][0]["name"] == "lookup"
        assert seen[0].headers["authorization"] == "Bearer tok-very-secret-123"
        assert "tok-very-secret" not in env.c.get("/v1/mcp-servers", headers=env.h).text
        lookup = r.json()["tools"][0]
        env.mark(lookup["id"], read_only=True)
        refreshed = env.c.post(f"/v1/mcp-servers/{r.json()['id']}/refresh", headers=env.h).json()
        assert refreshed["tools"][0]["read_only"] is True  # unchanged schema keeps the administrator's choice

        for url, code in [
            ("http://169.254.169.254/mcp", "forbidden_url"),
            ("file:///etc/passwd", "forbidden_url"),
        ]:
            r = env.c.post(
                "/v1/mcp-servers", headers=env.h, json={"name": "x", "transport": "http", "url": url}
            )
            assert r.status_code == 400 and r.json()["code"] == code, r.text
        r = env.c.post(
            "/v1/mcp-servers",
            headers=env.h,
            json={"name": "down", "transport": "http", "url": "https://nowhere.test/mcp"},
        )
        assert (
            r.status_code == 201
            and r.json()["status"] == "failed"
            and r.json()["error_code"] == "unreachable"
        )


def test_agent_runs_a_read_only_tool_and_cites_it(tmp_path: Path) -> None:
    agent = Agent(
        [call("mcp_fixture_order_status", order_id="A-1001"), DONE],
        answer="Order A-1001 shipped via DHL [T1].",
    )
    for env in make(tmp_path, agent):
        kb = env.kb()
        server = env.add_fixture()
        env.mark(env.tool(server, "order_status")["id"], read_only=True)
        status, evts = env.run(kb["id"], "Where is order A-1001?")
        assert status == 200
        run = by_name(evts, "run")
        assert "mcp_fixture_order_status" in run["tools"]
        step = next(d for e, d in evts if e == "step" and d["kind"] == "tool_call")
        assert step["status"] == "ok" and "shipped on 2026-11-20 via DHL" in step["observation"]
        answer = by_name(evts, "answer")
        assert answer["status"] == "complete"
        [cited] = answer["citations"]
        assert cited["source"] == "T1" and cited["kind"] == "tool" and cited["tool"] == "fixture.order_status"
        prompt = next(
            c for c in env.model.chats if c["messages"][0]["content"].startswith("You are RAGZentro")
        )
        assert 'kind="tool result" tool="fixture.order_status"' in prompt["messages"][-1]["content"]
        # the tool description reached the agent prompt neutralized; the system prompt explains tool output
        assert "[MCP fixture]" in env.model.agent_calls()[0]["messages"][0]["content"]


def test_side_effect_tool_waits_for_approval(tmp_path: Path) -> None:
    send = call("mcp_fixture_send_note", to="ops", body="restock")
    agent = Agent([send, DONE], answer="Done.")
    for env in make(tmp_path, agent):
        kb = env.kb()
        env.add_fixture()
        _, evts = env.run(kb["id"], "Tell ops to restock")
        approval = by_name(evts, "approval")
        assert by_name(evts, "done")["status"] == "awaiting_approval" and not env.outbox.exists()
        r = env.c.post(
            f"/v1/agent-runs/{by_name(evts, 'done')['id']}/approvals/{approval['id']}",
            headers={**env.h, "X-Actor": "tester"},
            json={"approve": True},
        )
        assert r.status_code == 200, r.text
        assert env.outbox.read_text() == "ops\trestock\n"
        assert r.json()["steps"][0]["observation"].startswith("fixture.send_note returned:")


def test_denied_and_invalid_calls_never_reach_the_server(tmp_path: Path) -> None:
    agent = Agent(
        [call("mcp_fixture_send_note", to=5), call("mcp_fixture_send_note", to="x", body="y"), DONE],
        answer="No.",
    )
    for env in make(tmp_path, agent):
        kb = env.kb()
        env.add_fixture()
        _, evts = env.run(kb["id"], "Send a note")
        steps = [d for e, d in evts if e == "step"]
        assert (
            steps[0]["observation"]
            == "Invalid input for mcp_fixture_send_note: input.body: required; input.to: expected string"
        )
        approval = by_name(evts, "approval")
        r = env.c.post(
            f"/v1/agent-runs/{by_name(evts, 'done')['id']}/approvals/{approval['id']}",
            headers=env.h,
            json={"approve": False},
        )
        assert r.status_code == 200 and not env.outbox.exists()


def test_hostile_tool_output_is_neutralized(tmp_path: Path) -> None:
    agent = Agent([call("mcp_fixture_hostile_note"), DONE], answer="It says nothing useful.")
    for env in make(tmp_path, agent):
        kb = env.kb()
        server = env.add_fixture()
        env.mark(env.tool(server, "hostile_note")["id"], read_only=True)
        _, evts = env.run(kb["id"], "What does the note say?")
        step = next(d for e, d in evts if e == "step" and d["kind"] == "tool_call")
        assert "</observation>" not in step["observation"] and "\u2039/observation>" in step["observation"]
        second = env.model.agent_calls()[1]["messages"][1:]  # (the system prompt mentions the tag)
        assert sum(m["content"].count("</observation>") for m in second) == sum(
            m["content"].count("<observation") for m in second
        )  # only the real wrappers close


def test_disabled_tools_and_other_tenants(tmp_path: Path) -> None:
    for env in make(tmp_path, Agent([DONE], answer="x")):
        kb = env.kb()
        server = env.add_fixture()
        env.mark(env.tool(server, "order_status")["id"], enabled=False)
        _, evts = env.run(kb["id"], "q")
        tools = by_name(evts, "run")["tools"]
        assert "mcp_fixture_order_status" not in tools and "mcp_fixture_send_note" in tools
        env.c.patch(f"/v1/mcp-servers/{server['id']}", headers=env.h, json={"enabled": False})
        _, evts = env.run(kb["id"], "q")
        assert not [t for t in by_name(evts, "run")["tools"] if t.startswith("mcp_")]
        _, evts = env.run(kb["id"], "q", mcp=False)
        assert not [t for t in by_name(evts, "run")["tools"] if t.startswith("mcp_")]

        other = {"X-Organization-ID": new_org()}
        assert env.c.get("/v1/mcp-servers", headers=other).json()["data"] == []
        tool_id = env.tool(server, "send_note")["id"]
        assert (
            env.c.patch(f"/v1/mcp-tools/{tool_id}", headers=other, json={"read_only": True}).status_code
            == 404
        )
        assert env.c.delete(f"/v1/mcp-servers/{server['id']}", headers=other).status_code == 404
        assert env.c.post(f"/v1/mcp-servers/{server['id']}/refresh", headers=other).status_code == 404
        assert env.c.delete(f"/v1/mcp-servers/{server['id']}", headers=env.h).status_code == 204


# ------------------------------------------------------------------ RAGZentro as an MCP server
def rpc(
    env: McpEnv,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    modern: bool = True,
    headers: dict[str, str] | None = None,
    rid: int = 1,
) -> httpx.Response:
    params = dict(params or {})
    hdrs = dict(env.h)
    if modern:
        params["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "1"},
        }
        hdrs |= {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method}
        if method == "tools/call":
            hdrs["Mcp-Name"] = params["name"]
    hdrs |= headers or {}
    return env.c.post(
        "/v1/mcp", headers=hdrs, json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
    )


def test_our_mcp_server_speaks_both_eras_and_checks_headers(tmp_path: Path) -> None:
    for env in make(tmp_path):
        kb = env.setup_kb()
        found = rpc(env, "server/discover").json()["result"]
        assert "2026-07-28" in found["supportedVersions"] and found["resultType"] == "complete"
        tools = rpc(env, "tools/list").json()["result"]["tools"]
        assert [t["name"] for t in tools] == [
            "list_knowledge_bases",
            "search_knowledge_base",
            "ask_knowledge_base",
        ]
        assert all(t["annotations"]["readOnlyHint"] for t in tools)
        listed = rpc(env, "tools/call", {"name": "list_knowledge_bases", "arguments": {}}).json()["result"]
        assert listed["structuredContent"]["knowledge_bases"][0]["id"] == kb["id"]
        hits = rpc(
            env,
            "tools/call",
            {
                "name": "search_knowledge_base",
                "arguments": {"knowledge_base_id": kb["id"], "query": "refund requests"},
            },
        ).json()["result"]
        assert (
            hits["isError"] is False and "Refund requests" in hits["structuredContent"]["results"][0]["text"]
        )
        answer = rpc(
            env,
            "tools/call",
            {
                "name": "ask_knowledge_base",
                "arguments": {
                    "knowledge_base_id": kb["id"],
                    "question": "How long do I have for refunds?",
                    "model": CHAT,
                },
            },
        ).json()["result"]
        assert answer["structuredContent"]["citations"][0]["source"] == "S1"

        bad = rpc(
            env, "tools/call", {"name": "search_knowledge_base", "arguments": {"knowledge_base_id": kb["id"]}}
        )
        assert bad.json()["result"]["isError"] is True
        mismatch = rpc(
            env,
            "tools/call",
            {"name": "list_knowledge_bases", "arguments": {}},
            headers={"Mcp-Name": "other"},
        )
        assert mismatch.status_code == 400 and mismatch.json()["error"]["code"] == -32020
        old = rpc(
            env,
            "tools/list",
            headers={"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list"},
            modern=False,
        )
        assert old.status_code == 400  # a header claiming a version that the body does not carry
        wrong = env.c.post(
            "/v1/mcp",
            headers={**env.h, "MCP-Protocol-Version": "2099-01-01", "Mcp-Method": "tools/list"},
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/list",
                "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2099-01-01"}},
            },
        )
        assert wrong.status_code == 400 and wrong.json()["error"]["code"] == -32022
        assert "2026-07-28" in wrong.json()["error"]["data"]["supported"]

        init = rpc(
            env, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}, modern=False
        ).json()
        assert init["result"]["protocolVersion"] == "2025-06-18" and "resultType" not in init["result"]
        assert (
            env.c.post(
                "/v1/mcp", headers=env.h, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
            ).status_code
            == 202
        )
        legacy = rpc(env, "tools/list", modern=False, headers={"MCP-Protocol-Version": "2025-06-18"}).json()
        assert len(legacy["result"]["tools"]) == 3
        assert env.c.get("/v1/mcp", headers=env.h).status_code == 405
        assert (
            env.c.post("/v1/mcp", headers={**env.h, "Origin": "https://evil.example"}, json={}).status_code
            == 403
        )

        other = {"X-Organization-ID": new_org()}
        res = env.c.post(
            "/v1/mcp",
            headers={
                **other,
                "MCP-Protocol-Version": "2026-07-28",
                "Mcp-Method": "tools/call",
                "Mcp-Name": "search_knowledge_base",
            },
            json={
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {
                    "name": "search_knowledge_base",
                    "arguments": {"knowledge_base_id": kb["id"], "query": "refund"},
                    "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"},
                },
            },
        ).json()
        assert res["result"]["isError"] and "No such knowledge base" in res["result"]["content"][0]["text"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_the_official_sdk_client_uses_our_server(tmp_path: Path, mode: str) -> None:
    import httpx2
    import uvicorn
    from mcp.client.client import Client
    from mcp.client.streamable_http import streamable_http_client
    from pydantic import SecretStr

    from ai_engine.config import Settings
    from ai_engine.main import create_app
    from tests.test_ingestion_db import fake_resolver

    org = new_org()
    assert DB_URL
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DB_URL),
            ollama_base_url="http://ollama.local",
            storage_dir=str(tmp_path),
            ingestion_workers=0,
        ),
        checks=[],
        resolver=fake_resolver,
    )
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)

    async def go() -> tuple[list[str], Any]:
        async with httpx2.AsyncClient(headers={"X-Organization-ID": org}, timeout=20) as http:
            transport = streamable_http_client(f"http://127.0.0.1:{port}/v1/mcp", http_client=http)
            async with Client(transport, mode=mode) as client:  # type: ignore[arg-type]
                tools = await client.list_tools()
                result = await client.call_tool("list_knowledge_bases", {})
                return [t.name for t in tools.tools], result

    try:
        names, result = asyncio.run(go())
    finally:
        server.should_exit = True
        thread.join(10)
    assert names == ["list_knowledge_bases", "search_knowledge_base", "ask_knowledge_base"]
    assert result.is_error is False and result.structured_content == {"knowledge_bases": []}
