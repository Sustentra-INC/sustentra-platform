"""PRO-121: the layouts a company's facility list comes in. A facility is left out only when the document clearly says so
about it and the whole inventory; everything unclear stays in the list, and nothing disappears without being counted."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from backend.app.services import facility_list, facility_tables
from backend.app.services.calculation_lines import facility_anchor_id
from backend.app.services.company_column.grid import Grid

H, K, R = ["Site", "Address"], ["Kent Cannery", "12 Dock Rd"], ["Reno Depot", "9 Port Way"]
B = ["Boston Office", "1 State St"]
KENT, RENO, BOSTON = "Kent Cannery", "Reno Depot", "Boston Office"
Rows = list[list[str]]


OURS = facility_tables.inventory_of("Quillfern Packaging, Inc.", date(2025, 1, 1), date(2025, 12, 31))


def read(sheets: dict[str, Rows], existing: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    grid = Grid()
    for sheet, rows in sheets.items():
        for r, row in enumerate(rows, start=1):
            for c, text in enumerate(row, start=1):
                if text:
                    grid.add(sheet, r, c, text)
    return facility_list.suggest([], facility_tables.from_grid(grid, "doc-1", "Inventory.xlsx", OURS), existing or [])


def check(sheets: dict[str, Rows], listed: list[str], excluded: list[str], unread: int = 0) -> None:
    found = read(sheets)
    assert ([f["name"] for f in found["facilities"]], [e["name"] for e in found["excluded"]], found["unread"]) == (
        listed, excluded, unread)


# --- a. a status about the whole inventory ---------------------------------------------------------------------------
@pytest.mark.parametrize(("header", "kent", "reno"), [
    ("Status", "Active", "Out of scope"), ("Status", "Active", "Not in scope"), ("Status", "Active", "EXCLUDED "),
    ("Status", "Active", "Out-of-scope"), ("Status", "Active", "Not in boundary"),
    ("Status", "Active", "Excluded (leased out)"), ("Status", "Active", "Out of scope - sold"),
    ("Status", "Active", "Excluded – divested"), ("Status", "Included", "Excluded: closed"),
    ("Status", "Active", "Excluded - de minimis"), ("Status", "Active", "Excluded, not owned"),
    ("Status", "Active", "Out of scope - sold 2024"), ("Status", "Active", "Excluded – divested in June 2024"),
    ("Status", "Active", "Excluded (closed 2024-06-30)"), ("Status", "Active", "Excluded, sold on 6/30/2024"),
    ("Status", "Active", "Excluded (no operational control)"), ("Status", "Active", "Excluded; no financial control"),
    ("Status", "In scope", "Excluded from the organizational boundary"), ("Status", "In scope", "Outside the boundary."),
    ("Status", "In scope", "Not in the GHG inventory"),
    ("Scope status", "In scope", "Out of scope"), ("Scope status", "In", "Out"), ("Boundary status", "In", "Out"),
    ("Inventory boundary", "In", "Out"), ("Inventory status", "Included", "Excluded"),
    ("Organizational boundary status", "Included", "Excluded"), ("Included/Excluded", "Included", "Excluded"),
    ("In scope?", "Yes", "No"), ("In-scope? (Y/N)", "Y", "N"), ("In scope?", "TRUE", "FALSE"),
    ("In scope?", "Yes", "No - sold"), ("In/out of scope", "In", "Out"), ("Scope", "Yes", "No"),
    ("Included?", "Yes", "No"), ("Included (Yes/No)", "Yes", "No"), ("In boundary?", "Yes", "No"),
    ("Included in organizational boundary?", "Yes", "No"), ("Included in inventory", "Yes", "No"),
    ("Excluded?", "No", "Yes"), ("Excluded", "", "Yes"), ("Out of scope?", "No", "Yes"),
    ("Exclusion status", "Included", "Excluded"), ("Excluded from the inventory?", "No", "Yes - divested"),
])
def test_a_clear_status_leaves_the_facility_out(header: str, kent: str, reno: str) -> None:
    rows = [[*H, header], [*K, kent], [*R, reno]]
    check({"Sites": rows}, [KENT], [RENO])
    check({"Sheet1": [["Facility list"], [], *rows]}, [KENT], [RENO])


@pytest.mark.parametrize(("header", "reno"), [
    # about one scope, one year, an audit, a visit or a lease
    ("Scope 3", "Excluded"), ("Scope 3 status", "Excluded"), ("Included in Scope 3?", "No"), ("In scope 3?", "No"),
    ("Excluded from Scope 3?", "Yes"), ("In scope 1?", "No"), ("Included in 2024 inventory?", "No"),
    ("Utilities included in rent?", "No"), ("Audit scope", "Not included"), ("Pilot programme", "Not included"),
    ("Site visit status", "Excluded"), ("Verification status", "Excluded"), ("Notes", "Excluded"),
    ("Comments", "Excluded from organizational boundary"),
    # a reason that is not on the short list
    ("Status", "Excluded, estimated instead"), ("Status", "Excluded - counted under Kent"), ("Status", "Excluded (Q4)"),
    ("Status", "Excluded - reported by parent company line 4"), ("Status", "Excluded - Jan to Mar"),
    ("Status", "Excluded - prior to acquisition in June"), ("Status", "Excluded - sold mid-year"),
    ("Status", "Excluded - sold 2024, except the yard"), ("Status", "Excluded due to sale"),
    ("Status", "Excluded; energy billed by landlord"), ("Status", "Excluded: natural gas immaterial"),
    ("Status", "Excluded from audit sample"), ("Status", "Excluded from site visit"), ("Status", "Out of scope (visit)"),
    ("Status", "Excluded - not selected for site visit"), ("Status", "Excluded from Scope 3"),
    ("Status", "Excluded (Scope 3 only)"), ("Status", "Not in scope 3"), ("Status", "Emergency generator excluded"),
    ("Status", "Partially excluded"), ("Status", "Not included in the pilot"), ("Status", "Excluded until 2026"),
    ("Status", "Excluded?"), ("Status", "Excluded (to be confirmed)"), ("Status", "Excluded, included under Kent"),
    ("Status", "Not excluded"), ("Status", "Closed"), ("Status", "Divested"), ("Status", "No"), ("Status", "Out"),
    ("Included", "No - data requested"), ("Included", "No - awaiting data"), ("Included", "No, not yet"),
    ("In scope?", "N/A"), ("In scope?", "TBC"), ("In scope?", ""), ("In scope?", "No longer leased"),
    ("Included or Excluded?", "E"), ("Excluded?", "No"), ("Excluded?", "FALSE"), ("Excluded?", "Yes, for now"),
])
def test_a_status_about_something_else_or_unclear_keeps_the_facility(header: str, reno: str) -> None:
    check({"Sites": [[*H, header], [*K, ""], [*R, reno]]}, [KENT, RENO], [])


@pytest.mark.parametrize(("headers", "values"), [
    (["Scope 1", "Scope 2", "Scope 3"], ["Included", "Included", "Excluded"]),
    (["In scope?", "Scope 3 status"], ["Yes", "Excluded"]), (["Status", "In scope?"], ["Excluded", "Yes"]),
    (["Scope 1", "Status"], ["Included", "Excluded"]), (["Status", "Included in 2024 inventory?"], ["Out of scope", "Yes"]),
    (["Scope", "Status"], ["Scope 3", "Excluded"]),
    # the status is about what the column names
    (["Emission source", "Status"], ["Diesel generator", "Excluded"]), (["Meter status"], ["Excluded"]),
    (["Fuel", "Status"], ["Diesel", "Excluded"]), (["Utility", "Status"], ["Water", "Excluded"]),
    (["Gas", "Status"], ["SF6", "Excluded"]), (["Category", "Status"], ["Refrigerants", "Excluded"]),
    (["Account number", "Account status"], ["4417-1", "Excluded"]), (["Meter type", "Fuel type", "Status"], ["AMR", "Gas", "Excluded"]),
])
def test_another_cell_or_column_keeps_the_facility(headers: list[str], values: list[str]) -> None:
    check({"Sites": [[*H, *headers], [*R, *values]]}, [RENO], [])


def test_an_ordinary_list_with_numbers_a_title_and_a_status() -> None:
    head = ["Facility name", "Address", "Account number", "Meter number", "Status"]
    rows = [[n, f"{i} Mill Rd", f"4417-{i}", f"M-{i}", s] for i, (n, s) in enumerate(
        [("Dover Plant", "In scope"), ("Salem Plant", "In scope"), ("Utica Depot", "In scope"), ("Troy Office", "Out of scope")])]
    for title in ("Quillfern Packaging, Inc. Facility List 2025", "Quillfern Packaging facility list FY2025", "Facility list 2025"):
        check({"Sheet1": [[title], head, *rows]}, ["Dover Plant", "Salem Plant", "Utica Depot"], ["Troy Office"])
        check({"Sites": [[title], [], head, *rows]}, ["Dover Plant", "Salem Plant", "Utica Depot"], ["Troy Office"])
    for title in ("Quillfern Packaging, Inc. Facility List 2023", "Quillfern Packaging site visits 2025", "Troy Foods facility list"):
        assert read({"Sheet1": [[title], head, *rows]})["excluded"] == [], title
    found = read({"Sheet1": [["Facility list 2025"], head, *rows]})["facilities"][0]
    assert found["accountNumbers"] == ["4417-0"] and found["meterNumbers"] == ["M-0"]


@pytest.mark.parametrize(("client", "start", "end", "company", "years"), [
    ("Acme Foods Co. Ltd.", date(2024, 7, 1), date(2025, 6, 30), "acme foods", ("2024", "2025")),
    (None, None, None, "", ()), ("Inc.", None, date(2025, 12, 31), "", ("2025",)),
])
def test_whose_inventory_it_is(client: str | None, start: date | None, end: date | None, company: str, years: tuple[str, ...]) -> None:
    assert facility_tables.inventory_of(client, start, end) == facility_tables.Inventory(company, years)


def test_a_table_with_two_rows_for_a_facility_has_no_status_about_facilities() -> None:
    check({"Sites": [[*H, "Status"], [*K, "Included"], [*K, "Excluded"], [*R, "Excluded"]]}, [KENT, RENO], [], 1)


@pytest.mark.parametrize("above", [
    [["", "", "Scope 3"]], [["", "", "Refrigerants"]], [["", "", "Site visit"]], [["", "", "Waste", "Energy"]],
    [["2023 facility list"]], [["Site visit sampling plan"], []], [["Acme Foods"], ["Year", "2023"], []],
])
def test_a_group_header_or_title_about_something_else_keeps_the_facility(above: Rows) -> None:
    table = [[*H, "Included?"], [*R, "No"]]
    check({"Sites": [*above, *table]}, [RENO], [], sum(len(list(filter(None, line))) > 1 for line in above))  # one cell is a title
    below = read({"Sites": [H, K, [], *above, *table]})
    assert RENO in [f["name"] for f in below["facilities"]] and below["excluded"] == []


@pytest.mark.parametrize("sheet", ["Site visits", "Water", "2023 sites", "Scope 3 sites", "Waste"])
def test_a_sheet_about_something_else_keeps_the_facility(sheet: str) -> None:
    check({sheet: [[*H, "Status"], [*K, "Included"], [*R, "Excluded"]]}, [KENT, RENO], [])


# --- b. and c. a heading or a sheet that is only about excluded facilities ---------------------------------------------
@pytest.mark.parametrize("name", ["Excluded sites", "Excluded facilities", "Out-of-scope sites", "EXCLUDED SITES:",
                                  "Out of scope facilities", "Sites excluded", "Facilities out of scope",
                                  "Excluded facilities and sites"])
def test_a_heading_or_sheet_only_about_excluded_sites_leaves_its_table_out(name: str) -> None:
    check({"Sites": [H, K, [], [name], H, R]}, [KENT], [RENO])
    check({"Sites": [H, K, [name], R]}, [KENT], [RENO])  # no blank row, no header of its own
    check({"Sites": [[name], H, R, [], H, K]}, [KENT], [RENO])
    check({"Sites": [H, K], name: [H, R]}, [KENT], [RENO])
    check({name: [["Site name"], [RENO]]}, [], [RENO])


@pytest.mark.parametrize("title", [
    "Included and excluded facilities", "Note: excluded sites are listed in Appendix B", "Excluded sites (none)",
    "Scope 3 excluded for all facilities", "Facility list (excluded sites shown in grey)",
    "Location-based method; Scope 3 excluded", "Facilities (no sites excluded)", "Excluded sites: none",
    "Excluded emission sources", "Excluded sites (see tab 2)", "Sites excluded from Scope 3", "Excluded sites and sources",
    "Excluded sites 2023", "Acme Foods GHG inventory 2025",
])
def test_any_other_title_or_sheet_name_excludes_nothing(title: str) -> None:
    check({"Sites": [[title], H, K, R]}, [KENT, RENO], [])
    check({"Sites": [[title], [], H, K, R]}, [KENT, RENO], [])
    check({title: [H, K, R]}, [KENT, RENO], [])


@pytest.mark.parametrize("after", [
    [[], H, K], [H, K], [["Operating facilities"], H, K],
    [[], ["Included sites"], H, K], [[], ["Facility list"], H, K],
])
def test_an_excluded_section_ends_at_a_blank_row_a_one_cell_row_or_a_new_header(after: Rows) -> None:
    check({"Sites": [["Excluded sites"], H, R, *after]}, [KENT], [RENO])


def test_nobody_is_left_out_while_a_row_is_unread() -> None:
    check({"Sites": [["Excluded sites"], H, R, ["Operating facilities"]]}, [RENO], [], 1)
    check({"Sites": [["Excluded sites"], H, R, ["Operating facilities"], K]}, ["Operating facilities", KENT], [RENO])  # a full row follows
    status = [[*H, "Status"], [*K, "Included"], [*R, "Excluded"]]
    check({"Sites": status}, [KENT], [RENO])
    check({"Sites": status, "Offices": [["Office", "Address"], ["Troy", "1 A St"]]}, [KENT, RENO], [], 2)


def test_a_table_not_directly_under_the_heading_is_not_its_table() -> None:
    check({"Sites": [["Excluded sites"], ["As of December 2025"], H, K]}, [], [KENT])  # a note between them changes nothing
    check({"Sites": [["Excluded sites"], ["As of Right Mall"], H, K]}, [KENT], [], 1)
    check({"Sites": [["Excluded sites"], [], H, K]}, [KENT], [])
    check({"Sites": [H, K, ["Excluded sites"], ["North America"], R]}, [KENT, "North America", RENO], [], 1)


def test_when_the_documents_disagree_the_facility_stays() -> None:
    check({"Excluded sites": [[*H, "In scope?"], [*K, "Yes"], [*R, "No"]]}, [KENT], [RENO])
    check({"Excluded sites": [["Included sites"], H, K]}, [KENT], [])
    check({"Excluded sites": [["Quillfern Packaging 2025"], H, R]}, [], [RENO])
    check({"Sites": [[*H, "Status"], [*R, "Out of scope"]], "Meters": [[*H, "Meter number"], [*R, "M-1"]]}, [RENO], [])
    check({"Sites": [["Site name"], ["Reno site (excluded)"]]}, ["Reno site (excluded)"], [])  # not one of the three forms


# --- rows -------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("rows", "listed", "unread"), [
    ([H, K[:1], [RENO]], [KENT, RENO], 0),  # a list of names
    ([H, K, [RENO], B], [KENT, RENO, BOSTON], 0), ([H, [RENO], [], K], [RENO, KENT], 0),  # no address, and a full row follows
    ([H, K, [RENO]], [KENT], 1), ([H, K, [], [RENO]], [KENT], 1), ([H, K, [RENO], H, B], [KENT, BOSTON], 1),  # after the last one
    ([H, K[:1], [], ["Source: company records"]], [KENT], 1),
    ([H, K, [], [], R, B], [KENT, RENO, BOSTON], 0),
    ([H, K, [], [], [], [], R], [KENT, RENO], 0),
    ([H, K, ["Total Energies Terminal", "x"], ["Total Wine", "y"]], [KENT, "Total Energies Terminal", "Total Wine"], 0),
    ([H, K, ["1042", "x"], ["1043", "y"]], [KENT, "1042", "1043"], 0),
    ([H, K, ["Kent Total", "4 Hill Rd"], ["Average Joe Gym", "x"]], [KENT, "Kent Total", "Average Joe Gym"], 0),
    ([H, K, [], ["Source: company records"], ["Prepared by J. Smith"], ["* leased"]], [KENT], 3),
    ([H, K, ["", "9 Port Way"], ["N/A", "9 Port Way"]], [KENT], 2),  # an address with no name
    ([H, K, ["N/A"], ["Excluded sites"], R], [KENT, RENO], 2),
    ([H, K, ["Fugitive emissions excluded"]], [KENT], 1),
    ([H, K, ["Excluded sites: Reno Depot"]], [KENT], 1),
    ([H, K, ["Out of scope"]], [KENT], 1),
    ([H, K, ["Excluded sites", "None"], R], [KENT, RENO], 1),
    ([H, K, ["Reno was sold in 2024"]], [KENT], 1),
    ([H, K, [], ["Month", "Usage"], ["January", "100"]], [KENT], 2),  # another table
    ([H, K, [], ["Site", "Month", "Therms"], ["Kent", "Jan", "100"]], [KENT], 2),
])
def test_every_row_of_a_table_is_read_or_counted(rows: Rows, listed: list[str], unread: int) -> None:
    check({"Inventory": rows}, listed, [], unread)


@pytest.mark.parametrize("name", [
    "Subtotal - West", "West subtotal", "Corporate total",
    "Total facilities", "Total sites: 12", "Total number of sites", "TOTAL (all sites)", "Average", "Count", "Sum",
    "N/A", "TBD", "-", "None", "Various", "See notes", "Confidential", "Copyright 2025 Acme",
])
def test_a_sum_or_a_placeholder_is_not_a_facility_and_is_counted(name: str) -> None:
    check({"Sites": [[*H, "Sq ft"], [*K, "10"], [name, "", "10"], [name], [*R, "5"]]}, [KENT, RENO], [], 2)


@pytest.mark.parametrize("name", ["Total", "Totals", "Grand total", "Subtotal", "Sub-total", "TOTAL:"])
def test_a_plain_total_is_skipped(name: str) -> None:
    check({"Sites": [[*H, "Sq ft"], [*K, "10"], [name, "", "10"], [name], ["", name, "10"], [*R, "5"]]}, [KENT, RENO], [])
    check({"Sites": [H, [name, "1 A St"]]}, [], [], 1)


# --- ids and names ---------------------------------------------------------------------------------------------------
def ids_of(rows: Rows, existing: list[dict[str, Any]]) -> dict[str, str]:
    return {f["name"]: f["facilityId"] for f in read({"Sites": rows}, existing)["facilities"]}


def test_a_stored_facility_with_no_id_keeps_the_anchor_its_placements_are_under() -> None:
    old = {"name": KENT}
    assert ids_of([H, K], [old]) == {KENT: facility_anchor_id(old)} == {KENT: "name-kent-cannery"}


def test_a_new_facility_never_takes_an_existing_id() -> None:
    north, south = (f"Acme Foods International Distribution Center {s}" for s in ("North", "South"))
    for stored in ("facility-acme-foods-international-distribution-ce", ids_of([H, [north, "x"]], [])[north]):
        found = ids_of([H, [south, "x"]], [{"facilityId": stored, "name": north}])
        assert found[south] != stored
    assert ids_of([H, ["Reno", "x"]], [{"facilityId": "facility-reno", "name": RENO}])["Reno"] != "facility-reno"
    both = ids_of([H, ["Reno", "x"], R], [{"facilityId": "facility-reno", "name": RENO}])
    assert both[RENO] == "facility-reno" and both["Reno"] != "facility-reno"


def test_new_ids_do_not_depend_on_the_order_of_the_rows() -> None:
    names = ["Reno", "Reno!", "Acme Foods International Distribution Center North",
             "Acme Foods International Distribution Center South", "日本工場"]
    rows = [[n, "x"] for n in names]
    forward, back = ids_of([H, *rows], []), ids_of([H, *rows[::-1]], [])
    assert forward == back and len(set(forward.values())) == len(names)


def test_a_match_by_the_documents_name_comes_before_one_by_the_edited_name() -> None:
    old = {"facilityId": "F1", "name": "Kent Plant", "listKey": "kent cannery", "gridRegion": "NWPP"}
    found = read({"Sites": [H, ["Kent Plant", "b"], K]}, [old])["facilities"]
    assert [(f["facilityId"], f["listKey"]) for f in found] == [
        ("facility-kent-plant", "kent plant @@ b"), ("F1", "kent cannery @@ 12 dock rd")]
    assert "gridRegion" not in found[0] and found[1]["gridRegion"] == "NWPP"


def test_a_name_the_reviewer_edited_stays_when_the_documents_change() -> None:
    old = [{"facilityId": "F1", "name": "Kent Main", "listKey": "kent cannery"},
           {"facilityId": "F2", "name": "reno depot", "listKey": "reno depot"}]
    found = read({"Sites": [H, [KENT, "new address"], R]}, old)["facilities"]
    assert [(f["facilityId"], f["name"], f["listKey"]) for f in found] == [
        ("F1", "Kent Main", "kent cannery @@ new address"), ("F2", RENO, "reno depot @@ 9 port way")]


# --- size and state ----------------------------------------------------------------------------------------------------
def long_list(count: int, filler: str = "") -> dict[str, Any]:
    head = [*H, "Account number", "Meter number"]
    rows = [[f"Riverside Distribution Center {i}", f"{i} Industrial Parkway, Springfield, IL 62701{filler}",
             "; ".join(f"4417-2290-{i}-{n}" for n in range(6)), "; ".join(f"M-88231-{i}-{n}" for n in range(6))]
            for i in range(count)]
    return read({"Sites": [head, *rows]})


def test_500_facilities_with_several_numbers_fit_and_a_longer_list_is_never_cut() -> None:
    found = long_list(500)
    assert len(found["facilities"]) == 500
    assert len(json.dumps(found["facilities"])) < facility_list.MAX_LIST_BYTES
    assert 2 * facility_list.MAX_LIST_BYTES + 100_000 < 1_000_000  # the list and a draft fit the proxy's 1 MB body
    over = long_list(1500)["facilities"]
    assert len(over) == 1500 and facility_list.size_of(over) > facility_list.MAX_LIST_BYTES  # whole, never cut


def test_an_accepted_list_stands_while_the_documents_are_gone() -> None:
    now = read({"Sites": [H, K]})
    nothing = facility_list.suggest([], [], [])
    accepted = {"facilityList": {"signature": now["signature"]}}
    changed = {"facilityList": {"signature": "older"}}
    assert facility_list.state_of(now, {}) == "pending" and facility_list.state_of(nothing, {}) == "none"
    assert facility_list.state_of(now, accepted) == "accepted" and facility_list.state_of(now, changed) == "pending"
    assert facility_list.state_of(nothing, changed) == "accepted"


@pytest.mark.parametrize(("document_id", "is_list", "held"), [("gave", False, True), ("new", True, True), ("other", False, False)])
def test_only_a_facility_list_or_a_file_that_gave_facilities_holds_back_an_updated_list(
        document_id: str, is_list: bool, held: bool) -> None:
    now = {**read({"Sites": [H, K]}),
           "unread_documents": [{"document_id": document_id, "file_name": "Sites.xlsx", "is_list": is_list}]}
    seen = facility_list.view(now, {"facilityList": {"signature": "older", "documents": ["gave"]}})
    assert seen["state"] == ("accepted" if held else "pending")
    assert (seen["blocked_by"], seen["unread_documents"]) == ((["Sites.xlsx"], []) if held else ([], ["Sites.xlsx"]))
    first = facility_list.view(now, {})  # nothing accepted yet: the file is named, the list can be accepted
    assert (first["state"], first["blocked_by"], first["unread_documents"]) == ("pending", [], ["Sites.xlsx"])


@pytest.mark.parametrize(("share", "expected"), [(50, 40.0), (0, 0), (100, 100), (None, None)])
def test_a_share_that_was_the_joint_ventures_follows_a_change_in_the_document(share: Any, expected: Any) -> None:
    old = {"facilityId": "F1", "name": KENT, "jointVenturePct": 50.0, "sharePct": 50,
           **({} if share is None else {"controlShare": {"approach": "Financial Control", "pct": share}})}
    found = read({"Sites": [[*H, "Ownership %"], [*K, "40%"]]}, [old])["facilities"][0]
    assert found["jointVenturePct"] == 40.0 and (found.get("controlShare") or {}).get("pct") == expected
    assert found["sharePct"] == 50  # the Equity Share % is the reviewer's own


# --- what the reviewer did stays ---------------------------------------------------------------------------------------
def after(settings: dict[str, Any], sheets: dict[str, Rows], **more: Any) -> dict[str, Any]:
    grid = Grid()
    for sheet, rows in sheets.items():
        for r, row in enumerate(rows, start=1):
            for c, text in enumerate(row, start=1):
                grid.add(sheet, r, c, text)
    return facility_list.suggest([], facility_tables.from_grid(grid, "doc-1", "Inventory.xlsx", OURS),
                                 **facility_list.reviewer_of(settings), **more)


ADDED = {"facilityId": "new-1", "name": "Troy Office", "added": True, "sharePct": 50}
FULL: dict[str, Rows] = {"Sites": [H, K, R, B]}


@pytest.mark.parametrize("where", ["facilities", "facilityDraft"])
def test_an_added_and_a_renamed_facility_survive_and_a_removed_one_stays_out(where: str) -> None:
    mine = [{"facilityId": "F1", "name": "Kent Main", "listKey": "kent cannery"}, ADDED]
    settings: dict[str, Any] = (
        {"facilities": mine, "facilityList": {"signature": "s", "removed": ["reno depot"]}} if where == "facilities" else
        {"facilities": [{"facilityId": "F2", "name": RENO, "listKey": "reno depot"}],
         "facilityDraft": {"signature": "s", "facilities": mine, "removed": ["reno depot"]}})
    found = after(settings, FULL)
    assert [(f["facilityId"], f["name"]) for f in found["facilities"]] == [
        ("F1", "Kent Main"), ("facility-boston-office", BOSTON), ("new-1", "Troy Office")]
    assert found["removed"] == ["reno depot"] and found["facilities"][2] == ADDED
    assert found["signature"] == read(FULL)["signature"]  # what the reviewer did is not the documents'


def test_an_added_facility_the_documents_list_later_is_one_facility_and_keeps_its_id() -> None:
    found = after({"facilities": [{**ADDED, "name": "boston office"}]}, FULL)["facilities"]
    assert [(f["facilityId"], f["name"]) for f in found][2] == ("new-1", BOSTON) and len(found) == 3
    again = after({"facilities": found}, {"Sites": [H, K]})["facilities"]  # and stays when they list it no more
    assert [f["name"] for f in again] == [KENT, BOSTON]


def test_a_removed_facility_added_again_by_hand_is_in_the_list() -> None:
    settings = {"facilities": [{**ADDED, "name": RENO}], "facilityList": {"signature": "s", "removed": ["reno depot"]}}
    assert [f["facilityId"] for f in after(settings, FULL)["facilities"] if f["name"] == RENO] == ["new-1"]


@pytest.mark.parametrize("draft", [False, True])
def test_an_accepted_facility_the_documents_stop_listing_stays_until_it_is_removed(draft: bool) -> None:
    accepted = [{"facilityId": "F1", "name": KENT, "listKey": "kent cannery"},
                {"facilityId": "F2", "name": "Reno Main", "listKey": "reno depot", "sharePct": 40}]
    settings: dict[str, Any] = {"facilities": accepted, "facilityList": {"signature": "s"}}
    if draft:
        settings["facilityDraft"] = {"signature": "older", "facilities": accepted[:1]}
    sheets: dict[str, Rows] = {"Sites": [H, K, B]}
    found = after(settings, sheets)
    assert [f["name"] for f in found["facilities"]] == [KENT, BOSTON, "Reno Main"] and found["facilities"][2] == accepted[1]
    assert found["signature"] == read(sheets)["signature"] and facility_list.state_of(found, settings) == "pending"
    gone = {**settings, "facilityDraft": {"signature": found["signature"], "facilities": found["facilities"][:2], "removed": ["reno depot"]}}
    assert [f["name"] for f in after(gone, sheets)["facilities"]] == [KENT, BOSTON]
    out = {"Sites": [[*H, "Status"], [*K, "Included"], [*R, "Excluded"]]}  # one the documents now leave out is named there
    assert names_of(after({k: v for k, v in settings.items() if k != "facilityDraft"}, out)) == ([KENT], [RENO])


def test_a_facility_typed_in_and_accepted_before_the_lists_stays_and_can_be_removed() -> None:
    typed = {"facilityId": "F9", "name": "Typed in"}
    settings = {"facilities": [typed], "facilityShares": {"shares": {facility_anchor_id(typed): 100}}}
    found = after(settings, {"Sites": [H, K]})["facilities"]
    assert [f["name"] for f in found] == [KENT, "Typed in"] and found[1]["listKey"] == "typed in"
    draft = {"signature": "s", "facilities": found[:1], "removed": ["typed in"]}
    assert [f["name"] for f in after({**settings, "facilityDraft": draft}, {"Sites": [H, K]})["facilities"]] == [KENT]


def names_of(found: dict[str, Any]) -> tuple[list[str], list[str]]:
    return [f["name"] for f in found["facilities"]], [e["name"] for e in found["excluded"]]


@pytest.mark.parametrize("where", ["facilities", "facilityDraft"])
def test_an_added_facility_a_document_excludes_is_in_the_list_and_not_in_the_exclusions(where: str) -> None:
    sheets: dict[str, Rows] = {"Sites": [[*H, "Status"], [*K, "Included"], [*R, "Excluded"]]}
    mine = {**ADDED, "name": RENO}
    settings: dict[str, Any] = {"facilities": [mine]} if where == "facilities" else {"facilityDraft": {"signature": "s", "facilities": [mine]}}
    for exclusions in (None, RENO):
        found = after(settings, sheets, exclusions=exclusions)
        assert names_of(found) == ([KENT, RENO], []) and found["facilities"][1]["facilityId"] == "new-1"
        assert found["signature"] == after({}, sheets, exclusions=exclusions)["signature"]  # not the documents' doing
    assert names_of(after({}, sheets)) == ([KENT], [RENO])


def test_a_region_chosen_earlier_by_name_becomes_the_facilitys_own_in_the_companys_list() -> None:
    typed = [{"facilityId": "F1", "name": "KENT CANNERY"}, {"facilityId": "F2", "name": RENO, "gridRegion": "RFCE"},
             {"facilityId": "F3", "name": BOSTON}]
    settings = {"facilities": typed, "recalculation": {
        "grid_regions": {"KENT CANNERY": "NWPP", RENO: "NYUP", BOSTON: "not a region"}}}
    found = after(settings, FULL)["facilities"]
    assert [(f["facilityId"], f["name"], f.get("gridRegion")) for f in found] == [
        ("F1", KENT, "NWPP"), ("F2", RENO, "RFCE"), ("F3", BOSTON, None)]


def test_facilities_typed_before_the_list_are_replaced_by_it() -> None:
    assert [f["name"] for f in after({"facilities": [{"facilityId": "F9", "name": "Typed in"}]}, FULL)["facilities"]] == [KENT, RENO, BOSTON]


def test_a_facility_is_left_out_only_when_the_exclusions_item_names_it() -> None:
    sheets = {"Sites": [[*H, "Status"], ["Kent", "a", "Excluded"], ["Kent Plant", "b", "Excluded"], [*B, "Included"]]}
    def out(text: str | None) -> list[str]:
        return [e["name"] for e in after({}, sheets, exclusions=text)["excluded"]]
    assert out(None) == ["Kent", "Kent Plant"] == out("Kent (sold); KENT  plant") == out("Kent (sold; closed);Kent Plant")
    assert out("Troy; Kent Plant (sold)") == ["Kent Plant"] and out("None") == out("") == []
    for text in ("None. Kent is included in full.", "None. Kent", "We leave out Kent Plant.", "Kent and Kent Plant", "Not Kent",
                 "Kent is included; Kent Plant too"):
        assert out(text) == [], text


@pytest.mark.parametrize("entry", ["Reno Depot (still counted)", "Reno Depot (included in full)", "Reno Depot (not excluded)",
                                   "reno depot (sold, but we run it)", "Reno Depot ()", "Reno Depot (landlord pays)"])
def test_an_exclusion_with_a_reason_we_do_not_know_keeps_the_facility_and_is_unread(entry: str) -> None:
    sheets = {"Sites": [[*H, "Status"], [*K, "Excluded"], [*R, "Excluded"], [*B, "Included"]]}
    found = after({}, sheets, exclusions=f"Kent Cannery (sold); {entry}")
    assert names_of(found) == ([KENT, RENO, BOSTON], [])  # nobody is left out while something is unread
    assert (found["unread"], found["unread_rows"]) == (1, [{"file_name": None, "count": 1, "rows": [entry]}])
    for reason in ("sold", "Closed in 2024.", "leased out", "not controlled", "sold; closed"):
        assert names_of(after({}, sheets, exclusions=f"Reno Depot ({reason})")) == ([KENT, BOSTON], [RENO])


def test_exclusions_written_as_sentences_leave_out_the_facility_they_explain() -> None:
    """Sustentra's AI writes the item as the company's own sentence (PRO-142)."""

    sheets = {"Sites": [[*H, "Status"], ["Kent", "a", "Excluded"], ["Kent Plant", "b", "Excluded"], [*B, "Included"]]}
    def out(text: str) -> list[str]:
        return [e["name"] for e in after({}, sheets, exclusions=text)["excluded"]]
    leased = "Kent Plant is leased to a tenant that controls its operations"
    for text in (leased, f"{leased}.", f"The {leased} and is excluded.", f"{leased} and is out of scope.",
                 "Kent Plant is outside the organizational boundary and is not included.", f"Troy (sold); {leased}"):
        assert out(text) == ["Kent Plant"], text
    assert out(f"{leased}. Kent was closed before the reporting year.") == out(f"Kent (sold); {leased}") == ["Kent", "Kent Plant"]
    for text in (f"{leased}, but its boiler is included.", f"{leased}. Its boiler is included.", f"{leased} from June 2025.",
                 "Kent Plant is leased to a tenant, and we run it.", "Kent Plant is not leased to a tenant.",
                 "Kent Plant is leased to a tenant that controls its operations and is included.", f"Half of {leased}.",
                 # another part that contradicts it, or that we cannot read and names the site
                 f"{leased}; but it is still counted.", f"{leased}; its boiler is included.", f"{leased}; Kent Plant is not excluded.",
                 f"Included: Kent Plant; {leased}."):
        assert out(text) == [], text


def test_exclusions_that_do_not_name_a_facility_leave_it_in() -> None:
    sheets = {"Sites": [[*H, "Status"], ["Kent", "a", "Excluded"], ["Kent Plant", "b", "Excluded"], [*B, "Included"]]}
    listed = after({}, sheets, exclusions="None")
    assert [f["name"] for f in listed["facilities"]] == ["Kent", "Kent Plant", BOSTON]
    assert listed["signature"] != after({}, sheets)["signature"]  # an accepted list without them is suggested again


def test_excluded_facilities_that_do_not_fit_the_exclusions_item_stay_in_the_list() -> None:
    rows = [[f"Riverside Distribution Center {i}", "x", "Excluded"] for i in range(200)]
    found = after({}, {"Sites": [[*H, "Status"], *rows]})
    assert len(facility_list.excluded_text(found["excluded"])) <= 2000
    assert found["excluded"] and len(found["excluded"]) + len(found["facilities"]) == 200


# --- saves ------------------------------------------------------------------------------------------------------------
LISTED = [{"facilityId": "F1", "name": KENT, "listKey": "kent cannery", "gridRegion": "NWPP"},
          {"facilityId": "F2", "name": RENO, "listKey": "reno depot"}]
STORED = {"facilities": LISTED, "facilityList": {"signature": "s1", "at": "t"},
          "facilityDraft": {"signature": "s2", "facilities": []}}
REV = facility_list.rev_of(STORED)


def test_the_version_changes_with_the_list_the_draft_and_the_accept() -> None:
    others = ({"facilities": LISTED[:1]}, {"facilityDraft": None}, {"facilityList": {"signature": "s1", "at": "later"}})
    assert len({REV, *(facility_list.rev_of({**STORED, **other}) for other in others)}) == 4
    assert facility_list.rev_of({**STORED, "regulation": "x", "facilityShares": {}}) == REV  # nothing else is its business


def test_a_save_that_does_not_send_the_facility_list_leaves_it() -> None:
    for made_from in (None, "old", REV):
        assert facility_list.merge_save({"regulation": "x"}, STORED, made_from) == ({"regulation": "x", **STORED}, False)
        assert facility_list.merge_save({"facilities": LISTED}, STORED, made_from) == (STORED, False)  # nothing changed


@pytest.mark.parametrize("stored", [STORED, {"facilities": LISTED}, {"facilities": LISTED, "facilityDraft": STORED["facilityDraft"]}, {}])
@pytest.mark.parametrize("sent", [{"facilities": LISTED[:1]}, {"facilityDraft": {"signature": "s2", "facilities": LISTED[:1]}}])
def test_a_change_made_from_an_older_version_is_not_taken(stored: dict[str, Any], sent: dict[str, Any]) -> None:
    for made_from in (None, "old"):
        assert facility_list.merge_save({"regulation": "x", **sent}, stored, made_from) == ({"regulation": "x", **stored}, True)
    out, missed = facility_list.merge_save(sent, stored, facility_list.rev_of(stored))
    assert missed is False and {k: out[k] for k in sent} == sent
    assert facility_list.rev_of(out) != facility_list.rev_of(stored)  # so a second tab's save is then refused


def test_an_accepted_list_is_edited_whole_and_remembers_what_was_removed() -> None:
    renamed = [{"facilityId": "F1", "name": "Kent Main", "gridRegion": "NWPP"}, ADDED]
    out, _ = facility_list.merge_save({"facilities": renamed}, STORED, REV)
    assert out["facilities"] == [{**LISTED[0], "name": "Kent Main"}, ADDED]
    assert out["facilityList"] == {"signature": "s1", "at": "t", "removed": ["reno depot"]}
    back, _ = facility_list.merge_save({"facilities": [*out["facilities"], LISTED[1]]}, out, facility_list.rev_of(out))
    assert back["facilityList"]["removed"] == []


def test_a_facility_from_before_the_lists_that_is_renamed_keeps_its_place_in_the_companys_list() -> None:
    stored = {"facilities": [{"facilityId": "F1", "name": KENT}]}
    out, _ = facility_list.merge_save({"facilities": [{"facilityId": "F1", "name": "Kent M"}]}, stored, facility_list.rev_of(stored))
    out, _ = facility_list.merge_save({"facilities": [{"facilityId": "F1", "name": "Kent Main"}]}, out, facility_list.rev_of(out))
    assert out["facilities"] == [{"facilityId": "F1", "name": "Kent Main", "listKey": "kent cannery"}]
    assert after(out, FULL)["facilities"][0]["name"] == "Kent Main"


def test_an_empty_list_clears_the_facilities() -> None:
    stored = {"facilities": LISTED}
    assert facility_list.merge_save({"facilities": []}, stored, facility_list.rev_of(stored)) == ({"facilities": []}, False)
