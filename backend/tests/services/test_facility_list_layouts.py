"""PRO-121: the layouts a company's facility list comes in. A facility is left out only when the document clearly says so
about it and the whole inventory; everything unclear stays in the list, and nothing disappears without being counted."""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.services import facility_list
from backend.app.services.calculation_lines import facility_anchor_id
from backend.app.services.company_column.grid import Grid

H, K, R = ["Site", "Address"], ["Kent Cannery", "12 Dock Rd"], ["Reno Depot", "9 Port Way"]
B = ["Boston Office", "1 State St"]
KENT, RENO, BOSTON = "Kent Cannery", "Reno Depot", "Boston Office"
Rows = list[list[str]]


def read(sheets: dict[str, Rows], existing: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    grid = Grid()
    for sheet, rows in sheets.items():
        for r, row in enumerate(rows, start=1):
            for c, text in enumerate(row, start=1):
                if text:
                    grid.add(sheet, r, c, text)
    return facility_list.suggest([], facility_list.from_grid(grid, "doc-1", "Inventory.xlsx"), [], existing or [])


def check(sheets: dict[str, Rows], listed: list[str], excluded: list[str], unread: int = 0) -> None:
    found = read(sheets)
    assert ([f["name"] for f in found["facilities"]], [e["name"] for e in found["excluded"]], found["unread"]) == (
        listed, excluded, unread)


@pytest.mark.parametrize(("header", "kent", "reno"), [
    ("Status", "Active", "Out of scope"), ("Status", "Active", "Not in scope"), ("Status", "Active", "Excluded"),
    ("Status", "Active", "Out of scope - sold 2024"), ("Status", "Active", "Excluded (leased out)"),
    ("Status", "Included", "Excluded: closed in 2023"), ("Status", "In scope", "Not included, tenant controlled"),
    ("Status", "In scope", "Excluded from the organizational boundary"), ("Status", "In scope", "Outside the boundary."),
    ("Status", "In scope", "Not in the GHG inventory"), ("Status", "In scope", "Excluded because sold"),
    ("Scope status", "In scope", "Out of scope"), ("Scope status", "In", "Out"), ("Boundary status", "In", "Out"),
    ("Inventory status", "Included", "Excluded"), ("Organizational boundary status", "Included", "Excluded"),
    ("In scope?", "Yes", "No"), ("In-scope? (Y/N)", "Y", "N"), ("In scope?", "TRUE", "FALSE"),
    ("In scope?", "Yes", "No - sold in 2024"), ("In/out of scope", "In", "Out"),
    ("Scope", "Yes", "No"), ("Included?", "Yes", "No"), ("Included (Yes/No)", "Yes", "No"),
    ("In boundary?", "Yes", "No"), ("Included in organizational boundary?", "Yes", "No"),
    ("Included in inventory", "Yes", "No"), ("Excluded?", "No", "Yes"), ("Excluded", "", "Yes"),
    ("Out of scope?", "No", "Yes"), ("Exclusion status", "Included", "Excluded"),
    ("Excluded from the inventory?", "No", "Yes - divested"),
])
def test_a_clear_status_leaves_the_facility_out(header: str, kent: str, reno: str) -> None:
    check({"Sites": [[*H, header], [*K, kent], [*R, reno]]}, [KENT], [RENO])


@pytest.mark.parametrize(("header", "reno"), [
    # about one scope, one year, an audit or a lease
    ("Scope 3", "Excluded"), ("Scope 3 status", "Excluded"), ("Included in Scope 3?", "No"), ("In scope 3?", "No"),
    ("Excluded from Scope 3?", "Yes"), ("In scope 1?", "No"), ("Included in 2024 inventory?", "No"),
    ("Utilities included in rent?", "No"), ("Audit scope", "Not included"), ("Pilot programme", "Not included"),
    ("Site visit scope", "Out of scope"), ("Notes", "Excluded"),
    # not clear about the facility as a whole
    ("Status", "Excluded from Scope 3"), ("Status", "Excluded (Scope 3 only)"), ("Status", "Excluded Scope 3 sources"),
    ("Status", "Not in scope 3"), ("Status", "Emergency generator excluded"), ("Status", "Excluded (generator only)"),
    ("Status", "Excluded - natural gas"), ("Status", "Partially excluded"), ("Status", "Not included in the pilot"),
    ("Status", "Excluded until 2026"), ("Status", "Excluded (FY2023)"), ("Status", "Out of scope?"),
    ("Status", "Excluded (to be confirmed)"), ("Status", "Excluded, included under Kent"), ("Status", "Not excluded"),
    ("Status", "Closed"), ("Status", "No"), ("Status", "Out"), ("In scope?", "N/A"), ("In scope?", "TBC"),
    ("In scope?", ""), ("In scope?", "No longer leased"), ("Excluded?", "No"), ("Excluded?", "FALSE"),
])
def test_a_status_about_something_else_or_unclear_keeps_the_facility(header: str, reno: str) -> None:
    check({"Sites": [[*H, header], [*K, ""], [*R, reno]]}, [KENT, RENO], [])


@pytest.mark.parametrize(("headers", "values"), [
    (["Scope 1", "Scope 2", "Scope 3"], ["Included", "Included", "Excluded"]),
    (["In scope?", "Scope 3 status"], ["Yes", "Excluded"]),
    (["Status", "In scope?"], ["Excluded", "Yes"]),
    (["Scope 1", "Status"], ["Included", "Excluded"]),
    (["Status", "Included in 2024 inventory?"], ["Out of scope", "Yes"]),
    (["Scope", "Status"], ["Scope 3", "Excluded"]),  # the row is about Scope 3
    (["Emission source", "Status"], ["Diesel generator", "Excluded"]),  # the status is the source's
])
def test_any_in_on_the_row_wins_and_a_row_about_one_scope_or_source_excludes_nothing(
        headers: list[str], values: list[str]) -> None:
    check({"Sites": [[*H, *headers], [*R, *values]]}, [RENO], [])


def test_a_group_header_about_one_scope_does_not_exclude() -> None:
    sub = [*H, "Included?", "Reason"]
    check({"Sites": [["", "", "Scope 3", ""], sub, [*R, "No", "Not relevant"]]}, [RENO], [])
    check({"Sites": [["", "", "Boundary", ""], sub, [*R, "No", "Sold"]]}, [], [RENO])
    check({"Scope 3 sites": [[*H, "Status"], [*R, "Excluded"]]}, [RENO], [])
    check({"Scope 1 & 2 sites": [[*H, "Status"], [*R, "Excluded"]]}, [], [RENO])


@pytest.mark.parametrize("title", [
    "Included and excluded facilities", "Note: excluded sites are listed in Appendix B",
    "Scope 3 excluded for all facilities", "Facility list (excluded sites shown in grey)",
    "Location-based method; Scope 3 excluded", "Facilities (no sites excluded)", "Excluded sites: none",
    "Excluded emission sources", "Excluded sites (see Appendix B)", "Sites excluded from Scope 3", "Excluded sites and sources",
    "Acme Foods GHG inventory 2025",
])
def test_a_title_that_is_not_only_about_excluded_sites_excludes_nothing(title: str) -> None:
    check({"Sites": [[title], H, K, R]}, [KENT, RENO], [])
    check({"Sites": [[title], [], H, K, R]}, [KENT, RENO], [])


@pytest.mark.parametrize("sheet", ["Included & Excluded Sites", "Sites incl. excluded sources", "Excluded sources",
                                   "Sites excluded from Scope 3", "Facilities"])
def test_a_sheet_name_that_is_not_only_about_excluded_sites_excludes_nothing(sheet: str) -> None:
    check({sheet: [H, K, R]}, [KENT, RENO], [])


@pytest.mark.parametrize("name", [
    "Excluded sites", "Excluded facilities", "Out of scope", "Out-of-scope sites", "EXCLUDED SITES:", "Excluded sites (2)",
    "Sites excluded from the organizational boundary", "Facilities not in scope", "Excluded sites (sold or leased out)",
    "Table 3: Excluded facilities", "2. Excluded sites", "Excluded",
])
def test_a_heading_or_sheet_only_about_excluded_sites_leaves_its_table_out(name: str) -> None:
    check({"Sites": [H, K, [], [name], H, R]}, [KENT], [RENO])
    check({"Sites": [H, K, [name], R]}, [KENT], [RENO])  # no blank row, no header of its own
    check({"Sites": [H, K, [], [name], [], R]}, [KENT], [RENO])
    check({"Sites": [[name], H, R, [], H, K]}, [KENT], [RENO])
    check({"Sites": [H, K], name: [H, R]}, [KENT], [RENO])


@pytest.mark.parametrize("heading", ["Operating facilities", "Facility list", "Active sites", "In-scope sites",
                                     "Included sites", "European sites", "Acme Foods", "Leased buildings"])
def test_an_excluded_section_ends_at_the_next_heading(heading: str) -> None:
    check({"Sites": [["Excluded sites"], H, R, [], [heading], H, K]}, [KENT], [RENO],
          unread=1 if heading in ("Acme Foods", "European sites") else 0)  # it could be a facility


def test_an_excluded_section_ends_at_a_heading_with_no_header_a_gap_or_a_new_header() -> None:
    check({"Sites": [["Excluded sites"], H, R, [], ["Operating facilities"], K]}, [KENT], [RENO])
    check({"Sites": [["Excluded sites"], H, R, [], [], K]}, [KENT], [RENO])
    check({"Sites": [["Excluded sites"], H, R, [], H, K]}, [KENT], [RENO])
    check({"Sites": [["Excluded sites"], ["As of December 2025"], H, K]}, [KENT], [])  # not directly under it
    check({"Sites": [["Excluded sites"], [], [], [], H, K]}, [KENT], [])


def test_the_sheet_and_the_row_or_heading_disagree() -> None:
    check({"Excluded sites": [[*H, "In scope?"], [*K, "Yes"], [*R, "No"]]}, [KENT], [RENO])
    check({"Excluded sites": [["Included sites"], H, K]}, [KENT], [])
    check({"Excluded sites": [["Acme Foods 2025"], H, R]}, [], [RENO])
    check({"Sites": [[*H, "Status"], [*R, "Out of scope"]], "Meters": [[*H, "Meter number"], [*R, "M-1"]]}, [RENO], [])


@pytest.mark.parametrize(("rows", "listed", "excluded", "unread"), [
    ([H, K, [RENO]], [KENT, RENO], [], 0),  # only a name
    ([H, K, [], [RENO]], [KENT, RENO], [], 0),
    ([H, K, [], [], R, B], [KENT, RENO, BOSTON], [], 0),
    ([H, K, [], [], [], [], R], [KENT, RENO], [], 0),
    ([H, K, ["Total Energies Terminal", "x"], ["Total Wine"]], [KENT, "Total Energies Terminal", "Total Wine"], [], 0),
    ([H, K, ["1042", "x"], ["1043"]], [KENT, "1042", "1043"], [], 0),
    ([H, K, ["Total", "1 site"], ["Totals"], ["Grand total", "2"]], [KENT], [], 0),
    ([H, K, [], ["Source: company records"], ["Prepared by J. Smith"], ["* leased"]], [KENT], [], 0),
    ([H, K, ["", "9 Port Way"]], [KENT], [], 1),  # an address with no name
    ([H, K, ["Fugitive emissions excluded"], R], [KENT, RENO], [], 1),
    ([H, K, ["Excluded sites: Reno Depot"], B], [KENT, BOSTON], [], 1),
    ([H, K, ["Excluded sites", "None"], R], [KENT, RENO], [], 1),
    ([H, K, ["Reno was sold in 2024"], B], [KENT, BOSTON], [], 1),
    ([H, K, [], ["Month", "Usage"], ["January", "100"]], [KENT], [], 0),  # another table
    ([H, K, [], ["Site", "Month", "Therms"], ["Kent", "Jan", "100"]], [KENT], [], 0),
])
def test_every_row_of_a_table_is_read_or_counted(rows: Rows, listed: list[str], excluded: list[str], unread: int) -> None:
    check({"Inventory": rows}, listed, excluded, unread)


@pytest.mark.parametrize(("cell", "listed", "excluded"), [
    ("Reno site (excluded)", ["Kent"], ["Reno site"]), ("Reno site [out of scope]", ["Kent"], ["Reno site"]),
    ("Reno site - excluded", ["Kent"], ["Reno site"]), ("Reno site (excluded - sold)", ["Kent"], ["Reno site"]),
    ("Reno site (included)", ["Kent", "Reno site"], []),
    ("Reno site (excluded from Scope 3)", ["Kent", "Reno site (excluded from Scope 3)"], []),
    ("Reno site (leased)", ["Kent", "Reno site (leased)"], []), ("Reno - North", ["Kent", "Reno - North"], []),
])
def test_what_is_said_after_a_name(cell: str, listed: list[str], excluded: list[str]) -> None:
    check({"Sites": [["Site name"], ["Kent"], [cell]]}, listed, excluded)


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
    assert [(f["facilityId"], f["listKey"]) for f in found] == [("facility-kent-plant", "kent plant"), ("F1", "kent cannery")]
    assert "gridRegion" not in found[0] and found[1]["gridRegion"] == "NWPP"


def test_a_name_the_reviewer_edited_stays_when_the_documents_change() -> None:
    old = [{"facilityId": "F1", "name": "Kent Main", "listKey": "kent cannery"},
           {"facilityId": "F2", "name": "reno depot", "listKey": "reno depot"}]
    found = read({"Sites": [H, [KENT, "new address"], R]}, old)["facilities"]
    assert [(f["facilityId"], f["name"], f["listKey"]) for f in found] == [
        ("F1", "Kent Main", "kent cannery"), ("F2", RENO, "reno depot")]


# --- size and state ----------------------------------------------------------------------------------------------------
def long_list(count: int, filler: str = "") -> dict[str, Any]:
    head = [*H, "Account number", "Meter number"]
    rows = [[f"Riverside Distribution Center {i}", f"{i} Industrial Parkway, Springfield, IL 62701{filler}",
             "; ".join(f"4417-2290-{i}-{n}" for n in range(6)), "; ".join(f"M-88231-{i}-{n}" for n in range(6))]
            for i in range(count)]
    return read({"Sites": [head, *rows]})


def test_500_facilities_with_several_numbers_fit_and_a_list_over_the_limit_says_so() -> None:
    found = long_list(500)
    assert len(found["facilities"]) == 500 and found["too_large"] is False
    assert len(json.dumps(found["facilities"])) < facility_list.MAX_LIST_BYTES
    assert 2 * facility_list.MAX_LIST_BYTES + 100_000 < 1_000_000  # the list and a draft fit the proxy's 1 MB body
    over = long_list(1500)
    assert over["too_large"] is True and len(over["facilities"]) == 1500  # whole, never cut


def test_an_accepted_list_stands_while_the_documents_are_gone_or_unreadable() -> None:
    now = read({"Sites": [H, K]})
    nothing = facility_list.suggest([], [], [], [])
    names = facility_list.suggest([], [], [{**facility_list.from_entities({"entity:a": {"suggestion": {
        "value": {"facilities": ["Boston"], "included": "Yes"}}}})[0]}], [])
    accepted = {"facilityList": {"signature": now["signature"], "names_only": False}}
    changed = {"facilityList": {"signature": "older", "names_only": False}}
    assert facility_list.state_of(now, {}) == "pending" and facility_list.state_of(nothing, {}) == "none"
    assert facility_list.state_of(now, accepted) == "accepted" and facility_list.state_of(now, changed) == "pending"
    for left in (nothing, names, {**now, "unread_documents": 1}):
        assert facility_list.state_of(left, changed) == "accepted"
