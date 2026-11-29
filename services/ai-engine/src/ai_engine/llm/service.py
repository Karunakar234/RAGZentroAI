"""Chat/embedding orchestration: model routing, automatic fallback, streaming and usage accounting.

Fallback rule: the router moves to the next model only when a provider fails BEFORE producing
its first token (connection error, timeout, auth, rate limit, unknown model…). Once text has
been streamed to the user, switching models would splice two different answers together, so
a mid-stream failure ends the response with an `error` event instead.
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing
from decimal import Decimal
from typing import Any
from uuid import UUID

import anyio

from ai_engine.llm.accounting import cost_usd, usage_or_estimate
from ai_engine.llm.errors import ModelNotFound, ProviderError, ProviderTimeout, RerankUnsupported
from ai_engine.llm.providers.base import LLMProvider
from ai_engine.llm.registry import ProviderRegistry
from ai_engine.llm.stores import UsageRecord, UsageSink
from ai_engine.llm.types import (
    ChatRequest,
    EmbeddingRequest,
    StreamDelta,
    StreamEnd,
    StreamItem,
    Usage,
    split_model_id,
)

log = logging.getLogger("ai_engine.llm")


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def _usage_json(u: Usage) -> dict[str, Any]:
    return {
        "prompt_tokens": u.prompt_tokens,
        "completion_tokens": u.completion_tokens,
        "total_tokens": u.total_tokens,
        "estimated": u.estimated,
    }


def _cost_json(cost: Decimal | None, usage: Usage) -> dict[str, Any]:
    return {
        "usd": float(cost) if cost is not None else None,
        "currency": "USD",
        "estimated": cost is not None and usage.estimated,
    }


class AllModelsFailed(ProviderError):
    """Raised when every candidate failed; carries the last provider error's semantics."""

    def __init__(self, last: ProviderError, attempts: list[dict[str, str]]) -> None:
        super().__init__(last.message)
        self.code = last.code
        self.retryable = last.retryable
        self.last = last
        self.attempts = attempts


class ModelService:
    def __init__(self, registry: ProviderRegistry, usage: UsageSink, first_token_timeout: float = 60) -> None:
        self.registry = registry
        self.usage = usage
        self.first_token_timeout = first_token_timeout

    def _candidates(self, req: ChatRequest) -> list[str]:
        seen: list[str] = []
        for m in [req.model, *req.fallback_models]:
            if m not in seen:
                seen.append(m)
        return seen

    async def _record(self, org: UUID, rec: UsageRecord) -> None:
        try:
            with anyio.CancelScope(shield=True):  # usage must be recorded even if the client disconnected
                await self.usage.record(org, rec)
        except Exception:  # accounting failure must not break the user's response
            log.exception("failed to record usage")

    async def _resolve(self, org: UUID, model_id: str) -> tuple[str, str, LLMProvider]:
        provider_name, model_name = split_model_id(model_id)
        return provider_name, model_name, await self.registry.get(org, provider_name)

    # ------------------------------------------------------------------ non-streaming
    async def complete(self, org: UUID, req: ChatRequest, correlation_id: str) -> dict[str, Any]:
        attempts: list[dict[str, str]] = []
        candidates = self._candidates(req)
        for i, model_id in enumerate(candidates):
            start = time.perf_counter()
            provider_name = split_model_id(model_id)[0]
            try:
                provider_name, model_name, provider = await self._resolve(org, model_id)
                result = await provider.chat(
                    model_name, req.messages, temperature=req.temperature, max_tokens=req.max_tokens
                )
            except ProviderError as exc:
                attempts.append({"model": model_id, "error": exc.code})
                await self._record(
                    org,
                    UsageRecord(
                        provider_name,
                        model_id,
                        "chat",
                        "error",
                        latency_ms=int((time.perf_counter() - start) * 1000),
                        error_type=exc.code,
                        correlation_id=correlation_id,
                    ),
                )
                if not exc.retryable or i == len(candidates) - 1:
                    raise AllModelsFailed(exc, attempts) from exc
                continue
            latency = int((time.perf_counter() - start) * 1000)
            usage = usage_or_estimate(result.usage, req.messages, result.content)
            cost = cost_usd(usage, provider.price(model_name))
            await self._record(
                org,
                UsageRecord(
                    provider_name,
                    model_id,
                    "chat",
                    "success",
                    usage.prompt_tokens,
                    usage.completion_tokens,
                    usage.estimated,
                    cost,
                    latency,
                    attempts[0]["model"] if attempts else None,
                    None,
                    correlation_id,
                ),
            )
            return {
                "id": f"chatcmpl-{uuid.uuid4().hex}",
                "object": "chat.completion",
                "model": model_id,
                "provider": provider_name,
                "message": {"role": "assistant", "content": result.content},
                "finish_reason": result.finish_reason,
                "usage": _usage_json(usage),
                "cost": _cost_json(cost, usage),
                "latency_ms": latency,
                "attempts": attempts,
            }
        raise AssertionError("unreachable")  # candidates is never empty

    # ------------------------------------------------------------------ streaming (SSE)
    async def _first_item(self, gen: AsyncIterator[StreamItem]) -> StreamItem:
        try:
            return await asyncio.wait_for(anext(gen), timeout=self.first_token_timeout)
        except TimeoutError as exc:
            raise ProviderTimeout("The model did not start responding in time.") from exc
        except StopAsyncIteration as exc:
            raise ProviderError("The model provider returned an empty stream.") from exc

    async def stream(self, org: UUID, req: ChatRequest, correlation_id: str) -> AsyncIterator[str]:
        attempts: list[dict[str, str]] = []
        candidates = self._candidates(req)
        for i, model_id in enumerate(candidates):
            start = time.perf_counter()
            provider_name = split_model_id(model_id)[0]
            try:
                provider_name, model_name, provider = await self._resolve(org, model_id)
                gen = provider.stream(
                    model_name, req.messages, temperature=req.temperature, max_tokens=req.max_tokens
                )
                first = await self._first_item(gen)
            except ProviderError as exc:
                attempts.append({"model": model_id, "error": exc.code})
                await self._record(
                    org,
                    UsageRecord(
                        provider_name,
                        model_id,
                        "chat",
                        "error",
                        latency_ms=int((time.perf_counter() - start) * 1000),
                        error_type=exc.code,
                        correlation_id=correlation_id,
                    ),
                )
                if not exc.retryable or i == len(candidates) - 1:
                    yield sse("error", {"code": exc.code, "message": exc.message, "attempts": attempts})
                    return
                continue

            # Committed to this model from here on.
            yield sse("start", {"model": model_id, "provider": provider_name, "attempts": attempts})
            text: list[str] = []
            status, error_code = "cancelled", "client_disconnected"
            reported: Usage | None = None
            finish: str | None = None
            try:
                async with aclosing(gen):  # type: ignore[type-var]
                    item: StreamItem | None = first
                    while item is not None:
                        if isinstance(item, StreamDelta):
                            text.append(item.content)
                            yield sse("delta", {"content": item.content})
                        elif isinstance(item, StreamEnd):
                            reported, finish = item.usage, item.finish_reason
                            status, error_code = "success", ""
                            break
                        item = await anext(gen, None)
                    else:
                        raise ProviderError("The model provider ended the stream unexpectedly.")
            except ProviderError as exc:
                status, error_code = "error", exc.code
                yield sse("error", {"code": exc.code, "message": exc.message, "partial": True})
            finally:
                latency = int((time.perf_counter() - start) * 1000)
                usage = usage_or_estimate(reported, req.messages, "".join(text))
                cost = cost_usd(usage, provider.price(model_name))
                await self._record(
                    org,
                    UsageRecord(
                        provider_name,
                        model_id,
                        "chat",
                        status,
                        usage.prompt_tokens,
                        usage.completion_tokens,
                        usage.estimated,
                        cost,
                        latency,
                        attempts[0]["model"] if attempts else None,
                        error_code or None,
                        correlation_id,
                    ),
                )
            if status == "success":
                yield sse(
                    "done",
                    {
                        "finish_reason": finish,
                        "usage": _usage_json(usage),
                        "cost": _cost_json(cost, usage),
                        "latency_ms": latency,
                    },
                )
            return

    # ------------------------------------------------------------------ reranking (cross-encoder APIs)
    async def rerank(
        self, org: UUID, model_id: str, query: str, documents: list[str], correlation_id: str
    ) -> list[float]:
        start = time.perf_counter()
        provider_name = split_model_id(model_id)[0]
        try:
            provider_name, model_name, provider = await self._resolve(org, model_id)
            rerank = getattr(provider, "rerank", None)
            if rerank is None:
                raise RerankUnsupported()
            scores, reported = await rerank(model_name, query, documents)
        except ProviderError as exc:
            await self._record(
                org,
                UsageRecord(
                    provider_name,
                    model_id,
                    "rerank",
                    "error",
                    error_type=exc.code,
                    correlation_id=correlation_id,
                ),
            )
            raise
        usage = reported or Usage(
            sum(len(d) // 4 + 1 for d in documents) + len(query) // 4, 0, estimated=True
        )
        cost = cost_usd(usage, provider.price(model_name))
        await self._record(
            org,
            UsageRecord(
                provider_name,
                model_id,
                "rerank",
                "success",
                usage.prompt_tokens,
                0,
                usage.estimated,
                cost,
                int((time.perf_counter() - start) * 1000),
                None,
                None,
                correlation_id,
            ),
        )
        return list(scores)

    # ------------------------------------------------------------------ embeddings
    async def embed(self, org: UUID, req: EmbeddingRequest, correlation_id: str) -> dict[str, Any]:
        start = time.perf_counter()
        provider_name = split_model_id(req.model)[0]
        try:
            provider_name, model_name, provider = await self._resolve(org, req.model)
            result = await provider.embed(model_name, req.input)
        except ProviderError as exc:
            await self._record(
                org,
                UsageRecord(
                    provider_name,
                    req.model,
                    "embedding",
                    "error",
                    error_type=exc.code,
                    correlation_id=correlation_id,
                ),
            )
            raise
        latency = int((time.perf_counter() - start) * 1000)
        usage = result.usage or Usage(sum(len(t) // 4 + 1 for t in req.input), 0, estimated=True)
        cost = cost_usd(usage, provider.price(model_name))
        await self._record(
            org,
            UsageRecord(
                provider_name,
                req.model,
                "embedding",
                "success",
                usage.prompt_tokens,
                0,
                usage.estimated,
                cost,
                latency,
                None,
                None,
                correlation_id,
            ),
        )
        dims = len(result.vectors[0]) if result.vectors else 0
        return {
            "object": "list",
            "model": req.model,
            "dimensions": dims,
            "data": [{"index": i, "embedding": v} for i, v in enumerate(result.vectors)],
            "usage": _usage_json(usage),
            "cost": _cost_json(cost, usage),
            "latency_ms": latency,
        }


__all__ = ["AllModelsFailed", "ModelNotFound", "ModelService", "sse"]
