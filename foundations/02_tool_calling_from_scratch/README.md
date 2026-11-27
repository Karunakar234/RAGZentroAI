# 02 · Tool calling from scratch

**The most important file in this repo.** Every agent framework is built on this loop.

```bash
pip install -r requirements.txt
python main.py
```
Ask: *"What is 15% of 2,340, and how many miles is 42 km?"* You'll see the 🔧 tool calls printed before the answer.

## How it works
1. You pass ordinary Python functions in `tools=[...]`. The Ollama SDK reads their type hints and docstrings and builds a JSON schema from them.
2. The model replies with either text (it's done) or `tool_calls` (please run these).
3. You run the functions, append each result as a `{"role": "tool"}` message, and call the model again.
4. You stop when there are no more tool calls, or after `MAX_STEPS`.

## Why the calculator doesn't use `eval()`
Model output is **untrusted input**. `calculator` parses the expression and allows only arithmetic. Apply the same rule to every tool you write.

## Try it yourself
- Add a `get_weather(city)` tool that returns fake data. Does the model use it?
- Make the docstring of `convert_units` vague and watch the model start misusing it.
- Set `MAX_STEPS = 1` and ask a two-part question. What happens?
- Add a confirmation prompt (`input("Run? y/n")`) before each tool runs. That's "human-in-the-loop".
