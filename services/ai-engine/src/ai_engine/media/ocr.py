"""OCR with Tesseract and PDF page rendering with Poppler, both through the sandbox."""

import csv
import io
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ai_engine.media import sandbox

MIN_CONFIDENCE = 40  # words Tesseract is less sure of are dropped
RENDER_DPI = 200


@dataclass(frozen=True)
class OcrResult:
    text: str
    confidence: float  # mean word confidence 0..100 over kept words
    words: int


def available() -> bool:
    return sandbox.available("tesseract")


def can_render_pdf() -> bool:
    return sandbox.available("pdftoppm")


def parse_tsv(tsv: str) -> OcrResult:
    """Rebuild lines and paragraphs from Tesseract's TSV, keeping confident words only."""
    lines: dict[tuple[int, int, int, int], list[str]] = {}
    confidences: list[float] = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        word = (row.get("text") or "").strip()
        try:
            conf = float(row.get("conf") or -1)
        except ValueError:
            continue
        if not word or conf < MIN_CONFIDENCE:
            continue
        key = (int(row["page_num"]), int(row["block_num"]), int(row["par_num"]), int(row["line_num"]))
        lines.setdefault(key, []).append(word)
        confidences.append(conf)
    paragraphs: dict[tuple[int, int, int], list[str]] = {}
    for (page, block, par, _), words in sorted(lines.items()):
        paragraphs.setdefault((page, block, par), []).append(" ".join(words))
    text = "\n\n".join("\n".join(p) for _, p in sorted(paragraphs.items()))
    mean = sum(confidences) / len(confidences) if confidences else 0.0
    return OcrResult(text, round(mean, 1), len(confidences))


def ocr_png(png: bytes, lang: str = "eng") -> OcrResult:
    with tempfile.TemporaryDirectory(prefix="ocr-") as tmp:
        (Path(tmp) / "in.png").write_bytes(png)
        out = sandbox.run(["tesseract", "in.png", "stdout", "-l", lang, "--psm", "3", "tsv"], tmp)
    return parse_tsv(out.decode("utf-8", errors="replace"))


def render_pdf_page(pdf: Path, page: int, dpi: int = RENDER_DPI) -> bytes:
    """One page of a PDF as PNG bytes (the caller cleans it like any other image)."""
    with tempfile.TemporaryDirectory(prefix="render-") as tmp:
        (Path(tmp) / "in.pdf").write_bytes(pdf.read_bytes())
        sandbox.run(
            [
                "pdftoppm",
                "-f",
                str(page),
                "-l",
                str(page),
                "-r",
                str(dpi),
                "-png",
                "-singlefile",
                "in.pdf",
                "page",
            ],
            tmp,
            sandbox.Limits(timeout=60, memory_mb=1536),
        )
        out = Path(tmp) / "page.png"
        if not out.is_file():
            raise sandbox.SandboxError("failed")
        return out.read_bytes()
