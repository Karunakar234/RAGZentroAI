"""Structure-aware chunking.

Rules:
- A chunk never crosses a section boundary (page or heading change), so every chunk can cite
  one page and one heading path.
- Within a section, paragraphs are packed up to `size` characters. An oversized paragraph is split
  at sentence ends, then at word boundaries, and only as a last resort mid-word.
- Consecutive chunks of the same section overlap by up to `overlap` characters (word-aligned) so a
  fact spanning a boundary is present in both.
- Output is deterministic: same input and settings give the same chunks.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from ai_engine.ingestion.extract import Section

SENTENCE_END = re.compile(r"(?<=[.!?。！？])\s+")  # noqa: RUF001 - CJK sentence ends are intended


@dataclass(frozen=True)
class Chunk:
    index: int
    content: str
    page: int | None
    headings: list[str] = field(default_factory=list)
    kind: str = "text"  # v0.10: "text" | "ocr" | "table" | "image_description"
    extra: dict[str, Any] = field(default_factory=dict)  # e.g. asset_id, OCR confidence, describing model

    def metadata(self) -> dict[str, Any]:
        meta: dict[str, Any] = {"headings": self.headings}
        if self.kind != "text":
            meta["kind"] = self.kind
        return {**meta, **self.extra}

    def embedding_text(self) -> str:
        """Text sent to the embedding model: the heading path gives each chunk its context."""
        return (" > ".join(self.headings) + "\n\n" + self.content) if self.headings else self.content


def _split_long(text: str, size: int) -> list[str]:
    """Split one paragraph longer than `size`: sentences first, then words, then hard cuts."""
    pieces: list[str] = []
    current = ""
    for sentence in SENTENCE_END.split(text):
        for word in sentence.split(" ") if len(sentence) > size else [sentence]:
            while len(word) > size:  # a single "word" longer than a chunk (URLs, base64…)
                if current:
                    pieces.append(current)
                    current = ""
                pieces.append(word[:size])
                word = word[size:]
            sep = " " if current else ""
            if len(current) + len(sep) + len(word) > size:
                pieces.append(current)
                current = word
            else:
                current += sep + word
    if current:
        pieces.append(current)
    return [p for p in pieces if p.strip()]


def _overlap_tail(text: str, overlap: int) -> str:
    if overlap <= 0 or len(text) <= overlap:
        return "" if overlap <= 0 else text
    tail = text[-overlap:]
    space = tail.find(" ")
    return tail[space + 1 :] if 0 <= space < len(tail) - 1 else tail


def chunk_sections(sections: list[Section], size: int = 1000, overlap: int = 150) -> list[Chunk]:
    if size < 50:
        raise ValueError("chunk size must be at least 50 characters")
    if not 0 <= overlap < size // 2:
        raise ValueError("overlap must be >= 0 and less than half the chunk size")
    chunks: list[Chunk] = []

    for section in sections:
        if section.table is not None:
            chunks += _table_chunks(section, size, len(chunks))
            continue
        units: list[str] = []
        for para in (p.strip() for p in section.text.split("\n\n")):
            if not para:
                continue
            units.extend(_split_long(para, size - overlap) if len(para) > size - overlap else [para])

        current = ""
        previous_tail = ""
        for unit in units:
            candidate = f"{current}\n\n{unit}" if current else unit
            if len(candidate) <= size:
                current = candidate
                continue
            if current:
                chunks.append(
                    Chunk(
                        len(chunks),
                        current,
                        section.page,
                        list(section.headings),
                        section.kind,
                        dict(section.meta),
                    )
                )
                previous_tail = _overlap_tail(current, overlap)
            current = (
                f"{previous_tail} {unit}".strip()
                if previous_tail and len(previous_tail) + 1 + len(unit) <= size
                else unit
            )
        if current:
            chunks.append(
                Chunk(
                    len(chunks),
                    current,
                    section.page,
                    list(section.headings),
                    section.kind,
                    dict(section.meta),
                )
            )
    return chunks


def _table_chunks(section: Section, size: int, start: int) -> list[Chunk]:
    """Rows packed up to `size`, the header repeated in every chunk; rows are never split."""
    table = section.table
    assert table is not None
    out: list[Chunk] = []
    batch: list[list[str]] = []
    first_row = 0

    def emit(rows: list[list[str]], first: int) -> None:
        extra = {
            **section.meta,
            "table": {"columns": table.header, "first_row": first + 1, "rows": len(rows)},
        }
        out.append(
            Chunk(start + len(out), table.render(rows), section.page, list(section.headings), "table", extra)
        )

    for i, row in enumerate(table.rows):
        if batch and len(table.render([*batch, row])) > size:
            emit(batch, first_row)
            batch, first_row = [], i
        batch.append(row)
    if batch or not table.rows:
        emit(batch, first_row)
    return out
