"""Optional web fallback through a self-hosted SearXNG instance (JSON API). Off unless both the server
(RAGZ_WEB_SEARCH_URL) and the request enable it. Results are untrusted, labelled as web sources and
never mixed silently with documents."""

from dataclasses import dataclass
from typing import Any

import httpx

from ai_engine.llm.url_guard import Resolver, validate_provider_url

MAX_RESULTS = 5
SNIPPET_CHARS = 800


@dataclass
class WebResult:
    title: str
    url: str
    snippet: str


class WebSearchError(Exception):
    pass


class SearxngSearch:
    def __init__(
        self, base_url: str, client: httpx.AsyncClient, resolver: Resolver, allow_private: bool
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = client
        self.resolver = resolver
        self.allow_private = allow_private

    async def search(self, query: str, n: int = MAX_RESULTS) -> list[WebResult]:
        url = f"{self.base_url}/search"
        try:
            await validate_provider_url(url, allow_private=self.allow_private, resolver=self.resolver)
            r = await self.client.get(
                url, params={"q": query[:400], "format": "json", "safesearch": 1}, timeout=10
            )
            r.raise_for_status()
            data: Any = r.json()
        except (httpx.HTTPError, ValueError, OSError) as exc:
            raise WebSearchError("web search unavailable") from exc
        out: list[WebResult] = []
        for item in data.get("results", []) if isinstance(data, dict) else []:
            if not isinstance(item, dict):
                continue
            link, title = item.get("url"), item.get("title")
            snippet = item.get("content") or ""
            if isinstance(link, str) and link.startswith(("http://", "https://")) and isinstance(title, str):
                out.append(WebResult(title[:200], link[:500], str(snippet)[:SNIPPET_CHARS]))
            if len(out) >= n:
                break
        return out
