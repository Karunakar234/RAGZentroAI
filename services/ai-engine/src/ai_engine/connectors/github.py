"""GitHub repositories (read-only): the files of one branch, through the REST API.

The API base URL is operator configuration (RAGZ_GITHUB_API_URL), never tenant input. A token is optional
(public repositories); when given it should be a fine-grained, read-only token; it is stored encrypted and
only sent to that API. Unchanged files are recognised by their git blob SHA and not downloaded again.
"""

import base64
import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field, field_validator

from ai_engine.connectors.base import ConnectorError, Item, ItemError

EXTENSIONS = {
    ".md": ".md",
    ".markdown": ".md",
    ".txt": ".txt",
    ".rst": ".txt",
    ".adoc": ".txt",
    ".html": ".html",
    ".htm": ".html",
    ".pdf": ".pdf",
    ".docx": ".docx",
}


class GitHubConfig(BaseModel):
    repository: str = Field(min_length=3, max_length=140)  # owner/name
    branch: str | None = Field(default=None, max_length=200)
    path_prefix: str = Field(default="", max_length=500)
    extensions: list[str] = Field(default_factory=lambda: [".md", ".markdown", ".txt", ".rst", ".pdf"])

    @field_validator("repository")
    @classmethod
    def _repo(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,39}/[A-Za-z0-9_.-]{1,100}", v) or ".." in v:
            raise ValueError("repository must look like owner/name")
        return v

    @field_validator("branch")
    @classmethod
    def _branch(cls, v: str | None) -> str | None:
        if v is not None and (not re.fullmatch(r"[A-Za-z0-9_./-]{1,200}", v) or ".." in v):
            raise ValueError("invalid branch name")
        return v

    @field_validator("extensions")
    @classmethod
    def _ext(cls, v: list[str]) -> list[str]:
        bad = [e for e in v if e.lower() not in EXTENSIONS]
        if bad or not v:
            raise ValueError(f"supported extensions: {', '.join(sorted(EXTENSIONS))}")
        return [e.lower() for e in v]


class GitHubSource:
    def __init__(
        self,
        config: GitHubConfig,
        client: httpx.AsyncClient,
        api_url: str,
        token: str | None,
        max_bytes: int,
        max_items: int,
    ) -> None:
        self.cfg, self.client, self.api = config, client, api_url.rstrip("/")
        self.token, self.max_bytes, self.max_items = token, max_bytes, max_items

    async def _json(self, path: str) -> Any:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "RAGZentroAI",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            resp = await self.client.get(self.api + path, headers=headers, timeout=30, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise ConnectorError("unreachable", "GitHub could not be reached.") from exc
        if resp.status_code in (401, 403):
            raise ConnectorError("unauthorized", "GitHub refused the request (token or rate limit).")
        if resp.status_code == 404:
            raise ConnectorError(
                "not_found", "Repository or branch not found (or not visible with this token)."
            )
        if resp.status_code != 200:
            raise ConnectorError("http_error", f"GitHub answered HTTP {resp.status_code}.")
        try:
            return resp.json()
        except ValueError as exc:
            raise ConnectorError("bad_response", "GitHub sent an invalid response.") from exc

    async def items(self) -> AsyncIterator[Item]:
        repo = self.cfg.repository
        branch = self.cfg.branch
        if branch is None:
            info = await self._json(f"/repos/{repo}")
            branch = str(info.get("default_branch") or "main")
        tree = await self._json(f"/repos/{repo}/git/trees/{quote(branch, safe='')}?recursive=1")
        if tree.get("truncated"):
            pass  # very large repositories: the first part of the tree is synced (documented limit)
        count = 0
        for entry in tree.get("tree") or []:
            path = entry.get("path")
            if (
                entry.get("type") != "blob"
                or not isinstance(path, str)
                or not path.startswith(self.cfg.path_prefix)
            ):
                continue
            ext = "." + path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
            if ext not in self.cfg.extensions:
                continue
            count += 1
            if count > self.max_items:
                break
            sha, size = str(entry.get("sha") or ""), int(entry.get("size") or 0)
            if not re.fullmatch(r"[0-9a-f]{40,64}", sha) or ".." in path.split("/"):
                continue

            async def fetch(sha: str = sha, size: int = size) -> bytes:
                if size > self.max_bytes:
                    raise ItemError("too_large", "The file is larger than the item size limit.")
                try:
                    blob = await self._json(f"/repos/{repo}/git/blobs/{sha}")
                except ConnectorError as exc:
                    raise ItemError(exc.code, exc.message) from exc
                if blob.get("encoding") != "base64":
                    raise ItemError("bad_response", "GitHub sent the file in an unexpected encoding.")
                data = base64.b64decode(str(blob.get("content", "")))
                if len(data) > self.max_bytes:
                    raise ItemError("too_large", "The file is larger than the item size limit.")
                return data

            filename = path if path.lower().endswith(EXTENSIONS[ext]) else path + EXTENSIONS[ext]
            link = f"https://github.com/{repo}/blob/{quote(branch, safe='')}/{quote(path)}"
            yield Item(f"github://{repo}/{path}", filename, fetch, link=link, version_tag=sha)


def build(
    config: dict[str, Any],
    client: httpx.AsyncClient,
    api_url: str,
    token: str | None,
    max_bytes: int,
    max_items: int,
) -> GitHubSource:
    try:
        return GitHubSource(GitHubConfig.model_validate(config), client, api_url, token, max_bytes, max_items)
    except ValueError as exc:
        raise ConnectorError("invalid_config", "The GitHub connector settings are invalid.") from exc
