"""PRO-97: shares and grid regions on a line that holds several facilities' bills (``line_shares``). A Company-wide line
adds up quantities and each bill keeps its own facility's share and region, so every total is what the facility lines
give. Facilities as ``test_golden_pro97``: Kansas City 100%, St Louis a 40% joint venture, Chicago 0%."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import calculation_lines as cl
from backend.app.services import line_plan
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests import pro97_golden_support as golden
from backend.tests.services import test_golden_pro97 as world
from backend.tests.services.calc_trace.test_calc_trace_decisions import NG_T_PER_MMBTU, event
from backend.tests.services.calc_trace.test_calc_trace_fugitive import rec
from backend.tests.services.test_calculation_lines import _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_line_plan import _entry, _plan

GAS = "s1:stationary:natural-gas:company"
POWER = "s2:purchased_energy:electricity:company"
COOLANT = "s1:fugitive:r-410a:company"
PLAN = _plan(stationary__natural_gas=[_entry()], purchased_energy__electricity=[_entry()], fugitive__r_410a=[_entry()])
COMPANY = {"G": GAS, "E": POWER, "R": COOLANT}
KC, STL, CHI = "Kansas City Plant", "St Louis Plant", "Chicago Plant"


def _store(*, nameless: bool = False) -> FakeStore:
    store = FakeStore()
    for index, (plant, quantity) in enumerate(((KC, 30000), (KC, 35000), (STL, 500), (CHI, 700))):
        store.add_document(f"G{index}", "CT-S1-FUELQTY", [_gas(quantity, plant=plant)])
    if nameless:
        store.add_document("G-NONE", "CT-S1-FUELQTY", [_gas(200, plant="Somewhere Else Ltd")])
    for index, (plant, mwh) in enumerate(((KC, 1200), (STL, 800), (CHI, 90))):
        store.add_document(f"E{index}", "CT-S2-ELEC", [_elec(mwh, plant=plant, start="2025-01-01", end="2025-12-31")])
    for index, (plant, pounds) in enumerate(((KC, 25), (STL, 40), (CHI, 7))):
        store.add_document(f"R{index}", "CT-S1-REFRSVC", [rec("R-410A", "2025-04-09", added=pounds, plant=plant)])
    return store


def _run(approach: str | None, *, plan: bool = True, store: FakeStore | None = None,
         regions: dict[str, str] | None = None, facilities: list[dict[str, Any]] | None = None, **kwargs: Any) -> dict[str, Any]:
    store = store or _store()
    settings: dict[str, Any] = {"recalculation": {"grid_regions": world.REGIONS if regions is None else regions}}
    if facilities is not None:
        settings["facilities"] = facilities
    if plan:
        settings[line_plan.SETTINGS_KEY] = PLAN
    # until PRO-97 task 6 files by the plan, each document is moved onto its Company-wide line as a reviewer would
    moves = {d["document_id"]: {"placements": [{"from": "supporting:unassigned", "to": COMPANY[d["document_id"][0]]}]}
             for d in store.documents} if plan else {}
    return EngagementRecalculationService(store, store, store).recalculate(
        world._engagement(settings, approach), _own, moves, **kwargs)


def _line(response: dict[str, Any], key: str) -> dict[str, Any]:
    return next(ln for ln in response["calculation_lines"] if ln["key"] == key)


def _figures(response: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for name, category in response["categories"].items():
        if category is None:
            continue
        out[f"{name}.total"] = category["total_co2e"]
        for gas, mass in category["total_mass_t"].items():
            out[f"{name}.{gas}"] = mass
    for scope, total in response["scope_totals"].items():
        if total is not None:
            out[f"{scope}.total"] = total["total_co2e"]
    return out


@pytest.mark.parametrize(("short", "approach"), golden.APPROACHES)
def test_company_wide_totals_are_the_facility_lines_added_up(short: str, approach: str | None) -> None:
    apart, together = _run(approach, plan=False), _run(approach)
    assert {ln["key"] for ln in together["calculation_lines"]} == {GAS, POWER, COOLANT}
    assert len(apart["calculation_lines"]) == 9
    want, got = _figures(apart), _figures(together)
    assert got.keys() == want.keys()
    assert got == pytest.approx(want, rel=1e-9, abs=1e-9)
    for key, level2 in ((GAS, "natural-gas"), (POWER, "electricity"), (COOLANT, "r-410a")):
        mine = _line(together, key)
        theirs = [ln for ln in apart["calculation_lines"] if ln["level2_key"] == level2]
        for part in ("sum_co2e_t", "total_co2e_t"):
            assert mine["results"][part] == pytest.approx(sum(ln["results"][part] for ln in theirs), rel=1e-9), part
        assert mine["consolidated_share_pct"] == pytest.approx(
            100 * mine["results"]["total_co2e_t"] / mine["results"]["sum_co2e_t"], rel=1e-9)
    assert [n for n in together["needs_input"] if n["kind"] in ("moved_across_share", "consolidated_share")] == []


def test_each_bill_counts_at_its_own_facilitys_share() -> None:
    gas = _line(_run("Financial Control"), GAS)
    assert gas["results"]["sum_co2e_t"] == pytest.approx(66200 * NG_T_PER_MMBTU, rel=1e-12)
    # Kansas City in full, St Louis at its 40% joint venture share, Chicago at 0
    assert gas["results"]["total_co2e_t"] == pytest.approx((65000 + 500 * 0.4) * NG_T_PER_MMBTU, rel=1e-12)
    assert gas["results"]["share_adjusted"]["co2e_t"]["CO2"] == pytest.approx(
        gas["results"]["gas_co2e_t"]["CO2"] * gas["consolidated_share_pct"] / 100, rel=1e-12)
    assert gas["consolidated_share_source"] == {"kind": "per_bill", "field": "consolidation_approach",
                                                "approach": "Financial Control"}


@pytest.mark.parametrize(("short", "approach"), golden.APPROACHES)
def test_a_bill_with_no_known_facility(short: str, approach: str | None) -> None:
    response = _run(approach, store=_store(nameless=True))
    gas = _line(response, GAS)
    counted = {"none": 66400, "operational": 65700, "financial": 65400, "equity": 65200}[short]
    assert gas["results"]["total_co2e_t"] == pytest.approx(counted * NG_T_PER_MMBTU, rel=1e-12)
    asked = [n for n in response["needs_input"] if n["kind"] == "consolidated_share_unmapped"]
    if short != "equity":
        assert asked == []
        return
    assert [(n["key"], n["facility"]) for n in asked] == [(f"consolidated_share_unmapped:{GAS}", None)]
    assert asked[0]["message"] == ("Natural gas, Company-wide: 1 record names no facility in the facility list, so "
                                   "under Equity Share it has no share and is not counted.")


def test_a_facility_with_no_grid_region_empties_the_line_and_the_scope() -> None:
    regions = {KC: "NYUP", STL: "RFCE"}  # Chicago has none, and no ZIP code to find one by
    sites = [{k: v for k, v in f.items() if k != "address"} for f in world.FACILITIES]
    apart = _run(None, plan=False, regions=regions, facilities=sites)
    together = _run(None, regions=regions, facilities=sites)
    power = _line(together, POWER)
    assert power["results"] is None and power["step1"]["total"] == {"quantity": 2090, "unit": "MWh"}
    assert len(power["step1"]["rows"]) == 3
    for side in ("location_based", "market_based"):
        assert together["categories"].get(f"purchased_electricity_{side}") is None
    assert together["scope_totals"]["scope2_location"] is None
    assert together["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(
        apart["scope_totals"]["scope1"]["total_co2e"], rel=1e-9)
    # facility lines are as they were: the two known regions are still calculated
    assert apart["categories"]["purchased_electricity_location_based"] is not None


def test_two_grid_regions_keep_their_own_factors_and_add_up_in_step_1() -> None:
    power = _line(_run(None), POWER)
    assert power["step1"]["total"] == {"quantity": 2090, "unit": "MWh"}
    assert power["step2"]["result"]["quantity"] == 2090
    assert [r["activity"]["value"] for r in power["step3"]["gases"] if r["gas"] == "CO2"] == [90, 1200, 800]
    assert len({r["ef"]["value"] for r in power["step3"]["gases"] if r["gas"] == "CO2"}) == 3
    assert "mixed_units_or_fuels" not in power["flags"]
    traced = _line(_run(None, with_traces=True), POWER)["trace"]
    assert traced is not None and traced["result"]["recomputed"] == pytest.approx(power["results"]["total_co2e_t"])


def _row(line: dict[str, Any], document: str) -> str:
    return next(r["id"] for r in line["trace"]["inputs"]["activity.total"]["rows"] if r["id"].startswith(document + "/"))


@pytest.mark.parametrize(("short", "approach"), golden.APPROACHES)
def test_a_changed_record_counts_at_its_facilitys_share_and_region(short: str, approach: str | None) -> None:
    if short == "equity":
        approach = "Equity Share"
    for key, document, changed, unit, facility_key in (
            (POWER, "E1", 1800, "MWh", "s2:purchased_energy:electricity:fac-stl2"),
            (GAS, "G2", 1500, "MMBtu", "s1:stationary:natural-gas:fac-stl2")):
        answers = []
        for plan, line_key in ((True, key), (False, facility_key)):
            row = _row(_line(_run(approach, plan=plan, with_traces=True), line_key), document)
            edit = event(line_key, f"input|activity.total/{row}|recomputed", "edited", changed, unit)
            answers.append(_run(approach, plan=plan, line_decisions=[edit], with_traces=True))
        together, apart = answers
        assert _line(together, key)["decisions"]["not_applied"] == []
        assert _figures(together) == pytest.approx(_figures(apart), rel=1e-9, abs=1e-9)
        line = _line(together, key)
        assert line["trace"]["result"]["recomputed"] == pytest.approx(line["results"]["total_co2e_t"], rel=1e-9)


def test_the_total_of_a_multi_region_line_cannot_be_typed_over() -> None:
    edit = event(POWER, "input|activity.total|recomputed", "edited", 1, "MWh")
    response = _run(None, line_decisions=[edit])
    assert [n["reason"] for n in _line(response, POWER)["decisions"]["not_applied"]] == ["line_mixes_runs"]
    assert _figures(response) == _figures(_run(None))


def test_a_custom_line_follows_the_same_rule() -> None:
    name = "Boilers"
    anchor = cl.named_anchor_id("custom", name)
    own = cl.normalize_evidence_lines([{"category": "stationary", "level2_label": "Natural gas",
                                        "anchor_kind": "custom", "anchor_id": anchor, "label": name}])
    store = _store()
    key = own[0]["key"]
    moves = {"G2": {"placements": [{"from": "s1:stationary:natural-gas:fac-stl2", "to": key}]}}
    settings = {"evidenceLines": own, "recalculation": {"grid_regions": world.REGIONS}}
    response = EngagementRecalculationService(store, store, store).recalculate(
        world._engagement(settings, "Financial Control"), _own, moves)
    line = _line(response, key)
    assert line["consolidated_share_pct"] == 40
    assert line["results"]["total_co2e_t"] == pytest.approx(500 * 0.4 * NG_T_PER_MMBTU, rel=1e-12)
    assert [n for n in response["needs_input"] if n["kind"] == "moved_across_share"] == []
