"""PRO-121: a company's facility list is recognised in real files by what is in it (Claire's sheet, Block 1), with no AI. What
is and is not understood is in ``test_facility_tables.py``."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services import facility_list, facility_tables
from backend.app.services.classification_service import ClassificationService
from backend.app.services.parser_service import ParserService

LIST = "CT-GHG-FACSRCLIST"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SITES = [["Dover Plant", "1 Mill Rd, Dover DE"], ["Salem Plant", "2 Mill Rd, Salem OR"]]
Rows = list[list[Any]]


def write(folder: Path, name: str, sheets: dict[str, Rows]) -> Path:
    path = folder / name
    if path.suffix == ".csv":
        with path.open("w", newline="") as out:
            csv.writer(out).writerows(next(iter(sheets.values())))
        return path
    book = openpyxl.Workbook()
    book.remove(book.active)
    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    book.save(path)
    return path


def typed(path: Path) -> tuple[str, str | None]:
    parsed = ParserService().parse_document(path, "D", "R")
    result = ClassificationService().classify(
        {"document_id": "D", "engagement_id": "E", "file_name": path.name, "parser_output": parsed})
    return result["status"], result["primary_canonical_type_id"]


def table(headers: list[str], *values: str) -> Rows:
    return [["Site name", *headers], *[[name, *(values or (address,))] for name, address in SITES]]


@pytest.mark.parametrize("name", ["Facility list.xlsx", "Book1.xlsx", "export.csv"])
@pytest.mark.parametrize("rows", [
    table(["Address"]), table(["Status"], "In scope"),
    table(["Address", "Account number", "Meter #", "eGRID subregion", "Ownership %"], "1 Mill Rd", "4417-1", "M-1", "RFCE", "50%"),
    table(["Address", "City", "State", "ZIP", "Sq ft", "Owned or leased", "Business unit"], *"abcdefg"),
    [["Quillfern Packaging, Inc. Facility List 2025"], [], *table(["Address", "Status"], "1 Mill Rd", "In scope"), [], ["Prepared by the EHS team"]],
])
def test_a_facility_list_is_recognised_by_its_columns(tmp_path: Path, name: str, rows: Rows) -> None:
    path = write(tmp_path, name, {"Sheet1": rows})
    assert typed(path) == ("classified", LIST)
    grid = facility_tables.grid_of(ParserService().parse_document(path, "D", "R"))
    found = facility_list.suggest([], facility_tables.from_grid(grid, "D", name), [], [])
    assert [f["name"] for f in found["facilities"]] == ["Dover Plant", "Salem Plant"]


def test_included_and_excluded_sheets_and_notes_are_still_one_list(tmp_path: Path) -> None:
    sheets = {"Read me": [["Prepared by the EHS team"]], "Sites": table(["Address"]), "Excluded sites": table(["Address"])}
    assert typed(write(tmp_path, "a.xlsx", sheets)) == ("classified", LIST)


@pytest.mark.parametrize("sheets", [
    # bills
    {"Bills": table(["Account number", "Invoice date", "Amount"], "4417-1", "2025-01-31", "120.50")},
    {"Bills": table(["Address", "Statement date", "Total due"], "1 Mill Rd", "2025-01-31", "120.50")},
    {"Bills": table(["Account number", "Billing period", "Therms"], "4417-1", "Jan 2025", "100")},
    # vehicles
    {"Fleet": table(["Vehicle ID", "Status"], "TRK-1", "Active")}, {"Fleet": table(["Address", "Make", "Model"], "1 Mill Rd", "Ford", "F150")},
    # sources and equipment
    {"Sources": table(["Emission source", "Status"], "Boiler", "Active")}, {"Sources": table(["Address", "Fuel type"], "1 Mill Rd", "Diesel")},
    {"Equipment": table(["Equipment ID", "Location", "Status"], "B-1", "Roof", "Active")},
    # usage by site
    {"Usage": table(["Account number", "kWh"], "4417-1", "1200")}, {"Usage": table(["Meter number", "Jan", "Feb"], "M-1", "10", "20")},
    {"Usage": table(["Address", "2024", "2025"], "1 Mill Rd", "10", "20")}, {"Usage": table(["Month", "Quantity", "Unit"], "Jan", "10", "therms")},
    # something else about sites, or a list with other tables beside it
    {"Visits": table(["Address", "Visit date"], "1 Mill Rd", "2025-03-01")}, {"Sites": table(["Contact"], "J. Smith")},
    {"Sites": table(["Address"]), "Usage": [["Month", "Usage"], ["Jan", "10"]]},
    {"Sites": [*table(["Address"]), [], ["Month", "Usage"], ["Jan", "10"]]}, {"Sites": [["Site name", "Address"]]},
])
def test_other_lists_by_site_are_not_a_facility_list(tmp_path: Path, sheets: dict[str, Rows]) -> None:
    for name in ("book.xlsx", "book.csv") if len(sheets) == 1 else ("book.xlsx",):
        assert facility_tables.reads_as_list(ParserService().parse_document(write(tmp_path, name, sheets), "D", "R")) is False


@pytest.mark.parametrize("name", ["Gas usage.xlsx", "Deliveries.csv"])
@pytest.mark.parametrize("rows", [
    table(["Account number", "GJ"], "4417-1", "120"), table(["Meter number", "m3"], "M-1", "900"),
    table(["Address", "Delivered", "Product"], "1 Mill Rd", "2025-02-01", "Propane"),
])
def test_evidence_by_site_is_typed_exactly_as_without_the_facility_list_check(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, rows: Rows) -> None:
    path = write(tmp_path, name, {"Sheet1": rows})
    now = typed(path)
    monkeypatch.setattr(ClassificationService, "_reads_as_facility_list", staticmethod(lambda *_: False))
    assert typed(path) == now and now[1] != LIST


def test_no_site_of_a_real_workbook_is_lost(tmp_path: Path) -> None:
    head = ["Site", "Address", "Type", None, "Site", "Address"]
    path = write(tmp_path, "Sites.xlsx", {
        "Sites": [head, ["Kent JV", "1 A St", "Joint venture"], ["* Kent plant", "2 A St"], ["As of Right Mall"], ["Source: Boise"],
                  ["Warehouse", "3 A St", None, None, "Warehouse", "4 A St"], ["Month", "kWh"], ["January", 100], ["Reno Depot", "5 A St"]],
        "More sites": [["Plant", "Address"], ["Troy", "6 A St"]]})
    grid = facility_tables.grid_of(ParserService().parse_document(path, "D", "R"))
    found = facility_list.suggest([], facility_tables.from_grid(grid, "D", path.name, is_list=True), [])
    assert [f["name"] for f in found["facilities"]] == ["Kent JV", "* Kent plant", "As of Right Mall", "Source: Boise", "Warehouse (3 A St)", "Warehouse (4 A St)"]
    assert found["unread_rows"] == [{"file_name": "Sites.xlsx", "count": 6, "rows": ["Site, Address, Type, Site, Address", "Month, kWh", "January, 100"]}]
    assert [e["text"] for e in facility_tables.from_grid(grid, "D", path.name, is_list=True) if e.get("unread")][3:] == [
        "Reno Depot, 5 A St", "Plant, Address", "Troy, 6 A St"]


def test_no_workbook_or_csv_of_the_test_sets_is_taken_for_one() -> None:
    files = [p for p in sorted(FIXTURES.rglob("*")) if p.suffix in (".xlsx", ".csv")]
    assert len(files) > 30
    assert [p.name for p in files if facility_tables.reads_as_list(ParserService().parse_document(p, "D", "R"))] == []


def test_the_cell_a_csv_facility_came_from(tmp_path: Path) -> None:
    path = tmp_path / "sites.csv"
    path.write_text("Facility list\n\nSite,Address\nDover Plant,1 Mill Rd\n")
    grid = facility_tables.grid_of(ParserService().parse_document(path, "D", "R"))
    assert facility_tables.from_grid(grid, "D", "sites.csv")[0]["source"]["source_reference"] == {"sheet_name": None, "cell_or_range": "A4"}


@pytest.mark.parametrize(("hidden", "rows", "unread"), [
    ("Old sites", [["Site", "Address"], ["Reno Depot", "3 Mill Rd, Reno NV"]], ["Hidden sheet Old sites"]),
    ("Months", [["Month", "kWh"], ["January", 12]], []),
])
def test_a_hidden_sheet_of_a_real_workbook_is_said_when_it_looks_like_a_facility_list(
        tmp_path: Path, hidden: str, rows: Rows, unread: list[str]) -> None:
    path = tmp_path / "Sites.xlsx"
    book = openpyxl.Workbook()
    for name, cells in (("Sites", [["Site", "Address", "Status"], ["Dover Plant", "1 Mill Rd", "In scope"], ["Salem Plant", "2 Mill Rd", "Out of scope"]]),
                        (hidden, rows)):
        sheet = book.create_sheet(name)
        for row in cells:
            sheet.append(row)
    book.remove(book.worksheets[0])
    book[hidden].sheet_state = "hidden"
    book.save(path)
    parsed = ParserService().parse_document(path, "D", "R")
    entries = facility_tables.from_grid(facility_tables.grid_of(parsed), "D", path.name, is_list=True)
    entries += facility_tables.hidden_lists(parsed, "D", path.name, True)
    found = facility_list.suggest([], entries, [], [])
    assert [row for group in found["unread_rows"] for row in group["rows"]] == unread
    # the hidden sheet could change what is out of scope, so nobody is left out while it is not read
    assert [f["name"] for f in found["facilities"]] == (["Dover Plant", "Salem Plant"] if unread else ["Dover Plant"])
