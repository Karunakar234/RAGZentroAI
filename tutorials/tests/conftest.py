"""
Shared test helpers.

The tests never call a real model. `fake_ollama` replaces ollama.chat and
ollama.embed with deterministic fakes, so the whole suite runs in seconds
on any machine (including GitHub Actions) and tests OUR code: the agent
loops, tool dispatch, parsing, storage and graph routing.
"""
import hashlib
import importlib.util
import re
import sys
from pathlib import Path

import numpy as np
import ollama
import pytest
from ollama import ChatResponse, EmbedResponse, Message

ROOT = Path(__file__).resolve().parent.parent


def load_app_module(relative_path: str, module_name: str):
    """Import an app file by path (apps aren't packages and reuse names like agent.py)."""
    path = ROOT / relative_path
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(module_name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(path.parent))


def reply(content: str = "", tool_calls: list[tuple[str, dict]] | None = None) -> ChatResponse:
    """Build a ChatResponse like Ollama returns. tool_calls = [(name, args), ...]."""
    calls = [Message.ToolCall(function=Message.ToolCall.Function(name=n, arguments=a)) for n, a in (tool_calls or [])]
    return ChatResponse(model="fake", done=True, message=Message(role="assistant", content=content, tool_calls=calls or None))


def fake_vector(text: str, dims: int = 128) -> list[float]:
    """Bag-of-words hashing 'embedding': texts sharing words get similar vectors."""
    v = np.zeros(dims)
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        v[int(hashlib.md5(word.encode()).hexdigest(), 16) % dims] += 1.0
    v[0] += 0.01  # avoid all-zero vectors
    return (v / np.linalg.norm(v)).tolist()


def text_of(messages) -> str:
    """Concatenate all message contents (dicts or Message objects) for easy matching."""
    out = []
    for m in messages:
        out.append((m.get("content") if isinstance(m, dict) else m.content) or "")
    return "\n".join(out)


class FakeOllama:
    def __init__(self):
        self.responder = lambda **kw: reply("ok")
        self.calls: list[dict] = []

    def chat(self, model="", messages=None, **kwargs):
        kwargs["messages"] = list(messages or [])
        self.calls.append(kwargs)
        return self.responder(**kwargs)

    def embed(self, model="", input="", **kwargs):
        texts = [input] if isinstance(input, str) else list(input)
        return EmbedResponse(model="fake", embeddings=[fake_vector(t) for t in texts])


@pytest.fixture
def fake_ollama(monkeypatch) -> FakeOllama:
    fake = FakeOllama()
    monkeypatch.setattr(ollama, "chat", fake.chat)
    monkeypatch.setattr(ollama, "embed", fake.embed)
    return fake
