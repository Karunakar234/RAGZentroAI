# 01 · Hello Ollama

A terminal chat with a local model, about 60 lines of code.

```bash
pip install -r requirements.txt
python main.py
```

## How it works
```
messages = [system, user1, assistant1, user2, ...]
          └──────── sent in full on every call ───────┘
```
The model has no memory. Each turn, the whole `messages` list goes back to `ollama.chat()`. Type `reset` and the history is cleared, so the model "forgets" everything.

## Try it yourself
- Change `SYSTEM_PROMPT` to make it answer like a pirate, or only in JSON.
- Set `stream=False` in `ask()` and notice that you now wait for the full reply.
- Add a `/model qwen3:4b` command that switches models mid-chat.
- Print `len(str(messages))` each turn and watch the history grow. That growth is why context windows matter.
