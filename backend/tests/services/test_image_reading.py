"""Photos and scans on the way to OCR (DB-3): HEIC photos, photos over Textract's size limit, multi-page TIFFs.

Every Textract call is a recording stub: nothing here reaches AWS. Images are drawn by the tests themselves.
"""

from __future__ import annotations

import base64
import io
import random
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from backend.app.adapters.parsers.aws_textract_parser import AwsTextractParser
from backend.app.services import file_renderer, image_pages, page_cache
from backend.app.services.parser_service import OCR_MAX_PAGES, ParserService
from backend.app.services.pdf_scan_pages import OCR_PAGE_LIMIT, SCAN_CAP_REACHED
from backend.app.services.textract_calls import register_textract_gate, register_textract_hook

pytest.importorskip("pi_heif")  # decode-only: the HEIC below was written once by a tool that can encode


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
    assert _size_of(sent) == (4_000, 234)  # a page that is re-encoded is brought to 4,000 px first


def test_transparency_is_flattened_onto_white(tmp_path: Path, stub: Stub) -> None:
    buffer = io.BytesIO()
    image = Image.new("RGBA", (12_000, 40), (0, 0, 0, 0))  # over the side limit, so it is re-encoded
    image.save(buffer, "PNG")
    _read(stub, _file(tmp_path, "clear.png", buffer.getvalue()))
    with Image.open(io.BytesIO(stub.documents[0])) as sent:
        assert sent.convert("RGB").getpixel((5, 5)) == (255, 255, 255)


# --- HEIC ---------------------------------------------------------------------------------------------
_HEIC_320X240 = base64.b64decode(
    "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"
)  # a fictional 320 x 240 grey page with a dotted line near the top


def _heic() -> bytes:
    return _HEIC_320X240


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
def test_a_tiff_and_a_heic_are_shown_as_jpeg_pages(tmp_path: Path) -> None:
    tiff = _file(tmp_path, "contract.tif", _tiff([Image.new("RGB", (60, 40), (250, 250, 250)) for _ in range(3)]))
    assert file_renderer.pages(tiff, "contract.tif") == {"pages": 3, "kind": "image"}
    for number in (1, 3):
        response = file_renderer.page_image_response(tiff, "contract.tif", number)
        assert response.media_type == "image/jpeg" and _size_of(bytes(response.body)) == (60, 40)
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


# --- memory and time bounds (DB-3 review) ------------------------------------------------------------------------
def _tiff_with_frames(count: int) -> bytes:
    """A TIFF of ``count`` 1 x 1 frames, written byte by byte (Pillow's writer is slow at this size)."""

    out = bytearray(b"II*\x00" + struct.pack("<I", 8))
    position = 8
    for index in range(count):
        entries = 9
        pixels = position + 2 + entries * 12 + 4
        tags = [(256, 3, 1, 1), (257, 3, 1, 1), (258, 3, 1, 8), (259, 3, 1, 1), (262, 3, 1, 1), (273, 4, 1, pixels),
                (277, 3, 1, 1), (278, 3, 1, 1), (279, 4, 1, 1)]
        block = struct.pack("<H", entries) + b"".join(struct.pack("<HHII", t, k, c, v) for t, k, c, v in tags)
        block += struct.pack("<I", pixels + 1 if index < count - 1 else 0) + b"\xff"
        out += block
        position += len(block)
    return bytes(out)


def test_frames_are_counted_by_a_bounded_walk_not_pillows_quadratic_count(tmp_path: Path) -> None:
    import time

    data = _tiff_with_frames(100_000)  # Pillow's n_frames takes about 20 s on this file
    started = time.perf_counter()
    prepared = image_pages.prepare(data)
    counted = time.perf_counter() - started
    assert prepared is not None and prepared.pages == image_pages.MAX_FRAMES and prepared.more
    assert counted < 1.0, counted
    path = _file(tmp_path, "many.tif", data)
    started = time.perf_counter()
    assert file_renderer.pages(path, "many.tif") == {"pages": file_renderer.MAX_PAGES, "kind": "image"}
    assert file_renderer.page_count_of("image/tiff", data) == file_renderer.MAX_PAGES
    assert time.perf_counter() - started < 2.0
    # the last page the pane offers is reached by walking forward, not by counting everything
    started = time.perf_counter()
    assert file_renderer.page_image_response(path, "many.tif", file_renderer.MAX_PAGES).media_type == "image/jpeg"
    assert time.perf_counter() - started < 2.0


def test_the_frame_walk_survives_a_loop_a_cut_and_bigtiff() -> None:
    looped = bytearray(_tiff_with_frames(3))
    struct.pack_into("<I", looped, 8 + 2 + 9 * 12, 8)  # frame 1's next-directory offset points at frame 1 itself
    assert image_pages.count_tiff_frames(bytes(looped)) == 1
    assert image_pages.count_tiff_frames(_tiff_with_frames(5)[:200]) >= 1  # cut inside a directory
    assert image_pages.count_tiff_frames(b"II*\x00\x08\x00\x00\x00") == 1
    assert image_pages.count_tiff_frames(b"not a tiff") == 1
    assert image_pages.count_tiff_frames(_tiff_with_frames(7)) == 7
    buffer = io.BytesIO()
    Image.new("L", (8, 8)).save(buffer, "TIFF", save_all=True, append_images=[Image.new("L", (8, 8))], big_tiff=True)
    assert image_pages.count_tiff_frames(buffer.getvalue()) == 2


def test_a_tiff_over_the_page_cap_names_that_the_count_stopped(tmp_path: Path, stub: Stub) -> None:
    output = _read(stub, _file(tmp_path, "huge.tif", _tiff_with_frames(2_000)))
    assert len(stub.documents) == OCR_MAX_PAGES
    (limit,) = [w for w in output["warnings"] if w["code"] == OCR_PAGE_LIMIT]
    assert limit["message"].startswith(f"Pages {OCR_MAX_PAGES + 1}-{image_pages.MAX_FRAMES} are scans")
    assert "may hold more pages" in limit["message"]


def test_the_source_pane_page_is_a_bounded_jpeg(tmp_path: Path) -> None:
    big = Image.new("RGB", (9_000, 6_000), (250, 250, 250))
    path = _file(tmp_path, "scan.tif", _tiff([big], compression="tiff_lzw"))
    response = file_renderer.page_image_response(path, "scan.tif", 1)
    assert response.media_type == "image/jpeg" and bytes(response.body).startswith(b"\xff\xd8\xff")
    width, height = _size_of(bytes(response.body))
    assert max(width, height) <= image_pages.PANE_LONG_SIDE and abs(width / height - 1.5) < 0.01
    assert len(response.body) < 500_000


def test_a_rendered_page_is_kept_by_file_and_page_and_the_cache_has_a_size_cap(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAGE_CACHE_DIR", str(tmp_path / "cache"))
    path = _file(tmp_path, "scan.tif", _tiff([Image.new("RGB", (400, 300), (n, n, n)) for n in (200, 210, 220)]))
    drawn: list[int] = []
    real = image_pages.page_jpeg
    monkeypatch.setattr(image_pages, "page_jpeg", lambda data, number, **kw: drawn.append(number) or real(data, number, **kw))
    first = file_renderer.page_image_response(path, "scan.tif", 2)
    again = file_renderer.page_image_response(path, "scan.tif", 2)
    other = file_renderer.page_image_response(path, "scan.tif", 3)
    assert bytes(first.body) == bytes(again.body) != bytes(other.body)
    assert drawn == [2, 3]  # page 2 was decoded once
    changed = _file(tmp_path, "scan.tif", _tiff([Image.new("RGB", (400, 300), (5, 5, 5))] * 3))  # same name, new bytes
    file_renderer.page_image_response(changed, "scan.tif", 2)
    assert drawn == [2, 3, 2]
    files = sorted((tmp_path / "cache").glob("*.jpg"))
    assert len(files) == 3
    page_cache.trim(tmp_path / "cache", limit=files[0].stat().st_size + 1)
    assert 1 <= len(list((tmp_path / "cache").glob("*.jpg"))) < 3  # the oldest went first


def test_at_most_two_pages_are_decoded_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import time

    running = peak = 0
    lock = threading.Lock()
    real = image_pages._shrunk

    def slow(image: Image.Image, long_side: int) -> Image.Image:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        try:
            return real(image, long_side)
        finally:
            with lock:
                running -= 1

    monkeypatch.setattr(image_pages, "_shrunk", slow)
    data = _tiff([Image.new("RGB", (300, 200), (200, 200, 200)) for _ in range(2)])
    threads = [threading.Thread(target=image_pages.page_jpeg, args=(data, 1 + n % 2)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert 1 <= peak <= image_pages.MAX_CONCURRENT_DECODES


def test_a_page_over_the_decode_memory_budget_is_refused_before_it_is_decoded(
        tmp_path: Path, stub: Stub, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(image_pages, "MAX_DECODE_BYTES", 10_000)
    buffer = io.BytesIO()
    Image.new("RGB", (400, 300), (250, 250, 250)).save(buffer, "TIFF", compression="tiff_lzw")
    flipped = _tiff([Image.new("RGB", (400, 300)), Image.new("RGB", (400, 300))])  # 2 pages: always re-encoded
    output = _read(stub, _file(tmp_path, "big.tif", flipped))
    assert stub.documents == [] and output["status"] == "failed"


def test_a_big_page_is_read_in_bounded_memory(tmp_path: Path) -> None:
    """A 36 MP (108 MB decoded) two-page scan, read in a fresh process: the growth over the same process after its
    imports is far below what whole-page copies (about 4 x 108 MB) would need."""

    import subprocess
    import sys
    import textwrap

    page = Image.new("RGB", (6_000, 6_000), (252, 252, 250))
    path = _file(tmp_path, "scan.tif", _tiff([page, page], compression="tiff_lzw"))
    code = textwrap.dedent(f"""
        import resource, sys
        from backend.app.services import image_pages
        def peak():
            value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            return value / 1e6 if sys.platform == "darwin" else value / 1e3
        data = open({str(path)!r}, "rb").read()
        base = peak()
        prepared = image_pages.prepare(data)
        for number in (1, 2):
            image_pages.page_jpeg(data, number)
            assert len(prepared.page(number)) < 9 * 1024 * 1024
        print(peak() - base)
    """)
    root = Path(__file__).resolve().parents[3]
    done = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=120,
                          env={**__import__("os").environ, "PYTHONPATH": str(root)})
    assert done.returncode == 0, done.stderr[-500:]
    assert float(done.stdout.strip().splitlines()[-1]) < 260, done.stdout  # MB over the imports


# --- TIFF orientation: Pillow turns a TIFF upright when it loads it, so it is never turned a second time ----------
def _oriented_tiff(frames: int, orientation: int = 6) -> bytes:
    images = [Image.new("RGB", (400, 200), (200 + 10 * n,) * 3) for n in range(frames)]
    buffer = io.BytesIO()
    images[0].save(buffer, "TIFF", save_all=frames > 1, append_images=images[1:], tiffinfo={274: orientation})
    return buffer.getvalue()


def test_a_single_frame_tiff_stored_sideways_is_sent_and_shown_upright(tmp_path: Path, stub: Stub) -> None:
    path = _file(tmp_path, "turned.tif", _oriented_tiff(1))  # stored 400 x 200, Orientation 6
    _read(stub, path)
    (sent,) = stub.documents
    assert _size_of(sent) == (200, 400)
    response = file_renderer.page_image_response(path, "turned.tif", 1)
    assert _size_of(bytes(response.body)) == (200, 400)


def test_frame_two_of_a_tiff_stored_sideways_is_sent_and_shown_upright(tmp_path: Path, stub: Stub) -> None:
    path = _file(tmp_path, "turned2.tif", _oriented_tiff(2))
    _read(stub, path)
    assert [_size_of(d) for d in stub.documents] == [(200, 400), (200, 400)]
    for number in (1, 2):
        assert _size_of(bytes(file_renderer.page_image_response(path, "turned2.tif", number).body)) == (200, 400)


def test_a_tiff_stored_sideways_keeps_its_pixels_in_the_right_place(tmp_path: Path, stub: Stub) -> None:
    # Orientation 6: the stored top row is the picture's right edge. A dark bar on the stored top becomes a dark bar
    # on the right of the upright picture, not on the left or the bottom.
    page = Image.new("RGB", (400, 200), (250, 250, 250))
    page.paste((0, 0, 0), (0, 0, 400, 40))
    buffer = io.BytesIO()
    page.save(buffer, "TIFF", tiffinfo={274: 6})
    _read(stub, _file(tmp_path, "bar.tif", buffer.getvalue()))
    with Image.open(io.BytesIO(stub.documents[0])) as sent:
        assert sent.size == (200, 400)
        assert sent.getpixel((190, 200))[0] < 60 and sent.getpixel((10, 200))[0] > 200


def test_a_jpeg_stored_sideways_is_still_turned_by_us(tmp_path: Path, stub: Stub) -> None:
    _read(stub, _file(tmp_path, "phone.jpg", _jpeg_with_orientation(300, 200, 8)))
    assert _size_of(stub.documents[0]) == (200, 300)


def test_the_page_cache_lives_on_the_data_volume_and_is_small_under_tmp(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import tempfile

    monkeypatch.delenv("PAGE_CACHE_DIR", raising=False)
    volume = tmp_path / "data"
    volume.mkdir()
    monkeypatch.setattr(page_cache, "DATA_VOLUME", volume)
    assert page_cache.cache_dir() == volume / "page-cache"
    assert page_cache.cache_cap(volume / "page-cache") == page_cache.PAGE_CACHE_MAX_BYTES
    monkeypatch.setattr(page_cache, "DATA_VOLUME", tmp_path / "missing")  # no volume: the system temp folder
    assert page_cache.cache_dir() == Path(tempfile.gettempdir()) / "sustentra-page-cache"
    assert page_cache.cache_cap(page_cache.cache_dir()) == page_cache.TMPFS_CACHE_MAX_BYTES
    # an operator's PAGE_CACHE_DIR is the full cap, even under the temp folder
    monkeypatch.setenv("PAGE_CACHE_DIR", str(tmp_path / "chosen"))
    assert page_cache.cache_dir() == tmp_path / "chosen"
    assert page_cache.cache_cap(tmp_path / "chosen") == page_cache.PAGE_CACHE_MAX_BYTES


def test_cached_pages_are_keyed_by_the_files_bytes_and_go_when_the_file_is_deleted(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    from backend.app.services.local_storage_service import LocalStorageService

    cache = tmp_path / "cache"
    monkeypatch.setenv("PAGE_CACHE_DIR", str(cache))
    storage = LocalStorageService(tmp_path / "uploads")
    data = _tiff([Image.new("RGB", (60, 40), (n, n, n)) for n in (100, 150)])
    stored = storage.save_upload(engagement_id="ENG-1", evidence_id="EV-1", document_id="DOC-1", file_name="scan.tif", content=data)
    path = storage.resolve_storage_uri(stored["storage_uri"])
    drawn: list[int] = []
    real = image_pages.page_jpeg
    monkeypatch.setattr(image_pages, "page_jpeg", lambda d, n, **kw: drawn.append(n) or real(d, n, **kw))
    file_renderer.page_image_response(path, "scan.tif", 1)
    file_renderer.page_image_response(path, "scan.tif", 2)
    os.utime(path, (1, 1))  # a new modified time does not matter: the bytes are the key
    file_renderer.page_image_response(path, "scan.tif", 2)
    assert drawn == [1, 2]
    assert len(list(cache.glob("*.jpg"))) == 2
    assert all(f.name.startswith(page_cache.sha256_of(data) + "-p") for f in cache.glob("*.jpg"))
    other = _file(tmp_path, "other.tif", _tiff([Image.new("RGB", (60, 40), (9, 9, 9))] * 2))
    file_renderer.page_image_response(other, "other.tif", 1)  # another file's page stays when this file goes
    storage.delete_upload(stored["storage_uri"])
    assert not path.exists()
    assert [f.name.split("-p")[0] for f in cache.glob("*.jpg")] == [page_cache.sha256_of(other.read_bytes())]
    assert page_cache.forget("0" * 64) == 0  # nothing cached: nothing deleted, no error


def test_a_damaged_tiff_page_says_the_page_could_not_be_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.api.documents import _RENDER_MESSAGES

    monkeypatch.setenv("PAGE_CACHE_DIR", str(tmp_path / "cache"))
    good = _tiff([Image.new("RGB", (40, 40)) for _ in range(2)])
    monkeypatch.setattr(image_pages, "_shrunk", lambda *a, **k: (_ for _ in ()).throw(OSError("bad strip")))
    with pytest.raises(file_renderer.RenderError) as caught:
        file_renderer.page_image_response(_file(tmp_path, "bad.tif", good), "bad.tif", 2)
    assert caught.value.reason == file_renderer.PAGE_IMAGE_UNRENDERABLE
    assert _RENDER_MESSAGES[caught.value.reason] == "This page could not be shown."


@pytest.mark.parametrize("orientation", range(1, 9))
def test_every_tiff_orientation_comes_out_upright_with_the_pixels_in_place(
        tmp_path: Path, stub: Stub, orientation: int) -> None:
    # A marked picture: the stored top-left corner is red, the stored top-right blue, the bottom-left green.
    stored = Image.new("RGB", (400, 200), (250, 250, 250))
    stored.paste((255, 0, 0), (0, 0, 60, 60))
    stored.paste((0, 0, 255), (340, 0, 400, 60))
    stored.paste((0, 160, 0), (0, 140, 60, 200))
    buffer = io.BytesIO()
    stored.save(buffer, "TIFF", tiffinfo={274: orientation})
    expected = stored.transpose(image_pages._TRANSPOSE[orientation]) if orientation > 1 else stored
    path = _file(tmp_path, "o.tif", buffer.getvalue())
    _read(stub, path)
    shown = Image.open(io.BytesIO(bytes(file_renderer.page_image_response(path, "o.tif", 1).body))).convert("RGB")
    for sent in (Image.open(io.BytesIO(stub.documents[0])).convert("RGB"), shown):
        assert sent.size == expected.size
        for probe in ((15, 15), (sent.width - 16, 15), (15, sent.height - 16), (sent.width - 16, sent.height - 16)):
            scale = expected.width / sent.width
            want = expected.getpixel((round(probe[0] * scale), round(probe[1] * scale)))
            got = sent.getpixel(probe)
            assert all(abs(a - b) < 40 for a, b in zip(got, want)), (orientation, probe, got, want)


def test_a_sideways_scan_is_read_in_the_same_bounded_memory_as_an_upright_one(tmp_path: Path) -> None:
    """The same 36 MP 2-page scan stored upright and stored sideways (Orientation 6): a rotated decode costs about
    4 bytes a pixel in Pillow, so the Orientation tag is cleared before the decode and the small page is turned."""

    import os
    import subprocess
    import sys
    import textwrap

    page = Image.new("RGB", (6_000, 6_000), (252, 252, 250))
    root = Path(__file__).resolve().parents[3]
    growth: dict[str, float] = {}
    for name, info in (("upright", {}), ("sideways", {274: 6})):
        buffer = io.BytesIO()
        page.save(buffer, "TIFF", save_all=True, append_images=[page], compression="tiff_lzw", tiffinfo=info)
        path = _file(tmp_path, f"{name}.tif", buffer.getvalue())
        code = textwrap.dedent(f"""
            import resource, sys
            from backend.app.services import image_pages
            def peak():
                value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                return value / 1e6 if sys.platform == "darwin" else value / 1e3
            data = open({str(path)!r}, "rb").read()
            base = peak()
            prepared = image_pages.prepare(data)
            for number in (1, 2):
                image_pages.page_jpeg(data, number)
                assert len(prepared.page(number)) < 9 * 1024 * 1024
            print(peak() - base)
        """)
        done = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=180,
                              env={**os.environ, "PYTHONPATH": os.pathsep.join([str(root), os.environ.get("PYTHONPATH", "")])})
        assert done.returncode == 0, done.stderr[-500:]
        growth[name] = float(done.stdout.strip().splitlines()[-1])
    assert growth["upright"] < 260 and growth["sideways"] < 260, growth
    assert growth["sideways"] < growth["upright"] * 1.35 + 20, growth
