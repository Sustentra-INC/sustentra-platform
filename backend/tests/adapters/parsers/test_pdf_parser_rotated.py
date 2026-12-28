"""PRO-129: on a page stored rotated, lines and boxes are those of the page as shown.

Every page here is generated with fictional data. The truth is where the words were drawn on the page as shown and
where their ink is when the page is rendered, never a number the parser worked out."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.adapters.parsers.pdf_parser import PdfParser
from backend.app.services.extraction_service import ExtractionService
from backend.app.services.extraction_target_service import ExtractionTargetService

fitz = pytest.importorskip("fitz")

WIDE, HIGH = 792, 612  # a landscape sheet, as shown


def _table(top: int, columns: tuple[int, ...], *rows: tuple[str, ...]) -> list[tuple[str, int, int]]:
    return [(cell, x, top + 25 * n) for n, row in enumerate(rows) for x, cell in zip(columns, row)]


DOCUMENTS: dict[str, list[tuple[str, int, int]]] = {
    "CT-S1-FUELQTY": [
        ("Fictional Gas Company", 60, 50), ("Account number: 000123", 60, 80),
        ("Service address: 1 Example Road, Sampletown", 60, 100),
        ("Service period: 01/01/2025 to 01/31/2025", 60, 130),
        *_table(180, (60, 200, 320, 440, 560), ("Meter", "Previous", "Current", "Usage", "Unit"),
                ("M-1", "1,000", "1,500", "500", "therms")),
        ("Total amount due", 60, 260), ("$612.40", 440, 260),
    ],
    "CT-S2-ELEC": [
        ("Fictional Power & Light", 60, 50), ("Electricity bill", 440, 50), ("Account number: 000456", 60, 80),
        ("Service address: 2 Example Road, Sampletown", 60, 100),
        ("Service period: 02/01/2025 to 02/28/2025", 60, 130),
        *_table(180, (60, 200, 320, 440, 560), ("Meter", "Previous", "Current", "Usage", "Unit"),
                ("E-7", "20,000", "24,200", "4,200", "kWh")),
        ("Total electricity used", 60, 260), ("4,200 kWh", 440, 260),
    ],
    "CT-S1-MOBFUEL": [  # a table page
        ("Fictional Fleet Co - fuel card statement", 60, 50), ("Account number: 000789", 60, 80),
        *_table(130, (60, 180, 300, 440, 560), ("Date", "Vehicle", "Fuel", "Quantity", "Unit"),
                ("03/02/2025", "TRK-1", "Diesel", "40.5", "gallons"),
                ("03/09/2025", "TRK-2", "Diesel", "38.0", "gallons"),
                ("03/16/2025", "VAN-3", "Gasoline", "17.2", "gallons")),
    ],
    "CT-S1-REFRSVC": [  # a table page
        ("Fictional Cooling Services - refrigerant service log", 60, 50), ("Site: Sampletown Plant", 60, 80),
        *_table(130, (60, 180, 300, 440, 580), ("Date", "Equipment", "Refrigerant", "Added (lb)", "Recovered (lb)"),
                ("04/01/2025", "RTU-1", "R-410A", "12.5", "0"),
                ("04/15/2025", "Chiller-2", "R-134a", "30.0", "4.0")),
    ],
}
ROTATIONS = [90, 180, 270]


def _draw(document: Any, rows: list[tuple[str, int, int]], rotation: int, margin: int = 0) -> None:
    """A page stored with ``rotation`` whose ``rows`` read upright as shown; ``margin``: a crop box inside a larger
    sheet, so it does not start at 0,0."""

    width, height = (WIDE, HIGH) if rotation in (0, 180) else (HIGH, WIDE)
    page = document.new_page(width=width + 2 * margin, height=height + 2 * margin)
    if margin:
        page.set_cropbox(fitz.Rect(margin, margin, margin + width, margin + height))
    page.set_rotation(rotation)
    for text, x, y in rows:
        page.insert_text(fitz.Point(x, y) * page.derotation_matrix, text, fontsize=11, rotate=rotation)


def _pdf(path: Path, *pages: tuple[list[tuple[str, int, int]], int], margin: int = 0) -> Path:
    document = fitz.open()
    for rows, rotation in pages:
        _draw(document, rows, rotation, margin)
    document.save(path)
    document.close()
    return path


def _read(path: Path) -> dict:
    return PdfParser().parse(path, "DOC-1", "RUN-1")


def _lines(output: dict, page: int = 1) -> list[tuple[str, tuple[float, float, float, float]]]:
    found = [(b["text"], tuple(b["bounding_box"][k] for k in ("left", "top", "width", "height")))
             for b in output["text_blocks"] if b["page_number"] == page]
    return sorted(found, key=lambda line: (round(line[1][1], 2), line[1][0]))


def _assert_same_lines(found: list, upright: list) -> None:
    assert [text for text, _ in found] == [text for text, _ in upright]
    for (text, box), (_, expected) in zip(found, upright):
        assert box == pytest.approx(expected, abs=0.002), text


def _values(document_type: str, output: dict) -> list[tuple]:
    targets = ExtractionTargetService().get_targets_for_canonical_type(document_type)
    result = ExtractionService().extract({"parser_output": output, "extraction_targets": targets, "evidence_id": "E"})
    return sorted((str(c.get("record_index")), c["field_name"], str(c.get("normalized_value")), str(c.get("unit")))
                  for c in result["items"])


def _assert_boxes_are_on_the_ink(path: Path, output: dict, page_number: int = 1) -> None:
    with fitz.open(path) as document:
        picture = document[page_number - 1].get_pixmap(colorspace=fitz.csGRAY, alpha=False)
    width, height = picture.width, picture.height
    dark = {(x, y) for y in range(height) for x in range(width) if picture.samples[y * picture.stride + x] < 128}
    assert dark
    covered: set[tuple[int, int]] = set()
    for text, (left, top, wide, high) in _lines(output, page_number):
        inside = {(x, y) for x, y in dark
                  if left * width - 1 <= x <= (left + wide) * width + 1 and top * height - 1 <= y <= (top + high) * height + 1}
        assert inside, f"no ink where {text!r} is said to be"
        covered |= inside
    assert dark <= covered, "ink outside every box"


@pytest.fixture(scope="module")
def upright(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict]:
    folder = tmp_path_factory.mktemp("upright")
    return {kind: _read(_pdf(folder / f"{kind}.pdf", (rows, 0))) for kind, rows in DOCUMENTS.items()}


@pytest.mark.parametrize("kind", DOCUMENTS)
def test_the_upright_documents_are_read(kind: str, upright: dict[str, dict]) -> None:
    fields = {name for _, name, value, _ in _values(kind, upright[kind]) if value != "None"}
    wanted = {"CT-S1-REFRSVC": "refrigerant_type", "CT-S2-ELEC": "energy_quantity"}.get(kind, "activity_quantity")
    assert wanted in fields or "activity_quantity" in fields


@pytest.mark.parametrize("rotation", ROTATIONS)
@pytest.mark.parametrize("kind", DOCUMENTS)
def test_a_rotated_page_is_boxed_and_read_as_the_upright_one(kind: str, rotation: int, upright: dict[str, dict],
                                                              tmp_path: Path) -> None:
    path = _pdf(tmp_path / "rotated.pdf", (DOCUMENTS[kind], rotation))
    output = _read(path)
    _assert_boxes_are_on_the_ink(path, output)
    _assert_same_lines(_lines(output), _lines(upright[kind]))
    assert _values(kind, output) == _values(kind, upright[kind])


@pytest.mark.parametrize("rotation", [0, *ROTATIONS])
def test_a_line_starts_where_its_words_were_drawn(rotation: int, tmp_path: Path) -> None:
    boxes = dict(_lines(_read(_pdf(tmp_path / "a.pdf", (DOCUMENTS["CT-S1-FUELQTY"], rotation)))))
    for text, x, baseline in DOCUMENTS["CT-S1-FUELQTY"]:
        left, top, _, high = boxes[text]
        assert left * WIDE == pytest.approx(x, abs=1.5), text
        assert top * HIGH < baseline < (top + high) * HIGH, text


@pytest.mark.parametrize("rotation", ROTATIONS)
def test_a_crop_box_that_does_not_start_at_zero(rotation: int, upright: dict[str, dict], tmp_path: Path) -> None:
    path = _pdf(tmp_path / "cropped.pdf", (DOCUMENTS["CT-S1-FUELQTY"], rotation), margin=100)
    output = _read(path)
    _assert_boxes_are_on_the_ink(path, output)
    _assert_same_lines(_lines(output), _lines(upright["CT-S1-FUELQTY"]))


def test_a_file_mixing_rotated_and_upright_pages(upright: dict[str, dict], tmp_path: Path) -> None:
    pages = list(zip(DOCUMENTS, (0, 90, 0, 270)))
    path = _pdf(tmp_path / "mixed.pdf", *((DOCUMENTS[kind], rotation) for kind, rotation in pages))
    output = _read(path)
    for number, (kind, _) in enumerate(pages, start=1):
        _assert_boxes_are_on_the_ink(path, output, number)
        _assert_same_lines(_lines(output, number), _lines(upright[kind]))


# --- a rotate flag that leaves the writing sideways or upside down -----------------------------------------------------

_ENERGY_HEAD = [("Fictional Energy Co", 50, 40), ("Account number: 00077", 50, 60),
                ("Service address: 9 Sample Road, Sampletown", 50, 76),
                ("Service period: 01/01/2025 to 01/31/2025", 50, 92)]
_METER = (50, 150, 250, 350, 450)
_METER_HEAD = ("Meter", "Previous", "Current", "Usage", "Unit")


def _rows_at(columns: tuple[int, ...], *rows: tuple[int, tuple[str, ...]]) -> list[tuple[str, int, int]]:
    return [(cell, x, y) for y, row in rows for x, cell in zip(columns, row)]


# (document type, rows on a 612 x 792 page as stored, upright when the page has no rotate flag)
WRONG_FLAG: dict[str, tuple[str, list[tuple[str, int, int]]]] = {
    "dense fuel card": ("CT-S1-MOBFUEL", [
        ("Fictional Fleet statement", 50, 40),
        *_rows_at((50, 104, 148, 200, 246, 300), (80, ("Date", "Vehicle", "Fuel", "Quantity", "Unit", "Amount")),
                  *[(91 + 11 * n, (f"03/{n + 1:02d}/2025", f"TRK-{n + 1}", "Diesel", f"{31.5 + n}", "gallons",
                                   f"${91.10 + n:.2f}")) for n in range(19)])]),
    "gas bill": ("CT-S1-FUELQTY", [
        *_ENERGY_HEAD, *_rows_at(_METER, (130, _METER_HEAD), (148, ("M-1", "1,000", "1,500", "500", "therms"))),
        ("Total amount due", 50, 200), ("$612.40", 350, 200)]),
    "electricity bill": ("CT-S2-ELEC", [
        *_ENERGY_HEAD, *_rows_at(_METER, (130, _METER_HEAD), (148, ("E-7", "20,000", "24,200", "4,200", "kWh")),
                                 (166, ("E-8", "100", "400", "300", "kWh"))),
        ("Total electricity used", 50, 200), ("4,500 kWh", 350, 200)]),
    "two tables side by side": ("CT-S1-MOBFUEL", _rows_at(
        (30, 90, 140, 190, 240, 330, 390, 440, 490, 540),
        (80, ("Date", "Vehicle", "Fuel", "Quantity", "Unit") * 2),
        (98, ("03/01/2025", "T-1", "Diesel", "40.5", "gallons", "03/05/2025", "V-1", "Gasoline", "10.5", "gallons")),
        (116, ("03/02/2025", "T-2", "Diesel", "41.5", "gallons", "03/06/2025", "V-2", "Gasoline", "11.5", "gallons")))),
}


def _flagged(path: Path, rows: list[tuple[str, int, int]], flag: int) -> Path:
    """Text written across the stored page, and a rotate flag on it: shown sideways or upside down."""

    document = fitz.open()
    page = document.new_page(width=612, height=792)
    for text, x, y in rows:
        page.insert_text(fitz.Point(x, y), text, fontsize=9)
    page.set_rotation(flag)
    document.save(path)
    document.close()
    return path


def _stored_boxes(path: Path, output: dict) -> None:
    """The boxes are where they have always been on such a page: the stored positions over the shown page's size."""

    with fitz.open(path) as document:
        page = document[0]
        words = page.get_text("words")
        width, height = page.rect.width, page.rect.height
    for text, (left, top, _, _) in _lines(output):
        first = text.split()[0]
        assert any(w[4] == first and w[0] / width == pytest.approx(left, abs=0.002)
                   and w[1] / height == pytest.approx(top, abs=0.002) for w in words), text


@pytest.mark.parametrize("flag", ROTATIONS)
@pytest.mark.parametrize("name", WRONG_FLAG)
def test_a_page_whose_writing_does_not_show_upright_is_read_as_the_upright_one(name: str, flag: int,
                                                                               tmp_path: Path) -> None:
    kind, rows = WRONG_FLAG[name]
    upright_output = _read(_flagged(tmp_path / "upright.pdf", rows, 0))
    path = _flagged(tmp_path / "flagged.pdf", rows, flag)
    output = _read(path)
    assert _values(kind, output) == _values(kind, upright_output)
    assert [text for text, _ in _lines(output)] != []
    assert sorted(b["text"] for b in output["text_blocks"]) == sorted(b["text"] for b in upright_output["text_blocks"])
    _stored_boxes(path, output)


def test_every_fill_of_the_dense_card_is_read(tmp_path: Path) -> None:
    kind, rows = WRONG_FLAG["dense fuel card"]
    values = _values(kind, _read(_flagged(tmp_path / "a.pdf", rows, 90)))
    assert [float(v) for _, name, v, _ in values if name == "activity_quantity"] != []
    assert sorted(float(v) for _, name, v, _ in values if name == "activity_quantity") == [31.5 + n for n in range(19)]


@pytest.mark.parametrize("sideways,turned", [(1, True), (30, False)])
def test_one_way_is_chosen_for_the_whole_page_by_most_of_its_characters(sideways: int, turned: bool,
                                                                        tmp_path: Path) -> None:
    document = fitz.open()
    _draw(document, DOCUMENTS["CT-S1-FUELQTY"], 90)
    page = document[0]
    for n in range(sideways):  # written across the stored page, so shown running down it
        page.insert_text(fitz.Point(40, 30 + 20 * n), "a note written the other way", fontsize=8)
    path = tmp_path / "mixed.pdf"
    document.save(path)
    document.close()
    boxes = dict(_lines(_read(path)))
    assert (boxes["Meter"][0] == pytest.approx(60 / WIDE, abs=0.002)) is turned


@pytest.mark.parametrize("drawn", [90, 270])
def test_sideways_writing_on_a_page_with_no_rotation_is_as_before(drawn: int, tmp_path: Path) -> None:
    document = fitz.open()
    page = document.new_page(width=600, height=600)
    step = {90: -1, 270: 1}[drawn]
    for n, word in enumerate(("Usage", "500", "therms")):
        page.insert_text(fitz.Point(300, 300 + 80 * n * step), word, fontsize=11, rotate=drawn)
    path = tmp_path / "sideways.pdf"
    document.save(path)
    document.close()
    output = _read(path)
    assert sorted(text for text, _ in _lines(output)) == ["500", "Usage", "therms"]
    _assert_boxes_are_on_the_ink(path, output)
