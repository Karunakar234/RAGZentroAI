"""Unit tests: type detection, extraction, chunking, storage keys, file-name cleaning."""

import io
import uuid
import zipfile
from pathlib import Path

import pytest

from ai_engine.ingestion.api import clean_filename
from ai_engine.ingestion.chunker import chunk_sections
from ai_engine.ingestion.detect import UnsupportedFile, detect_type
from ai_engine.ingestion.extract import ExtractionError, Section, extract
from ai_engine.ingestion.storage import LocalObjectStore
from tests.docgen import make_docx, make_pdf


def write(tmp_path: Path, name: str, data: bytes | str) -> Path:
    p = tmp_path / name
    p.write_bytes(data.encode() if isinstance(data, str) else data)
    return p


# ------------------------------------------------------------------ detection
@pytest.mark.parametrize(
    ("name", "data", "kind"),
    [
        ("a.pdf", make_pdf(["hi"]), "pdf"),
        ("a.docx", make_docx([(None, "hi")]), "docx"),
        ("a.html", "<p>hi</p>", "html"),
        ("a.md", "# hi", "markdown"),
        ("a.txt", "hi", "text"),
        ("A.TXT", "hi", "text"),
    ],
)
def test_detects_supported_types(tmp_path: Path, name: str, data: bytes | str, kind: str) -> None:
    assert detect_type(write(tmp_path, name, data), name).kind == kind


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("a.exe", "MZ", "unsupported_type"),
        ("noext", "hi", "unsupported_type"),
        ("a.pdf", "not a pdf", "content_mismatch"),  # extension lies
        ("a.docx", make_pdf(["x"]), "content_mismatch"),
        ("a.txt", b"\x00\x01binary", "content_mismatch"),
        ("a.txt", b"\xff\xfe latin junk \xe9", "content_mismatch"),
        ("a.html", "no markup at all", "content_mismatch"),
        ("a.txt", b"", "empty_file"),
    ],
)
def test_rejects_bad_files(tmp_path: Path, name: str, data: bytes | str, code: str) -> None:
    with pytest.raises(UnsupportedFile) as err:
        detect_type(write(tmp_path, name, data), name)
    assert err.value.code == code


def test_rejects_zip_that_is_not_docx_and_encrypted_docx(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "x")
    with pytest.raises(UnsupportedFile):
        detect_type(write(tmp_path, "a.docx", buf.getvalue()), "a.docx")
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504  # how encrypted Office files are stored
    with pytest.raises(UnsupportedFile) as err:
        detect_type(write(tmp_path, "b.docx", ole), "b.docx")
    assert err.value.code == "encrypted"


# ------------------------------------------------------------------ extraction
def test_pdf_pages_are_kept(tmp_path: Path) -> None:
    sections = extract(write(tmp_path, "a.pdf", make_pdf(["First page (intro)", "Second page"])), "pdf")
    assert [(s.text, s.page) for s in sections] == [("First page (intro)", 1), ("Second page", 2)]


def test_corrupt_pdf_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ExtractionError) as err:
        extract(write(tmp_path, "a.pdf", b"%PDF-1.4\ngarbage"), "pdf")
    assert err.value.code in ("corrupt_file", "no_text")


def test_docx_headings_and_tables(tmp_path: Path) -> None:
    data = make_docx(
        [("Heading1", "Guide"), (None, "Intro text."), ("Heading2", "Setup"), (None, "Install it.")],
        table=[["key", "value"]],
    )
    sections = extract(write(tmp_path, "a.docx", data), "docx")
    assert [s.headings for s in sections] == [["Guide"], ["Guide", "Setup"]]
    assert "key | value" in sections[-1].text


def test_docx_rejects_entity_expansion(tmp_path: Path) -> None:
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;">]>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        "<w:p><w:r><w:t>&b;</w:t></w:r></w:p></w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", bomb)
    with pytest.raises(ExtractionError) as err:
        extract(write(tmp_path, "a.docx", buf.getvalue()), "docx")
    assert err.value.code == "corrupt_file"


def test_html_skips_scripts_and_tracks_headings(tmp_path: Path) -> None:
    html = (
        "<html><head><title>T</title><script>evil()</script></head>"
        "<body><h1>A</h1><p>One</p><h2>B</h2><p>Two</p></body></html>"
    )
    sections = extract(write(tmp_path, "a.html", html), "html")
    assert [(s.headings, s.text) for s in sections] == [(["A"], "One"), (["A", "B"], "Two")]
    assert all("evil" not in s.text for s in sections)


def test_markdown_ignores_hashes_in_code_fences(tmp_path: Path) -> None:
    md = "# Top\n\nintro\n\n```\n# not a heading\n```\n\n## Sub\n\nbody"
    sections = extract(write(tmp_path, "a.md", md), "markdown")
    assert [s.headings for s in sections] == [["Top"], ["Top", "Sub"]]
    assert "# not a heading" in sections[0].text


def test_whitespace_only_file_has_no_text(tmp_path: Path) -> None:
    with pytest.raises(ExtractionError) as err:
        extract(write(tmp_path, "a.txt", "   \n\n  "), "text")
    assert err.value.code == "no_text"


# ------------------------------------------------------------------ chunking
def test_chunks_respect_size_overlap_and_sections() -> None:
    para = " ".join(f"word{i}." for i in range(400))
    sections = [Section(para, 1, ["A"]), Section("short tail", 2, ["B"])]
    chunks = chunk_sections(sections, size=300, overlap=50)
    assert all(len(c.content) <= 300 + 50 + 1 for c in chunks)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert chunks[-1].content == "short tail" and chunks[-1].headings == ["B"] and chunks[-1].page == 2
    first, second = chunks[0].content, chunks[1].content
    assert second.split(" ")[0] in first  # overlap carries words across the boundary
    assert chunks[0].embedding_text().startswith("A\n\n")


def test_chunker_hard_splits_giant_tokens_and_validates_settings() -> None:
    chunks = chunk_sections([Section("x" * 1000, None, [])], size=200, overlap=0)
    assert [len(c.content) for c in chunks] == [200] * 5
    with pytest.raises(ValueError, match="overlap"):
        chunk_sections([Section("x", None, [])], size=200, overlap=100)


# ------------------------------------------------------------------ storage + names
def test_storage_keys_cannot_escape_root(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path)
    org, doc = uuid.uuid4(), uuid.uuid4()
    key = store.new_key(org, doc, 1)
    src = store.temp_path()
    src.write_text("hi")
    store.put(key, src)
    assert store.exists(key) and not src.exists()
    for bad in ("../../etc/passwd", f"{org}/../../x", "/abs/path", key + "/.."):
        with pytest.raises(ValueError):
            store.path(bad)
    store.delete_document(org, doc)
    assert not store.exists(key)


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("report.pdf", "report.pdf"),
        ("C:\\Users\\me\\a b.pdf", "a b.pdf"),
        ("../../etc/passwd", "passwd"),
        ("bad\x00name\n.txt", "badname.txt"),
        ("  spaced   out .md ", "spaced out .md"),
    ],
)
def test_clean_filename(raw: str, clean: str) -> None:
    assert clean_filename(raw) == clean


@pytest.mark.parametrize("raw", ["", "...", "/", "x" * 300])
def test_clean_filename_rejects(raw: str) -> None:
    with pytest.raises(ValueError):
        clean_filename(raw)
