"""Untrusted images in, clean PNGs out.

Every image (an upload, or one embedded in a PDF or DOCX) is decoded with Pillow under explicit limits and
re-encoded as a fresh PNG: metadata, colour profiles, animation frames and any trailing bytes are dropped,
and the server only ever stores and serves images it produced itself.
"""

import hashlib
import io
import warnings
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

MAX_INPUT_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 40_000_000  # ~ 8000 x 5000
MAX_SIDE = 12_000
MIN_SIDE = 48  # smaller embedded images are icons, bullets or spacers
ALLOWED_FORMATS = {"PNG", "JPEG", "GIF", "BMP", "TIFF", "WEBP"}

# Pillow's own guard: DecompressionBombError above 2x this, a warning above it (made an error below)
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class ImageRejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CleanImage:
    png: bytes
    width: int
    height: int
    sha256: str


def clean_image(data: bytes, *, min_side: int = 1) -> CleanImage:
    """Validate and re-encode. Raises ImageRejected with a stable code."""
    if not data:
        raise ImageRejected("empty_file", "The image is empty.")
    if len(data) > MAX_INPUT_BYTES:
        raise ImageRejected("too_large", "The image is larger than 25 MB.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as probe:
                fmt = probe.format or ""
                width, height = probe.size  # read from the header: nothing is decoded yet
                if fmt not in ALLOWED_FORMATS:
                    raise ImageRejected("unsupported_type", "This image format is not supported.")
                if width > MAX_SIDE or height > MAX_SIDE or width * height > MAX_PIXELS:
                    raise ImageRejected("too_large", "The image has too many pixels.")
                if min(width, height) < min_side:
                    raise ImageRejected("too_small", "The image is too small to be useful.")
                probe.verify()  # structural check without full decoding
            with Image.open(io.BytesIO(data)) as im:
                im.seek(0)  # first frame only
                im.load()
                mode = "RGBA" if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info else "RGB"
                if im.mode in ("1", "L", "I;16"):
                    mode = "L"
                clean = Image.new(mode, im.size)
                clean.paste(im.convert(mode))
    except ImageRejected:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageRejected("too_large", "The image expands to too many pixels.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError) as exc:
        raise ImageRejected("corrupt_file", "The image could not be read; it may be damaged.") from exc
    out = io.BytesIO()
    clean.save(out, format="PNG", optimize=True)
    png = out.getvalue()
    return CleanImage(png, clean.width, clean.height, hashlib.sha256(png).hexdigest())


def downscale(png: bytes, max_side: int = 1024) -> bytes:
    """A smaller copy for a vision model (our own PNG, so decoding it is safe)."""
    with Image.open(io.BytesIO(png)) as im:
        if max(im.size) <= max_side:
            return png
        im.thumbnail((max_side, max_side))
        out = io.BytesIO()
        im.save(out, format="PNG")
        return out.getvalue()
