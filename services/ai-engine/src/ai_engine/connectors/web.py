"""Web pages: a polite, bounded crawler.

- starts from the configured URLs and follows links only to allowed domains (default: the start hosts),
  optionally under a path prefix, breadth first, up to `max_pages` and `max_depth`;
- honours robots.txt (stdlib parser) and `<meta name="robots" content="nofollow">` / `rel="nofollow"`;
- every request, including each redirect hop, goes through the provider URL guard (metadata and link-local
  addresses always refused, private ones only when the server allows them); at most 3 redirects;
- only HTML, PDF, Markdown and plain text are kept, each up to the item size limit.
"""

import asyncio
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from urllib import robotparser
from urllib.parse import urljoin, urlsplit

import httpx
from pydantic import BaseModel, Field, field_validator

from ai_engine import __version__
from ai_engine.connectors.base import ConnectorError, Item, ItemError
from ai_engine.connectors.html import page_links
from ai_engine.llm.url_guard import Resolver, UnsafeProviderUrl, validate_provider_url

USER_AGENT = f"RAGZentroBot/{__version__} (+https://github.com/Karunakar234/RAGZentroAI)"
TYPES = {
    "text/html": ".html",
    "application/xhtml+xml": ".html",
    "application/pdf": ".pdf",
    "text/markdown": ".md",
    "text/plain": ".txt",
}
MAX_REDIRECTS = 3


@dataclass
class Fetched:
    status: int
    headers: httpx.Headers
    content: bytes


class WebConfig(BaseModel):
    start_urls: list[str] = Field(min_length=1, max_length=20)
    allowed_domains: list[str] = Field(default_factory=list, max_length=20)
    path_prefix: str | None = Field(default=None, max_length=500)
    max_pages: int = Field(default=50, ge=1, le=1000)
    max_depth: int = Field(default=2, ge=0, le=5)
    delay_seconds: float = Field(default=0.5, ge=0, le=10)

    @field_validator("start_urls")
    @classmethod
    def _http(cls, v: list[str]) -> list[str]:
        for url in v:
            parts = urlsplit(url)
            if (
                parts.scheme not in ("http", "https")
                or not parts.hostname
                or parts.username
                or parts.password
            ):
                raise ValueError("start URLs must be http(s) URLs without credentials")
        return v

    @field_validator("allowed_domains")
    @classmethod
    def _domains(cls, v: list[str]) -> list[str]:
        out = []
        for d in v:
            d = d.strip().lower().lstrip(".")
            if not re.fullmatch(r"[a-z0-9.-]{1,253}", d):
                raise ValueError("allowed domains must be host names")
            out.append(d)
        return out


def _filename(url: str, ext: str) -> str:
    parts = urlsplit(url)
    path = parts.path.rstrip("/") or "/index"
    name = f"{parts.hostname}{path}"
    if parts.query:
        name += "?" + parts.query[:60]
    name = re.sub(r"[^\w.\-/?=&]+", "_", name)[:180]
    return name if name.lower().endswith(ext) else name + ext


class WebSource:
    def __init__(
        self,
        config: WebConfig,
        client: httpx.AsyncClient,
        resolver: Resolver,
        allow_private: bool,
        max_bytes: int,
    ) -> None:
        self.cfg, self.client, self.resolver = config, client, resolver
        self.allow_private, self.max_bytes = allow_private, max_bytes
        self.domains = config.allowed_domains or sorted(
            {urlsplit(u).hostname or "" for u in config.start_urls}
        )
        self.robots: dict[str, robotparser.RobotFileParser | None] = {}
        self.last_request = 0.0

    def _in_scope(self, url: str) -> bool:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("http", "https") or parts.username or parts.password:
            return False
        if not any(host == d or host.endswith("." + d) for d in self.domains):
            return False
        return not self.cfg.path_prefix or parts.path.startswith(self.cfg.path_prefix)

    async def _get(self, url: str) -> Fetched:
        """GET with the URL guard on every hop; the body is read with a size cap."""
        for _ in range(MAX_REDIRECTS + 1):
            try:
                await validate_provider_url(url, self.allow_private, self.resolver)
            except UnsafeProviderUrl as exc:
                raise ItemError("forbidden_url", "The address is not allowed.") from exc
            wait = self.cfg.delay_seconds - (time.monotonic() - self.last_request)
            if wait > 0:
                await asyncio.sleep(wait)
            self.last_request = time.monotonic()
            try:
                req = self.client.build_request("GET", url, headers={"User-Agent": USER_AGENT}, timeout=20)
                resp = await self.client.send(req, stream=True, follow_redirects=False)
            except httpx.HTTPError as exc:
                raise ItemError("unreachable", "The page could not be fetched.") from exc
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                await resp.aclose()
                url = urljoin(url, resp.headers["location"])
                if not self._in_scope(url):
                    raise ItemError("redirect_out_of_scope", "The page redirects outside the allowed sites.")
                continue
            try:
                body = bytearray()
                async for part in resp.aiter_bytes():
                    body += part
                    if len(body) > self.max_bytes:
                        raise ItemError("too_large", "The page is larger than the item size limit.")
            finally:
                await resp.aclose()
            return Fetched(resp.status_code, resp.headers, bytes(body))
        raise ItemError("too_many_redirects", "The page redirects too many times.")

    async def _allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self.robots:
            parser: robotparser.RobotFileParser | None = robotparser.RobotFileParser()
            try:
                resp = await self._get(origin + "/robots.txt")
                if resp.status == 200:
                    assert parser is not None
                    parser.parse(resp.content.decode("utf-8", "replace").splitlines())
                elif resp.status in (401, 403):
                    parser = None  # robots.txt says go away
                else:
                    assert parser is not None
                    parser.parse([])  # no robots.txt: everything allowed
            except ItemError:
                assert parser is not None
                parser.parse([])
            self.robots[origin] = parser
        rules = self.robots[origin]
        return rules is not None and rules.can_fetch(USER_AGENT, url)

    async def items(self) -> AsyncIterator[Item]:
        queue: list[tuple[str, int]] = [(u, 0) for u in self.cfg.start_urls]
        seen: set[str] = set()
        pages = 0
        while queue and pages < self.cfg.max_pages:
            url, depth = queue.pop(0)
            if url in seen or not self._in_scope(url):
                continue
            seen.add(url)
            if not await self._allowed(url):
                continue
            pages += 1
            try:
                resp = await self._get(url)
            except ItemError as exc:
                yield _failed(url, exc)
                continue
            if resp.status != 200:
                yield _failed(url, ItemError("http_error", f"The page answered HTTP {resp.status}."))
                continue
            kind = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            ext = TYPES.get(kind)
            if ext is None:
                continue  # images, scripts, archives…: not documents
            data = resp.content
            if ext == ".html" and depth < self.cfg.max_depth:
                for link in page_links(data.decode("utf-8", "replace"), url):
                    if link not in seen and self._in_scope(link):
                        queue.append((link, depth + 1))

            async def fetch(data: bytes = data) -> bytes:
                return data

            yield Item(url, _filename(url, ext), fetch, link=url, version_tag=resp.headers.get("etag"))


def _failed(url: str, exc: ItemError) -> Item:
    async def fetch() -> bytes:
        raise exc

    return Item(url, _filename(url, ".html"), fetch, link=url)


def build(
    config: dict[str, Any], client: httpx.AsyncClient, resolver: Resolver, allow_private: bool, max_bytes: int
) -> WebSource:
    try:
        return WebSource(WebConfig.model_validate(config), client, resolver, allow_private, max_bytes)
    except ValueError as exc:
        raise ConnectorError("invalid_config", "The web connector settings are invalid.") from exc
