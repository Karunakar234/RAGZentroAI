import asyncio
import json
from pathlib import Path

from conftest import load_app_module, reply, text_of

team = load_app_module("advanced_ai_agents/research_team/team.py", "team")
memory = load_app_module("memory_agents/chat_with_memory/memory.py", "memory_mod")
watcher = load_app_module("always_on_agents/folder_watcher/watcher.py", "watcher")
notes_server = load_app_module("mcp_ai_agents/notes_mcp_agent/notes_server.py", "notes_server")
mcp_agent = load_app_module("mcp_ai_agents/notes_mcp_agent/agent.py", "mcp_agent")


# ------------------------------------------------------------ research team
def test_research_team_full_flow_with_revision(fake_ollama):
    reviews = iter([{"approved": False, "feedback": "Add sources"}, {"approved": True, "feedback": ""}])

    def responder(messages, tools=None, format=None, **kw):
        system = messages[0]["content"]
        if "sub-questions" in system:
            return reply(json.dumps({"sub_questions": ["Q1?", "Q2?"]}))
        if "research ONE question" in system:
            if not any(isinstance(m, dict) and m.get("role") == "tool" for m in messages):
                return reply(tool_calls=[("search", {"query": messages[1]["content"]})])
            return reply("- fact (http://x)")
        if "editor" in system:
            return reply(json.dumps(next(reviews)))
        return reply("REVISED REPORT" if "feedback" in text_of(messages) else "DRAFT")

    fake_ollama.responder = responder
    searched, log = [], []

    def search(query: str) -> str:
        """Search."""
        searched.append(query)
        return "result"

    report = team.research("local LLMs", log=lambda who, what: log.append(what), search_fn=search)
    assert report == "REVISED REPORT"
    assert searched == ["Q1?", "Q2?"]
    assert any("Revision 1" in l for l in log) and any("Approved" in l for l in log)


# ------------------------------------------------------------ MCP
def test_mcp_server_tools_and_agent_bridge(fake_ollama, tmp_path, monkeypatch):
    from mcp import Client

    monkeypatch.setattr(notes_server, "NOTES_FILE", tmp_path / "notes.json")

    def responder(messages, tools=None, **kw):
        if not any(isinstance(m, dict) and m.get("role") == "tool" for m in messages):
            return reply(tool_calls=[("add_note", {"title": "Prep", "content": "Review Kafka", "tags": ["work"]})])
        return reply("Saved your note.")

    fake_ollama.responder = responder

    async def scenario():
        async with Client(notes_server.server) as client:  # in-process, no subprocess needed
            tools = mcp_agent.mcp_to_ollama_tools((await client.list_tools()).tools)
            names = {t["function"]["name"] for t in tools}
            assert names == {"add_note", "list_notes", "search_notes", "delete_note"}
            assert tools[0]["function"]["parameters"]["type"] == "object"

            messages = [{"role": "user", "content": "save a note"}]
            assert await mcp_agent.run_turn(client, tools, messages, verbose=False) == "Saved your note."

            found = mcp_agent.result_text(await client.call_tool("search_notes", {"query": "kafka"}))
            assert "Review Kafka" in found
            assert "work" in mcp_agent.result_text(await client.call_tool("list_notes", {"tag": "work"}))
            assert "Deleted" in mcp_agent.result_text(await client.call_tool("delete_note", {"title": "Prep"}))

    asyncio.run(scenario())
    assert json.loads((tmp_path / "notes.json").read_text()) == {}


# ------------------------------------------------------------ memory
def test_memory_store_dedupes_recalls_and_forgets(fake_ollama, tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "RECALL_THRESHOLD", 0.1)  # fake embeddings score lower than real ones
    store = memory.MemoryStore(str(tmp_path / "m.sqlite3"))
    assert store.add("User is a Java developer in Tampa")
    assert not store.add("User is a Java developer in Tampa")  # duplicate
    assert store.add("User loves grilled grouper sandwiches")
    assert store.recall("what java developer stuff should I learn")[0].startswith("User is a Java")
    mid = store.list()[0][0]
    assert store.forget(mid) and len(store.list()) == 1


def test_memory_chat_recalls_and_saves(fake_ollama, tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "RECALL_THRESHOLD", 0.1)
    store = memory.MemoryStore(str(tmp_path / "m.sqlite3"))
    store.add("User is learning AI agents")

    def responder(messages, format=None, **kw):
        if format:
            return reply(json.dumps({"facts": ["User lives in Tampa"]}))
        assert "learning AI agents" in messages[0]["content"]  # memory injected into system prompt
        return reply("Try the MCP app next.")

    fake_ollama.responder = responder
    chat = memory.MemoryChat(store)
    answer, recalled, saved = chat.send("I live in Tampa, what AI agents should I learn next?")
    assert answer == "Try the MCP app next." and recalled and saved == ["User lives in Tampa"]


# ------------------------------------------------------------ folder watcher
def test_watcher_summarizes_once(fake_ollama, tmp_path):
    fake_ollama.responder = lambda **kw: reply(json.dumps({
        "title": "Sprint notes", "summary": "Planning for sprint 12.",
        "key_points": ["Ship login", "Fix Kafka lag"], "action_items": ["Email QA"]}))
    inbox, out = tmp_path / "inbox", tmp_path / "out"
    inbox.mkdir()
    (inbox / "notes.md").write_text("Sprint 12 planning: ship login, fix Kafka lag, email QA.")
    (inbox / "image.png").write_bytes(b"\x89PNG")

    target = watcher.process(inbox / "notes.md", out)
    assert target and "- [ ] Email QA" in target.read_text()
    assert watcher.process(inbox / "image.png", out) is None       # unsupported type skipped
    assert watcher.process(inbox / "notes.md", out) is None        # already summarized
    assert (out / "DIGEST.md").read_text().count("Sprint notes") == 1
