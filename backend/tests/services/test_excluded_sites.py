"""A site the accepted facility list leaves out counts at 0%, as a facility at 0% does (Claire, 24 Dec): its bills stay
on their line, marked, and are in no total. The list's Accept keeps the sites (``settings.facilityList.excluded``)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.services import ask_tools, consolidation_basis, facility_list, facility_tables, facility_undo
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _elec, _engagement, _fill, _gas, _own, _service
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
