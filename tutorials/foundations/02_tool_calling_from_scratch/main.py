"""
02 - Tool calling from scratch (the agent loop)
===============================================
This is THE core idea behind every AI agent framework (LangGraph, CrewAI,
OpenAI Agents SDK, Google ADK...). Once you understand this loop, the
frameworks are just conveniences on top of it.

    ┌──────────────────────────────────────────────┐
    │ 1. send messages + tool definitions to model │
    │ 2. model replies with EITHER:                │
    │      a) final text  -> done                  │
    │      b) tool_calls  -> we run the functions, │
    │         append results as role="tool",       │
    │         and go back to step 1                │
    └──────────────────────────────────────────────┘

The model never runs code itself. It only *asks* for a tool to be run.
Your code decides whether to run it, which is also where safety checks belong.

Run:  python main.py
"""
import ast
import datetime as dt
import json
import operator
import os

import ollama

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
MAX_STEPS = 8  # safety valve: never loop forever


# ---------------------------------------------------------------------------
# Tools: plain Python functions. The Ollama SDK turns the type hints and
# docstring into a JSON schema the model can read, so write good docstrings!
# ---------------------------------------------------------------------------
def get_current_time(timezone_offset_hours: int = 0) -> str:
    """Get the current date and time.

    Args:
        timezone_offset_hours: Offset from UTC in hours, e.g. -5 for US Eastern (standard time).
    """
    tz = dt.timezone(dt.timedelta(hours=int(timezone_offset_hours)))
    return dt.datetime.now(tz).strftime("%A %Y-%m-%d %H:%M")


_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}


def _safe_eval(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_safe_eval(node.left), _safe_eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_safe_eval(node.operand))
    raise ValueError("Only numbers and + - * / ** % are allowed")


def calculator(expression: str) -> str:
    """Evaluate a math expression exactly. Use this for ANY arithmetic.

    Args:
        expression: A math expression like '(12.5 * 4) / 3' or '2 ** 10'.
    """
    # NEVER use eval() on model output. We parse it and allow only math.
    try:
        return str(_safe_eval(ast.parse(expression, mode="eval").body))
    except Exception as exc:  # report errors back so the model can retry
        return f"Error: {exc}"


def convert_units(value: float, from_unit: str, to_unit: str) -> str:
    """Convert between common units: km, miles, kg, lb, c (Celsius), f (Fahrenheit).

    Args:
        value: The number to convert.
        from_unit: Source unit (km, miles, kg, lb, c, f).
        to_unit: Target unit (km, miles, kg, lb, c, f).
    """
    value = float(value)  # small models sometimes send numbers as strings
    f, t = from_unit.lower(), to_unit.lower()
    conversions = {
        ("km", "miles"): lambda v: v * 0.621371,
        ("miles", "km"): lambda v: v / 0.621371,
        ("kg", "lb"): lambda v: v * 2.20462,
        ("lb", "kg"): lambda v: v / 2.20462,
        ("c", "f"): lambda v: v * 9 / 5 + 32,
        ("f", "c"): lambda v: (v - 32) * 5 / 9,
    }
    if (f, t) not in conversions:
        return f"Error: can't convert {from_unit} to {to_unit}"
    return f"{round(conversions[(f, t)](value), 3)} {to_unit}"


TOOLS = {fn.__name__: fn for fn in (get_current_time, calculator, convert_units)}


# ---------------------------------------------------------------------------
# The agent loop
# ---------------------------------------------------------------------------
def run_agent(question: str, verbose: bool = True) -> str:
    messages = [
        {"role": "system", "content": "You are a precise assistant. Use tools for time, math and unit conversion instead of guessing."},
        {"role": "user", "content": question},
    ]

    for step in range(1, MAX_STEPS + 1):
        response = ollama.chat(model=MODEL, messages=messages, tools=list(TOOLS.values()))
        msg = response.message
        messages.append(msg)  # keep the assistant turn (including its tool_calls) in history

        if not msg.tool_calls:  # (a) no tool requested -> this is the final answer
            return msg.content

        for call in msg.tool_calls:  # (b) run each requested tool
            name, args = call.function.name, call.function.arguments or {}
            fn = TOOLS.get(name)
            try:
                result = fn(**args) if fn else f"Error: unknown tool {name}"
            except Exception as exc:  # bad arguments -> tell the model so it can fix them
                result = f"Error calling {name}: {exc}"
            if verbose:
                print(f"  🔧 step {step}: {name}({json.dumps(args)}) -> {result}")
            messages.append({"role": "tool", "tool_name": name, "content": str(result)})

    return "Stopped: too many steps without a final answer."


def main() -> None:
    print(f"Agent using {MODEL}. Try: 'What is 15% of 2,340, and how many miles is 42 km?'\n")
    while True:
        q = input("You: ").strip()
        if q.lower() in {"exit", "quit"}:
            break
        if q:
            print("AI:", run_agent(q), "\n")


if __name__ == "__main__":
    main()
