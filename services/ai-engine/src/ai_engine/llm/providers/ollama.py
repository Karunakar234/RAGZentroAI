"""Ollama adapter (native API: /api/tags, /api/show, /api/chat, /api/embed).

Capabilities come from /api/show ("completion", "tools", "vision", "thinking", "embedding").
For models that can "think", we request think=false: hidden reasoning is never shown to users,
and on small models it would consume the token budget before any answer is produced.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from ai_engine.llm.accounting import FREE, Price
from ai_engine.llm.errors import ProviderError
from ai_engine.llm.providers.base import ProviderKind, open_stream, translate_errors
from ai_engine.llm.types import (
    Capabilities,
    ChatMessage,
    EmbeddingResult,
    ModelInfo,
    ProviderChatResult,
    StreamDelta,
    StreamEnd,
    StreamItem,
    Usage,
)


def _usage(payload: dict[str, Any]) -> Usage | None:
    p, c = payload.get("prompt_eval_count"), payload.get("eval_count")
    if isinstance(p, int) and isinstance(c, int):
        return Usage(p, c, estimated=False)
    return None


class OllamaProvider:
    kind: ProviderKind = "ollama"
    local = True

    def __init__(
        self, name: str, base_url: str, client: httpx.AsyncClient, cache_seconds: float = 60
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self._client = client
        self._cache_seconds = cache_seconds
        self._caps: dict[str, tuple[float, Capabilities, int | None]] = {}

    def price(self, model: str) -> Price | None:
        return FREE  # runs on your own hardware: no per-token API cost

    async def _show(self, model: str) -> tuple[Capabilities, int | None]:
        cached = self._caps.get(model)
        if cached and time.monotonic() - cached[0] < self._cache_seconds:
            return cached[1], cached[2]

        async def call() -> dict[str, Any]:
            r = await self._client.post(f"{self.base_url}/api/show", json={"model": model})
            return dict(r.raise_for_status().json())

        data = await translate_errors(call)
        caps_list = data.get("capabilities")
        caps = set(caps_list) if isinstance(caps_list, list) else {"completion"}
        context = next(
            (
                v
                for k, v in (data.get("model_info") or {}).items()
                if k.endswith(".context_length") and isinstance(v, int)
            ),
            None,
        )
        result = Capabilities(
            chat="completion" in caps,
            streaming="completion" in caps,
            embeddings="embedding" in caps,
            tools="tools" in caps,
            vision="vision" in caps,
            thinking="thinking" in caps,
        )
        self._caps[model] = (time.monotonic(), result, context)
        return result, context

    async def list_models(self) -> list[ModelInfo]:
        async def call() -> dict[str, Any]:
            r = await self._client.get(f"{self.base_url}/api/tags")
            return dict(r.raise_for_status().json())

        names = [
            m["name"]
            for m in (await translate_errors(call)).get("models", [])
            if isinstance(m.get("name"), str)
        ]
        shown = await asyncio.gather(*(self._show(n) for n in names), return_exceptions=True)
        models = []
        for n, s in zip(names, shown, strict=True):
            caps, ctx = s if not isinstance(s, BaseException) else (Capabilities(), None)
            models.append(
                ModelInfo(
                    id=f"{self.name}/{n}",
                    provider=self.name,
                    name=n,
                    capabilities=caps,
                    context_length=ctx,
                    local=True,
                )
            )
        return models

    async def _body(
        self,
        model: str,
        messages: list[ChatMessage],
        temperature: float | None,
        max_tokens: int | None,
        stream: bool,
    ) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if temperature is not None:
            options["temperature"] = temperature
        if max_tokens is not None:
            options["num_predict"] = max_tokens
        body: dict[str, Any] = {
            "model": model,
            "messages": [m.model_dump(exclude_none=True) for m in messages],  # Ollama takes "images" as is
            "stream": stream,
            "options": options,
        }
        try:
            caps, _ = await self._show(model)
            if caps.thinking:
                body["think"] = False
        except ProviderError:
            pass  # capability lookup is best-effort; /api/chat reports real errors
        return body

    async def chat(
        self, model: str, messages: list[ChatMessage], *, temperature: float | None, max_tokens: int | None
    ) -> ProviderChatResult:
        body = await self._body(model, messages, temperature, max_tokens, stream=False)

        async def call() -> dict[str, Any]:
            r = await self._client.post(f"{self.base_url}/api/chat", json=body)
            return dict(r.raise_for_status().json())

        data = await translate_errors(call)
        content = (data.get("message") or {}).get("content") or ""
        return ProviderChatResult(content, _usage(data), data.get("done_reason"))

    async def stream(
        self, model: str, messages: list[ChatMessage], *, temperature: float | None, max_tokens: int | None
    ) -> AsyncIterator[StreamItem]:
        body = await self._body(model, messages, temperature, max_tokens, stream=True)
        async with open_stream(self._client, "POST", f"{self.base_url}/api/chat", json=body) as response:
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                try:
                    chunk = json.loads(line)
                except ValueError as exc:
                    raise ProviderError("The model provider returned an unreadable stream.") from exc
                if "error" in chunk:
                    raise ProviderError("The model provider reported an error while generating.")
                piece = (chunk.get("message") or {}).get("content") or ""
                if piece:
                    yield StreamDelta(piece)
                if chunk.get("done"):
                    yield StreamEnd(_usage(chunk), chunk.get("done_reason"))
                    return
        raise ProviderError("The model provider ended the stream unexpectedly.")

    async def embed(self, model: str, texts: list[str]) -> EmbeddingResult:
        async def call() -> dict[str, Any]:
            r = await self._client.post(f"{self.base_url}/api/embed", json={"model": model, "input": texts})
            return dict(r.raise_for_status().json())

        data = await translate_errors(call)
        vectors = data.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise ProviderError("The model provider returned an unexpected embedding response.")
        prompt = data.get("prompt_eval_count")
        usage = Usage(prompt, 0, estimated=False) if isinstance(prompt, int) else None
        return EmbeddingResult(vectors, usage)
