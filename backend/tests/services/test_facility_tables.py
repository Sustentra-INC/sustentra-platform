"""PRO-121: only a sheet that is understood whole can leave a facility out or be recognised as the company's facility list.
Everything else keeps every facility in the list and the file typed as it was."""

from __future__ import annotations

import random
from datetime import date
from typing import Any

import pytest

from backend.app.services import facility_list
from backend.app.services import facility_tables as ft
from backend.app.services.company_column.grid import Grid

Rows = list[list[str]]
OURS = ft.inventory_of("Quillfern Packaging, Inc.", date(2025, 1, 1), date(2025, 12, 31))
KENT, RENO = "Kent Cannery", "Reno Depot"
H, K, R = ["Site", "Address"], [KENT, "12 Dock Rd"], [RENO, "9 Port Way"]


def grid(sheets: dict[str, Rows]) -> Grid:
    out = Grid()
    for sheet, rows in sheets.items():
        for r, row in enumerate(rows, start=1):
            for c, text in enumerate(row, start=1):
                if text:
                    out.add(sheet, r, c, text)
    return out


def read(sheets: dict[str, Rows], file_name: str = "Inventory.xlsx") -> dict[str, Any]:
    return facility_list.suggest([], ft.from_grid(grid(sheets), "doc-1", file_name, OURS), [])


def names(found: dict[str, Any]) -> tuple[list[str], list[str]]:
    return [f["name"] for f in found["facilities"]], [e["name"] for e in found["excluded"]]


def recognised(sheets: dict[str, Rows], file_name: str = "Book1.xlsx") -> bool:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ft, "grid_of", lambda _: grid(sheets))
        return ft.reads_as_list({}, file_name)


# --- recognition: evidence is never taken for the facility list -------------------------------------------------------
@pytest.mark.parametrize("header", [
    ["Site", "Account number", "GJ"], ["Site", "Meter number", "m3"], ["Site", "Address", "Delivered", "Product"],
    ["Site", "Account number"], ["Site", "Meter number"], ["Site", "Account number", "Meter number"],
    ["Site", "Address", "Billed"], ["Site", "Address", "Vehicle", "Status"], ["Site", "Address", "Year"],
    ["Site", "Address", "Visit date"], ["Site", "Address", "Boiler"], ["Site", "Address", "Scopes"],
    ["Site", "Address", "Building"], ["Site", "Address", "Contact"], ["Site", "Address", "Contact", "Phone"],
    ["Customer", "Address"], ["Supplier", "Address", "Status"], ["Site", "Haulier", "Address"], ["Truck", "Site", "Status"],
    ["Site", "Tank", "Status"], ["Site", "HVAC unit", "Status"], ["Site", "Certificate", "Status"],
    ["Site", "Leak ID", "Location", "Status"], ["Site", "Address", "GJ"], ["Site", "Address", "Account number", "Amount"],
    ["Site", "Address", "Account number", "Period"], ["Site", "Address", "Unit"], ["Site", "Address", "Q1"], ["Site", "Grid region"],
    ["Site", "Ownership %"], ["Site"], ["Site", "Facility name", "Address"],
])
def test_a_table_with_any_other_column_is_not_recognised(header: list[str]) -> None:
    rows = [header, ["Dover", *["Active"] * (len(header) - 1)], ["Salem", *["Active"] * (len(header) - 1)]]
    for name in ("Sites", "Sheet1", "Facility list"):
        assert recognised({name: rows}) is False


@pytest.mark.parametrize("subject", ["Contacts", "Customers", "Suppliers", "Hauliers", "Trucks", "Tanks", "HVAC", "Certificates",
                                     "Leaks", "Site visits", "Gas bills", "Water", "Vehicles", "Meter readings"])
def test_a_register_of_something_else_with_only_known_columns_is_not_recognised(subject: str) -> None:
    rows = [[*H, "Status"], [*K, "Active"], [*R, "Closed"]]
    assert recognised({subject: rows}) is False
    assert recognised({"Sheet1": rows}, f"{subject}_2025.xlsx") is False and recognised({"": rows}, f"{subject}.csv") is False
    assert recognised({"Sheet1": [[subject], *rows]}) is False


@pytest.mark.parametrize("rows", [
    [[*H, "Status"], [*K, "Visited"], [*R, "Scheduled"]],  # a status about something else
    [H, K, K], [H, K, [], ["Month", "Usage"], ["Jan", "10"]], [H, K, [], ["Fuel", "Factor"], ["Gas", "53"]],
    [H, K, [], R], [H, K, ["", "9 Port Way"]], [H, K, ["Total", "2"]], [H, K, ["Reno Depot"]], [H, [*K, "9"]],
    [H, K, [], ["Sites with a meter are billed monthly"]], [H], [H, [*K, "", "M-1"]],
])
def test_a_sheet_with_a_row_or_line_that_is_not_understood_is_not_recognised(rows: Rows) -> None:
    assert recognised({"Sites": rows}) is False


@pytest.mark.parametrize("rows", [
    [H, K, R], [["Facility name", "City", "State", "ZIP"], ["Dover", "Dover", "DE", "19901"]],
    [["Facility", "Status"], ["Dover", "In scope"], ["Salem", "Sold 2024"]],
    [["Facility or site name", "Street address", "City", "State", "ZIP", "Country", "Region", "eGRID subregion", "Account #",
      "Meter No.", "Ownership %", "Owned/Leased", "Status", "Size (sq ft)", "Business unit", "Comments"],
     ["Dover", *"abcdefghi", "50%", "Owned", "Active", "9", "Foods", "Anything the company wrote"]],
    [["Quillfern Packaging, Inc. Facility List 2025"], [], H, K, R, [], ["Prepared by J. Smith"], ["As of December 31, 2025"]],
])
def test_a_facility_list_is_recognised(rows: Rows) -> None:
    assert recognised({"Sheet1": rows}) and recognised({"": rows}, "export.csv")
    assert recognised({"Read me": [["Prepared by the EHS team"]], "Sites": rows, "Excluded sites": [H, ["Troy", "x"]]})
    assert recognised({"Sites": rows, "Gas": [["Site", "Therms"], ["Dover", "9"]]}) is False


@pytest.mark.parametrize("header", [["Account number"], ["Meter number"], ["Account number", "Meter number", "City"],
                                    ["Meter number", "Comments"]])
def test_numbers_without_an_address_or_a_status_are_not_a_facility_list(header: list[str]) -> None:
    rows = [["Site", *header], ["Dover", *["4417-1"] * len(header)]]
    assert recognised({"Sites": rows}, "Facility list.xlsx") is False
    assert recognised({"Sites": [[*rows[0], "Address"], [*rows[1], "1 Mill Rd"]]}, "Facility list.xlsx")


def test_the_file_name_is_checked_whatever_the_sheet_is_called() -> None:
    for name in ("Site visit plan.xlsx", "Gas usage.xlsx", "Meter readings.xlsx"):
        for sheet in ("Sites", "Sheet1", ""):
            assert recognised({sheet: [H, K, R]}, name) is False and recognised({sheet: [H, K, R]}, "Our places.xlsx")


@pytest.mark.parametrize("note", ["1,200 kWh", "Used 310 therms in January", "42.5", "18 gal diesel", "9 short tons", "3 tCO2e and 2 MWh"])
def test_a_list_with_its_usage_in_a_notes_column_is_not_recognised(note: str) -> None:
    rows = [[*H, "Notes"], [*K, note], [*R, ""]]
    assert recognised({"Sites": rows}) is False and names(read({"Sites": rows})) == ([KENT, RENO], [])
    assert recognised({"Sites": [[*H, "Notes"], [*K, "Opened in 2019, 2 floors"]]})


@pytest.mark.parametrize("bill", [[["Gas bill"], ["Kent Cannery"]], [["Therms"], ["1200"]], [["Account 4417-2290"]], [["Total due $120.50"]]])
def test_a_workbook_with_a_bill_in_one_column_is_not_recognised(bill: Rows) -> None:
    assert recognised({"Sites": [H, K, R], "Sheet2": bill}) is False


def test_a_status_that_says_two_things_is_not_understood() -> None:
    for header, value in (("In scope?", "Yes - sold"), ("Included?", "Yes (closed)"), ("Excluded?", "No - divested")):
        rows = [[*H, header], [*K, value], [*R, "No" if header != "Excluded?" else "Yes"]]
        assert names(read({"Sites": rows})) == ([KENT, RENO], []) and recognised({"Sites": rows}) is False


# --- exclusions: a sheet that is not understood leaves nobody out ------------------------------------------------------
def test_a_name_merged_over_two_rows_leaves_nobody_out() -> None:
    head = [*H, "Meter number", "Status"]
    rows = [head, [*K, "M-1", "Excluded"], ["", "", "M-2", "Included"], [*R, "M-3", "Excluded"]]
    assert names(read({"Sites": rows})) == ([KENT, RENO], [])
    filled = [head, [*K, "M-1", "Excluded"], [*K, "M-2", "Included"], [*R, "M-3", "Excluded"]]
    assert names(read({"Sites": filled})) == ([KENT, RENO], [])


@pytest.mark.parametrize("title", ["Operating facilities", "Facility list", "Remaining sites", "Active facilities", None])
@pytest.mark.parametrize("blank", [True, False])
def test_a_sheet_of_excluded_sites_covers_its_first_table_only(title: str | None, blank: bool) -> None:
    rows = [H, R, *([[]] if blank else []), *([[title]] if title else []), H, K]
    listed = [title, KENT] if title and not blank else [KENT]  # a line inside a table may be a facility's name: it is shown
    assert names(read({"Excluded sites": rows})) == (listed, [RENO])
    assert names(read({"Excluded sites": [*([[title]] if title else []), H, K]})) == (([KENT], []) if title else ([], [KENT]))


def test_rows_after_a_blank_or_an_unknown_title_on_a_sheet_of_excluded_sites_leave_nobody_out() -> None:
    for more in ([[], K], [[], ["Shown for reference"], H, K]):
        assert names(read({"Excluded sites": [H, R, *more]}))[1] == []


@pytest.mark.parametrize(("header", "value"), [
    ("Comments", "Scope 3 only"), ("Notes", "Gas only; electricity is included"), ("Reason", "Not selected for a visit"),
    ("Reason", "Sold, but operated by us"), ("Year", "2023"), ("Visit date", "2025-03-01"), ("Vehicle", "TRK-1"), ("Boiler", "B-1"),
    ("Scopes", "3"), ("Building", "North"), ("Fuel", "Gas"), ("Site manager", "J. Smith"),
])
def test_a_status_beside_something_that_changes_its_meaning_keeps_the_facility(header: str, value: str) -> None:
    rows = [[*H, "Status", header], [*K, "Included", ""], [*R, "Excluded", value]]
    for name in ("Sites", "Sheet1"):
        assert names(read({name: rows})) == ([KENT, RENO], [])
    assert names(read({"Excluded sites": [[*H, header], [*R, value]]})) == ([RENO], [])


@pytest.mark.parametrize("line", [
    "Status refers to the 2025 site visit", "Status refers to Scope 1 only", "Excluded = no visit this year", "Legend: E = excluded",
    "Excluded sites are counted under Kent", "Status: excluded sites were not visited", "* gas only", "Note: Reno is counted in full",
])
def test_a_legend_or_footnote_turns_the_statuses_off_and_is_not_a_facility(line: str) -> None:
    table = [[*H, "Status"], [*K, "Included"], [*R, "Excluded"]]
    for rows in ([*table, [line]], [*table, [], [line]], [[line], *table], [[line], [], *table]):
        assert names(read({"Sites": rows})) == ([KENT, RENO], []), rows
    assert names(read({"Sites": table, "Key": [[line]]}))[1] == []
    for gap in ([], [[]]):  # rows of the table all the same: listed, never dropped
        two = [*table, *gap, ["Status", "Refers to the site visit"], ["E", "Excluded from the site visit"]]
        assert names(read({"Sites": two})) == ([KENT, RENO, "Status", "E"], [])


@pytest.mark.parametrize("name", ["Site visits 2025", "Site visit plan 2025", "Leaks", "Facility list 2023", "Facility list FY23"])
@pytest.mark.parametrize("sheet", ["", "Sheet1", "Sites", "Facility list"])
def test_a_file_named_after_something_else_or_another_year_leaves_nobody_out(name: str, sheet: str) -> None:
    rows = [[*H, "Status"], [*K, "Active"], [*R, "Excluded"]]
    assert names(read({sheet: rows}, f"{name}.xlsx")) == ([KENT, RENO], [])
    for ours in ("Facility list 2025.xlsx", "Facility list FY25.xlsx", "Quillfern_sites.csv"):
        assert names(read({sheet: rows}, ours)) == ([KENT], [RENO])


@pytest.mark.parametrize(("cover", "stops"), [
    ([["2025 site visits only"]], True), ([["Purpose", "2025 site visits only"]], True), ([["Facilities we plan to visit"]], True),
    ([["Quillfern Packaging, Inc."], ["Only the sites with a meter"]], True), ([["Scope", "Scope 3"]], True),
    ([["Quillfern Packaging, Inc."], ["GHG inventory 2025"], ["Prepared by", "J. Smith"], ["Reporting year", "2025"]], False),
])
@pytest.mark.parametrize("sheet", ["Cover", "Notes", "Sheet2"])
def test_a_cover_or_notes_sheet_that_limits_the_file_leaves_nobody_out(sheet: str, cover: Rows, stops: bool) -> None:
    table = [[*H, "Status"], [*K, "Active"], [*R, "Excluded"]]
    gas = [["Natural gas 2025"], ["Site", "Month", "Therms"], [KENT, "Jan", "9"]]
    assert names(read({sheet: cover, "Sites": table, "Gas": gas})) == (([KENT, RENO], []) if stops else ([KENT], [RENO]))
    assert names(read({"Sites": table, "Gas": [["Site visits only"], *gas]}))[1] == []


def test_the_companys_reason_is_kept_as_written() -> None:
    rows = [[*H, "Status", "Reason"], [*K, "Out of scope (Leased out)", ""], [*R, "Excluded", "Sold in June 2024."],
            ["Troy", "x", "Excluded", ""], ["Dover", "y", "Included", ""]]
    found = read({"Sites": rows})
    assert facility_list.excluded_text(found["excluded"]) == "Kent Cannery (Leased out); Reno Depot (Sold in June 2024); Troy"


@pytest.mark.parametrize("title", ["Quillfern Packaging, Inc. Facility List 2025", "Facility list 2025", "Quillfern Packaging facility list FY2025"])
def test_the_quillfern_list_gives_three_facilities_and_one_exclusion(title: str) -> None:
    head = ["Facility name", "Address", "Account number", "Meter number", "Status"]
    rows = [[n, f"{i} Mill Rd", f"4417-{i}", f"M-{i}", s] for i, (n, s) in enumerate(
        [("Dover Plant", "In scope"), ("Salem Plant", "In scope"), ("Utica Depot", "In scope"), ("Troy Office", "Out of scope")])]
    for sheets in ({"Sheet1": [[title], head, *rows]}, {"Sites": [[title], [], head, *rows]}):
        assert names(read(sheets)) == (["Dover Plant", "Salem Plant", "Utica Depot"], ["Troy Office"]) and recognised(sheets)
    for other in ("Quillfern Packaging, Inc. Facility List 2023", "Quillfern Packaging site visits 2025", "Troy Foods facility list"):
        assert read({"Sheet1": [[other], head, *rows]})["excluded"] == []


def test_a_facility_named_like_a_word_of_a_legend_is_still_one() -> None:
    rows = [H, ["Key West Distribution Center", "1 A St"], ["Boundary Road Depot", "2 B St"], ["1", "3 C St"], ["Scope Labs", "4 D St"]]
    assert names(read({"Sites": rows}))[0] == ["Key West Distribution Center", "Boundary Road Depot", "1", "Scope Labs"]


# --- nothing disappears unseen -----------------------------------------------------------------------------------------
NAMES = [KENT, "Distribution facility", "Office building", "Operating facilities", "A", "E", "1", "Building", "Site 4", "Status", "Notes",
         "Scope", "Key", "Legend", "Region", "Total Building Supply", "Total Wine", "Average Joe Gym", "End of the Road Depot",
         "Boise ID", "Sites", "Warehouse", "*Reno", "Included", "Reno site (excluded)"]
UNNAMED = ["", "N/A", "Confidential", "TBD", "Total facilities", "West subtotal", "Average", "Excluded sites"]
VALUES = {"Address": ["", "12 Dock Rd", "Boise"], "City": ["", "Boise", "Reading"], "State": ["", "ID", "NO"],
          "Type": ["", "Building", "Site", "Facility", "Vehicle", "Region"], "Business unit": ["", "Fuel", "Supplier", "Vendor", "Energy"],
          "Status": ["", "Included", "Excluded", "Active", "In scope", "Visited"], "Account number": ["", "4417-1", "none"]}


@pytest.mark.parametrize("columns", [[], ["Status"], ["Address"], ["City"], ["Type"], ["Address", "Status"], ["Status", "Business unit"],
                                     ["City", "State", "Type"], ["Address", "Account number", "Status"], ["Type", "Business unit"]])
@pytest.mark.parametrize("sheet", ["Sites", "Facility list", "Excluded sites"])
def test_every_row_of_a_facility_table_is_a_facility_or_counted(columns: list[str], sheet: str) -> None:
    """rows = facilities + excluded + unread + plain totals and notes, for every name beside every other value."""

    pick = random.Random(f"{columns}{sheet}")
    for _ in range(150):
        rows: Rows = []
        # "Region | Building" is a row of column names: a header. Beside any other value such a name is a facility's.
        usable = [n for n in NAMES if not ({"Type", "Business unit"} & set(columns) and ft._is_column_name(n.casefold()))]
        named = pick.sample(usable, pick.randint(1, 8))
        for name in [*named, *pick.sample(UNNAMED, 2)]:
            rows.append([name, *(pick.choice(VALUES[c]) for c in columns)])
        rows = [r for r in rows if any(r)]
        expected = len(rows)
        rows += pick.sample([["Total"], ["Subtotal"], ["Note: estimated"], ["As of December 2025"]], 2)
        pick.shuffle(rows)
        at = pick.randint(0, len(rows))
        for lines in (rows, [*rows[:at], [], *rows[at:]]):
            found = read({sheet: [["Site", *columns], *lines]})
            seen = len(found["facilities"]) + len(found["excluded"]) + found["unread"]
            assert seen == expected, lines


@pytest.mark.parametrize("rows", [
    [["Site"], ["Distribution facility"], ["Office building"]], [["Site", "Status"], ["A", "Included"]],
    [["Site", "City"], ["Total Building Supply", "Boise"]], [["Site", "City"], ["", "Boise"]], [["Site", "City"], ["Confidential", "Boise"]],
    [["Site", "Type"], ["Reno Depot", "Building"]], [["Site", "Type", "Unit"], ["Reno Depot", "Vehicle", "Vendor"]],
    [["Site", "City", "State"], ["Boise ID", "Boise", "ID"]], [H, ["Building", "1 A St"]], [["Site", "City"], ["", "Total Wine"]],
])
def test_a_row_that_looks_like_something_else_is_still_seen(rows: Rows) -> None:
    found = read({"Sites": rows})
    assert len(found["facilities"]) + found["unread"] == len(rows) - 1
