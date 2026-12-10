"""BE-11b: the consolidated share comes from the consolidation approach confirmed on Methodology review and is applied
on each facility and fuel calculation line; the category, scope and inventory totals, the comparisons and the workpaper
export add up the share-adjusted lines.

Every expected number below is worked by hand from the EPA Hub 2025 factors (Table 1 natural gas 53.06 kg CO2, 1 g CH4,
0.1 g N2O per MMBtu; propane 5.72 kg, 0.27 g, 0.05 g per gallon; Table 7 steam 66.33 kg, 1.25 g, 0.125 g per MMBtu;
eGRID NYUP 240.99, 0.011, 0.001 and RFCE 594.74, 0.036, 0.005 lb per MWh; R-410A GWP 1,924) and the AR5 GWPs (CH4 28,
N2O 265), never read back from the engine. Floats compare at 1e-12 relative: CI runs Python 3.12, whose ``sum()`` differs
from 3.11's in the last bits.
"""

from __future__ import annotations

import json
from io import BytesIO
from typing import Any

import jsonschema
import pytest
from openpyxl import load_workbook

from backend.app.services import consolidation_basis as cb
from backend.app.services import emissions_calculator as calc
from backend.app.services import share_totals
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.recalculation_lines import Built
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.services.calc_trace.test_calc_trace_decisions import NG_T_PER_MMBTU, event
from backend.tests.services.calc_trace.test_calc_trace_fugitive import rec
from backend.tests.services.calc_trace.test_stationary_equations import SCHEMA
from backend.tests.services.test_calculation_lines import KC, STL, _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own

CHI = {"facilityId": "fac-chi3", "name": "Chicago Plant", "address": "300 Lake Street, Chicago, IL 60601"}
A, B, C = "fac-kc01", "fac-stl2", "fac-chi3"
REGIONS = {"Kansas City Plant": "NYUP", "St Louis Plant": "RFCE"}
APPROX = {"rel": 1e-12, "abs": 1e-12}
GWP = {"CO2": 1.0, "CH4": 28.0, "N2O": 265.0}
LB = 2204.62
T_PER_LB = 0.45359237 / 1000


def close(value: float) -> Any:
    return pytest.approx(value, **APPROX)


# --- what Methodology review holds ---------------------------------------------------------------------------------
def accepted(value: Any, status: str = "accepted") -> dict[str, Any]:
    return {"decision": {"status": status, "value": value}}


def entity(name: str, facilities: list[str], equity: float | None = None, included: str | None = None,
           financial_control: Any = None) -> dict[str, Any]:
    return accepted({"name": name, "facilities": facilities, "equity_share_pct": equity,
                     "financial_control": financial_control, "included": included})


def methodology(approach: str, rows: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    records: dict[str, Any] = {cb.APPROACH_FIELD: accepted(approach)}
    records.update({f"entity:{key}": row for key, row in rows.items()})
    return cb.basis_from_records(records)


EQUITY = methodology("Equity Share", {
    "aaaa": entity("Acme Holdings", ["Kansas City Plant"], equity=100.0),
    "bbbb": entity("Acme Midwest JV", ["St Louis Plant"], equity=50.0),
    "cccc": entity("Acme Windy City", ["Chicago Plant"], equity=0.0)})
FINANCIAL = methodology("Financial Control", {  # A and B are controlled (in), C is not
    "aaaa": entity("Acme Holdings", ["Kansas City Plant"], included="Yes"),
    "bbbb": entity("Acme Midwest JV", ["St Louis Plant"], included="Yes"),
    "cccc": entity("Acme Windy City", ["Chicago Plant"], included="No")})
OPERATIONAL = methodology("Operational Control", {  # A and C are operated by the company, the JV (B) is not
    "aaaa": entity("Acme Holdings", ["Kansas City Plant"], included="Yes"),
    "bbbb": entity("Acme Midwest JV", ["St Louis Plant"], included="No"),
    "cccc": entity("Acme Windy City", ["Chicago Plant"], included="Yes")})
# Setup's shares are made different from every answer above, to show the approach wins over them
SETUP = {A: 10.0, B: 80.0, C: 100.0}
SETUP_100_50_0 = {A: 100.0, B: 50.0, C: 0.0}


def run(store: FakeStore, basis: dict[str, Any] | None = None, setup: dict[str, float] | None = None,
        with_traces: bool = False, line_decisions: list[dict[str, Any]] | None = None,
        **recalculation: Any) -> dict[str, Any]:
    settings: dict[str, Any] = {"grid_regions": REGIONS, **recalculation}
    if setup:
        settings["consolidated_shares"] = setup
    engagement: dict[str, Any] = {
        "id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "settings": {"facilities": [KC, STL, CHI], "recalculation": settings}}
    if basis is not None:
        engagement[cb.ATTACHED] = basis
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, with_traces=with_traces, line_decisions=line_decisions)


def gas_store() -> FakeStore:
    """Natural gas A 1,000 / B 400 / C 200 MMBtu, and propane 2,000 gal at B."""

    store = FakeStore()
    store.add_document("G-A", "CT-S1-FUELQTY", [_gas(1000)])
    store.add_document("G-B", "CT-S1-FUELQTY", [_gas(400, plant="St Louis Plant")])
    store.add_document("G-C", "CT-S1-FUELQTY", [_gas(200, plant="Chicago Plant")])
    store.add_document("P-B", "CT-S1-FUELQTY", [{**_gas(2000, fuel="propane", plant="St Louis Plant"),
                                                 "activity_quantity": (2000, "gal"), "activity_unit": ("gal", None)}])
    return store


def line(response: dict[str, Any], facility: str, fuel: str) -> dict[str, Any]:
    return next(ln for ln in response["calculation_lines"] if ln["facility_id"] == facility and fuel in ln["key"])


def co2e(mass: dict[str, float]) -> float:
    return mass["CO2"] + mass["CH4"] * 28 + mass["N2O"] * 265


# The lines, before their shares (t). Natural gas: kg CO2 53.06, g CH4 1, g N2O 0.1 per MMBtu.
NG_A = {"CO2": 1000 * 53.06 / 1000, "CH4": 1000 * 1 / 1e6, "N2O": 1000 * 0.1 / 1e6}  # 53.06, 0.001, 0.0001
NG_B = {"CO2": 400 * 53.06 / 1000, "CH4": 400 * 1 / 1e6, "N2O": 400 * 0.1 / 1e6}  # 21.224, 0.0004, 0.00004
NG_C = {"CO2": 200 * 53.06 / 1000, "CH4": 200 * 1 / 1e6, "N2O": 200 * 0.1 / 1e6}  # 10.612, 0.0002, 0.00002
PROPANE_B = {"CO2": 2000 * 5.72 / 1000, "CH4": 2000 * 0.27 / 1e6, "N2O": 2000 * 0.05 / 1e6}  # 11.44, 0.00054, 0.0001


def test_the_hand_worked_line_figures_are_what_the_plan_says() -> None:
    assert co2e(NG_A) == close(53.1145) and co2e(NG_B) == close(21.2458) and co2e(NG_C) == close(10.6229)
    assert co2e(PROPANE_B) == close(11.48162)


def scaled(mass: dict[str, float], share: float) -> dict[str, float]:
    return {g: v * share / 100 for g, v in mass.items()}


def total(parts: list[dict[str, float]]) -> dict[str, float]:
    return {g: sum(p[g] for p in parts) for g in ("CO2", "CH4", "N2O")}


# --- equity share: A 100%, B 50%, C 0% -----------------------------------------------------------------------------
def test_equity_share_each_line_its_own_figures() -> None:
    response = run(gas_store(), EQUITY, SETUP)
    for facility, fuel, mass, share in ((A, "natural-gas", NG_A, 100.0), (B, "natural-gas", NG_B, 50.0),
                                        (C, "natural-gas", NG_C, 0.0), (B, "propane", PROPANE_B, 50.0)):
        got = line(response, facility, fuel)
        assert got["consolidated_share_pct"] == share
        for gas in GWP:  # the pre-share figures stay on the line
            assert got["results"]["mass_t"][gas] == close(mass[gas])
            assert got["results"]["gas_co2e_t"][gas] == close(mass[gas] * GWP[gas])
        assert got["results"]["sum_co2e_t"] == close(co2e(mass))
        assert got["results"]["total_co2e_t"] == close(co2e(mass) * share / 100)
        for gas in GWP:  # and the share-adjusted ones sit beside them
            assert got["results"]["share_adjusted"]["mass_t"][gas] == close(mass[gas] * share / 100)
            assert got["results"]["share_adjusted"]["co2e_t"][gas] == close(mass[gas] * GWP[gas] * share / 100)
    assert line(response, A, "natural-gas")["results"]["total_co2e_t"] == close(53.1145)
    assert line(response, B, "natural-gas")["results"]["total_co2e_t"] == close(10.6229)  # 21.2458 x 50%
    assert line(response, C, "natural-gas")["results"]["total_co2e_t"] == 0.0
    assert line(response, B, "propane")["results"]["total_co2e_t"] == close(5.74081)  # 11.48162 x 50%


def test_equity_share_the_category_the_scope_and_the_per_gas_totals_add_the_share_adjusted_lines() -> None:
    response = run(gas_store(), EQUITY, SETUP)
    mass = total([NG_A, scaled(NG_B, 50), scaled(NG_C, 0), scaled(PROPANE_B, 50)])
    assert mass == {"CO2": close(53.06 + 10.612 + 5.72), "CH4": close(0.001 + 0.0002 + 0.00027),
                    "N2O": close(0.0001 + 0.00002 + 0.00005)}
    assert mass["CO2"] == close(69.392)
    want = 69.392 + 0.00147 * 28 + 0.00017 * 265  # 69.392 + 0.04116 + 0.04505
    assert want == close(69.47821)
    assert 53.1145 + 10.6229 + 0 + 5.74081 == close(69.47821)  # the same total, by the four lines
    category = response["categories"]["stationary_combustion"]
    for gas in GWP:
        assert category["total_mass_t"][gas] == close(mass[gas])
        assert category["total_co2e_t"][gas] == close(mass[gas] * GWP[gas])
    assert category["total_co2e"] == close(69.47821)
    scope1 = response["scope_totals"]["scope1"]
    assert scope1["total_co2e"] == close(69.47821)
    for gas in GWP:
        assert scope1["mass_t"][gas] == close(mass[gas]) and scope1["co2e_t"][gas] == close(mass[gas] * GWP[gas])
    nodes = response["rollup"]["nodes"]
    assert nodes["scope1_total"]["co2e_t"] == close(69.47821)
    assert nodes["stationary_combustion_total"]["co2e_t"] == close(69.47821)
    assert nodes["inventory_location_total"]["co2e_t"] == close(69.47821)
    assert nodes["scope1_co2"]["co2e_t"] == close(69.392)
    assert nodes["scope1_ch4"]["co2e_t"] == close(0.04116)
    assert nodes["scope1_n2o"]["co2e_t"] == close(0.04505)
    assert response["share_basis"] == "share_adjusted" and response["consolidation_approach"] == "Equity Share"
    assert "consolidated_share" not in [i["kind"] for i in response["needs_input"]]


def test_equity_share_the_comparison_against_the_companys_reported_value() -> None:
    response = run(gas_store(), EQUITY, SETUP, reported={"scope1_total": 100.0, "scope1_co2": 70.0,
                                                          "stationary_combustion_total": 69.0})
    by_key = {c["key"]: c for c in response["comparisons"]}
    assert by_key["scope1_total"]["recalculated"] == close(69.47821)
    assert by_key["scope1_total"]["difference"] == close(69.47821 - 100.0)  # -30.52179
    assert by_key["scope1_total"]["difference_pct"] == close((69.47821 - 100.0) / 100.0 * 100)  # -30.52179 %
    assert by_key["scope1_total"]["status"] == "exceeds_tolerance"
    assert by_key["scope1_co2"]["recalculated"] == close(69.392)
    assert by_key["scope1_co2"]["difference"] == close(69.392 - 70.0)
    assert by_key["stationary_combustion_total"]["recalculated"] == close(69.47821)
    assert by_key["stationary_combustion_total"]["difference"] == close(69.47821 - 69.0)
    assert by_key["stationary_combustion_total"]["status"] == "within_tolerance"  # +0.69 % of 69, inside 5 %


def test_equity_share_the_workpaper_export_totals() -> None:
    response = run(gas_store(), EQUITY, SETUP)
    book = build_workbook(engagement={"name": "E", "settings": {}}, recalculation=response, register={}, items=[],
                          exported_by="x")
    summary = {r[0]: r[1] for r in load_workbook(BytesIO(book))["Summary"].iter_rows(min_row=2, values_only=True)}
    assert summary["Scope 1 recalculated (t CO2e)"] == close(69.47821)


def test_where_each_share_comes_from_is_on_the_line_and_in_the_trace() -> None:
    response = run(gas_store(), EQUITY, SETUP, with_traces=True)
    b = line(response, B, "natural-gas")
    assert b["consolidated_share_source"] == {
        "kind": "methodology", "field": "consolidation_approach", "approach": "Equity Share",
        "entity": "Acme Midwest JV", "entity_field": "entity:bbbb", "basis": "equity_share_pct",
        "matched_by": "name"}
    assert b["excluded_from_boundary"] is False
    share = b["trace"]["inputs"]["share"]
    assert share["kind"] == "methodology" and share["depends_on"] == ["share"]
    assert share["recomputed"]["value"] == 50.0
    assert share["recomputed"]["source"] == {"kind": "methodology", "field": "consolidation_approach",
                                             "label": "Equity Share: Acme Midwest JV"}
    jsonschema.validate(b["trace"], SCHEMA)
    c = line(response, C, "natural-gas")  # equity 0%: outside the boundary, kept and marked, counted nowhere
    assert c["excluded_from_boundary"] is True and "outside_consolidation_boundary" in c["flags"]
    assert c["results"]["total_co2e_t"] == 0.0 and c["results"]["sum_co2e_t"] == close(10.6229)
    assert c["results"]["share_adjusted"]["mass_t"] == {"CH4": 0.0, "N2O": 0.0, "CO2": 0.0}
    assert response["calculation_line_inputs"]["consolidation_approach"] == "Equity Share"


# --- financial control and operational control --------------------------------------------------------------------
def test_financial_control_in_is_100_out_is_0_and_the_totals_follow() -> None:
    response = run(gas_store(), FINANCIAL, SETUP)
    assert [line(response, f, "natural-gas")["consolidated_share_pct"] for f in (A, B, C)] == [100.0, 100.0, 0.0]
    assert line(response, B, "propane")["consolidated_share_pct"] == 100.0
    source = line(response, B, "natural-gas")["consolidated_share_source"]
    assert source["kind"] == "methodology" and source["approach"] == "Financial Control"
    assert source["basis"] == "included" and source["entity"] == "Acme Midwest JV"
    assert line(response, C, "natural-gas")["excluded_from_boundary"] is True
    assert line(response, B, "natural-gas")["excluded_from_boundary"] is False
    mass = total([NG_A, NG_B, PROPANE_B])  # C is out; A and B count in full
    assert mass["CO2"] == close(53.06 + 21.224 + 11.44)  # 85.724
    assert mass["CH4"] == close(0.001 + 0.0004 + 0.00054)  # 0.00194
    assert mass["N2O"] == close(0.0001 + 0.00004 + 0.0001)  # 0.00024
    assert 85.724 + 0.00194 * 28 + 0.00024 * 265 == close(85.84192)
    assert 53.1145 + 21.2458 + 11.48162 == close(85.84192)
    category = response["categories"]["stationary_combustion"]
    for gas in GWP:
        assert category["total_mass_t"][gas] == close(mass[gas])
    assert category["total_co2e"] == close(85.84192)
    assert response["scope_totals"]["scope1"]["total_co2e"] == close(85.84192)
    assert response["rollup"]["nodes"]["inventory_location_total"]["co2e_t"] == close(85.84192)
    by_key = {c["key"]: c for c in run(gas_store(), FINANCIAL, SETUP, reported={"scope1_total": 90.0})["comparisons"]}
    assert by_key["scope1_total"]["difference"] == close(85.84192 - 90.0)  # -4.15808
    assert by_key["scope1_total"]["difference_pct"] == close((85.84192 - 90.0) / 90.0 * 100)  # -4.6200...
    assert by_key["scope1_total"]["status"] == "within_tolerance"
    assert response["consolidation_approach"] == "Financial Control"


def test_operational_control_decides_by_who_operates_the_facility() -> None:
    response = run(gas_store(), OPERATIONAL, SETUP)
    assert [line(response, f, "natural-gas")["consolidated_share_pct"] for f in (A, B, C)] == [100.0, 0.0, 100.0]
    assert line(response, B, "propane")["excluded_from_boundary"] is True
    assert line(response, C, "natural-gas")["excluded_from_boundary"] is False
    mass = total([NG_A, NG_C])  # the JV (B) is out: no natural gas and no propane of B
    assert mass["CO2"] == close(53.06 + 10.612) and mass["CH4"] == close(0.0012) and mass["N2O"] == close(0.00012)
    assert 63.672 + 0.0012 * 28 + 0.00012 * 265 == close(63.7374)  # 63.672 + 0.0336 + 0.0318
    assert 53.1145 + 10.6229 == close(63.7374)
    category = response["categories"]["stationary_combustion"]
    assert category["total_co2e"] == close(63.7374)
    for gas in GWP:
        assert category["total_mass_t"][gas] == close(mass[gas])
    # the propane the JV bought is in no total, and its category line holds exactly 0
    propane = next(ln for ln in category["lines"] if ln["key"] == "Propane")
    assert propane["mass_t"] == {"CO2": 0.0, "CH4": 0.0, "N2O": 0.0}
    assert response["scope_totals"]["scope1"]["total_co2e"] == close(63.7374)
    assert response["consolidation_approach"] == "Operational Control"


# --- no approach accepted: every share is 100, whatever Setup holds ------------------------------------------------
def test_with_no_approach_confirmed_every_share_is_100_and_the_setup_shares_are_ignored() -> None:
    plain = run(gas_store(), None, with_traces=True)
    typed = run(gas_store(), None, SETUP_100_50_0, with_traces=True)  # Setup's 100 / 50 / 0 is deprecated: not read
    assert typed["consolidation_approach"] is None
    assert typed["categories"]["stationary_combustion"]["total_co2e"] == plain["categories"][
        "stationary_combustion"]["total_co2e"]
    assert typed["scope_totals"]["scope1"]["total_co2e"] == plain["scope_totals"]["scope1"]["total_co2e"]
    assert typed["categories"]["stationary_combustion"]["total_co2e"] != close(69.47821)  # not the 100 / 50 / 0 figure
    for facility in (A, B, C):
        ln = line(typed, facility, "natural-gas")
        assert ln["consolidated_share_pct"] == 100.0 and ln["consolidated_share_source"]["kind"] == "default"
        assert ln["excluded_from_boundary"] is False and ln["share_unmapped"] is False
    share = line(typed, B, "natural-gas")["trace"]["inputs"]["share"]
    assert share["recomputed"]["source"]["label"] == "No consolidation approach accepted yet: counted in full"
    assert "depends_on" not in share  # no approach, so no Methodology decision to follow
    jsonschema.validate(line(typed, B, "natural-gas")["trace"], SCHEMA)
    assert typed["calculation_line_inputs"]["consolidated_shares"] == {}
    assert typed["calculation_line_inputs"]["unknown_facility_ids"] == []


def test_setup_shares_are_still_accepted_on_input_but_never_change_a_number_under_an_approach() -> None:
    from backend.app.services.engagement_recalculation_service import validate_recalculation_settings

    validate_recalculation_settings({"consolidated_shares": {A: 80}})  # deprecated, still valid input
    assert run(gas_store(), EQUITY, SETUP)["scope_totals"] == run(gas_store(), EQUITY)["scope_totals"]


def jv_near_miss() -> dict[str, Any] | None:
    """The 50% joint venture lists its plant as the report wrote it, not as Setup names it."""

    return methodology("Equity Share", {
        "aaaa": entity("Acme Holdings", ["Kansas City Plant"], equity=100.0),
        "bbbb": entity("Acme Midwest JV", ["St. Louis Plant, MO"], equity=50.0),  # Setup: "St Louis Plant"
        "cccc": entity("Acme Windy City", ["Chicago Plant"], equity=0.0)})


def test_a_facility_the_approach_cannot_tie_to_an_entity_is_never_counted_at_100_or_at_setups_share() -> None:
    response = run(gas_store(), jv_near_miss(), {A: 90.0, B: 100.0, C: 100.0})  # Setup says 100 for B: must not be used
    gas_b = line(response, B, "natural-gas")
    assert gas_b["share_unmapped"] is True and gas_b["consolidated_share_pct"] is None
    assert gas_b["results"]["total_co2e_t"] is None and gas_b["results"]["share_adjusted"] is None
    assert gas_b["consolidated_share_source"]["kind"] == "unmapped"
    assert gas_b["consolidated_share_source"]["unresolved"] == cb.NOT_IN_ANY_ENTITY
    assert {c["entity"] for c in gas_b["consolidated_share_source"]["candidates"]} == {
        "Acme Holdings", "Acme Midwest JV", "Acme Windy City"}
    assert gas_b["results"]["sum_co2e_t"] == close(21.2458)  # its pre-share figure is still shown
    assert "consolidated_share_unmapped" in gas_b["flags"]
    # A (100%) and C (equity 0%) are mapped by name; B counts 0 in the totals, a lower bound
    category = response["categories"]["stationary_combustion"]
    assert category["total_co2e"] == close(53.1145)  # A only: B (gas and propane) is out until it is mapped
    assert response["scope_totals"]["scope1"]["total_co2e"] == close(53.1145)
    items = [i for i in response["needs_input"] if i["kind"] == "consolidated_share_unmapped"]
    assert len(items) == 1 and items[0]["category"] == "stationary_combustion"
    assert items[0]["facility_id"] == B and "St Louis Plant" in items[0]["message"]
    assert {c["entity"] for c in items[0]["candidates"]} == {"Acme Holdings", "Acme Midwest JV", "Acme Windy City"}
    # the total is never judged complete: the comparison and the roll-up say the inputs are incomplete
    by_key = {c["key"]: c for c in run(gas_store(), jv_near_miss(), reported={"scope1_total": 69.0})["comparisons"]}
    assert by_key["scope1_total"]["inputs_incomplete"] is True
    nodes = response["rollup"]["nodes"]
    assert nodes["stationary_combustion_total"]["status"] != "complete"


def test_with_no_approach_confirmed_nothing_is_unmapped_and_the_default_is_labelled() -> None:
    response = run(gas_store(), None, {A: 90.0})
    assert not [i for i in response["needs_input"] if i["kind"].startswith("consolidated_share")]
    assert line(response, A, "natural-gas")["consolidated_share_source"]["kind"] == "default"
    assert line(response, A, "natural-gas")["share_unmapped"] is False


def test_a_reviewers_mapping_ties_the_facility_to_its_entity_and_wins_over_the_name() -> None:
    basis = {**jv_near_miss(), "mapping": {B: "entity:bbbb"}}
    response = run(gas_store(), basis, SETUP)
    gas_b = line(response, B, "natural-gas")
    assert gas_b["consolidated_share_pct"] == 50.0 and gas_b["share_unmapped"] is False
    assert gas_b["consolidated_share_source"]["matched_by"] == "reviewer"
    assert response["categories"]["stationary_combustion"]["total_co2e"] == close(69.47821)  # the 100 / 50 / 0 example
    assert not [i for i in response["needs_input"] if i["kind"] == "consolidated_share_unmapped"]
    # a mapping to an entity that is not confirmed (any more) decides nothing
    stale = {**jv_near_miss(), "mapping": {B: "entity:gone"}}
    assert line(run(gas_store(), stale, SETUP), B, "natural-gas")["share_unmapped"] is True
    # and it wins over a name that points to another entity
    other = {**EQUITY, "mapping": {B: "entity:aaaa"}}
    assert line(run(gas_store(), other, SETUP), B, "natural-gas")["consolidated_share_pct"] == 100.0


def test_the_trace_of_a_line_with_no_approach_accepted_says_so() -> None:
    response = run(gas_store(), None, {A: 90.0}, with_traces=True)
    label = line(response, A, "natural-gas")["trace"]["inputs"]["share"]["recomputed"]["source"]["label"]
    assert label == "No consolidation approach accepted yet: counted in full"


# --- certificates and a facility below 100% ----------------------------------------------------------------------
def test_certificates_with_a_facility_below_100_always_raise_the_open_item() -> None:
    with_certs = run(energy_store(), EQUITY, SETUP, certificates=[{"label": "RECs", "mwh": 600}])
    items = [i for i in with_certs["needs_input"] if i["kind"] == "certificates_vs_boundary"]
    assert len(items) == 1 and items[0]["category"] == "purchased_electricity"
    assert "St Louis Plant" in items[0]["facilities"]
    by_key = {c["key"]: c for c in with_certs["comparisons"]}
    assert by_key["scope2_market_total"]["inputs_incomplete"] is True
    # today's maths stays: coverage 600 / 2,000, then each facility at its share (0.7 A + 0.35 B)
    a, b = grid(1200, NYUP), grid(800, RFCE)
    assert with_certs["categories"]["purchased_electricity_market_based"]["total_co2e"] == close(
        co2e(total([scaled(a, 70), scaled(b, 35)])))
    # a stationary-only facility below 100% does not raise it: certificates do not touch stationary combustion
    only_gas = run(gas_store(), EQUITY, SETUP, certificates=[{"label": "RECs", "mwh": 600}])
    assert not [i for i in only_gas["needs_input"] if i["kind"] == "certificates_vs_boundary"]
    # no certificates, or every share at 100: no item
    assert not [i for i in run(energy_store(), EQUITY, SETUP)["needs_input"] if i["kind"] == "certificates_vs_boundary"]
    full = methodology("Equity Share", {k: entity(n, [f], equity=100.0) for k, n, f in (
        ("aaaa", "Acme Holdings", "Kansas City Plant"), ("bbbb", "Acme Midwest JV", "St Louis Plant"),
        ("cccc", "Acme Windy City", "Chicago Plant"))})
    assert not [i for i in run(energy_store(), full, SETUP, certificates=[{"label": "RECs", "mwh": 600}])["needs_input"]
                if i["kind"] == "certificates_vs_boundary"]


# --- a record moved across shares -------------------------------------------------------------------------------------
def moved(from_to: tuple[str, str, str], basis: dict[str, Any] | None = EQUITY, setup: dict[str, float] | None = None,
          ) -> dict[str, Any]:
    doc, source, destination = from_to
    engagement: dict[str, Any] = {
        "id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "settings": {"facilities": [KC, STL, CHI], "recalculation": {
            "grid_regions": REGIONS, **({"consolidated_shares": setup} if setup else {})}}}
    if basis is not None:
        engagement[cb.ATTACHED] = basis
    decisions = {doc: {"documentId": doc, "placements": [{
        "from": f"s1:stationary:natural-gas:{source}", "to": f"s1:stationary:natural-gas:{destination}"}]}}
    store = gas_store()
    return EngagementRecalculationService(store, store, store).recalculate(engagement, _own, decisions)


def test_a_record_moved_off_a_facility_at_0_percent_is_never_added_silently() -> None:
    result = moved(("G-C", C, A))  # Chicago (equity 0%) to Kansas City (100%)
    items = [i for i in result["needs_input"] if i["kind"] == "moved_across_share"]
    assert len(items) == 1 and items[0]["document_id"] == "G-C" and items[0]["category"] == "stationary_combustion"
    assert (items[0]["from_share_pct"], items[0]["to_share_pct"]) == (0.0, 100.0) and "Chicago Plant" in items[0]["message"]
    # it takes the destination line's share (Kansas City, 100%): Chicago's 200 MMBtu now count, and the item says so
    assert line(result, A, "natural-gas")["results"]["total_co2e_t"] == close(53.1145 + 10.6229)


def test_a_record_moved_off_a_facility_at_50_percent_onto_a_line_at_100_names_both_shares() -> None:
    result = moved(("G-B", B, A))  # St Louis (50%) to Kansas City (100%)
    [item] = [i for i in result["needs_input"] if i["kind"] == "moved_across_share"]
    assert (item["from_share_pct"], item["to_share_pct"]) == (50.0, 100.0)
    assert "50%" in item["message"] and "100%" in item["message"]
    assert line(result, A, "natural-gas")["results"]["total_co2e_t"] == close(53.1145 + 21.2458)  # at 100%, not 50%


def test_a_record_moved_between_facilities_with_the_same_share_or_not_moved_raises_nothing() -> None:
    same = methodology("Financial Control", {k: entity(n, [f], included="Yes") for k, n, f in (
        ("aaaa", "Acme Holdings", "Kansas City Plant"), ("bbbb", "Acme Midwest JV", "St Louis Plant"),
        ("cccc", "Acme Windy City", "Chicago Plant"))})
    assert not [i for i in moved(("G-B", B, A), same)["needs_input"] if i["kind"] == "moved_across_share"]
    assert not [i for i in run(gas_store(), EQUITY, SETUP)["needs_input"] if i["kind"] == "moved_across_share"]


# --- the shares can never take the recalculation down -----------------------------------------------------------------
def test_a_failure_in_the_shares_gives_the_pre_share_totals_and_an_open_item(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("unexpected shape")

    monkeypatch.setattr(share_totals, "_apply_gases", boom)
    response = run(gas_store(), EQUITY, SETUP)
    assert response["categories"]["stationary_combustion"]["total_co2e"] == close(96.46482)  # all four lines in full
    items = [i for i in response["needs_input"] if i["kind"] == "consolidated_share"]
    assert {i["category"] for i in items} >= {"stationary_combustion", "purchased_electricity"}
    assert all(i["category"] for i in items)


# --- every share at 100: nothing changes ---------------------------------------------------------------------------
def test_with_every_share_at_100_every_total_is_exactly_what_it_was() -> None:
    plain = run(gas_store())
    all_in = methodology("Equity Share", {k: entity(n, [f], equity=100.0) for k, n, f in (
        ("aaaa", "Acme Holdings", "Kansas City Plant"), ("bbbb", "Acme Midwest JV", "St Louis Plant"),
        ("cccc", "Acme Windy City", "Chicago Plant"))})
    control = methodology("Financial Control", {k: entity(n, [f], included="Yes") for k, n, f in (
        ("aaaa", "Acme Holdings", "Kansas City Plant"), ("bbbb", "Acme Midwest JV", "St Louis Plant"),
        ("cccc", "Acme Windy City", "Chicago Plant"))})
    for other in (run(gas_store(), all_in), run(gas_store(), None, {A: 100.0, B: 100.0, C: 100.0}),
                  run(gas_store(), control)):
        for key in ("categories", "scope_totals", "comparisons", "rollup", "needs_input"):
            assert other[key] == plain[key], key  # exactly equal, not merely close
        for ours, theirs in zip(other["calculation_lines"], plain["calculation_lines"], strict=True):
            assert ours["results"] == theirs["results"] and ours["consolidated_share_pct"] == 100.0
    assert plain["categories"]["stationary_combustion"]["total_co2e"] == close(
        53.1145 + 21.2458 + 10.6229 + 11.48162)  # 96.46482: the four lines in full


# --- biogenic CO2 rolls up share-adjusted ---------------------------------------------------------------------------
def test_biogenic_co2_rolls_up_after_the_share() -> None:
    store = FakeStore()
    store.add_document("G-A", "CT-S1-FUELQTY", [_gas(1000)])
    store.add_document("W-B", "CT-S1-FUELQTY", [_gas(500, fuel="wood", plant="St Louis Plant")])
    response = run(store, EQUITY, SETUP, fuel_choices={"stationary:wood": "Wood and Wood Residuals"},
                   reported={"biogenic_co2": 30.0})
    wood = next(ln for ln in response["calculation_lines"] if ln["facility_id"] == B)
    # wood, 500 MMBtu at B: 93.8 kg CO2 (biogenic), 7.2 g CH4, 3.6 g N2O per MMBtu
    biogenic, ch4, n2o = 500 * 93.8 / 1000, 500 * 7.2 / 1e6, 500 * 3.6 / 1e6  # 46.9, 0.0036, 0.0018
    assert wood["results"]["biogenic_co2_t"] == close(46.9)
    assert wood["results"]["share_adjusted"]["biogenic_co2_t"] == close(23.45)
    assert wood["results"]["total_co2e_t"] == close((ch4 * 28 + n2o * 265) * 0.5)  # 0.1008 + 0.477 = 0.5778, half
    category = response["categories"]["stationary_combustion"]
    assert category["biogenic_co2_t"] == close(biogenic * 0.5)  # 23.45
    assert category["total_mass_t"]["CO2"] == close(53.06)  # the biogenic CO2 is not in the CO2 total
    assert category["total_mass_t"]["CH4"] == close(0.001 + ch4 * 0.5)
    assert category["total_mass_t"]["N2O"] == close(0.0001 + n2o * 0.5)
    assert response["scope_totals"]["scope1"]["biogenic_co2_t"] == close(23.45)
    by_key = {c["key"]: c for c in response["comparisons"]}
    assert by_key["biogenic_co2"]["recalculated"] == close(23.45)
    assert by_key["biogenic_co2"]["difference"] == close(23.45 - 30.0)


# --- electricity, steam and refrigerants: a facility at 50% -------------------------------------------------------
def energy_store() -> FakeStore:
    store = FakeStore()
    store.add_document("E-A", "CT-S2-ELEC", [{**_elec(1200, start="2025-01-01", end="2025-12-31")}])
    store.add_document("E-B", "CT-S2-ELEC", [_elec(800, plant="St Louis Plant", start="2025-01-01", end="2025-12-31")])
    store.add_document("S-B", "CT-S2-THERMAL", [{
        "energy_type": ("steam", None), "activity_quantity": (500, "MMBtu"), "activity_unit": ("MMBtu", None),
        "facility_name": ("St Louis Plant", None), "service_period_start": ("2025-03-01", None),
        "service_period_end": ("2025-03-31", None), "account_number": ("S-1", None)}])
    store.add_document("R-B", "CT-S1-REFRSVC", [rec("R-410A", "2025-04-09", added=40, plant="St Louis Plant")])
    return store


NYUP = (240.99, 0.011, 0.001)
RFCE = (594.74, 0.036, 0.005)


def grid(mwh: float, factors: tuple[float, float, float]) -> dict[str, float]:
    return {g: mwh * f / LB for g, f in zip(("CO2", "CH4", "N2O"), factors, strict=True)}


def test_electricity_steam_and_refrigerants_at_a_facility_below_100() -> None:
    certificates = [{"label": "RECs", "mwh": 600}]  # 600 of 2,000 MWh: coverage 0.3
    response = run(energy_store(), EQUITY, SETUP, certificates=certificates)
    # location-based electricity: A (1,200 MWh NYUP) in full, B (800 MWh RFCE) at 50%
    a, b = grid(1200, NYUP), grid(800, RFCE)
    location = total([a, scaled(b, 50)])
    want = co2e(location)
    assert want == close(co2e(a) + 0.5 * co2e(b))
    cat = response["categories"]["purchased_electricity_location_based"]
    for gas in GWP:
        assert cat["total_mass_t"][gas] == close(location[gas])
    assert cat["total_co2e"] == close(want)
    assert next(ln for ln in cat["lines"] if ln["key"] == "St Louis Plant")["mass_t"]["CO2"] == close(0.5 * b["CO2"])
    assert next(ln for ln in cat["lines"] if ln["key"] == "Kansas City Plant")["mass_t"]["CO2"] == close(a["CO2"])
    # market-based: the remainder after 30% coverage, then each facility at its share
    market = total([scaled(a, 70), scaled(b, 35)])  # 70% remains; B's 70% x 50%
    assert response["categories"]["purchased_electricity_market_based"]["total_co2e"] == close(co2e(market))
    assert co2e(market) == close(0.7 * co2e(a) + 0.35 * co2e(b))
    # steam, 500 MMBtu at B (66.33 kg CO2, 1.25 g CH4, 0.125 g N2O per MMBtu) at 50%: location and market agree
    steam = {"CO2": 500 * 66.33 / 1000, "CH4": 500 * 1.25 / 1e6, "N2O": 500 * 0.125 / 1e6}
    assert steam["CO2"] == close(33.165)
    for name in ("purchased_steam_location_based", "purchased_steam_market_based"):
        part = response["categories"][name]
        for gas in GWP:
            assert part["total_mass_t"][gas] == close(steam[gas] * 0.5)
        assert part["total_co2e"] == close(co2e(steam) * 0.5)
    # refrigerant: R-410A 40 lb added at B, GWP 1,924, at 50%
    fridge = 40 * T_PER_LB
    assert response["categories"]["fugitive_refrigerants"]["total_mass_t"]["R-410A"] == close(fridge * 0.5)
    assert response["categories"]["fugitive_refrigerants"]["total_co2e"] == close(fridge * 1924 * 0.5)
    # scope totals add the categories, the inventory adds the scopes
    s1, s2 = response["scope_totals"]["scope1"], response["scope_totals"]["scope2_location"]
    assert s1["total_co2e"] == close(fridge * 1924 * 0.5)
    assert s2["total_co2e"] == close(want + co2e(steam) * 0.5)
    assert response["scope_totals"]["scope2_market"]["total_co2e"] == close(co2e(market) + co2e(steam) * 0.5)
    nodes = response["rollup"]["nodes"]
    assert nodes["inventory_location_total"]["co2e_t"] == close(fridge * 1924 * 0.5 + want + co2e(steam) * 0.5)
    assert nodes["inventory_market_total"]["co2e_t"] == close(fridge * 1924 * 0.5 + co2e(market) + co2e(steam) * 0.5)
    assert not [i for i in response["needs_input"] if i["kind"] == "consolidated_share"]
    # each of these lines carries the share and its source, as stationary lines do
    for ln in response["calculation_lines"]:
        if ln["facility_id"] == B:
            assert ln["consolidated_share_pct"] == 50.0 and ln["consolidated_share_source"]["kind"] == "methodology"


# --- a reviewer's decision on a line below 100% moves its category by the share-adjusted difference ------------------
def test_a_decided_activity_at_a_50_percent_facility_moves_the_category_by_half_the_difference() -> None:
    key = "s1:stationary:natural-gas:fac-stl2"
    before = run(gas_store(), EQUITY, SETUP)
    mmbtu = line(before, B, "natural-gas")["step2"]["result"]["quantity"]
    assert mmbtu == 400
    after = run(gas_store(), EQUITY, SETUP, line_decisions=[event(key, "input|activity.total|recomputed", "edited",
                                                                  mmbtu + 1000, "MMBtu")])
    delta = 1000 * 53.1145 / 1000  # 1,000 MMBtu more: 53.1145 t CO2e before the share
    assert NG_T_PER_MMBTU * 1000 == close(delta)
    decided = line(after, B, "natural-gas")
    assert decided["results"]["sum_co2e_t"] - line(before, B, "natural-gas")["results"]["sum_co2e_t"] == close(delta)
    assert decided["results"]["total_co2e_t"] == close((21.2458 + delta) * 0.5)  # 37.68015
    assert after["categories"]["stationary_combustion"]["total_co2e"] == close(69.47821 + delta * 0.5)  # 96.0354...
    assert after["scope_totals"]["scope1"]["total_co2e"] == close(69.47821 + 26.55725)
    assert after["categories"]["stationary_combustion"]["total_mass_t"]["CO2"] == close(69.392 + 1000 * 53.06 / 1000 * 0.5)
    assert "reviewer_decisions_applied" in after["categories"]["stationary_combustion"]["flags"]
    assert not [i for i in after["needs_input"] if i["kind"] == "consolidated_share"]


def test_a_decided_emission_factor_at_a_50_percent_facility_moves_location_and_market_by_half() -> None:
    certificates = [{"label": "RECs", "mwh": 600}]
    key = "s2:purchased_energy:electricity:fac-stl2"
    after = run(energy_store(), EQUITY, SETUP, certificates=certificates,
                line_decisions=[event(key, "input|ef.CO2|recomputed", "edited", 500.0, "lb/MWh")])
    a = grid(1200, NYUP)
    b = grid(800, RFCE)
    b = {**b, "CO2": 800 * 500.0 / LB}  # the decided CO2 factor: 500 lb per MWh, CH4 and N2O as published
    location = total([a, scaled(b, 50)])
    assert after["categories"]["purchased_electricity_location_based"]["total_co2e"] == close(co2e(location))
    assert after["categories"]["purchased_electricity_location_based"]["total_mass_t"]["CO2"] == close(
        1200 * 240.99 / LB + 0.5 * 800 * 500.0 / LB)
    market = total([scaled(a, 70), scaled(b, 35)])  # 30% covered by certificates; B's remainder at its 50%
    assert after["categories"]["purchased_electricity_market_based"]["total_co2e"] == close(co2e(market))
    assert after["scope_totals"]["scope2_location"]["total_co2e"] == close(co2e(location) + 500 * 66.33 / 1000 * 0.5
                                                                           + 0.5 * (500 * 1.25 / 1e6 * 28
                                                                                    + 500 * 0.125 / 1e6 * 265))


# --- hostile Methodology data ------------------------------------------------------------------------------------
def basis_of(rows: dict[str, Any], approach: Any = "Equity Share") -> dict[str, Any] | None:
    return cb.basis_from_records({cb.APPROACH_FIELD: accepted(approach), **{f"entity:{k}": v for k, v in rows.items()}})


def test_only_a_confirmed_approach_and_confirmed_entities_count() -> None:
    row = entity("JV", ["St Louis Plant"], equity=40.0)
    assert cb.basis_from_records({}) is None
    assert cb.basis_from_records({cb.APPROACH_FIELD: {"decision": None, "suggestion": {"value": "Equity Share"}}}) is None
    assert cb.basis_from_records({cb.APPROACH_FIELD: accepted("Equity Share", "rejected")}) is None
    assert cb.basis_from_records({cb.APPROACH_FIELD: accepted("Whatever Control")}) is None
    assert cb.basis_from_records({cb.APPROACH_FIELD: accepted(None)}) is None
    assert cb.basis_from_records({cb.APPROACH_FIELD: {**accepted("Equity Share"), "removed": True}}) is None
    pending = {"decision": None, "suggestion": {"value": {"name": "JV", "facilities": ["St Louis Plant"],
                                                          "equity_share_pct": 99.0, "included": "Yes"}}}
    removed = {**row, "removed": True}
    got = basis_of({"a": row, "b": pending, "c": removed, "d": accepted("not an entity"),
                    "e": accepted({"name": "X", "facilities": "St Louis Plant"})})
    assert got is not None and [e["name"] for e in got["entities"]] == ["JV", "X"]
    assert cb.resolve(got, "St Louis Plant").pct == 40.0  # the pending 99 and the removed row decide nothing


@pytest.mark.parametrize("name", ["st louis plant", "  St   Louis\tPlant ", "ST LOUIS PLANT"])
def test_a_facility_is_matched_to_its_entity_by_name_ignoring_case_and_spacing(name: str) -> None:
    got = basis_of({"a": entity("JV", ["St Louis Plant"], equity=40.0)})
    assert cb.resolve(got, name) == cb.Share(40.0, {
        "kind": "methodology", "field": "consolidation_approach", "approach": "Equity Share", "entity": "JV",
        "entity_field": "entity:a", "basis": "equity_share_pct", "matched_by": "name"})


def test_unicode_names_and_hostile_values_never_raise_and_never_guess() -> None:
    got = basis_of({"a": entity("Werk GmbH", ["Zürich Werk Süd", "日本工場"], equity=12.5)})
    assert cb.resolve(got, "zürich werk süd").pct == 12.5
    assert cb.resolve(got, "日本工場").pct == 12.5
    for facility in (None, "", "   ", "x" * 100_000, "Zurich Werk Sud"):  # blank, huge, near-miss
        share = cb.resolve(got, facility)  # never 100 once an approach is confirmed
        assert share.unmapped and share.pct == 0.0 and share.source["kind"] == "unmapped"
        assert share.source["unresolved"] == cb.NOT_IN_ANY_ENTITY
    # a name in two entities is ambiguous: unmapped, the two candidates named, never the first match
    twice = basis_of({"a": entity("A", ["Plant"], equity=10.0), "b": entity("B", ["plant"], equity=20.0)})
    share = cb.resolve(twice, "Plant")
    assert share.unmapped and share.source["unresolved"] == cb.IN_SEVERAL_ENTITIES
    assert [c["entity"] for c in share.source["candidates"]] == ["A", "B"]
    # ... until a reviewer maps it
    assert cb.resolve({**twice, "mapping": {"fac": "entity:b"}}, "Plant", "fac").pct == 20.0
    # an entity that does not state what the approach needs
    assert cb.resolve(basis_of({"a": entity("A", ["Plant"], equity=None)}), "Plant").source["unresolved"] == (
        cb.NO_EQUITY_SHARE)
    control = basis_of({"a": entity("A", ["Plant"], included=None)}, "Financial Control")
    share = cb.resolve(control, "Plant")
    assert share.unmapped and share.source["unresolved"] == cb.NOT_INCLUDED_CONFIRMED
    # with no approach at all, the share is 100, labelled as the default
    assert cb.resolve(None, "Plant") == cb.Share(100.0, {"kind": "default", "field": "consolidation_approach"})


def test_zero_is_outside_the_boundary_under_every_approach() -> None:
    assert cb.resolve(basis_of({"a": entity("A", ["P"], equity=0.0)}), "P").excluded is True
    assert cb.resolve(basis_of({"a": entity("A", ["P"], included="No")}, "Operational Control"), "P").excluded
    assert cb.resolve(basis_of({"a": entity("A", ["P"], included="Yes")}, "Operational Control"), "P") == cb.Share(
        100.0, {"kind": "methodology", "field": "consolidation_approach", "approach": "Operational Control",
                "entity": "A", "entity_field": "entity:a", "basis": "included", "matched_by": "name"})
    assert cb.resolve(None, "P").excluded is False


# --- Financial Control: the joint venture % the company discloses (MVP-437) --------------------------------------------
def test_financial_control_uses_the_joint_venture_pct_the_company_discloses() -> None:
    basis = basis_of({"a": entity("JV", ["P"], included="Yes", financial_control=60.0)}, "Financial Control")
    assert cb.resolve(basis, "P") == cb.Share(60.0, {
        "kind": "methodology", "field": "consolidation_approach", "approach": "Financial Control", "entity": "JV",
        "entity_field": "entity:a", "basis": "financial_control", "matched_by": "name"})
    assert cb.resolve(basis_of({"a": entity("JV", ["P"], included="Yes", financial_control=0)}, "Financial Control"),
                      "P").excluded  # a disclosed 0 is outside the boundary
    assert cb.resolve(basis_of({"a": entity("JV", ["P"], financial_control=100)}, "Financial Control"), "P").pct == 100.0
    # the in-scope answer is needed only when no % is disclosed; with none stated, the % counts
    assert cb.resolve(basis_of({"a": entity("JV", ["P"], included=None, financial_control=40.0)}, "Financial Control"),
                      "P").pct == 40.0
    # listed outside the boundary yet a % above 0 is disclosed: a contradiction, so unmapped, never a guess
    clash = cb.resolve(basis_of({"a": entity("JV", ["P"], included="No", financial_control=40.0)}, "Financial Control"),
                       "P")
    assert clash.unmapped and clash.pct == 0.0 and clash.source["unresolved"] == cb.OUTSIDE_BUT_PCT_DISCLOSED
    both_zero = cb.resolve(basis_of({"a": entity("JV", ["P"], included="No", financial_control=0.0)},
                                    "Financial Control"), "P")
    assert not both_zero.unmapped and both_zero.excluded  # out and 0%: they agree
    # other approaches never read it
    assert cb.resolve(basis_of({"a": entity("JV", ["P"], included="Yes", financial_control=60.0)}, "Operational Control"),
                      "P").pct == 100.0
    assert cb.resolve(basis_of({"a": entity("JV", ["P"], equity=30.0, financial_control=60.0)}), "P").pct == 30.0


@pytest.mark.parametrize("value", [None, "60", "sixty", True, False, [60], {"pct": 60}, float("nan")])
def test_financial_control_that_is_not_a_number_falls_back_to_in_or_out(value: Any) -> None:
    yes = cb.resolve(basis_of({"a": entity("JV", ["P"], included="Yes", financial_control=value)}, "Financial Control"), "P")
    no = cb.resolve(basis_of({"a": entity("JV", ["P"], included="No", financial_control=value)}, "Financial Control"), "P")
    if value != value:  # NaN is a float but not a percentage: not between 0 and 100
        assert yes.unmapped and yes.source["unresolved"] == cb.FINANCIAL_CONTROL_OUT_OF_RANGE
        return
    assert (yes.pct, yes.source["basis"]) == (100.0, "included") and (no.pct, no.excluded) == (0.0, True)


@pytest.mark.parametrize("value", [-0.1, 100.1, 1000, -50])
def test_financial_control_outside_0_to_100_is_unmapped_never_used(value: float) -> None:
    share = cb.resolve(basis_of({"a": entity("JV", ["P"], included="Yes", financial_control=value)}, "Financial Control"), "P")
    assert share.unmapped and share.pct == 0.0 and share.source["unresolved"] == cb.FINANCIAL_CONTROL_OUT_OF_RANGE


def test_the_open_items_for_a_bad_or_contradicting_pct_say_what_is_wrong() -> None:
    out = basis_of({"a": entity("Acme JV", ["Kansas City Plant"], included="Yes", financial_control=140.0),
                    "b": entity("Acme Two", ["St Louis Plant"], included="No", financial_control=30.0),
                    "c": entity("Acme Three", ["Chicago Plant"], included="Yes")}, "Financial Control")
    items = {i["facility_id"]: i["message"] for i in run(gas_store(), out)["needs_input"]
             if i["kind"] == "consolidated_share_unmapped"}
    assert "disclosed % for Acme JV is not between 0 and 100" in items[A]
    assert "lists Acme Two outside the boundary but also discloses a %" in items[B]
    assert C not in items


def test_a_line_with_no_facility_is_not_labelled_as_no_approach_when_one_is_accepted() -> None:
    assert share_totals._source_text({"consolidated_share_source": {"kind": "none"}}) == (
        "no facility on this line, counted in full")


def test_a_notice_is_raised_only_while_shares_are_still_typed_in_setup() -> None:
    typed = run(gas_store(), EQUITY, SETUP)
    assert typed["notices"] == [{"kind": "setup_shares_not_used", "level": "info", "message": (
        "Shares typed in Setup are no longer used; shares come from the consolidation approach accepted on "
        "Methodology Review.")}]
    assert "notices" not in run(gas_store(), EQUITY)


def test_a_joint_venture_pct_scales_the_numbers_and_the_trace_names_where_it_came_from() -> None:
    jv = methodology("Financial Control", {
        "aaaa": entity("Acme Holdings", ["Kansas City Plant"], included="Yes"),
        "bbbb": entity("Acme Midwest JV", ["St Louis Plant"], included="Yes", financial_control=50.0),
        "cccc": entity("Acme Windy City", ["Chicago Plant"], included="No")})
    response = run(gas_store(), jv, with_traces=True)
    assert response["consolidation_approach"] == "Financial Control"
    assert [line(response, f, "natural-gas")["consolidated_share_pct"] for f in (A, B, C)] == [100.0, 50.0, 0.0]
    assert response["categories"]["stationary_combustion"]["total_co2e"] == close(69.47821)  # the 100 / 50 / 0 example
    source = line(response, B, "natural-gas")["consolidated_share_source"]
    assert source["basis"] == "financial_control" and source["approach"] == "Financial Control"
    traced = line(response, B, "natural-gas")["trace"]["inputs"]["share"]["recomputed"]["source"]
    assert traced["label"] == "Financial Control: Acme Midwest JV (% the company discloses)"


# --- hostile engine state ---------------------------------------------------------------------------------------
def stationary_category() -> calc.CategoryResult:
    result = calc.stationary_combustion([calc.StationaryFuel("Natural Gas", calc.Measure(1000, "MMBtu"))])
    result.details["inputs"] = [{"fuel": "Natural Gas", "unit": "MMBtu", "quantity": 1000.0}]
    return result


def fake_line(share: float, mass: dict[str, float], family: str = "stationary") -> dict[str, Any]:
    return {"key": "k", "label": "Plant", "counts_toward": family, "consolidated_share_pct": share,
            "consolidated_share_source": {"kind": "setup"}, "results": {"mass_t": dict(mass), "biogenic_co2_t": 0.0}}


def test_lines_that_do_not_add_up_to_their_category_are_never_half_applied() -> None:
    category = stationary_category()
    categories: dict[str, Any] = {"stationary_combustion": category}
    good = fake_line(50.0, category.total_mass_t)
    built = Built(lines=[good])
    built.parts[id(good)] = [(("Natural Gas", "MMBtu"), dict(good["results"]["mass_t"]), 0.0)]
    assert share_totals.apply(categories, built, ref=_ref()) == []
    assert categories["stationary_combustion"].total_mass_t["CO2"] == close(53.06 * 0.5)

    category = stationary_category()
    categories = {"stationary_combustion": category}
    bad = fake_line(50.0, {"CO2": 1.0, "CH4": 0.0, "N2O": 0.0})  # the line holds 1 t; the category 53.06 t
    built = Built(lines=[bad])
    built.parts[id(bad)] = [(("Natural Gas", "MMBtu"), dict(bad["results"]["mass_t"]), 0.0)]
    items = share_totals.apply(categories, built, ref=_ref())
    assert [i["kind"] for i in items] == ["consolidated_share"] and items[0]["category"] == "stationary_combustion"
    assert categories["stationary_combustion"] is category  # as the calculator made it
    assert category.total_mass_t["CO2"] == close(53.06)


def test_a_mobile_line_below_100_is_reported_not_applied() -> None:
    line_ = fake_line(50.0, {"CO2": 1.0}, "mobile")
    items = share_totals.apply({}, Built(lines=[line_]), ref=_ref())
    assert items and items[0]["key"] == "consolidated_share:mobile"


def test_with_every_share_at_100_the_categories_are_not_touched() -> None:
    category = stationary_category()
    categories: dict[str, Any] = {"stationary_combustion": category}
    full = fake_line(100.0, {"CO2": 1.0})  # would not even add up: never looked at
    assert share_totals.apply(categories, Built(lines=[full]), ref=_ref()) == []
    assert categories["stationary_combustion"] is category


def _ref() -> Any:
    from backend.app.reference.emission_factor_loader import default_emission_factor_reference

    return default_emission_factor_reference()


def test_the_response_stays_json_serialisable() -> None:
    json.dumps(run(gas_store(), EQUITY, SETUP, with_traces=True))


def _fail_lines(monkeypatch: pytest.MonkeyPatch, *, key_has: str, facility: str) -> None:
    from backend.app.services import recalculation_lines as lines

    real = lines._Builder.assemble

    def flaky(self: Any, bucket: Any, share: float) -> Any:
        if bucket.line is not None and bucket.line.anchor_id == facility and key_has in bucket.line.key:
            raise RuntimeError("boom")
        return real(self, bucket, share)

    monkeypatch.setattr(lines._Builder, "assemble", flaky)


def test_a_facilitys_only_line_for_a_fuel_failing_never_leaves_its_category_silently_share_adjusted(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Propane is held by St Louis (50%) alone. Its line cannot be built, so the category's propane line has no
    calculation line behind it: it must not keep its full figure beside the other lines' shares."""

    _fail_lines(monkeypatch, key_has="propane", facility=B)
    response = run(gas_store(), EQUITY, SETUP)
    assert not any(ln["facility_id"] == B and "propane" in ln["key"] for ln in response["calculation_lines"])
    kinds = {(i["kind"], i["category"]) for i in response["needs_input"]}
    assert ("calculation_line", "stationary_combustion") in kinds
    assert ("consolidated_share", "stationary_combustion") in kinds
    category = response["categories"]["stationary_combustion"]
    assert "consolidated_share_applied" not in category["flags"]  # not share-adjusted at all: the pre-share totals
    assert response["rollup"]["categories"]["stationary_combustion"]["open_items"] >= 2


def test_an_unmapped_facilitys_line_that_fails_to_build_does_not_say_it_counts_zero(
        monkeypatch: pytest.MonkeyPatch) -> None:
    _fail_lines(monkeypatch, key_has="", facility=B)  # every line of St Louis fails
    response = run(gas_store(), jv_near_miss(), {A: 90.0, B: 100.0, C: 100.0})
    assert not any(i["kind"] == "consolidated_share_unmapped" for i in response["needs_input"])
    assert any(i["kind"] == "calculation_line" for i in response["needs_input"])
