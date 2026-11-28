"""Model gateway behaviour through the real HTTP API, adapters, registry and router.

Only the network is faked (httpx.MockTransport servers speaking the Ollama / OpenAI dialects).
"""

import base64
import json
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ai_engine.config import Settings
from ai_engine.main import create_app
from tests.fakes import FakeSink, FakeStore, ollama_server, openai_server, router

ORG = "00000000-0000-0000-0000-000000000001"
OTHER_ORG = "00000000-0000-0000-0000-0000000000ff"
H = {"X-Organization-ID": ORG}
KEY = base64.b64encode(bytes(range(32))).decode()
CLOUD = "http://api.cloud.test/v1"
FAKE_DNS = {"api.cloud.test": "93.184.216.34", "nowhere.test": "93.184.216.35", "ollama.local": "10.0.0.2"}


async def fake_resolver(host: str, port: int) -> list[str]:
    if host in FAKE_DNS:
        return [FAKE_DNS[host]]
    raise OSError("no such host")


def make(routes: dict[str, Any], **overrides: Any) -> tuple[TestClient, FakeStore, FakeSink]:
    store, sink = FakeStore(), FakeSink()
    options: dict[str, Any] = {
        "environment": "test",
        "ollama_base_url": "http://ollama.local",
        "secrets_key": SecretStr(KEY),
        "allow_private_provider_urls": True,
        "llm_first_token_timeout_seconds": 2,
        **overrides,
    }
    settings = Settings(**options)
    client = httpx.AsyncClient(transport=router(routes))
    app = create_app(
        settings, checks=[], provider_store=store, usage_sink=sink, http_client=client, resolver=fake_resolver
    )
    return TestClient(app), store, sink


@pytest.fixture
def cloud_api() -> Iterator[tuple[TestClient, FakeStore, FakeSink]]:
    c, store, sink = make({"ollama.local": ollama_server(), "api.cloud.test": openai_server()})
    with c:
        r = c.post(
            "/v1/providers",
            headers=H,
            json={
                "name": "cloud",
                "base_url": CLOUD,
                "api_key": "sk-test-123456789",
                "pricing": {"gpt-mini": {"input": 1.0, "output": 2.0}},
            },
        )
        assert r.status_code == 201, r.text
        yield c, store, sink


def events(text: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


# ------------------------------------------------------------------ models
def test_models_aggregates_providers_with_capabilities_and_reports_down_ones(
    cloud_api: tuple[TestClient, FakeStore, FakeSink],
) -> None:
    c, _, _ = cloud_api
    c.post("/v1/providers", headers=H, json={"name": "offline", "base_url": "http://nowhere.test/v1"})
    body = c.get("/v1/models", headers=H).json()
    by_id = {m["id"]: m for m in body["data"]}
    assert by_id["ollama/qwen3:8b"]["capabilities"]["tools"] is True
    assert by_id["ollama/qwen3:8b"]["context_length"] == 40960 and by_id["ollama/qwen3:8b"]["local"]
    assert by_id["ollama/nomic-embed-text"]["capabilities"]["embeddings"] is True
    assert (
        by_id["cloud/gpt-mini"]["capabilities"]["chat"]
        and by_id["cloud/text-embedding-small"]["capabilities"]["embeddings"]
    )
    status = {p["name"]: p for p in body["providers"]}
    assert status["ollama"]["status"] == "up" and status["cloud"]["model_count"] == 2
    assert status["offline"] == {
        "name": "offline",
        "status": "down",
        "error": "provider_unavailable",
        "model_count": 0,
    }


# ------------------------------------------------------------------ chat (JSON)
def test_chat_ollama_measured_usage_zero_cost(cloud_api: tuple[TestClient, FakeStore, FakeSink]) -> None:
    c, _, sink = cloud_api
    r = c.post(
        "/v1/chat/completions",
        headers={**H, "X-Correlation-ID": "corr-chat-0001"},
        json={"model": "ollama/qwen3:8b", "messages": [{"role": "user", "content": "hi"}]},
    )
    body = r.json()
    assert r.status_code == 200 and body["message"]["content"] == "Hello from Ollama"
    assert body["usage"] == {
        "prompt_tokens": 11,
        "completion_tokens": 7,
        "total_tokens": 18,
        "estimated": False,
    }
    assert body["cost"] == {"usd": 0.0, "currency": "USD", "estimated": False}
    org, rec = sink.records[-1]
    assert str(org) == ORG and rec.status == "success" and rec.correlation_id == "corr-chat-0001"


def test_chat_cloud_cost_from_configured_price(cloud_api: tuple[TestClient, FakeStore, FakeSink]) -> None:
    c, _, _ = cloud_api
    body = c.post(
        "/v1/chat/completions",
        headers=H,
        json={"model": "cloud/gpt-mini", "messages": [{"role": "user", "content": "hi"}]},
    ).json()
    assert body["provider"] == "cloud" and body["usage"]["prompt_tokens"] == 20
    assert body["cost"]["usd"] == pytest.approx((20 * 1.0 + 4 * 2.0) / 1_000_000)


def test_missing_usage_is_estimated_and_unknown_price_is_null() -> None:
    c, _, _ = make({"api.cloud.test": openai_server(usage=False)})
    with c:
        c.post(
            "/v1/providers",
            headers=H,
            json={"name": "cloud", "base_url": CLOUD, "api_key": "sk-test-123456789"},
        )
        body = c.post(
            "/v1/chat/completions",
            headers=H,
            json={"model": "cloud/gpt-mini", "messages": [{"role": "user", "content": "hello"}]},
        ).json()
    assert body["usage"]["estimated"] is True and body["cost"]["usd"] is None


def test_fallback_when_primary_is_down(cloud_api: tuple[TestClient, FakeStore, FakeSink]) -> None:
    c, _, sink = cloud_api
    c.post("/v1/providers", headers=H, json={"name": "offline", "base_url": "http://nowhere.test/v1"})
    body = c.post(
        "/v1/chat/completions",
        headers=H,
        json={
            "model": "offline/x",
            "fallback_models": ["ollama/missing-model", "cloud/gpt-mini"],
            "messages": [{"role": "user", "content": "hi"}],
        },
    ).json()
    assert body["model"] == "cloud/gpt-mini"
    assert body["attempts"] == [
        {"model": "offline/x", "error": "provider_unavailable"},
        {"model": "ollama/missing-model", "error": "model_not_found"},
    ]
    statuses = [(r.model, r.status, r.fallback_from) for _, r in sink.records[-3:]]
    assert statuses == [
        ("offline/x", "error", None),
        ("ollama/missing-model", "error", None),
        ("cloud/gpt-mini", "success", "offline/x"),
    ]


def test_invalid_request_is_not_retried_on_fallbacks() -> None:
    c, _, _ = make({"api.cloud.test": openai_server(fail=400), "ollama.local": ollama_server()})
    with c:
        c.post(
            "/v1/providers",
            headers=H,
            json={"name": "cloud", "base_url": CLOUD, "api_key": "sk-test-123456789"},
        )
        r = c.post(
            "/v1/chat/completions",
            headers=H,
            json={
                "model": "cloud/gpt-mini",
                "fallback_models": ["ollama/qwen3:8b"],
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
    assert r.status_code == 400 and r.json()["code"] == "invalid_request"
    assert r.json()["attempts"] == [{"model": "cloud/gpt-mini", "error": "invalid_request"}]


def test_all_failed_returns_safe_problem() -> None:
    c, _, _ = make({"ollama.local": ollama_server(fail=500)})
    with c:
        r = c.post(
            "/v1/chat/completions",
            headers=H,
            json={"model": "ollama/qwen3:8b", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert r.status_code == 502 and r.headers["content-type"].startswith("application/problem+json")
    assert "secret upstream detail" not in r.text and "ollama.local" not in r.text


def test_wrong_api_key_is_reported_as_auth_error() -> None:
    c, _, _ = make({"api.cloud.test": openai_server(api_key="the-right-key-xyz")})
    with c:
        c.post(
            "/v1/providers",
            headers=H,
            json={"name": "cloud", "base_url": CLOUD, "api_key": "a-wrong-key-123"},
        )
        r = c.post(
            "/v1/chat/completions",
            headers=H,
            json={"model": "cloud/gpt-mini", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert r.status_code == 502 and r.json()["code"] == "provider_auth_failed"


def test_unknown_provider_is_404(cloud_api: tuple[TestClient, FakeStore, FakeSink]) -> None:
    c, _, _ = cloud_api
    r = c.post(
        "/v1/chat/completions",
        headers=H,
        json={"model": "nope/x", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 404 and r.json()["code"] == "unknown_provider"


def test_thinking_models_are_asked_not_to_think() -> None:
    server = ollama_server(thinking_models=("qwen3:8b",))
    c, _, _ = make({"ollama.local": server})
    with c:
        c.post(
            "/v1/chat/completions",
            headers=H,
            json={
                "model": "ollama/qwen3:8b",
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 50,
            },
        )
    sent = server.seen[-1]  # type: ignore[attr-defined]
    assert sent["think"] is False and sent["options"]["num_predict"] == 50


# ------------------------------------------------------------------ chat (stream)
@pytest.mark.parametrize("model", ["ollama/qwen3:8b", "cloud/gpt-mini"])
def test_streaming_events(cloud_api: tuple[TestClient, FakeStore, FakeSink], model: str) -> None:
    c, _, sink = cloud_api
    with c.stream(
        "POST",
        "/v1/chat/completions",
        headers=H,
        json={"model": model, "stream": True, "messages": [{"role": "user", "content": "hi"}]},
    ) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        evs = events(r.read().decode())
    kinds = [e for e, _ in evs]
    assert kinds[0] == "start" and kinds[-1] == "done" and set(kinds[1:-1]) == {"delta"}
    text = "".join(d["content"] for e, d in evs if e == "delta")
    assert text.strip() in ("Hello from Ollama", "Hello from the cloud")
    assert evs[-1][1]["usage"]["estimated"] is False
    assert sink.records[-1][1].status == "success"


def test_streaming_fallback_before_first_token(cloud_api: tuple[TestClient, FakeStore, FakeSink]) -> None:
    c, _, _ = cloud_api
    with c.stream(
        "POST",
        "/v1/chat/completions",
        headers=H,
        json={
            "model": "ollama/not-installed",
            "fallback_models": ["cloud/gpt-mini"],
            "stream": True,
            "messages": [{"role": "user", "content": "hi"}],
        },
    ) as r:
        evs = events(r.read().decode())
    assert evs[0] == (
        "start",
        {
            "model": "cloud/gpt-mini",
            "provider": "cloud",
            "attempts": [{"model": "ollama/not-installed", "error": "model_not_found"}],
        },
    )
    assert evs[-1][0] == "done"


def test_streaming_mid_stream_failure_ends_with_error_and_no_fallback() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        lines = [json.dumps({"message": {"content": "partial "}, "done": False}), "{not json"]
        return httpx.Response(200, content="\n".join(lines) + "\n")

    c, _, sink = make({"ollama.local": broken, "api.cloud.test": openai_server()})
    with c:
        c.post(
            "/v1/providers",
            headers=H,
            json={"name": "cloud", "base_url": CLOUD, "api_key": "sk-test-123456789"},
        )
        with c.stream(
            "POST",
            "/v1/chat/completions",
            headers=H,
            json={
                "model": "ollama/qwen3:8b",
                "fallback_models": ["cloud/gpt-mini"],
                "stream": True,
                "messages": [{"role": "user", "content": "hi"}],
            },
        ) as r:
            evs = events(r.read().decode())
    assert [e for e, _ in evs] == ["start", "delta", "error"]
    assert evs[-1][1]["partial"] is True and evs[0][1]["model"] == "ollama/qwen3:8b"
    rec = sink.records[-1][1]
    assert rec.status == "error" and rec.tokens_estimated and rec.completion_tokens > 0


def test_streaming_all_fail_yields_single_error_event() -> None:
    c, _, _ = make({"ollama.local": ollama_server(fail=503)})
    with (
        c,
        c.stream(
            "POST",
            "/v1/chat/completions",
            headers=H,
            json={
                "model": "ollama/qwen3:8b",
                "stream": True,
                "messages": [{"role": "user", "content": "hi"}],
            },
        ) as r,
    ):
        evs = events(r.read().decode())
    assert evs == [
        (
            "error",
            {
                "code": "provider_error",
                "message": "The model provider returned HTTP 503.",
                "attempts": [{"model": "ollama/qwen3:8b", "error": "provider_error"}],
            },
        )
    ]


# ------------------------------------------------------------------ embeddings
@pytest.mark.parametrize(
    ("model", "dims"), [("ollama/nomic-embed-text", 3), ("cloud/text-embedding-small", 2)]
)
def test_embeddings(cloud_api: tuple[TestClient, FakeStore, FakeSink], model: str, dims: int) -> None:
    c, _, sink = cloud_api
    body = c.post("/v1/embeddings", headers=H, json={"model": model, "input": ["a", "b"]}).json()
    assert body["dimensions"] == dims and [d["index"] for d in body["data"]] == [0, 1]
    assert sink.records[-1][1].operation == "embedding"


# ------------------------------------------------------------------ providers & secrets
def test_api_key_is_encrypted_and_never_returned(cloud_api: tuple[TestClient, FakeStore, FakeSink]) -> None:
    c, store, _ = cloud_api
    listing = c.get("/v1/providers", headers=H)
    assert "sk-test-123456789" not in listing.text
    cloud = next(p for p in listing.json()["data"] if p["name"] == "cloud")
    assert cloud["has_api_key"] and cloud["api_key_hint"] == "…6789" and cloud["source"] == "user"
    rec = store.rows[UUID(ORG)][0]
    assert rec.api_key_ciphertext and b"sk-test" not in rec.api_key_ciphertext


def test_provider_validation(cloud_api: tuple[TestClient, FakeStore, FakeSink]) -> None:
    c, _, _ = cloud_api
    bad = [
        {"name": "ollama", "base_url": CLOUD},
        {"name": "Bad Name", "base_url": CLOUD},
        {"name": "ok", "base_url": CLOUD, "kind": "anthropic"},
    ]
    for b in bad:
        r = c.post("/v1/providers", headers=H, json=b)
        assert r.status_code == 422, b
    r = c.post("/v1/providers", headers=H, json={"name": "meta", "base_url": "http://169.254.169.254/v1"})
    assert r.status_code == 400 and r.json()["code"] == "unsafe_provider_url"
    r = c.post("/v1/providers", headers=H, json={"name": "cloud", "base_url": CLOUD})
    assert r.status_code == 409
    # validation errors never echo submitted secrets
    r = c.post(
        "/v1/providers", headers=H, json={"name": "x", "base_url": CLOUD, "api_key": "sk-SECRET-VALUE"}
    )
    assert r.status_code == 422 and "sk-SECRET-VALUE" not in r.text


def test_private_provider_urls_refused_when_policy_says_so() -> None:
    c, _, _ = make({}, allow_private_provider_urls=False)
    with c:
        r = c.post(
            "/v1/providers", headers=H, json={"name": "lmstudio", "base_url": "http://127.0.0.1:1234/v1"}
        )
    assert r.status_code == 400 and r.json()["code"] == "unsafe_provider_url"


def test_keys_need_a_configured_secrets_key() -> None:
    store, sink = FakeStore(), FakeSink()
    app = create_app(
        Settings(environment="test"), checks=[], provider_store=store, usage_sink=sink, resolver=fake_resolver
    )
    with TestClient(app) as c:
        r = c.post(
            "/v1/providers",
            headers=H,
            json={"name": "cloud", "base_url": CLOUD, "api_key": "sk-1234567890ab"},
        )
        assert r.status_code == 503 and r.json()["code"] == "secrets_unavailable"
        assert (
            c.post("/v1/providers", headers=H, json={"name": "nokey", "base_url": CLOUD}).status_code == 201
        )


def test_providers_are_per_organization_and_deletable(
    cloud_api: tuple[TestClient, FakeStore, FakeSink],
) -> None:
    c, _, _ = cloud_api
    other = [
        p["name"] for p in c.get("/v1/providers", headers={"X-Organization-ID": OTHER_ORG}).json()["data"]
    ]
    assert other == ["ollama"]
    r = c.post(
        "/v1/chat/completions",
        headers={"X-Organization-ID": OTHER_ORG},
        json={"model": "cloud/gpt-mini", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 404
    pid = next(p["id"] for p in c.get("/v1/providers", headers=H).json()["data"] if p["name"] == "cloud")
    assert c.delete(f"/v1/providers/{pid}", headers=H).status_code == 204
    assert c.delete(f"/v1/providers/{pid}", headers=H).status_code == 404


def test_organization_header_and_internal_token_required() -> None:
    c, _, _ = make({}, internal_api_token=SecretStr("t" * 40))
    with c:
        assert c.get("/v1/models", headers=H).status_code == 401
        auth = {"X-Internal-Token": "t" * 40}
        assert c.get("/v1/models", headers=auth).status_code == 400
        assert c.get("/v1/models", headers={**auth, "X-Organization-ID": "not-a-uuid"}).status_code == 400
        assert c.get("/v1/providers", headers={**auth, **H}).status_code == 200
