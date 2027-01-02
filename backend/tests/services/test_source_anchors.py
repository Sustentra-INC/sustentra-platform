"""``source_anchors``: the cell, CSV row or line a quote was read from, in the parsers' own numbering."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services import source_anchors as sa

ODD = "Factors (2025) - 'EF', é"


def lines_of(path: Path) -> sa.SourceFile:
    source = sa.read_source(path, "doc-1", None)
    assert source is not None
    return source


def workbook(tmp_path: Path) -> sa.SourceFile:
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


def test_a_quote_over_two_cells_gets_both_so_the_value_is_highlighted(tmp_path: Path) -> None:
    lines = workbook(tmp_path)
    assert sa.locate(lines, "Base year 2019", ref(ODD, "A7")) == [cell(ODD, "A7"), cell(ODD, "B7")]


def test_a_merged_cell_a_hidden_sheet_and_an_absent_quote(tmp_path: Path) -> None:
    lines = workbook(tmp_path)
    assert sa.locate(lines, "Market-based factors", ref(ODD, "A9")) == [cell(ODD, "A9")]
    assert sa.locate(lines, "Hidden statement of method", ref("Old", "A1")) == []
    assert sa.locate(lines, "Not printed anywhere", ref(ODD, "A19")) == []
    assert sa.locate(lines, "", ref(ODD, "A19")) == []


def docx(path: Path, paragraphs: list[str]) -> sa.SourceFile:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                         f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
    return lines_of(path)


def test_word_gives_the_line_and_the_words_as_the_file_prints_them(tmp_path: Path) -> None:
    lines = docx(tmp_path / "plan.docx", ["Plan", "The company\u2019s  boundary uses \u201coperational control\u201d.",
                                          "Repeated sentence.", "Repeated sentence.", "Gases covered are",
                                          "CO2, CH4 and N2O."])
    reference = {"parser_block_ids": [lines.lines[1].block_id]}
    assert sa.locate(lines, 'company\'s boundary uses "operational control"', reference) == [
        {"kind": "line", "line": 2, "text": "company\u2019s boundary uses \u201coperational control\u201d"}]
    assert sa.locate(lines, "Repeated sentence.", {"parser_block_ids": [lines.lines[3].block_id]}) == [
        {"kind": "line", "line": 4, "text": "Repeated sentence."}]
    assert sa.locate(lines, "Repeated sentence.", None) == []
    assert [(a["line"], a["text"]) for a in sa.locate(lines, "Gases covered are CO2, CH4 and N2O.",
                                                      {"parser_block_ids": [lines.lines[4].block_id]})] == [(5, None), (6, None)]


def test_csv_gives_the_row_and_the_one_column_that_holds_the_quote(tmp_path: Path) -> None:
    path = tmp_path / "list.csv"
    path.write_text("Site,Status\n\nKent,Sold 2024\nTroy,Open\n", encoding="utf-8")
    lines = lines_of(path)
    assert sa.locate(lines, "Sold 2024", {"parser_block_ids": [lines.lines[1].block_id]}) == [
        {"kind": "row", "row": 3, "column": 1}]
    assert sa.locate(lines, "Kent | Sold 2024", {"parser_block_ids": [lines.lines[1].block_id]}) == [
        {"kind": "row", "row": 3, "column": None}]


def test_wrapped_and_run_together_words_and_subscripts_still_match(tmp_path: Path) -> None:
    lines = docx(tmp_path / "wrap.docx", ["Activity is multiplied by the factor for CO\u2082, CH\u2084", "and N\u2082O.",
                                          "Emissions follow the organiza-", "tional boundary.",
                                          "Statedinmanagement\u2019sassertion."])
    assert [a["line"] for a in sa.locate(lines, "factor for CO2, CH4 and N2O", None)] == [1, 2]
    assert [a["line"] for a in sa.locate(lines, "the organizational boundary", None)] == [3, 4]
    assert [a["line"] for a in sa.locate(lines, "in management\u2019s assertion", None)] == [5]


def test_csv_column_comes_from_the_parsers_cells_not_the_joined_row(tmp_path: Path) -> None:
    path = tmp_path / "gaps.csv"
    path.write_text('Site,Old,Note,Year\nKent,,Sold in 2024,2024\n,,Closed for good\nTroy,"a | b",Open\n', encoding="utf-8")
    source = lines_of(path)
    at = [{"parser_block_ids": [line.block_id]} for line in source.lines]
    assert sa.locate(source, "Sold in 2024", at[1]) == [{"kind": "row", "row": 2, "column": 2}]
    assert sa.locate(source, "Closed for good", at[2]) == [{"kind": "row", "row": 3, "column": 2}]
    assert sa.locate(source, "Open", at[3]) == [{"kind": "row", "row": 4, "column": 2}]
    assert sa.locate(source, "2024", at[1]) == [{"kind": "row", "row": 2, "column": None}]  # two cells hold it


def test_a_link_that_names_a_cell_never_highlights_another(tmp_path: Path) -> None:
    source = workbook(tmp_path)
    assert sa.locate(source, "EPA Emission Factors Hub", ref("Cover", "A2")) == []
    assert sa.place(source, ref("Cover", "A2")) == {"sheet": "Cover", "cell": "A2"}
    # A value's cell, quoted with the label beside it: the named cell is one of those highlighted.
    assert sa.locate(source, "Base year 2019", ref(ODD, "B7")) == [cell(ODD, "A7"), cell(ODD, "B7")]
    assert sa.place(source, ref("Old", "A1")) is None  # hidden
    assert sa.place(source, ref("Gone", "A1")) is None
    assert sa.place(source, {"parser_block_ids": ["x"]}) is None
    assert sa.place(source, ref(ODD, "row 3")) is None


def test_a_cell_the_viewer_does_not_draw_is_not_located(tmp_path: Path) -> None:
    book = openpyxl.Workbook()
    book.active.title = "Wide"
    book.active.cell(row=1, column=61, value="Past the last column")
    book.active.cell(row=2, column=1, value="Drawn cell")
    for number in range(31):
        book.create_sheet(f"S{number}")["A1"] = f"Tab number {number} only"
    path = tmp_path / "wide.xlsx"
    book.save(path)
    source = lines_of(path)
    assert sa.locate(source, "Drawn cell", ref("Wide", "A2")) == [cell("Wide", "A2")]
    assert sa.locate(source, "Past the last column", ref("Wide", "BI1")) == []
    # A sheet past the ones sent with the file is drawn when its tab or source is opened.
    assert sa.locate(source, "Tab number 30 only", ref("S30", "A1")) == [cell("S30", "A1")]


def test_a_search_does_not_read_every_line_for_every_quote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = docx(tmp_path / "long.docx", [f"Line number {n} of many" for n in range(500)]
                  + ["Emissions follow the organiza-", "tional boundary."])
    real, calls = sa._covered, []
    monkeypatch.setattr(sa, "_covered", lambda *args: calls.append(1) or real(*args))
    assert [a["line"] for a in sa.locate(source, "organizational boundary", None)] == [501, 502]
    assert sa.locate(source, "nowhere to be found", None) == []
    assert len(calls) < 10


def facilities(tmp_path: Path) -> sa.SourceFile:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Facilities"
    for row in (["No.", "Facility", "Ownership"], [1, "Alder Mill", "100 %"], [60, "Birch Yard", "60 %"],
                [5.3, "Cedar Depot", "5.3 %"], [200, "Dale Works", 0.4], [5, "Elm Shed", "5%"], [0.05, "Fir Barn", 0.5]):
        sheet.append(row)
    rates = book.create_sheet("Rates")
    for row in (["Biodiesel share", 0.053], ["Other share", 0.0531], ["Ten and", 10.053], ["Typed", "15.3%"],
                ["Renewable share", 0.125], ["Loss", 0.07], ["Twice", 0.08, 0.08]):
        rates.append(row)
    path = tmp_path / "facilities.xlsx"
    book.save(path)
    return lines_of(path)


@pytest.mark.parametrize(("quote", "reference", "cells"), [
    # printed as text: the text wins, spaced or not, with or without a reference
    ("Alder Mill ... 100 %", ref("Facilities", "B2"), ["B2", "C2"]),
    ("Alder Mill ... 100%", ref("Facilities", "B2"), ["B2", "C2"]),
    ("60 %", None, ["C3"]),
    ("60%", None, ["C3"]),
    ("Cedar Depot ... 5.3 %", ref("Facilities", "B4"), ["B4", "C4"]),
    ("5%", None, ["C6"]),
    ("5 %", ref("Facilities", "C6"), ["C6"]),
    # printed nowhere: nothing is guessed from a number that happens to fit
    ("200%", None, []),
    ("40%", None, []),
])
def test_a_quoted_percentage_is_found_as_printed_first(
        tmp_path: Path, quote: str, reference: dict[str, str] | None, cells: list[str]) -> None:
    assert sa.locate(facilities(tmp_path), quote, reference) == [cell("Facilities", c) for c in cells]


@pytest.mark.parametrize(("quote", "reference", "cells"), [
    ("12.5 %", ("Rates", "B5"), ["B5"]),
    ("7%", ("Rates", "B6"), ["B6"]),
    ("Renewable share ... 12.5%", ("Rates", "A5"), ["A5", "B5"]),  # a later piece: the named cell's row
    ("Dale Works ... 40 %", ("Facilities", "B5"), ["B5", "C5"]),
    ("Twice ... 8%", ("Rates", "A7"), ["A7"]),  # two cells of the row hold it: neither
    ("Renewable share ... 7%", ("Rates", "A5"), ["A5"]),  # another row's fraction
    ("Biodiesel share ... 40%", ("Rates", "A1"), ["A1"]),  # another sheet's
    ("12.5%", ("Rates", "A5"), []),  # not the named cell
    ("5.31%", ("Rates", "B1"), []),
    ("53%", None, []),
    ("12.5%", None, []),
])
def test_a_stored_fraction_is_marked_only_where_the_reference_points(
        tmp_path: Path, quote: str, reference: tuple[str, str] | None, cells: list[str]) -> None:
    found = sa.locate(facilities(tmp_path), quote, ref(*reference) if reference else None)
    assert found == [cell(reference[0], c) for c in cells] if reference else found == []


def test_a_percentage_is_not_the_tail_of_a_longer_one(tmp_path: Path) -> None:
    assert sa.locate(facilities(tmp_path), "5.3%", ref("Rates", "B4")) == []


@pytest.mark.parametrize(("printed", "quoted"), [("100 %", "100%"), ("100%", "100 %")])
def test_a_percentage_spaced_another_way_is_found_in_a_csv_and_a_text_file(
        tmp_path: Path, printed: str, quoted: str) -> None:
    (tmp_path / "a.csv").write_text(f"Alder Mill,{printed}\nBirch Yard,60\n")
    (tmp_path / "a.txt").write_text(f"Alder Mill is {printed} owned\n")
    assert sa.locate(lines_of(tmp_path / "a.csv"), quoted, None) == [{"kind": "row", "row": 1, "column": 1}]
    found = sa.locate(lines_of(tmp_path / "a.txt"), quoted, None)
    assert [a["line"] for a in found] == [1]


@pytest.mark.parametrize("separator", ["---------- Forwarded message ---------", "-----Original Message-----", "----------"])
def test_a_quote_running_across_an_emails_forwarding_line_is_located(tmp_path: Path, separator: str) -> None:
    path = tmp_path / "forward.eml"
    path.write_bytes(("From: marcus@quillfern.example\r\nSubject: Fwd: June\r\nContent-Type: text/plain\r\n\r\n"
                      f"Can you send this to Priya?\r\n\r\n{separator}\r\nFrom: Lakeshore Billing\r\n"
                      "Your June statement is ready\r\n").encode())
    source = lines_of(path)
    quote = f"Can you send this to Priya? {separator} From: Lakeshore Billing"
    first = next(i for i, line in enumerate(source.lines, start=1) if line.text == "Can you send this to Priya?")
    assert [a["line"] for a in sa.locate(source, quote, None)] == [first, first + 1, first + 2]  # whole lines
