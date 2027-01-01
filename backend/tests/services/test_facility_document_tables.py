"""The facility table written in a company's report (a Word document or a PDF), and the grid region a table states."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pymupdf
import pytest

from backend.app.adapters.parsers.pdf_parser import PdfParser
from backend.app.api import methodology_review as api
from backend.app.services import facility_list, facility_tables
from backend.app.services.company_column.grid import Grid
from backend.app.services.parser_service import ParserService

HEADER = ["Facility", "Address", "Grid region", "Status"]
ROWS = [["Larch Works", "12 Quarry Rd, Dayton, OH 45402", "RFCW", "In scope"],
        ["Maple Depot", "40 Mill St, Fresno, CA 93721", "CAMX", "In scope"],
        ["Spruce Yard", "7 Dock Ave, Reno, NV 89501", "Great Basin utility", "In scope"],
        ["Willow Annex", "9 Elm St, Waco, TX 76701", "n/a", "Out of scope"]]
INVENTORY = facility_tables.Inventory("tamarack", ("2025",))
WANT = [("Larch Works", "RFCW"), ("Maple Depot", "CAMX"), ("Spruce Yard", None)]  # a region not named is never guessed


def _read(rows: list[dict[str, Any]]) -> tuple[list[tuple[str, Any]], list[str]]:
    found = facility_list.suggest([], rows)
    assert not found["unread"], found["unread_rows"]
    return [(f["name"], f.get("gridRegion")) for f in found["facilities"]], [e["name"] for e in found["excluded"]]


def _docx(path: Path) -> Path:
    para = "<w:p><w:r><w:t>{}</w:t></w:r></w:p>".format
    table = "<w:tbl>" + "".join("<w:tr>" + "".join(f"<w:tc>{para(c)}</w:tc>" for c in row) + "</w:tr>"
                                for row in (HEADER, *ROWS)) + "</w:tbl>"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   f"<w:body>{para('2. Facilities')}{table}{para('Emissions are reported each year.')}</w:body></w:document>")
    return path


def _pdf(path: Path) -> Path:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((40, 60), "2. Facilities", fontsize=12)
    for i, row in enumerate((HEADER, *ROWS)):
        for x, text in zip((40, 130, 360, 470), row):
            page.insert_text((x, 90 + i * 18), text, fontsize=9)
    page.insert_text((40, 220), "Emissions are reported each year.", fontsize=10)
    document.save(path)
    return path


@pytest.mark.parametrize("make, name", [(_docx, "plan.docx"), (_pdf, "plan.pdf")])
def test_the_table_of_a_report_is_the_company_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make: Any, name: str) -> None:
    path = make(tmp_path / name)

    class Storage:
        def is_owned_by(self, uri: str, owner: str) -> bool:
            return True

        def resolve_storage_uri(self, uri: str) -> Path:
            return path

    monkeypatch.setattr(api.documents_api, "current_upload_service", lambda: type("S", (), {"storage_service": Storage()})())
    rows = api._workbook_rows({"document_id": name, "storage_uri": "x", "file_name": name, "sha256": name}, INVENTORY)
    assert rows is not None
    assert _read(rows) == ([*WANT, ("Willow Annex", None)], [])  # a report's table only suggests: nobody is left out
    path.write_bytes(b"damaged")
    assert api._workbook_rows({"document_id": name, "storage_uri": "x", "file_name": name, "sha256": "other"}, INVENTORY) == []


def test_a_workbook_table_gives_its_stated_grid_region_and_the_reviewers_own_stands() -> None:
    grid = Grid()
    for r, row in enumerate((HEADER, *ROWS), start=1):
        for c, text in enumerate(row, start=1):
            grid.add("Facilities", r, c, text)
    rows = facility_tables.from_grid(grid, "d1", "Tamarack_GHG_2025.xlsx", INVENTORY)
    assert _read(rows) == (WANT, ["Willow Annex"])
    mine = [{"facilityId": "facility-larch-works", "name": "Larch Works", "gridRegion": "SRVC"}]
    assert facility_list.suggest([], rows, mine)["facilities"][0]["gridRegion"] == "SRVC"
    plain = [{k: v for k, v in r.items() if k != "region"} for r in rows]
    # a region is not part of what was accepted, so it never sends an accepted list back to waiting
    assert facility_list.suggest([], plain)["signature"] == facility_list.suggest([], rows)["signature"]
    other = [{**r, "region": "CAMX"} if r["name"] == "Larch Works" else r for r in rows]
    assert "gridRegion" not in facility_list.suggest([], [*rows, *[{**r, "rest": {}} for r in other]])["facilities"][0]


def test_a_table_of_something_else_is_not_read() -> None:
    output = {"text_blocks": [{"text": "Facility\tFuel\tQuantity"}, {"text": "Larch Works\tNatural gas\t100"},
                              {"text": "Facility\tSquare footage"}, {"text": "Larch Works\t2,000"}]}
    assert facility_tables.from_document(output, "d1", "Plan.docx", INVENTORY) == []


CURRENT = [["Larch Works", "12 Quarry Rd, Dayton, OH 45402", "In scope"], ["Maple Depot", "40 Mill St, Fresno, CA 93721", "In scope"],
           ["Alder Shop", "3 Bay St, Salem, OR 97301", "Out of scope"]]
BASE = [HEADER, ["Larch Works", "12 Quarry Rd, Dayton, OH 45402", "RFCW", "Out of scope"],
        ["Alder Shop", "3 Bay St, Salem, OR 97301", "NWPP", "In scope"],
        ["Old Mill", "9 B St, Bend, OR 97701", "NWPP", "In scope"]]
TYPED = [{"facilityId": "F1", "name": "Larch Works", "address": "12 Quarry Rd, Dayton, OH 45402"},
         {"facilityId": "F2", "name": "Maple Depot", "address": "40 Mill St, Fresno, CA 93721"}]
EARLIER = "Facilities in the 2023 inventory"


def _report(path: Path, before: tuple[str, ...]) -> dict[str, Any]:
    """A report of ``BASE`` under the lines ``before`` it: a title, a caption, a heading."""

    if path.suffix == ".docx":
        para = "<w:p><w:r><w:t>{}</w:t></w:r></w:p>".format
        table = "<w:tbl>" + "".join("<w:tr>" + "".join(f"<w:tc>{para(c)}</w:tc>" for c in row) + "</w:tr>" for row in BASE) + "</w:tbl>"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                       f"<w:body>{''.join(map(para, before))}{table}</w:body></w:document>")
        return ParserService().parse_document(path, "r1", "facility-list")
    document = pymupdf.open()
    page = document.new_page()
    for i, line in enumerate(before):
        page.insert_text((40, 40 + i * 18), line, fontsize=11)
    for i, row in enumerate(BASE):
        for x, text in zip((40, 130, 360, 470), row):
            page.insert_text((x, 120 + i * 18), text, fontsize=9)
    document.save(path)
    return PdfParser().parse(path, "r1", "facility-list")


def _current() -> list[dict[str, Any]]:
    grid = Grid()
    for r, row in enumerate((["Facility", "Address", "Status"], *CURRENT), start=1):
        for c, text in enumerate(row, start=1):
            grid.add("Facilities", r, c, text)
    return facility_tables.from_grid(grid, "w1", "Tamarack_GHG_2025.xlsx", INVENTORY)


@pytest.mark.parametrize("suffix", [".docx", ".pdf"])
@pytest.mark.parametrize("before, another", [
    ((EARLIER, "2. Facilities"), True),  # the title
    (("2. Facilities", "Table 3: sites in the 2023 inventory"), True),  # a caption
    (("Base Year Report 2023",), True),  # the document's own heading
    (("Reporting year 2023",), True),
    (("2. Facilities",), False),  # no year at all
    (("Facilities", "Base year 2019"), False),  # a base year is not the document's year
    (("Methodology", "Emissions are compared with a 2019 base year."), False),
    (("Facilities", "EPA Hub 2023 factors were used."), False),
])
def test_the_table_of_a_report_only_suggests_facilities(
        tmp_path: Path, suffix: str, before: tuple[str, ...], another: bool) -> None:
    rows = facility_tables.from_document(_report(tmp_path / f"plan{suffix}", before), "r1", f"plan{suffix}", INVENTORY)
    if another:  # a report that speaks of another year suggests nothing
        assert rows == []
        return
    assert [r["report"] for r in rows] == [True] * 3
    # with no other list, nobody already listed is taken off it and nobody is named excluded
    alone = facility_list.suggest([], rows, TYPED)
    assert {f["name"] for f in alone["facilities"]} == {"Larch Works", "Maple Depot", "Alder Shop", "Old Mill"}
    assert alone["excluded"] == []
    # beside the current workbook: its Alder Shop stays out, whatever the report says and whatever its year
    found = facility_list.suggest([], [*rows, *_current()], TYPED)
    assert {f["name"] for f in found["facilities"]} == {"Larch Works", "Maple Depot", "Old Mill"}
    assert [(e["name"], e["source"]["file_name"]) for e in found["excluded"]] == [("Alder Shop", "Tamarack_GHG_2025.xlsx")]
    assert not found["unread"], found["unread_rows"]


def _sheet(rows: list[list[str]], name: str = "Tamarack_GHG_2025.xlsx", document: str = "w1") -> list[dict[str, Any]]:
    grid = Grid()
    for r, row in enumerate(rows, start=1):
        for c, text in enumerate(row, start=1):
            grid.add("Facilities", r, c, text)
    return facility_tables.from_grid(grid, document, name, INVENTORY)


def _written(rows: list[list[str]], name: str = "plan.docx", title: str = "Facilities") -> list[dict[str, Any]]:
    output = {"text_blocks": [{"text": title}, *({"text": "\t".join(row)} for row in rows)]}
    return facility_tables.from_document(output, "r1", name, INVENTORY)


OWNED = [["Facility", "Ownership %", "Status"], ["Larch Works", "60%", "In scope"], ["Maple Depot", "100%", "In scope"]]
SAYS_40 = [["Facility", "Address", "Ownership %", "Status"], ["Larch Works", "12 Quarry Rd, Dayton, OH 45402", "40%", "In scope"]]


def test_a_report_never_replaces_a_share_and_the_source_is_where_the_value_came_from() -> None:
    book = _sheet(OWNED)
    person = [{"facilityId": "F1", "name": "Larch Works", "jointVenturePct": 60.0,
               "controlShare": {"approach": "Financial Control", "pct": 60}}]
    plain, found = facility_list.suggest([], book, person), facility_list.suggest([], [*_written(SAYS_40), *book], person)
    larch = next(f for f in found["facilities"] if f["name"] == "Larch Works")
    assert (larch["jointVenturePct"], larch["controlShare"]["pct"], larch["source"]["file_name"]) == (60.0, 60, "Tamarack_GHG_2025.xlsx")
    assert found["signature"] == plain["signature"] and len(found["facilities"]) == 2
    # the reviewer's own share, where no document gives one
    alone = facility_list.suggest([], _written(SAYS_40), person)["facilities"]
    assert [(f["jointVenturePct"], f["controlShare"]["pct"]) for f in alone] == [(60.0, 60)]


def test_a_report_fills_a_share_nobody_gives_unless_it_speaks_of_another_year() -> None:
    book = _sheet([["Facility", "Status"], ["Larch Works", "In scope"]])
    [filled] = facility_list.suggest([], [*_written(SAYS_40), *book])["facilities"]
    assert (filled["jointVenturePct"], filled["source"]["file_name"]) == (40.0, "plan.docx")
    noted = [[*SAYS_40[0], "Notes"], [*SAYS_40[1], "2023 inventory"]]
    for name, title, rows in (("BaseYear23.pdf", "Facilities", SAYS_40), ("plan.docx", "Facilities, FY23 inventory", SAYS_40),
                              ("plan.docx", "Facilities", noted), ("plan.docx", "Figures for 2025, compared with 2023", SAYS_40),
                              ("plan.docx", "Reporting year 2026", SAYS_40)):
        assert _written(rows, name, title) == [], (name, title, rows)


@pytest.mark.parametrize("name, title, address", [
    ("plan.docx", "Prepared March 2024", "12 Quarry Rd, Dayton, OH 45402"),
    ("plan.docx", "Last updated 12/15/2024", "12 Quarry Rd, Dayton, OH 45402"),
    ("plan.docx", "Prepared by Ana Ruiz on March 3, 2024", "12 Quarry Rd, Dayton, OH 45402"),
    ("Facilities 2024-12-31.docx", "Facilities", "12 Quarry Rd, Dayton, OH 45402"),
    ("plan.docx", "Facilities", "2000 Market St, Dayton, OH 45402"),  # a street number is not a year
])
def test_a_date_of_the_document_is_not_the_year_of_its_list(name: str, title: str, address: str) -> None:
    assert len(_written([SAYS_40[0], ["Larch Works", address, "40%", "In scope"]], name, title)) == 1
    grid = Grid()
    for r, row in enumerate(([title], ["Facility", "Address"], ["Larch Works", address]), start=1):
        for c, text in enumerate(row, start=1):
            grid.add("Facilities", r, c, text)
    assert facility_tables.earlier_workbook(grid, name.replace(".docx", ".xlsx"), INVENTORY) is False


def test_a_share_is_shown_beside_the_document_that_states_it() -> None:
    old = [{**row, "earlier": True} for row in _sheet(OWNED, "BaseYear23.xlsx", "b1")]
    found = facility_list.suggest([], [*old, *_written(SAYS_40)])["facilities"]
    larch = next(f for f in found if f["name"] == "Larch Works")
    assert (larch["jointVenturePct"], larch["source"]["file_name"]) == (40.0, "plan.docx")


def test_a_report_is_not_named_beside_a_region_of_the_reviewers_that_it_contradicts() -> None:
    book = _sheet([["Facility", "Address"], ["Maple Depot", "40 Mill St, Fresno, CA 93721"]])
    added = {"facilityId": "R1", "name": "Larch Works", "address": K, "gridRegion": "NWPP", "added": True}
    report = _written([["Facility", "Address", "Grid region", "Ownership %"], ["Larch Works", K, "CAMX", "40%"]])
    plain, found = facility_list.suggest([], book, [added]), facility_list.suggest([], [*report, *book], [added])
    assert found["signature"] == plain["signature"] and found["facilities"] == plain["facilities"]
    # one accepted before from a report, whose region the reviewer changed since: still listed, beside no document
    accepted = {**added, "added": False}
    before, after = facility_list.suggest([], report), facility_list.suggest([], report, [accepted])
    [kept] = after["facilities"]
    assert after["signature"] == before["signature"] and "source" not in kept and "jointVenturePct" not in kept
    assert kept["gridRegion"] == "NWPP"
    # beside a workbook that lists it, its share is not taken from a report that contradicts the region
    listing = _sheet([["Facility", "Address"], ["Larch Works", K]])
    [mine] = facility_list.suggest([], [*report, *listing], [accepted])["facilities"]
    assert mine["source"]["file_name"] == "Tamarack_GHG_2025.xlsx" and "jointVenturePct" not in mine
    # one that agrees is named
    [agrees] = facility_list.suggest([], report, [{**accepted, "gridRegion": "CAMX"}])["facilities"]
    assert agrees["source"]["file_name"] == "plan.docx"


def test_an_unreadable_row_of_a_report_switches_off_no_exclusion() -> None:
    rows = _written([["Facility", "Grid region"], ["Larch Works", "RFCW"], ["Average", "RFCW"], ["n/a", "CAMX"]])
    found = facility_list.suggest([], [*rows, *_current()])
    assert found["unread"] and [e["name"] for e in found["excluded"]] == ["Alder Shop"]


def test_a_city_in_the_workbook_and_the_full_address_in_a_report_are_one_facility() -> None:
    book = _sheet([["Facility", "Address"], ["Larch Works", "Dayton, OH"]])
    [one] = facility_list.suggest([], [*_written(SAYS_40), *book])["facilities"]
    assert one["address"] == "Dayton, OH"
    typed = [{"facilityId": "F1", "name": "Larch Works", "address": "Dayton, OH"}]
    [mine] = facility_list.suggest([], _written(SAYS_40), typed)["facilities"]
    assert (mine["facilityId"], mine["address"]) == ("F1", "Dayton, OH")
    elsewhere = _sheet([["Facility", "Address"], ["Larch Works", "Reno, NV"]])
    assert len(facility_list.suggest([], [*_written(SAYS_40), *elsewhere])["facilities"]) == 2


def test_an_earlier_years_workbook_only_suggests_too() -> None:
    old = _sheet([["Facilities in the 2023 inventory"], ["Facility", "Ownership %", "Status"], ["Larch Works", "40%", "In scope"],
                  ["Alder Shop", "100%", "In scope"]], "Base2023.xlsx", "b1")
    old = [{**row, "earlier": True} for row in old]
    found = facility_list.suggest([], [*old, *_sheet(OWNED + [["Alder Shop", "100%", "Out of scope"]])])
    assert [(f["name"], f.get("jointVenturePct")) for f in found["facilities"]] == [("Larch Works", 60.0), ("Maple Depot", None)]
    assert [e["name"] for e in found["excluded"]] == ["Alder Shop"]


@pytest.mark.parametrize("lines, name, earlier", [
    (["Facilities in the 2023 inventory"], "list.xlsx", True), ([], "Base2023.xlsx", True), ([], "BaseYear23.xlsx", True),
    (["Sites, FY23"], "list.xlsx", True), (["2025 inventory. Base year 2019."], "list.xlsx", False), ([], "list.xlsx", False),
])
def test_a_workbook_is_of_an_earlier_year_by_its_name_and_titles(lines: list[str], name: str, earlier: bool) -> None:
    grid = Grid()
    rows = [*([line] for line in lines), ["Facility", "Opened"], ["Larch Works", "2019"]]
    for r, row in enumerate(rows, start=1):
        for c, text in enumerate(row, start=1):
            grid.add("Facilities", r, c, text)
    assert facility_tables.earlier_workbook(grid, name, INVENTORY) is earlier


K = "12 Quarry Rd, Dayton, OH 45402"
REGION = [["Facility", "Address", "Grid region"], ["Larch Works", K, "CAMX"]]


def test_a_region_is_filled_only_beside_the_document_that_states_it() -> None:
    book = _sheet([["Facility", "Address"], ["Larch Works", K]])
    [listed] = facility_list.suggest([], [*_written(REGION), *book])["facilities"]
    assert "gridRegion" not in listed and listed["source"]["file_name"] == "Tamarack_GHG_2025.xlsx"
    [only] = facility_list.suggest([], _written(REGION))["facilities"]
    assert (only["gridRegion"], only["source"]["file_name"]) == ("CAMX", "plan.docx")
    assert _written(REGION, "BaseYear23.docx") == []
    # nor from a second workbook, and a share is not moved beside a region another document states
    second = _sheet(REGION, "Second.xlsx", "w2")
    first, other = facility_list.suggest([], [*book, *second])["facilities"][0], facility_list.suggest([], [*second, *book])["facilities"][0]
    assert first.get("gridRegion") is None and (other["gridRegion"], other["source"]["file_name"]) == ("CAMX", "Second.xlsx")
    [both] = facility_list.suggest([], [*_written(SAYS_40), *_sheet(REGION)])["facilities"]
    assert (both["gridRegion"], both["source"]["file_name"]) == ("CAMX", "Tamarack_GHG_2025.xlsx")
    assert "jointVenturePct" not in both


@pytest.mark.parametrize("sheets, name, earlier", [
    ({"Facilities": [], "eGRID2023": [["CAMX", "428"]]}, "GHG inventory.xlsx", False),
    ({"Facilities": [], "EPA Hub 2024": [["Natural gas", "53"]]}, "GHG inventory.xlsx", False),
    ({"Facilities": [], "2019": [["Scope 1", "10"]]}, "GHG inventory.xlsx", False),
    ({"Facilities": [], "Base Year 2019": [["Scope 1", "10"]]}, "GHG inventory.xlsx", False),
    ({"Facilities": [], "Notes": [["EPA Hub 2023 factors were used."]]}, "GHG inventory.xlsx", False),
    ({"Facilities": [], "Notes": [["Base year 2019"]]}, "GHG inventory.xlsx", False),
    ({"Facilities": [["Base year 2019"]]}, "GHG inventory.xlsx", False),
    ({"Facilities": [["EPA Hub 2023 factors were used."]]}, "GHG inventory.xlsx", False),
    ({"Facilities": [["Facilities in the 2023 inventory"]]}, "list.xlsx", True),
    ({"2023 facilities": []}, "list.xlsx", True),
    ({"Facilities": []}, "Inventory 2023.xlsx", True),
])
def test_a_workbooks_year_is_its_file_name_or_its_facility_sheets_title(
        sheets: dict[str, list[list[str]]], name: str, earlier: bool) -> None:
    grid = Grid()
    for index, (sheet, above) in enumerate(sheets.items()):
        rows = [*above, ["Facility", "Address"], ["Larch Works", K]] if index == 0 else above
        for r, row in enumerate(rows, start=1):
            for c, text in enumerate(row, start=1):
                grid.add(sheet, r, c, text)
    assert facility_tables.earlier_workbook(grid, name, INVENTORY) is earlier
