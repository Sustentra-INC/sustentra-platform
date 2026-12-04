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


def _flagged(outcome: Any) -> list[dict]:
    return [c for c in outcome.candidates if c["field_name"] == "activity_quantity"
            and "possible_double_count" in c["validation_flags"]]


def test_a_summary_sheet_over_the_detail_is_kept_and_flagged_not_dropped(targets: list[dict]) -> None:
    undated = [["Site", "Product", "Gallons"], ["North Plant", "Diesel", 180]]
    for order in ((("Detail", DETAIL), ("Summary", undated)), (("Summary", undated), ("Detail", DETAIL))):
        outcome, quantities = _read(_book(*order), targets)
        assert len(quantities) == 4  # nothing is dropped
        flagged = _flagged(outcome)
        assert [c["normalized_value"] for c in flagged] == [180]  # the undated summary, whichever comes first
        assert any("Sheet 'Summary' may repeat sheet 'Detail': check before accepting" in n for n in outcome.notes)


def test_a_copied_sheet_is_kept_with_its_lines_flagged(targets: list[dict]) -> None:
    log = [HEAD, ["2024-01-05", "Diesel", 60], ["2024-02-05", "Diesel", 40]]
    outcome, quantities = _read(_book(("Log", log), ("Log (2)", [list(r) for r in log])), targets)
    assert len(quantities) == 4 and len(_flagged(outcome)) == 2  # the later sheet's lines
    assert any("Sheet 'Log (2)' may repeat sheet 'Log'" in n for n in outcome.notes)
    assert {c["record_index"] for c in _flagged(outcome)} == {3, 4}


def test_a_recap_is_flagged_and_the_dated_detail_stays_primary(targets: list[dict]) -> None:
    detail = [HEAD, ["2024-01-05", "Diesel", 90], ["2024-02-05", "Diesel", 80]]
    recap = [["Period", "Fuel", "Gallons"], ["Jan", "Diesel", 90], ["Feb", "Diesel", 80]]
    outcome, quantities = _read(_book(("Detail", detail), ("Annual", recap)), targets)
    assert len(quantities) == 4
    assert {c["record_index"] for c in _flagged(outcome)} == {3, 4}
    facility = [c for c in outcome.candidates if c["field_name"] == "facility_name" and c["record_index"] == 3]
    assert not facility or facility[0]["raw_value"] is None  # "Annual" is not a facility


def test_partly_repeated_lines_are_kept_and_only_those_flagged(targets: list[dict]) -> None:
    one = [HEAD, ["2024-01-05", "Diesel", 100], ["2024-02-05", "Diesel", 50]]
    two = [HEAD, ["2024-02-05", "Diesel", 50], ["2024-03-05", "Diesel", 70]]
    outcome, quantities = _read(_book(("One", one), ("Two", two)), targets)
    assert len(quantities) == 4
    assert [c["normalized_value"] for c in _flagged(outcome)] == [50, 50]


def test_legitimate_sites_are_never_lost(targets: list[dict]) -> None:
    n = [["Facility", "North Plant"], [], HEAD]
    sites = {
        "same amounts, different dates": ([*n, ["2024-01-05", "Diesel", 100], ["2024-02-05", "Diesel", 100]],
                                          [["Facility", "South Plant"], [], HEAD, ["2024-03-05", "Diesel", 100],
                                           ["2024-04-05", "Diesel", 100]], 400),
        "total rows and equal totals": ([*n, ["2024-01-05", "Diesel", 60], ["2024-02-05", "Diesel", 40], ["Total", "", 100]],
                                        [["Facility", "South Plant"], [], HEAD, ["2024-01-09", "Diesel", 30],
                                         ["2024-02-09", "Diesel", 70], ["Total", "", 100]], 200),
        "fiscal year title": ([["Fiscal Year 2024 Diesel Log"], *n, ["2024-01-05", "Diesel", 60]],
                              [["Fiscal Year 2024 Diesel Log"], ["Facility", "South Plant"], [], HEAD,
                               ["2024-01-09", "Diesel", 30]], 90),
        "identical rows": ([*n, ["2024-01-05", "Diesel", 300]], [["Facility", "South Plant"], [], HEAD,
                                                                  ["2024-01-05", "Diesel", 300]], 600),
    }
    for label, (north, south, total) in sites.items():
        outcome, quantities = _read(_book(("North", north), ("South", south)), targets)
        assert _total(quantities) == total, label  # every site counts when accepted; nothing is dropped
        facilities = {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "facility_name"}
        assert {"North Plant", "South Plant"} <= facilities, label
    third = [("A", [["Facility", "Alpha"], [], HEAD, ["2024-01-05", "Diesel", 60]]),
             ("B", [["Facility", "Beta"], [], HEAD, ["2024-01-05", "Diesel", 40]]),
             ("C", [["Facility", "Gamma"], [], HEAD, ["2024-01-05", "Diesel", 100]])]
    outcome, quantities = _read(_book(*third), targets)
    assert _total(quantities) == 200 and len(quantities) == 3  # a site whose total equals the others' is a site
    assert not _flagged(outcome)


def test_fixed_monthly_deliveries_on_dated_sheets_are_not_flagged(targets: list[dict]) -> None:
    jan = [HEAD, ["2024-01-05", "Diesel", 500], ["2024-01-20", "Diesel", 500]]
    feb = [HEAD, ["2024-02-05", "Diesel", 500], ["2024-02-20", "Diesel", 500]]
    outcome, quantities = _read(_book(("Jan", jan), ("Feb", feb)), targets)
    assert _total(quantities) == 2000 and not _flagged(outcome)


def test_a_sheet_that_calls_itself_a_total_and_matches_the_others_is_flagged(targets: list[dict]) -> None:
    a = [HEAD, ["2024-01-05", "Diesel", 100], ["2024-02-05", "Diesel", 50]]
    b = [HEAD, ["2024-03-05", "Diesel", 30]]
    total = [["Quarter", "Fuel", "Gallons"], ["Q1", "Diesel", 180]]
    outcome, quantities = _read(_book(("Jan-Feb", a), ("Mar", b), ("Q1 total", total)), targets)
    assert len(quantities) == 4
    assert [c["normalized_value"] for c in _flagged(outcome)] == [180]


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


def test_the_sheets_read_are_capped_and_the_note_says_how_many_were_not(targets: list[dict]) -> None:
    sheets = [(f"Site {i:02d}", [["Facility", f"Plant {i}"], [], HEAD, [f"2024-01-{(i % 27) + 1:02d}", "Diesel", 100 + i]])
              for i in range(60)]
    outcome, quantities = _read(_book(*sheets), targets)
    assert len(quantities) == 50 and any("10 more sheet(s) with usage lines were not read" in n for n in outcome.notes)


def test_the_cap_counts_sheets_that_hold_usage_and_says_so_on_every_path(targets: list[dict]) -> None:
    notes_first = [(f"Notes {k}", [["note", k]]) for k in range(50)]
    sites = [("Site A", [["Facility", "Plant A"], [], HEAD, ["2024-01-05", "Diesel", 10]]),
             ("Site B", [["Facility", "Plant B"], [], HEAD, ["2024-01-06", "Diesel", 20]])]
    outcome, quantities = _read(_book(*notes_first, *sites), targets)
    assert [c["normalized_value"] for c in quantities] == [10, 20]  # not lost behind 50 empty sheets
    many = [(f"S{i}", [["Facility", f"P{i}"], [], HEAD, [f"2024-02-{i % 27 + 1:02d}", "Diesel", 5 + i]]) for i in range(51)]
    outcome, quantities = _read(_book(*many), targets)
    assert len(quantities) == 50 and any("1 more sheet(s) with usage lines were not read" in n for n in outcome.notes)


def test_a_hidden_sheet_of_an_xls_is_named_from_its_biff_visibility() -> None:
    from backend.app.adapters.parsers.xls_parser import hidden_sheet_names

    class Book:
        _sheet_visibility = [0, 1, 0, 2]

        @staticmethod
        def sheet_names() -> list[str]:
            return ["2024", "old", "Log", "vh"]

    assert hidden_sheet_names(Book()) == ["old", "vh"]
    assert hidden_sheet_names(type('B', (), {'sheet_names': staticmethod(lambda: ['a'])})()) == []


def test_a_workbook_with_one_usage_sheet_is_read_whole_as_before(targets: list[dict]) -> None:
    outcome, quantities = _read(_book(("Log", DETAIL), ("Notes", [["Notes"], ["x"]])), targets)
    assert _total(quantities) == 180


@pytest.mark.parametrize("flag", ["possible_double_count", "facility_from_tab_name"])
def test_bulk_accept_skips_the_new_flags(flag: str) -> None:
    from backend.app.services import review_bulk_service as bulk

    assert flag not in bulk.INFORMATIONAL_FLAGS  # a flagged value needs its own accept


def test_include_flagged_never_lifts_possible_double_count() -> None:
    from backend.app.services import review_bulk_service as bulk

    def item(name: str, value: Any, flags: list[str]) -> dict[str, Any]:
        return {"candidate_id": f"candidate::EV-1::D1::{name}::r1", "evidence_id": "EV-1", "document_id": "D1",
                "field_name": name, "display_label": name, "raw_value": None, "normalized_value": value, "unit": None,
                "confidence": 0.9, "validation_flags": flags, "record_index": None,
                "source_reference": {"document_id": "D1", "page_number": 1, "text_snippet": f"{name} {value}"}}

    result = {"document_id": "D1", "evidence_id": "EV-1", "canonical_type_id": "CT-S1-FUELQTY",
              "items": [item("facility_name", "North", []), item("activity_quantity", 180, ["possible_double_count"]),
                        item("activity_unit", "gal", ["unit_converted"])]}
    for include in (False, True):
        plan = bulk.plan_accept_all([result], [], include_flagged=include, document_id="D1", evidence_id="EV-1")
        held = [s for s in plan.skipped if s["field"].endswith("activity_quantity::r1")]
        assert held and held[0]["warning_codes"] == ["possible_double_count"], include
        assert not any(c["candidate_id"].endswith("activity_quantity::r1") for c in plan.accept), include


def test_a_consolidated_sheet_with_dated_lines_is_flagged_by_its_periods(targets: list[dict]) -> None:
    north = [HEAD, ["2024-01-05", "Diesel", 100], ["2024-02-05", "Diesel", 50]]
    south = [HEAD, ["2024-01-05", "Diesel", 30], ["2024-02-05", "Diesel", 20]]
    for tab in ("All Sites", "Combined", "Consolidated", "Portfolio", "Sheet9"):
        every = [HEAD, ["2024-01-05", "Diesel", 130], ["2024-02-05", "Diesel", 70]]
        outcome, quantities = _read(_book(("North", north), ("South", south), (tab, every)), targets)
        assert len(quantities) == 6, tab  # nothing dropped
        assert {c["record_index"] for c in _flagged(outcome)} == {5, 6}, tab
        assert any(f"Sheet '{tab}' may repeat sheet" in n for n in outcome.notes), tab


def test_a_site_with_dated_lines_that_does_not_equal_the_others_is_not_flagged(targets: list[dict]) -> None:
    a = [HEAD, ["2024-01-05", "Diesel", 100], ["2024-02-05", "Diesel", 50]]
    b = [HEAD, ["2024-01-05", "Diesel", 30], ["2024-02-05", "Diesel", 20]]
    c = [HEAD, ["2024-01-05", "Diesel", 131], ["2024-02-05", "Diesel", 70]]
    outcome, _ = _read(_book(("North", a), ("South", b), ("East", c)), targets)
    assert not _flagged(outcome)


def test_an_xls_sheet_is_hidden_by_the_visibility_bits_only() -> None:
    from backend.app.adapters.parsers.xls_parser import hidden_sheet_names

    class Book:
        _sheet_visibility = [0x00, 0x04, 0x01, 0x02, 0x06]  # 0x04 and a high bit alone are no visibility

        @staticmethod
        def sheet_names() -> list[str]:
            return ["a", "b", "c", "d", "e"]

    assert hidden_sheet_names(Book()) == ["c", "d", "e"]
