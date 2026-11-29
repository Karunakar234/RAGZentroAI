"""Run a connector: list its items, ingest new and changed ones as document versions, remove vanished ones.

- Unchanged items (same version tag, or same content hash) are not re-ingested.
- A new or changed item goes through the normal upload path: type detected by content, stored under a
  generated key, a document version + ingestion job created atomically, then indexed by the worker.
- Items that disappeared are deleted (their document too) only when the listing completed; a failed listing
  deletes nothing. One sync runs per connector at a time (a partial unique index enforces it).
"""

import asyncio
import hashlib
import logging
from typing import Any
from uuid import UUID

import httpx

from ai_engine.connectors import folder, github, web
from ai_engine.connectors.base import ConnectorError, ItemError, Source
from ai_engine.connectors.store import ConnectorStore
from ai_engine.ingestion.detect import UnsupportedFile, detect_type
from ai_engine.ingestion.storage import LocalObjectStore
from ai_engine.llm.secrets import SecretBox, SecretsUnavailable
from ai_engine.llm.url_guard import Resolver

log = logging.getLogger(__name__)
PURPOSE = "connector-credential"


class SyncService:
    def __init__(
        self,
        store: ConnectorStore,
        ingestion: Any,  # IngestionContext (store, objects, worker, max_attempts)
        box: SecretBox,
        client: httpx.AsyncClient,
        resolver: Resolver,
        allow_private: bool,
        *,
        folder_roots: list[str],
        github_api_url: str,
        max_items: int,
        max_item_bytes: int,
    ) -> None:
        self.store, self.ingestion, self.box, self.client = store, ingestion, box, client
        self.resolver, self.allow_private = resolver, allow_private
        self.folder_roots, self.github_api_url = folder_roots, github_api_url
        self.max_items, self.max_item_bytes = max_items, max_item_bytes
        self.tasks: set[asyncio.Task[None]] = set()

    def secret_for(self, org: UUID, connector_id: UUID, value: str) -> tuple[bytes, bytes, str]:
        try:
            enc = self.box.encrypt(value, org, str(connector_id), PURPOSE)
        except SecretsUnavailable as exc:
            raise ConnectorError(
                "secrets_unavailable", "Set RAGZ_SECRETS_KEY to store connector credentials."
            ) from exc
        return enc.ciphertext, enc.nonce, enc.hint

    async def source(self, org: UUID, connector: dict[str, Any]) -> Source:
        kind, config = connector["kind"], connector["config"]
        if kind == "web":
            return web.build(config, self.client, self.resolver, self.allow_private, self.max_item_bytes)
        if kind == "github":
            token = None
            secret = await self.store.credential(org, connector["id"])
            if secret:
                try:
                    token = self.box.decrypt(secret[0], secret[1], org, str(connector["id"]), PURPOSE)
                except SecretsUnavailable as exc:
                    raise ConnectorError(
                        "secrets_unavailable", "The stored token cannot be decrypted."
                    ) from exc
            return github.build(
                config, self.client, self.github_api_url, token, self.max_item_bytes, self.max_items
            )
        if kind == "folder":
            return folder.build(config, self.folder_roots, self.max_item_bytes, self.max_items)
        raise ConnectorError("invalid_config", "Unknown connector kind.")

    def validate(self, kind: str, config: dict[str, Any]) -> dict[str, Any]:
        """Normalized configuration, or ConnectorError. Nothing is fetched."""
        try:
            if kind == "web":
                return web.WebConfig.model_validate(config).model_dump()
            if kind == "github":
                return github.GitHubConfig.model_validate(config).model_dump()
            if kind == "folder":
                cfg = folder.FolderConfig.model_validate(config)
                folder.FolderSource(cfg, self.folder_roots, self.max_item_bytes, self.max_items)
                return cfg.model_dump()
        except ValueError as exc:
            raise ConnectorError("invalid_config", f"Invalid {kind} settings: {_first_error(exc)}") from exc
        raise ConnectorError("invalid_config", "Unknown connector kind.")

    # ------------------------------------------------------------------ running
    async def start(self, org: UUID, connector: dict[str, Any], cid: str, wait: bool = False) -> UUID:
        sync_id = await self.store.start_sync(org, connector["id"])
        job = self.run(org, connector, sync_id, cid)
        if wait:
            await job
        else:
            task = asyncio.create_task(job)
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
        return sync_id

    async def stop(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def run(self, org: UUID, connector: dict[str, Any], sync_id: UUID, cid: str) -> None:
        counts = {"added": 0, "updated": 0, "unchanged": 0, "deleted": 0, "skipped": 0, "failed": 0}
        error: tuple[str, str] | None = None
        try:
            await self._sync(org, connector, counts, cid)
        except ConnectorError as exc:
            error = (exc.code, exc.message)
        except asyncio.CancelledError:
            error = ("interrupted", "The sync was interrupted.")
            await self.store.finish_sync(org, connector["id"], sync_id, counts, error)
            raise
        except Exception:
            log.exception("connector sync failed")
            error = ("internal_error", "The sync failed unexpectedly.")
        await self.store.finish_sync(org, connector["id"], sync_id, counts, error)

    async def _sync(self, org: UUID, connector: dict[str, Any], counts: dict[str, int], cid: str) -> None:
        cid_ = connector["id"]
        source = await self.source(org, connector)
        known = {i["external_id"]: i for i in await self.store.items(org, cid_, limit=100_000)}
        seen: set[str] = set()
        ingested = 0
        async for item in source.items():
            if item.external_id in seen:
                continue
            seen.add(item.external_id)
            if len(seen) > self.max_items:
                break
            prev = known.get(item.external_id)
            if (
                prev
                and prev["status"] == "synced"
                and prev["document_id"]
                and item.version_tag
                and prev["version_tag"] == item.version_tag
            ):
                await self.store.touch_item(org, cid_, item.external_id)
                counts["unchanged"] += 1
                continue
            try:
                data = await item.fetch()
            except ItemError as exc:
                await self.store.put_item(
                    org,
                    cid_,
                    item.external_id,
                    document_id=prev["document_id"] if prev else None,
                    sha256=prev["content_sha256"] if prev else None,
                    version_tag=None,
                    status="failed",
                    detail=exc.message,
                )
                counts["failed"] += 1
                continue
            sha = hashlib.sha256(data).hexdigest()
            if prev and prev["content_sha256"] == sha and prev["document_id"]:
                await self.store.put_item(
                    org,
                    cid_,
                    item.external_id,
                    document_id=prev["document_id"],
                    sha256=sha,
                    version_tag=item.version_tag,
                    status="synced",
                    detail=None,
                )
                counts["unchanged"] += 1
                continue
            outcome, doc_id, detail = await self._ingest(
                org, connector, item.filename, item.link or item.external_id, data, sha, cid
            )
            status = {"created": "synced", "new_version": "synced", "duplicate": "duplicate"}.get(
                outcome, "skipped"
            )
            await self.store.put_item(
                org,
                cid_,
                item.external_id,
                document_id=doc_id,
                sha256=sha,
                version_tag=item.version_tag,
                status=status,
                detail=detail,
            )
            counts[{"created": "added", "new_version": "updated"}.get(outcome, "skipped")] += 1
            ingested += 1
        if ingested and getattr(self.ingestion, "worker", None):
            self.ingestion.worker.wake()
        # the listing completed: whatever was not seen is gone from the source
        gone = [k for k in known if k not in seen]
        for external_id in gone:
            doc_id = known[external_id]["document_id"]
            if doc_id is not None:
                doc = await self.ingestion.store.get_document(org, doc_id)
                if doc is not None and doc.get("connector_id") == cid_:
                    await self.ingestion.store.delete_document(org, doc_id)
                    self.ingestion.objects.delete_document(org, doc_id)
            counts["deleted"] += 1
        if gone:
            await self.store.drop_items(org, cid_, gone)

    async def _ingest(
        self,
        org: UUID,
        connector: dict[str, Any],
        filename: str,
        source_uri: str,
        data: bytes,
        sha: str,
        cid: str,
    ) -> tuple[str, UUID | None, str | None]:
        objects: LocalObjectStore = self.ingestion.objects
        tmp = objects.temp_path()
        try:
            tmp.write_bytes(data)
            try:
                detected = detect_type(tmp, filename)
            except UnsupportedFile as exc:
                return "skipped", None, exc.message
            keys: list[str] = []

            def key_for(doc_id: UUID, version: int) -> str:
                keys.append(LocalObjectStore.new_key(org, doc_id, version))
                return keys[-1]

            outcome, doc, key = await self.ingestion.store.register_upload(
                org,
                connector["knowledge_base_id"],
                filename=filename[:255],
                sha256=sha,
                size=len(data),
                mime=detected.mime,
                storage_key_for=key_for,
                max_attempts=self.ingestion.max_attempts,
                correlation_id=cid,
                source_uri=source_uri[:2000],
                connector_id=connector["id"],
            )
            if outcome == "duplicate":
                return outcome, None, "The same content is already in this knowledge base."
            assert key is not None
            objects.put(key, tmp)
            return outcome, doc["id"], None
        finally:
            tmp.unlink(missing_ok=True)


def _first_error(exc: ValueError) -> str:
    errors = getattr(exc, "errors", None)
    if callable(errors):
        first = errors()[0] if errors() else {}
        return f"{'.'.join(str(p) for p in first.get('loc', []))}: {first.get('msg', '')}"[:200]
    return "invalid value"
