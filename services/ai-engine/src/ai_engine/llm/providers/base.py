"""The provider contract every adapter implements, plus shared HTTP error translation."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, Literal, Protocol

import httpx

from ai_engine.llm.accounting import Price
from ai_engine.llm.errors import ProviderError, ProviderTimeout, ProviderUnavailable, from_status
from ai_engine.llm.types import ChatMessage, EmbeddingResult, ModelInfo, ProviderChatResult, StreamItem

ProviderKind = Literal["ollama", "openai_compatible"]


class LLMProvider(Protocol):
    """One model provider. `name` is the prefix in public model ids ("<name>/<model>")."""

    name: str
    kind: ProviderKind
    local: bool

    async def list_models(self) -> list[ModelInfo]: ...

    async def chat(
        self, model: str, messages: list[ChatMessage], *, temperature: float | None, max_tokens: int | None
    ) -> ProviderChatResult: ...

    def stream(
        self, model: str, messages: list[ChatMessage], *, temperature: float | None, max_tokens: int | None
    ) -> AsyncIterator[StreamItem]: ...

    async def embed(self, model: str, texts: list[str]) -> EmbeddingResult: ...

    def price(self, model: str) -> Price | None: ...


async def translate_errors[T](call: Callable[[], Awaitable[T]]) -> T:
    """Run an HTTP call and convert transport/HTTP failures into typed, safe ProviderErrors."""
    try:
        return await call()
    except ProviderError:
        raise
    except httpx.TimeoutException as exc:
        raise ProviderTimeout() from exc
    except httpx.HTTPStatusError as exc:
        raise from_status(exc.response.status_code) from exc
    except (httpx.TransportError, OSError) as exc:
        raise ProviderUnavailable() from exc
    except ValueError as exc:  # malformed JSON from upstream
        raise ProviderError("The model provider returned an unreadable response.") from exc


@asynccontextmanager
async def open_stream(
    client: httpx.AsyncClient, method: str, url: str, **kwargs: Any
) -> AsyncIterator[httpx.Response]:
    """Open a streaming HTTP response, raising typed errors for failures before the body starts."""
    try:
        async with client.stream(method, url, **kwargs) as response:
            if response.status_code >= 400:
                await response.aread()
                raise from_status(response.status_code)
            yield response
    except ProviderError:
        raise
    except httpx.TimeoutException as exc:
        raise ProviderTimeout() from exc
    except (httpx.TransportError, OSError) as exc:
        raise ProviderUnavailable() from exc
