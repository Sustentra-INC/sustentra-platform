"""PRO-152: which documents the automatic read takes as the company's workbook.

A workbook set to the wrong type is put right by moving it to "Summary documents and workbook": it counts when it is
an Excel file that reads as an inventory workbook. Only Excel files count, whatever their type says.
"""

import asyncio
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.api import company_column as api
from backend.app.api import company_column_auto as auto
from backend.app.api import methodology_review
from backend.app.services import facility_list
from backend.app.services.company_column.rules import LineRef

SUMMARY = "block:summary"
LINE = "s1:stationary:propane:company"
INVENTORY = {
    "Summary": [["Example Co GHG Emissions Inventory 2024"], ["Source", "tCO2e"], ["Scope 1", 10.5], ["Scope 2", 4.2]],
    "Stationary": [["Facility", "Fuel", "Quantity", "Unit"], ["Works", "Propane", 500, "gal"]],
    "Emission factors": [["Fuel", "kg CO2 per MMBtu"], ["Propane", 62.87]],
}
FACILITY_LIST = {
    "Facilities": [["Facility", "Address"], ["Works", "1 Main St"]],
    "Sources": [["Facility", "Source"], ["Works", "Boiler"]],
    "Contacts": [["Facility", "Name"], ["Works", "A Person"]],
}
OTHER_SUMMARY = {
    "Summary": [["Example Co energy summary 2024"], ["Fuel", "Gallons"], ["Propane", 500]],
    "March": [["Fuel", "Gallons"], ["Propane", 40]],
    "April": [["Fuel", "Gallons"], ["Propane", 30]],
}


def moved(*moves: tuple[str, str]) -> dict[str, Any]:
    return {"placements": [{"from": a, "to": b} for a, b in moves]}


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    files: dict[str, dict[str, Any]] = {}
    runs: dict[str, dict[str, Any]] = {}

    def add(document_id: str, sheets: dict[str, list[list[Any]]] | None, type_id: str | None = "CT-S1-FUELQTY",
            name: str | None = None) -> None:
        path = tmp_path / (name or f"{document_id}.xlsx")
        if sheets is None:
            path.write_bytes(b"%PDF-1.4 a management plan")
        else:
            book = openpyxl.Workbook()
            book.remove(book.active)
            for title, rows in sheets.items():
                sheet = book.create_sheet(title)
                for row in rows:
                    sheet.append(row)
            book.save(path)
        files[document_id] = {"document_id": document_id, "engagement_id": "ENG-1", "file_name": path.name,
                              "mime_type": None, "path": path}
        if type_id:
            runs[document_id] = {"canonical_type_id": type_id}

    class Uploads:
        def list_documents(self, engagement_id: str) -> list[dict[str, Any]]:
            return list(files.values())

    monkeypatch.setattr(api.documents_api, "latest_pipeline_runs", lambda engagement_id: runs)
    monkeypatch.setattr(api.documents_api, "current_upload_service", Uploads)
    monkeypatch.setattr(api.documents_api, "_stored_file",
                        lambda document_id, user: (files[document_id], files[document_id]["path"]))

    def found(decisions: dict[str, dict[str, Any]]) -> list[str]:
        return api._inventory_workbooks("ENG-1", decisions, None)  # type: ignore[arg-type]  # the fake store takes no user

    found.add = add  # type: ignore[attr-defined]
    api._SHAPES.clear()
    return found


@pytest.mark.parametrize("type_id", ["CT-S1-FUELQTY", None])
def test_a_workbook_a_person_moved_to_summary_documents_counts(library, type_id: str | None) -> None:  # noqa: ANN001
    library.add("WB", INVENTORY, type_id)
    assert library({"WB": moved((LINE, SUMMARY))}) == ["WB"]


@pytest.mark.parametrize("decision", [None, moved((LINE, "supporting:unassigned")),
                                      moved((LINE, SUMMARY), (SUMMARY, LINE)),
                                      moved((LINE, SUMMARY), ("*", LINE))])
def test_the_same_file_elsewhere_does_not(library, decision: dict[str, Any] | None) -> None:  # noqa: ANN001
    library.add("WB", INVENTORY)
    assert library({"WB": decision} if decision else {}) == []


@pytest.mark.parametrize("sheets", [FACILITY_LIST, OTHER_SUMMARY, None], ids=["facility list", "summary", "pdf"])
def test_another_moved_document_does_not(library, sheets: Any) -> None:  # noqa: ANN001
    library.add("DOC", sheets, name=None if sheets else "plan.pdf")
    assert library({"DOC": moved((LINE, SUMMARY))}) == []


def test_a_document_that_is_not_excel_neither_counts_nor_stands_in_the_way(library) -> None:  # noqa: ANN001
    library.add("PLAN", None, "CT-GHG-WORKBOOK", name="management plan.pdf")
    assert library({}) == []
    library.add("WB", INVENTORY, "CT-GHG-WORKBOOK")
    assert library({}) == ["WB"]
    assert auto.choose(None, library({}), set(), False) == "WB"


def test_a_typed_workbook_that_was_also_moved_is_named_once(library) -> None:  # noqa: ANN001
    library.add("WB", INVENTORY, "CT-GHG-WORKBOOK")
    assert library({"WB": moved((LINE, SUMMARY))}) == ["WB"]


# --- the facility list a company-wide line asks for ------------------------------------------------------------------
COMPANY = [LineRef("s1:stationary:propane:company", "company", ("Company-wide",), "Propane", "gal")]


@pytest.mark.parametrize("stored, found, state, unread, names", [
    (["Works"], [], "accepted", [], ["Works"]),
    ([], ["Works"], "pending", [], ["Works"]),
    (["Works"], ["works", "Depot"], "pending", [], ["works", "Depot"]),
    ([], [], "none", [], []),
    (["Works"], [], "accepted", [{"is_list": True}], None),
], ids=["stored", "found in documents", "stored and found", "none", "a list nobody could read"])
def test_the_facility_list_is_the_one_methodology_review_has(
        monkeypatch: pytest.MonkeyPatch, stored: list[str], found: list[str], state: str, unread: list[dict[str, Any]],
        names: list[str] | None) -> None:
    async def loaded(db: Any, engagement: Any, user: Any) -> object:
        return object()

    async def suggested(db: Any, engagement: Any, docs: Any, kept: Any) -> dict[str, Any]:
        return {"unread_documents": unread}

    monkeypatch.setattr(methodology_review, "_loaded", loaded)
    monkeypatch.setattr(methodology_review, "_suggested_facilities", suggested)
    monkeypatch.setattr(facility_list, "state_of", lambda suggestion, settings: state)
    monkeypatch.setattr(facility_list, "waiting", lambda suggestion, settings: ([{"name": n} for n in found], []))
    engagement = {"settings": {"facilities": [{"name": n} for n in stored]}}
    assert asyncio.run(api._facility_names(None, engagement, None, COMPANY)) == names  # type: ignore[arg-type]


def test_a_list_that_cannot_be_read_is_unknown_and_no_other_line_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(db: Any, engagement: Any, user: Any) -> object:
        raise RuntimeError("no documents")

    monkeypatch.setattr(methodology_review, "_loaded", broken)
    assert asyncio.run(api._facility_names(None, {"settings": {}}, None, COMPANY)) is None  # type: ignore[arg-type]
    assert asyncio.run(api._facility_names(None, {}, None, [])) is None  # type: ignore[arg-type]
