"""Links in an HTML page (stdlib parser; the page itself is parsed later by the hardened ingestion path)."""

import contextlib
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit

MAX_LINKS = 500


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.base: str | None = None
        self.nofollow = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "base" and a.get("href") and self.base is None:
            self.base = a["href"]
        elif tag == "meta" and (a.get("name") or "").lower() == "robots":
            self.nofollow = "nofollow" in (a.get("content") or "").lower()
        elif (
            tag == "a"
            and a.get("href")
            and len(self.links) < MAX_LINKS
            and "nofollow" not in (a.get("rel") or "").lower()
        ):
            self.links.append(a["href"] or "")


def page_links(html: str, page_url: str) -> list[str]:
    """Absolute http(s) links without fragments, in page order, de-duplicated."""
    parser = _Links()
    with contextlib.suppress(Exception):  # a malformed page yields the links found so far
        parser.feed(html[:2_000_000])
    if parser.nofollow:
        return []
    base = urljoin(page_url, parser.base) if parser.base else page_url
    out: list[str] = []
    for href in parser.links:
        url = urldefrag(urljoin(base, href.strip()))[0]
        if urlsplit(url).scheme in ("http", "https") and url not in out:
            out.append(url)
    return out
