"""Resolves provider names to live adapters for an organization.

The built-in `ollama` provider comes from operator configuration (RAGZ_OLLAMA_BASE_URL) and is
always present. User-registered providers come from the database; their API keys are decrypted
in memory only for the duration of the request, and their URLs are re-checked against the SSRF
policy every time they are used.
"""

import logging
from uuid import UUID

import httpx

from ai_engine.llm.errors import ProviderError, UnknownProvider
from ai_engine.llm.providers.base import LLMProvider
from ai_engine.llm.providers.ollama import OllamaProvider
from ai_engine.llm.providers.openai_compat import OpenAICompatibleProvider
from ai_engine.llm.secrets import SecretBox, SecretDecryptionError, SecretsUnavailable
from ai_engine.llm.stores import ProviderRecord, ProviderStore
from ai_engine.llm.url_guard import Resolver, UnsafeProviderUrl, system_resolver, validate_provider_url

BUILTIN_OLLAMA = "ollama"
log = logging.getLogger("ai_engine.llm.registry")


class ProviderConfigError(ProviderError):
    code = "provider_misconfigured"
    retryable = True


class ProviderRegistry:
    def __init__(
        self,
        *,
        store: ProviderStore | None,
        client: httpx.AsyncClient,
        box: SecretBox,
        ollama_base_url: str,
        allow_private_urls: bool,
        cache_seconds: float = 60,
        resolver: Resolver = system_resolver,
    ) -> None:
        self._store = store
        self.resolver = resolver
        self._client = client
        self._box = box
        self._allow_private = allow_private_urls
        self.builtin = OllamaProvider(BUILTIN_OLLAMA, ollama_base_url, client, cache_seconds)
        self._ollama_cache: dict[str, OllamaProvider] = {}

    async def records(self, org: UUID) -> list[ProviderRecord]:
        return await self._store.list(org) if self._store else []

    async def _build(self, org: UUID, rec: ProviderRecord) -> LLMProvider:
        try:
            await validate_provider_url(rec.base_url, self._allow_private, self.resolver)
        except UnsafeProviderUrl as exc:
            raise ProviderConfigError(
                "This provider's URL is not allowed by the server's network policy."
            ) from exc
        if rec.kind == "ollama":
            # keep one instance per URL so the capability cache survives across requests
            return self._ollama_cache.setdefault(
                rec.base_url, OllamaProvider(rec.name, rec.base_url, self._client)
            )
        api_key = None
        if rec.api_key_ciphertext is not None and rec.api_key_nonce is not None:
            try:
                api_key = self._box.decrypt(rec.api_key_ciphertext, rec.api_key_nonce, org, rec.name)
            except (SecretsUnavailable, SecretDecryptionError) as exc:
                log.warning("cannot decrypt api key for provider", extra={"provider": rec.name})
                raise ProviderConfigError(
                    "This provider's API key cannot be decrypted on this server."
                ) from exc
        return OpenAICompatibleProvider(
            rec.name, rec.base_url, self._client, api_key=api_key, pricing=rec.pricing
        )

    async def get(self, org: UUID, name: str) -> LLMProvider:
        if name == BUILTIN_OLLAMA:
            return self.builtin
        for rec in await self.records(org):
            if rec.name == name and rec.enabled:
                return await self._build(org, rec)
        raise UnknownProvider(name)

    async def all(self, org: UUID) -> list[tuple[str, LLMProvider | ProviderError]]:
        """Every provider for the org; a misconfigured one is returned as its error, not raised."""
        out: list[tuple[str, LLMProvider | ProviderError]] = [(BUILTIN_OLLAMA, self.builtin)]
        for rec in await self.records(org):
            if not rec.enabled:
                continue
            try:
                out.append((rec.name, await self._build(org, rec)))
            except ProviderError as exc:
                out.append((rec.name, exc))
        return out
