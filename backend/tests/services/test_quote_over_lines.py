"""A quote printed over two or three lines of one column, beside other columns, is found where it is printed; wrong
quotes stay not found. Every document is made-up."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import fitz
import pytest

from backend.app.adapters.parsers.pdf_parser import PdfParser
from backend.app.services import ai_first_extraction as af
from backend.app.services.ai_extraction import AiExtraction, AssistOutcome
from backend.app.services.ai_locator import DocumentLine, NotLocated, WrappedLines, document_lines
from backend.app.services.quote_locator import locate_on_pdf
from backend.tests.services.test_ai_first_extraction import GAS, ORG, FakeAI, FakeLedger, rd, rules, settings, targets

LEFT = ["Account number 4402-118-7735", "Service address: 2450 Harrow Mill Road,", "Toledo, OH 43607",
        "Rate class: General Service Large (GS-L)"]
RIGHT = ["Payment received Jan 22 -$6,241.07", "Balance forward $0.00", "Current charges $6,664.94",
         "Amount due $6,664.94"]
THREE = ["Mail to: Harbor Foods", "Unit 12, 2450 Harrow Mill Road,", "Toledo, OH 43607"]
ADDRESS = "2450 Harrow Mill Road, Toledo, OH 43607"


def bill(path: Path, columns: Sequence[tuple[float, Sequence[str]]], *, rotation: int = 0, upright: bool = True,
         pages: int = 1) -> Path:
    """Each column's lines 12 points apart, columns written turn about (so the PDF's word order crosses them)."""

    pdf = fitz.open()
    for _ in range(pages):
        page = pdf.new_page()
        page.set_rotation(rotation)
        for row in range(max(len(lines) for _, lines in columns)):
            for n, (x, lines) in enumerate(columns):
                if row < len(lines) and lines[row]:
                    at = fitz.Point(x, 100 + 12 * row + n)
                    if rotation and upright:
                        page.insert_text(at * page.derotation_matrix, lines[row], fontsize=8, rotate=rotation)
                    else:
                        page.insert_text(at, lines[row], fontsize=8)
    pdf.save(path)
    pdf.close()
    return path


def lines_of(path: Path) -> list[DocumentLine]:
    return document_lines(PdfParser().parse(path, "DOC-1", "RUN-1"))


def both(path: Path, quote: str) -> tuple[bool, bool]:
    """Found by the highlight (the PDF's words) and by the AI read's placing (the parser's lines)."""

    wrapped = WrappedLines(lines_of(path)).locate(quote, None, "")
    return locate_on_pdf(path, quote, 1) is not None, not isinstance(wrapped, NotLocated)


TWO = [(50, LEFT), (330, RIGHT)]
WIDE = [(40, LEFT), (250, RIGHT), (440, ["Meter G-7741", "Read type Actual", "Days 31"])]


@pytest.mark.parametrize("columns", [TWO, WIDE])
@pytest.mark.parametrize("quote", [
    ADDRESS, "Service address: " + ADDRESS, "Service address: 2450 Harrow Mill Road,\nToledo, OH 43607",
    "Harrow Mill Road, Toledo",
    "Road, Toledo, OH 43607 Rate class: General Service Large",  # three lines
])
def test_a_quote_over_lines_beside_other_columns_is_found(tmp_path: Path, columns: list, quote: str) -> None:
    assert both(bill(tmp_path / "b.pdf", columns), quote) == (True, True)


def test_one_line_is_found_as_before(tmp_path: Path) -> None:
    path = bill(tmp_path / "b.pdf", TWO)
    assert locate_on_pdf(path, "2450 Harrow Mill Road", 1) is not None


def test_a_value_on_three_lines(tmp_path: Path) -> None:
    path = bill(tmp_path / "b.pdf", [(50, THREE), (330, RIGHT)])
    assert both(path, "Harbor Foods Unit 12, 2450 Harrow Mill Road, Toledo, OH 43607") == (True, True)


def test_the_boxes_cover_the_matched_words_and_no_other_column(tmp_path: Path) -> None:
    path = bill(tmp_path / "b.pdf", TWO)
    placed = locate_on_pdf(path, ADDRESS, 1)
    assert placed is not None and len(placed.rects) == 2
    first, second = sorted(placed.rects, key=lambda r: r["y"])
    assert first["x"] > 60 / 595  # "Service address:" is not in the quote
    assert all(r["x"] + r["w"] < 330 / 595 for r in placed.rects)
    line = WrappedLines(lines_of(path)).locate(ADDRESS, None, ADDRESS)
    assert isinstance(line, DocumentLine)
    box = line.source_reference["bounding_box"]
    assert box["x"] + box["width"] < 330 / 595 and box["height"] > second["h"]
    assert len(line.source_reference["parser_block_ids"]) == 2


@pytest.mark.parametrize("quote", [
    "2450 Harrow Mill Lane, Toledo, OH 43607",  # one wrong word
    "2450 Harrow Mill Road, Current charges",  # another column
    "2450 Harrow Mill Road, Balance forward $9.00",
    "Toledo, OH 43607 2450 Harrow Mill Road,",  # lines swapped
    "Account number 4402-118-7735 Toledo, OH 43607",  # a line left out
    "450 Harrow Mill Road, Toledo",  # part of a number
    "2450 Harrow Mill Road, Toledo, OH 4360",
    "2450 Harrow Mill Road, OH 43607",  # a word left out
])
def test_wrong_quotes_stay_not_found(tmp_path: Path, quote: str) -> None:
    assert both(bill(tmp_path / "b.pdf", TWO), quote) == (False, False)


def test_lines_far_apart_or_on_two_pages_are_not_joined(tmp_path: Path) -> None:
    far = bill(tmp_path / "far.pdf", [(50, ["2450 Harrow Mill Road,", "", "", "Toledo, OH 43607"]), (330, RIGHT)])
    assert both(far, ADDRESS) == (False, False)
    pdf = fitz.open()
    pdf.new_page().insert_text((50, 100), "2450 Harrow Mill Road,", fontsize=8)
    pdf.new_page().insert_text((50, 112), "Toledo, OH 43607", fontsize=8)
    pdf.save(tmp_path / "two.pdf")
    assert locate_on_pdf(tmp_path / "two.pdf", ADDRESS, None) is None
    assert isinstance(WrappedLines(lines_of(tmp_path / "two.pdf")).locate(ADDRESS, None, ""), NotLocated)


def test_a_table(tmp_path: Path) -> None:
    columns = [(50, ["Meter", "G-7741"]), (160, ["CCF used", "9,432"]), (270, ["Therms billed", "9,781"])]
    path = bill(tmp_path / "t.pdf", columns)
    assert both(path, "Therms billed 9,781") == (True, True)  # a heading and the figure under it
    assert both(path, "Therms billed 9,432") == (False, False)  # the figure under another heading
    assert both(path, "Therms billed 781") == (False, False)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("upright", [True, False])
def test_turned_pages(tmp_path: Path, rotation: int, upright: bool) -> None:
    path = bill(tmp_path / "r.pdf", TWO, rotation=rotation, upright=upright)
    placed = locate_on_pdf(path, ADDRESS, 1)
    assert placed is not None and len(placed.rects) == 2
    assert locate_on_pdf(path, "2450 Harrow Mill Road, Current charges", 1) is None
    # the AI read's placing goes by the parser's boxes, which stay sideways for a page that reads sideways
    wrapped = WrappedLines(lines_of(path)).locate(ADDRESS, None, "")
    assert isinstance(wrapped, NotLocated) or wrapped.source_reference["parser_block_ids"]
    if upright or not rotation:
        assert isinstance(wrapped, DocumentLine)


def test_a_column_starting_under_a_long_line_is_not_its_next_line(tmp_path: Path) -> None:
    path = bill(tmp_path / "under.pdf", [(50, ["Service address: 2450 Harrow Mill Road, the north building", "Toledo, OH 43607"]),
                                         (170, ["", "Amount due $6,664.94"])])
    assert both(path, "the north building Amount due") == (False, False)
    assert both(path, "the north building Toledo, OH 43607") == (True, True)


def test_the_ai_read_places_a_wrapped_address_and_changes_no_figure(tmp_path: Path) -> None:
    pdf = fitz.open()
    page = pdf.new_page()
    left = ["Harbor Gas - Natural gas bill", LEFT[1], LEFT[2], "Total usage 9,781 therms"]
    for row, (a, b) in enumerate(zip(left, RIGHT, strict=True)):
        page.insert_text((50, 100 + 12 * row), a, fontsize=8)
        page.insert_text((330, 101 + 12 * row), b, fontsize=8)
    pdf.save(tmp_path / "gas.pdf")
    parsed = PdfParser().parse(tmp_path / "gas.pdf", "DOC-1", "RUN-1")
    alias = {line.text: line.alias for line in document_lines(parsed)}
    reply = {"document_kind": "natural_gas_bill", "kind_quote": "Natural gas bill", "kind_line": "L1",
             "document_values": [], "records": [{"readings": [
                 rd("service_address", ADDRESS, ADDRESS, alias[LEFT[1]]),
                 rd("activity_quantity", "9,781", left[3], alias[left[3]], "therm")]}]}
    ruled = rules(GAS, parsed)
    extraction = AiExtraction(settings=settings(), client_factory=lambda s: FakeAI(reply), ledger=FakeLedger())
    outcome = af.AiFirstExtraction(extraction).run(
        parser_output=parsed, rule_result=ruled, targets=targets(GAS), canonical_type_id=GAS, file_name="gas.pdf",
        org_id=ORG, engagement_id="ENG-1", started=None, fallback=lambda: AssistOutcome(ruled))
    items = outcome.outcome.result["items"]
    address = next(i for i in items if i["field_name"] == "service_address")
    assert address["raw_value"] == address["normalized_value"] == ADDRESS
    assert af.AI_QUOTE_NOT_FOUND not in address["validation_flags"]
    assert len(address["source_reference"]["parser_block_ids"]) == 2
    assert next(i for i in items if i["field_name"] == "activity_quantity")["normalized_value"] == 978.1


def test_a_repeated_address(tmp_path: Path) -> None:
    twice = [*LEFT[1:3], "", *LEFT[1:3]]
    path = bill(tmp_path / "twice.pdf", [(50, twice), (330, [*RIGHT, "Days 31"])])
    placed = locate_on_pdf(path, ADDRESS, 1)
    assert placed is not None and len(placed.rects) == 4  # every place it is printed
    lines = lines_of(path)
    assert WrappedLines(lines).locate(ADDRESS, None, "") == NotLocated("ambiguous_quote")
    cited = [line for line in lines if "Toledo" in line.text][1]
    found = WrappedLines(lines).locate(ADDRESS, cited.alias, "")
    assert isinstance(found, DocumentLine) and cited.block_id in found.source_reference["parser_block_ids"]
    two_pages = bill(tmp_path / "pages.pdf", TWO, pages=2)
    assert locate_on_pdf(two_pages, ADDRESS, None) is None


def test_a_heading_over_a_figure_printed_twice_is_not_placed_on_the_first_row(tmp_path: Path) -> None:
    """ "Delivered 845" may be the first row or the third, so no row is marked; an address printed twice still is."""

    def rows(name: str, last: str) -> Path:
        return bill(tmp_path / name, [(60, ["Date", "Jan 4", "Feb 6", "Mar 9"]), (200, ["Delivered", "845", "610", last])])

    assert locate_on_pdf(rows("twice.pdf", "845"), "Delivered 845", 1) is None
    assert locate_on_pdf(rows("once.pdf", "711"), "Delivered 845", 1) is not None
