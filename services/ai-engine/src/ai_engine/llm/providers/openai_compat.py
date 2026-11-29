"""OpenAI-compatible adapter (/models, /chat/completions, /embeddings).

Works with any server that speaks the OpenAI REST dialect: OpenAI, Groq, DeepSeek, OpenRouter,
Mistral, xAI, Together, LM Studio, vLLM… `base_url` includes the version path, e.g.
"https://api.groq.com/openai/v1" or "http://localhost:1234/v1".
"""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from ai_engine.llm.accounting import Price, price_for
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

EMBEDDING_HINTS = ("embed", "embedding")


def _usage(payload: Any) -> Usage | None:
    if not isinstance(payload, dict):
        return None
    p, c = payload.get("prompt_tokens"), payload.get("completion_tokens", 0)
    if isinstance(p, int) and isinstance(c, int):
        return Usage(p, c, estimated=False)
    return None


class OpenAICompatibleProvider:
    kind: ProviderKind = "openai_compatible"

    def __init__(
        self,
        name: str,
        base_url: str,
        client: httpx.AsyncClient,
        api_key: str | None = None,
        pricing: dict[str, Any] | None = None,
        local: bool = False,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self._client = client
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._pricing = pricing or {}
        self.local = local

    def __repr__(self) -> str:  # never include the key
        return f"OpenAICompatibleProvider(name={self.name!r}, base_url={self.base_url!r})"

    def price(self, model: str) -> Price | None:
        return price_for(self._pricing, model)

    async def list_models(self) -> list[ModelInfo]:
        async def call() -> dict[str, Any]:
            r = await self._client.get(f"{self.base_url}/models", headers=self._headers)
            return dict(r.raise_for_status().json())

        data = (await translate_errors(call)).get("data", [])
        models = []
        for m in data if isinstance(data, list) else []:
            mid = m.get("id") if isinstance(m, dict) else None
            if not isinstance(mid, str):
                continue
            is_embed = any(h in mid.lower() for h in EMBEDDING_HINTS)
            caps = Capabilities(chat=not is_embed, streaming=not is_embed, embeddings=is_embed)
            ctx = m.get("context_length") or m.get("context_window")
            models.append(
                ModelInfo(
                    id=f"{self.name}/{mid}",
                    provider=self.name,
                    name=mid,
                    capabilities=caps,
                    context_length=ctx if isinstance(ctx, int) else None,
                    local=self.local,
                )
            )
        return models

    def _body(
        self,
        model: str,
        messages: list[ChatMessage],
        temperature: float | None,
        max_tokens: int | None,
        stream: bool,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model,
            "messages": [_message(m) for m in messages],
            "stream": stream,
        }
        if temperature is not None:
            body["temperature"] = temperature
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if stream:
            body["stream_options"] = {"include_usage": True}
        return body

    async def chat(
        self, model: str, messages: list[ChatMessage], *, temperature: float | None, max_tokens: int | None
    ) -> ProviderChatResult:
        body = self._body(model, messages, temperature, max_tokens, stream=False)

        async def call() -> dict[str, Any]:
            r = await self._client.post(f"{self.base_url}/chat/completions", json=body, headers=self._headers)
            return dict(r.raise_for_status().json())

        data = await translate_errors(call)
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("The model provider returned no choices.")
        message = choices[0].get("message") or {}
        return ProviderChatResult(
            message.get("content") or "", _usage(data.get("usage")), choices[0].get("finish_reason")
        )

    async def stream(
        self, model: str, messages: list[ChatMessage], *, temperature: float | None, max_tokens: int | None
    ) -> AsyncIterator[StreamItem]:
        body = self._body(model, messages, temperature, max_tokens, stream=True)
        usage: Usage | None = None
        finish: str | None = None
        async with open_stream(
            self._client, "POST", f"{self.base_url}/chat/completions", json=body, headers=self._headers
        ) as response:
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue  # blank lines, comments (":"), "event:" lines
                payload = line[5:].strip()
                if payload == "[DONE]":
                    yield StreamEnd(usage, finish)
                    return
                try:
                    chunk = json.loads(payload)
                except ValueError as exc:
                    raise ProviderError("The model provider returned an unreadable stream.") from exc
                if isinstance(chunk, dict) and "error" in chunk:
                    raise ProviderError("The model provider reported an error while generating.")
                usage = _usage(chunk.get("usage")) or usage
                for choice in chunk.get("choices") or []:
                    piece = (choice.get("delta") or {}).get("content")
                    if piece:
                        yield StreamDelta(piece)
                    finish = choice.get("finish_reason") or finish
        # Some servers close the stream without "[DONE]": treat a clean close after a finish as done.
        if finish is not None:
            yield StreamEnd(usage, finish)
            return
        raise ProviderError("The model provider ended the stream unexpectedly.")

    async def embed(self, model: str, texts: list[str]) -> EmbeddingResult:
        async def call() -> dict[str, Any]:
            r = await self._client.post(
                f"{self.base_url}/embeddings", json={"model": model, "input": texts}, headers=self._headers
            )
            return dict(r.raise_for_status().json())

        data = await translate_errors(call)
        items = sorted(
            (d for d in data.get("data", []) if isinstance(d, dict)), key=lambda d: d.get("index", 0)
        )
        vectors = [d.get("embedding") for d in items]
        if len(vectors) != len(texts) or not all(isinstance(v, list) for v in vectors):
            raise ProviderError("The model provider returned an unexpected embedding response.")
        u = _usage({**(data.get("usage") or {}), "completion_tokens": 0}) if data.get("usage") else None
        return EmbeddingResult(vectors, u)  # type: ignore[arg-type]

    async def rerank(self, model: str, query: str, documents: list[str]) -> tuple[list[float], Usage | None]:
        """Cross-encoder reranking via the widely implemented `/rerank` endpoint (Jina, Cohere v2, vLLM,
        Hugging Face TEI, llama.cpp server). Returns one relevance score per document, in input order."""

        async def call() -> dict[str, Any]:
            r = await self._client.post(
                f"{self.base_url}/rerank",
                json={"model": model, "query": query, "documents": documents, "top_n": len(documents)},
                headers=self._headers,
            )
            return dict(r.raise_for_status().json())

        data = await translate_errors(call)
        results = data.get("results")
        scores: list[float | None] = [None] * len(documents)
        for item in results if isinstance(results, list) else []:
            if not isinstance(item, dict):
                continue
            idx, score = item.get("index"), item.get("relevance_score", item.get("score"))
            if isinstance(idx, int) and 0 <= idx < len(documents) and isinstance(score, int | float):
                scores[idx] = float(score)
        if any(s is None for s in scores):
            raise ProviderError("The model provider returned an unexpected rerank response.")
        usage = data.get("usage") or data.get("meta", {}).get("billed_units")
        tokens = usage.get("total_tokens") or usage.get("search_units") if isinstance(usage, dict) else None
        return [float(s) for s in scores if s is not None], (
            Usage(int(tokens), 0, estimated=False) if isinstance(tokens, int) else None
        )


def _message(m: ChatMessage) -> dict[str, Any]:
    """OpenAI chat format; images become `image_url` content parts with data URLs."""
    if not m.images:
        return m.text_only()
    parts: list[dict[str, Any]] = [{"type": "text", "text": m.content}]
    parts += [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img}"}} for img in m.images]
    return {"role": m.role, "content": parts}
