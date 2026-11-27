"""
Ollama agent that uses tools from ANY MCP server.

The trick is a small adapter:
    MCP tool  (name, description, input_schema)
        └──► Ollama tool  {"type": "function", "function": {name, description, parameters}}
    Ollama tool_call ──► client.call_tool(name, args) ──► text result ──► back to the model

Nothing in this file is specific to notes. Point SERVER_COMMAND at a different
MCP server (filesystem, GitHub, a database...) and the agent gets those tools.

Run:  python agent.py
"""
import asyncio
import os
import sys
from pathlib import Path

import ollama
from mcp import Client, StdioServerParameters

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
MAX_STEPS = 8
# env: by default MCP starts servers with a minimal environment; pass ours so NOTES_FILE etc. reach it.
SERVER = StdioServerParameters(command=sys.executable, args=[str(Path(__file__).parent / "notes_server.py")],
                               env=dict(os.environ))


def mcp_to_ollama_tools(mcp_tools) -> list[dict]:
    """Convert MCP tool definitions to the JSON format Ollama expects."""
    return [
        {"type": "function",
         "function": {"name": t.name, "description": t.description or "", "parameters": t.input_schema}}
        for t in mcp_tools
    ]


def result_text(result) -> str:
    """Flatten an MCP CallToolResult into plain text for the model."""
    text = "\n".join(getattr(block, "text", str(block)) for block in result.content)
    return f"Error: {text}" if result.is_error else text


async def run_turn(client: Client, tools: list[dict], messages: list, verbose: bool = True) -> str:
    """One user turn of the agent loop, calling MCP tools as needed."""
    for _ in range(MAX_STEPS):
        # ollama.chat is synchronous; run it in a thread so we don't block the event loop.
        response = await asyncio.to_thread(ollama.chat, model=MODEL, messages=messages, tools=tools)
        msg = response.message
        messages.append(msg)
        if not msg.tool_calls:
            return msg.content
        for call in msg.tool_calls:
            args = call.function.arguments or {}
            if verbose:
                print(f"  🔌 MCP → {call.function.name}({args})")
            result = result_text(await client.call_tool(call.function.name, args))
            messages.append({"role": "tool", "tool_name": call.function.name, "content": result})
    return "Stopped after too many steps."


async def main() -> None:
    async with Client(SERVER) as client:
        tools = mcp_to_ollama_tools((await client.list_tools()).tools)
        print(f"Connected to MCP server. Tools: {[t['function']['name'] for t in tools]}")
        print("Try: 'Save a note called Interview prep: review Kafka partitions and Spring Security, tag it work'")
        print("     'What notes do I have about Kafka?'\n")
        messages = [{"role": "system", "content":
                     "You are a helpful notes assistant. Use the tools to manage the user's notes. "
                     "Confirm what you did in one short sentence."}]
        while True:
            q = (await asyncio.to_thread(input, "You: ")).strip()
            if q.lower() in {"exit", "quit"}:
                break
            if q:
                messages.append({"role": "user", "content": q})
                print("AI:", await run_turn(client, tools, messages), "\n")


if __name__ == "__main__":
    asyncio.run(main())
