"""A site the accepted facility list leaves out counts at 0%, as a facility at 0% does (Claire, 24 Dec): its bills stay
on their line, marked, and are in no total. The list's Accept keeps the sites (``settings.facilityList.excluded``)."""

from __future__ import annotations

import os
import random
import re
from collections import Counter
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.services import ask_tools, consolidation_basis, facility_list, facility_tables, facility_undo
from backend.app.services.calc_line_review import basis_of
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.test_engagement_recalculation_service import (FakeStore, _elec, _engagement, _fill, _gas, _own,
                                                                          _refrigerant, _service)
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
    "Reporting year 2025", "Boundary approach: Operational Control", "Base year 2025", "Facility list (updated 3 March 2025)",
])
def test_a_title_or_note_above_or_below_the_table_leaves_the_statuses_on(line: str) -> None:
    assert left_out({"Sites": [[line], [], *TABLE]}) == ["Reno Depot"]
    assert left_out({"Sites": [*TABLE, [], [line]]}) == ["Reno Depot"]


def test_a_tab_of_fixed_notes_leaves_the_statuses_on() -> None:
    cover = [["Quillfern Packaging"], ["FY25 facility list"], ["Base year 2019"], ["Boundary approach: Equity Share"]]
    assert left_out({"Sites": TABLE, "Cover": cover}) == ["Reno Depot"]


@pytest.mark.parametrize("line", [
    "These are counted in full.", "Effective 1 January 2026.", "This takes effect in 2026.", "The statuses are from 2026.",
    "The sale was cancelled.", "Sale has been reversed.", "Grey rows are still counted.", "All of them are in use.",
    "The last column is a proposal.", "Decisions are pending.", "To be confirmed.", "Management has not agreed this.",
    "This is next year's plan.", "Ignore the last column.", "FY24 facility list", "FY26 facility list",
    "Facility list FY 24", "Reporting year: FY24", "Facility list (updated 3 March 2024)", "Facility list (as of 2026)",
    "Numbers are in MWh.", "Both are ours.", "The second row is ours.", "The second one is operated by us.",
])
def test_a_sentence_or_another_years_title_keeps_everyone_in(line: str) -> None:
    for sheets in ({"Sites": [[line], [], *TABLE]}, {"Sites": [*TABLE, [], [line]]}, {"Sites": TABLE, "Notes": [[line]]}):
        assert left_out(sheets) == [], sheets


@pytest.mark.parametrize("rows", [
    [["Scenario", "2026 plan"]], [["Change log"], ["3 March 2026", "Sale cancelled"]], [["Applies from", "2026"]],
    [["Green", "Counted"], ["Grey", "Counted half"]], [["Proposed for 2026"]], [["Forecast"]],
    [["Category", "2019", "2025"], ["Scope 1", "10", "12"]], [["Status"], ["Active"], ["Excluded"]],
])
def test_another_tab_that_is_not_a_fixed_note_keeps_everyone_in(rows: list[list[str]]) -> None:
    assert left_out({"Sites": TABLE, "Notes": rows}) == []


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


# --- a bill of a site left out counts in nothing else either ---------------------------------------------------------
BOTH = [KENT_BILL, bill(500, "Reno Depot")]
F2 = {"facilityId": "F2", "name": "Reno Depot", "address": "9 Port Way, Albany, NY 12207", "gridRegion": "NYUP"}


def recalculated(docs: list[tuple[str, dict[str, Any]]], *, decisions: dict[str, Any] | None = None,
                 line_decisions: list[dict[str, Any]] | None = None, recalculation: dict[str, Any] | None = None,
                 traces: bool = False, **given: Any) -> dict[str, Any]:
    store = FakeStore()
    for i, (kind, record) in enumerate(docs):
        store.add_document(f"BILL-{i}", kind, [record])
    held = engagement(excluded=given.pop("excluded", [RENO]), **given)
    held["settings"]["recalculation"].update(recalculation or {})
    return _service(store).recalculate(held, _own, decisions, line_decisions=line_decisions, with_traces=traces)


def elec(*bills: dict[str, Any], **given: Any) -> dict[str, Any]:
    return recalculated([("CT-S2-ELEC", b) for b in bills], **given)


def gas(quantity: float, site: str, unit: str = "MMBtu") -> tuple[str, dict[str, Any]]:
    return "CT-S1-FUELQTY", {**_gas(quantity, unit), "facility_name": (site, None)}


def fuel(site: str) -> tuple[str, dict[str, Any]]:
    return "CT-S1-MOBFUEL", {**_fill(100, "2025-05-01"), "facility_name": (site, None)}


def scope1(result: dict[str, Any]) -> float:
    return scope2(result, "scope1")


def asks(result: dict[str, Any]) -> list[str]:
    return sorted(n["kind"] for n in result["needs_input"] if n["kind"] != "reported_total")


def the_line(result: dict[str, Any]) -> dict[str, Any]:
    line, = result["calculation_lines"]
    return line


def test_a_site_left_out_keeps_the_id_it_had() -> None:
    found = suggestion(TABLE)
    before = [{"facilityId": "F1", "name": "Kent Cannery", "address": "12 Dock Rd"},
              {"facilityId": "F2", "name": "Reno Depot", "address": "9 Port Way"}]
    record = facility_list.with_excluded({"signature": "s"}, found, found["facilities"], before)
    assert [s["facilityId"] for s in record["excluded"]] == ["F2"]
    again = facility_list.with_excluded(record, found, found["facilities"], [before[0]])
    assert [s["facilityId"] for s in again["excluded"]] == ["F2"]
    held = {"facilities": [before[0]], "facilityList": record}
    assert [s["facilityId"] for s in facility_list.excluded_sites(held)] == ["F2"]
    older = {"facilities": [before[0]], "facilityList": {"excluded": [RENO]}}
    assert [s["facilityId"] for s in facility_list.excluded_sites(older)] == ["facility-reno-depot"]


def test_a_bill_a_reviewer_placed_on_the_site_by_hand_is_left_out_with_it() -> None:
    alone = scope2(elec(KENT_BILL))
    placed = {"BILL-1": {"facilityId": "F2"}}
    before = elec(KENT_BILL, bill(500), excluded=[], facilities=[KENT, F2], decisions=placed)
    after = elec(KENT_BILL, bill(500), excluded=[{**RENO, "facilityId": "F2"}], decisions=placed)
    assert scope2(before) == pytest.approx(2 * alone) and scope2(after) == pytest.approx(alone)


def test_a_line_of_the_site_keeps_its_key_and_what_was_decided_on_it() -> None:
    def steam(**given: Any) -> dict[str, Any]:
        record = {"energy_type": ("steam", None), "activity_quantity": (100, "MMBtu"), "activity_unit": ("MMBtu", None),
                  "facility_name": ("Reno Depot", None), "service_period_start": ("2025-01-01", None),
                  "service_period_end": ("2025-12-31", None)}
        return recalculated([("CT-S2-THERMAL", record)], **given)

    before = the_line(steam(excluded=[], facilities=[KENT, F2]))
    stream = "input|energy/BILL-0/BILL-0:1:activity_quantity|recomputed"
    decided = [event(before["key"], stream, "edited", 90, "MMBtu")]
    assert "reviewer_decisions_applied" in the_line(steam(excluded=[], facilities=[KENT, F2], line_decisions=decided))["flags"]
    after = steam(excluded=[{**RENO, "facilityId": "F2"}], line_decisions=decided)
    assert the_line(after)["key"] == before["key"]
    assert not [n for n in after["needs_input"] if "orphan" in n["kind"]]
    assert "reviewer_decisions_applied" in the_line(after)["flags"] and scope2(after) == 0.0


def test_certificates_are_not_spread_over_a_site_left_out() -> None:
    certified = {"certificates": [{"label": "REC", "mwh": 400}]}
    alone = scope2(elec(KENT_BILL, recalculation=certified), "scope2_market")
    assert alone == pytest.approx(scope2(elec(KENT_BILL)) / 5)
    result = elec(*BOTH, recalculation=certified, traces=True)
    assert scope2(result, "scope2_market") == pytest.approx(alone)
    assert scope2(result) == pytest.approx(scope2(elec(KENT_BILL)))
    assert "certificates_vs_boundary" not in asks(result)


@pytest.mark.parametrize("credit", [-500, -600])
def test_a_credit_of_a_site_left_out_does_not_wipe_the_kept_sites_figure(credit: float) -> None:
    result = elec(KENT_BILL, bill(credit, "Reno Depot"))
    assert scope2(result) == pytest.approx(scope2(elec(KENT_BILL))) and not asks(result)
    assert len(the_line(result)["step1"]["rows"]) == 2 and the_line(result)["step1"]["total"]["quantity"] == 500


def test_a_gas_credit_of_a_site_left_out_does_not_wipe_the_kept_sites_figure() -> None:
    alone = scope1(recalculated([gas(1000, "Kent Cannery")]))
    result = recalculated([gas(1000, "Kent Cannery"), gas(-1200, "Reno Depot")])
    assert alone > 0 and scope1(result) == pytest.approx(alone) and not asks(result)
    assert len(the_line(result)["step1"]["rows"]) == 2


@pytest.mark.parametrize("docs", [
    [("CT-S2-ELEC", KENT_BILL), ("CT-S2-ELEC", bill(500, "Reno Depot"))],
    [gas(500, "Kent Cannery"), gas(500, "Reno Depot")],
])
def test_the_companys_activity_is_not_lowered_by_bills_left_out(docs: list[tuple[str, dict[str, Any]]]) -> None:
    alone = recalculated(docs[:1])
    key, unit = the_line(alone)["key"], the_line(alone)["step1"]["total"]["unit"]
    stated = {"reported_activity": {key: {"quantity": 500, "unit": unit}}}
    result = recalculated(docs, recalculation=stated, traces=True)
    figures = the_line(result)["results"]
    assert figures["company_total_co2e_t"] == pytest.approx(figures["total_co2e_t"])
    assert figures["difference_to_company_t"] == pytest.approx(0.0)
    assert "company_activity" not in asks(result)


@pytest.mark.parametrize("on_road", [True, False])
def test_a_vehicle_group_counts_no_fuel_of_a_site_left_out(on_road: bool) -> None:
    group = {"fuel": "Diesel Fuel", "factor_fuel_type": "Diesel", "on_road": on_road, "label": "Fleet",
             **({"vehicle_type": "Medium- and Heavy-Duty Vehicles", "model_year": 2018, "distance": 10000,
                 "distance_unit": "mi"} if on_road else {"vehicle_type": "Industrial/Commercial Equipment"})}
    fleet = {"vehicle_groups": [group]}
    alone = scope1(recalculated([fuel("Kent Cannery")], recalculation=fleet))
    result = recalculated([fuel("Kent Cannery"), fuel("Reno Depot")], recalculation=fleet)
    assert alone > 0 and scope1(result) == pytest.approx(alone)


def test_the_left_out_bills_own_row_is_marked() -> None:
    rows = the_line(elec(*BOTH))["step1"]["rows"]
    assert {r["file_name"]: r.get("outside_boundary", False) for r in rows} == {
        "BILL-0.pdf": False, "BILL-1.pdf": True}
    kept = elec(KENT_BILL, bill(500, "Reno Depot"), decisions={"BILL-1": {"facilityId": "F1"}})
    assert not [r for ln in kept["calculation_lines"] for r in ln["step1"]["rows"] if r.get("outside_boundary")]


def test_ask_sustentra_counts_no_left_out_bill_in_a_lines_activity() -> None:
    assert ask_tools._counted_step1(the_line(elec(*BOTH)))["quantity"] == pytest.approx(500)


@pytest.mark.parametrize(("unit", "decision"), [("widgets", "accepted"), ("MMBtu", None)])
def test_a_bill_left_out_with_a_bad_unit_or_an_unaccepted_value_asks_nothing(unit: str, decision: str | None) -> None:
    store = FakeStore()
    store.add_document("BILL-0", "CT-S1-FUELQTY", [gas(1000, "Kent Cannery")[1]])
    store.add_document("BILL-1", "CT-S1-FUELQTY", [gas(300, "Reno Depot", unit)[1]], decision=decision)
    result = _service(store).recalculate(engagement(excluded=[RENO]), _own)
    assert not asks(result) and not result["awaiting_review"]


def test_a_listed_site_is_never_left_out() -> None:
    """A record of the Accept that still names a site now in the list leaves nothing of it out."""

    listed = {**F2, "facilityId": "F2"}
    result = elec(KENT_BILL, bill(500, "Reno Depot"), facilities=[KENT, listed])
    assert scope2(result) == pytest.approx(2 * scope2(elec(KENT_BILL)))
    assert facility_list.excluded_sites({"facilities": [KENT, listed], "facilityList": {"excluded": [RENO]}}) == []


@pytest.mark.parametrize(("row", "standing"), [({"outside_boundary": True}, "not_counted"), ({}, "counted")])
def test_ask_sustentra_says_a_left_out_bill_is_not_counted(row: dict[str, Any], standing: str) -> None:
    doc = SimpleNamespace(document_id="D", canonical_type_id="CT-S2-ELEC",
                          slots=[SimpleNamespace(target="s2:line", records=[0])])
    quantity = SimpleNamespace(candidate_id="c", status="accepted", value=500)
    record = SimpleNamespace(label="D.pdf", fields={"activity_quantity": quantity})
    totals = ask_tools._Totals(set(), set(), {}, {"D": {"c": row}})
    assert ask_tools._record_standing(doc, 0, record, False, totals) == standing


# --- a left-out bill beside counted ones: every figure is the one of the counted bills alone -----------------------------
def steam(quantity: float, site: str, unit: str = "MMBtu", address: str = "") -> tuple[str, dict[str, Any]]:
    return "CT-S2-THERMAL", {
        "energy_type": ("steam", None), "activity_quantity": (quantity, unit), "activity_unit": (unit, None),
        "facility_name": (site, None), "service_period_start": ("2025-01-01", None),
        "service_period_end": ("2025-01-31", None), **({"service_address": (address, None)} if address else {})}


_COUNTS_OF_WHAT_WAS_UPLOADED = ("Documents uploaded", "Documents with values extracted", "Values ")


def _rounded(value: Any) -> Any:
    """To 4 places, without the float noise of a sum made in another order; a gas listed at 0 says nothing."""

    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items() if v != 0}
    return round(value + 1e-9, 4) if isinstance(value, float) else value


def figures_of(docs: list[tuple[str, dict[str, Any]]], *, left: int = 0, recalculation: dict[str, Any] | None = None,
               held: dict[str, Any] | None = None, events: list[dict[str, Any]] | None = None,
               **given: Any) -> dict[str, Any]:
    """Every figure the engagement shows: its totals, open items, lines and workpaper. The last ``left`` documents are the
    left-out site's: where one is listed as itself (a row naming it) it is not compared."""

    import io

    from openpyxl import load_workbook

    from backend.app.services import workpaper_export_service as wx
    from backend.app.services.evidence_tree_service import EvidenceTreeService

    store = FakeStore()
    for i, (kind, record) in enumerate(docs):
        store.add_document(f"{'LEFT' if i >= len(docs) - left else 'KEPT'}-{i}", kind, [record])
    if held is None:
        held = engagement(excluded=given.pop("excluded", [RENO]), **given)
    held = {**held, "settings": {**held["settings"], "recalculation": {
        **held["settings"].get("recalculation", {}), **(recalculation or {})}}}
    service = _service(store)
    result = service.recalculate(held, _own, line_decisions=events)
    tree = EvidenceTreeService(store, store, store)
    monthly = {}
    for line in result["calculation_lines"]:
        key = str(line["key"])
        schedule = tree.schedule(held, _own, key, recalculation=result, exact_months=True) or {}
        monthly[key] = [*(schedule.get("coverage") or []),
                        *wx.reconciliation_entries(schedule.get("coverage_totals"))]
    book = load_workbook(io.BytesIO(wx.build_workbook(
        engagement=held, recalculation=result, register=service.evidence_register("ENG-1", _own), items=[],
        exported_by="t@example.com", monthly=monthly)))
    sheets = {}
    for sheet in book:
        # "Working" sets out each bill at 100% before its share, as it does a facility at 0%: its results are compared below
        if sheet.title == "Working":
            continue
        rows = [tuple(c.value for c in row) for row in sheet.iter_rows()]
        sheets[sheet.title] = sorted(
            (repr(tuple(_rounded(v) for v in row)) for row in rows
             if not any("LEFT-" in str(v) for v in row)
             and not str(row[0]).startswith((*_COUNTS_OF_WHAT_WAS_UPLOADED, "Exported"))))
    return {
        "scopes": {k: round(v["total_co2e"], 6) for k, v in result["scope_totals"].items() if v},
        "asks": sorted((n["kind"], str(n.get("message"))) for n in result["needs_input"] if n["kind"] != "reported_total"),
        "awaiting": len(result["awaiting_review"]),
        "counted_documents": (result["documents_considered"], result["documents_reviewed"]),
        "categories": {name: {k: _rounded(part.get(k)) for k in ("total_co2e", "total_co2e_t", "total_mass_t",
                                                                 "biogenic_co2_t")}
                       for name, part in result["categories"].items() if part},
        "sheets": sheets,
    }


_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def _same_but_the_last_place(one: str, other: str) -> bool:
    """A figure the workpaper prints to 4 places: one of a shared line is its total x a share worked in floating point,
    so one that falls on a half can print the other last digit (15.9343 and 15.9344). Nothing else may differ."""

    return _NUMBER.sub("#", one) == _NUMBER.sub("#", other) and all(
        a == b or "." in a and abs(float(a) - float(b)) < 1.5e-4
        for a, b in zip(_NUMBER.findall(one), _NUMBER.findall(other), strict=True))


def differences(alone: dict[str, Any], both: dict[str, Any]) -> list[str]:
    out = [f"{k}: {alone[k]} != {both[k]}" for k in alone if k != "sheets" and alone[k] != both[k]]
    for name in sorted({*alone["sheets"], *both["sheets"]}):
        one, two = Counter(alone["sheets"].get(name, [])), Counter(both["sheets"].get(name, []))
        only, extra = list((one - two).elements()), list((two - one).elements())
        for row in list(only):
            if pair := next((other for other in extra if _same_but_the_last_place(row, other)), None):
                only.remove(row)
                extra.remove(pair)
        out += [f"{name} alone only: {row}" for row in only]
        out += [f"{name} with the left-out bill only: {row}" for row in extra]
    return out


def same_figures(kept: list[tuple[str, dict[str, Any]]], left: list[tuple[str, dict[str, Any]]],
                 **given: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    alone, both = figures_of(kept, **given), figures_of([*kept, *left], left=len(left), **given)
    assert differences(alone, both) == []
    return alone, both


@pytest.mark.parametrize("credit", [-600, -500])
@pytest.mark.parametrize("kind", ["CT-S1-FUELQTY", "CT-S1-MOBFUEL"])
def test_a_left_out_bill_never_hides_a_line_that_adds_up_to_0_or_less(kind: str, credit: int) -> None:
    def one(q: float, name: str) -> tuple[str, dict[str, Any]]:
        if kind == "CT-S1-FUELQTY":
            return gas(q, name)
        return kind, {**_fill(q, "2025-05-01"), "facility_name": (name, None)}

    alone, _ = same_figures([one(500, "Kent Cannery"), one(credit, "Kent Cannery")], [one(500, "Reno Depot")])
    assert "negative_activity_total" in [n for n, _ in alone["asks"]]
    assert alone["scopes"].get("scope1") is None


def test_a_left_out_credit_stays_listed_on_a_line_with_no_figure() -> None:
    rows = the_line(recalculated([gas(-100, "Kent Cannery"), gas(-500, "Reno Depot")]))["step1"]["rows"]
    assert {r["file_name"]: r.get("outside_boundary", False) for r in rows} == {"BILL-0.pdf": False, "BILL-1.pdf": True}


def elec_doc(mwh: float, name: str, address: str = "") -> tuple[str, dict[str, Any]]:
    return "CT-S2-ELEC", bill(mwh, name, address)


def test_certificates_never_reach_a_left_out_bill_under_a_counted_bills_name() -> None:
    other = elec_doc(500, "Reno Depot", "5 Oak St, Reno, NV 89501")
    alone, _ = same_figures([elec_doc(500, "Kent Cannery"), other], [elec_doc(500, "Reno Depot")],
                            recalculation={"certificates": [{"label": "REC", "mwh": 400}],
                                           "grid_regions": {"Reno Depot": "NYUP", "Kent Cannery": "NYUP"}})
    assert alone["scopes"]["scope2_market"] < alone["scopes"]["scope2_location"]


def test_the_export_says_a_left_out_bill_counted_nothing() -> None:
    from backend.app.services import workpaper_export_service as wx

    rows = wx._source_rows(elec(*BOTH), {})
    assert {row[2]: row[6] for row in rows} == {"BILL-0.pdf": 500, "BILL-1.pdf": 0}


def test_a_left_out_sites_unknown_refrigerant_and_steam_credit_ask_nothing() -> None:
    fridge = ("CT-S1-REFRSVC", {**_refrigerant("R-999Z", "2025-05-01", added=10), "facility_name": ("Reno Depot", None)})
    same_figures([gas(500, "Kent Cannery")], [fridge])
    same_figures([steam(500, "Kent Cannery")], [steam(-100, "Reno Depot")])


def test_a_file_name_that_shows_doubt_leaves_no_site_out() -> None:
    for name in ("Draft.xlsx", "The sale was cancelled.xlsx", "Sites_old.xlsx"):
        assert facility_tables._doubtful_name(name), name
    for name in ("", "Facility list.xlsx", "Acme facilities FY2025.xlsx", "Sites in and out of scope.xlsx",
                 "GHG inventory 2025.xlsx", "Facility list.csv"):
        assert not facility_tables._doubtful_name(name), name


def test_a_site_listed_again_and_left_out_again_keeps_its_first_id() -> None:
    were = {"signature": "s", "documents": ["d1"], "removed": [], "excluded": [{**RENO, "facilityId": "F2"}]}
    given = facility_list.reviewer_of({"facilities": [KENT], "facilityList": were})
    assert [f["facilityId"] for f in given["earlier"]] == ["F2"]
    record = {"changed": {"facilities": {"F2": {"before": {**F2, "facilityId": "F2"}, "after": None}}}}
    older = {"facilityShares": {"changed": {}, "previous": record}}
    kept = facility_list.with_excluded(
        {"signature": "s"}, {"excluded": [{**RENO, "address": F2.get("address", RENO["address"])}]}, [KENT],
        facility_undo.taken_out(older))
    assert [s.get("facilityId") for s in kept["excluded"]] == ["F2"]


# Many engagements drawn at random, each compared with itself without the left-out site's bills. A fixed seed, so a
# failure says which one; EXCLUDED_SITE_CASES=2000 runs more.
def drawn(seed: int) -> tuple[list[tuple[str, dict[str, Any]]], list[tuple[str, dict[str, Any]]], dict[str, Any]]:
    """The counted bills, the left-out site's bills and the engagement of one case."""

    rng = random.Random(seed)
    quantities = (500, 500, 300, 100, -100, -500, -600)
    elsewhere = "5 Oak St, Reno, NV 89501"  # a counted bill under the left-out site's name, at another address

    def one(kind: str, left: bool) -> tuple[str, dict[str, Any]]:
        q = rng.choice(quantities)
        twin = not left and rng.random() < 0.3
        name = "Reno Depot" if left or twin else "Kent Cannery"
        address = elsewhere if twin else ""
        if kind == "electricity":
            if left and rng.random() < 0.4:
                return "CT-S2-ELEC", rng.choice([bill(q, account_number="AC-900100"), bill(q, meter_number="M-778899"),
                                                 bill(q, address=str(RENO["address"]))])
            return elec_doc(q, name, address)
        if kind == "steam":
            return steam(q, name, address=address)
        if kind == "gas":
            return gas(q, "Kent Cannery" if not left else name)
        if kind == "mobile":
            return "CT-S1-MOBFUEL", {**_fill(q, "2025-05-01"), "facility_name": ("Kent Cannery" if not left else name, None)}
        refrigerant = rng.choice(("R-410A", "HFC-134a", "R-999Z", "R-22") if left else ("R-410A", "HFC-134a"))
        return "CT-S1-REFRSVC", {**_refrigerant(refrigerant, "2025-05-01", added=abs(q) / 10),
                                 "facility_name": ("Kent Cannery" if not left else name, None)}

    kinds = rng.sample(("gas", "mobile", "electricity", "steam", "refrigerant"), rng.choice((1, 1, 1, 2, 3)))
    kept = [one(kind, False) for kind in kinds for _ in range(rng.choice((1, 2, 2, 3)))]
    left = [one(kind, True) for kind in kinds for _ in range(rng.choice((1, 1, 2)))]
    approach = rng.choice((OPERATIONAL, FINANCIAL, EQUITY, None))
    held = engagement(approach=approach)
    if approach == EQUITY:
        held["settings"]["recalculation"]["grid_regions"]["Kent Cannery"] = "NYUP"
        held[consolidation_basis.ATTACHED]["facility_shares"]["F1"] = rng.choice((100.0, 60.0))
    certificates = rng.choice((0, 0, 100, 400, 5000))
    if certificates:
        held["settings"]["recalculation"]["certificates"] = [{"label": "REC", "mwh": certificates}]
    return kept, left, held


@pytest.mark.parametrize("seed", range(int(os.environ.get("EXCLUDED_SITE_CASES", "40"))))
def test_any_mix_shows_the_figures_of_the_counted_bills_alone(seed: int) -> None:
    kept, left, held = drawn(seed)
    left_out = {**held, "settings": {**held["settings"], "facilityList": {
        **held["settings"]["facilityList"], "excluded": [RENO]}}}
    same_figures(kept, left, held=left_out)


def test_decided_1_jan_a_document_put_by_hand_on_a_counted_site_leaves_the_left_out_sites_part_out() -> None:
    """The user's decision (1 January 2027): one document covers a counted site and a site left out, and someone assigns
    it to the counted one. The left-out site's part stays out of the total."""

    def result(excluded: list[dict[str, Any]]) -> dict[str, Any]:
        store = FakeStore()
        store.add_document("TWO", "CT-S2-ELEC", [KENT_BILL, bill(500, "Reno Depot")])
        return _service(store).recalculate(engagement(excluded=excluded), _own, {"TWO": {"facilityId": "F1"}})

    assert scope2(result([RENO])) == pytest.approx(scope2(elec(KENT_BILL)))
    assert [r.get("outside_boundary", False) for r in the_line(result([RENO]))["step1"]["rows"]] == [False, True]


# --- a reviewer's corrections, saved before and after the list that leaves the site out is accepted ---------------------
def worked(docs: list[tuple[str, dict[str, Any]]], held: dict[str, Any], left: int = 0) -> dict[str, Any]:
    store = FakeStore()
    for i, (kind, record) in enumerate(docs):
        store.add_document(f"{'LEFT' if i >= len(docs) - left else 'KEPT'}-{i}", kind, [record])
    return _service(store).recalculate(held, _own, with_traces=True)


def correctable(result: dict[str, Any]) -> dict[str, list[tuple[dict[str, Any], str, dict[str, Any]]]]:
    """Every value a reviewer can correct on the lines, by what it is: (line, input id, the holder of the value)."""

    found: dict[str, list[tuple[dict[str, Any], str, dict[str, Any]]]] = {}
    for line in result["calculation_lines"]:
        for input_id, item in ((line.get("trace") or {}).get("inputs") or {}).items():
            rows = item.get("rows") or []
            for row in rows:
                if "KEPT" in row["id"]:
                    found.setdefault("record", []).append((line, f"{input_id}/{row['id']}", row))
            if item.get("decidable"):
                kind = "total" if rows or input_id == "activity.total" else input_id.split(".")[0]
                found.setdefault(kind, []).append((line, input_id, item))
    return found


def correction(result: dict[str, Any], line_key: str, input_id: str, value: float) -> list[dict[str, Any]]:
    """The correction as it is stored from the screen ``result`` shows (with what it replaced)."""

    for line, found, holder in (entry for entries in correctable(result).values() for entry in entries):
        if line["key"] == line_key and found == input_id:
            side = holder.get("recomputed") or {}
            event_ = event(line_key, f"input|{input_id}|recomputed", "edited", value, side.get("unit"))
            event_["record"]["decision"]["basis"] = basis_of(line["trace"], holder)
            return [event_]
    return []


def corrected(seed: int) -> tuple[list[tuple[str, dict[str, Any]]], list[tuple[str, dict[str, Any]]], dict[str, Any],
                                  tuple[str, str, float] | None]:
    """A drawn case and one correction to make in it: (line, input, the new value)."""

    kept, left, held = drawn(seed)
    rng = random.Random(seed * 7 + 1)
    on_road = rng.random() < 0.5  # fuel records that say their vehicle, so CH4 and N2O follow each one's distance
    kept, left = ([(kind, {**record, **{k: (v, None) for k, v in (
        ("vehicle_type", "Medium- and Heavy-Duty Vehicles"), ("model_year", 2018), ("distance", 900 + 100 * i),
        ("distance_unit", "mi"))}} if on_road and kind == "CT-S1-MOBFUEL" else record)
        for i, (kind, record) in enumerate(docs)] for docs in (kept, left))
    held = {**held, "settings": {**held["settings"], "facilityList": {
        **held["settings"]["facilityList"], "excluded": [RENO]}}}
    offered = correctable(worked(kept, held))
    if not offered:
        return kept, left, held, None
    line, input_id, holder = rng.choice(offered[rng.choice(sorted(offered))])
    now = (holder.get("recomputed") or {}).get("value")
    if not isinstance(now, int | float) or now != now:
        return kept, left, held, None
    return kept, left, held, (line["key"], input_id, round(abs(now) * rng.choice((0.4, 0.5, 2.0)) or 7.0, 6))


def is_total(input_id: str) -> bool:
    return input_id.split("#")[0] in ("activity.total", "P_N", "C_N", "P_S", "C_D", "R_D", "mass", "energy")


def holds_both(result: dict[str, Any], line_key: str) -> bool:
    """The line adds up a bill of a site left out and a counted one."""

    line = next(ln for ln in result["calculation_lines"] if ln["key"] == line_key)
    return len({bool(row.get("outside_boundary")) for row in line["step1"]["rows"]
                if row.get("counted_in_base") is not None}) == 2


def _replaced(events: list[dict[str, Any]]) -> str:
    return str(events[0]["record"]["decision"]["basis"]) if events else ""


@pytest.mark.parametrize("seed", range(int(os.environ.get("EXCLUDED_SITE_CASES", "40"))))
def test_any_correction_shows_the_figures_of_the_counted_bills_alone(seed: int) -> None:
    kept, left, held, chosen = corrected(seed)
    if chosen is None:
        pytest.skip("nothing on this case's lines to correct")
    mine = correction(worked(kept, held), *chosen)
    refused = is_total(chosen[1]) and holds_both(worked([*kept, *left], held, len(left)), chosen[0])
    # a total typed on a line that holds left-out and counted bills is not applied: the sum of the counted bills stands
    alone = figures_of(kept, held=held, events=[] if refused else mine)
    not_left_out = {**held, "settings": {**held["settings"], "facilityList": {
        **held["settings"]["facilityList"], "excluded": []}}}
    for saved_on in (held, not_left_out):  # after the list was accepted, and before
        events = correction(worked([*kept, *left], saved_on, len(left)), *chosen)
        if saved_on is not held:
            after = correction(worked([*kept, *left], held, len(left)), *chosen)
            if not events or not refused and _replaced(events) != _replaced(after):
                continue  # the screen then showed another figure (it counted that site): it is asked again
        if not events and chosen[0].startswith("s2:purchased_energy:electricity"):
            pytest.skip("the left-out site's own run locks the line: the expected failure below")
        assert events
        both = figures_of([*kept, *left], left=len(left), held=held, events=events)
        assert differences(alone, both) == [], (chosen, saved_on is held)


# --- the review's findings, each on its own figures ------------------------------------------------------------------
def diesel(gallons: float, site: str) -> tuple[str, dict[str, Any]]:
    return "CT-S1-MOBFUEL", {**_fill(gallons, "2025-05-01"), "facility_name": (site, None)}


def corrected_to(docs: list[tuple[str, dict[str, Any]]], left: int, input_id: str, value: float, *,
                 saved_before: bool, facilities: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The one line recalculated with ``value`` typed for ``input_id``, on the screen shown before or after the list
    that leaves Reno out was accepted."""

    held = engagement(facilities=facilities, excluded=[RENO])
    saved_on = engagement(facilities=facilities) if saved_before else held
    line = worked(docs, saved_on, left)["calculation_lines"][0]
    events = correction(worked(docs, saved_on, left), line["key"], input_id, value)
    assert events
    store = FakeStore()
    for i, (kind, record) in enumerate(docs):
        store.add_document(f"{'LEFT' if i >= len(docs) - left else 'KEPT'}-{i}", kind, [record])
    return _service(store).recalculate(held, _own, line_decisions=events, with_traces=True)


@pytest.mark.parametrize("saved_before", [False, True])
def test_the_accept_keeps_a_corrected_fuel_record(saved_before: bool) -> None:
    docs = [diesel(500, "Kent Cannery"), diesel(50, "Reno Depot")]
    result = corrected_to(docs, 1, "activity.total/KEPT-0/KEPT-0:1:activity_quantity", 100.0,
                          saved_before=saved_before)
    assert scope1(result) == pytest.approx(1.021)  # 100 gal x 10.21 kg; 5.105 t was the correction cancelled


def test_a_share_typed_for_a_line_is_of_the_counted_bills() -> None:
    kept, theirs = gas(300, "Kent Cannery"), gas(50, "Reno Depot")
    alone = corrected_to([kept], 0, "share", 50.0, saved_before=False)
    both = corrected_to([kept, theirs], 1, "share", 50.0, saved_before=False)
    assert 0 < scope1(alone) and scope1(both) == pytest.approx(scope1(alone))


@pytest.mark.parametrize("saved_before", [False, True])
def test_the_accept_keeps_a_corrected_steam_record(saved_before: bool) -> None:
    kept, theirs = steam(500, "Kent Cannery"), steam(50, "Reno Depot")
    input_id = next(i for _, i, _ in correctable(worked([kept], engagement(excluded=[RENO])))["record"])
    alone = corrected_to([kept], 0, input_id, 100.0, saved_before=False)
    both = corrected_to([kept, theirs], 1, input_id, 100.0, saved_before=saved_before)
    assert scope2(alone) and scope2(both) == pytest.approx(scope2(alone))


def test_the_accept_keeps_a_corrected_refrigerant_record() -> None:
    def service(pounds: float, site: str) -> tuple[str, dict[str, Any]]:
        return "CT-S1-REFRSVC", {**_refrigerant("R-410A", "2025-05-01", added=pounds), "facility_name": (site, None)}

    kept, theirs = service(10, "Kent Cannery"), service(2, "Reno Depot")
    input_id = next(i for _, i, _ in correctable(worked([kept], engagement(excluded=[RENO])))["record"])
    alone = corrected_to([kept], 0, input_id, 4.0, saved_before=False)
    both = corrected_to([kept, theirs], 1, input_id, 4.0, saved_before=False)
    assert 0 < scope1(alone) and scope1(both) == pytest.approx(scope1(alone))


def test_a_listed_site_at_zero_is_still_a_second_share() -> None:
    zero = {"facilityId": "F2", "name": "Troy Mill", "address": "4 Mill St, Troy, NY 12180", "gridRegion": "NYUP"}
    held = engagement(facilities=[KENT, zero], approach=EQUITY)
    held[consolidation_basis.ATTACHED]["facility_shares"]["F2"] = 0.0
    docs = [diesel(500, "Kent Cannery"), diesel(50, "Troy Mill")]
    events = [event(worked(docs, held)["calculation_lines"][0]["key"],
                    "input|activity.total/KEPT-0/KEPT-0:1:activity_quantity|recomputed", "edited", 100.0, "gal")]
    store = FakeStore()
    for i, (kind, record) in enumerate(docs):
        store.add_document(f"KEPT-{i}", kind, [record])
    result = _service(store).recalculate(held, _own, line_decisions=events, with_traces=True)
    said = result["calculation_lines"][0]["decisions"]
    assert [d["reason"] for d in said["not_applied"]] == ["line_mixes_shares"] and not said["applied"]


def test_a_left_out_steam_bill_leaves_no_figure_of_zero() -> None:
    counted = steam(600, "Sparks Yard")  # in no list, so its bill waits and is on no line
    alone = recalculated([counted])
    both = recalculated([counted, steam(500, "Reno Depot")])
    assert alone["scope_totals"]["scope2_location"] is None
    assert both["scope_totals"]["scope2_location"] is None  # was 0.0


def of_fuel(kind: str, quantity: float, site: str, fuel_type: str) -> tuple[str, dict[str, Any]]:
    """A stationary or mobile record in gallons, or a refrigerant service in pounds (``fuel_type``: the gas)."""

    record = {"CT-S1-FUELQTY": lambda: _gas(quantity, "gal", fuel=fuel_type),
              "CT-S1-MOBFUEL": lambda: _fill(quantity, "2025-05-01", fuel_type),
              "CT-S1-REFRSVC": lambda: _refrigerant(fuel_type, "2025-05-01", added=quantity)}[kind]()
    return kind, {**record, "facility_name": (site, None)}


NO_FIGURE_OF_ITS_OWN = [  # the counted site's only record has no figure; the left-out site's is on another line
    (of_fuel("CT-S1-FUELQTY", -100, "Kent Cannery", "distillate_fuel_oil_no_2"),
     of_fuel("CT-S1-FUELQTY", 50, "Reno Depot", "propane")),
    (of_fuel("CT-S1-MOBFUEL", -100, "Kent Cannery", "diesel"), of_fuel("CT-S1-MOBFUEL", 50, "Reno Depot", "gasoline")),
    (of_fuel("CT-S1-REFRSVC", 10, "Kent Cannery", "R-999Z"), of_fuel("CT-S1-REFRSVC", 5, "Reno Depot", "R-410A")),
]


@pytest.mark.parametrize("counted, theirs", NO_FIGURE_OF_ITS_OWN, ids=["stationary", "mobile", "refrigerant"])
def test_a_left_out_bill_on_another_line_leaves_no_figure_of_zero(counted: Any, theirs: Any) -> None:
    alone, both = recalculated([counted]), recalculated([counted, theirs])
    assert alone["scope_totals"]["scope1"] is None and asks(alone)
    assert both["scope_totals"]["scope1"] is None  # was 0.0
    assert asks(both) == asks(alone)
    same_figures([counted], [theirs])


@pytest.mark.parametrize("seed", range(int(os.environ.get("EXCLUDED_SITE_CASES", "30"))))
def test_any_mix_of_fuels_shows_the_figures_of_the_counted_bills_alone(seed: int) -> None:
    """Records of several fuels or gases of one category, so the left-out site's are often on lines of their own."""

    rng = random.Random(f"fuels {seed}")
    kind, fuels = rng.choice((("CT-S1-FUELQTY", ("distillate_fuel_oil_no_2", "propane", "kerosene")),
                              ("CT-S1-MOBFUEL", ("diesel", "gasoline")),
                              ("CT-S1-REFRSVC", ("R-999Z", "R-410A", "HFC-134a"))))

    def some(site: str, most: int) -> list[tuple[str, dict[str, Any]]]:
        signs = (1,) if kind == "CT-S1-REFRSVC" else (1, -1)
        return [of_fuel(kind, rng.choice(signs) * rng.choice((50, 100, 100, 200)), site, rng.choice(fuels))
                for _ in range(rng.randint(1, most))]

    alone, both = same_figures(some("Kent Cannery", 3), some("Reno Depot", 2))
    assert alone["scopes"] == both["scopes"]


@pytest.mark.parametrize("credit", [False, True])
def test_a_counted_line_of_zero_beside_a_left_out_bill_still_reads_zero(credit: bool) -> None:
    """A facility of the list at 0% has a figure, 0: a left-out bill on another line must not take it away."""

    zero = {"facilityId": "F2", "name": "Troy Mill", "address": "4 Mill St, Troy, NY 12180", "gridRegion": "NYUP"}
    held = engagement(facilities=[KENT, zero], excluded=[RENO])
    held[consolidation_basis.ATTACHED]["control_shares"] = {"F2": 0.0}
    kept = [of_fuel("CT-S1-FUELQTY", 100, "Troy Mill", "distillate_fuel_oil_no_2"),
            *([of_fuel("CT-S1-FUELQTY", -100, "Kent Cannery", "kerosene")] if credit else [])]
    alone, both = worked(kept, held), worked([*kept, of_fuel("CT-S1-FUELQTY", 50, "Reno Depot", "propane")], held, 1)
    assert alone["scope_totals"]["scope1"]["total_co2e"] == 0.0
    assert both["scope_totals"]["scope1"]["total_co2e"] == 0.0


@pytest.mark.parametrize("kind", ["CT-S2-ELEC", "CT-S1-FUELQTY", "CT-S1-MOBFUEL", "CT-S1-REFRSVC"])
def test_a_bill_naming_no_facility_reads_as_without_the_site_left_out(kind: str) -> None:
    def one(site: str) -> tuple[str, dict[str, Any]]:
        if kind == "CT-S2-ELEC":
            return kind, bill(500 if not site else 100, site)
        record = {"CT-S1-FUELQTY": _gas(500, "MMBtu"), "CT-S1-MOBFUEL": _fill(500, "2025-05-01"),
                  "CT-S1-REFRSVC": _refrigerant("R-410A", "2025-05-01", added=10)}[kind]
        return kind, {**record, "facility_name": (site or None, None)}

    held = engagement(excluded=[RENO], approach=EQUITY)
    alone, _ = same_figures([one("")], [one("Reno Depot")], held=held)
    for docs, left in (([one("")], 0), ([one(""), one("Reno Depot")], 1)):
        lines = worked(docs, held, left)["calculation_lines"]
        # "not reported", never a share of 0% made out of the bill on the site left out
        assert [(ln["share_unmapped"], ln["consolidated_share_pct"]) for ln in lines] == [(True, None)], alone["asks"]


@pytest.mark.parametrize("placed", [{"name": "Reno Depot"}, {"account_number": "AC-900100"},
                                    {"meter_number": "M-778899"}])
def test_a_site_left_out_at_a_listed_address_is_not_clearly_out(placed: dict[str, str]) -> None:
    terminal = {"facilityId": "F2", "name": "Reno Terminal", "address": RENO["address"], "gridRegion": "NYUP"}
    one = bill(500, **placed)
    without = elec(one, excluded=[], facilities=[KENT, terminal])
    with_left = elec(one, facilities=[KENT, terminal])
    assert scope2(with_left) == scope2(without) and asks(with_left) == asks(without)


def test_the_certificates_note_stays_beside_a_left_out_bill() -> None:
    troy = {"facilityId": "F2", "name": "Troy Mill", "address": "4 Mill St, Troy, NY 12180", "gridRegion": "NYUP"}
    held = engagement(facilities=[KENT, troy], excluded=[RENO])
    held["settings"]["recalculation"] = {"grid_regions": {}, "certificates": [{"label": "REC", "mwh": 400}]}
    held[consolidation_basis.ATTACHED]["control_shares"] = {"F2": 0.0}
    kept = [("CT-S2-ELEC", bill(100, "Kent Cannery")), ("CT-S2-ELEC", bill(-100))]
    theirs = [("CT-S2-ELEC", bill(-100, "Reno Depot"))]
    alone, both = (worked(docs, held, n) for docs, n in ((kept, 0), ([*kept, *theirs], 1)))
    assert "certificates_vs_boundary" in asks(alone)
    assert "certificates_vs_boundary" in asks(both)


@pytest.mark.parametrize("saved_before", [False, True])
def test_a_total_typed_for_a_line_below_zero_gives_it_no_figure_beside_left_out_bills(saved_before: bool) -> None:
    docs = [gas(-600, "Kent Cannery"), gas(100, "Kent Cannery"), gas(-500, "Reno Depot"), gas(700, "Reno Depot")]
    result = corrected_to(docs, 2, "activity.total", 200.0, saved_before=saved_before)
    assert result["scope_totals"]["scope1"] is None and "negative_activity_total" in asks(result)
    assert said_of(result["calculation_lines"][0]) == ([], [("activity.total", NOT_APPLIED)])


@pytest.mark.xfail(strict=True, reason="Open: electricity is worked as one run per facility, the left-out site's too, "
                                       "and a line of more than one run takes no correction")
def test_a_site_left_out_leaves_the_electricity_line_open_to_corrections() -> None:
    result = corrected_to([("CT-S2-ELEC", bill(500, "Kent Cannery")), ("CT-S2-ELEC", bill(100, "Reno Depot"))], 1,
                          "activity.total", 200.0, saved_before=False)
    assert scope2(result) > 0


# --- a total typed for a line that holds left-out and counted bills ---------------------------------------------------
NOT_APPLIED = ("Not applied: this line holds facilities with different shares. Correct the record in Supporting "
               "documents.")
MMBTU = (53.06 + 0.001 * 28 + 0.0001 * 265) / 1000  # t CO2e per MMBtu of natural gas (EPA Hub 2025 Table 1, AR5)
DIESEL = 10.21 / 1000  # t CO2 per gallon (Table 2)
R410A = 0.45359237 / 1000 * 1924  # t CO2e per pound (Table 12)


def service(pounds: float, site: str, **more: Any) -> tuple[str, dict[str, Any]]:
    return "CT-S1-REFRSVC", {**_refrigerant("R-410A", "2025-05-01", added=pounds), "facility_name": (site, None), **more}


TYPED = {  # the counted bill, the left-out one, the input, the total typed, the tonnes and quantity of the counted bill
    "gas": (gas(300, "Kent Cannery"), gas(210, "Reno Depot"), "activity.total", 520.0, 300 * MMBTU, 300),
    "therms": (gas(3000, "Kent Cannery", "therm"), gas(2100, "Reno Depot", "therm"), "activity.total", 520.0,
               300 * MMBTU, 3000),
    "mobile": (diesel(500, "Kent Cannery"), diesel(50, "Reno Depot"), "activity.total", 540.0, 500 * DIESEL, 500),
    "refrigerant": (service(10, "Kent Cannery"), service(8, "Reno Depot"), "P_S", 17.5, 10 * R410A, 10),
    "a refrigerant term with no bill": (service(10, "Kent Cannery"), service(8, "Reno Depot"), "C_D", 4.0, 10 * R410A, 10),
}


def said_of(line: dict[str, Any]) -> tuple[list[str], list[tuple[str, str]]]:
    said = line.get("decisions") or {"applied": [], "not_applied": []}
    return [d["id"] for d in said["applied"]], [(d["id"], d["message"]) for d in said["not_applied"]]


def working_sheet(result: dict[str, Any], held: dict[str, Any]) -> str:
    from backend.app.services import workpaper_export_service as wx

    book = wx.build_workbook(engagement=held, recalculation=result, register={}, items=[], exported_by="t@example.com")
    import io

    from openpyxl import load_workbook

    return "\n".join(str(c) for row in load_workbook(io.BytesIO(book))["Working"].iter_rows(values_only=True)
                     for c in row if c is not None)


@pytest.mark.parametrize("saved_before", [False, True])
@pytest.mark.parametrize("case", TYPED)
def test_a_typed_total_is_not_applied_beside_a_left_out_bill(case: str, saved_before: bool) -> None:
    kept, theirs, input_id, value, tonnes, quantity = TYPED[case]
    held = engagement(excluded=[RENO])
    plain = worked([kept, theirs], held, 1)
    result = corrected_to([kept, theirs], 1, input_id, value, saved_before=saved_before)
    assert scope1(result) == pytest.approx(tonnes, rel=1e-4)
    line, before = result["calculation_lines"][0], plain["calculation_lines"][0]
    assert said_of(line) == ([], [(input_id, NOT_APPLIED)])
    # the working, and the summary shown while it loads, are the ones with nothing typed
    assert line["trace"]["inputs"] == before["trace"]["inputs"] and line["trace"]["steps"] == before["trace"]["steps"]
    assert {k: v for k, v in line.items() if k not in ("trace", "decisions")} == {
        k: v for k, v in before.items() if k not in ("trace", "decisions")}
    assert ask_tools._counted_step1(line)["quantity"] == pytest.approx(quantity)
    assert "Decided input" not in working_sheet(result, held)


@pytest.mark.parametrize("saved_before", [False, True])
@pytest.mark.parametrize("case", TYPED)
def test_a_typed_total_counts_again_when_both_sites_do(case: str, saved_before: bool) -> None:
    """The Accept undone, or a list that holds both sites: applied if it replaced what the line adds up to now."""

    kept, theirs, input_id, value, _, _ = TYPED[case]
    left_out, undone = engagement(excluded=[RENO]), engagement()
    both_listed = engagement(facilities=[KENT, {"facilityId": "F2", "name": "Reno Depot", "gridRegion": "NYUP"}])
    docs = [kept, theirs]
    shown = worked(docs, undone if saved_before else left_out, 1)
    events = correction(shown, shown["calculation_lines"][0]["key"], input_id, value)

    def result(held: dict[str, Any], *more: tuple[str, dict[str, Any]]) -> dict[str, Any]:
        store = FakeStore()
        for i, (kind, record) in enumerate([*docs, *more]):
            store.add_document(("KEPT-0", "LEFT-1", "KEPT-2")[i], kind, [record])
        return _service(store).recalculate(held, _own, line_decisions=events, with_traces=True)

    alone = recalculated([kept], excluded=[])
    assert said_of(the_line(result(left_out))) == ([], [(input_id, NOT_APPLIED)])
    for held in (undone, both_listed):
        again = result(held)
        assert said_of(the_line(again)) == ([input_id], [])
        quantity = TYPED[case][5]
        typed = value if case != "a refrigerant term with no bill" else 10 + 8 + value
        assert scope1(again) == pytest.approx(scope1(alone) * typed / quantity)
        if case == "a refrigerant term with no bill":
            continue
        # another bill since: what it replaced is not there any more
        changed = the_line(result(held, kept))
        assert [d["reason"] for d in changed["decisions"]["not_applied"]] == ["stale"]
        assert changed["decisions"]["not_applied"][0]["message"].endswith("Decide again.")


@pytest.mark.parametrize("saved_before", [False, True])
@pytest.mark.parametrize("input_id", ["ef.CO2", "gwp.CO2", "unit_conversion"])
def test_a_typed_value_that_adds_up_no_bills_keeps_working(input_id: str, saved_before: bool) -> None:
    kept, theirs = gas(300, "Kent Cannery"), gas(210, "Reno Depot")
    alone = corrected_to([kept], 0, input_id, 1.5, saved_before=False)
    both = corrected_to([kept, theirs], 1, input_id, 1.5, saved_before=saved_before)
    assert said_of(the_line(both)) == ([input_id], [])
    assert scope1(both) == pytest.approx(scope1(alone)) and scope1(alone) != pytest.approx(300 * MMBTU)


@pytest.mark.parametrize("saved_before", [False, True])
@pytest.mark.parametrize("tag", ["#natural-gas.MMBtu", "#natural-gas.scf"])
def test_the_total_of_one_unit_of_a_line_is_not_applied_either(tag: str, saved_before: bool) -> None:
    docs = [gas(300, "Kent Cannery"), gas(2100, "Kent Cannery", "scf"), gas(900, "Reno Depot", "scf")]
    held = engagement(excluded=[RENO])
    line = the_line(worked(docs, engagement() if saved_before else held, 1))
    made = event(line["key"], f"input|activity.total{tag}|recomputed", "edited", 520.0, tag.split(".")[1])
    made["record"]["decision"]["basis"] = basis_of({**line["trace"], "named": True},
                                                   line["trace"]["inputs"][f"activity.total{tag}"])

    def result(where: dict[str, Any]) -> dict[str, Any]:
        store = FakeStore()
        for i, (kind, record) in enumerate(docs):
            store.add_document(("KEPT-0", "KEPT-1", "LEFT-2")[i], kind, [record])
        return _service(store).recalculate(where, _own, line_decisions=[made], with_traces=True)

    assert said_of(the_line(result(engagement()))) == ([f"activity.total{tag}"], [])
    assert said_of(the_line(result(held))) == ([], [(f"activity.total{tag}", NOT_APPLIED)])
    assert scope1(result(held)) == pytest.approx(scope1(recalculated(docs[:2])))


def test_an_electricity_total_typed_before_a_left_out_bill_joined_the_line_is_not_applied() -> None:
    kept, theirs = elec_doc(500, "Kent Cannery"), elec_doc(50, "Reno Depot")
    shown = worked([kept], engagement())
    events = correction(shown, the_line(shown)["key"], "activity.total", 520.0)
    assert events
    store = FakeStore()
    for name, (kind, record) in (("KEPT-0", kept), ("LEFT-1", theirs)):
        store.add_document(name, kind, [record])
    result = _service(store).recalculate(engagement(excluded=[RENO]), _own, line_decisions=events, with_traces=True)
    assert said_of(the_line(result)) == ([], [("activity.total", NOT_APPLIED)])
    for scope in ("scope2_location", "scope2_market"):
        assert scope2(result, scope) == pytest.approx(scope2(recalculated([kept]), scope)) and scope2(result, scope)


def company_steam(docs: list[tuple[str, dict[str, Any]]], held: dict[str, Any],
                  events: list[dict[str, Any]] | None = None, heat: dict[str, float] | None = None) -> dict[str, Any]:
    """Steam bills a reviewer put on one line of their own for the whole company."""

    from backend.app.services import calculation_lines as cl

    lines = cl.normalize_evidence_lines([{"category": "purchased_energy", "level2_label": "Steam", "level2": "steam",
                                          "anchor_kind": "company", "label": "Every site"}])
    settings = {**held["settings"], "evidenceLines": lines, "recalculation": {
        **held["settings"]["recalculation"], "steam_heat_content": heat or dict.fromkeys(("Kent Cannery", "Reno Depot"), 1000.0)}}
    store = FakeStore()
    for i, (kind, record) in enumerate(docs):
        store.add_document("LEFT" if record["facility_name"][0] == "Reno Depot" else f"KEPT-{i}", kind, [record])
    first = _service(store).recalculate({**held, "settings": settings}, _own)
    moved = {row["document_id"]: {"placements": [{"from": line["key"], "to": lines[0]["key"]}]}
             for line in first["calculation_lines"] for row in line["step1"]["rows"]}
    return _service(store).recalculate({**held, "settings": settings}, _own, moved, line_decisions=events,
                                       with_traces=True)


@pytest.mark.parametrize("reno_first", [False, True])
@pytest.mark.parametrize("unit, kind", [("MMBtu", "energy"), ("klb", "mass")])
def test_steam_of_a_left_out_site_on_a_company_wide_line(unit: str, kind: str, reno_first: bool) -> None:
    held = engagement(excluded=[RENO])
    kept, theirs = [steam(500, "Kent Cannery", unit)], steam(50, "Reno Depot", unit)
    if reno_first:
        theirs[1]["service_period_start"] = ("2024-12-31", None)
        kept[0][1]["service_period_start"] = ("2025-01-02", None)
    docs = [*kept, theirs]
    plain, alone = company_steam(docs, held), company_steam(kept, held)
    assert scope2(alone) and scope2(plain) == pytest.approx(scope2(alone))
    line = the_line(plain)
    assert len(line["step1"]["rows"]) == 2
    typed = correction(plain, line["key"], kind, 520.0)
    result = company_steam(docs, held, typed)
    assert said_of(the_line(result)) == ([], [(kind, NOT_APPLIED)])
    assert scope2(result) == pytest.approx(scope2(alone))
    record = next(row for row in line["trace"]["inputs"][kind]["rows"] if "KEPT" in row["id"])["id"]
    one = company_steam(docs, held, correction(plain, line["key"], f"{kind}/{record}", 100.0))
    assert said_of(the_line(one)) == ([f"{kind}/{record}"], [])
    own = [event(line["key"], "choice|ef_option|", "edited", "supplier_specific"),  # twice EPA's 66.33, 1.25 and 0.125
           *(made for gas, value in (("CO2", 132.66), ("CH4", 2.5), ("N2O", 0.25))
             for made in correction(plain, line["key"], f"supplier_ef.{gas}", value))]
    factor = company_steam(docs, held, own)
    assert len(said_of(the_line(factor))[0]) == 4
    for scope in ("scope2_location", "scope2_market"):
        assert scope2(one, scope) == pytest.approx(scope2(alone, scope) / 5)
        assert scope2(factor, scope) == pytest.approx(2 * scope2(alone, scope))
    assert "consolidated_share" not in [*asks(one), *asks(factor), *asks(result)]
    assert ask_tools._counted_step1(the_line(one))["quantity"] == pytest.approx(100)


def chosen_method(key: str, method: str, *values: tuple[str, float, str], kind: str = "") -> list[dict[str, Any]]:
    return [event(key, "choice|method|", "edited", method),
            *([event(key, "choice|equipment_type|", "edited", kind)] if kind else []),
            *(event(key, f"input|{name}|recomputed", "edited", value, unit) for name, value, unit in values)]


def test_the_screening_method_counts_no_equipment_of_a_left_out_site() -> None:
    def unit(site: str, name: str, capacity: float) -> tuple[str, dict[str, Any]]:
        return service(10, site, equipment_id=(name, None), equipment_capacity=(capacity, "lb"))

    docs = [unit("Kent Cannery", "AC-1", 100), unit("Reno Depot", "AC-2", 300)]
    held = engagement(excluded=[RENO])
    events = chosen_method(the_line(worked(docs, held, 1))["key"], "screening", kind="stand_alone_commercial")
    alone, both = (figures_of(some, left=n, held=held, events=events) for some, n in ((docs[:1], 0), (docs, 1)))
    assert alone["scopes"]["scope1"] == pytest.approx(100 * 0.15 * R410A, rel=1e-4)  # 15% a year (EPA Table 1)
    assert differences(alone, both) == []


def test_a_material_balance_typed_from_the_inventory_keeps_working() -> None:
    docs = [service(10, "Kent Cannery"), service(8, "Reno Depot")]
    held = engagement(excluded=[RENO])
    events = chosen_method(the_line(worked(docs, held, 1))["key"], "material_balance", ("I_B", 60.0, "lb"),
                           ("I_E", 20.0, "lb"), ("P", 10.0, "lb"), ("S", 0.0, "lb"), ("C_B", 0.0, "lb"), ("C_E", 0.0, "lb"))
    alone, both = (figures_of(some, left=n, held=held, events=events) for some, n in ((docs[:1], 0), (docs, 1)))
    assert alone["scopes"]["scope1"] == pytest.approx(50 * R410A, rel=1e-4)
    assert differences(alone, both) == []


@pytest.mark.parametrize("case", ["gas", "mobile", "refrigerant"])
def test_ask_sustentra_follows_a_corrected_record_of_a_left_out_site(case: str) -> None:
    kept, theirs, _, _, tonnes, quantity = TYPED[case]
    line = the_line(worked([kept, theirs], engagement(), 1))
    name, row = next((name, row) for name, item in line["trace"]["inputs"].items() for row in item.get("rows") or []
                     if "LEFT" in row["id"])
    made = event(line["key"], f"input|{name}/{row['id']}|recomputed", "edited", 40.0, row["recomputed"]["unit"])
    made["record"]["decision"]["basis"] = basis_of(line["trace"], row)
    store = FakeStore()
    for document, (kind, record) in (("KEPT-0", kept), ("LEFT-1", theirs)):
        store.add_document(document, kind, [record])
    result = _service(store).recalculate(engagement(excluded=[RENO]), _own, line_decisions=[made])
    assert said_of(the_line(result))[0] and scope1(result) == pytest.approx(tonnes, rel=1e-4)
    assert ask_tools._counted_step1(the_line(result))["quantity"] == pytest.approx(quantity)


def test_a_total_typed_on_a_line_of_left_out_bills_only_is_no_activity() -> None:
    result = corrected_to([gas(300, "Reno Depot")], 1, "activity.total", 520.0, saved_before=True)
    assert result["scope_totals"]["scope1"] is None
    assert ask_tools._counted_step1(the_line(result))["quantity"] == 0  # was 220


# --- nothing waits for, or is asked about, a left-out site's equipment ------------------------------------------------
def unit(site: str, name: str, capacity: float | None, pounds: float = 10, **more: Any) -> tuple[str, dict[str, Any]]:
    held = {} if capacity is None else {"equipment_capacity": (capacity, "lb")}
    return service(pounds, site, equipment_id=(name, None), **held, **more)


def screened(docs: list[tuple[str, dict[str, Any]]], left: int, *values: tuple[str, float, str],
             kind: str = "stand_alone_commercial") -> dict[str, Any]:
    """The line worked by the screening method, the last ``left`` bills being the left-out site's."""

    held = engagement(excluded=[RENO])
    key = the_line(worked(docs, held, left))["key"]
    store = FakeStore()
    for i, (kind_of_bill, record) in enumerate(docs):
        store.add_document(f"KEPT-{i}" if i < len(docs) - left else f"LEFT-{i}", kind_of_bill, [record])
    return _service(store).recalculate(held, _own, line_decisions=chosen_method(key, "screening", *values, kind=kind),
                                       with_traces=True)


def waits(result: dict[str, Any]) -> list[str]:
    return [b["message"] for b in the_line(result)["trace"]["blocking"]]


@pytest.mark.parametrize("name", ["AC-2", "AC-1"])  # a unit of its own, and one with the counted unit's number
@pytest.mark.parametrize("capacity", [None, 300])
def test_the_screening_method_waits_for_no_capacity_of_a_left_out_site(capacity: float | None, name: str) -> None:
    docs = [unit("Kent Cannery", "AC-1", 100), unit("Reno Depot", name, capacity)]
    result = screened(docs, 1)
    assert scope1(screened(docs[:1], 0)) == pytest.approx(100 * 0.15 * R410A, rel=1e-4)  # 15% a year (EPA Table 1)
    assert scope1(result) == pytest.approx(100 * 0.15 * R410A, rel=1e-4)  # 13.091, was 8.727 with no capacity
    assert waits(result) == [] and result["needs_input"] == []


def test_the_screening_method_still_waits_for_the_capacity_of_a_counted_unit() -> None:
    """Also where the left-out site's unit has the same number and a capacity: it is another unit."""

    docs = [unit("Kent Cannery", "AC-1", None), unit("Reno Depot", "AC-1", 300)]
    result = screened(docs, 1)
    assert len(waits(result)) == 1 and "AC-1" in waits(result)[0]
    assert scope1(result) == pytest.approx(10 * R410A, rel=1e-4)  # its own simple balance until then


def test_the_screening_method_waits_for_no_factor_only_a_left_out_bill_needs() -> None:
    new = ("CT-S1-REFRSVC", {**_refrigerant("R-410A", "2025-05-01", "installation", added=30, capacity=30),
                             "facility_name": ("Reno Depot", None)})
    result = screened([unit("Kent Cannery", "AC-1", 100), new], 1, ("x", 15.0, "%"), kind="")
    assert waits(result) == [] and scope1(result) == pytest.approx(100 * 0.15 * R410A, rel=1e-4)


@pytest.mark.parametrize("kind", ["stand_alone_commercial", ""])
def test_a_line_of_left_out_equipment_only_waits_for_nothing(kind: str) -> None:
    result = screened([unit("Reno Depot", "AC-2", None)], 1, kind=kind)
    assert waits(result) == [] and result["needs_input"] == [] and the_line(result)["results"]["total_co2e_t"] == 0
    assert result["scope_totals"]["scope1"] is None


@pytest.mark.parametrize("energy", ["hot_water", "chilled_water"])
def test_heat_and_cooling_of_a_left_out_site_count_nowhere(energy: str) -> None:
    def bill(quantity: float, site: str) -> tuple[str, dict[str, Any]]:
        kind, record = steam(quantity, site)
        return kind, {**record, "energy_type": (energy, None)}

    held = engagement(excluded=[RENO])
    only_theirs = worked([bill(50, "Reno Depot")], held, 1)
    assert only_theirs["scope_totals"]["scope2_location"] is None and only_theirs["scope_totals"]["scope2_market"] is None
    alone, both = (figures_of(docs, left=n, held=held) for docs, n in (
        ([bill(500, "Kent Cannery")], 0), ([bill(500, "Kent Cannery"), bill(50, "Reno Depot")], 1)))
    assert differences(alone, both) == []


@pytest.mark.parametrize("heat", [{}, {"Reno Depot": 900.0}])
def test_a_company_wide_steam_line_waits_for_no_heat_content_of_a_left_out_site(heat: dict[str, float]) -> None:
    held = engagement(excluded=[RENO])
    kept, theirs = steam(500, "Kent Cannery", "klb"), steam(50, "Reno Depot", "klb")
    content = {"Kent Cannery": 1000.0, **heat}
    plain, alone = company_steam([kept, theirs], held, heat=content), company_steam([kept], held, heat=content)
    assert scope2(plain) == pytest.approx(scope2(alone)) and scope2(alone)
    line = the_line(plain)
    assert line["trace"] is not None and waits(plain) == [] and plain["needs_input"] == alone["needs_input"]
    record = next(row for row in line["trace"]["inputs"]["mass"]["rows"] if "KEPT" in row["id"])["id"]
    one = company_steam([kept, theirs], held, correction(plain, line["key"], f"mass/{record}", 100.0), heat=content)
    for scope in ("scope2_location", "scope2_market"):
        assert scope2(one, scope) == pytest.approx(scope2(alone, scope) / 5)


@pytest.mark.parametrize("case", ["no grid region", "no vehicle data"])
def test_what_a_left_out_bill_lacks_holds_nothing_back(case: str) -> None:
    held = engagement(excluded=[RENO])
    if case == "no grid region":
        docs = [elec_doc(500, "Kent Cannery"), elec_doc(50, "Reno Depot")]
    else:
        kind, record = diesel(500, "Kent Cannery")
        docs = [(kind, {**record, "vehicle_type": ("Medium- and Heavy-Duty Vehicles", None), "model_year": (2018, None),
                        "distance": (4000, None), "distance_unit": ("mi", None)}), diesel(50, "Reno Depot")]
    alone, both = (figures_of(some, left=n, held=held) for some, n in ((docs[:1], 0), (docs, 1)))
    assert differences(alone, both) == []
    assert [n["kind"] for n in worked(docs, held, 1)["needs_input"]] == [
        n["kind"] for n in worked(docs[:1], held)["needs_input"]]
