"""
Long-term memory for a chatbot
==============================
Chat history (foundations/01) is short-term memory: it vanishes when the
program stops and eventually overflows the context window.

Long-term memory works like this:
  WRITE  after each user message, the LLM extracts durable facts
         ("User is a Java developer", "User prefers short answers"),
         each fact is embedded and stored in SQLite.
  READ   before answering, embed the new message, fetch the most similar
         memories, and put them in the system prompt.

Only the RELEVANT memories go into the prompt, so this scales to thousands of facts.
"""
import datetime as dt
import json
import os
import sqlite3

import numpy as np
import ollama
from pydantic import BaseModel, Field

MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
DUPLICATE_THRESHOLD = 0.92  # this similar to an existing memory -> skip it
RECALL_THRESHOLD = 0.45     # below this similarity a memory isn't relevant enough to recall


def _embed(text: str) -> np.ndarray:
    v = np.array(ollama.embed(model=EMBED_MODEL, input=[text]).embeddings[0], dtype=float)
    return v / np.linalg.norm(v)


class Facts(BaseModel):
    facts: list[str] = Field(description="Durable facts about the user worth remembering long-term. Empty if none.")


EXTRACT_PROMPT = """Extract durable facts about the USER from their message: identity, job, skills,
goals, preferences, projects, people in their life. Write each as a short third-person
sentence ("User works at ..."). Ignore questions, small talk and temporary details.
Return an empty list if there is nothing worth remembering long-term.

User message: {message}"""


class MemoryStore:
    def __init__(self, path: str = "memory.sqlite3"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS memories (id INTEGER PRIMARY KEY, text TEXT, embedding TEXT, created TEXT)")

    def _all(self) -> list[tuple[int, str, np.ndarray]]:
        rows = self.db.execute("SELECT id, text, embedding FROM memories").fetchall()
        return [(i, t, np.array(json.loads(e))) for i, t, e in rows]

    def add(self, text: str) -> bool:
        """Store a memory unless a near-duplicate already exists. Returns True if stored."""
        vec = _embed(text)
        if any(float(vec @ v) >= DUPLICATE_THRESHOLD for _, _, v in self._all()):
            return False
        self.db.execute("INSERT INTO memories (text, embedding, created) VALUES (?, ?, ?)",
                        (text, json.dumps(vec.tolist()), dt.datetime.now().isoformat(timespec="seconds")))
        self.db.commit()
        return True

    def recall(self, query: str, k: int = 5) -> list[str]:
        q = _embed(query)
        scored = sorted(((float(q @ v), t) for _, t, v in self._all()), reverse=True)
        return [t for s, t in scored[:k] if s >= RECALL_THRESHOLD]

    def list(self) -> list[tuple[int, str]]:
        return self.db.execute("SELECT id, text FROM memories ORDER BY id").fetchall()

    def forget(self, memory_id: int) -> bool:
        cur = self.db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        self.db.commit()
        return cur.rowcount > 0


def extract_facts(message: str) -> list[str]:
    resp = ollama.chat(model=MODEL, messages=[{"role": "user", "content": EXTRACT_PROMPT.format(message=message)}],
                       format=Facts.model_json_schema(), options={"temperature": 0})
    return Facts.model_validate_json(resp.message.content).facts


class MemoryChat:
    def __init__(self, store: MemoryStore, window: int = 10):
        self.store = store
        self.history: list[dict] = []  # short-term memory (recent turns only)
        self.window = window

    def send(self, message: str) -> tuple[str, list[str], list[str]]:
        """Returns (reply, recalled_memories, newly_saved_memories)."""
        recalled = self.store.recall(message)
        system = "You are a helpful personal assistant."
        if recalled:
            system += "\nThings you know about the user (use when relevant, don't recite them):\n" + \
                      "\n".join(f"- {m}" for m in recalled)
        self.history.append({"role": "user", "content": message})
        messages = [{"role": "system", "content": system}] + self.history[-self.window:]
        reply = ollama.chat(model=MODEL, messages=messages).message.content
        self.history.append({"role": "assistant", "content": reply})

        saved = [f for f in extract_facts(message) if self.store.add(f)]
        return reply, recalled, saved
