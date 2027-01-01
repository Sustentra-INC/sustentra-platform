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
@pytest.mark.parametrize("before, earlier", [
    ((EARLIER, "2. Facilities"), True),  # the title
    (("2. Facilities", "Table 3: sites in the 2023 base year"), True),  # a caption
    (("Base Year Report 2023",), True),  # the document's own heading
    (("Reporting year 2023",), True),
    (("2. Facilities",), False),  # no year at all
])
def test_the_table_of_a_report_only_suggests_facilities(tmp_path: Path, suffix: str, before: tuple[str, ...], earlier: bool) -> None:
    rows = facility_tables.from_document(_report(tmp_path / f"plan{suffix}", before), "r1", f"plan{suffix}", INVENTORY)
    assert [r["excluded"] for r in rows] == ([None, None, None] if earlier else [None, False, False])
    rows = [{**r, "report": True} for r in rows]
    # with no other list, nobody already listed is taken off it and nobody is named excluded
    alone = facility_list.suggest([], rows, TYPED)
    assert {f["name"] for f in alone["facilities"]} == {"Larch Works", "Maple Depot", "Alder Shop", "Old Mill"}
    assert alone["excluded"] == []
    # beside the current workbook: its Alder Shop stays out unless a report with no earlier year has it in
    found = facility_list.suggest([], [*rows, *_current()], TYPED)
    assert {f["name"] for f in found["facilities"]} >= {"Larch Works", "Maple Depot", "Old Mill"}
    assert [(e["name"], e["source"]["file_name"]) for e in found["excluded"]] == (
        [("Alder Shop", "Tamarack_GHG_2025.xlsx")] if earlier else [])
    assert not found["unread"], found["unread_rows"]
