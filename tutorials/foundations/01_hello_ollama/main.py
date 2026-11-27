"""
01 - Hello Ollama
=================
The smallest useful LLM app: a chat loop in the terminal.

Key lessons:
  1. An LLM is STATELESS. It remembers nothing between calls.
     "Memory" in a chat is just *you* resending the full message list every time.
  2. Messages have roles: "system" (rules), "user" (you), "assistant" (the model).
  3. Streaming prints tokens as they're generated instead of waiting for the full reply.

Run:  python main.py
"""
import os

import ollama

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")

SYSTEM_PROMPT = (
    "You are a friendly, concise assistant. "
    "Answer in at most 3 short paragraphs unless asked for more."
)


def ask(messages: list[dict], stream: bool = True) -> str:
    """Send the whole conversation to the model and return its reply text."""
    if not stream:
        response = ollama.chat(model=MODEL, messages=messages)
        return response.message.content

    # With stream=True, ollama.chat returns an iterator of partial responses.
    reply = ""
    for chunk in ollama.chat(model=MODEL, messages=messages, stream=True):
        piece = chunk.message.content or ""
        print(piece, end="", flush=True)
        reply += piece
    print()
    return reply


def main() -> None:
    print(f"Chatting with {MODEL}. Type 'exit' to quit, 'reset' to clear history.\n")
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    while True:
        user_input = input("You: ").strip()
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            break
        if user_input.lower() == "reset":
            messages = messages[:1]  # keep only the system prompt
            print("(history cleared)\n")
            continue

        messages.append({"role": "user", "content": user_input})
        print("AI: ", end="")
        reply = ask(messages)
        # Append the reply so the model "remembers" it on the next turn.
        messages.append({"role": "assistant", "content": reply})
        print()


if __name__ == "__main__":
    main()
