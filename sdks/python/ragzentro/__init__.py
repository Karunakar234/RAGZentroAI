"""RAGZentro AI SDK for Python (standard library only, Python 3.10+).

    from ragzentro import Client
    client = Client(base_url="https://ragz.example.com", api_key="rgz_...")
    client.prompts.list()                              # generated from the gateway's OpenAPI document
    for event in client.stream("POST", "/api/v1/knowledge-bases/<id>/chat", {"message": "...", "model": "..."}):
        print(event.event, event.data)
"""

import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from ragzentro import _generated

__version__ = "0.15.0"
__all__ = ["Client", "RagzentroError", "ServerEvent", "parse_sse"]


class RagzentroError(Exception):
    """An error response (RFC 9457 problem details)."""

    def __init__(self, status: int, title: str, detail: str | None, correlation_id: str | None) -> None:
        super().__init__(f"{status} {title}" + (f": {detail}" if detail else ""))
        self.status = status
        self.title = title
        self.detail = detail
        self.correlation_id = correlation_id


@dataclass(frozen=True)
class ServerEvent:
    event: str
    data: dict[str, Any]


def parse_sse(lines: Iterator[bytes]) -> Iterator[ServerEvent]:
    """Server-Sent Events from an iterator of raw lines (event + data, blank-line separated)."""
    event, data = "message", []
    for raw in lines:
        line = raw.decode("utf-8").rstrip("\r\n")
        if line == "":
            if data:
                yield ServerEvent(event, json.loads("\n".join(data)))
            event, data = "message", []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
    if data:
        yield ServerEvent(event, json.loads("\n".join(data)))


class Client:
    """Every gateway operation as `client.<area>.<operation>(...)` plus `request` and `stream`."""

    def __init__(self, base_url: str, api_key: str, timeout: float = 60.0) -> None:
        if not base_url:
            raise ValueError("base_url is required")
        if not api_key:
            raise ValueError("api_key is required")
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must be an http(s) URL")
        self.base_url = base_url.rstrip("/")
        self._key = api_key
        self.timeout = timeout
        _generated.attach(self)

    def __repr__(self) -> str:  # never show the key
        return f"Client(base_url={self.base_url!r})"

    def url(self, path: str, query: dict[str, Any] | None = None) -> str:
        q = {k: (str(v).lower() if isinstance(v, bool) else v) for k, v in (query or {}).items() if v is not None}
        return self.base_url + path + (f"?{urlencode(q)}" if q else "")

    def _open(self, method: str, path: str, body: Any, query: dict[str, Any] | None, accept: str, timeout: float | None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        headers = {"Authorization": f"Bearer {self._key}", "Accept": accept}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url(path, query), data=data, method=method, headers=headers)  # noqa: S310 (http(s) checked in __init__)
        try:
            return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310
        except urllib.error.HTTPError as exc:
            problem: dict[str, Any] = {}
            try:
                problem = json.loads(exc.read() or b"{}")
            except ValueError:
                pass
            raise RagzentroError(
                exc.code, problem.get("title") or exc.reason or "Error", problem.get("detail"), exc.headers.get("X-Correlation-ID")
            ) from None

    def request(self, method: str, path: str, body: Any = None, query: dict[str, Any] | None = None) -> Any:
        with self._open(method, path, body, query, "application/json", self.timeout) as res:
            raw = res.read()
            if res.status == 204 or not raw:
                return None
            if "json" in (res.headers.get("Content-Type") or ""):
                return json.loads(raw)
            return raw.decode("utf-8")

    def stream(self, method: str, path: str, body: Any = None, query: dict[str, Any] | None = None) -> Iterator[ServerEvent]:
        """Yield each Server-Sent Event as it arrives (no overall timeout)."""
        with self._open(method, path, body, query, "text/event-stream", None) as res:
            yield from parse_sse(iter(res.readline, b""))
