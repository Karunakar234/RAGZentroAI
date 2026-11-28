"""Unit tests: accounting, secrets, SSRF guard, request validation."""

import asyncio
import base64
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import SecretStr, ValidationError

from ai_engine.config import Settings
from ai_engine.llm.accounting import cost_usd, estimate_tokens, price_for, usage_or_estimate
from ai_engine.llm.errors import ModelNotFound, ProviderAuthError, ProviderRateLimited, from_status
from ai_engine.llm.secrets import SecretBox, SecretDecryptionError, SecretsUnavailable, hint_for
from ai_engine.llm.types import ChatMessage, ChatRequest, EmbeddingRequest, Usage, split_model_id
from ai_engine.llm.url_guard import UnsafeProviderUrl, validate_provider_url

KEY = bytes(range(32))


# ------------------------------------------------------------------ accounting
def test_reported_usage_is_measured_and_missing_usage_is_estimated() -> None:
    msgs = [ChatMessage(role="user", content="x" * 40)]
    assert usage_or_estimate(Usage(5, 6, False), msgs, "ignored") == Usage(5, 6, False)
    est = usage_or_estimate(None, msgs, "y" * 9)
    assert est.estimated and est.prompt_tokens == 10 + 4 and est.completion_tokens == 3
    assert estimate_tokens("") == 0


def test_cost_uses_configured_price_and_is_unknown_otherwise() -> None:
    pricing = {"m": {"input": 0.5, "output": 1.5}, "bad": {"input": "x"}, "neg": {"input": -1, "output": 1}}
    u = Usage(2_000_000, 1_000_000, False)
    assert cost_usd(u, price_for(pricing, "m")) == Decimal("2.5")
    assert price_for(pricing, "missing") is None and price_for(pricing, "bad") is None
    assert price_for(pricing, "neg") is None
    assert cost_usd(u, None) is None


# ------------------------------------------------------------------ secrets
def test_secret_roundtrip_and_binding_to_owner() -> None:
    box, org = SecretBox(KEY), uuid4()
    enc = box.encrypt("sk-live-abcdef123456", org, "groq")
    assert b"sk-live" not in enc.ciphertext and enc.hint == "…3456" and len(enc.nonce) == 12
    assert box.decrypt(enc.ciphertext, enc.nonce, org, "groq") == "sk-live-abcdef123456"
    with pytest.raises(SecretDecryptionError):
        box.decrypt(enc.ciphertext, enc.nonce, uuid4(), "groq")  # other tenant
    with pytest.raises(SecretDecryptionError):
        box.decrypt(enc.ciphertext, enc.nonce, org, "openai")  # other provider
    with pytest.raises(SecretDecryptionError):
        box.decrypt(bytes([enc.ciphertext[0] ^ 1]) + enc.ciphertext[1:], enc.nonce, org, "groq")  # tampered
    with pytest.raises(SecretDecryptionError):
        SecretBox(bytes(32)).decrypt(enc.ciphertext, enc.nonce, org, "groq")  # key rotated without migration


def test_no_key_configured_means_no_secret_storage() -> None:
    with pytest.raises(SecretsUnavailable):
        SecretBox(None).encrypt("x", uuid4(), "p")
    assert hint_for("short") == "…"


def test_secrets_key_validation() -> None:
    assert Settings(secrets_key=SecretStr(base64.b64encode(KEY).decode())).secrets_key_bytes() == KEY
    with pytest.raises(ValueError, match="32 bytes"):
        Settings(secrets_key=SecretStr(base64.b64encode(b"short").decode())).validate_for_runtime()
    with pytest.raises(ValueError, match="base64"):
        Settings(secrets_key=SecretStr("not base64!!")).validate_for_runtime()


# ------------------------------------------------------------------ SSRF guard
@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data",
        "http://[fe80::1]/",
        "http://0.0.0.0:11434",
        "http://metadata.google.internal/",
        "file:///etc/passwd",
        "gopher://x",
        "http://user:pass@example.com",
        "http://[::ffff:169.254.169.254]/",
        "http://224.0.0.1/",
    ],
)
def test_always_forbidden_urls(url: str) -> None:
    with pytest.raises(UnsafeProviderUrl):
        asyncio.run(validate_provider_url(url, allow_private=True))


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11434",
        "http://10.0.0.5/v1",
        "http://localhost:1234/v1",
        "http://[::1]:1234/v1",
        "http://[fd00::5]/v1",
    ],
)
def test_private_urls_depend_on_policy(url: str) -> None:
    asyncio.run(validate_provider_url(url, allow_private=True))
    with pytest.raises(UnsafeProviderUrl):
        asyncio.run(validate_provider_url(url, allow_private=False))


def test_private_urls_refused_by_default_in_production() -> None:
    assert Settings(environment="development").private_provider_urls_allowed
    assert not Settings(environment="production").private_provider_urls_allowed
    assert Settings(environment="production", allow_private_provider_urls=True).private_provider_urls_allowed


# ------------------------------------------------------------------ validation
def test_model_ids_need_provider_prefix() -> None:
    assert split_model_id("openrouter/meta-llama/llama-3") == ("openrouter", "meta-llama/llama-3")
    for bad in ["qwen3", "/x", "x/"]:
        with pytest.raises(ValueError):
            split_model_id(bad)
    with pytest.raises(ValidationError):
        ChatRequest(model="ollama/x", messages=[], stream=False)
    with pytest.raises(ValidationError):
        ChatRequest(
            model="ollama/x",
            messages=[ChatMessage(role="user", content="hi")],
            fallback_models=["a/1", "b/2", "c/3", "d/4"],
        )
    with pytest.raises(ValidationError):
        ChatRequest(model="ollama/x", messages=[ChatMessage(role="user", content="a" * 150_000)] * 3)
    with pytest.raises(ValidationError):
        EmbeddingRequest(model="ollama/e", input=["x" * 40_000])


def test_upstream_status_mapping_is_typed_and_safe() -> None:
    assert isinstance(from_status(401), ProviderAuthError)
    assert isinstance(from_status(404), ModelNotFound)
    assert isinstance(from_status(429), ProviderRateLimited)
    assert not from_status(400).retryable and from_status(503).retryable
    assert "503" in from_status(503).message
