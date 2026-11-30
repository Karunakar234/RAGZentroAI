"""Test doubles: in-memory stores and fake LLM HTTP servers (Ollama + OpenAI dialects).

The fake servers sit behind httpx.MockTransport, so the REAL adapters, registry and service run
against them. Nothing in ai_engine is mocked.
"""

import dataclasses
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx

from ai_engine.llm.providers.base import ProviderKind
from ai_engine.llm.stores import DuplicateProvider, ProviderRecord, UsageRecord


class FakeStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, list[ProviderRecord]] = {}

    async def list(self, org: UUID) -> list[ProviderRecord]:
        return list(self.rows.get(org, []))

    async def create(
        self,
        org: UUID,
        *,
        name: str,
        kind: ProviderKind,
        base_url: str,
        ciphertext: bytes | None,
        nonce: bytes | None,
        hint: str | None,
        pricing: dict[str, Any],
    ) -> ProviderRecord:
        if any(r.name == name for r in self.rows.get(org, [])):
            raise DuplicateProvider(name)
        rec = ProviderRecord(
            uuid.uuid4(), name, kind, base_url, ciphertext, nonce, hint, True, pricing, datetime.now(UTC)
        )
        self.rows.setdefault(org, []).append(rec)
        return rec

    async def delete(self, org: UUID, provider_id: UUID) -> bool:
        before = len(self.rows.get(org, []))
        self.rows[org] = [r for r in self.rows.get(org, []) if r.id != provider_id]
        return len(self.rows[org]) < before

    async def update(self, org: UUID, provider_id: UUID, fields: dict[str, Any]) -> ProviderRecord | None:
        rows = self.rows.get(org, [])
        for i, r in enumerate(rows):
            if r.id == provider_id:
                rows[i] = dataclasses.replace(r, **fields)
                return rows[i]
        return None


class FakeSink:
    def __init__(self) -> None:
        self.records: list[tuple[UUID, UsageRecord]] = []

    async def record(self, org: UUID, record: UsageRecord) -> None:
        self.records.append((org, record))

    async def summary(self, org: UUID, days: int) -> list[dict[str, Any]]:
        return []


Handler = Callable[[httpx.Request], httpx.Response]


def hashed_embedding(text: str, dim: int) -> list[float]:
    """Deterministic bag-of-words embedding: texts sharing words get similar vectors."""
    import hashlib
    import math

    vec = [0.0] * dim
    for word in text.lower().split():
        h = int.from_bytes(hashlib.sha256(word.strip(".,:;!?()").encode()).digest()[:8], "big")
        vec[h % dim] += 1.0 if (h >> 32) & 1 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def ollama_server(
    *,
    models: list[str] | None = None,
    reply: str = "Hello from Ollama",
    fail: int | None = None,
    thinking_models: tuple[str, ...] = (),
    embed_dim: int | None = None,
    embed_fail_times: int = 0,
    embed_dims: dict[str, int] | None = None,
) -> Handler:
    """A minimal Ollama: /api/tags, /api/show, /api/chat (json + ndjson stream), /api/embed."""
    models = models if models is not None else ["qwen3:8b", "nomic-embed-text"]
    seen: list[dict[str, Any]] = []
    embed_failures = [embed_fail_times]

    def handler(request: httpx.Request) -> httpx.Response:
        if fail is not None:
            return httpx.Response(fail, json={"error": "secret upstream detail"})
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m} for m in models]})
        if path == "/api/show":
            name = body["model"]
            if name not in models:
                return httpx.Response(404, json={"error": "model not found"})
            caps = ["embedding"] if "embed" in name else ["completion", "tools"]
            if name in thinking_models:
                caps.append("thinking")
            return httpx.Response(
                200, json={"capabilities": caps, "model_info": {"qwen3.context_length": 40960}}
            )
        if path == "/api/chat":
            seen.append(body)
            if body["model"] not in models:
                return httpx.Response(404, json={"error": "model not found"})
            if not body.get("stream"):
                return httpx.Response(
                    200,
                    json={
                        "message": {"role": "assistant", "content": reply},
                        "done": True,
                        "done_reason": "stop",
                        "prompt_eval_count": 11,
                        "eval_count": 7,
                    },
                )
            words = reply.split(" ")
            lines = [
                json.dumps({"message": {"content": w + (" " if i < len(words) - 1 else "")}, "done": False})
                for i, w in enumerate(words)
            ]
            lines.append(
                json.dumps(
                    {
                        "message": {"content": ""},
                        "done": True,
                        "done_reason": "stop",
                        "prompt_eval_count": 11,
                        "eval_count": len(words),
                    }
                )
            )
            return httpx.Response(200, content="\n".join(lines) + "\n")
        if path == "/api/embed":
            if body["model"] not in models:
                return httpx.Response(404, json={"error": "model not found"})
            if embed_failures[0] > 0:
                embed_failures[0] -= 1
                return httpx.Response(503, json={"error": "loading model"})
            dim = (embed_dims or {}).get(body["model"], embed_dim)
            vecs = [hashed_embedding(t, dim) if dim else [0.1, 0.2, 0.3] for t in body["input"]]
            return httpx.Response(200, json={"embeddings": vecs, "prompt_eval_count": 5})
        return httpx.Response(404)

    handler.seen = seen  # type: ignore[attr-defined]
    handler.embed_failures = embed_failures  # type: ignore[attr-defined]
    return handler


def openai_server(
    *,
    api_key: str = "sk-test-123456789",
    models: list[str] | None = None,
    reply: str = "Hello from the cloud",
    usage: bool = True,
    fail: int | None = None,
) -> Handler:
    """A minimal OpenAI-compatible API under /v1: /models, /chat/completions (json + SSE), /embeddings."""
    models = models if models is not None else ["gpt-mini", "text-embedding-small"]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != f"Bearer {api_key}":
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        if fail is not None:
            return httpx.Response(fail, json={"error": {"message": "secret upstream detail"}})
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": m} for m in models]})
        if path == "/v1/chat/completions":
            if body["model"] not in models:
                return httpx.Response(404, json={"error": {"message": "no such model"}})
            u = {"prompt_tokens": 20, "completion_tokens": 4, "total_tokens": 24}
            if not body.get("stream"):
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {"message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}
                        ],
                        **({"usage": u} if usage else {}),
                    },
                )
            events = [
                {"choices": [{"delta": {"content": w + " "}, "finish_reason": None}]}
                for w in reply.split(" ")
            ]
            events.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
            if usage:
                events.append({"choices": [], "usage": u})
            sse = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
            return httpx.Response(
                200, content=": keep-alive\n\n" + sse, headers={"content-type": "text/event-stream"}
            )
        if path == "/v1/embeddings":
            return httpx.Response(
                200,
                json={
                    "data": [{"index": i, "embedding": [1.0, 0.0]} for i, _ in enumerate(body["input"])],
                    "usage": {"prompt_tokens": 3, "total_tokens": 3},
                },
            )
        return httpx.Response(404)

    return handler


def router(routes: dict[str, Handler]) -> httpx.MockTransport:
    """Dispatch by host, e.g. {"ollama.local": ollama_server(), "api.cloud.test": openai_server()}."""

    def dispatch(request: httpx.Request) -> httpx.Response:
        h = routes.get(request.url.host)
        if h is None:
            raise httpx.ConnectError("connection refused", request=request)
        return h(request)

    return httpx.MockTransport(dispatch)
