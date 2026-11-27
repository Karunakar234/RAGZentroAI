# 🔌 Notes MCP Agent

Build your own **MCP server** (a notes store) and connect a **local Ollama model** to it.

```bash
pip install -r requirements.txt
python agent.py
```
The agent starts `notes_server.py` as a subprocess and talks to it over MCP. Notes are saved in `notes_data/notes.json`.

## How it works
```
 you ──► agent.py (Ollama) ──MCP over stdio──► notes_server.py
                │  list_tools()  ◄──────────────  add_note, list_notes, search_notes, delete_note
                │  call_tool()   ──────────────►  runs the Python function
```
- **notes_server.py**: each `@server.tool()` function becomes an MCP tool. Its docstring and type hints become the schema. It also exposes one **resource** (`notes://all`), which is read-only data.
- **agent.py**: `mcp_to_ollama_tools()` converts the MCP schemas into Ollama's tool format. The rest is the usual agent loop, except tool calls go to `client.call_tool()`.

> Uses MCP Python SDK **v2**. If you're reading v1 tutorials, `FastMCP` is now `MCPServer` (`from mcp.server.mcpserver import MCPServer`).

## Use the same server from other apps
Because it's standard MCP, you can add this server to Claude Desktop, Claude Code, or VS Code by pointing their MCP config at `python /full/path/notes_server.py`.

## Try it yourself
- Add a `summarize_notes(tag)` tool.
- Swap the JSON file for SQLite.
- Connect `agent.py` to a *different* MCP server, like the official filesystem server, without changing the agent code.
