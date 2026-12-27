"""PRO-121: a company's facility list is recognised by what is in it (Claire's sheet, Block 1), with no AI, and a list of
bills, vehicles, sources or usage by site is not taken for one."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services import facility_list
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


@pytest.mark.parametrize("name", ["Facility list.xlsx", "Book1.xlsx", "Gas bills and fleet.xlsx", "export.csv"])
@pytest.mark.parametrize("rows", [
    table(["Address"]), table(["Account number"], "4417-1"), table(["Gas account number", "Electric meter #"], "4417-1", "M-1"),
    table(["Grid region"], "RFCE"), table(["eGRID subregion"], "RFCE"), table(["Ownership %"], "50%"), table(["Status"], "In scope"),
    table(["Address", "City", "State", "ZIP", "Sq ft", "Owned or leased", "Business unit"], *"abcdefg"),
    [["Quillfern Packaging, Inc. Facility List 2025"], [], *table(["Address", "Status"], "1 Mill Rd", "In scope"), [], ["Note: leased sites included"]],
])
def test_a_facility_list_is_recognised_by_its_columns(tmp_path: Path, name: str, rows: Rows) -> None:
    path = write(tmp_path, name, {"Sheet1": rows})
    assert typed(path) == ("classified", LIST)
    grid = facility_list.grid_of(ParserService().parse_document(path, "D", "R"))
    found = facility_list.suggest([], facility_list.from_grid(grid, "D", name), [], [])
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
        assert facility_list.reads_as_list(ParserService().parse_document(write(tmp_path, name, sheets), "D", "R")) is False


def test_no_workbook_or_csv_of_the_test_sets_is_taken_for_one() -> None:
    files = [p for p in sorted(FIXTURES.rglob("*")) if p.suffix in (".xlsx", ".csv")]
    assert len(files) > 30
    assert [p.name for p in files if facility_list.reads_as_list(ParserService().parse_document(p, "D", "R"))] == []


def test_the_cell_a_csv_facility_came_from(tmp_path: Path) -> None:
    path = tmp_path / "sites.csv"
    path.write_text("Facility list\n\nSite,Address\nDover Plant,1 Mill Rd\n")
    grid = facility_list.grid_of(ParserService().parse_document(path, "D", "R"))
    assert facility_list.from_grid(grid, "D", "sites.csv")[0]["source"]["source_reference"] == {"sheet_name": None, "cell_or_range": "A4"}
