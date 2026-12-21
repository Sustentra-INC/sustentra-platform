"""PRO-114: every number on the stationary calculation panel a reviewer can change for one line. Besides the ones that
were already decidable (the activity and its records, the per-unit emission factors, the site heat content and carbon
content), the Step 2 conversion factor, the consolidated share and Eq. 2's per-energy emission factors: each is
audited and reversible like the others (it is one more decision stream), flows into the line and its category, and is
reported when it cannot be used. Fictional data."""

from __future__ import annotations

from typing import Any

import jsonschema
import pytest

from backend.app.services import calc_line_review as review
from backend.app.services.calc_trace import decisions
from backend.app.services.request_service import Actor
from backend.tests.services.calc_trace.test_calc_trace_decisions import block, event, line_of
from backend.tests.services.calc_trace.test_stationary_equations import (
    COAL, COAL_KW, HHV, PROPANE, SCHEMA, coal_store, hhv, mass, pick, propane_store, run, worked,
)
from datetime import UTC, datetime

CAT = "stationary_combustion"
ACTOR = Actor(user_id="u1", name="Ann Reviewer", login="ann@acme.test")
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
SHARE, FACTOR = "input|share|recomputed", "input|unit_conversion|recomputed"


def ef2(gas: str, value: float, unit: str, key: str = COAL) -> dict[str, Any]:
    return event(key, f"input|ef2.{gas}|recomputed", "edited", value, unit)


def trace_of(response: dict, key: str = COAL) -> dict:
    return line_of(response, key)["trace"]


def reasons(response: dict, key: str = COAL) -> dict[str, str]:
    return {n["id"]: n["reason"] for n in line_of(response, key)["decisions"]["not_applied"]}


# --- which inputs a reviewer can change, and the rule the POST uses ------------------------------------------------
def test_the_panels_inputs_are_marked_editable_and_other_panels_keep_their_rules() -> None:
    trace = trace_of(worked(coal_store(), COAL, []))
    editable = {i for i, item in trace["inputs"].items() if item["decidable"]}
    assert {"activity.total", "ef.CO2", "ef.CH4", "ef.N2O", "hhv", "cc", "unit_conversion", "share",
            "ef2.CO2", "ef2.CH4", "ef2.N2O"} <= editable
    for fixed in ("gwp.CO2", "fuel_to_kg", "co2_per_c"):  # set for the whole engagement, or a constant
        assert trace["inputs"][fixed]["decidable"] is False and trace["inputs"][fixed]["why_not"]
    assert decisions.not_decidable("share") is not None and decisions.not_decidable("share", "steam") is not None
    assert decisions.not_decidable("share", "stationary") is None
    assert decisions.not_decidable("unit_conversion", "mobile") is not None
    assert decisions.not_decidable("ef2.CO2", "stationary") is None and decisions.not_decidable("ef2.CO2") is not None


def test_the_decision_post_takes_the_new_inputs_with_a_reason_and_refuses_them_on_another_panel() -> None:
    trace = trace_of(worked(coal_store(), COAL, []))
    for input_id, value, unit in (("share", 80.0, "%"), ("unit_conversion", 1.1, "short_ton/short_ton"),
                                  ("ef2.CO2", 90.0, "kg/MMBtu")):
        item = trace["inputs"][input_id]
        made = review.decide_input({}, item, None, "recomputed", "edit", value=value, unit=unit,
                                   reason="Per the supplier's letter", actor=ACTOR, now=NOW,
                                   basis=review.basis_of(trace, item), panel="stationary")
        assert made["decision"]["status"] == "edited" and made["decision"]["value"] == value
        assert made["decision"]["by"]["name"] == "Ann Reviewer" and made["decision"]["at"]
        with pytest.raises(review.ReviewInvalid):  # a reason is required, as for every recomputed edit
            review.decide_input({}, item, None, "recomputed", "edit", value=value, unit=unit, actor=ACTOR, now=NOW,
                                panel="stationary")
        with pytest.raises(review.Refused):
            review.decide_input({}, item, None, "recomputed", "edit", value=value, unit=unit, reason="x",
                                actor=ACTOR, now=NOW, panel="steam")
        reverted = review.decide_input(
            {"field_id": "x", "suggestion": None, "decision": made["decision"], "history": made["history"]}, item, None,
            "recomputed", "revert", actor=ACTOR, now=NOW, panel="stationary")
        assert reverted["decision"]["status"] == "pending"


# --- Step 2's unit conversion factor ----------------------------------------------------------------------------------
def test_a_decided_conversion_factor_moves_the_line_and_the_scope_1_category() -> None:
    store = coal_store()
    default = run(store, **COAL_KW)
    after = worked(store, COAL, [event(COAL, FACTOR, "edited", 1.1, "short_ton/short_ton")])
    line, trace = line_of(after, COAL), trace_of(after)
    before = line_of(default, COAL)["results"]["total_co2e_t"]
    assert line["results"]["total_co2e_t"] == pytest.approx(before * 1.1, rel=1e-12)
    assert mass(trace, "CO2") == pytest.approx(2325.0 * 1.1, rel=1e-12)
    assert line["step2"]["factor"] == 1.1 and line["step2"]["result"]["quantity"] == pytest.approx(1100.0)
    assert after["categories"][CAT]["total_co2e"] == pytest.approx(before * 1.1, rel=1e-12)
    side = trace["inputs"]["unit_conversion"]["recomputed"]
    assert side["value"] == 1.1 and side["status"] == "edited"
    assert side["source"]["by"] == "Rev Iewer" and side["source"]["at"] and side["source"]["reason"]
    assert "reviewer_decisions_applied" in line["flags"]
    jsonschema.validate(trace, SCHEMA)


def test_the_conversion_factor_flows_into_eq2_and_reverting_gives_the_default_back() -> None:
    store = coal_store()
    events = [hhv(), pick("CO2", "eq_2"), event(COAL, FACTOR, "edited", 2.0, "short_ton/short_ton")]
    assert mass(trace_of(worked(store, COAL, events)), "CO2") == pytest.approx(2 * 2378.64, rel=1e-12)
    default = line_of(run(store, **COAL_KW), COAL)["results"]["total_co2e_t"]
    reverted = worked(store, COAL, [event(COAL, FACTOR, "pending", None)])
    assert line_of(reverted, COAL)["results"]["total_co2e_t"] == default
    assert reverted["categories"][CAT]["total_co2e"] == pytest.approx(default, rel=1e-12)


def test_a_conversion_factor_that_is_not_above_zero_is_never_used() -> None:
    store = coal_store()
    default = line_of(run(store, **COAL_KW), COAL)["results"]["total_co2e_t"]
    after = worked(store, COAL, [event(COAL, FACTOR, "edited", -1, "short_ton/short_ton")])
    assert line_of(after, COAL)["results"]["total_co2e_t"] == default
    assert reasons(after)["unit_conversion"] == "invalid_value"
    wrong = worked(store, COAL, [event(COAL, FACTOR, "edited", 1.5, "kg/short_ton")])
    assert reasons(wrong)["unit_conversion"] == "unit_mismatch"


# --- the consolidated share --------------------------------------------------------------------------------------------
def test_a_decided_share_moves_the_line_and_the_category_by_that_share() -> None:
    store = coal_store()
    default = run(store, **COAL_KW)
    full = line_of(default, COAL)["results"]["sum_co2e_t"]
    after = worked(store, COAL, [event(COAL, SHARE, "edited", 60, "%")])
    line, trace = line_of(after, COAL), trace_of(after)
    assert line["consolidated_share_pct"] == 60 and line["consolidated_share_source"]["kind"] == "reviewer"
    assert line["results"]["total_co2e_t"] == pytest.approx(full * 0.6, rel=1e-12)
    assert trace["result"]["recomputed"] == pytest.approx(full * 0.6, rel=1e-12)
    assert line["results"]["sum_co2e_t"] == pytest.approx(full, rel=1e-12)  # the pre-share figure is untouched
    assert after["categories"][CAT]["total_co2e"] == pytest.approx(full * 0.6, rel=1e-12)
    assert after["categories"][CAT]["total_mass_t"]["CO2"] == pytest.approx(2325.0 * 0.6, rel=1e-12)
    assert block(trace, "results.total")["recomputed"]["result"]["value"] == pytest.approx(full * 0.6, rel=1e-12)
    side = trace["inputs"]["share"]["recomputed"]
    assert side["value"] == 60 and side["source"]["by"] == "Rev Iewer" and side["source"]["reason"]
    jsonschema.validate(trace, SCHEMA)


def test_a_decided_share_replaces_the_setups_share_and_reverting_gives_it_back() -> None:
    store = coal_store()
    kw = {**COAL_KW, "consolidated_shares": {"fac-kc01": 40.0}}
    setup = line_of(worked(store, COAL, [], **kw), COAL)["results"]["total_co2e_t"]
    decided = worked(store, COAL, [event(COAL, SHARE, "edited", 90, "%")], **kw)
    assert line_of(decided, COAL)["results"]["total_co2e_t"] == pytest.approx(setup / 0.4 * 0.9, rel=1e-9)
    back = worked(store, COAL, [event(COAL, SHARE, "pending", None)], **kw)
    assert line_of(back, COAL)["results"]["total_co2e_t"] == pytest.approx(setup, rel=1e-12)
    assert back["categories"][CAT]["total_co2e"] == pytest.approx(setup, rel=1e-9)


def test_a_share_above_100_is_never_used() -> None:
    store = coal_store()
    after = worked(store, COAL, [event(COAL, SHARE, "edited", 120, "%")])
    assert line_of(after, COAL)["consolidated_share_pct"] == 100.0 and reasons(after)["share"] == "invalid_value"
    assert after["categories"][CAT]["total_co2e"] == pytest.approx(
        line_of(run(store, **COAL_KW), COAL)["results"]["total_co2e_t"], rel=1e-12)


# --- Eq. 2's per-energy emission factors -----------------------------------------------------------------------------
def test_a_decided_per_energy_factor_moves_the_gas_the_line_and_the_category() -> None:
    store = coal_store()
    base = worked(store, COAL, [hhv(), pick("CO2", "eq_2")])
    after = worked(store, COAL, [hhv(), pick("CO2", "eq_2"), ef2("CO2", 90.0, "kg/MMBtu")])
    assert mass(trace_of(after), "CO2") == pytest.approx(1000 * 25.5 * 90.0 / 1000, rel=1e-12)
    line = line_of(after, COAL)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(2295.0, rel=1e-12)
    delta = (2378.64 - 2295.0) * 1.0
    assert base["categories"][CAT]["total_mass_t"]["CO2"] - after["categories"][CAT]["total_mass_t"]["CO2"] \
        == pytest.approx(delta, rel=1e-9)
    assert after["categories"][CAT]["total_co2e"] == pytest.approx(line["results"]["total_co2e_t"], rel=1e-12)
    side = trace_of(after)["inputs"]["ef2.CO2"]["recomputed"]
    assert side["value"] == 90.0 and side["status"] == "edited" and side["source"]["by"] == "Rev Iewer"
    row = next(r for r in line["step3"]["gases"] if r["gas"] == "CO2")
    assert row["ef"]["value"] == 90.0 and row["mass_t"] == pytest.approx(2295.0, rel=1e-12)
    jsonschema.validate(trace_of(after), SCHEMA)


def test_each_gas_takes_its_own_per_energy_factor() -> None:
    store = coal_store()
    events = [hhv(), pick("CH4", "eq_2"), pick("N2O", "eq_2"), ef2("CH4", 20.0, "g/MMBtu"), ef2("N2O", 3.0, "g/MMBtu")]
    trace = trace_of(worked(store, COAL, events))
    assert mass(trace, "CH4") == pytest.approx(25500 * 20.0 / 1e6, rel=1e-12)
    assert mass(trace, "N2O") == pytest.approx(25500 * 3.0 / 1e6, rel=1e-12)
    assert mass(trace, "CO2") == pytest.approx(2325.0, rel=1e-12)  # CO2 stays on Eq. 1


def test_a_per_energy_factor_on_a_gas_worked_by_another_equation_is_reported_not_used() -> None:
    store = coal_store()
    default = line_of(run(store, **COAL_KW), COAL)["results"]["total_co2e_t"]
    after = worked(store, COAL, [ef2("CO2", 90.0, "kg/MMBtu")])  # CO2 is still on Eq. 1
    assert line_of(after, COAL)["results"]["total_co2e_t"] == default
    assert reasons(after)["ef2.CO2"] == "equation_not_used"


def test_a_per_energy_factor_works_on_a_fuel_sold_by_volume() -> None:
    events = [event(PROPANE, HHV, "edited", 0.091, "MMBtu/gal"), pick("CO2", "eq_2", PROPANE),
              ef2("CO2", 60.0, "kg/MMBtu", PROPANE)]
    trace = trace_of(run(propane_store(), line_decisions=events), PROPANE)
    assert mass(trace, "CO2") == pytest.approx(2350 * 0.091 * 60.0 / 1000, rel=1e-12)


def test_the_per_energy_factor_is_stale_when_the_source_moves() -> None:
    made = ef2("CO2", 90.0, "kg/MMBtu")
    made["record"]["decision"]["basis"] = '{"value":1.0,"unit":"kg/MMBtu","source":"another source","grid_region":null}'
    after = worked(coal_store(), COAL, [hhv(), pick("CO2", "eq_2"), made])
    assert mass(trace_of(after), "CO2") == pytest.approx(2378.64, rel=1e-12)
    assert reasons(after)["ef2.CO2"] == "stale"
