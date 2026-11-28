import json
import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ai_engine.config import Settings
from ai_engine.health import CheckResult, HealthCheck
from ai_engine.main import create_app
from ai_engine.observability import JsonFormatter, correlation_id_var, resolve_correlation_id
from tests.fakes import FakeSink, FakeStore


def fixed(name: str, status: str, required: bool) -> HealthCheck:
    async def check() -> CheckResult:
        return CheckResult(
            name, status, required, 1.0, {} if status == "up" else {"error": "ConnectionRefused"}
        )  # type: ignore[arg-type]

    return check


def client(checks: list[HealthCheck], **settings: object) -> TestClient:
    app = create_app(
        Settings(environment="test", **settings),  # type: ignore[arg-type]
        checks=checks,
        provider_store=FakeStore(),
        usage_sink=FakeSink(),
    )
    return TestClient(app)


def test_liveness_never_touches_dependencies() -> None:
    with client([fixed("database", "down", True)]) as c:
        r = c.get("/health/live")
    assert r.status_code == 200 and r.json()["status"] == "up" and r.json()["components"] == []


@pytest.mark.parametrize(
    ("db", "ollama", "expected_status", "expected_code"),
    [
        ("up", "up", "up", 200),
        ("up", "down", "degraded", 200),
        ("down", "up", "down", 503),
        ("down", "down", "down", 503),
    ],
)
def test_readiness_rules(db: str, ollama: str, expected_status: str, expected_code: int) -> None:
    with client([fixed("database", db, True), fixed("ollama", ollama, False)]) as c:
        r = c.get("/health/ready")
    assert r.status_code == expected_code
    body = r.json()
    assert body["status"] == expected_status
    assert {comp["name"] for comp in body["components"]} == {"database", "ollama"}


def test_correlation_id_echoed_and_generated() -> None:
    with client([]) as c:
        assert (
            c.get("/health/live", headers={"X-Correlation-ID": "abc-12345678"}).headers["X-Correlation-ID"]
            == "abc-12345678"
        )
        generated = c.get("/health/live").headers["X-Correlation-ID"]
    assert len(generated) == 32


@pytest.mark.parametrize("bad", ["short", "has space here!", "x" * 100, "inject\r\nSet-Cookie: a=b"])
def test_malformed_correlation_ids_are_replaced(bad: str) -> None:
    assert resolve_correlation_id(bad) != bad


def test_security_headers_present() -> None:
    with client([]) as c:
        h = c.get("/health/live").headers
    assert h["X-Content-Type-Options"] == "nosniff" and h["Cache-Control"] == "no-store"


def test_internal_token_enforced_when_configured() -> None:
    token = "t" * 40
    with client([], internal_api_token=SecretStr(token)) as c:
        assert c.get("/v1/system/info").status_code == 401
        assert c.get("/v1/system/info", headers={"X-Internal-Token": "wrong"}).status_code == 401
        ok = c.get("/v1/system/info", headers={"X-Internal-Token": token})
    assert ok.status_code == 200 and ok.json()["service"] == "ai-engine"


def test_production_requires_strong_token_and_hides_docs() -> None:
    with pytest.raises(ValueError, match="INTERNAL_API_TOKEN"):
        create_app(Settings(environment="production"), checks=[])
    with pytest.raises(ValueError):
        create_app(Settings(environment="production", internal_api_token=SecretStr("short")), checks=[])
    with pytest.raises(ValueError, match="SECRETS_KEY"):
        create_app(Settings(environment="production", internal_api_token=SecretStr("p" * 40)), checks=[])
    key = SecretStr("A" * 43 + "=")  # base64 of 32 bytes
    app = create_app(
        Settings(environment="production", internal_api_token=SecretStr("p" * 40), secrets_key=key),
        checks=[],
        provider_store=FakeStore(),
        usage_sink=FakeSink(),
    )
    with TestClient(app) as c:
        assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404


def test_secrets_never_appear_in_settings_repr() -> None:
    s = Settings(
        database_url=SecretStr("postgresql://u:supersecret@h/db"), internal_api_token=SecretStr("tok" * 20)
    )
    assert "supersecret" not in repr(s) and "toktok" not in repr(s)


def test_unhandled_errors_return_generic_message() -> None:
    app = create_app(
        Settings(environment="test"), checks=[], provider_store=FakeStore(), usage_sink=FakeSink()
    )

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("db password is hunter2")

    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/boom")
    assert r.status_code == 500 and "hunter2" not in r.text


def test_json_log_lines_carry_correlation_id() -> None:
    token = correlation_id_var.set("corr-1234567")
    try:
        line = JsonFormatter().format(logging.LogRecord("x", logging.INFO, __file__, 1, "hello", None, None))
    finally:
        correlation_id_var.reset(token)
    parsed = json.loads(line)
    assert parsed["correlation_id"] == "corr-1234567" and parsed["service"] == "ai-engine"


def test_blank_secrets_from_compose_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGZ_INTERNAL_API_TOKEN", "")
    monkeypatch.setenv("RAGZ_SECRETS_KEY", "  ")
    s = Settings()
    assert s.internal_api_token is None and s.secrets_key is None
    with client([]) as c:  # no token configured -> internal calls allowed in development
        assert c.get("/v1/system/info").status_code == 200
