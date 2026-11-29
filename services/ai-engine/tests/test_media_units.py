"""Unit tests for v0.10 multimodal ingestion: image cleaning and limits, the sandbox, OCR, PDF rendering,
tables, chunking of tables, file detection, and image messages for vision models."""

import io
import struct
import sys
import zlib
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

from ai_engine.ingestion.chunker import chunk_sections
from ai_engine.ingestion.detect import UnsupportedFile, detect_type
from ai_engine.ingestion.extract import Section, docx_images, extract
from ai_engine.llm.providers.openai_compat import _message
from ai_engine.llm.types import ChatMessage
from ai_engine.media import ocr, sandbox
from ai_engine.media.images import ImageRejected, clean_image, downscale
from ai_engine.media.tables import Table, find_layout_tables, from_cells
from ai_engine.media.vision import clean_description
from tests.docgen import make_docx, make_pdf_table, scanned_pdf, text_image

needs_ocr = pytest.mark.skipif(
    not (ocr.available() and ocr.can_render_pdf()), reason="tesseract/pdftoppm missing"
)


def png_header_only(width: int, height: int) -> bytes:
    """A PNG whose header claims a size, with one tiny IDAT: decoding would explode, the header does not."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 64))
        + chunk(b"IEND", b"")
    )


# ------------------------------------------------------------------ images
def test_clean_image_reencodes_to_png_and_drops_metadata() -> None:
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "secret-metadata")
    im = Image.new("RGB", (200, 100), "red")
    buf = io.BytesIO()
    im.save(buf, format="PNG", pnginfo=info)
    clean = clean_image(buf.getvalue())
    assert clean.png.startswith(b"\x89PNG") and b"secret-metadata" not in clean.png
    assert (clean.width, clean.height) == (200, 100) and len(clean.sha256) == 64
    jpeg = clean_image(text_image(["hello"], fmt="JPEG"))
    assert jpeg.png.startswith(b"\x89PNG")


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (png_header_only(50_000, 50_000), "too_large"),  # decompression bomb: refused from the header
        (png_header_only(13_000, 10), "too_large"),  # one side too long
        (b"\x89PNG\r\n\x1a\n" + b"garbage" * 10, "corrupt_file"),
        (text_image(["x"])[:200], "corrupt_file"),  # truncated
        (b"%PDF-1.4 not an image", "corrupt_file"),
        (b"", "empty_file"),
    ],
)
def test_clean_image_rejects_dangerous_or_broken_input(data: bytes, code: str) -> None:
    with pytest.raises(ImageRejected) as exc:
        clean_image(data)
    assert exc.value.code == code


def test_clean_image_size_floor_and_format_allow_list() -> None:
    small = io.BytesIO()
    Image.new("RGB", (20, 20)).save(small, format="PNG")
    with pytest.raises(ImageRejected, match="too small"):
        clean_image(small.getvalue(), min_side=48)
    ico = io.BytesIO()
    Image.new("RGB", (64, 64)).save(ico, format="ICO")
    with pytest.raises(ImageRejected) as exc:
        clean_image(ico.getvalue())
    assert exc.value.code == "unsupported_type"


def test_animated_gif_keeps_the_first_frame_and_downscale() -> None:
    frames = [Image.new("RGB", (2000, 1000), c) for c in ("blue", "green")]
    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:])
    clean = clean_image(buf.getvalue())
    assert (clean.width, clean.height) == (2000, 1000)
    with Image.open(io.BytesIO(downscale(clean.png, 500))) as small:
        assert small.size == (500, 250)
    assert downscale(clean_image(text_image(["a"], size=(300, 100))).png, 500).startswith(b"\x89PNG")


# ------------------------------------------------------------------ sandbox
def test_sandbox_enforces_timeout_memory_and_missing_tools(tmp_path: Path) -> None:
    with pytest.raises(sandbox.SandboxError, match="tool_missing"):
        sandbox.run(["definitely-not-a-tool-xyz"], str(tmp_path))
    with pytest.raises(sandbox.SandboxError, match="timeout"):
        sandbox.run(["sleep", "5"], str(tmp_path), sandbox.Limits(timeout=0.5))
    hog = [sys.executable, "-c", "x = bytearray(900 * 1024 * 1024)"]
    with pytest.raises(sandbox.SandboxError, match="failed"):
        sandbox.run(hog, str(tmp_path), sandbox.Limits(memory_mb=256))
    assert sandbox.run(["echo", "ok"], str(tmp_path)).strip() == b"ok"
    # the environment is minimal: no inherited secrets
    env = sandbox.run(["env"], str(tmp_path)).decode()
    assert "RAGZ_" not in env and "DATABASE" not in env


# ------------------------------------------------------------------ OCR
def test_parse_tsv_keeps_confident_words_in_reading_order() -> None:
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t0\t0\t1\t1\t96\tHello\n"
        "5\t1\t1\t1\t1\t2\t0\t0\t1\t1\t20\tn0ise\n"
        "5\t1\t1\t1\t1\t3\t0\t0\t1\t1\t90\tworld\n"
        "5\t1\t1\t1\t2\t1\t0\t0\t1\t1\t88\tsecond\n"
        "5\t1\t2\t1\t1\t1\t0\t0\t1\t1\t91\tblock\n"
        "1\t1\t0\t0\t0\t0\t0\t0\t1\t1\t-1\t\n"
    )
    r = ocr.parse_tsv(tsv)
    assert r.text == "Hello world\nsecond\n\nblock" and r.words == 4 and r.confidence == 91.2


@needs_ocr
def test_ocr_reads_text_from_an_image_and_a_scanned_pdf_page(tmp_path: Path) -> None:
    r = ocr.ocr_png(clean_image(text_image(["Warehouse 7 opens at 6 AM"])).png)
    assert "Warehouse 7 opens at 6 AM" in r.text and r.confidence > 80
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(scanned_pdf([["Page one"], ["Invoice 4471 total 980 dollars"]]))
    page = clean_image(ocr.render_pdf_page(pdf, 2))
    assert "Invoice 4471 total 980 dollars" in ocr.ocr_png(page.png).text


# ------------------------------------------------------------------ tables
def test_layout_tables_are_found_and_removed_from_the_text() -> None:
    text = "Price list\n\nItem      Price    Stock\nWidget    12.50    40\nGadget    8.00     15\n\nThanks"
    rest, tables = find_layout_tables(text)
    assert len(tables) == 1 and tables[0].header == ["Item", "Price", "Stock"]
    assert tables[0].rows == [["Widget", "12.50", "40"], ["Gadget", "8.00", "15"]]
    assert "Widget" not in rest and "Price list" in rest and "Thanks" in rest
    assert find_layout_tables("Just  two  lines\nwith  gaps  here")[1] == []  # fewer than 3 rows
    assert from_cells([["only"]]) is None and from_cells([["a", "b"]]) is None
    padded = from_cells([["a", "b", "c"], ["1"]])
    assert padded is not None and padded.rows == [["1", "", ""]]
    assert Table(["a|b", "c"], [["1", "2"]]).render().startswith("| a/b | c |")


def test_pdf_and_docx_tables_become_table_sections(tmp_path: Path) -> None:
    pdf = tmp_path / "t.pdf"
    pdf.write_bytes(
        make_pdf_table("Price list", [["Item", "Price"], ["Widget", "12.50"], ["Gadget", "8.00"]])
    )
    sections = extract(pdf, "pdf")
    assert [s.kind for s in sections] == ["text", "table"] and sections[1].table is not None
    assert sections[1].page == 1 and sections[0].text == "Price list"
    docx = tmp_path / "t.docx"
    docx.write_bytes(
        make_docx(
            [("Heading1", "Rates"), (None, "Our rates.")],
            table=[["Plan", "Price"], ["Basic", "5"], ["Pro", "20"]],
        )
    )
    kinds = [(s.kind, s.headings) for s in extract(docx, "docx")]
    assert kinds == [("text", ["Rates"]), ("table", ["Rates"])]


def test_long_tables_are_chunked_by_rows_with_the_header_repeated() -> None:
    table = Table(
        ["Region", "Manager", "Phone"], [[f"Region {i}", f"Manager {i}", f"555-01{i:02d}"] for i in range(40)]
    )
    chunks = chunk_sections([Section(table.render(), page=3, kind="table", table=table)], size=300, overlap=0)
    assert len(chunks) > 3
    assert all(c.content.startswith("| Region | Manager | Phone |") and c.kind == "table" for c in chunks)
    rows = [line for c in chunks for line in c.content.split("\n")[2:]]
    assert len(rows) == 40 and rows[0] == "| Region 0 | Manager 0 | 555-0100 |"  # no row lost or split
    assert chunks[1].metadata()["table"]["first_row"] == chunks[0].metadata()["table"]["rows"] + 1
    assert chunks[0].metadata()["kind"] == "table" and chunks[0].page == 3
    plain = chunk_sections([Section("hello world", kind="ocr", meta={"asset_id": "a1"})])
    assert plain[0].metadata() == {"headings": [], "kind": "ocr", "asset_id": "a1"}


# ------------------------------------------------------------------ detection and documents
def test_image_detection_by_content(tmp_path: Path) -> None:
    png = tmp_path / "a.png"
    png.write_bytes(text_image(["x"]))
    assert detect_type(png, "photo.png").kind == "image"
    jpg = tmp_path / "a.jpg"
    jpg.write_bytes(text_image(["x"], fmt="JPEG"))
    assert detect_type(jpg, "photo.jpeg").mime == "image/jpeg"
    with pytest.raises(UnsupportedFile):
        detect_type(png, "photo.jpg.pdf")  # PNG bytes named .pdf
    fake = tmp_path / "b.png"
    fake.write_bytes(b"<svg onload=alert(1)>")
    with pytest.raises(UnsupportedFile, match="not a PNG or JPEG"):
        detect_type(fake, "b.png")


def test_docx_images_are_found(tmp_path: Path) -> None:
    docx = tmp_path / "d.docx"
    docx.write_bytes(make_docx([(None, "See the photo.")], images=[text_image(["hi"]), b"tiny"]))
    found = docx_images(docx)
    assert len(found) == 2 and found[0].data.startswith(b"\x89PNG")


# ------------------------------------------------------------------ vision messages
def test_image_messages_for_providers() -> None:
    m = ChatMessage(role="user", content="describe", images=["aGVsbG8="])
    assert _message(m) == {
        "role": "user",
        "content": [
            {"type": "text", "text": "describe"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,aGVsbG8="}},
        ],
    }
    assert _message(ChatMessage(role="user", content="hi")) == {"role": "user", "content": "hi"}
    assert ChatMessage(role="user", content="hi").model_dump(exclude_none=True) == {
        "role": "user",
        "content": "hi",
    }
    with pytest.raises(ValueError):
        ChatMessage(role="user", content="x", images=["é"])
    with pytest.raises(ValueError):
        ChatMessage(role="user", content="x", images=["a"] * 5)


def test_clean_description() -> None:
    assert (
        clean_description("<think>hm</think>  A chart   showing sales by month.  ")
        == "A chart showing sales by month."
    )
    assert clean_description("ok") is None
    assert 1490 <= len(clean_description("word " * 1000) or "") <= 1500
