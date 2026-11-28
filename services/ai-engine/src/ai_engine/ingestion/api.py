"""Internal knowledge API (called by the api-gateway).

Uploads are the raw file bytes (`Content-Type: application/octet-stream`) with the file name in the
`filename` query parameter. The body is streamed to a temporary file while being hashed and
size-checked, then validated by content before anything is recorded.
"""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from ai_engine.ingestion.detect import UnsupportedFile, detect_type
from ai_engine.ingestion.storage import LocalObjectStore
from ai_engine.ingestion.store import SUPPORTED_DIMENSIONS, DuplicateName, IngestionStore
from ai_engine.ingestion.worker import IngestionWorker
from ai_engine.llm.api import Org, problem, provider_problem
from ai_engine.llm.errors import ProviderError
from ai_engine.llm.service import ModelService
from ai_engine.llm.types import EmbeddingRequest, split_model_id
from ai_engine.observability import correlation_id_var


@dataclass
class IngestionContext:
    store: IngestionStore
    objects: LocalObjectStore
    models: ModelService
    worker: IngestionWorker | None
    max_upload_bytes: int
    max_attempts: int


def ictx(request: Request) -> IngestionContext:
    context: IngestionContext | None = getattr(request.app.state, "ingestion", None)
    if context is None:
        raise HTTPException(503, "Document ingestion is not available (no database configured).")
    return context


Ictx = Annotated[IngestionContext, Depends(ictx)]


def clean_filename(raw: str) -> str:
    """Display name only (storage never uses it): strip paths and control chars, normalize, bound length."""
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C").strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    if not name or len(name) > 255:
        raise ValueError("invalid file name")
    return name


def jsonable(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, UUID):
            out[k] = str(v)
        elif hasattr(v, "isoformat"):
            out[k] = v.isoformat()
        elif isinstance(v, list):
            out[k] = [jsonable(x) if isinstance(x, dict) else x for x in v]
        else:
            out[k] = v
    return out


class KnowledgeBaseIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    embedding_model: str = Field(min_length=3, max_length=200)
    chunk_size: int = Field(default=1000, ge=200, le=8000)
    chunk_overlap: int = Field(default=150, ge=0)

    @field_validator("embedding_model")
    @classmethod
    def _qualified(cls, v: str) -> str:
        split_model_id(v)
        return v

    @model_validator(mode="after")
    def _overlap(self) -> "KnowledgeBaseIn":
        if self.chunk_overlap >= self.chunk_size // 2:
            raise ValueError("chunk_overlap must be less than half of chunk_size")
        return self


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    k: int = Field(default=5, ge=1, le=50)


def build_ingestion_router(require_token: Any) -> APIRouter:
    router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)], tags=["knowledge"])

    # ------------------------------------------------------------------ knowledge bases
    @router.get("/knowledge-bases")
    async def list_kbs(org: Org, c: Ictx) -> dict[str, Any]:
        return {"data": [jsonable(r) for r in await c.store.list_kbs(org)]}

    @router.post("/knowledge-bases", status_code=201, response_model=None)
    async def create_kb(body: KnowledgeBaseIn, org: Org, c: Ictx) -> Response:
        # Probe the embedding model once: it must work, and its dimension fixes the KB's vector size.
        try:
            probe = await c.models.embed(
                org,
                EmbeddingRequest(model=body.embedding_model, input=["dimension probe"]),
                correlation_id_var.get(),
            )
        except ProviderError as exc:
            return provider_problem(exc)
        dims = int(probe["dimensions"])
        if dims not in SUPPORTED_DIMENSIONS:
            return problem(
                400,
                "Unsupported embedding size",
                f"The model produces {dims}-dimensional vectors; supported sizes are "
                f"{', '.join(map(str, SUPPORTED_DIMENSIONS))}.",
                "unsupported_dimensions",
            )
        try:
            kb = await c.store.create_kb(
                org,
                name=body.name.strip(),
                description=body.description,
                embedding_model=body.embedding_model,
                dimensions=dims,
                chunk_size=body.chunk_size,
                chunk_overlap=body.chunk_overlap,
            )
        except DuplicateName:
            return problem(
                409, "Name in use", f"A knowledge base named '{body.name}' already exists.", "duplicate"
            )
        return JSONResponse(jsonable(kb), status_code=201)

    @router.get("/knowledge-bases/{kb_id}", response_model=None)
    async def get_kb(kb_id: UUID, org: Org, c: Ictx) -> Response:
        kb = await c.store.get_kb(org, kb_id)
        return (
            JSONResponse(jsonable(kb))
            if kb
            else problem(404, "Not found", "No such knowledge base.", "not_found")
        )

    @router.delete("/knowledge-bases/{kb_id}", status_code=204, response_model=None)
    async def delete_kb(kb_id: UUID, org: Org, c: Ictx) -> Response:
        doc_ids = await c.store.delete_kb(org, kb_id)
        if doc_ids is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        for d in doc_ids:
            c.objects.delete_document(org, d)
        return Response(status_code=204)

    # ------------------------------------------------------------------ documents
    @router.get("/knowledge-bases/{kb_id}/documents", response_model=None)
    async def list_docs(kb_id: UUID, org: Org, c: Ictx) -> Response:
        if await c.store.get_kb(org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        return JSONResponse({"data": [jsonable(r) for r in await c.store.list_documents(org, kb_id)]})

    @router.post("/knowledge-bases/{kb_id}/documents", status_code=202, response_model=None)
    async def upload(
        kb_id: UUID,
        request: Request,
        org: Org,
        c: Ictx,
        filename: Annotated[str, Query(min_length=1, max_length=1000)],
    ) -> Response:
        try:
            name = clean_filename(filename)
        except ValueError:
            return problem(
                400, "Invalid file name", "The file name is empty or too long.", "invalid_filename"
            )
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > c.max_upload_bytes:
            return problem(
                413,
                "File too large",
                f"Files may be at most {c.max_upload_bytes // 1_048_576} MB.",
                "too_large",
            )
        if await c.store.get_kb(org, kb_id) is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")

        tmp = c.objects.temp_path()
        digest, size = hashlib.sha256(), 0
        try:
            with tmp.open("wb") as fh:
                async for part in request.stream():
                    size += len(part)
                    if size > c.max_upload_bytes:
                        return problem(
                            413,
                            "File too large",
                            f"Files may be at most {c.max_upload_bytes // 1_048_576} MB.",
                            "too_large",
                        )
                    digest.update(part)
                    fh.write(part)
            try:
                detected = detect_type(tmp, name)
            except UnsupportedFile as exc:
                return problem(
                    415 if exc.code in ("unsupported_type", "content_mismatch") else 400,
                    "File rejected",
                    exc.message,
                    exc.code,
                )

            keys: list[str] = []

            def key_for(doc_id: UUID, version: int) -> str:
                keys.append(LocalObjectStore.new_key(org, doc_id, version))
                return keys[-1]

            outcome, doc, key = await c.store.register_upload(
                org,
                kb_id,
                filename=name,
                sha256=digest.hexdigest(),
                size=size,
                mime=detected.mime,
                storage_key_for=key_for,
                max_attempts=c.max_attempts,
                correlation_id=correlation_id_var.get(),
            )
            if outcome == "duplicate":
                return JSONResponse({"outcome": "duplicate", "document": jsonable(doc)}, status_code=200)
            assert key is not None
            c.objects.put(key, tmp)  # committed above; a crash between commit and move is recovered by retry
            if c.worker:
                c.worker.wake()
            return JSONResponse({"outcome": outcome, "document": jsonable(doc)}, status_code=202)
        finally:
            tmp.unlink(missing_ok=True)

    @router.get("/documents/{doc_id}", response_model=None)
    async def get_doc(doc_id: UUID, org: Org, c: Ictx) -> Response:
        doc = await c.store.get_document(org, doc_id)
        return (
            JSONResponse(jsonable(doc))
            if doc
            else problem(404, "Not found", "No such document.", "not_found")
        )

    @router.get("/documents/{doc_id}/chunks", response_model=None)
    async def doc_chunks(
        doc_id: UUID,
        org: Org,
        c: Ictx,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ) -> Response:
        if await c.store.get_document(org, doc_id) is None:
            return problem(404, "Not found", "No such document.", "not_found")
        return JSONResponse({"data": [jsonable(r) for r in await c.store.chunks(org, doc_id, limit, offset)]})

    @router.post("/documents/{doc_id}/reindex", status_code=202, response_model=None)
    async def reindex(doc_id: UUID, org: Org, c: Ictx) -> Response:
        if not await c.store.requeue_document(org, doc_id, c.max_attempts, correlation_id_var.get()):
            return problem(404, "Not found", "No such document.", "not_found")
        if c.worker:
            c.worker.wake()
        return JSONResponse({"status": "queued"}, status_code=202)

    @router.delete("/documents/{doc_id}", status_code=204, response_model=None)
    async def delete_doc(doc_id: UUID, org: Org, c: Ictx) -> Response:
        if not await c.store.delete_document(org, doc_id):
            return problem(404, "Not found", "No such document.", "not_found")
        c.objects.delete_document(org, doc_id)
        return Response(status_code=204)

    # ------------------------------------------------------------------ search (v0.4 preview)
    @router.post("/knowledge-bases/{kb_id}/search", response_model=None)
    async def search(kb_id: UUID, body: SearchIn, org: Org, c: Ictx) -> Response:
        kb = await c.store.get_kb(org, kb_id)
        if kb is None:
            return problem(404, "Not found", "No such knowledge base.", "not_found")
        try:
            emb = await c.models.embed(
                org,
                EmbeddingRequest(model=kb["embedding_model"], input=[body.query]),
                correlation_id_var.get(),
            )
        except ProviderError as exc:
            return provider_problem(exc)
        vector = emb["data"][0]["embedding"]
        if len(vector) != kb["embedding_dimensions"]:
            return problem(
                409,
                "Embedding mismatch",
                "The embedding model now returns a different vector size.",
                "embedding_dimension_mismatch",
            )
        rows = await c.store.search(org, kb_id, kb["embedding_dimensions"], vector, body.k)
        return JSONResponse(
            {
                "query": body.query,
                "data": [jsonable(r) | {"score": round(float(r["score"]), 4)} for r in rows],
            }
        )

    return router
