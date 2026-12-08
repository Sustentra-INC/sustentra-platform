"""A company's own GHG calculation workbook is the company GHG workbook (Block 1), never a mobile fuel record
(Claire/Skye end-to-end test, R05b). Its tabs hold fuel, vehicle and refrigerant rows that are the company's
calculation. Single-sheet logs and bills that merely carry emissions columns are unchanged."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.classification_service import ClassificationService
from backend.app.services.extraction_target_service import ExtractionTargetService

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "company_workbooks"


def _classify(path: Path) -> dict[str, Any]:
    parsed = ExcelParser().parse(str(path), "D", "R")
    return ClassificationService().classify(
        {"document_id": "D", "engagement_id": "E", "file_name": path.name, "parser_output": parsed})


@pytest.mark.parametrize("name", ["sample_a_typical.xlsx", "sample_b_messy.xlsx"])
def test_claire_sample_workbooks_are_the_company_ghg_workbook(name: str) -> None:
    result = _classify(FIXTURES / name)
    assert result["status"] == "classified"
    assert result["primary_canonical_type_id"] == "CT-GHG-WORKBOOK"
    # no evidence type reaches its threshold, so nothing in the tabs is offered as a value ...
    targets = ExtractionTargetService().get_targets_for_classification_result(result)
    assert {t["canonical_type_id"] for t in targets} == {"CT-GHG-WORKBOOK"}
    # ... but the tabs read as a fleet fuel log too: the type is to be confirmed and the mobile fuel candidate kept
    assert result["review_required"] is True and "confirm the type" in str(result["notes"])
    mobile = [c for c in result["candidate_matches"] if c["canonical_type_id"] == "CT-S1-MOBFUEL"]
    assert mobile and all(c["confidence"] < c["threshold"] for c in mobile)


def _sheets(names_and_rows: dict[str, list[list[str]]]) -> dict[str, Any]:
    return {"tables": [{"sheet_name": n, "rows": rows} for n, rows in names_and_rows.items()]}


SUMMARY = [["Fictional Co 2024 Scope 1 and 2 GHG inventory"], ["Category", "CO2e (MT)"],
           ["Scope 1", "10"], ["Scope 2, location-based", "5"]]
FUEL = [["Fuel", "Gallons"], ["Diesel", "100"]]


def _type(parsed: dict[str, Any]) -> tuple[str, str | None]:
    result = ClassificationService().classify(
        {"document_id": "D", "engagement_id": "E", "file_name": "book.xlsx", "parser_output": parsed})
    return result["status"], result["primary_canonical_type_id"]


def test_a_summary_sheet_with_calculation_tabs_is_the_workbook() -> None:
    parsed = _sheets({"Summary": SUMMARY, "Fuel": FUEL, "Fleet": FUEL})
    assert _type(parsed) == ("classified", "CT-GHG-WORKBOOK")


def test_fewer_than_three_sheets_is_not_enough() -> None:
    parsed = _sheets({"Summary": SUMMARY, "Fuel": FUEL})
    assert _type(parsed)[1] != "CT-GHG-WORKBOOK"


def test_summary_must_be_the_first_visible_sheet() -> None:
    parsed = _sheets({"Fuel": FUEL, "Summary": SUMMARY, "Fleet": FUEL})
    assert _type(parsed)[1] != "CT-GHG-WORKBOOK"
    hidden = {**_sheets({"Notes": [["x"]], "Summary": SUMMARY, "Fuel": FUEL, "Fleet": FUEL}), "hidden_sheets": ["Notes"]}
    assert _type(hidden) == ("classified", "CT-GHG-WORKBOOK")


def test_a_first_sheet_with_bill_labels_is_not_the_workbook() -> None:
    billed = SUMMARY + [["Amount due", "100"]]
    assert _type(_sheets({"Summary": billed, "Fuel": FUEL, "Fleet": FUEL}))[1] != "CT-GHG-WORKBOOK"


FLEET = [["Vehicle", "Odometer", "Date", "Fuel", "Gallons"], ["Truck 1", "10,000", "2024-03-01", "Diesel", "30"],
         ["Truck 2", "20,000", "2024-03-05", "Diesel", "25"]]


def test_a_workbook_with_a_fleet_log_tab_keeps_the_fuel_candidate_and_asks_for_confirmation() -> None:
    result = ClassificationService().classify(
        {"document_id": "D", "engagement_id": "E", "file_name": "book.xlsx",
         "parser_output": _sheets({"Summary": SUMMARY, "Fleet": FLEET, "Fuel": FUEL})})
    assert (result["status"], result["primary_canonical_type_id"]) == ("classified", "CT-GHG-WORKBOOK")
    assert result["review_required"] is True
    assert any(c["canonical_type_id"] == "CT-S1-MOBFUEL" for c in result["candidate_matches"])


def test_a_workbook_that_does_not_read_as_a_fleet_log_needs_no_confirmation() -> None:
    result = ClassificationService().classify(
        {"document_id": "D", "engagement_id": "E", "file_name": "book.xlsx",
         "parser_output": _sheets({"Summary": SUMMARY, "Notes": [["Prepared by the sustainability team"]],
                                   "Factors": [["Gas", "GWP"], ["CH4", "28"]]})})
    assert result["primary_canonical_type_id"] == "CT-GHG-WORKBOOK" and result["review_required"] is False
