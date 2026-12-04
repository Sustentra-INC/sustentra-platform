"""A usage table of only two columns (a label and a quantity with a unit) is read; a two-column table that is not
usage is not. All data is invented and hand-worked."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.adapters.parsers.excel_parser import parser_output_from_sheets
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")


def _book(*sheets: tuple[str, list[list[Any]]]) -> dict[str, Any]:
    built = [(n, [[(f"{'ABCDEFGHIJ'[j]}{i + 1}" if v is not None else None, v) for j, v in enumerate(r)]
                  for i, r in enumerate(rows)]) for n, rows in sheets]
    return parser_output_from_sheets(built, parser_name="openpyxl", document_id="DOC-1", processing_run_id="R")


def _quantities(book: dict[str, Any], targets: list[dict]) -> list[dict]:
    outcome = StationaryCombustionExtractor().extract(book, targets, "EV-1")
    return [c for c in outcome.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"] is not None]


def test_undated_two_sites_are_both_read_and_reviewed(targets: list[dict]) -> None:
    def site(name: str) -> tuple[str, list[list[Any]]]:
        return name, [["Facility", f"{name} Plant"], [], ["Product", "Gallons"], ["Diesel", 100], ["Diesel", 70]]

    q = _quantities(_book(site("North"), site("South")), targets)
    assert [float(c["normalized_value"]) for c in q] == [100, 70, 100, 70]  # 340: both sites read
    assert all(c.get("review_status", "pending") != "accepted" for c in q)  # nothing is auto-accepted
    # The sheets print the same rows, so one is flagged for a person to check; the other is not.
    flagged = [c for c in q if "possible_double_count" in c["validation_flags"]]
    assert len(flagged) == 2
    assert sum(float(c["normalized_value"]) for c in q if c not in flagged) == 170


def test_month_therms_twelve_rows(targets: list[dict]) -> None:
    months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
              "November", "December"]
    rows = [["Month", "Therms"]] + [[m, 10 * (i + 1)] for i, m in enumerate(months)]
    q = _quantities(_book(("Gas", rows)), targets)
    assert len(q) == 12
    # 10 * (1 + ... + 12) = 780 therms, kept as read in the raw value; normalised to MMBtu at 0.1 per therm = 78
    assert sum(float(c["raw_value"]) for c in q) == 780
    assert sum(float(c["normalized_value"]) for c in q) == pytest.approx(78, rel=1e-12)


def test_product_gallons_with_a_total_row_does_not_count_the_total(targets: list[dict]) -> None:
    rows = [["Product", "Gallons"], ["Diesel", 100], ["Propane", 40], ["Total", 140]]
    q = _quantities(_book(("Fuel", rows)), targets)
    assert [float(c["normalized_value"]) for c in q] == [100, 40]


def test_fuel_quantity_gal(targets: list[dict]) -> None:
    rows = [["Fuel", "Quantity (gal)"], ["Diesel", 60], ["Propane", 25]]
    q = _quantities(_book(("Fuel", rows)), targets)
    assert [float(c["normalized_value"]) for c in q] == [60, 25]


@pytest.mark.parametrize("rows", [
    [["Item", "Notes"], ["Generator", "serviced in March"], ["Boiler", 12]],
    [["Name", "Phone"], ["Ada Example", 5550100], ["Ben Example", 5550101]],
    [["Item", "Quantity"], ["Total", 140]],  # a totals-only summary
    [["Product", "Unit"], ["Diesel", "gal"]],
    [["Item", "Notes"], ["Diesel", 100], ["Propane", 40]],
])
def test_two_column_tables_that_are_not_usage_are_not_read(targets: list[dict], rows: list[list[Any]]) -> None:
    assert _quantities(_book(("Sheet1", rows)), targets) == []
