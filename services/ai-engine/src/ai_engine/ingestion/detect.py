"""File type detection from CONTENT, not just the name.

Uploads are untrusted. The extension must be one we support AND the bytes must match it:
- PDF   starts with "%PDF-"
- DOCX  is a ZIP whose entries include word/document.xml, isn't encrypted, and whose total
        uncompressed size is bounded (zip-bomb guard)
- MD / TXT / HTML  are valid UTF-8 text without NUL bytes (HTML must also look like markup)
- PNG / JPEG  start with their signatures; the image itself is decoded (with pixel limits) only by the worker
"""

import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Kind = Literal["pdf", "docx", "html", "markdown", "text", "image"]

EXTENSIONS: dict[str, Kind] = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".html": "html",
    ".htm": "html",
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
}
MIME: dict[Kind, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "html": "text/html",
    "markdown": "text/markdown",
    "text": "text/plain",
    "image": "image/png",  # uploads are re-encoded to PNG when processed
}
MAX_DOCX_UNCOMPRESSED = 200 * 1024 * 1024
MAX_DOCX_ENTRIES = 5_000


class UnsupportedFile(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DetectedType:
    kind: Kind
    mime: str


def extension_kind(filename: str) -> Kind:
    ext = Path(filename).suffix.lower()
    kind = EXTENSIONS.get(ext)
    if kind is None:
        allowed = ", ".join(sorted(EXTENSIONS))
        raise UnsupportedFile(
            "unsupported_type", f"Unsupported file type '{ext or '(none)'}'. Allowed: {allowed}."
        )
    return kind


def _check_text(path: Path, *, html: bool) -> None:
    sample = path.read_bytes()[:1_048_576]
    if b"\x00" in sample:
        raise UnsupportedFile("content_mismatch", "The file contains binary data, not text.")
    try:
        text = sample.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # The sample may end in the middle of a multi-byte character; only fail on earlier errors.
        if exc.start < len(sample) - 4:
            raise UnsupportedFile("content_mismatch", "Text files must be UTF-8 encoded.") from exc
        text = sample[: exc.start].decode("utf-8-sig")
    if html and "<" not in text[:65_536]:
        raise UnsupportedFile("content_mismatch", "The file does not look like HTML.")


def _check_docx(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise UnsupportedFile("too_large", "The DOCX file has too many parts.")
            if sum(i.file_size for i in infos) > MAX_DOCX_UNCOMPRESSED:
                raise UnsupportedFile("too_large", "The DOCX file expands to more than 200 MB.")
            if any(i.flag_bits & 0x1 for i in infos):
                raise UnsupportedFile("encrypted", "Password-protected documents are not supported.")
            if "word/document.xml" not in {i.filename for i in infos}:
                raise UnsupportedFile(
                    "content_mismatch", "The file is a ZIP archive but not a Word document."
                )
    except zipfile.BadZipFile as exc:
        raise UnsupportedFile("content_mismatch", "The file is not a valid DOCX document.") from exc


def detect_type(path: Path, filename: str) -> DetectedType:
    kind = extension_kind(filename)
    with path.open("rb") as fh:
        head = fh.read(8)
    if not head:
        raise UnsupportedFile("empty_file", "The file is empty.")
    if kind == "pdf":
        if not head.startswith(b"%PDF-"):
            raise UnsupportedFile("content_mismatch", "The file is not a valid PDF.")
    elif kind == "docx":
        if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            # OLE container: a password-protected DOCX (or a legacy .doc renamed)
            raise UnsupportedFile(
                "encrypted", "Password-protected or legacy Word files are not supported. Save as .docx."
            )
        if not head.startswith(b"PK\x03\x04"):
            raise UnsupportedFile("content_mismatch", "The file is not a valid DOCX document.")
        _check_docx(path)
    elif kind == "image":
        if not head.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
            raise UnsupportedFile("content_mismatch", "The file is not a PNG or JPEG image.")
        return DetectedType(kind, "image/jpeg" if head.startswith(b"\xff\xd8\xff") else "image/png")
    else:
        if head.startswith((b"%PDF-", b"PK\x03\x04")):
            raise UnsupportedFile("content_mismatch", "The file content does not match its extension.")
        _check_text(path, html=kind == "html")
    return DetectedType(kind, MIME[kind])
