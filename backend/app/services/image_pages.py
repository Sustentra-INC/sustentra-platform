"""Photos and scans made ready for OCR, and shown page by page, within a fixed memory budget.

Textract's synchronous API reads PNG, JPEG and TIFF, one page per call, and at most 10 MB. A phone photo can be
25 MB, an iPhone saves HEIC, and a scanner saves one TIFF holding every page. This module opens such a file with
Pillow (HEIC through the decode-only ``pi-heif``, registered only here) and gives each page as bytes Textract accepts:

- a single PNG, JPEG or TIFF page that already fits (under ``MAX_SEND_BYTES``, no side over ``MAX_SIDE`` and
  stored upright) is sent exactly as uploaded, and is never decoded (only its header is read);
- anything else is shrunk first, then turned upright and written as a JPEG: a JPEG is decoded at a reduced scale
  (``draft``), any other format is reduced by an integer factor the moment it is loaded, so at most one full-size
  decode exists at a time; a copy is made only when a step needs one (a flip or a rotation, a colour mode
  change). The page is at most ``REREAD_LONG_SIDE`` pixels on its long side, and smaller only as far as the size limit
  needs, never below ``MIN_LONG_SIDE`` (below that the print is no longer legible, and the page is named as not read);
- a TIFF is read frame by frame; the frame number is the page number.

Memory is bounded three ways: a page whose decoded size (pixels x bands) is over ``MAX_DECODE_BYTES`` is refused
before any pixel is decoded; at most ``MAX_CONCURRENT_DECODES`` pages are decoded at once in a process; and a page
for the source pane is drawn at most ``PANE_LONG_SIDE`` pixels long, as a JPEG.

A TIFF's frames are counted by walking its directory chain (``count_tiff_frames``), which stops at ``MAX_FRAMES``:
Pillow's own ``n_frames`` is quadratic, and a file with 200,000 tiny frames is 23 MB.

A file is refused, with a plain sentence and never an exception, when it is empty, not an image Pillow can open,
or larger than ``MAX_PIXELS`` pixels (a decompression bomb is small on disk and enormous once decoded; the size
is read from the header before any pixel is decoded). A page that cannot be decoded raises ``FrameUnreadable``
for that page only.
"""

from __future__ import annotations

import io
import struct
import threading
import warnings
from dataclasses import dataclass

from PIL import Image

MAX_PIXELS = 80_000_000  # 80 megapixels: a 24 MP photo is far inside, a decompression bomb far outside
Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # Pillow's own guard, for any other use of Pillow in this process
MAX_DECODE_BYTES = 230_000_000  # pixels x bands of one decoded page: RGB up to 76 MP (an A3 600 dpi scan is 70 MP)
MAX_HEIC_DECODE_BYTES = 150_000_000  # a HEIC decode holds about 2.5x its pixels (libheif's buffer, a bytes copy, Pillow's)
BIG_DECODE_BYTES = 64_000_000  # above this a page is only ever reduced by a whole factor, never resized from full size
MAX_CONCURRENT_DECODES = 2  # per process
DECODE_MEMORY_BUDGET = 480_000_000  # estimated peak bytes of all decodes running in a process at once (api: 896 MB)
REDUCE_BAND_ROWS = 32  # output rows built per step when a big page is reduced: no whole-page temporary
_PEAK_FACTOR = {"HEIF": 2.5, "TIFF": 1.4, "PNG": 1.3}  # peak memory of a decode, as a multiple of its pixels x bands
MAX_SIDE = 10_000  # pixels, either side, of what is sent as it is
REREAD_LONG_SIDE = 4_000  # a page that has to be re-encoded is brought to at most this long side first
#                           (an A3 scan at 600 dpi becomes about 200 dpi, an A4 one 300)
MAX_SEND_BYTES = 9 * 1024 * 1024  # Textract's synchronous limit is 10 MB; the rest is margin
MIN_LONG_SIDE = 1_600  # a scaled-down page is never smaller than this
JPEG_QUALITY = 90
PANE_LONG_SIDE = 2_500  # a page shown in the source pane
PANE_JPEG_QUALITY = 85
MAX_FRAMES = 500  # frames counted in a TIFF; the walk stops here

EMPTY_IMAGE = "The image file is empty."
NOT_AN_IMAGE = ("This file could not be opened as a photo or scan; it may be damaged. "
                "Ask the client for the file again, or for a PDF.")
IMAGE_TOO_LARGE = (f"This image is too large to read ({MAX_PIXELS // 1_000_000} megapixels is the most). "
                   "Ask the client for a smaller photo, or for a PDF.")
HEIC_UNAVAILABLE = "HEIC photos can't be read on this server right now. Ask the client for a JPG or PDF."
PAGE_UNREADABLE = "This page could not be read; it may be damaged."
PAGE_TOO_LARGE = "This page is too large to send for reading even when scaled down."

_FORMATS = ["PNG", "JPEG", "TIFF", "HEIF"]
_NOT_UPRIGHT = {2, 3, 4, 5, 6, 7, 8}  # EXIF orientations that are not upright (1)
_HEIC_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs", b"mif1", b"msf1"}
_TRANSPOSE = {  # EXIF orientation -> what turns the stored picture upright
    2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180, 4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE, 6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}
_BANDS = {"1": 1, "L": 1, "P": 1, "I;16": 2, "I;16L": 2, "I;16B": 2, "I": 4, "F": 4, "LA": 2, "RGB": 3, "YCbCr": 3,
          "LAB": 3, "HSV": 3, "RGBA": 4, "CMYK": 4, "RGBX": 4}


class _DecodeGate:
    """At most ``MAX_CONCURRENT_DECODES`` decodes at once in this process, and together no more than
    ``DECODE_MEMORY_BUDGET`` estimated bytes: a decode waits its turn. One bigger than the whole budget runs alone."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._running = 0
        self._used = 0

    def __call__(self, cost: int) -> "_Slot":
        return _Slot(self, min(cost, DECODE_MEMORY_BUDGET))

    def enter(self, cost: int) -> None:
        with self._condition:
            while self._running >= MAX_CONCURRENT_DECODES or (self._running and self._used + cost > DECODE_MEMORY_BUDGET):
                self._condition.wait()
            self._running += 1
            self._used += cost

    def leave(self, cost: int) -> None:
        with self._condition:
            self._running -= 1
            self._used -= cost
            self._condition.notify_all()


class _Slot:
    def __init__(self, gate: _DecodeGate, cost: int) -> None:
        self._gate, self._cost = gate, cost

    def __enter__(self) -> None:
        self._gate.enter(self._cost)

    def __exit__(self, *exc: object) -> None:
        self._gate.leave(self._cost)


_decodes = _DecodeGate()


def _cost(image: Image.Image) -> int:
    """Estimated peak memory of decoding this page, from its header: pixels x bands x what its format needs."""

    return int(_decoded_bytes(image) * _PEAK_FACTOR.get(str(image.format), 1.0))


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
    if head.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")):
        return "tiff"
    if head[4:8] == b"ftyp" and head[8:12] in _HEIC_BRANDS:
        return "heic"
    return None


def count_tiff_frames(data: bytes, limit: int = MAX_FRAMES) -> int:
    """How many frames (image file directories) a TIFF or BigTIFF has, up to ``limit``, by walking the chain of
    next-directory offsets: one hop per frame, a loop stops the walk, and nothing is decoded. A chain that breaks
    counts the frames before the break."""

    if data[:2] not in (b"II", b"MM"):
        return 1
    little = data[:2] == b"II"
    order = "<" if little else ">"
    magic = struct.unpack_from(order + "H", data, 2)[0] if len(data) >= 4 else 0
    big = magic == 43
    if big:
        if len(data) < 16:
            return 1
        offset = struct.unpack_from(order + "Q", data, 8)[0]
        count_format, entry_size, count_size, next_format, next_size = "Q", 20, 8, "Q", 8
    else:
        if len(data) < 8:
            return 1
        offset = struct.unpack_from(order + "I", data, 4)[0]
        count_format, entry_size, count_size, next_format, next_size = "H", 12, 2, "I", 4
    seen: set[int] = set()
    frames = 0
    while offset and offset not in seen and frames < limit:
        if offset + count_size > len(data):
            break
        seen.add(offset)
        entries = struct.unpack_from(order + count_format, data, offset)[0]
        link = offset + count_size + entries * entry_size
        if link + next_size > len(data):
            break
        frames += 1
        offset = struct.unpack_from(order + next_format, data, link)[0]
    return max(1, frames)


def _tiff_orientation_at(data: bytes, frame: int) -> tuple[str, int, int] | None:
    """(byte order, offset of the tag's value, its value) for the Orientation tag of the TIFF frame number ``frame``
    (0-based), read from the directory itself; None when the frame has no usable Orientation tag."""

    if data[:2] not in (b"II", b"MM") or len(data) < 16:
        return None
    order = "<" if data[:2] == b"II" else ">"
    big = struct.unpack_from(order + "H", data, 2)[0] == 43
    count_format, entry_size, count_size, next_format, next_size, value_at = (
        ("Q", 20, 8, "Q", 8, 12) if big else ("H", 12, 2, "I", 4, 8))
    offset = struct.unpack_from(order + ("Q" if big else "I"), data, 8 if big else 4)[0]
    seen: set[int] = set()
    for index in range(frame + 1):
        if not offset or offset in seen or offset + count_size > len(data):
            return None
        seen.add(offset)
        entries = struct.unpack_from(order + count_format, data, offset)[0]
        first = offset + count_size
        link = first + entries * entry_size
        if link + next_size > len(data):
            return None
        if index == frame:
            for entry in range(entries):
                at = first + entry * entry_size
                tag, kind, count = struct.unpack_from(order + "HHI", data, at) if not big else (
                    *struct.unpack_from(order + "HH", data, at), struct.unpack_from(order + "Q", data, at + 4)[0])
                if tag == 274 and kind == 3 and count == 1:
                    return order, at + value_at, struct.unpack_from(order + "H", data, at + value_at)[0]
            return None
        offset = struct.unpack_from(order + next_format, data, link)[0]
    return None


def _register_heif() -> None:
    try:
        import pi_heif
    except ImportError as exc:  # pragma: no cover - pi-heif is in requirements.in
        raise ImageRefused("heic_unavailable", HEIC_UNAVAILABLE) from exc
    pi_heif.register_heif_opener()  # idempotent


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


def _decoded_bytes(image: Image.Image) -> int:
    return image.width * image.height * _BANDS.get(image.mode, 4)


def _orientation(image: Image.Image) -> int:
    try:
        return int(image.getexif().get(0x0112, 1) or 1)
    except Exception:  # noqa: BLE001 - an unreadable tag is an upright photo
        return 1


@dataclass
class PreparedImage:
    """An opened file: how many pages it has, and each page as bytes Textract accepts. Pages are opened one at a
    time from the bytes, so no decoded page outlives the call that asked for it."""

    data: bytes
    pages: int
    format: str
    more: bool = False  # a TIFF with more frames than ``MAX_FRAMES``: ``pages`` is the count the walk stopped at

    def _frame(self, number: int) -> Image.Image:
        image = _open(self.data)
        try:
            if number > 1:
                image.seek(number - 1)  # a TIFF: forward through the directory chain, nothing decoded
            width, height = image.size
            if width <= 0 or height <= 0 or width * height > MAX_PIXELS:
                raise FrameUnreadable("image_too_large", IMAGE_TOO_LARGE)
        except (FrameUnreadable, ImageRefused):
            raise
        except Exception as exc:  # noqa: BLE001 - a damaged frame: this page only
            raise FrameUnreadable("image_page_unreadable", PAGE_UNREADABLE) from exc
        return image

    def page(self, number: int) -> bytes:
        """Page ``number`` (1-based) as PNG, JPEG or TIFF bytes under the size limits. Raises ``FrameUnreadable``."""

        image = self._frame(number)
        try:
            if self.pages == 1 and self._fits(image):
                return self.data
            with _decodes(_cost(image)):
                return _as_jpeg(image, self.data, number)
        except (FrameUnreadable, ImageRefused):
            raise
        except Exception as exc:  # noqa: BLE001 - a damaged frame: this page only
            raise FrameUnreadable("image_page_unreadable", PAGE_UNREADABLE) from exc
        finally:
            image.close()

    def _fits(self, image: Image.Image) -> bool:
        if self.format not in ("PNG", "JPEG", "TIFF"):
            return False
        if len(self.data) > MAX_SEND_BYTES or max(image.size) > MAX_SIDE:
            return False
        return _orientation(image) not in _NOT_UPRIGHT


def prepare(data: bytes, *, frame_limit: int = MAX_FRAMES) -> PreparedImage | None:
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
        frames = count_tiff_frames(data, frame_limit) if image.format == "TIFF" else 1
        return PreparedImage(data=data, pages=frames, format=str(image.format),
                             more=image.format == "TIFF" and frames >= frame_limit)
    except ImageRefused:
        raise
    except Exception as exc:  # noqa: BLE001 - a TIFF whose frame list is damaged
        raise ImageRefused("image_unreadable", NOT_AN_IMAGE) from exc
    finally:
        image.close()


def _shrunk(image: Image.Image, long_side: int) -> Image.Image:
    """The page loaded no larger than ``long_side`` on its long side, at the least memory: a JPEG is decoded at a
    reduced scale, any other page is reduced by an integer factor straight after it is loaded (the full-size
    decode is dropped as soon as this returns), and the last step to the exact size works on the small result."""

    if max(image.size) > long_side and image.format == "JPEG":
        image.draft(None, (max(1, image.width * long_side // max(image.size)),
                           max(1, image.height * long_side // max(image.size))))
    if _decoded_bytes(image) > (MAX_HEIC_DECODE_BYTES if image.format == "HEIF" else MAX_DECODE_BYTES):
        raise FrameUnreadable("image_too_large", IMAGE_TOO_LARGE)
    image.load()
    longest = max(image.size)
    if longest <= long_side:
        return image
    factor = longest // long_side
    if _decoded_bytes(image) > BIG_DECODE_BYTES and longest / max(factor, 1) > long_side:
        factor += 1  # a big page is reduced past the target rather than resized from its full size
    reduced = _reduce(image, factor) if factor > 1 else image
    if max(reduced.size) > long_side:
        scale = long_side / max(reduced.size)
        reduced = reduced.resize((max(1, round(reduced.width * scale)), max(1, round(reduced.height * scale))),
                                 Image.Resampling.LANCZOS)
    image.close()  # the full-size decode is not needed any more: free it before anything else is built
    return reduced


def _reduce(image: Image.Image, factor: int) -> Image.Image:
    """The loaded page reduced by a whole ``factor`` (and brought to 8-bit grey or RGB), built a band of rows at a
    time: ``Image.reduce`` on the whole page holds a temporary a ``factor``th the size of the page as well."""

    width, height = image.size
    out: Image.Image | None = None
    step = factor * REDUCE_BAND_ROWS
    for top in range(0, height, step):
        part = _rgb(image.crop((0, top, width, min(height, top + step)))).reduce(factor)
        if out is None:
            out = Image.new(part.mode, (-(-width // factor), -(-height // factor)))
        out.paste(part, (0, top // factor))
    assert out is not None
    return out


def _heif_small(data: bytes, long_side: int) -> Image.Image:
    """A HEIC photo decoded and brought to at most ``long_side`` on its long side, without Pillow holding a second
    copy of the pixels: pi-heif's decoded buffer (libheif's own memory, not a copy) is read a band of rows at a
    time. (Through ``Image.open(...).load()`` a 48 MP photo holds three copies at once.)
    pi-heif has already turned the picture upright, so no orientation is applied after this."""

    import pi_heif

    try:
        heif = pi_heif.open_heif(data, convert_hdr_to_8bit=True)
        picture = heif[0]
        width, height = picture.size
        mode = str(picture.mode)
        if width * height * _BANDS.get(mode, 4) > MAX_HEIC_DECODE_BYTES:
            raise FrameUnreadable("image_too_large", IMAGE_TOO_LARGE)
        raw = memoryview(picture.data)  # a view of libheif's buffer: picture and heif must outlive every use of it
        stride = int(picture.stride)
        longest = max(width, height)
        factor = max(1, longest // long_side)
        if longest / factor > long_side and width * height * _BANDS.get(mode, 4) > BIG_DECODE_BYTES:
            factor += 1
        out: Image.Image | None = None
        step = max(factor, 1) * REDUCE_BAND_ROWS
        for top in range(0, height, step):
            rows = min(step, height - top)
            part = _rgb(Image.frombytes(mode, (width, rows), raw[top * stride:(top + rows) * stride], "raw", mode, stride))
            part = part.reduce(factor) if factor > 1 else part
            if out is None:
                out = Image.new(part.mode, (-(-width // factor), -(-height // factor)))
            out.paste(part, (0, top // factor))
        assert out is not None
        raw.release()
        del picture, heif  # the libheif buffer goes here, with every band already copied out
        if max(out.size) > long_side:
            scale = long_side / max(out.size)
            out = out.resize((max(1, round(out.width * scale)), max(1, round(out.height * scale))),
                             Image.Resampling.LANCZOS)
        return out
    except FrameUnreadable:
        raise
    except Exception as exc:  # noqa: BLE001 - a HEIC libheif cannot decode: this page only
        raise FrameUnreadable("image_page_unreadable", PAGE_UNREADABLE) from exc


def _upright(image: Image.Image, orientation: int) -> Image.Image:
    return image.transpose(_TRANSPOSE[orientation]) if orientation in _TRANSPOSE else image


def _rgb(image: Image.Image) -> Image.Image:
    """The page as 8-bit RGB (or grey, which a JPEG holds as it is), converted only when its mode needs it."""

    if image.mode in ("RGB", "L"):
        return image
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        return flat
    if image.mode in ("I;16", "I;16L", "I;16B", "I"):  # 16-bit scans: scale to 8 bits, not to white
        return image.point(lambda value: value / 256).convert("L")
    return image.convert("RGB")


def _small_upright(image: Image.Image, data: bytes, number: int, long_side: int) -> Image.Image:
    """The page no larger than ``long_side``, upright, as 8-bit grey or RGB."""

    if image.format == "HEIF":
        return _heif_small(data, long_side)
    if image.format == "TIFF":
        # Pillow turns a TIFF upright itself when it loads it, and a rotated decode costs about 4 bytes per pixel
        # instead of 3 (575 MB against 330 MB for an A3 scan). So the Orientation tag is set to 1 in a copy of the
        # bytes, the page is decoded and shrunk as stored, and the small page is turned here.
        found = _tiff_orientation_at(data, number - 1)
        if found is not None and found[2] in _TRANSPOSE:
            order, at, orientation = found
            plain = bytearray(data)
            struct.pack_into(order + "H", plain, at, 1)
            image.close()
            image = _open(bytes(plain))
            image.seek(number - 1)
            del plain
            return _rgb(_upright(_shrunk(image, long_side), orientation))
        return _rgb(_shrunk(image, long_side))  # no tag we can read: Pillow's own handling stands
    return _rgb(_upright(_shrunk(image, long_side), _orientation(image)))


def _as_jpeg(image: Image.Image, data: bytes, number: int) -> bytes:
    """The page upright, as a JPEG under ``MAX_SEND_BYTES`` and ``MAX_SIDE``, scaled down only as needed."""

    full = _small_upright(image, data, number, REREAD_LONG_SIDE)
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


def page_jpeg(data: bytes, number: int, *, long_side: int = PANE_LONG_SIDE) -> bytes:
    """Page ``number`` as a JPEG for the source pane: upright, at most ``long_side`` pixels on its long side.
    Raises ``ImageRefused`` for a file that cannot be opened and ``FrameUnreadable`` for the page."""

    prepared = prepare(data)
    if prepared is None:
        raise ImageRefused("image_unreadable", NOT_AN_IMAGE)
    if not 1 <= number <= prepared.pages:
        raise FrameUnreadable("page_not_found", PAGE_UNREADABLE)
    image = prepared._frame(number)
    try:
        with _decodes(_cost(image)):
            page = _small_upright(image, data, number, long_side)
            buffer = io.BytesIO()
            page.save(buffer, "JPEG", quality=PANE_JPEG_QUALITY)
            return buffer.getvalue()
    except (FrameUnreadable, ImageRefused):
        raise
    except Exception as exc:  # noqa: BLE001
        raise FrameUnreadable("image_page_unreadable", PAGE_UNREADABLE) from exc
    finally:
        image.close()
