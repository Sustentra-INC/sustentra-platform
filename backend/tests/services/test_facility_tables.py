"""PRO-121: only a sheet that is understood whole can leave a facility out or be recognised as the company's facility list.
Everything else keeps every facility in the list and the file typed as it was."""

from __future__ import annotations

import random
import re
from datetime import date
from typing import Any

import pytest

from backend.app.services import facility_list
from backend.app.services import facility_tables as ft
from backend.app.services.company_column.grid import Grid
from backend.app.services.reviewed_evidence import match_facility_state, same_address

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
    return facility_list.suggest([], ft.from_grid(grid(sheets), "doc-1", file_name, OURS))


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


PLANTED = [KENT, RENO, "Kent JV", "* Kent plant", "As of Right Mall", "Source: Boise", "Warehouse", "Warehouse", "Warehouse", "Office building",
           "Total Wine", "Operating Company Depot", "Building", "Region", "Status", "Included", "1042", "Note: Troy", "End of the Road Depot",
           "Prepared by Kent Warehouse", "Page 1 Depot", "Site 4", "Boise ID", "Quillfern Packaging Troy", "12 Dock Road"]
LINES = [["Note: estimated"], ["As of December 2025"], ["Facility list 2025"], ["Excluded sites"], ["2023 facility list"], ["* leased"],
         ["Prepared by", "J. Smith"], ["Total"], ["Subtotal", "", "3"], ["Total", "", "98032"], ["Total sites: 12"], ["N/A", "1 A St"],
         ["", "9 Port Way"], ["Quillfern Packaging, Inc."], ["Last updated: 12/31/2025"], ["Reporting period: January 1 - December 31, 2025"],
         ["Reporting year 2023"], ["Prepared by J. Smith"], ["Approved by: Mary Ann O'Neil"], ["Prepared by Kent"], ["Page 1 of 2"], ["Version 2.1"], ["As of December 2019"], ["Updated 3/4/19"], [], []]
HEADERS = [["Site", "Address"], ["Site", "Status"], ["Site name"], ["Facility", "Address", "Joint venture %", "Site manager"], ["Plant", "Address"],
           ["Month", "kWh"], ["Address", "Site"], ["Site", "Address", "", "Site", "Address"], ["Site", "Address", "", "Plant"], ["Site", "Building", "Address"],
           ["Fuel", "Site", "Quantity", "Unit"], ["Contact", "Email", "Phone"], ["Site", "City", "State"], ["Site", "ZIP"], ["Site", "Address", "City", "ZIP"],
           ["Facility", "Address", "Plant", "Plant address"], ["Site", "Address", "City", "Building", "Address", "City"], ["Site", "Address", "Plant name"],
           ["Site", "Address", "Meter number", "Account number"], ["Site", "Site manager", "Address", "Facility phone"], ["Site", "Address", "Plant size", "Status"],
           ["Site", "Address", "Site visit status", "Plant"], ["Site", "Address", "Site manager, Plant"], ["Site", "Area", "Address"], ["Plant", "Area"],
           ["Site", "Address", "City", "Mailing address", "City", "ZIP"], ["Site", "Address", "Head office address"], ["Site", "Email address", "City"]]
CELLS = {"Address": ["", "1 A St", "Boise", "2 B Rd", "1 A St, Reno"], "Plant address": ["", "1 A St", "2 B Rd"], "Status": ["", "Active", "Excluded", "Joint venture"],
         "Joint venture %": ["", "50%", "Joint venture"], "City": ["", "Kent", "Reno"], "State": ["", "WA", "Nevada"], "ZIP": ["", "98032", "89501"],
         "Area": ["", "500", "900"], "Mailing address": ["", "77 Remote Way, St Louis, MO 63101"], "Head office address": ["", "78 Remote Way"], "Email address": ["", "a@remote.com"],
         "Site manager": ["", "J. Smith", "Kent"], "Facility phone": ["", "555-0100"], "Plant size": ["", "1200"], "Site visit status": ["", "Done"],
         "Meter number": ["", "M-1", "M-2"], "Account number": ["", "4417-1"]}
NAMES, WHERE = ("Site", "Site name", "Facility", "Plant", "Plant name", "Building", "Site manager, Plant"), ("Address", "Plant address", "City", "State", "ZIP")


def hidden(rows: Rows, sheet: str = "Old") -> dict[str, Any]:
    """A parsed workbook with these rows on a hidden sheet."""

    cells = [(n, chr(64 + c), text) for n, row in enumerate(rows, start=1) for c, text in enumerate(row, start=1) if text]
    return {"text_blocks": [{"text": text, "source_reference_id": i} for i, (_, _, text) in enumerate(cells)], "hidden_sheets": [sheet],
            "source_references": [{"source_reference_id": i, "sheet_name": sheet, "cell_or_range": f"{c}{n}"} for i, (n, c, _) in enumerate(cells)]}


def planted_in(header: list[str], row: list[str]) -> list[tuple[str, str]]:
    """The sites of a row, each with the address cells up to the next site's name."""

    out: list[tuple[str, str]] = []
    if "Mailing address" in header:  # the city and ZIP after it are of that address
        header = header[:header.index("Mailing address")]
    for h, v in zip(header, row):
        if h in NAMES and v:
            out.append((v, ""))
        elif h in WHERE and v and out:
            out[-1] = (out[-1][0], ", ".join(dict.fromkeys([*filter(None, out[-1][1].split(", ")), *v.split(", ")])))
    return out if header[0] in NAMES else [(name, "") for name, _ in out]


@pytest.mark.parametrize("seed", range(16))
def test_the_groups_add_up_and_no_planted_site_is_lost(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Random sheets: headers in the middle, two lists side by side, names alone above and between the tables, notes, blanks,
    totals, several sheets, names shared by sites in different cities. The first line of a sheet with a table is its title,
    so a name alone there is not a planted site."""

    monkeypatch.setattr(facility_list, "SHOWN_UNREAD", 10_000)
    pick = random.Random(seed)
    for _ in range(150):
        sheets: dict[str, Rows] = {}
        planted: list[tuple[str, str]] = []
        areas: list[tuple[str, str, str, str]] = []
        for sheet in pick.sample(["Sites", "Sheet1", "Excluded sites", "Gas", "Notes"], pick.randint(1, 3)):
            rows: Rows = []

            def line() -> list[str]:
                if not any(map(any, rows)) or pick.random() < 0.7:
                    return pick.choice(LINES)
                planted.append((name := pick.choice(PLANTED), ""))
                return [name]

            for header in pick.sample(HEADERS, pick.randint(1, 3)):
                for _line in range(pick.randint(0, 2)):
                    rows.append(line())
                rows += [header] if rows or pick.random() < 0.9 else []
                for _row in range(pick.randint(0, 4)):
                    row = [pick.choice(PLANTED) if h in NAMES else pick.choice(CELLS.get(h, [""])) for h in header]
                    if any(map(any, rows)) or sum(map(bool, row)) > 1:
                        planted += planted_in(header, row)
                        if "Area" in header and header[0] == "Site" and all(row):
                            areas.append((sheet, ft.key_of(row[0]), ft.key_of(row[2]), row[1]))
                    rows.append(row)
                    if pick.random() < 0.2:
                        rows.append(line())
            sheets[sheet] = rows
        read_as = groups(sheets)
        filled = {(sheet, n) for sheet, rows in sheets.items() for n, row in enumerate(rows, start=1) if any(row)}
        assert set(read_as) == filled, sheets  # each filled row once, and in one of the groups
        for (sheet, n), group in read_as.items():
            if isinstance(group, str):
                cells = [c for c in sheets[sheet][n - 1] if c]
                title = len(cells) == 1 and not any(map(any, sheets[sheet][:n - 1]))
                assert group in (ft.HEADER, ft.TOTAL) and (title and group == ft.HEADER) or cells in [[c for c in known if c] for known in [*HEADERS, *LINES]], sheets
        named = [f["name"] for g in read_as.values() if not isinstance(g, str) for f in g if "name" in f]
        assert not any("Kent" in n.split() for n in named) or not any(
            g == ft.HEADER and sheets[sheet][n - 1] == ["Prepared by Kent"] and any(map(any, sheets[sheet][:n - 1])) for (sheet, n), g in read_as.items()), sheets
        found = facility_list.suggest([], ft.from_grid(grid(sheets), "doc-1", "Sites.xlsx", OURS, True))
        kinds = [g if isinstance(g, str) else "unread" if g[0].get("unread") else len(g) for g in read_as.values()]
        unclear = found["unread"] - kinds.count("unread")  # a name with no address, for more than one site of another sheet
        assert unclear >= 0 and len(found["facilities"]) + len(found["excluded"]) + found["repeated"] + unclear == sum(
            k for k in kinds if isinstance(k, int)), sheets
        assert found["unread"] == sum(f["count"] for f in found["unread_rows"]) and not (found["unread"] and found["excluded"]), sheets
        quoted = [ft.key_of(t) for f in found["unread_rows"] for t in f["rows"]]
        listed = [(ft.key_of(facility_list._plain_name(f)), f.get("address", "")) for f in found["facilities"]]
        for name, where in planted:  # with its own address: a site of the same name somewhere else is not it
            key, words = ft.key_of(name), [w for w in re.split(r", ", ft.key_of(where)) if w]
            assert any(key in t and all(w in t for w in words) for t in quoted) or any(
                n == key and (not where or same_address(address, where)) for n, address in listed) or (
                key in [ft.key_of(e["name"]) for e in found["excluded"]]), (name, where, sheets)
        shown = [ft.key_of(f["name"]) for f in found["facilities"]]
        assert len(set(shown)) == len(shown), sheets
        assert "remote" not in str([(f["name"], f.get("address")) for f in found["facilities"]]).casefold(), sheets  # no other place's address
        if any(a[1:3] == b[1:3] and a[3] != b[3] for a in areas for b in areas):  # one name, on two tabs or one, that differs
            assert found["unread"], sheets
        if any(line in rows for rows in sheets.values() for line in (["As of December 2019"], ["Updated 3/4/19"])):
            said = [*quoted, *(name for name, _ in listed)]  # unread, or shown as an entry when it stands among the names
            assert not found["excluded"] and any("2019" in t or "3/4/19" in t for t in said), sheets
        # a tab of a full GHG workbook, and a hidden tab: one named as a list never goes unseen when a header can name a site
        for name, rows in sheets.items():
            if any(header in rows for header in HEADERS if header[0] in ("Site", "Plant", "Facility", "Site name")):
                assert set(groups({"Sites": rows}, is_list=False)) == {("Sites", n) for n, row in enumerate(rows, start=1) if any(row)}, rows
                assert ft.hidden_lists(hidden(rows), "d", "Sites.xlsx", True) and ft.hidden_lists(hidden(rows, "Sites"), "d", "GHG.xlsx"), rows


@pytest.mark.parametrize(("rows", "listed", "unread"), [
    ([H, K, ["Kent JV", "1 A St"]], [KENT, "Kent JV"], []),
    ([[*H, "Type"], [*K, ""], ["Kent JV", "1 A St", "Joint venture"]], [KENT, "Kent JV"], []),
    ([H, ["* Kent plant", "1 A St"], K], ["* Kent plant", KENT], []), ([H, K, ["* Kent plant"]], [KENT], ["* Kent plant"]),
    ([H, K, ["As of Right Mall"], ["Source: Boise"]], [KENT], ["As of Right Mall", "Source: Boise"]),
    ([H, ["As of Right Mall", "1 A St"], ["Source: Boise", "2 B St"]], ["As of Right Mall", "Source: Boise"], []),
    ([[*H, "", *H], [*K, "", *R], ["", "", "", "Troy", "1 A St"]], [KENT, RENO, "Troy"], []),  # side by side
    ([[*H, "", "Plant", "Address"], [*K, "", *R]], [KENT, RENO], []), ([[*H, "", "Plant"], [*K, "", RENO]], [], [", ".join([*K, RENO])]),
    ([H, [*K, "", RENO]], [], [", ".join([*K, RENO])]),  # a right-hand list with no header
    ([["Site", "Building", "Address"], [KENT, "", "1 A St"], [KENT, "North", "2 B St"]], [KENT], [f"{KENT}, North, 2 B St"]),
    ([H, K, ["Month", "kWh"], ["January", "100"], R], [KENT], ["Month, kWh", "January, 100", ", ".join(R)]),
    ([H, K, ["Plant", "Address"], R], [KENT], ["Plant, Address", ", ".join(R)]), ([["Plant", "Address"], R], [], ["Plant, Address", ", ".join(R)]),
    ([H, K, ["Site", "Included"], R], [KENT], ["Site, Included", ", ".join(R)]), ([H, K, H, R], [KENT, RENO], []),
    ([["Site name", KENT], ["Address", "1 A St"]], [], [f"Site name, {KENT}", "Address, 1 A St"]),  # a form, not a table
    ([H, K, ["Total", RENO], ["Subtotal", "", "3"]], [KENT], [f"Total, {RENO}"]), ([[*H, "Size"], K, ["Total", "", "3"], ["Subtotal"]], [KENT], []),
    ([H, K, ["Total", "3"]], [KENT], ["Total, 3"]), ([["Site", "ZIP"], [KENT, "98032"], ["Total", "98030"]], [KENT], ["Total, 98030"]),
    ([[*H, "Meter number"], [*K, "M-1"], ["Total", "", "4417"]], [KENT], ["Total, 4417"]), ([[*H, "Account"], K, ["Total", "", "2"]], [KENT], ["Total, 2"]),
    ([["Facility", "Address", "Plant", "Plant address"], [*K, *R], ["Troy", "1 A St"]], [KENT, RENO, "Troy"], []),
    ([[*H, "City", "Building", "Address", "City"], [*K, "Kent", *R, "Reno"]], [KENT, RENO], []),
    ([[*H, "Plant"], [*K, RENO], ["Troy", "1 A St"]], ["Troy"], [", ".join([*K, RENO])]), ([[*H, "Plant name"], [*K, RENO]], [], [", ".join([*K, RENO])]),
    ([[*H, "Site contact"], [*K, "J. Smith"]], [KENT], []),
    ([["Quillfern sites"], ["Quillfern Packaging Troy"], H, K], [KENT], ["Quillfern Packaging Troy"]),  # the company's name is no title
    ([["Facility list 2025"], ["Reno Depot"], ["Operating facilities"], H, K, ["Troy"], ["Other facilities"], H, R], [KENT, RENO], ["Reno Depot", "Troy"]),
    ([H, K, [*K]], [KENT, KENT], []), ([[*H, "JV %"], [*K, "50%"], [*K, "30%"]], [KENT], [", ".join([*K, "30%"])]),
    ([H, K, [KENT], R], [KENT, RENO], [KENT]), ([[*H, "City"], [*K, "Kent"], K], [KENT], [", ".join(K)]),
    ([[*H, "Meter number"], [*K, "M-1"], [KENT, "", "M-2"], [*K, "M-1"], [KENT, "", "M-1"]], [KENT] * 3, [f"{KENT}, M-1"]),
    ([H, ["12 Dock Rd"], K], [KENT], ["12 Dock Rd"]), ([H, ["12 Dock Rd", "Kent, WA"], K], [KENT], ["12 Dock Rd, Kent, WA"]),
    ([H, ["12 Dock Rd", "12 Dock Road, Kent"]], ["12 Dock Rd"], []), ([["Site", "Status"], ["12 Dock Rd", "Active"]], ["12 Dock Rd"], []),
    ([["Office building"], H, K], [KENT], []), ([["Operating facilities"], H, K], [KENT], []),
])
def test_the_rows_that_were_lost_are_seen(rows: Rows, listed: list[str], unread: list[str]) -> None:
    assert seen({"Sites": rows}) == (listed, unread)


@pytest.mark.parametrize("header", ["Site manager", "Site visit status", "Facility phone", "Plant size", "Plant sq. ft.", "Site type", "Facility ID", "Warehouse supervisor",
                                    "Location code", "Site lead email", "Building owner"])
def test_a_column_about_the_site_is_not_a_second_name(header: str) -> None:
    assert seen({"Sites": [[*H, header], [*K, "Reno"], R]}) == ([KENT, RENO], [])


@pytest.mark.parametrize("line", ["As of December 2019", "Updated 2019-05", "Updated 3/4/19", "Prepared on 5 March 2019", "Reporting year 2023"])
def test_a_date_before_the_inventory_leaves_nobody_out_wherever_it_is(line: str) -> None:
    head, out = [*H, "Status"], [*R, "Out of scope"]
    for sheets in ({"Sites": [[line], head, [*K, "In scope"], out]}, {"Sites": [H, K, [], ["Excluded sites"], [line], H, R]}, {"Sites": [head, [*K, "In scope"], out], "Cover": [[line]]}):
        found = facility_list.suggest([], ft.from_grid(grid(sheets), "doc-1", "Sites.xlsx", OURS, True))
        assert names(found) == ([KENT, RENO], []) and line in str(found["unread_rows"]), sheets
        later = {sheet: [[cell.replace("2019", "2026").replace("/19", "/26").replace("2023", "2025") for cell in row] for row in rows] for sheet, rows in sheets.items()}
        if "Cover" not in sheets and "Prepared" not in line:
            assert names(facility_list.suggest([], ft.from_grid(grid(later), "doc-1", "Sites.xlsx", OURS, True))) == ([KENT], [RENO]), later


@pytest.mark.parametrize(("header", "address"), [
    *((h, "1 A St, Kent, WA 98032") for h in ("Address", "Street address", "Site address", "Facility address", "Service address", "Physical address", "Property address", "Location", "Street")),
    *((h, None) for h in ("Mailing address", "Billing address", "Remittance address", "Remit-to address", "Email address", "E-mail address", "Site email address", "Web address", "IP address",
                          "Facility mailing address"))])
def test_only_the_sites_own_address_is_its_address(header: str, address: str | None) -> None:
    [site] = read({"Sites": [["Site", header, "Status"], [KENT, "1 A St, Kent, WA 98032", "Active"]]})["facilities"]
    assert site.get("address") == address
    if address is None:  # beside its own
        rows = [["Site", "Address", header, "City", "ZIP"], [KENT, "1 A St", "500 HQ Way, St Louis, MO 63101", "St Louis", "63101"]]
        [site] = read({"Sites": rows})["facilities"]
        postal = re.search(r"(?i)\b(?:mailing|billing|remit)", header)  # the city and ZIP after it are of that address
        assert site["address"] == ("1 A St" if postal else "1 A St, St Louis, 63101")


@pytest.mark.parametrize("header", ["Head office address", "Owner address", "Landlord's address", "Site and mailing address", "Address of parent"])
def test_an_address_that_may_be_of_another_place_makes_its_row_unread(header: str) -> None:
    rows = [[*H, header], [*K, "500 HQ Way, St Louis, MO 63101"], [*R, ""]]
    assert seen({"Sites": rows}) == ([RENO], [", ".join([*K, "500 HQ Way, St Louis, MO 63101"])])


def test_two_addresses_in_a_row_that_are_not_one_place_are_unread() -> None:
    assert seen({"Sites": [[*H, "Plant ID", "Plant address"], [*K, "Troy", "3 C St"]]}) == ([], [", ".join([*K, "Troy", "3 C St"])])
    assert seen({"Sites": [[*H, "Address 2"], [*K, "Suite 4"]]}) == ([KENT], [])


def test_one_name_on_two_tabs_or_documents_with_other_cells_that_differ_is_unread() -> None:
    def tab(area: str, status: str) -> Rows:
        return [["Facility", "Area", "Status"], ["Head office", area, status]]

    def read_all(*books: dict[str, Rows]) -> tuple[list[str], list[str]]:
        rows = [e for i, book in enumerate(books) for e in ft.from_grid(grid(book), f"doc-{i}", f"{i}.xlsx", OURS, True)]
        found = facility_list.suggest([], rows)
        return names(found)[0], [t for f in found["unread_rows"] for t in f["rows"]]

    us, canada = tab("500", "Open"), tab("900", "Leased")
    assert read_all({"US": us, "Canada": canada}) == read_all({"US": us}, {"Canada": canada}) == (["Head office"], ["Head office, 900, Leased"])
    assert read_all({"US": us, "Canada": us}) == read_all({"US": us}, {"Canada": [["Facility", "Address", "Meter number"], ["Head office", "", "M-1"]]}) == (["Head office"], [])
    at = [["Facility", "City", "Area"], ["Head office", "Kent", "500"]]
    assert read_all({"US": at, "Canada": [at[0], ["Head office", "Toronto", "900"]]}) == (["Head office (Kent)", "Head office (Toronto)"], [])


def test_a_tab_named_as_a_list_is_not_skipped_for_its_header() -> None:
    plants = [["Plant", "Location"], ["Troy", "NY"]]
    for tab in ("Sites", "Facility list", "Excluded sites"):
        assert seen({"Facilities": [H, K], tab: plants}, is_list=False) == ([KENT], ["Plant, Location", "Troy, NY"])
    assert seen({"Facilities": [H, K], "Production": plants}, is_list=False) == ([KENT], [])  # a full GHG workbook's own tab
    text = [r["text"] for r in ft.hidden_lists(hidden([["Plant", "Address"], ["Troy", "3 C St"]], "Plants"), "d", "Sites.xlsx", True)]
    assert text == ["Hidden sheet Plants"] and ft.hidden_lists(hidden([["Month", "kWh"], ["May", "3"]], "Sites"), "d", "GHG.xlsx") == []


@pytest.mark.parametrize("header", ["Plant", "Location name"])
@pytest.mark.parametrize("tab", ["Plants", "Plant list", "Locations", "Location list", "Properties", "Buildings", "Warehouses", "Stores", "Our sites", "Site list 2025",
                                 "Company facilities", "Facilities 2025", "Site info", "SITE_LIST", "Branches"])
def test_a_tab_with_a_word_for_a_site_in_its_name_is_never_skipped_silently(tab: str, header: str) -> None:
    rows = [[header, "State"], ["Troy", "NY"]]
    assert seen({"Facilities": [H, K], tab: rows}, is_list=False) == ([KENT], [f"{header}, State", "Troy, NY"])
    assert [r["text"] for r in ft.hidden_lists(hidden(rows, tab), "d", "GHG.xlsx")] == [f"Hidden sheet {tab}"]
    fuel = [["Month", "kWh"], ["May", "3"]]  # nothing in it can name a site
    assert seen({"Facilities": [H, K], tab: fuel}, is_list=False) == ([KENT], []) and not ft.hidden_lists(hidden(fuel, tab), "d", "GHG.xlsx")
    assert seen({"Facilities": [H, K], "Names": rows}, is_list=False) == ([KENT], [])


@pytest.mark.parametrize("header", ["Plant", "Plant name", "Location name", "Site manager, Plant", "Site manager name", "Site notes", "Plant comments", "Site owner site", "Manager plant", "Former site", "Site partner"])
def test_a_column_that_may_name_another_site_is_still_unread(header: str) -> None:
    assert seen({"Sites": [[*H, header], [*K, "Reno"], R]}) == ([RENO], [", ".join([*K, "Reno"])])


@pytest.mark.parametrize("line", [
    "As of December 2025", "As of: 12/31/2025", "Last updated December 1, 2025", "Updated 2025-12-01", "Date: 1 Dec 2025", "Revised 1/5/26", "Reporting year 2025",
    "Reporting year: FY2025", "Reporting period: January 1, 2025 to December 31, 2025", "Reporting period January - December 2025", "Reporting period 1/1/25 - 12/31/25",
    "Prepared by J. Smith", "Reviewed by: Mary Ann O'Neil", "Approved by José Smith-Jones", "Version 2.1", "Page 3", "Page 1 of 2"])
def test_a_note_above_or_between_tables_is_no_gap_and_leaves_the_exclusions_on(line: str) -> None:
    head, out = [*H, "Status"], [*R, "Out of scope"]
    for rows in ([["Facility list 2025"], [line], head, [*K, "In scope"], out], [[line], head, [*K, "In scope"], out], [head, [*K, "In scope"], [line], head, out],
                 [head, [*K, "In scope"], [], ["Excluded sites"], [line], H, R]):
        found = read({"Sites": rows})
        assert (names(found), found["unread"]) == (([KENT], [RENO]), 0), rows


@pytest.mark.parametrize("line", [
    "Prepared by Kent Warehouse", "Prepared by Kent", "Prepared by Kent Cannery", "As of Right Mall", "As of December 2025 Troy", "Prepared by the EHS team", "Prepared by Troy Foods LLC",
    "Prepared by Mary Ann Lee Smith", "Prepared by J. Smith, Troy", "Prepared by", "Reporting year 2023", "Reporting period 1/1/23 - 12/31/23", "Reporting period Troy",
    "As of December 2019", "Updated 2019-05", "Updated 3/4/19", "Date: December 31, 2024", "Updated Troy 2025", "Version Troy", "Page 1 Depot", "Date"])
def test_a_line_that_is_not_wholly_a_note_is_unread_and_leaves_nobody_out(line: str) -> None:
    head, out = [*H, "Status"], [*R, "Out of scope"]
    for rows in ([["Facility list 2025"], [line], head, [*K, "In scope"], out], [head, [*K, "In scope"], [line], head, out]):
        found = read({"Sites": rows})
        assert (names(found), found["unread_rows"][0]["rows"]) == (([KENT, RENO], []), [line]), rows


def test_a_second_sheet_with_a_header_we_do_not_know_is_unread() -> None:
    other = [["Plant", "Address"], R]
    assert seen({"Sites": [H, K], "More": other}) == seen({"Sites": [H, K], "More": other}, is_list=False) == ([KENT], ["Plant, Address", ", ".join(R)])
    cover, gas = [["Quillfern Packaging, Inc."]], [["Month", "Therms"], ["January", "100"]]
    assert seen({"Sites": [H, K], "Cover": cover, "Gas": gas}, is_list=False) == ([KENT], [])  # a full GHG workbook
    assert seen({"Sites": [H, K], "Cover": cover, "Gas": gas}) == ([KENT], ["Quillfern Packaging, Inc.", "Month, Therms", "January, 100"])
    assert seen({"Sheet1": [["Site name"], [KENT], [RENO]]}) == ([KENT, RENO], [])  # typed as the list, whatever its sheet is called


def test_one_name_at_two_addresses_is_two_facilities() -> None:
    def listed(*rows: list[str], existing: Any = (), removed: Any = ()) -> list[dict[str, Any]]:
        found = facility_list.suggest([], ft.from_grid(grid({"Sites": [H, *rows]}), "doc-1", "Sites.xlsx", OURS), existing, removed=removed)
        assert found["unread"] == 0 and len(found["facilities"]) + found["repeated"] + len(removed) == len(rows)
        return found["facilities"]

    one, two = ["Warehouse", "1 A Street"], ["Warehouse", "2 B St"]
    both = listed(one, two)
    assert [(f["name"], f["address"]) for f in both] == [("Warehouse (1 A Street)", "1 A Street"), ("Warehouse (2 B St)", "2 B St")]
    assert {f["facilityId"]: f["address"] for f in both} == {f["facilityId"]: f["address"] for f in listed(two, one)} and len({f["facilityId"] for f in both}) == 2
    assert len(listed(one, ["warehouse", "1 A St"], [*two], ["Warehouse", "2 b st"])) == 2  # one address, written another way
    # Its id and what the reviewer set stay with the address, from one to two and back.
    mine = [{**both[1], "gridRegion": "NWPP", "name": "North Warehouse"}]
    assert [(f["name"], f.get("gridRegion")) for f in listed(one, two, existing=mine)] == [
        ("Warehouse (1 A Street)", None), ("North Warehouse", "NWPP")]
    assert [f["facilityId"] for f in listed(two, existing=both)] == [both[1]["facilityId"]]
    assert [f["address"] for f in listed(one, two, existing=both[:1], removed=[both[1]["listKey"]])] == ["1 A Street"]


def test_one_of_two_facilities_with_a_name_is_never_left_out() -> None:
    rows = [[*H, "Status"], ["Warehouse", "1 A St", "Excluded"], ["Warehouse", "2 B St", "Included"], [*R, "Excluded"]]
    assert names(read({"Sites": rows})) == (["Warehouse (1 A St)", "Warehouse (2 B St)"], [RENO]) and recognised({"Sites": rows})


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
        for above, unread in (([[line]], 0), ([["Facility list 2025"], [line]], 1)):  # only the first line is a title whatever it says
            found = read({"Sites": [*above, [], *table], **more})
            assert names(found) == ([KENT, RENO, "Troy"], []) and found["unread"] == unread, line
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
    assert facility_list.suggest([], [*a, *b])["unread_rows"] == [
        {"file_name": "a.xlsx", "count": 4, "rows": ["As of Right Mall", "Source: Boise", "* Kent plant"]},
        {"file_name": "b.xlsx", "count": 1, "rows": ["As of Right Mall"]}]


# --- a name shared by several sites -------------------------------------------------------------------------------------
def test_the_city_state_and_zip_tell_two_sites_apart_and_are_in_the_name() -> None:
    head = ["Site", "Street", "City", "State", "ZIP"]
    found = read({"Sites": [["Site", "City"], ["Warehouse", "Kent"], ["Warehouse", "Reno"], R]})
    assert names(found)[0] == ["Warehouse (Kent)", "Warehouse (Reno)", RENO]
    found = read({"Sites": [["Site", "Address", *head[2:]], ["Warehouse", "12 Dock Rd", "Kent", "WA", ""], ["Warehouse", "12 Dock Rd", "Reno", "NV", "89501"],
                            ["Depot", "1 A St, Kent, WA", "Kent", "Washington", "98032"], ["Office", "5 Main St", "New York", "NY", "10001"]]})
    assert names(found)[0] == ["Warehouse (12 Dock Rd, Kent, WA)", "Warehouse (12 Dock Rd, Reno, NV 89501)", "Depot", "Office"]
    assert [f["address"] for f in found["facilities"]][2:] == ["1 A St, Kent, WA 98032", "5 Main St, New York, NY 10001"]


@pytest.mark.parametrize(("one", "other", "same"), [
    ("12 Dock Road, Kent, Washington 98032-1234, USA", "12 dock rd., Kent, WA, 98032", True), ("12 Dock Rd", "12 Dock Rd, Kent, WA", True),
    ("12 Dock Rd, Kent, 98032", "12 Dock Rd, Kent, WA 98032", True), ("Kent", "Kent, WA", True), ("Kent, WA 98032", "Kent, WA 98030", False),
    ("Kent", "Reno", False), ("Portland, OR", "Portland, ME", False), ("12 Dock Rd, Kent", "12 Dock Rd, Reno", False), ("12 Dock Rd", "14 Dock Rd", False),
    ("Kent, WA", "12 Dock Rd, Kent, WA", False), ("1 A St Suite 1", "1 A St Suite 2", False), ("London, Canada", "London, USA", False), ("WA", "WA, USA", False),
    ("", "Kent", False), ("", "", False), ("2 B Rd, 98032", "2 B Rd, Reno", False), ("2 B Rd, Kent, 98032", "2 B Rd, Kent, WA", True),
])
def test_the_parts_of_an_address_two_rows_give_must_agree(one: str, other: str, same: bool) -> None:
    assert same_address(one, other) is same_address(other, one) is same


def test_a_name_with_no_address_that_fits_two_sites_is_unread() -> None:
    sites = {"Sites": [["Site", "City"], ["Warehouse", "Kent"], ["Warehouse", "Reno"]]}
    found = read({**sites, "More sites": [["Site", "Status"], ["Warehouse", "Active"]]})
    assert names(found)[0] == ["Warehouse (Kent)", "Warehouse (Reno)"] and found["unread_rows"][0]["rows"] == ["Warehouse"]
    found = read({"Sites": [H, K], "More sites": [["Site", "Status"], [KENT, "Active"]]})
    assert names(found)[0] == [KENT] and (found["unread"], found["repeated"]) == (0, 1)


def test_a_name_alone_matches_only_when_each_side_has_one() -> None:
    held = [{"facilityId": "F1", "name": "Warehouse", "address": "12 Dock Rd, Kent, WA", "gridRegion": "NWPP"}, {"facilityId": "F2", "name": "Warehouse", "gridRegion": "SRMW"}]
    row = ft.row_of("Warehouse", {"document_id": "d", "file_name": "a.xlsx"}, address="12 Dock Rd, Reno, NV")
    for existing in (held, held[:1]):  # which of the two it is, or that it is another site, is for a person to say
        new = facility_list.suggest([], [row], existing, accepted=existing)["facilities"][0]
        assert new["name"] == "Warehouse (12 Dock Rd, Reno, NV)" and new["facilityId"] not in ("F1", "F2") and "gridRegion" not in new
    assert facility_list.suggest([], [row], held[1:])["facilities"][0]["facilityId"] == "F2"  # one each, and no address to differ


def test_a_bill_finds_its_site_by_the_name_the_company_writes() -> None:
    sites = read({"Sites": [["Site", "Address", "City"], ["Warehouse", "12 Dock Rd", "Kent"], ["Warehouse", "12 Dock Rd", "Reno"], [KENT, "1 A St", "Kent"]]})["facilities"]
    for address, at in (("12 Dock Road, Kent, WA 98032", 0), ("12 Dock Rd, Reno", 1)):
        assert match_facility_state("Warehouse", address, sites) == (sites[at], False)
    assert match_facility_state("Warehouse", None, sites) == (None, True)  # which of the two is for a person to say


def test_a_hidden_sheet_with_a_facility_table_is_one_unread_line() -> None:
    def block(n: int, sheet: str, cell: str, text: str) -> tuple[dict[str, Any], dict[str, Any]]:
        return {"text": text, "source_reference_id": n}, {"source_reference_id": n, "sheet_name": sheet, "cell_or_range": cell}

    cells = [("Sites", "A1", "Site"), ("Sites", "B1", "Address"), ("Old", "A1", "Site"), ("Old", "B1", "Address"), ("Old", "A2", "Troy"), ("Calc", "A1", "Month")]
    blocks, references = zip(*(block(n, *c) for n, c in enumerate(cells)))
    parsed = {"text_blocks": blocks, "source_references": references, "hidden_sheets": ["Old", "Calc"]}
    assert [r["text"] for r in ft.hidden_lists(parsed, "d", "Sites.xlsx")] == ["Hidden sheet Old"]
    assert ft.hidden_lists({**parsed, "hidden_sheets": []}, "d", "Sites.xlsx") == []


def test_a_workbook_that_could_not_be_opened_leaves_nobody_out() -> None:
    rows = ft.from_grid(grid({"Sites": [[*H, "Status"], [*K, "Included"], [*R, "Excluded"]]}), "doc-1", "Sites.xlsx", OURS)
    assert names(facility_list.suggest([], rows)) == ([KENT], [RENO])
    assert names(facility_list.suggest([], rows, unread_documents=[{"document_id": "d2", "file_name": "Old.xlsx", "is_list": False}])) == ([KENT, RENO], [])


Site = tuple[str, str]
SITES: list[Site] = [("Warehouse", "12 Dock Rd, Kent, WA"), ("Warehouse", "12 Dock Rd, Reno, NV"), ("Warehouse", "Boise"), ("Warehouse", ""), (KENT, "1 A St"),
                     (KENT, "2 B St, Kent"), (RENO, ""), (RENO, "9 Port Way")]


@pytest.mark.parametrize("seed", range(20))
def test_no_accept_moves_an_id_a_share_or_a_region_to_another_site(seed: int) -> None:
    """Random lists accepted one after the other, with facilities removed and typed by hand between them."""

    pick = random.Random(seed)
    settings: dict[str, Any] = {}
    owner: dict[str, Site] = {}  # the site each id was first accepted for
    for turn in range(40):
        rows = [ft.row_of(name, {"document_id": "d", "file_name": "a.xlsx"}, address=pick.choice([address, address.upper(), address.replace("Rd", "Road")]))
                for name, address in pick.sample(SITES, pick.randint(1, 5))]
        before = {f["facilityId"]: f for f in settings.get("facilities") or []}
        stored = settings.get(facility_list.ACCEPTED_KEY)
        found = facility_list.suggest([], rows, **facility_list.reviewer_of(settings))
        if not found["facilities"]:  # nothing waits for an Accept
            continue
        chosen, removed = facility_list.waiting(found, settings)
        for f in chosen:
            name, address = facility_list._plain_name(f), str(f.get("address") or "")
            first = owner.setdefault(f["facilityId"], (name, address))
            assert first[0] == name and (not first[1] or not address or same_address(first[1], address)), (turn, f, first)
            owner[f["facilityId"]] = (name, address or first[1])
            if old := before.get(f["facilityId"]):
                assert [f.get(k) for k in ("sharePct", "controlShare", "gridRegion")] == [old.get(k) for k in ("sharePct", "controlShare", "gridRegion")]
        for f in before.values():  # an accepted site stays, under its own id
            assert any(c["facilityId"] == f["facilityId"] for c in chosen), (turn, f)
        assert not [(turn, r, f, before, stored) for r in removed for f in chosen if f.get("address") and facility_list._parts(r)[1] and facility_list._may_be(r, f["listKey"])]
        for n, f in enumerate(chosen):
            f.setdefault("sharePct", turn * 10 % 100 + n / 10)
            f.setdefault("controlShare", {"approach": "Financial Control", "pct": turn * 10 % 100 + n / 10})
            f.setdefault("gridRegion", pick.choice(["NWPP", "SRMW", "NYUP"]))
        settings = {"facilities": chosen, facility_list.ACCEPTED_KEY: {"signature": found["signature"], "removed": removed}}
        left = [f for f in chosen if pick.random() > 0.3]
        if pick.random() < 0.2:
            left.append({"facilityId": f"typed-{turn}", "name": f"Typed {turn}", "added": True})
        settings, refused = facility_list.merge_save({"facilities": left}, settings, facility_list.rev_of(settings))
        assert not refused
