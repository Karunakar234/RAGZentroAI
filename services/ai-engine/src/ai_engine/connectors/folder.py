"""Local folders the operator shared (RAGZ_CONNECTOR_FOLDER_ROOTS): files under one root.

Paths are resolved and must stay inside the chosen root; symbolic links are never followed (neither
directories nor files), hidden files are skipped, and sizes are capped. Unchanged files are recognised by
their size and modification time and not read again.
"""

import asyncio
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ai_engine.connectors.base import ConnectorError, Item, ItemError

EXTENSIONS = {".md", ".markdown", ".txt", ".pdf", ".docx", ".html", ".htm", ".png", ".jpg", ".jpeg"}


def parse_roots(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return (
        [os.path.realpath(p) for p in data if isinstance(p, str) and os.path.isabs(p) and os.path.isdir(p)]
        if isinstance(data, list)
        else []
    )


class FolderConfig(BaseModel):
    root: str = Field(min_length=1, max_length=1000)
    subdirectory: str = Field(default="", max_length=1000)


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


class FolderSource:
    def __init__(self, config: FolderConfig, roots: list[str], max_bytes: int, max_items: int) -> None:
        root = os.path.realpath(config.root)
        if root not in roots:
            raise ConnectorError("forbidden_folder", "This folder is not shared on this platform.")
        start = os.path.realpath(os.path.join(root, config.subdirectory.lstrip("/")))
        if not _inside(start, root) or not os.path.isdir(start):
            raise ConnectorError(
                "forbidden_folder", "The subdirectory is outside the shared folder or missing."
            )
        self.root, self.start, self.max_bytes, self.max_items = root, start, max_bytes, max_items

    def _walk(self) -> list[tuple[str, int, int]]:
        found: list[tuple[str, int, int]] = []
        for dirpath, dirnames, filenames in os.walk(self.start, followlinks=False):
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d))
            )
            for name in sorted(filenames):
                path = os.path.join(dirpath, name)
                if (
                    name.startswith(".")
                    or os.path.islink(path)
                    or Path(name).suffix.lower() not in EXTENSIONS
                ):
                    continue
                st = os.lstat(path)
                found.append((path, st.st_size, st.st_mtime_ns))
                if len(found) >= self.max_items:
                    return found
        return found

    def _read(self, path: str) -> bytes:
        real = os.path.realpath(path)
        if not _inside(real, self.root) or os.path.islink(path):
            raise ItemError("forbidden_path", "The file moved outside the shared folder.")
        with open(real, "rb") as fh:  # read one byte past the limit to notice growth since listing
            data = fh.read(self.max_bytes + 1)
        if len(data) > self.max_bytes:
            raise ItemError("too_large", "The file is larger than the item size limit.")
        return data

    async def items(self) -> AsyncIterator[Item]:
        for path, size, mtime in await asyncio.to_thread(self._walk):
            rel = os.path.relpath(path, self.root)  # noqa: ASYNC240 - string computation, no I/O

            async def fetch(path: str = path, size: int = size) -> bytes:
                if size > self.max_bytes:
                    raise ItemError("too_large", "The file is larger than the item size limit.")
                return await asyncio.to_thread(self._read, path)

            yield Item(
                f"folder://{os.path.basename(self.root)}/{rel}", rel, fetch, version_tag=f"{size}:{mtime}"
            )


def build(config: dict[str, Any], roots: list[str], max_bytes: int, max_items: int) -> FolderSource:
    try:
        cfg = FolderConfig.model_validate(config)
    except ValueError as exc:
        raise ConnectorError("invalid_config", "The folder connector settings are invalid.") from exc
    return FolderSource(cfg, roots, max_bytes, max_items)
