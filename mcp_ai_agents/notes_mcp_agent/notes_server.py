"""
A tiny MCP server that exposes a personal notes store.

MCP (Model Context Protocol) is an open standard for giving AI apps tools
and data. Write a server ONCE, and any MCP client can use it: Claude Desktop,
Claude Code, VS Code, Cursor, or our own Ollama agent (agent.py).

This file is a normal Python program that speaks MCP over stdin/stdout.
The client launches it as a subprocess.

Run standalone (for MCP Inspector or another client):  python notes_server.py
Uses the MCP Python SDK v2 (`MCPServer`, formerly called `FastMCP` in v1).
"""
import datetime as dt
import json
import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer

NOTES_FILE = Path(os.getenv("NOTES_FILE", Path(__file__).parent / "notes_data" / "notes.json"))

server = MCPServer("notes", instructions="A personal notes store: add, list, search and delete notes.")


def _load() -> dict[str, dict]:
    return json.loads(NOTES_FILE.read_text(encoding="utf-8")) if NOTES_FILE.exists() else {}


def _save(notes: dict[str, dict]) -> None:
    NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
    NOTES_FILE.write_text(json.dumps(notes, indent=2), encoding="utf-8")


@server.tool()
def add_note(title: str, content: str, tags: list[str] | None = None) -> str:
    """Create or overwrite a note.

    Args:
        title: Short unique title for the note.
        content: The note text.
        tags: Optional tags like ["work", "ideas"].
    """
    notes = _load()
    notes[title] = {"content": content, "tags": tags or [], "updated": dt.datetime.now().isoformat(timespec="minutes")}
    _save(notes)
    return f"Saved note '{title}'."


@server.tool()
def list_notes(tag: str | None = None) -> str:
    """List all note titles, optionally only those with a given tag.

    Args:
        tag: Only list notes with this tag.
    """
    notes = _load()
    rows = [f"- {t} (tags: {', '.join(n['tags']) or 'none'}, updated {n['updated']})"
            for t, n in notes.items() if not tag or tag in n["tags"]]
    return "\n".join(rows) or "No notes yet."


@server.tool()
def search_notes(query: str) -> str:
    """Find notes whose title, content or tags contain the query (case-insensitive).

    Args:
        query: Text to look for.
    """
    q = query.lower()
    hits = [f"## {t}\n{n['content']}" for t, n in _load().items()
            if q in t.lower() or q in n["content"].lower() or any(q in tag.lower() for tag in n["tags"])]
    return "\n\n".join(hits) or f"No notes match '{query}'."


@server.tool()
def delete_note(title: str) -> str:
    """Delete a note by its exact title.

    Args:
        title: Title of the note to delete.
    """
    notes = _load()
    if title not in notes:
        return f"No note titled '{title}'."
    del notes[title]
    _save(notes)
    return f"Deleted '{title}'."


@server.resource("notes://all")
def all_notes() -> str:
    """Every note as JSON (an MCP *resource*: read-only data, as opposed to a tool)."""
    return json.dumps(_load(), indent=2)


if __name__ == "__main__":
    server.run()  # stdio transport by default
