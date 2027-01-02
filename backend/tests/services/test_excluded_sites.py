"""A site the accepted facility list leaves out counts at 0%, as a facility at 0% does (Claire, 24 Dec): its bills stay
on their line, marked, and are in no total. The list's Accept keeps the sites (``settings.facilityList.excluded``)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import consolidation_basis, facility_list, facility_tables, facility_undo
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _elec, _engagement, _gas, _own, _service
from backend.tests.services.test_facility_tables import grid

OPERATIONAL, FINANCIAL, EQUITY = "Operational Control", "Financial Control", "Equity Share"
KENT = {"facilityId": "F1", "name": "Kent Cannery", "address": "12 Dock Rd, Albany, NY 12207", "gridRegion": "NYUP"}
RENO = {"name": "Reno Depot", "address": "9 Port Way, Albany, NY 12207", "accounts": ["AC-900100"], "meters": ["M-778899"],
        "source": {"document_id": "d1", "file_name": "Facility list.xlsx"}}
OUTSIDE = "outside_consolidation_boundary"


def bill(mwh: float, name: str = "", address: str = "", **extra: str) -> dict[str, Any]:
    return {**_elec(mwh, name, address), **{k: (v, None) for k, v in extra.items()}}


def engagement(facilities: list[dict[str, Any]] | None = None, excluded: list[dict[str, Any]] | None = None,
               approach: str | None = OPERATIONAL) -> dict[str, Any]:
    facilities = [KENT] if facilities is None else facilities
    accepted = {"signature": "s", "documents": ["d1"], "removed": [],
                **({"excluded": excluded} if excluded else {})}
    out = _engagement(facilities=facilities, facilityList=accepted,
                      recalculation={"grid_regions": {k: "NYUP" for k in (
                          "Reno Depot", "Reno", "Reno Depot Annex", "Unnamed facility", "9 Port Way, Albany, NY 12207",
                          "19 Port Way, Albany, NY 12207")}})
    if approach:
        out[consolidation_basis.ATTACHED] = {
            "approach": approach, "entities": [], "control_shares": {},
            "facility_shares": {f["facilityId"]: 100.0 for f in facilities}, "facility_names": [], "mapping": {}}
    return out


def run(bills: list[dict[str, Any]], **given: Any) -> dict[str, Any]:
    store = FakeStore()
    for i, one in enumerate(bills):
        store.add_document(f"BILL-{i}", "CT-S2-ELEC", [one])
    return _service(store).recalculate(engagement(**given), _own)


def scope2(result: dict[str, Any], scope: str = "scope2_location") -> float:
    return (result["scope_totals"][scope] or {}).get("total_co2e", 0.0)


KENT_BILL = bill(500, "Kent Cannery")
MATCHED = {
    "account": bill(500, account_number="AC-900100"),
    "meter": bill(500, meter_number="M-778899"),
    "address": bill(500, address="9 Port Way, Albany, NY 12207"),
    "name": bill(500, "Reno Depot"),
}


@pytest.mark.parametrize("approach", [OPERATIONAL, FINANCIAL, EQUITY, None])
@pytest.mark.parametrize("by", sorted(MATCHED))
def test_a_bill_of_a_site_left_out_is_in_no_total(approach: str | None, by: str) -> None:
    alone = scope2(run([KENT_BILL], approach=approach))
    counted = run([KENT_BILL, MATCHED[by]], approach=approach)
    result = run([KENT_BILL, MATCHED[by]], excluded=[RENO], approach=approach)
    assert scope2(counted) == pytest.approx(alone if approach == EQUITY else 2 * alone)  # unlisted: no equity share
    assert scope2(result) == pytest.approx(alone)
    assert scope2(result, "scope2_market") == pytest.approx(alone)
    assert not [n for n in result["needs_input"] if n["kind"].startswith(("consolidated_share", "grid_region", "not_on"))]
    assert not [n for n in result["needs_input"] if "Reno" in str(n)]
    line, = [ln for ln in result["calculation_lines"] if ln["counts_toward"] == "purchased_energy"]
    assert line["consolidated_share_pct"] == pytest.approx(50.0) and not line["excluded_from_boundary"]


def test_a_line_with_only_bills_of_sites_left_out_is_marked() -> None:
    result = run([MATCHED["account"]], excluded=[RENO])
    line, = [ln for ln in result["calculation_lines"] if ln["counts_toward"] == "purchased_energy"]
    assert line["excluded_from_boundary"] and OUTSIDE in line["flags"] and line["consolidated_share_pct"] == 0.0
    assert scope2(result) == 0.0
    assert not [n for n in result["needs_input"] if n["kind"] != "reported_total"]


@pytest.mark.parametrize("one", [
    bill(500, "Reno Depot Annex"), bill(500, "Reno"), bill(500, account_number="AC-9001"),
    bill(500, address="19 Port Way, Albany, NY 12207"), bill(500, "Kent Cannery", account_number="AC-900100"),
])
def test_a_near_or_unclear_match_is_not_left_out(one: dict[str, Any]) -> None:
    assert scope2(run([one], excluded=[RENO])) == pytest.approx(scope2(run([one])))


def test_a_number_or_address_a_listed_facility_also_has_leaves_nothing_out() -> None:
    kent = {**KENT, "accountNumbers": ["AC-900100"]}
    one = bill(500, account_number="AC-900100")
    assert scope2(run([one], facilities=[kent], excluded=[RENO])) == pytest.approx(scope2(run([one], facilities=[kent])))
    shared = {**KENT, "address": RENO["address"]}
    at = bill(500, address=str(RENO["address"]))
    assert scope2(run([at], facilities=[shared], excluded=[RENO])) == pytest.approx(scope2(run([at], facilities=[shared])))


def test_a_site_in_the_list_counts_whatever_was_left_out_and_is_out_again_when_removed() -> None:
    reno = {"facilityId": "F2", "name": "Reno Depot", "gridRegion": "NYUP"}
    bills = [KENT_BILL, MATCHED["name"]]
    alone = scope2(run([KENT_BILL]))
    assert scope2(run(bills, excluded=[RENO])) == pytest.approx(alone)
    assert scope2(run(bills, facilities=[KENT, reno], excluded=[RENO])) == pytest.approx(2 * alone)
    assert scope2(run(bills, excluded=[RENO])) == pytest.approx(alone)


def test_a_steam_bill_has_its_own_line_marked_and_asks_nothing() -> None:
    store = FakeStore()
    store.add_document("STEAM", "CT-S2-THERMAL", [{
        "energy_type": ("steam", None), "activity_quantity": (100, "MMBtu"), "activity_unit": ("MMBtu", None),
        "facility_name": ("Reno Depot", None), "service_period_start": ("2025-01-01", None),
        "service_period_end": ("2025-12-31", None)}])
    result = _service(store).recalculate(engagement(excluded=[RENO]), _own)
    line, = [ln for ln in result["calculation_lines"] if ln["counts_toward"] == "steam"]
    assert line["excluded_from_boundary"] and OUTSIDE in line["flags"] and line["label"] == "Reno Depot"
    assert scope2(result) == 0.0
    assert not [n for n in result["needs_input"] if n["kind"] != "reported_total"]


def test_a_site_left_out_has_no_missing_month() -> None:
    months = [bill(5, "Reno Depot", service_period_start="2025-01-01", service_period_end="2025-01-31"),
              bill(5, "Reno Depot", service_period_start="2025-03-01", service_period_end="2025-03-31")]
    assert [c["trigger"] for c in run(months)["quality_checks"]] == ["missing_month"]
    assert run(months, excluded=[RENO])["quality_checks"] == []


def test_with_nothing_left_out_the_result_is_the_same() -> None:
    assert run([KENT_BILL, MATCHED["name"]]) == run([KENT_BILL, MATCHED["name"]], excluded=[])


def test_a_mark_typed_into_a_stored_facility_is_not_read() -> None:
    marked = {**KENT, "excludedSite": True}
    assert scope2(run([KENT_BILL], facilities=[marked])) == pytest.approx(scope2(run([KENT_BILL])))


# --- what the Accept keeps ------------------------------------------------------------------------------------------
def suggestion(*tables: list[list[str]], existing: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    rows = [row for i, table in enumerate(tables)
            for row in facility_tables.from_grid(grid({"Sites": table}), f"d{i}", "Facility list 2025.xlsx")]
    return facility_list.suggest([], rows, existing or [])


TABLE = [["Site", "Address", "Meter number", "Status"], ["Kent Cannery", "12 Dock Rd", "M-1", "Active"],
         ["Reno Depot", "9 Port Way", "M-2", "Excluded"]]


def test_the_accept_keeps_the_sites_left_out_and_the_next_one_replaces_them() -> None:
    found = suggestion(TABLE)
    record = facility_list.with_excluded({"signature": found["signature"]}, found, found["facilities"])
    assert [(s["name"], s["address"], s["meters"], s["source"]["document_id"]) for s in record["excluded"]] == [
        ("Reno Depot", "9 Port Way", ["M-2"], "d0")]
    added = [*found["facilities"], {"name": "Reno Depot", "added": True}]
    assert "excluded" not in facility_list.with_excluded(record, found, added)
    assert "excluded" not in facility_list.with_excluded(record, suggestion([TABLE[0], TABLE[1]]), [])


def test_two_workbooks_that_disagree_keep_the_site_in() -> None:
    other = [["Site", "Address", "Status"], ["Reno Depot", "9 Port Way", "Active"]]
    assert suggestion(TABLE, other)["excluded"] == []


def test_undo_gives_the_sites_back_even_after_a_removal_was_saved() -> None:
    before = {"facilityList": {"signature": "a", "removed": []}}
    after = {"facilityList": {"signature": "b", "removed": [], "excluded": [RENO]}}
    changed = facility_undo.changes(before, after)
    assert facility_undo.restore(after, changed) == before
    saved = {"facilityList": {**after["facilityList"], "removed": ["x"]}}
    assert facility_undo.restore(saved, changed) == {"facilityList": {"signature": "b", "removed": ["x"]}}


# --- titles and notes beside the table do not switch the statuses off ---------------------------------------------
OURS = facility_tables.inventory_of("Quillfern Packaging, Inc.", None, None)
YEAR = facility_tables.Inventory("quillfern packaging", ("2025",))


def left_out(sheets: dict[str, list[list[str]]]) -> list[str]:
    found = facility_list.suggest([], facility_tables.from_grid(grid(sheets), "d", "Inventory.xlsx", YEAR))
    assert "Kent Cannery" in [f["name"] for f in found["facilities"]]
    return [e["name"] for e in found["excluded"]]


@pytest.mark.parametrize("line", [
    "FY25 facility list", "Facility list FY25", "Base year 2019", "Baseline year: 2019", "Reporting year: FY25",
    "Reporting year 2025", "Boundary approach: Operational Control", "All addresses are street addresses.",
])
def test_a_title_or_note_above_or_below_the_table_leaves_the_statuses_on(line: str) -> None:
    assert left_out({"Sites": [[line], [], *TABLE]}) == ["Reno Depot"]
    assert left_out({"Sites": [*TABLE, [], [line]]}) == ["Reno Depot"]


@pytest.mark.parametrize(("tab", "rows"), [
    ("Cover", [["Quillfern Packaging"], ["FY25 greenhouse gas inventory"], ["Base year 2019"]]),
    ("Summary", [["Category", "2019", "2025"], ["Scope 1", "10", "12"]]),
    ("Lists", [["Status"], ["Active"], ["Excluded"]]),
])
def test_a_tab_with_no_facilities_leaves_the_statuses_on(tab: str, rows: list[list[str]]) -> None:
    assert left_out({"Sites": TABLE, tab: rows}) == ["Reno Depot"]


@pytest.mark.parametrize("line", ["Reno", "Troy", "Reno Depot is still counted.", "Kent and Reno are still in use."])
def test_a_row_that_may_be_a_facility_or_speaks_of_one_keeps_everyone_in(line: str) -> None:
    assert left_out({"Sites": [*TABLE, [], [line]]}) == []


def test_a_tab_that_speaks_of_a_listed_site_keeps_everyone_in() -> None:
    assert left_out({"Sites": TABLE, "Notes": [["Reno is still in use"]]}) == []


@pytest.mark.parametrize("sites", [["Reno Depot"], ["Kent Cannery", "Reno Depot"]])
def test_a_bill_left_out_is_still_listed_on_a_calculation_line(sites: list[str]) -> None:
    """Counted nowhere is not gone: every bill stays a row of a line, whether others on the line count or none does."""

    store = FakeStore()
    for i, name in enumerate(sites):
        store.add_document(f"GAS-{i}", "CT-S1-FUELQTY", [{**_gas(1000), "facility_name": (name, None)}])
        store.add_document(f"ELEC-{i}", "CT-S2-ELEC", [bill(500, name)])
        store.add_document(f"STEAM-{i}", "CT-S2-THERMAL", [{
            "energy_type": ("steam", None), "activity_quantity": (100, "MMBtu"), "activity_unit": ("MMBtu", None),
            "facility_name": (name, None), "service_period_start": ("2025-01-01", None),
            "service_period_end": ("2025-12-31", None)}])
    result = _service(store).recalculate(engagement(excluded=[RENO]), _own)
    shown = {str(row.get("document_id"))
             for line in [*result["calculation_lines"], *result["calculation_unplaced"]]
             for row in (line.get("step1") or {}).get("rows") or []}
    assert shown == set(store.results)
