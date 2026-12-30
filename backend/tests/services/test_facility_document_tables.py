"""The facility table written in a company's report (a Word document or a PDF), and the grid region a table states."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pymupdf
import pytest

from backend.app.api import methodology_review as api
from backend.app.services import facility_list, facility_tables
from backend.app.services.company_column.grid import Grid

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
    assert _read(rows) == (WANT, ["Willow Annex"])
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
