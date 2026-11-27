"""Chat that remembers you across restarts.  Run:  python main.py

Commands:
  /memories       list everything remembered
  /forget <id>    delete one memory
  exit            quit (memories persist in memory.sqlite3)
"""
from pathlib import Path

from memory import MODEL, MemoryChat, MemoryStore


def main() -> None:
    store = MemoryStore(str(Path(__file__).parent / "memory.sqlite3"))
    chat = MemoryChat(store)
    print(f"Memory chat · {MODEL} · {len(store.list())} memories loaded")
    print("Tell it about yourself, quit, restart, and ask 'what do you know about me?'\n")
    while True:
        q = input("You: ").strip()
        if not q:
            continue
        if q.lower() in {"exit", "quit"}:
            break
        if q == "/memories":
            for mid, text in store.list() or [(0, "(none)")]:
                print(f"  [{mid}] {text}")
            continue
        if q.startswith("/forget"):
            parts = q.split()
            ok = len(parts) == 2 and parts[1].isdigit() and store.forget(int(parts[1]))
            print("  forgotten" if ok else "  usage: /forget <id>")
            continue

        reply, recalled, saved = chat.send(q)
        if recalled:
            print(f"  🧠 recalled: {recalled}")
        print("AI:", reply)
        for fact in saved:
            print(f"  💾 remembered: {fact}")
        print()


if __name__ == "__main__":
    main()
