"""Photos and scans on the way to OCR (DB-3): HEIC photos, photos over Textract's size limit, multi-page TIFFs.

Every Textract call is a recording stub: nothing here reaches AWS. Images are drawn by the tests themselves.
"""

from __future__ import annotations

import io
import random
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from backend.app.adapters.parsers.aws_textract_parser import AwsTextractParser
from backend.app.services import file_renderer, image_pages
from backend.app.services.parser_service import OCR_MAX_PAGES, ParserService
from backend.app.services.pdf_scan_pages import OCR_PAGE_LIMIT, SCAN_CAP_REACHED
from backend.app.services.textract_calls import register_textract_gate, register_textract_hook

pillow_heif = pytest.importorskip("pillow_heif")


class Stub:
    """A Textract client that records the bytes it is given and answers one line per call: ``Page <n> text``."""

    def __init__(self) -> None:
        self.documents: list[bytes] = []

    def analyze_document(self, **kwargs: Any) -> dict[str, Any]:
        self.documents.append(kwargs["Document"]["Bytes"])
        n = len(self.documents)
        return {"Blocks": [{"Id": f"line-{n}", "BlockType": "LINE", "Text": f"Usage {n}00 therms", "Page": 1,
                            "Confidence": 99.0}]}


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Stub:
    monkeypatch.setenv("TEXTRACT_ENABLED", "true")
    return Stub()


@pytest.fixture
def ledger() -> Iterator[list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []
    remove = register_textract_hook(records.append)
    try:
        yield records
    finally:
        remove()


def _service(stub: Stub) -> ParserService:
    live = AwsTextractParser(client_factory=lambda name, **kw: stub, feature_types=["FORMS", "TABLES"])
    return ParserService(live_textract_parser=live)


def _read(stub: Stub, path: Path, mime: str | None = None) -> dict:
    return _service(stub).parse_document(path, "DOC-1", "RUN-1", mime_type=mime)


def _noise(width: int, height: int, seed: int = 1) -> Image.Image:
    return Image.frombytes("RGB", (width, height), random.Random(seed).randbytes(width * height * 3))


def _file(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _png(width: int = 200, height: int = 100, color: tuple[int, int, int] = (250, 250, 250)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, "PNG")
    return buffer.getvalue()


def _jpeg_with_orientation(width: int, height: int, orientation: int) -> bytes:
    exif = Image.Exif()
    exif[0x0112] = orientation
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (240, 240, 240)).save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


def _tiff(frames: list[Image.Image], **options: Any) -> bytes:
    buffer = io.BytesIO()
    frames[0].save(buffer, "TIFF", save_all=True, append_images=frames[1:], **options)
    return buffer.getvalue()


def _size_of(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as image:
        return image.size


# --- large photos ---------------------------------------------------------------------------------
def test_a_24_mb_photo_is_sent_under_the_limit_and_still_legible(tmp_path: Path, stub: Stub) -> None:
    buffer = io.BytesIO()
    _noise(3000, 2000).save(buffer, "JPEG", quality=100, subsampling=0)  # noise does not compress: a ~24 MB photo
    photo = buffer.getvalue()
    assert len(photo) > 24_000_000
    assert len(photo) < 25 * 1024 * 1024  # inside the upload limit

    output = _read(stub, _file(tmp_path, "meter.jpg", photo))

    assert output["status"] == "parsed" and [b["text"] for b in output["text_blocks"]] == ["Usage 100 therms"]
    (sent,) = stub.documents
    assert len(sent) <= image_pages.MAX_SEND_BYTES < 10 * 1024 * 1024
    width, height = _size_of(sent)
    assert max(width, height) >= image_pages.MIN_LONG_SIDE  # scaled to fit, not shrunk to a thumbnail
    assert abs(width / height - 3000 / 2000) < 0.01  # same shape


def test_a_photo_that_fits_is_sent_exactly_as_uploaded(tmp_path: Path, stub: Stub) -> None:
    png = _png()
    _read(stub, _file(tmp_path, "scan.png", png))
    assert stub.documents == [png]


def test_a_photo_stored_sideways_is_turned_upright_before_it_is_read(tmp_path: Path, stub: Stub) -> None:
    _read(stub, _file(tmp_path, "phone.jpg", _jpeg_with_orientation(300, 200, 6)))  # a landscape sensor, held upright
    (sent,) = stub.documents
    assert _size_of(sent) == (200, 300)


def test_an_upright_photo_with_an_orientation_tag_of_1_is_sent_as_uploaded(tmp_path: Path, stub: Stub) -> None:
    photo = _jpeg_with_orientation(300, 200, 1)
    _read(stub, _file(tmp_path, "phone.jpg", photo))
    assert stub.documents == [photo]


def test_a_side_over_10000_pixels_is_scaled_down(tmp_path: Path, stub: Stub) -> None:
    buffer = io.BytesIO()
    Image.new("L", (12_000, 700), 255).save(buffer, "PNG")  # a long strip, tiny on disk
    _read(stub, _file(tmp_path, "strip.png", buffer.getvalue()))
    (sent,) = stub.documents
    assert _size_of(sent) == (10_000, 583)


def test_transparency_is_flattened_onto_white(tmp_path: Path, stub: Stub) -> None:
    buffer = io.BytesIO()
    image = Image.new("RGBA", (12_000, 40), (0, 0, 0, 0))  # over the side limit, so it is re-encoded
    image.save(buffer, "PNG")
    _read(stub, _file(tmp_path, "clear.png", buffer.getvalue()))
    with Image.open(io.BytesIO(stub.documents[0])) as sent:
        assert sent.convert("RGB").getpixel((5, 5)) == (255, 255, 255)


# --- HEIC ---------------------------------------------------------------------------------------------
def _heic(width: int = 320, height: int = 240) -> bytes:
    pillow_heif.register_heif_opener()
    image = Image.new("RGB", (width, height), (230, 230, 230))
    for x in range(0, width, 8):
        image.putpixel((x, 5), (0, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, "HEIF", quality=90)
    return buffer.getvalue()


@pytest.mark.parametrize("name", ["IMG_0001.heic", "IMG_0001.HEIC", "IMG_0001.heif"])
def test_a_heic_photo_is_converted_to_jpeg_and_read(tmp_path: Path, stub: Stub, name: str) -> None:
    output = _read(stub, _file(tmp_path, name, _heic()), "image/heic")
    assert output["status"] == "parsed" and output["text_blocks"][0]["text"] == "Usage 100 therms"
    (sent,) = stub.documents
    assert sent.startswith(b"\xff\xd8\xff") and _size_of(sent) == (320, 240)


def test_a_file_named_heic_that_is_really_a_png_is_read_by_its_content(tmp_path: Path, stub: Stub) -> None:
    png = _png()
    output = _read(stub, _file(tmp_path, "photo.heic", png), "image/heic")
    assert output["status"] == "parsed"
    assert stub.documents == [png]


# --- multi-page TIFF -------------------------------------------------------------------------------
def test_a_3_page_tiff_is_read_page_by_page_and_every_page_is_counted(tmp_path: Path, stub: Stub,
                                                                       ledger: list[dict[str, Any]]) -> None:
    frames = [Image.new("RGB", (300, 200), (shade, shade, shade)) for shade in (250, 240, 230)]
    output = _read(stub, _file(tmp_path, "contract.tif", _tiff(frames)))

    assert len(stub.documents) == 3
    assert [_size_of(d) for d in stub.documents] == [(300, 200)] * 3
    assert output["status"] == "parsed"
    assert [(b["page_number"], b["text"]) for b in output["text_blocks"]] == [
        (1, "Usage 100 therms"), (2, "Usage 200 therms"), (3, "Usage 300 therms")]
    assert [p["page_number"] for p in output["pages"]] == [1, 2, 3]
    assert [r["pages"] for r in ledger] == [1, 1, 1] and sum(r["pages"] for r in ledger) == 3
    assert all(r["ok"] for r in ledger)
    assert {r["page_number"] for r in output["source_references"]} == {1, 2, 3}
    assert any(w["code"] == "ocr_applied" and "page 1, 2, 3" in w["message"] for w in output["warnings"])


def test_a_single_page_tiff_that_fits_is_sent_unchanged(tmp_path: Path, stub: Stub) -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (300, 200), (250, 250, 250)).save(buffer, "TIFF")
    _read(stub, _file(tmp_path, "scan.tiff", buffer.getvalue()))
    assert stub.documents == [buffer.getvalue()]


def test_a_tiff_frame_that_cannot_be_decoded_is_named_and_the_others_are_read(tmp_path: Path, stub: Stub) -> None:
    frames = [_noise(120, 90, seed) for seed in (1, 2, 3)]
    data = bytearray(_tiff(frames, compression="tiff_lzw"))
    with Image.open(io.BytesIO(bytes(data))) as probe:
        probe.seek(1)
        offset, count = probe.tag_v2[273][0], probe.tag_v2[279][0]
    data[offset + 40: offset + 40 + count // 2] = b"\xff" * (count // 2)  # frame 2's compressed data

    output = _read(stub, _file(tmp_path, "mixed.tif", bytes(data)))

    assert len(stub.documents) == 2
    assert output["status"] == "partial"
    assert [b["page_number"] for b in output["text_blocks"]] == [1, 3]
    failed = [w for w in output["warnings"] if w["code"] == "ocr_page_failed"]
    assert [w["message"] for w in failed] == ["Page 2 is a scan and could not be read."]


def test_a_200_page_tiff_reads_the_cap_and_names_the_rest(tmp_path: Path, stub: Stub) -> None:
    frames = [Image.new("L", (16, 16), 255) for _ in range(200)]
    output = _read(stub, _file(tmp_path, "archive.tif", _tiff(frames)))

    assert len(stub.documents) == OCR_MAX_PAGES == 50
    assert output["status"] == "partial"
    (limit,) = [w for w in output["warnings"] if w["code"] == OCR_PAGE_LIMIT]
    assert limit["message"].startswith("Pages 51-200 are scans and were not read")


def test_when_the_monthly_limit_is_reached_the_pages_left_are_named_and_no_more_calls_are_made(
        tmp_path: Path, stub: Stub) -> None:
    allowed = iter([None, None])  # two pages allowed, then the limit
    remove = register_textract_gate(lambda request: next(allowed, SCAN_CAP_REACHED))
    try:
        frames = [Image.new("RGB", (40, 40), (250, 250, 250)) for _ in range(4)]
        output = _read(stub, _file(tmp_path, "limit.tif", _tiff(frames)))
    finally:
        remove()
    assert len(stub.documents) == 2
    assert output["status"] == "partial"
    assert any(w["code"] == SCAN_CAP_REACHED and w["message"].startswith("Pages 3-4 are scans") for w in output["warnings"])


# --- files that cannot be read ----------------------------------------------------------------------------
def _halt(output: dict) -> tuple[str, str]:
    assert output["status"] == "failed" and output["text_blocks"] == []
    (warning,) = output["warnings"]
    assert warning["severity"] == "error"
    return warning["code"], warning["message"]


def test_a_0_byte_image_is_refused_without_a_call(tmp_path: Path, stub: Stub) -> None:
    code, message = _halt(_read(stub, _file(tmp_path, "empty.jpg", b"")))
    assert (code, message) == ("empty_image", image_pages.EMPTY_IMAGE) and stub.documents == []


@pytest.mark.parametrize("name", ["junk.png", "junk.heic", "junk.tif"])
def test_bytes_that_are_not_an_image_are_refused_without_a_call(tmp_path: Path, stub: Stub, name: str) -> None:
    code, message = _halt(_read(stub, _file(tmp_path, name, b"not an image at all" * 20)))
    assert (code, message) == ("image_unreadable", image_pages.NOT_AN_IMAGE) and stub.documents == []


def test_a_decompression_bomb_is_refused_with_a_plain_message_before_it_is_decoded(tmp_path: Path, stub: Stub) -> None:
    bomb = io.BytesIO()
    Image.new("1", (12_000, 12_000), 1).save(bomb, "PNG")  # 144 megapixels, a few hundred KB on disk
    assert len(bomb.getvalue()) < 1024 * 1024
    code, message = _halt(_read(stub, _file(tmp_path, "bomb.png", bomb.getvalue())))
    assert (code, message) == ("image_too_large", image_pages.IMAGE_TOO_LARGE) and stub.documents == []
    assert "megapixels" in message and "Traceback" not in message


def test_an_enormous_bomb_that_pillow_itself_refuses_is_refused_the_same_way(tmp_path: Path, stub: Stub) -> None:
    # A PNG header that claims 60,000 x 60,000 pixels (3.6 gigapixels): Pillow raises on open.
    png = _png(8, 8)
    header = png[:16] + struct.pack(">II", 60_000, 60_000) + png[24:]
    code, _ = _halt(_read(stub, _file(tmp_path, "huge.png", header)))
    assert code in ("image_too_large", "image_unreadable") and stub.documents == []


def test_a_pdf_saved_under_an_image_name_is_sent_as_it_is(tmp_path: Path, stub: Stub) -> None:
    pdf = b"%PDF-1.4\n% fictional\n"
    _read(stub, _file(tmp_path, "scan.png", pdf))
    assert stub.documents == [pdf]


# --- showing the pages ----------------------------------------------------------------------------------------------
def test_a_tiff_and_a_heic_are_shown_as_png_pages(tmp_path: Path) -> None:
    tiff = _file(tmp_path, "contract.tif", _tiff([Image.new("RGB", (60, 40), (250, 250, 250)) for _ in range(3)]))
    assert file_renderer.pages(tiff, "contract.tif") == {"pages": 3, "kind": "image"}
    for number in (1, 3):
        response = file_renderer.page_image_response(tiff, "contract.tif", number)
        assert response.media_type == "image/png" and _size_of(bytes(response.body)) == (60, 40)
    for number in (0, 4):
        with pytest.raises(file_renderer.RenderError) as missing:
            file_renderer.page_image_response(tiff, "contract.tif", number)
        assert (missing.value.status, missing.value.reason) == (404, file_renderer.PAGE_NOT_FOUND)

    heic = _file(tmp_path, "IMG.heic", _heic())
    assert file_renderer.pages(heic, "IMG.heic") == {"pages": 1, "kind": "image"}
    assert _size_of(bytes(file_renderer.page_image_response(heic, "IMG.heic", 1).body)) == (320, 240)
    with pytest.raises(file_renderer.RenderError) as preview:  # never the original bytes inline
        file_renderer.preview_response(heic, "IMG.heic")
    assert preview.value.status == 415


def test_a_damaged_tiff_cannot_be_shown_and_says_so(tmp_path: Path) -> None:
    damaged = _file(tmp_path, "bad.tif", b"II*\x00" + b"\xff" * 60)
    with pytest.raises(file_renderer.RenderError) as caught:
        file_renderer.pages(damaged, "bad.tif")
    assert (caught.value.status, caught.value.reason) == (422, file_renderer.IMAGE_UNREADABLE)


def test_the_page_count_of_a_stored_reply_image() -> None:
    tiff = _tiff([Image.new("L", (20, 20), 255) for _ in range(4)])
    assert file_renderer.page_count_of("image/tiff", tiff) == 4
    assert file_renderer.page_count_of("image/tiff", b"II*\x00junk") is None
    assert file_renderer.page_count_of("image/png", _png()) == 1
    assert file_renderer.page_count_of("image/heic", _heic()) == 1
