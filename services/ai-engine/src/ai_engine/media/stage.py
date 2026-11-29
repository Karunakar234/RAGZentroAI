"""The ingestion worker's media stage (v0.10).

Runs after text extraction and before chunking:
1. PDF pages without a text layer (scanned) are rendered and OCR'd (knowledge base `ocr` = "auto").
2. Images (uploaded, or embedded in a PDF or DOCX) are cleaned and stored as PNG assets, OCR'd, and
   described by the knowledge base's vision model when one is set.
Each result becomes a Section with its kind ("ocr", "image_description") and a link to its asset, so
citations can show the scan or image and say how the text was obtained.

Everything here is best effort: a failing tool, an unreadable image or a model error is counted in the
document's `media` summary and never fails indexing, except an uploaded image that cannot be read.
"""

import asyncio
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from ai_engine.ingestion.extract import RawImage, Section, document_images
from ai_engine.ingestion.storage import LocalObjectStore
from ai_engine.media import ocr
from ai_engine.media.images import MIN_SIDE, CleanImage, ImageRejected, clean_image
from ai_engine.media.sandbox import SandboxError
from ai_engine.media.vision import Describer

SCANNED_PAGE_CHARS = 5  # a page with (almost) no text layer and no table is treated as scanned
MAX_OCR_PAGES = 50
MIN_OCR_WORDS = 3


class UnreadableUpload(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class MediaResult:
    sections: list[Section]
    assets: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


class MediaStage:
    def __init__(self, objects: LocalObjectStore, describer: Describer | None) -> None:
        self.objects = objects
        self.describer = describer

    def _store(
        self, org: UUID, ctx: dict[str, Any], image: CleanImage, kind: str, page: int | None
    ) -> dict[str, Any]:
        key = self.objects.new_key(org, ctx["document_id"], ctx["document_version"])
        tmp = self.objects.temp_path()
        tmp.write_bytes(image.png)
        self.objects.put(key, tmp)
        return {
            "id": uuid.uuid4(),
            "kind": kind,
            "page": page,
            "width": image.width,
            "height": image.height,
            "size_bytes": len(image.png),
            "sha256": image.sha256,
            "storage_key": key,
        }

    async def run(
        self, org: UUID, ctx: dict[str, Any], path: Path, kind: str, sections: list[Section]
    ) -> MediaResult:
        ocr_on = ctx.get("ocr", "auto") == "auto"
        ocr_ready = ocr.available()
        vision_model: str | None = ctx.get("vision_model")
        cid = ctx.get("correlation_id") or ""
        stats: dict[str, Any] = {
            "ocr_pages": 0,
            "images": 0,
            "ocr_images": 0,
            "described": 0,
            "skipped_images": 0,
            "tables": sum(1 for s in sections if s.kind == "table"),
            "errors": 0,
        }
        if ocr_on and not ocr_ready:
            stats["ocr_unavailable"] = True
        result = MediaResult(sections, stats=stats)
        scanned_pages: set[int] = set()

        # 1. scanned PDF pages
        if kind == "pdf" and ocr_on and ocr_ready and ocr.can_render_pdf():
            for s in [
                s
                for s in sections
                if s.kind == "text" and s.page and len(s.text.strip()) < SCANNED_PAGE_CHARS
            ]:
                if stats["ocr_pages"] >= MAX_OCR_PAGES:
                    break
                try:
                    png = await asyncio.to_thread(ocr.render_pdf_page, path, s.page or 1)
                    image = await asyncio.to_thread(clean_image, png)
                    text = await asyncio.to_thread(ocr.ocr_png, image.png)
                except (SandboxError, ImageRejected):
                    stats["errors"] += 1
                    continue
                if text.words < MIN_OCR_WORDS:
                    continue
                asset = self._store(org, ctx, image, "page", s.page)
                result.assets.append(asset)
                s.text, s.kind = text.text, "ocr"
                s.meta = {"asset_id": str(asset["id"]), "ocr_confidence": text.confidence, "ocr_of": "page"}
                stats["ocr_pages"] += 1
                scanned_pages.add(s.page or 0)

        # 2. images
        raws: list[RawImage] = await asyncio.to_thread(document_images, path, kind)  # type: ignore[arg-type]
        seen: set[str] = set()
        for raw in raws:
            if raw.page in scanned_pages:
                continue  # a scanned page's own picture: already OCR'd as the page
            try:
                image = await asyncio.to_thread(
                    clean_image, raw.data, min_side=1 if kind == "image" else MIN_SIDE
                )
            except ImageRejected as exc:
                if kind == "image":
                    raise UnreadableUpload(exc.code, exc.message) from exc
                stats["skipped_images"] += 1
                continue
            if image.sha256 in seen:
                continue
            seen.add(image.sha256)
            asset = self._store(org, ctx, image, "image", raw.page)
            result.assets.append(asset)
            stats["images"] += 1
            base = {"asset_id": str(asset["id"])}
            if ocr_on and ocr_ready:
                try:
                    text = await asyncio.to_thread(ocr.ocr_png, image.png)
                    if text.words >= MIN_OCR_WORDS:
                        sections.append(
                            Section(
                                text.text,
                                page=raw.page,
                                kind="ocr",
                                meta={**base, "ocr_confidence": text.confidence, "ocr_of": "image"},
                            )
                        )
                        stats["ocr_images"] += 1
                except SandboxError:
                    stats["errors"] += 1
            if vision_model and self.describer is not None:
                description = await self.describer.describe(org, vision_model, image.png, cid)
                if description:
                    sections.append(
                        Section(
                            description,
                            page=raw.page,
                            kind="image_description",
                            meta={**base, "described_by": vision_model},
                        )
                    )
                    stats["described"] += 1
                else:
                    stats["errors"] += 1
        return result
