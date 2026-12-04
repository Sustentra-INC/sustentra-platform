"""A workbook's every visible sheet is read, and no amount counts twice. All numbers are invented except the real
fixture XLSX-MULTI-002 (parser_reliability_test_set), a gas sheet and a biomass sheet."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.adapters.parsers.excel_parser import ExcelParser, parser_output_from_sheets
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor

REPO = Path(__file__).resolve().parents[3]
HEAD = ["Date", "Product", "Gallons"]


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")


def _book(*sheets: tuple[str, list[list[Any]]], hidden: list[str] | None = None) -> dict[str, Any]:
    letters = "ABCDEFGHIJ"
    built = [(n, [[(f"{letters[j]}{i + 1}" if v is not None else None, v) for j, v in enumerate(r)] for i, r in enumerate(rows)])
             for n, rows in sheets]
    output = parser_output_from_sheets(built, parser_name="openpyxl", document_id="DOC-1", processing_run_id="R")
    if hidden:
        output["hidden_sheets"] = hidden
    return output


def _read(output: dict[str, Any], targets: list[dict]) -> tuple[Any, list[dict]]:
    outcome = StationaryCombustionExtractor().extract(output, targets, "EV-1")
    return outcome, [c for c in outcome.candidates if c["field_name"] == "activity_quantity"]


def _total(quantities: list[dict]) -> float:
    return sum(float(c["normalized_value"]) for c in quantities)


DETAIL = [HEAD, ["2024-01-05", "Diesel", 100], ["2024-02-05", "Diesel", 50], ["2024-03-05", "Diesel", 30]]  # 180


def test_a_summary_sheet_over_the_detail_is_not_counted_again(targets: list[dict]) -> None:
    summary = [["Month", "Product", "Gallons"], ["Total", "Diesel", 180]]
    summary_months = [["Facility", "North Plant"], [], ["Date", "Product", "Gallons"], ["2024-01-05", "Diesel", 100],
                      ["2024-02-05", "Diesel", 50], ["2024-03-05", "Diesel", 30]]
    outcome, quantities = _read(_book(("Detail", DETAIL), ("Summary", summary_months)), targets)
    assert _total(quantities) == 180  # was 360 when both sheets were read
    assert any("repeats the lines" in n for n in outcome.notes)
    outcome, quantities = _read(_book(("Summary", summary_months), ("Detail", DETAIL)), targets)
    assert _total(quantities) == 180
    outcome, quantities = _read(_book(("Detail", DETAIL), ("Summary", summary)), targets)
    assert _total(quantities) == 180 and len(quantities) == 3  # a one-line "Total" sheet restates the detail


def test_a_sheet_that_totals_the_others_is_left_out(targets: list[dict]) -> None:
    a = [HEAD, ["2024-01-05", "Diesel", 100], ["2024-02-05", "Diesel", 50]]
    b = [HEAD, ["2024-03-05", "Diesel", 30]]
    total = [HEAD, ["2024-Q1", "Diesel", 180]]
    outcome, quantities = _read(_book(("Jan-Feb", a), ("Mar", b), ("Q1 total", total)), targets)
    assert _total(quantities) == 180 and len(quantities) == 3
    assert any("totals what the other sheets hold" in n for n in outcome.notes)


def test_a_copied_sheet_is_not_counted_twice(targets: list[dict]) -> None:
    log = [HEAD, ["2024-01-05", "Diesel", 60], ["2024-02-05", "Diesel", 40]]  # 100
    outcome, quantities = _read(_book(("Log", log), ("Log (2)", [list(r) for r in log])), targets)
    assert _total(quantities) == 100 and len(quantities) == 2  # was 200


def test_a_recap_sheet_with_other_labels_but_the_same_amounts_is_not_counted_twice(targets: list[dict]) -> None:
    detail = [HEAD, ["2024-01-05", "Diesel", 90], ["2024-02-05", "Diesel", 80]]  # 170
    recap = [["Period", "Fuel", "Gallons"], ["Jan", "Diesel", 90], ["Feb", "Diesel", 80]]
    outcome, quantities = _read(_book(("Detail", detail), ("Recap", recap)), targets)
    assert _total(quantities) == 170  # was 340


def test_partly_repeated_lines_are_kept_and_flagged_so_bulk_accept_skips_them(targets: list[dict]) -> None:
    one = [HEAD, ["2024-01-05", "Diesel", 100], ["2024-02-05", "Diesel", 50]]
    two = [HEAD, ["2024-02-05", "Diesel", 50], ["2024-03-05", "Diesel", 70]]
    outcome, quantities = _read(_book(("One", one), ("Two", two)), targets)
    assert len(quantities) == 4
    flagged = [c["normalized_value"] for c in outcome.candidates if "possible_double_count" in c["validation_flags"]
               and c["field_name"] == "activity_quantity"]
    assert flagged == [50, 50]  # the repeated line on both sheets, not their other lines


def test_two_sheets_with_the_same_total_and_different_lines_are_kept_and_flagged(targets: list[dict]) -> None:
    north = [HEAD, ["2024-01-05", "Diesel", 60], ["2024-02-05", "Diesel", 40]]
    south = [HEAD, ["2024-01-09", "Diesel", 55], ["2024-02-09", "Diesel", 45]]
    outcome, quantities = _read(_book(("North", north), ("South", south)), targets)
    assert _total(quantities) == 200  # two sites may use the same amount: kept
    assert all("possible_double_count" in c["validation_flags"] for c in quantities[2:])


def test_monthly_sheets_and_two_sites_are_all_read(targets: list[dict]) -> None:
    months = [(m, [HEAD, [f"2024-0{i}-05", "Diesel", 10 * i]]) for i, m in enumerate(["Jan", "Feb", "Mar"], start=1)]
    outcome, quantities = _read(_book(*months), targets)
    assert [c["normalized_value"] for c in quantities] == [10, 20, 30]
    sites = _book(("North Plant", [HEAD, ["2024-01-05", "Diesel", 100]]), ("South Yard", [HEAD, ["2024-01-05", "Diesel", 70]]))
    outcome, quantities = _read(sites, targets)
    assert [c["normalized_value"] for c in quantities] == [100, 70]
    assert not any("possible_double_count" in c["validation_flags"] for c in outcome.candidates)


def test_the_real_fixture_reads_the_biomass_sheet_too(targets: list[dict]) -> None:
    path = REPO / "parser_reliability_test_set" / "raw_documents" / "excel" / "XLSX-MULTI-002.xlsx"
    outcome, quantities = _read(ExcelParser().parse(path, "DOC-1", "RUN-1"), targets)
    assert outcome.records == 12  # 10 gas months before
    assert [c["normalized_value"] for c in quantities[-2:]] == [460, 490]
    assert [c["unit"] for c in quantities[-2:]] == ["short_ton", "short_ton"]
    assert _total(quantities[:10]) == 12000 + 11500 + 11000 + 9400 + 7800 + 6800 + 6300 + 10500 + 11500 + 12000
    assert not any("possible_double_count" in c["validation_flags"] for c in outcome.candidates)


def test_a_hidden_sheet_is_not_read_and_the_note_says_so(targets: list[dict]) -> None:
    hidden = [HEAD, ["2024-04-05", "Diesel", 999]]
    outcome, quantities = _read(_book(("Log", DETAIL), ("Old", hidden), ("Log2", [HEAD, ["2024-05-05", "Diesel", 7]]),
                                      hidden=["Old"]), targets)
    assert _total(quantities) == 187
    assert any("Hidden sheet(s) not read: Old" in n for n in outcome.notes)


def test_a_notes_or_pivot_sheet_adds_nothing(targets: list[dict]) -> None:
    notes = [["Notes"], ["Meter replaced in March"], ["Prepared by the plant office"]]
    pivot = [["Row Labels", "Sum of Gallons"], ["Diesel", 180], ["Grand Total", 180]]
    outcome, quantities = _read(_book(("Log", DETAIL), ("Notes", notes), ("Pivot", pivot)), targets)
    assert _total(quantities) == 180 and len(quantities) == 3


def test_a_sheet_takes_no_facility_from_another_sheet(targets: list[dict]) -> None:
    north = [["Facility", "North Plant"], ["Account #", "4417-2290-31"], [], HEAD, ["2024-01-05", "Diesel", 100]]
    south = [HEAD, ["2024-04-05", "Diesel", 70]]
    outcome, _ = _read(_book(("North", north), ("Pump House", south)), targets)
    by = {(c["record_index"], c["field_name"]): c for c in outcome.candidates}
    assert by[(1, "facility_name")]["normalized_value"] == "North Plant"
    assert by[(2, "account_number")]["raw_value"] is None  # printed on the other sheet only
    assert by[(2, "account_number")]["empty_reason"] == "not_printed"
    # the tab name is only a weak, flagged candidate, and only when it reads as a site
    weak = by[(2, "facility_name")]
    assert weak["normalized_value"] == "Pump House" and "facility_from_tab_name" in weak["validation_flags"]
    assert weak["confidence"] <= 0.3 and "carried_from" not in weak


@pytest.mark.parametrize("tab", ["Sheet1", "Summary", "Natural Gas", "January", "2024", "Log (2)"])
def test_a_tab_name_that_is_not_a_site_is_no_candidate(targets: list[dict], tab: str) -> None:
    other = [["Facility", "North Plant"], [], HEAD, ["2024-01-05", "Diesel", 100]]
    outcome, _ = _read(_book(("North", other), (tab, [HEAD, ["2024-04-05", "Diesel", 70]])), targets)
    candidate = next(c for c in outcome.candidates if c["record_index"] == 2 and c["field_name"] == "facility_name")
    assert candidate["raw_value"] is None and candidate["empty_reason"] in ("not_printed", "not_read")


def test_the_sheets_read_are_capped(targets: list[dict]) -> None:
    sheets = [(f"Site {i:02d}", [HEAD, [f"2024-01-{(i % 27) + 1:02d}", "Diesel", 100 + i]]) for i in range(60)]
    outcome, quantities = _read(_book(*sheets), targets)
    assert len(quantities) == 50 and any("10 more sheet(s) were not read" in n for n in outcome.notes)


def test_a_workbook_with_one_usage_sheet_is_read_whole_as_before(targets: list[dict]) -> None:
    outcome, quantities = _read(_book(("Log", DETAIL), ("Notes", [["Notes"], ["x"]])), targets)
    assert _total(quantities) == 180
