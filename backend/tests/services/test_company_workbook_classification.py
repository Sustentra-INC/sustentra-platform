"""A company's own GHG calculation workbook is the company GHG workbook (Block 1), never a mobile fuel record
(Claire/Skye end-to-end test, R05b). Its tabs hold fuel, vehicle and refrigerant rows that are the company's
calculation. Single-sheet logs and bills that merely carry emissions columns are unchanged."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.classification_service import ClassificationService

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
    assert result["review_required"] is False
    # no evidence type reaches its threshold, so nothing in the tabs is offered as a value
    others = [c for c in result["candidate_matches"] if c["canonical_type_id"] != "CT-GHG-WORKBOOK"]
    assert others == []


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
