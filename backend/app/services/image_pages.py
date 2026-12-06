"""Photos and scans made ready for OCR, and shown page by page.

Textract's synchronous API reads PNG, JPEG and TIFF, one page per call, and at most 10 MB. A phone photo can be
25 MB, an iPhone saves HEIC, and a scanner saves one TIFF holding every page. This module opens such a file with
Pillow (HEIC through ``pillow-heif``, registered only here) and gives each page as bytes Textract accepts:

- a single PNG, JPEG or TIFF page that already fits (under ``MAX_SEND_BYTES``, no side over ``MAX_SIDE`` and
  stored upright) is sent exactly as uploaded, so ordinary files read as they always have;
- anything else is turned upright (EXIF orientation), flattened onto white, and written as a JPEG, scaled down
  in steps from the original pixels only as far as the size limit needs, never below ``MIN_LONG_SIDE`` on its
  long side (below that the print is no longer legible, and the page is named as not read instead);
- a TIFF is read frame by frame; the frame number is the page number.

A file is refused, with a plain sentence and never an exception, when it is empty, not an image Pillow can open,
or larger than ``MAX_PIXELS`` pixels (a decompression bomb is small on disk and enormous once decoded; the size
is read from the header before any pixel is decoded). A page that cannot be decoded raises ``FrameUnreadable``
for that page only.
"""

from __future__ import annotations

import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps

MAX_PIXELS = 80_000_000  # 80 megapixels: a 24 MP photo is far inside, a decompression bomb far outside
MAX_SIDE = 10_000  # pixels, either side, of what is sent
MAX_SEND_BYTES = 9 * 1024 * 1024  # Textract's synchronous limit is 10 MB; the rest is margin
MIN_LONG_SIDE = 1_600  # a scaled-down page is never smaller than this
JPEG_QUALITY = 90

EMPTY_IMAGE = "The image file is empty."
NOT_AN_IMAGE = ("This file could not be opened as a photo or scan; it may be damaged. "
                "Ask the client for the file again, or for a PDF.")
IMAGE_TOO_LARGE = (f"This image is too large to read ({MAX_PIXELS // 1_000_000} megapixels is the most). "
                   "Ask the client for a smaller photo, or for a PDF.")
HEIC_UNAVAILABLE = "HEIC photos can't be read on this server right now. Ask the client for a JPG or PDF."
PAGE_UNREADABLE = "This page could not be read; it may be damaged."
PAGE_TOO_LARGE = "This page is too large to send for reading even when scaled down."

_FORMATS = ["PNG", "JPEG", "TIFF", "HEIF"]
_QUARTER_OR_FLIPPED = {2, 3, 4, 5, 6, 7, 8}  # EXIF orientations that are not upright (1)
_HEIC_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs", b"mif1", b"msf1"}


class ImageRefused(Exception):
    """The whole file cannot be read: ``code`` is the parser warning code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class FrameUnreadable(Exception):
    """One page of the file cannot be read; the others still can."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def sniff(head: bytes) -> str | None:
    """"png", "jpeg", "tiff" or "heic" from a file's first bytes; None for anything else."""

    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    if head[4:8] == b"ftyp" and head[8:12] in _HEIC_BRANDS:
        return "heic"
    return None


def _register_heif() -> None:
    try:
        import pillow_heif
    except ImportError as exc:  # pragma: no cover - pillow-heif is in requirements.in
        raise ImageRefused("heic_unavailable", HEIC_UNAVAILABLE) from exc
    pillow_heif.register_heif_opener()  # idempotent


def _open(data: bytes) -> Image.Image:
    if sniff(data[:16]) == "heic":
        _register_heif()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)  # a bomb is an error here, not a log line
            image = Image.open(io.BytesIO(data), formats=_FORMATS)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageRefused("image_too_large", IMAGE_TOO_LARGE) from exc
    except Exception as exc:  # noqa: BLE001 - whatever Pillow raises on bytes that are not an image it reads
        raise ImageRefused("image_unreadable", NOT_AN_IMAGE) from exc
    return image


@dataclass
class PreparedImage:
    """An opened file: how many pages it has, and each page as bytes Textract accepts."""

    image: Image.Image
    data: bytes
    pages: int
    format: str

    def page(self, number: int) -> bytes:
        """Page ``number`` (1-based) as PNG, JPEG or TIFF bytes under the size limits. Raises ``FrameUnreadable``."""

        try:
            self.image.seek(number - 1)
            width, height = self.image.size
            if width <= 0 or height <= 0 or width * height > MAX_PIXELS:
                raise FrameUnreadable("image_too_large", IMAGE_TOO_LARGE)
            if self._fits(width, height):
                return self.data
            return _as_jpeg(self.image)
        except (FrameUnreadable, ImageRefused):
            raise
        except Exception as exc:  # noqa: BLE001 - a damaged frame: this page only
            raise FrameUnreadable("image_page_unreadable", PAGE_UNREADABLE) from exc

    def _fits(self, width: int, height: int) -> bool:
        if self.pages != 1 or self.format not in ("PNG", "JPEG", "TIFF"):
            return False
        if len(self.data) > MAX_SEND_BYTES or max(width, height) > MAX_SIDE:
            return False
        return self.image.getexif().get(0x0112, 1) not in _QUARTER_OR_FLIPPED


def prepare(data: bytes) -> PreparedImage | None:
    """Open an image file. None for a PDF (not an image: the caller sends it as it is). Raises ``ImageRefused``."""

    if not data:
        raise ImageRefused("empty_image", EMPTY_IMAGE)
    if b"%PDF-" in data[:1024]:  # browsers accept junk before the header
        return None
    image = _open(data)
    try:
        width, height = image.size
        if width <= 0 or height <= 0 or width * height > MAX_PIXELS:
            raise ImageRefused("image_too_large", IMAGE_TOO_LARGE)
        frames = int(getattr(image, "n_frames", 1)) if image.format == "TIFF" else 1
    except ImageRefused:
        raise
    except Exception as exc:  # noqa: BLE001 - a TIFF whose frame list is damaged
        raise ImageRefused("image_unreadable", NOT_AN_IMAGE) from exc
    return PreparedImage(image=image, data=data, pages=max(1, frames), format=str(image.format))


def _upright_rgb(image: Image.Image) -> Image.Image:
    image.load()
    image = ImageOps.exif_transpose(image) or image
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        return flat
    if image.mode in ("I;16", "I;16L", "I;16B", "I"):  # 16-bit scans: scale to 8 bits, not to white
        image = image.point(lambda value: value / 256).convert("L")
    return image.convert("RGB")


def _as_jpeg(image: Image.Image) -> bytes:
    """The page upright, as a JPEG under ``MAX_SEND_BYTES`` and ``MAX_SIDE``, scaled down only as needed."""

    full = _upright_rgb(image)
    scale = min(1.0, MAX_SIDE / max(full.size))
    while True:
        width, height = max(1, round(full.width * scale)), max(1, round(full.height * scale))
        sized = full if (width, height) == full.size else full.resize((width, height), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        sized.save(buffer, "JPEG", quality=JPEG_QUALITY, optimize=True)
        if buffer.tell() <= MAX_SEND_BYTES:
            return buffer.getvalue()
        # Bytes grow about with the pixel count: aim a little under the limit, then check again.
        scale *= max(0.5, min(0.9, (MAX_SEND_BYTES / buffer.tell()) ** 0.5 * 0.95))
        if max(round(full.width * scale), round(full.height * scale)) < MIN_LONG_SIDE:
            raise FrameUnreadable("image_page_too_large", PAGE_TOO_LARGE)


def page_png(data: bytes, number: int) -> bytes:
    """Page ``number`` as a PNG for the source pane (upright, at most ``MAX_SIDE`` on a side).
    Raises ``ImageRefused`` for a file that cannot be opened and ``FrameUnreadable`` for the page."""

    prepared = prepare(data)
    if prepared is None:
        raise ImageRefused("image_unreadable", NOT_AN_IMAGE)
    if not 1 <= number <= prepared.pages:
        raise FrameUnreadable("page_not_found", PAGE_UNREADABLE)
    try:
        prepared.image.seek(number - 1)
        width, height = prepared.image.size
        if width * height > MAX_PIXELS:
            raise FrameUnreadable("image_too_large", IMAGE_TOO_LARGE)
        page = _upright_rgb(prepared.image)
        if max(page.size) > MAX_SIDE:
            scale = MAX_SIDE / max(page.size)
            page = page.resize((max(1, round(page.width * scale)), max(1, round(page.height * scale))),
                               Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        page.save(buffer, "PNG")
        return buffer.getvalue()
    except FrameUnreadable:
        raise
    except Exception as exc:  # noqa: BLE001
        raise FrameUnreadable("image_page_unreadable", PAGE_UNREADABLE) from exc
