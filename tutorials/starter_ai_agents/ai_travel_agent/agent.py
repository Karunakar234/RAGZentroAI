"""
Travel agent logic (UI-free, so it can be tested and reused).

Same agent loop as foundations/02, with a real tool: web search.
The model decides what to search for, reads the results, and then writes
a day-by-day itinerary.
"""
import json
import os
from typing import Callable

import ollama

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
MAX_STEPS = 10


def web_search(query: str, max_results: int = 5) -> str:
    """Search the web (DuckDuckGo) and return titles, links and snippets.

    Args:
        query: What to search for, e.g. 'best things to do in Lisbon in March'.
        max_results: How many results to return (1-8).
    """
    from ddgs import DDGS  # imported lazily so tests don't need network

    try:
        results = DDGS().text(query, max_results=max(1, min(int(max_results), 8)))
    except Exception as exc:
        return f"Search failed: {exc}"
    if not results:
        return "No results."
    return "\n\n".join(f"[{r.get('title')}]({r.get('href')})\n{r.get('body')}" for r in results)


SYSTEM_PROMPT = """You are an expert travel planner.
Process:
1. Use web_search 2-4 times to research the destination: top sights, food, neighborhoods to stay in, getting around, and anything seasonal for the travel month.
2. Then write the final plan in Markdown:
   - A short overview (best area to stay, how to get around, budget notes)
   - '## Day N' sections with Morning / Afternoon / Evening
   - A 'Sources' list with the links you actually used
Be realistic about travel times. Respect the traveler's budget and interests."""


def plan_trip(
    destination: str,
    days: int,
    month: str,
    budget: str,
    interests: str,
    on_tool_call: Callable[[str, dict, str], None] | None = None,
) -> str:
    """Run the agent and return a Markdown itinerary.

    on_tool_call(name, args, result) lets the UI show what the agent is doing.
    """
    request = (
        f"Plan a {days}-day trip to {destination} in {month}. "
        f"Budget: {budget}. Interests: {interests or 'a bit of everything'}."
    )
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": request}]

    for _ in range(MAX_STEPS):
        msg = ollama.chat(model=MODEL, messages=messages, tools=[web_search]).message
        messages.append(msg)
        if not msg.tool_calls:
            return msg.content
        for call in msg.tool_calls:
            args = call.function.arguments or {}
            try:
                result = web_search(**args) if call.function.name == "web_search" else "Unknown tool"
            except Exception as exc:
                result = f"Error: {exc}"
            if on_tool_call:
                on_tool_call(call.function.name, args, result)
            messages.append({"role": "tool", "tool_name": call.function.name, "content": result})

    # Out of steps: ask for the best answer with what it has, tools disabled.
    messages.append({"role": "user", "content": "Write the final itinerary now using what you found."})
    return ollama.chat(model=MODEL, messages=messages).message.content


if __name__ == "__main__":
    print(plan_trip("Lisbon", 3, "March", "mid-range", "food, history",
                    on_tool_call=lambda n, a, r: print(f"🔎 {n}({json.dumps(a)})")))
