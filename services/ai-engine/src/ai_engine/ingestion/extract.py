"""Text extraction that keeps document STRUCTURE (pages, headings) for citations.

Every extractor returns a list of Sections. A section is a run of text sharing the same page and
heading path. Content is untrusted: we only read text, never execute or follow anything in it
(no scripts, no external entities, no links). Hard limits stop resource exhaustion.
"""

import re
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar
from xml.etree.ElementTree import Element  # type only; parsing goes through defusedxml

from defusedxml import ElementTree

from ai_engine.ingestion.detect import Kind

MAX_PAGES = 2_000
MAX_TEXT_CHARS = 5_000_000


class ExtractionError(Exception):
    """Permanent failure: retrying the same bytes would fail again."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Section:
    text: str
    page: int | None = None
    headings: list[str] = field(default_factory=list)


def _normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _guard(sections: list[Section]) -> list[Section]:
    sections = [s for s in sections if s.text.strip()]
    if not sections:
        raise ExtractionError(
            "no_text", "No text could be extracted (scanned PDFs need OCR, planned for v0.10)."
        )
    if sum(len(s.text) for s in sections) > MAX_TEXT_CHARS:
        raise ExtractionError(
            "too_large", f"The document contains more than {MAX_TEXT_CHARS:,} characters of text."
        )
    return sections


# ------------------------------------------------------------------ PDF
def extract_pdf(path: Path) -> list[Section]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(path, strict=False)
        if reader.is_encrypted:
            raise ExtractionError("encrypted", "Password-protected PDFs are not supported.")
        if len(reader.pages) > MAX_PAGES:
            raise ExtractionError("too_large", f"The PDF has more than {MAX_PAGES} pages.")
        sections: list[Section] = []
        total = 0
        for number, page in enumerate(reader.pages, start=1):
            text = _normalize(page.extract_text() or "")
            total += len(text)
            if total > MAX_TEXT_CHARS:
                raise ExtractionError("too_large", "The PDF contains too much text.")
            sections.append(Section(text, page=number))
    except ExtractionError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        raise ExtractionError("corrupt_file", "The PDF could not be read; it may be damaged.") from exc
    return _guard(sections)


# ------------------------------------------------------------------ DOCX
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
HEADING_STYLE = re.compile(r"^(?:Heading|Title)\s?(\d*)$", re.IGNORECASE)


def _para_text(p: Element) -> str:
    parts: list[str] = []
    for node in p.iter():
        if node.tag == f"{W}t" and node.text:
            parts.append(node.text)
        elif node.tag == f"{W}tab":
            parts.append("\t")
        elif node.tag in (f"{W}br", f"{W}cr"):
            parts.append("\n")
    return "".join(parts)


def extract_docx(path: Path) -> list[Section]:
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml")
        root = ElementTree.fromstring(xml)  # defusedxml: no entity expansion, no external entities
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise ExtractionError("corrupt_file", "The DOCX file could not be read; it may be damaged.") from exc
    except Exception as exc:  # defusedxml raises its own errors for forbidden XML constructs
        raise ExtractionError("corrupt_file", "The DOCX file contains unsupported XML.") from exc

    body = root.find(f"{W}body")
    if body is None:
        raise ExtractionError("corrupt_file", "The DOCX file has no document body.")
    sections: list[Section] = []
    headings: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            sections.append(Section(_normalize("\n\n".join(buffer)), headings=list(headings)))
            buffer.clear()

    for block in body:
        if block.tag == f"{W}p":
            style = block.find(f"{W}pPr/{W}pStyle")
            style_id = style.get(f"{W}val", "") if style is not None else ""
            text = _para_text(block).strip()
            m = HEADING_STYLE.match(style_id)
            if m and text:
                flush()
                level = int(m.group(1)) if m.group(1) else 1
                del headings[level - 1 :]
                headings.append(text)
            elif text:
                buffer.append(text)
        elif block.tag == f"{W}tbl":
            rows = []
            for tr in block.iter(f"{W}tr"):
                cells = [_para_text(tc).strip() for tc in tr.iter(f"{W}tc")]
                rows.append(" | ".join(cells))
            if rows:
                buffer.append("\n".join(rows))
    flush()
    return _guard(sections)


# ------------------------------------------------------------------ HTML
class _HtmlText(HTMLParser):
    SKIP: ClassVar[frozenset[str]] = frozenset(
        {"script", "style", "noscript", "template", "svg", "head", "iframe", "object"}
    )
    BLOCK: ClassVar[frozenset[str]] = frozenset(
        {
            "p",
            "div",
            "section",
            "article",
            "li",
            "ul",
            "ol",
            "table",
            "tr",
            "br",
            "pre",
            "blockquote",
            "header",
            "footer",
            "main",
            "aside",
            "dd",
            "dt",
            "figcaption",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sections: list[Section] = []
        self.headings: list[str] = []
        self.buffer: list[str] = []
        self.skip_depth = 0
        self.heading_level: int | None = None
        self.heading_text: list[str] = []

    def _flush(self) -> None:
        text = _normalize("".join(self.buffer))
        if text:
            self.sections.append(Section(text, headings=list(self.headings)))
        self.buffer = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self.skip_depth += 1
        elif re.fullmatch(r"h[1-6]", tag) and not self.skip_depth:
            self._flush()
            self.heading_level, self.heading_text = int(tag[1]), []
        elif tag in self.BLOCK:
            self.buffer.append("\n")
        elif tag == "td":
            self.buffer.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skip_depth = max(0, self.skip_depth - 1)
        elif re.fullmatch(r"h[1-6]", tag) and self.heading_level is not None:
            title = _normalize("".join(self.heading_text))
            if title:
                del self.headings[self.heading_level - 1 :]
                self.headings.append(title)
            self.heading_level = None
        elif tag in self.BLOCK:
            self.buffer.append("\n")

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        (self.heading_text if self.heading_level is not None else self.buffer).append(data)


def extract_html(text: str) -> list[Section]:
    parser = _HtmlText()
    parser.feed(text)
    parser.close()
    parser._flush()
    return _guard(parser.sections)


# ------------------------------------------------------------------ Markdown / text
HEADING_MD = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def extract_markdown(text: str) -> list[Section]:
    sections: list[Section] = []
    headings: list[str] = []
    buffer: list[str] = []
    in_code = False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
        m = None if in_code else HEADING_MD.match(line)
        if m:
            if buffer:
                sections.append(Section(_normalize("\n".join(buffer)), headings=list(headings)))
                buffer = []
            level = len(m.group(1))
            del headings[level - 1 :]
            headings.append(m.group(2).strip())
        else:
            buffer.append(line)
    if buffer:
        sections.append(Section(_normalize("\n".join(buffer)), headings=list(headings)))
    return _guard(sections)


def extract_text(text: str) -> list[Section]:
    return _guard([Section(_normalize(text))])


def _read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8-sig", errors="replace")


def extract(path: Path, kind: Kind) -> list[Section]:
    """Dispatch by detected kind. Raises ExtractionError on permanent problems."""
    if kind == "pdf":
        return extract_pdf(path)
    if kind == "docx":
        return extract_docx(path)
    if kind == "html":
        return extract_html(_read_text(path))
    if kind == "markdown":
        return extract_markdown(_read_text(path))
    return extract_text(_read_text(path))
