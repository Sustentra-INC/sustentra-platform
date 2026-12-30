"""``source_anchors``: the cell, CSV row or line a quote was read from, in the parsers' own numbering."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import openpyxl

from backend.app.services import source_anchors as sa
from backend.app.services.ai_locator import DocumentLine, document_lines
from backend.app.services.parser_service import ParserService

ODD = "Factors (2025) - 'EF', é"


def lines_of(path: Path) -> list[DocumentLine]:
    return document_lines(ParserService().parse_document(path, "doc-1", "test"))


def workbook(tmp_path: Path) -> list[DocumentLine]:
    book = openpyxl.Workbook()
    first = book.active
    first.title = "Cover"
    first["A2"] = "Operational control"
    hidden = book.create_sheet("Old")
    hidden["A1"] = "Hidden statement of method"
    hidden.sheet_state = "hidden"
    second = book.create_sheet(ODD)
    second["A2"] = "Gas"
    second["A19"] = "EPA Emission Factors Hub 2025"
    second["B5"] = "Operational control"
    second["A7"] = "Base year"
    second["B7"] = 2019
    second["A9"] = "Market-based factors"
    second.merge_cells("A9:C9")
    path = tmp_path / "inventory.xlsx"
    book.save(path)
    return lines_of(path)


def ref(sheet: str, cell: str) -> dict[str, Any]:
    return {"sheet_name": sheet, "cell_or_range": cell}


def cell(sheet: str, address: str) -> dict[str, str]:
    return {"kind": "cell", "sheet": sheet, "cell": address}


def test_the_stored_sheet_and_cell_are_used(tmp_path: Path) -> None:
    lines = workbook(tmp_path)
    assert sa.locate(lines, "EPA Emission Factors Hub 2025", ref(ODD, "A19")) == [cell(ODD, "A19")]


def test_a_quote_printed_twice_takes_the_stored_cell_and_is_never_guessed_without_one(tmp_path: Path) -> None:
    lines = workbook(tmp_path)
    assert sa.locate(lines, "Operational control", ref(ODD, "B5")) == [cell(ODD, "B5")]
    assert sa.locate(lines, "Operational control", ref("Cover", "A2")) == [cell("Cover", "A2")]
    assert sa.locate(lines, "Operational control", {}) == []
    assert sa.locate(lines, "Operational control", ref("Gone", "B5")) == []


def test_a_reference_the_file_no_longer_answers_to_falls_back_to_the_one_place(tmp_path: Path) -> None:
    lines = workbook(tmp_path)
    assert sa.locate(lines, "EPA Emission Factors Hub", ref("Cover", "A2")) == [cell(ODD, "A19")]


def test_a_quote_over_two_cells_gets_both_so_the_value_is_highlighted(tmp_path: Path) -> None:
    lines = workbook(tmp_path)
    assert sa.locate(lines, "Base year 2019", ref(ODD, "A7")) == [cell(ODD, "A7"), cell(ODD, "B7")]


def test_a_merged_cell_a_hidden_sheet_and_an_absent_quote(tmp_path: Path) -> None:
    lines = workbook(tmp_path)
    assert sa.locate(lines, "Market-based factors", ref(ODD, "A9")) == [cell(ODD, "A9")]
    assert sa.locate(lines, "Hidden statement of method", ref("Old", "A1")) == []
    assert sa.locate(lines, "Not printed anywhere", ref(ODD, "A19")) == []
    assert sa.locate(lines, "", ref(ODD, "A19")) == []


def docx(path: Path, paragraphs: list[str]) -> list[DocumentLine]:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                         f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
    return lines_of(path)


def test_word_gives_the_line_and_the_words_as_the_file_prints_them(tmp_path: Path) -> None:
    lines = docx(tmp_path / "plan.docx", ["Plan", "The company\u2019s  boundary uses \u201coperational control\u201d.",
                                          "Repeated sentence.", "Repeated sentence.", "Gases covered are",
                                          "CO2, CH4 and N2O."])
    reference = {"parser_block_ids": [lines[1].block_id]}
    assert sa.locate(lines, 'company\'s boundary uses "operational control"', reference) == [
        {"kind": "line", "line": 2, "text": "company\u2019s boundary uses \u201coperational control\u201d"}]
    assert sa.locate(lines, "Repeated sentence.", {"parser_block_ids": [lines[3].block_id]}) == [
        {"kind": "line", "line": 4, "text": "Repeated sentence."}]
    assert sa.locate(lines, "Repeated sentence.", None) == []
    assert [(a["line"], a["text"]) for a in sa.locate(lines, "Gases covered are CO2, CH4 and N2O.",
                                                      {"parser_block_ids": [lines[4].block_id]})] == [(5, None), (6, None)]


def test_csv_gives_the_row_and_the_one_column_that_holds_the_quote(tmp_path: Path) -> None:
    path = tmp_path / "list.csv"
    path.write_text("Site,Status\n\nKent,Sold 2024\nTroy,Open\n", encoding="utf-8")
    lines = lines_of(path)
    assert sa.locate(lines, "Sold 2024", {"parser_block_ids": [lines[1].block_id]}) == [
        {"kind": "row", "row": 3, "column": 1}]
    assert sa.locate(lines, "Kent | Sold 2024", {"parser_block_ids": [lines[1].block_id]}) == [
        {"kind": "row", "row": 3, "column": None}]


def test_wrapped_and_run_together_words_and_subscripts_still_match(tmp_path: Path) -> None:
    lines = docx(tmp_path / "wrap.docx", ["Activity is multiplied by the factor for CO\u2082, CH\u2084", "and N\u2082O.",
                                          "Emissions follow the organiza-", "tional boundary.",
                                          "Statedinmanagement\u2019sassertion."])
    assert [a["line"] for a in sa.locate(lines, "factor for CO2, CH4 and N2O", None)] == [1, 2]
    assert [a["line"] for a in sa.locate(lines, "the organizational boundary", None)] == [3, 4]
    assert [a["line"] for a in sa.locate(lines, "in management\u2019s assertion", None)] == [5]
