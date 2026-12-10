"""Chunk C1: the facility-list reader, on synthetic xlsx / csv files built in the test (no fixtures on disk, no AI)."""

from __future__ import annotations

import io
from collections.abc import Sequence
from typing import Any

import pytest
from openpyxl import Workbook

from backend.app.services.facility_list_reader import FacilityListResult, read_facility_list


def _xlsx(sheets: dict[str, Sequence[Sequence[Any]]], merges: dict[str, Sequence[str]] | None = None,
          formats: dict[str, dict[str, str]] | None = None) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(list(row))
        for rng in (merges or {}).get(title, ()):
            ws.merge_cells(rng)
        for coord, fmt in (formats or {}).get(title, {}).items():
            ws[coord].number_format = fmt
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _csv(rows: Sequence[Sequence[Any]]) -> bytes:
    return "\n".join(",".join("" if c is None else (f'"{c}"' if "," in str(c) else str(c)) for c in r) for r in rows).encode()


def _codes(result: FacilityListResult) -> set[str]:
    return {p.code for p in result.problems}


HEADER = ["Facility Name", "Address", "City", "State", "ZIP", "Ownership %"]
ROWS = [
    ["Austin Plant", "100 Congress Ave", "Austin", "TX", "78701", "100%"],
    ["Denver Office", "200 Larimer St", "Denver", "CO", "80202", "60%"],
    ["Boston Lab", "300 Beacon St", "Boston", "MA", "02116", "50%"],
]


# --- what it reads ----------------------------------------------------------------------------------
def test_reads_a_csv_with_types_and_sources():
    result = read_facility_list(_csv([HEADER, *ROWS]), "sites.csv")
    assert result.found and result.sheet is None and result.header_row == 1
    assert [r.name for r in result.rows] == ["Austin Plant", "Denver Office", "Boston Lab"]
    austin = result.rows[0]
    assert (austin.address, austin.city, austin.state, austin.zip) == ("100 Congress Ave", "Austin", "TX", "78701")
    assert austin.ownership_pct == 100.0
    assert austin.source.document == "sites.csv" and austin.source.cell == "A2"
    assert austin.cells["zip"].cell == "E2" and result.rows[2].cells["ownership_pct"].cell == "F4"
    assert 0.5 <= result.confidence <= 0.95
    assert result.problems == []


def _pct_rows(values):
    return [HEADER, *[[f"{n} Site", f"{i} {n} St", "Austin", "TX", f"7870{i}", v] for i, (n, v) in enumerate(zip("ABCDE", values), 1)]]


def _pcts(values, fmt=None):
    if fmt:
        data = _xlsx({"S": _pct_rows(values)}, formats={"S": {f"F{r}": fmt for r in range(2, 7)}})
        return [r.ownership_pct for r in read_facility_list(data, "w.xlsx").rows]
    return [r.ownership_pct for r in read_facility_list(_csv(_pct_rows(values)), "x.csv").rows]


def test_percent_formats_60_60pct_and_fraction():
    assert _pcts([60, 55, 100, 40, 10]) == [60, 55, 100, 40, 10]
    assert _pcts(["60%", "55%", "100%", "40%", "10%"]) == [60, 55, 100, 40, 10]
    assert _pcts([0.6, 0.55, 1, 0.4, "0.1"]) == [60, 55, 100, 40, 10]  # the whole column is 0..1: fractions
    assert _pcts([60, "60%", 20, 10, 5]) == [60, 60, 20, 10, 5]


def test_percent_formatted_cells_mean_percent_whatever_the_stored_number():
    assert _pcts([0.6, 60, 0.25, 70, 0.1], fmt="0%") == [60, 60, 25, 70, 10]


def test_out_of_range_percent_is_never_stored():
    result = read_facility_list(_csv(_pct_rows([150, -5, 60, 70, 80])), "x.csv")
    assert [r.ownership_pct for r in result.rows] == [None, None, 60, 70, 80]
    assert [p.code for p in result.problems].count("pct_out_of_range") == 2


def test_workbook_tab_among_other_tabs_by_search_and_by_name():
    bill = [["Account", "Billing Period", "kWh", "Amount Due"], ["123", "Jan", 900, 120.5], ["123", "Feb", 800, 110.0]]
    notes = [["About this workbook"], ["Prepared by the sustainability team"]]
    data = _xlsx({"Notes": notes, "Bills": bill, "Our Sites": [HEADER, *ROWS]})
    found = read_facility_list(data, "company.xlsx")
    assert found.found and found.sheet == "Our Sites"
    assert found.rows[1].source.sheet == "Our Sites" and found.rows[1].source.cell == "A3"
    named = read_facility_list(data, "company.xlsx", sheet="Our Sites")
    assert named.found and len(named.rows) == 3
    assert read_facility_list(data, "company.xlsx", sheet="Bills").rows == []


@pytest.mark.parametrize("labels", [
    ["Site Name", "Street Address", "City", "State", "Zip Code", "Equity Share"],
    ["Facility", "Address Line 1", "Town", "ST", "Postal Code", "% Ownership"],
    ["Location Name", "Site Address", "City", "State/Province", "ZIP", "Ownership Percentage"],
])
def test_header_variants(labels):
    result = read_facility_list(_csv([labels, *ROWS]), "x.csv")
    assert result.found and len(result.rows) == 3
    assert result.rows[1].zip == "80202" and result.rows[1].ownership_pct == 60.0


def test_header_below_a_title_block_and_fields_beyond_the_basics():
    rows = [
        ["Acme Corp facility list 2025"], ["(draft)"], ["Prepared 1 Mar 2026"],
        ["Facility Name", "Street", "City, State, ZIP", "Utility Account #", "Meter No.", "eGRID Subregion",
         "Ownership %", "Financial Control % / JV %", "In Scope?"],
        ["Austin Plant", "100 Congress Ave", "Austin, TX 78701", "A-1; A-2", "M1, M2", "ERCT", "100%", 100, "Yes"],
        ["Denver Office", "200 Larimer St", "Denver, CO 80202", 5551212, "M9", "RMPA", "60%", "40%", "No"],
    ]
    result = read_facility_list(_xlsx({"Sheet1": rows}), "w.xlsx")
    assert result.found and result.header_row == 4
    a, d = result.rows
    assert (a.city, a.state, a.zip) == ("Austin", "TX", "78701")
    assert a.account_numbers == ("A-1", "A-2") and a.meter_numbers == ("M1, M2",)
    assert a.egrid_subregion == "ERCT" and a.in_scope is True and a.financial_control_pct == 100.0
    assert d.account_numbers == ("5551212",) and d.ownership_pct == 60.0 and d.financial_control_pct == 40.0
    assert d.in_scope is False and d.cells["egrid_subregion"].cell == "F6"


def test_merged_two_row_header_with_split_address_columns():
    rows = [
        ["Facility Name", "Address", None, None, None, "Ownership %"],
        [None, "Street", "City", "State", "ZIP", None],
        ["Austin Plant", "100 Congress Ave", "Austin", "TX", "78701", "100%"],
        ["Denver Office", "200 Larimer St", "Denver", "CO", "80202", "60%"],
    ]
    data = _xlsx({"Sites": rows}, merges={"Sites": ["A1:A2", "B1:E1", "F1:F2"]})
    result = read_facility_list(data, "w.xlsx")
    assert result.found and result.header_row == 1
    assert [r.name for r in result.rows] == ["Austin Plant", "Denver Office"]
    assert result.rows[0].city == "Austin" and result.rows[0].source.cell == "A3"
    assert result.rows[1].zip == "80202"


def test_whole_address_in_one_cell_is_split():
    rows = [["Facility Name", "Address", "Account Number"],
            ["Austin Plant", "100 Congress Ave, Austin, TX 78701", "1"],
            ["Denver Office", "200 Larimer St, Denver, CO 80202", "2"]]
    result = read_facility_list(_csv(rows), "x.csv")
    first = result.rows[0]
    assert (first.address, first.city, first.state, first.zip) == ("100 Congress Ave", "Austin", "TX", "78701")


def test_totals_company_rows_are_skipped_and_reading_stops_at_the_blank_row():
    rows = [HEADER, ROWS[0], ["Total Owned Sites", None, None, None, None, None], ROWS[1], ROWS[2],
            ["Total", None, None, None, None, None], ["All sites"], ["Company"], ["All Locations"],
            ["Grand Total", None, None, None, None, "100%"],
            [None] * 6, ["Note: ownership as of 31 December"], ["* sites under 5 employees are excluded"]]
    result = read_facility_list(_csv(rows), "x.csv")
    assert [r.name for r in result.rows] == ["Austin Plant", "Denver Office", "Boston Lab"]
    assert "rows_below_table_not_read" in _codes(result)


# --- problems ---------------------------------------------------------------------------------------
def test_problems_duplicates_missing_address_pct_and_zip_state():
    rows = [HEADER,
            ["Austin Plant", "100 Congress Ave", "Austin", "TX", "78701", "100%"],
            ["austin  plant", "", "Austin", "TX", "78701", "150%"],
            ["Denver Office", "200 Larimer St", "Denver", "CO", "10001", "-5"],
            ["Odd Site", "1 Odd St", "Austin", "TX", "78701", "lots"]]
    result = read_facility_list(_csv(rows), "x.csv")
    assert result.found
    assert {"duplicate_name", "missing_address", "pct_out_of_range", "zip_state_mismatch", "pct_unreadable"} <= _codes(result)
    dup = [p for p in result.problems if p.code == "duplicate_name"]
    assert {p.cell for p in dup} == {"A2", "A3"}
    mismatch = [p for p in result.rows[2].problems if p.code == "zip_state_mismatch"]
    assert [p.cell for p in mismatch] == ["E4"]
    assert result.confidence < 0.75  # most rows carry a problem
    assert result.rows[1].ownership_pct is None


def test_short_zip_from_excel_number_is_padded():
    rows = [HEADER, ["Boston Lab", "300 Beacon St", "Boston", "MA", 2116, "100%"], ROWS[0]]
    result = read_facility_list(_xlsx({"S": rows}), "w.xlsx")
    assert result.rows[0].zip == "02116" and "zip_state_mismatch" not in _codes(result)


# --- what it refuses --------------------------------------------------------------------------------
BILLS = [["Facility Name", "Address", "Account Number", "Billing Period", "Usage kWh", "Amount Due"],
         ["Austin Plant", "100 Congress Ave", "A-1", "Jan 2025", 12000, 1400.5],
         ["Austin Plant", "100 Congress Ave", "A-1", "Feb 2025", 11000, 1300.0],
         ["Denver Office", "200 Larimer St", "A-2", "Jan 2025", 5000, 600.0]]
GHG = [["Facility", "State", "Scope 1 (tCO2e)", "Scope 2 (tCO2e)", "Total emissions"],
       ["Austin Plant", "TX", 120.5, 300.2, 420.7], ["Denver Office", "CO", 10.0, 90.0, 100.0]]
GHG_WITH_ADDRESS = [["Facility Name", "Address", "City", "State", "Scope 1 tCO2e", "Scope 2 tCO2e"],
                    ["Austin Plant", "100 Congress Ave", "Austin", "TX", 120.5, 300.2],
                    ["Denver Office", "200 Larimer St", "Denver", "CO", 10.0, 90.0]]
FACTORS = [["eGRID Subregion", "eGRID Subregion Name", "CO2 Emission Factor (lb/MWh)", "CH4 (lb/MWh)"],
           ["AKGD", "ASCC Alaska Grid", 899.0, 0.1], ["ERCT", "ERCOT All", 790.0, 0.05]]
FUEL_FACTORS = [["Fuel", "Unit", "kg CO2 per unit", "Heat Content"], ["Natural Gas", "mmBtu", 53.06, 1.0],
                ["Diesel", "gallon", 10.21, 0.138]]


@pytest.mark.parametrize("table", [BILLS, GHG, GHG_WITH_ADDRESS, FACTORS, FUEL_FACTORS],
                         ids=["bills", "ghg", "ghg-with-address", "egrid-factors", "fuel-factors"])
def test_never_reads_a_bill_ghg_or_factor_table_as_a_facility_list(table):
    for result in (read_facility_list(_csv(table), "x.csv"), read_facility_list(_xlsx({"T": table}), "x.xlsx")):
        assert result.rows == [] and not result.found
        assert result.refusal == "not_a_facility_list"


def test_a_list_of_things_that_are_not_facilities_is_refused():
    rows = [["Name", "Department", "Phone"], ["Jo", "Ops", "555"], ["Sam", "Fin", "556"]]
    assert read_facility_list(_csv(rows), "x.csv").refusal == "not_a_facility_list"


def test_a_single_data_row_is_not_clear_enough():
    assert read_facility_list(_csv([HEADER, ROWS[0]]), "x.csv").rows == []


def test_two_tabs_that_could_be_the_list_return_nothing_and_flag_it():
    data = _xlsx({"Sites 2024": [HEADER, *ROWS], "Sites 2025": [HEADER, *ROWS[:2]]})
    result = read_facility_list(data, "w.xlsx")
    assert result.rows == [] and result.refusal == "two_candidate_tables"
    assert "two_candidate_tables" in _codes(result)
    assert {c[0] for c in result.candidates} == {"Sites 2024", "Sites 2025"}
    # naming the tab resolves it
    assert read_facility_list(data, "w.xlsx", sheet="Sites 2025").found


def test_two_tables_on_one_tab_return_nothing_and_flag_it():
    rows = [*[HEADER, *ROWS], [None], ["Facility Name", "Address", "City", "State"], ["Old Mill", "1 Mill Rd", "Reno", "NV"],
            ["Old Dock", "2 Dock Rd", "Reno", "NV"]]
    result = read_facility_list(_csv(rows), "x.csv")
    assert result.rows == [] and result.refusal == "two_candidate_tables"


def test_a_bill_tab_next_to_a_facility_tab_does_not_make_two_candidates():
    data = _xlsx({"Bills": BILLS, "GHG": GHG, "Sites": [HEADER, *ROWS]})
    assert read_facility_list(data, "w.xlsx").sheet == "Sites"


def test_unreadable_and_unsupported_files_return_nothing_without_raising():
    assert read_facility_list(b"not a zip", "x.xlsx").refusal == "unreadable_file"
    assert read_facility_list(b"%PDF-1.4", "x.pdf").refusal == "unreadable_file"
    assert read_facility_list(b"", "x.csv").rows == []


# --- review of #598: tables that are not facility lists -------------------------------------------------------
def _refused(table):
    for result in (read_facility_list(_csv(table), "x.csv"), read_facility_list(_xlsx({"T": table}), "x.xlsx")):
        assert result.rows == [] and not result.found, table[0]
        assert result.refusal == "not_a_facility_list"


LOOKALIKES = {
    "contacts": [["Name", "Address", "City", "State", "ZIP", "Phone"],
                 ["Jane Smith", "1 Main St", "Austin", "TX", "78701", "555-1"], ["Bob Jones", "2 Main St", "Denver", "CO", "80202", "555-2"]],
    "suppliers": [["Facility", "Address", "City", "State", "Payment Terms"],
                  ["Acme Supply", "1 Main St", "Austin", "TX", "Net 30"], ["Bolt Supply", "2 Main St", "Denver", "CO", "Net 45"]],
    "customers": [["Customer", "Site Name", "Site Address"], ["Acme", "Acme East", "1 Main St"], ["Bolt", "Bolt West", "2 Main St"]],
    "assets": [["Asset", "Site", "City"], ["Chiller 1", "Austin Plant", "Austin"], ["Chiller 2", "Denver Office", "Denver"]],
    "assets-name": [["Name", "Address", "City", "State"], ["Chiller 1", "1 Main St", "Austin", "TX"], ["Chiller 2", "2 Main St", "Denver", "CO"]],
    "vehicles": [["Vehicle", "Yard", "City", "VIN"], ["Truck 1", "Austin Yard", "Austin", "1HG"], ["Truck 2", "Denver Yard", "Denver", "1HH"]],
    "org": [["Name", "Title", "Location", "City", "State"], ["Jane Smith", "CFO", "Austin Plant", "Austin", "TX"],
            ["Bob Jones", "COO", "Denver Office", "Denver", "CO"]],
    "tonnes": [["Facility", "Method", "Tonnes", "State"], ["Austin Plant", "Location", 120.5, "TX"], ["Denver Office", "Market", 80.0, "CO"]],
    "bill-period": [["Site", "Service Address", "Account Number", "Meter Number", "Period Start", "Period End"],
                    ["Austin Plant", "100 Congress Ave", "A-1", "M1", "2025-01-01", "2025-01-31"],
                    ["Denver Office", "200 Larimer St", "A-2", "M2", "2025-01-01", "2025-01-31"]],
    "bill-kwh": [["Facility", "Service Address", "Account Number", "kWh"], ["Austin Plant", "100 Congress Ave", "A-1", 900],
                 ["Denver Office", "200 Larimer St", "A-2", 800]],
    "bare-name": [["Name", "Address", "City", "State", "ZIP"], ["Austin Plant", "1 A St", "Austin", "TX", "78701"],
                  ["Denver Office", "2 B St", "Denver", "CO", "80202"]],
    "bare-location": [["Location", "Address", "City", "State"], ["Austin Plant", "1 A St", "Austin", "TX"],
                      ["Denver Office", "2 B St", "Denver", "CO"]],
    "people-as-facilities": [["Facility Name", "Address", "City", "State"], ["Jane Smith", "1 Main St", "Austin", "TX"],
                             ["Bob Jones", "2 Main St", "Denver", "CO"], ["Mary Brown", "3 Main St", "Reno", "NV"]],
    "site-codes-only": [["Site", "Address", "City", "State"], ["ST-001", "1 A St", "Austin", "TX"], ["ST-002", "2 B St", "Denver", "CO"]],
}


@pytest.mark.parametrize("name", list(LOOKALIKES))
def test_refuses_lookalikes(name):
    _refused(LOOKALIKES[name])


def test_site_name_wins_over_site_codes_and_the_code_is_kept():
    rows = [["Site", "Site Name", "Address", "City", "State"], ["ST-001", "Austin Plant", "1 A St", "Austin", "TX"],
            ["ST-002", "Denver Office", "2 B St", "Denver", "CO"]]
    result = read_facility_list(_csv(rows), "x.csv")
    assert [r.name for r in result.rows] == ["Austin Plant", "Denver Office"]
    assert [r.site_id for r in result.rows] == ["ST-001", "ST-002"]


def test_facility_name_is_preferred_over_location():
    rows = [["Location", "Facility Name", "Address", "City", "State"], ["Building 4", "Austin Plant", "1 A St", "Austin", "TX"],
            ["Building 7", "Denver Office", "2 B St", "Denver", "CO"]]
    assert [r.name for r in read_facility_list(_csv(rows), "x.csv").rows] == ["Austin Plant", "Denver Office"]


def test_second_table_below_the_list_is_not_read_and_is_reported():
    rows = [HEADER, *ROWS, [None] * 6, ["Divested sites (out of scope)"], ["Old Mill", "1 Mill Rd", "Reno", "NV", "89501", "100%"],
            [None] * 6, ["Region", "Count"], ["West", 3], ["East", 4]]
    result = read_facility_list(_csv(rows), "x.csv")
    assert [r.name for r in result.rows] == ["Austin Plant", "Denver Office", "Boston Lab"]
    assert "rows_below_table_not_read" in _codes(result)


def test_a_repeated_header_row_ends_the_table():
    rows = [HEADER, *ROWS, HEADER, ["Old Mill", "1 Mill Rd", "Reno", "NV", "89501", "100%"]]
    result = read_facility_list(_csv(rows), "x.csv")
    assert len(result.rows) == 3 and "rows_below_table_not_read" in _codes(result)


# --- review of #598: how values are read -----------------------------------------------------------------------
def test_ownership_header_that_names_a_jv_partner_stores_nothing():
    rows = [["Facility Name", "Address", "City", "Ownership % (JV partner)", "JV %"], ["Austin Plant", "100 Congress Ave", "Austin", "70%", "30%"],
            ["Denver Office", "200 Larimer St", "Denver", "60%", "40%"]]
    result = read_facility_list(_csv(rows), "x.csv")
    assert [r.ownership_pct for r in result.rows] == [None, None]
    assert [r.financial_control_pct for r in result.rows] == [30.0, 40.0]  # "JV %" alone is the JV field
    assert [p.code for p in result.problems].count("pct_header_ambiguous") == 1
    assert result.problems[-1].cell == "D1" or any(p.cell == "D1" for p in result.problems)


def test_mixed_percent_column_is_not_guessed():
    rows = _pct_rows([0.6, "60%", 70, 0.25, 80])
    result = read_facility_list(_csv(rows), "x.csv")
    assert [r.ownership_pct for r in result.rows] == [None, 60, 70, None, 80]
    assert [p.code for p in result.problems].count("pct_mixed_scale") == 2
    assert [r.ownership_pct for r in read_facility_list(_csv(_pct_rows([0.6, 0.5, "60%", 0.4, 0.3])), "x.csv").rows][2] == 60


def test_tonnes_and_location_market_based_columns_refuse_the_table():
    for extra in ("Location-based (t)", "Market-based (t)", "Scope 2 (kg)", "CO2 (mt)", "Intensity tonnes"):
        rows = [["Facility Name", "Address", "City", extra], ["Austin Plant", "1 A St", "Austin", 12.5], ["Denver Office", "2 B St", "Denver", 9.0]]
        _refused(rows)


def test_site_contact_and_cost_center_do_not_refuse_the_list():
    rows = [["Facility Name", "Address", "City", "Site Contact", "Cost Center"], ["Austin Plant", "100 Congress Ave", "Austin", "Jo", "CC1"],
            ["Denver Office", "200 Larimer St", "Denver", "Sam", "CC2"]]
    assert read_facility_list(_csv(rows), "x.csv").found


def test_a_name_that_starts_with_total_is_kept_when_it_is_a_place():
    rows = [HEADER, ROWS[0], ["Total Wine Store", "5 Wine Way", "Reno", "NV", "89501", "100%"], ["Total Owned Sites", None, None, None, None, None],
            ["Regional Total", None, None, None, None, None]]
    assert [r.name for r in read_facility_list(_csv(rows), "x.csv").rows] == ["Austin Plant", "Total Wine Store"]


def test_a_stray_cell_far_down_is_not_a_row_cap():
    wb = Workbook()
    ws = wb.active
    for row in [HEADER, *ROWS]:
        ws.append(row)
    ws["K30000"] = "stray"
    buf = io.BytesIO()
    wb.save(buf)
    result = read_facility_list(buf.getvalue(), "w.xlsx")
    assert result.found and "row_cap_reached" not in _codes(result)


def test_too_many_merged_ranges_stop_the_merge_reading_with_a_problem(monkeypatch):
    from backend.app.services import facility_list_reader as flr

    monkeypatch.setattr(flr, "MAX_MERGE_RANGES", 5)
    merges = [f"K{i}:L{i}" for i in range(1, 30)]
    result = read_facility_list(_xlsx({"S": [HEADER, *ROWS]}, merges={"S": merges}), "w.xlsx")
    assert result.found and "merge_cap_reached" in _codes(result)


def test_account_numbers_are_split_only_on_semicolon_pipe_and_line_break():
    rows = [["Facility Name", "Address", "City", "Account Number", "Meter Number"],
            ["Austin Plant", "1 A St", "Austin", "12-345/6,7", "M-1"],
            ["Denver Office", "2 B St", "Denver", "A1;A2|A3\nA4", "M-2"]]
    result = read_facility_list(_xlsx({"S": rows}), "w.xlsx")
    assert result.rows[0].account_numbers == ("12-345/6,7",)
    assert result.rows[1].account_numbers == ("A1", "A2", "A3", "A4")


def test_merged_name_over_rows_is_carried_down_with_every_account():
    rows = [["Facility Name", "Address", "City", "Account Number"], ["Austin Plant", "1 A St", "Austin", "A-1"], [None, None, None, "A-2"],
            ["Denver Office", "2 B St", "Denver", "D-1"]]
    result = read_facility_list(_xlsx({"S": rows}, merges={"S": ["A2:A3"]}), "w.xlsx")
    assert [r.name for r in result.rows] == ["Austin Plant", "Denver Office"]
    assert result.rows[0].account_numbers == ("A-1", "A-2") and "duplicate_name" not in _codes(result)


def test_excluded_column_is_the_inverse_of_in_scope():
    rows = [["Facility Name", "Address", "City", "Out of Scope"], ["Austin Plant", "1 A St", "Austin", "No"],
            ["Denver Office", "2 B St", "Denver", "Yes"]]
    assert [r.in_scope for r in read_facility_list(_csv(rows), "x.csv").rows] == [True, False]


def test_error_cells_are_empty_and_an_error_row_is_dropped_with_a_problem():
    rows = [["Facility Name", "Address", "City", "State"], ["Austin Plant", "#REF!", "Austin", "TX"], ["#N/A", "#VALUE!", "#REF!", "#N/A"],
            ["Denver Office", "2 B St", "Denver", "CO"], ["Reno Depot", "3 C St", "Reno", "NV"]]
    for result in (read_facility_list(_csv(rows), "x.csv"), read_facility_list(_xlsx({"S": rows}), "w.xlsx")):
        assert [r.name for r in result.rows] == ["Austin Plant", "Denver Office", "Reno Depot"]
        assert result.rows[0].address is None and "missing_address" in _codes(result)
        assert "error_row_dropped" in _codes(result)


@pytest.mark.parametrize("zip_,ok", [("78701", True), ("787011234", True), ("78701-1234", True), ("7870", True), ("787", False),
                                     ("78701-12", False), ("ABCDE", False), ("78701 TX", False)])
def test_zip_must_be_5_9_or_5_4(zip_, ok):
    rows = [HEADER, ["Austin Plant", "1 A St", "Austin", "TX", zip_, "100%"], ROWS[0]]
    result = read_facility_list(_csv(rows), "x.csv")
    assert ("zip_invalid" not in _codes(result)) is ok


def test_hidden_rows_are_skipped_with_a_problem():
    wb = Workbook()
    ws = wb.active
    for row in [HEADER, *ROWS]:
        ws.append(row)
    ws.row_dimensions[3].hidden = True
    buf = io.BytesIO()
    wb.save(buf)
    result = read_facility_list(buf.getvalue(), "w.xlsx")
    assert [r.name for r in result.rows] == ["Austin Plant", "Boston Lab"]
    assert "hidden_row_skipped" in _codes(result)


def test_missing_tab_and_corrupt_files():
    data = _xlsx({"Sites": [HEADER, *ROWS]})
    assert read_facility_list(data, "w.xlsx", sheet="Nope").refusal == "tab_not_found"
    assert read_facility_list(data[:200], "w.xlsx").refusal == "unreadable_file"


def test_row_cap_is_reported_not_silent(monkeypatch):
    from backend.app.services import facility_list_reader as flr

    monkeypatch.setattr(flr, "MAX_ROWS", 10)
    rows = [HEADER] + [[f"Site {chr(65 + i)}", f"{i} Main St", "Austin", "TX", "78701", "100%"] for i in range(20)]
    result = read_facility_list(_csv(rows), "x.csv")
    assert len(result.rows) == 9 and "row_cap_reached" in _codes(result)


def test_a_20000_row_csv_reads_in_under_two_seconds():
    import time

    rows = [HEADER] + [[f"Site {i}", f"{i} Main Street", "Austin", "TX", "78701", "100%"] for i in range(19990)]
    data = _csv(rows)
    start = time.perf_counter()
    result = read_facility_list(data, "big.csv")
    assert time.perf_counter() - start < 2.0
    assert len(result.rows) == 19990
