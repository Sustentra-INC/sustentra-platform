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
    assert names(read({"Excluded sites": rows})) == ([KENT], [RENO])
    assert names(read({"Excluded sites": [*([[title]] if title else []), H, K]})) == (([KENT], []) if title else ([], [KENT]))


def test_rows_after_a_blank_or_an_unknown_title_on_a_sheet_of_excluded_sites_leave_nobody_out() -> None:
    for more in ([[], K], [[], ["Shown for reference"], H, K]):
        assert names(read({"Excluded sites": [H, R, *more]}))[1] == []


@pytest.mark.parametrize(("header", "value"), [
    ("Comments", "Scope 3 only"), ("Notes", "Gas only; electricity is included"), ("Reason", "Not selected for a visit"),
    ("Reason", "Sold, but operated by us"), ("Year", "2023"), ("Visit date", "2025-03-01"), ("Vehicle", "TRK-1"), ("Boiler", "B-1"),
    ("Scopes", "3"), ("Fuel", "Gas"), ("Site manager", "J. Smith"),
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
    for gap in ([], [[]]):  # rows of the table all the same: never dropped
        two = [*table, *gap, ["Status", "Refers to the site visit"], ["E", "Excluded from the site visit"]]
        assert names(read({"Sites": two})) == ([KENT, RENO], []) and read({"Sites": two})["unread"] == 2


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


# --- nothing disappears unseen: every filled row is in one group --------------------------------------------------------
def groups(sheets: dict[str, Rows], is_list: bool = True) -> dict[tuple[str, int], Any]:
    return ft.read_rows(grid(sheets), "doc-1", "Sites.xlsx", OURS, is_list)


def seen(sheets: dict[str, Rows], is_list: bool = True) -> tuple[list[str], list[str]]:
    """The names listed or excluded, and the text of the rows that could not be read."""

    entries = [e for group in groups(sheets, is_list).values() if not isinstance(group, str) for e in group]
    return [e["name"] for e in entries if "name" in e], [e["text"] for e in entries if e.get("unread")]


PLANTED = [KENT, RENO, "Kent JV", "* Kent plant", "As of Right Mall", "Source: Boise", "Warehouse", "Office building", "Total Wine",
           "Operating Company Depot", "Building", "Region", "Status", "Included", "1042", "Note: Troy", "End of the Road Depot", "Site 4", "Boise ID"]
LINES = [["Note: estimated"], ["As of December 2025"], ["Facility list 2025"], ["Excluded sites"], ["2023 facility list"], ["* leased"],
         ["Prepared by", "J. Smith"], ["Total"], ["Subtotal", "", "3"], ["Total sites: 12"], ["N/A", "1 A St"], ["", "9 Port Way"], [], []]
HEADERS = [["Site", "Address"], ["Site", "Status"], ["Site name"], ["Facility", "Address", "Joint venture %", "Site manager"], ["Plant", "Address"],
           ["Month", "kWh"], ["Address", "Site"], ["Site", "Address", "", "Site", "Address"], ["Site", "Address", "", "Plant"], ["Site", "Building", "Address"],
           ["Fuel", "Site", "Quantity", "Unit"], ["Contact", "Email", "Phone"]]
CELLS = {"Address": ["", "1 A St", "Boise", "2 B Rd"], "Status": ["", "Active", "Excluded", "Joint venture"], "Joint venture %": ["", "50%", "Joint venture"]}


@pytest.mark.parametrize("seed", range(12))
def test_the_groups_add_up_and_no_planted_site_is_lost(seed: int) -> None:
    """Random sheets: headers in the middle, two lists side by side, notes, blanks, totals, several sheets, repeated names. The
    one-cell lines at the top of a sheet with a header are its titles, so a name alone up there is not a planted site."""

    pick = random.Random(seed)
    for _ in range(150):
        sheets: dict[str, Rows] = {}
        planted: list[str] = []
        for sheet in pick.sample(["Sites", "Sheet1", "Excluded sites", "Gas", "Notes"], pick.randint(1, 3)):
            rows: Rows = []
            for header in pick.sample(HEADERS, pick.randint(1, 3)):
                rows += [*pick.sample(LINES, pick.randint(0, 2)), *([header] if rows or pick.random() < 0.9 else [])]
                for _row in range(pick.randint(0, 4)):
                    row = [pick.choice(PLANTED) if h in ("Site", "Site name", "Facility", "Plant", "Building") else pick.choice(CELLS.get(h, [""]))
                           for h in header]
                    if any(sum(map(bool, r)) > 1 or r in HEADERS for r in [*rows, row]):
                        planted += [v for h, v in zip(header, row) if v and h in ("Site", "Site name", "Facility", "Plant", "Building")]
                    rows += [row, *(pick.sample(LINES, 1) if pick.random() < 0.2 else [])]
            sheets[sheet] = rows
        read_as = groups(sheets)
        filled = {(sheet, n) for sheet, rows in sheets.items() for n, row in enumerate(rows, start=1) if any(row)}
        assert set(read_as) == filled, sheets  # each filled row once, and in one of the groups
        for (sheet, n), group in read_as.items():
            if isinstance(group, str):
                cells = [c for c in sheets[sheet][n - 1] if c]
                top = all(sum(map(bool, r)) < 2 and r not in HEADERS for r in sheets[sheet][:n])
                assert group in (ft.HEADER, ft.TOTAL) and (top and group == ft.HEADER) or cells in [[c for c in line if c] for line in [*HEADERS, *LINES]], sheets
        found = facility_list.suggest([], ft.from_grid(grid(sheets), "doc-1", "Sites.xlsx", OURS, True), [])
        kinds = [g if isinstance(g, str) else "unread" if g[0].get("unread") else len(g) for g in read_as.values()]
        rows_of_facilities = sum(k for k in kinds if isinstance(k, int))
        assert len(found["facilities"]) + len(found["excluded"]) + found["repeated"] == rows_of_facilities, sheets
        assert found["unread"] == kinds.count("unread") == sum(f["count"] for f in found["unread_rows"]), sheets
        assert not (found["unread"] and found["excluded"]), sheets
        text = [ft.key_of(t) for t in [*(f["name"] for f in found["facilities"]), *(e["name"] for e in found["excluded"]), *seen(sheets)[1]]]
        assert all(any(ft.key_of(name) in t for t in text) for name in planted), sheets


@pytest.mark.parametrize(("rows", "listed", "unread"), [
    ([H, K, ["Kent JV", "1 A St"]], [KENT, "Kent JV"], []),
    ([[*H, "Type"], [*K, ""], ["Kent JV", "1 A St", "Joint venture"]], [KENT, "Kent JV"], []),
    ([H, ["* Kent plant", "1 A St"], K], ["* Kent plant", KENT], []), ([H, K, ["* Kent plant"]], [KENT], ["* Kent plant"]),
    ([H, K, ["As of Right Mall"], ["Source: Boise"]], [KENT], ["As of Right Mall", "Source: Boise"]),
    ([H, ["As of Right Mall", "1 A St"], ["Source: Boise", "2 B St"]], ["As of Right Mall", "Source: Boise"], []),
    ([[*H, "", *H], [*K, "", *R], ["", "", "", "Troy", "1 A St"]], [KENT, RENO, "Troy"], []),  # side by side
    ([[*H, "", "Plant", "Address"], [*K, "", *R]], [], [", ".join([*K, *R])]), ([[*H, "", "Plant"], [*K, "", RENO]], [], [", ".join([*K, RENO])]),
    ([H, [*K, "", RENO]], [], [", ".join([*K, RENO])]),  # a right-hand list with no header
    ([["Site", "Building", "Address"], [KENT, "", "1 A St"], [KENT, "North", "2 B St"]], [KENT], [f"{KENT}, North, 2 B St"]),
    ([H, K, ["Month", "kWh"], ["January", "100"], R], [KENT], ["Month, kWh", "January, 100", ", ".join(R)]),
    ([H, K, ["Plant", "Address"], R], [KENT], ["Plant, Address", ", ".join(R)]), ([["Plant", "Address"], R], [], ["Plant, Address", ", ".join(R)]),
    ([H, K, ["Site", "Included"], R], [KENT], ["Site, Included", ", ".join(R)]), ([H, K, H, R], [KENT, RENO], []),
    ([["Site name", KENT], ["Address", "1 A St"]], [], [f"Site name, {KENT}", "Address, 1 A St"]),  # a form, not a table
    ([H, K, ["Total", RENO], ["Subtotal", "", "3"]], [KENT], [f"Total, {RENO}"]), ([H, K, ["Total", "3"], ["Subtotal"]], [KENT], []),
    ([["Office building"], H, K], [KENT], []), ([["Operating facilities"], H, K], [KENT], []),
])
def test_the_rows_that_were_lost_are_seen(rows: Rows, listed: list[str], unread: list[str]) -> None:
    assert seen({"Sites": rows}) == (listed, unread)


def test_a_second_sheet_with_a_header_we_do_not_know_is_unread() -> None:
    other = [["Plant", "Address"], R]
    assert seen({"Sites": [H, K], "More": other}) == seen({"Sites": [H, K], "More": other}, is_list=False) == ([KENT], ["Plant, Address", ", ".join(R)])
    cover, gas = [["Quillfern Packaging, Inc."]], [["Month", "Therms"], ["January", "100"]]
    assert seen({"Sites": [H, K], "Cover": cover, "Gas": gas}, is_list=False) == ([KENT], [])  # a full GHG workbook
    assert seen({"Sites": [H, K], "Cover": cover, "Gas": gas}) == ([KENT], ["Quillfern Packaging, Inc.", "Month, Therms", "January, 100"])
    assert seen({"Sheet1": [["Site name"], [KENT], [RENO]]}) == ([KENT, RENO], [])  # typed as the list, whatever its sheet is called


def test_one_name_at_two_addresses_is_two_facilities() -> None:
    def listed(*rows: list[str], existing: Any = (), removed: Any = ()) -> list[dict[str, Any]]:
        found = facility_list.suggest([], ft.from_grid(grid({"Sites": [H, *rows]}), "doc-1", "Sites.xlsx", OURS), [], existing, removed=removed)
        assert found["unread"] == 0 and len(found["facilities"]) + found["repeated"] + len(removed) == len(rows)
        return found["facilities"]

    one, two = ["Warehouse", "1 A Street"], ["Warehouse", "2 B St"]
    both = listed(one, two)
    assert [(f["name"], f["address"]) for f in both] == [("Warehouse", "1 A Street"), ("Warehouse", "2 B St")]
    assert {f["facilityId"]: f["address"] for f in both} == {f["facilityId"]: f["address"] for f in listed(two, one)} and len({f["facilityId"] for f in both}) == 2
    assert len(listed(one, ["warehouse", "1 A St"], [*two], ["Warehouse", "2 b st"])) == 2  # one address, written another way
    # Its id and what the reviewer set stay with the address, from one to two and back.
    mine = [{**both[1], "gridRegion": "NWPP", "name": "North Warehouse"}]
    assert [(f["name"], f.get("gridRegion")) for f in listed(one, two, existing=mine)] == [("Warehouse", None), ("North Warehouse", "NWPP")]
    assert [f["facilityId"] for f in listed(two, existing=both)] == [both[1]["facilityId"]]
    assert [f["address"] for f in listed(one, two, existing=both[:1], removed=[both[1]["listKey"]])] == ["1 A Street"]


def test_one_of_two_facilities_with_a_name_is_never_left_out() -> None:
    rows = [[*H, "Status"], ["Warehouse", "1 A St", "Excluded"], ["Warehouse", "2 B St", "Included"], [*R, "Excluded"]]
    assert names(read({"Sites": rows})) == (["Warehouse", "Warehouse"], [RENO]) and recognised({"Sites": rows})


def test_a_wide_cover_line_that_limits_the_file_turns_the_statuses_off() -> None:
    table = [[*H, "Status"], [*K, "Included"], [*R, "Excluded"]]
    for line in (["Sites chosen for the 2025 visits"], ["Sites chosen", "for the 2025", "visits"], ["a", "b", "c", "Sites chosen for the 2025 visits"]):
        assert names(read({"Cover": [line], "Sites": table})) == ([KENT, RENO], [])


def test_a_line_above_the_first_header_is_a_title_and_an_unknown_one_leaves_nobody_out() -> None:
    table = [[*H, "Status"], [*K, "Included"], [*R, "Excluded"]]
    more = {"Excluded sites": [H, ["Troy", "1 A St"]]}
    for line in ("Prepared by J. Smith", "As of December 2025", "Facility list 2025", "Quillfern Packaging, Inc."):
        assert names(read({"Sites": [[line], [], *table], **more})) == ([KENT], [RENO, "Troy"]), line
    for line in ("US facilities in the 2025 reporting boundary", "Sites chosen for the 2025 visits", "Scope 3 only", "* gas only"):
        found = read({"Sites": [["Facility list 2025"], [line], [], *table], **more})
        assert names(found) == ([KENT, RENO, "Troy"], []) and found["unread"] == 0, line
    assert seen({"Sites": [["Our plants"], ["Kent", "1 A St"], ["Reno"], H, R]}) == ([RENO], ["Kent, 1 A St", "Reno"])  # below a wider row
    assert seen({"Sites": [["Our plants"], ["Kent"]]}) == ([], ["Our plants", "Kent"])  # no header: nothing is a title


def test_only_a_header_that_says_address_or_street_makes_a_tab_of_a_workbook_count() -> None:
    for header, counted in (("Address", True), ("Service address", True), ("Street", True), ("Location", False), ("Place", False)):
        rows = [["Plant", header], ["Troy", "12 Main Street"]]
        assert bool(seen({"Sites": [H, K], "Tanks": rows}, is_list=False)[1]) is counted, header
        assert len(seen({"Tanks": rows})[1]) == 2  # the facility list itself: every sheet


def test_the_first_rows_that_could_not_be_read_are_named_by_file() -> None:
    lines = [["As of Right Mall"], ["Source: Boise"], ["* Kent plant"], ["Troy"]]
    a, b = (ft.from_grid(grid({"Sites": [H, K, *more]}), name, f"{name}.xlsx", OURS) for name, more in (("a", lines), ("b", lines[:1])))
    assert facility_list.suggest([], [*a, *b], [])["unread_rows"] == [
        {"file_name": "a.xlsx", "count": 4, "rows": ["As of Right Mall", "Source: Boise", "* Kent plant"]},
        {"file_name": "b.xlsx", "count": 1, "rows": ["As of Right Mall"]}]
