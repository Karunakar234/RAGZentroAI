"""Background ingestion worker.

Each loop: claim one queued job (cross-tenant claim via the V4 SECURITY DEFINER function), then
do all work inside that job's tenant scope:

    extracting (10%) -> [media (15%)] -> chunking (20%) -> embedding (20..90%, per batch) -> [graph (92%)]
    -> storing (100%)

The media stage (v0.10) OCRs scanned pages and images and describes images with a vision model.

The optional graph stage extracts entities and relations per chunk (v0.9) when the knowledge base has a
graph model; its facts are stored in the same transaction as the chunks.

Failures:
- ExtractionError / unsupported input / dimension mismatch: PERMANENT, so fail immediately.
- Provider errors (model down, timeout, rate limit) and unexpected errors: TEMPORARY, so requeue with
  exponential backoff until max_attempts, then fail.
- A crashed or restarted worker stops heart-beating; `requeue_stale` puts its job back in the queue.
"""

import asyncio
import contextlib
import logging
import os
import socket
import time
from typing import Any
from uuid import UUID

from ai_engine.graph.extract import ChunkFacts, Extractor
from ai_engine.graph.neo4j import GraphMirror
from ai_engine.ingestion.chunker import chunk_sections
from ai_engine.ingestion.detect import EXTENSIONS, Kind
from ai_engine.ingestion.extract import ExtractionError, extract, guard
from ai_engine.ingestion.storage import LocalObjectStore
from ai_engine.ingestion.store import IngestionStore
from ai_engine.llm.errors import ProviderError
from ai_engine.llm.service import ModelService
from ai_engine.llm.types import EmbeddingRequest
from ai_engine.media.stage import MediaResult, MediaStage, UnreadableUpload
from ai_engine.media.vision import Describer

log = logging.getLogger("ai_engine.ingestion")

MIME_TO_KIND: dict[str, Kind] = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "text/html": "html",
    "text/markdown": "markdown",
    "text/plain": "text",
    "image/png": "image",
    "image/jpeg": "image",
}


class PermanentError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class IngestionWorker:
    def __init__(
        self,
        store: IngestionStore,
        objects: LocalObjectStore,
        models: ModelService,
        *,
        concurrency: int = 2,
        poll_seconds: float = 1.0,
        stale_seconds: int = 300,
        backoff_seconds: float = 30.0,
        extraction_timeout: float = 120.0,
        batch_size: int = 32,
        extractor: Extractor | None = None,
        graph_max_chunks: int = 200,
        mirror: GraphMirror | None = None,
    ) -> None:
        self.store = store
        self.objects = objects
        self.models = models
        self.concurrency = concurrency
        self.poll_seconds = poll_seconds
        self.stale_seconds = stale_seconds
        self.backoff_seconds = backoff_seconds
        self.extraction_timeout = extraction_timeout
        self.batch_size = batch_size
        self.extractor = extractor
        self.graph_max_chunks = graph_max_chunks
        self.mirror = mirror
        self.media = MediaStage(objects, Describer(models))
        self.name = f"{socket.gethostname()}:{os.getpid()}"
        self._wake = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []

    # ------------------------------------------------------------------ lifecycle
    def wake(self) -> None:
        """Called after an upload so idle workers start immediately instead of waiting for the next poll."""
        self._wake.set()

    async def start(self) -> None:
        self._tasks = [
            asyncio.create_task(self._loop(i), name=f"ingestion-{i}") for i in range(self.concurrency)
        ]
        if self.concurrency:
            self._tasks.append(asyncio.create_task(self._janitor(), name="ingestion-janitor"))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t

    async def _loop(self, n: int) -> None:
        while True:
            try:
                if not await self.run_once(f"{self.name}#{n}"):
                    self._wake.clear()
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._wake.wait(), timeout=self.poll_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:  # database briefly unavailable, etc.: keep the worker alive
                log.exception("ingestion loop error")
                await asyncio.sleep(self.poll_seconds * 5)

    async def _janitor(self) -> None:
        while True:
            await asyncio.sleep(max(10, self.stale_seconds // 5))
            try:
                if n := await self.store.requeue_stale(self.stale_seconds):
                    log.warning("requeued stale ingestion jobs", extra={"count": n})
            except Exception:
                log.exception("stale job recovery failed")

    # ------------------------------------------------------------------ one job
    async def run_once(self, worker_name: str | None = None) -> bool:
        """Claim and process one job. Returns False when the queue was empty."""
        claimed = await self.store.claim_job(worker_name or self.name)
        if claimed is None:
            return False
        org, job_id = claimed.organization_id, claimed.job_id
        ctx = await self.store.job_context(org, job_id)
        if ctx is None:
            return True  # document deleted after the job was claimed: nothing to do
        started = time.perf_counter()
        try:
            await self._process(org, ctx)
            log.info("document indexed", extra={"duration_ms": int((time.perf_counter() - started) * 1000)})
        except PermanentError as exc:
            await self.store.fail(org, job_id, code=exc.code, message=exc.message, retry_in=None)
        except ProviderError as exc:
            await self.store.fail(
                org,
                job_id,
                code=exc.code,
                message=exc.message,
                retry_in=self.backoff_seconds * (2 ** (ctx["attempts"] - 1)),
            )
        except Exception:
            log.exception("unexpected ingestion error")
            await self.store.fail(
                org,
                job_id,
                code="internal_error",
                message="Processing failed unexpectedly; it will be retried.",
                retry_in=self.backoff_seconds * (2 ** (ctx["attempts"] - 1)),
            )
        return True

    async def _process(self, org: UUID, ctx: dict[str, Any]) -> None:
        job_id: UUID = ctx["job_id"]
        kind = MIME_TO_KIND.get(ctx["mime_type"]) or EXTENSIONS.get(
            "." + ctx["title"].rsplit(".", 1)[-1].lower()
        )
        if kind is None:
            raise PermanentError("unsupported_type", "This file type cannot be processed.")
        path = self.objects.path(ctx["storage_key"])
        if not path.is_file():
            raise PermanentError("file_missing", "The uploaded file is no longer available. Upload it again.")

        await self.store.update_progress(org, job_id, "extracting", 10)
        try:
            sections = await asyncio.wait_for(asyncio.to_thread(extract, path, kind), self.extraction_timeout)
        except ExtractionError as exc:
            raise PermanentError(exc.code, exc.message) from exc
        except TimeoutError as exc:
            raise PermanentError("extraction_timeout", "Extracting text took too long.") from exc

        media = MediaResult(sections)
        if kind in ("pdf", "docx", "image"):
            await self.store.update_progress(org, job_id, "media", 15)
            try:
                media = await self.media.run(org, ctx, path, kind, sections)
            except UnreadableUpload as exc:
                raise PermanentError(exc.code, exc.message) from exc
        try:
            sections = guard(media.sections)
        except ExtractionError as exc:
            self._discard(media)
            raise PermanentError(exc.code, exc.message) from exc

        await self.store.update_progress(org, job_id, "chunking", 20)
        chunks = chunk_sections(sections, ctx["chunk_size"], ctx["chunk_overlap"])
        if not chunks:
            raise PermanentError("no_text", "No text could be extracted.")

        vectors: list[list[float]] = []
        texts = [c.embedding_text()[:32_000] for c in chunks]
        batches = range(0, len(texts), self.batch_size)
        for i, start in enumerate(batches):
            result = await self.models.embed(
                org,
                EmbeddingRequest(model=ctx["embedding_model"], input=texts[start : start + self.batch_size]),
                ctx["correlation_id"] or "",
            )
            for item in result["data"]:
                vectors.append(item["embedding"])
            await self.store.update_progress(org, job_id, "embedding", 20 + int(70 * (i + 1) / len(batches)))
        if any(len(v) != ctx["embedding_dimensions"] for v in vectors):
            raise PermanentError(
                "embedding_dimension_mismatch", "The embedding model returned vectors of an unexpected size."
            )

        facts: list[ChunkFacts | None] | None = None
        graph_status = "off"
        if ctx.get("graph_model") and self.extractor is not None:
            # best effort: a failed extraction never fails indexing; it is reported per document
            await self.store.update_progress(org, job_id, "graph", 92)
            facts = await self.extractor.many(
                org,
                ctx["graph_model"],
                [c.content for c in chunks[: self.graph_max_chunks]],
                ctx["correlation_id"] or "",
            )
            ok = sum(1 for f in facts if f is not None)
            graph_status = "failed" if ok == 0 else "extracted" if ok == len(chunks) else "partial"

        await self.store.update_progress(org, job_id, "storing", 95)
        try:
            done = await self.store.complete(
                org, ctx, chunks, vectors, facts, graph_status, assets=media.assets, media=media.stats
            )
        except BaseException:
            self._discard(media)
            raise
        if not done.ok:
            self._discard(media)  # a newer version won: its assets are the ones to keep
        for key in done.stale_keys:  # previous versions' images, removed from the database with them
            self.objects.delete(key)
        if done.ok and self.mirror:
            await self.mirror.sync(org, ctx["knowledge_base_id"])

    def _discard(self, media: MediaResult) -> None:
        for asset in media.assets:
            self.objects.delete(asset["storage_key"])
