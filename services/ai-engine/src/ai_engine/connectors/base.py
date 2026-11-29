"""What every connector produces: items with a stable id, a file name (its type), an optional link, an
optional version tag (to skip unchanged items without downloading them) and a way to get the bytes."""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol


class ConnectorError(Exception):
    """A failure of the whole sync (bad configuration, unreachable source). Messages are ours."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ItemError(Exception):
    """One item could not be read; the sync goes on."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Item:
    external_id: str  # URL or path: the document's identity across syncs
    filename: str  # display title; its extension decides how it is parsed
    fetch: Callable[[], Awaitable[bytes]]
    link: str | None = None  # where a reader can open the original
    version_tag: str | None = None  # same tag as last sync → unchanged, not even downloaded


class Source(Protocol):
    def items(self) -> AsyncIterator[Item]: ...


def safe_filename(name: str, default_ext: str, limit: int = 200) -> str:
    """A readable title with a known extension (the extension decides the parser)."""
    name = " ".join(name.replace("\\", "/").split("/")[-3:] if "/" in name else [name]).strip() or "untitled"
    name = "".join(ch for ch in name if ch.isprintable())[:limit]
    return name if "." in name.rsplit("/", 1)[-1][-6:] else name + default_ext
