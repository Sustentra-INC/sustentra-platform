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
    ["Boston Lab", "300 Beacon St", "Boston", "MA", "02116", "0.5"],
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


def test_percent_formats_60_60pct_and_fraction_all_give_60():
    rows = [HEADER,
            ["A Site", "1 A St", "Austin", "TX", "78701", 60],
            ["B Site", "2 B St", "Austin", "TX", "78702", "60%"],
            ["C Site", "3 C St", "Austin", "TX", "78703", 0.6],
            ["D Site", "4 D St", "Austin", "TX", "78704", "0.6"],
            ["E Site", "5 E St", "Austin", "TX", "78705", 0.6]]
    data = _xlsx({"Sites": rows}, formats={"Sites": {"F6": "0%"}})
    result = read_facility_list(data, "w.xlsx")
    assert [r.ownership_pct for r in result.rows] == [60.0] * 5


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
        ["Denver Office", "200 Larimer St", "Denver, CO 80202", 5551212, "M9", "RMPA", 0.6, "40%", "No"],
    ]
    result = read_facility_list(_xlsx({"Sheet1": rows}), "w.xlsx")
    assert result.found and result.header_row == 4
    a, d = result.rows
    assert (a.city, a.state, a.zip) == ("Austin", "TX", "78701")
    assert a.account_numbers == ("A-1", "A-2") and a.meter_numbers == ("M1", "M2")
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


def test_totals_blanks_and_notes_are_skipped():
    rows = [HEADER, ROWS[0], [None] * 6, ROWS[1], ROWS[2],
            ["Total", None, None, None, None, None],
            ["Grand Total", None, None, None, None, "100%"],
            ["Note: ownership as of 31 December"], ["* sites under 5 employees are excluded"]]
    result = read_facility_list(_csv(rows), "x.csv")
    assert [r.name for r in result.rows] == ["Austin Plant", "Denver Office", "Boston Lab"]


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
    assert result.confidence < 0.7  # most rows carry a problem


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
