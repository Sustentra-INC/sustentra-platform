"""BE-11a: the stationary panel's shape. Per gas, the mass and the mtCO2e after the consolidated share (CO2, CH4, N2O),
the total block named from the line, mt and mtCO2e as the output units, the values that follow a Methodology Review
decision marked, differences on outputs only. Purely additive: every number the engine gave before is unchanged."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from backend.app.services.calc_trace import panel_shape
from backend.app.services.calc_trace.model import Column, LineTrace, TraceResult
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.services.calc_trace.panel_shape_snapshot import snapshot, without_new, without_typed_share_echo
from backend.tests.services.calc_trace.recalc_scenarios import run
from backend.tests.services.calc_trace.test_calc_trace_decisions import line_of
from backend.tests.services.calc_trace.test_stationary_equations import (
    COAL, COAL_KW, PROPANE, SCHEMA, cc, coal_store, hhv, pick, propane_store, solid_store, worked,
)
from backend.tests.services.test_calculation_lines import KC, STL, FakeStore, _gas
from backend.tests.services.test_engagement_recalculation_service import _own

# Written from the engine before BE-11a. BE-11b changed only the entries whose facility is below 100%
# (coal_eq2_share_50, coal_eq3_share_0 and share): their category, scope and comparison figures are now share-adjusted.
GOLDEN = Path(__file__).parent / "golden" / "stationary_recalculation_before_be11a.json"
ORDER = ["CO2", "CH4", "N2O"]
HUB_GWP = {"CH4": 28, "N2O": 265, "CO2": 1}  # AR5, the engagement default

# What each equation gives, worked by hand (see the arithmetic beside each), before the consolidated share.
# Propane 2,350 gal, Eq. 1 (Hub Table 1, per gallon): CO2 5.72 kg, CH4 0.27 g, N2O 0.05 g.
EQ1 = {"line": PROPANE, "mass": {"CH4": 2350 * 0.27 / 1e6, "N2O": 2350 * 0.05 / 1e6, "CO2": 2350 * 5.72 / 1e3}}
# Bituminous coal 1,000 short tons on Eq. 2 (HHV 25.5 MMBtu per short ton = 25,500 MMBtu): CO2 93.28 kg, CH4 11 g,
# N2O 1.6 g per MMBtu.
EQ2 = {"line": COAL, "mass": {"CH4": 25500 * 11 / 1e6, "N2O": 25500 * 1.6 / 1e6, "CO2": 25500 * 93.28 / 1e3}}
# The same coal, CO2 on Eq. 3 (carbon content 75%): 1,000 short tons × 907.18474 kg × 0.75 × 44/12 = 2,494,758.035 kg;
# CH4 and N2O follow onto Eq. 2.
EQ3 = {"line": COAL, "mass": {"CH4": 0.2805, "N2O": 0.0408, "CO2": 907.18474 * 0.75 * 44 / 12}}


def _expected(spec: dict[str, Any], share_pct: float) -> dict[str, Any]:
    factor = share_pct / 100
    co2e = {g: spec["mass"][g] * HUB_GWP[g] for g in ORDER}
    return {"mass": {g: spec["mass"][g] * factor for g in ORDER}, "co2e": {g: co2e[g] * factor for g in ORDER},
            "total": sum(co2e.values()) * factor}


def _response(case: str, share: float) -> dict[str, Any]:
    shares = {"consolidated_shares": {"fac-kc01": share}}
    if case == "eq1":
        return run(propane_store(), **shares)
    events = {"eq2": [hhv(), pick("CO2", "eq_2"), pick("CH4", "eq_2"), pick("N2O", "eq_2")],
              "eq3": [hhv(), cc(), pick("CO2", "eq_3")]}[case]
    return worked(coal_store(), COAL, events, **shares)


CASES = {"eq1": EQ1, "eq2": EQ2, "eq3": EQ3}


def _results_blocks(trace: dict[str, Any]) -> dict[str, dict[str, Any]]:
    step = next(s for s in trace["steps"] if s["id"] == "results")
    return {b["id"]: b for b in step["blocks"]}


def _value(blk: dict[str, Any]) -> float:
    return float(blk["recomputed"]["result"]["value"])


# --- hand-computed numbers: Eq. 1, 2, 3 at 100%, 50%, 0% ---------------------------------------------------------
def test_hand_computed_figures_are_the_plans_numbers() -> None:
    assert sum(EQ1["mass"][g] * HUB_GWP[g] for g in ORDER) == pytest.approx(13.4909035, rel=1e-12)
    assert EQ2["mass"]["CO2"] == pytest.approx(2378.64, rel=1e-12)
    assert EQ3["mass"]["CO2"] == pytest.approx(2494.758035, abs=1e-9)
    assert sum(EQ2["mass"][g] * HUB_GWP[g] for g in ORDER) == pytest.approx(2397.306, rel=1e-12)
    assert sum(EQ3["mass"][g] * HUB_GWP[g] for g in ORDER) == pytest.approx(2513.424035, abs=1e-9)


@pytest.mark.parametrize("share", [100.0, 50.0, 0.0])
@pytest.mark.parametrize("case", ["eq1", "eq2", "eq3"])
def test_share_adjusted_mass_and_co2e_per_gas_and_the_total(case: str, share: float) -> None:
    spec, want = CASES[case], _expected(CASES[case], share)
    line = line_of(_response(case, share), spec["line"])
    shaped, results = line["results"]["share_adjusted"], line["results"]
    assert list(shaped["mass_t"]) == ORDER and list(shaped["co2e_t"]) == ORDER  # always CO2, CH4, N2O
    for gas in ORDER:
        assert shaped["mass_t"][gas] == pytest.approx(want["mass"][gas], rel=1e-12, abs=0)
        assert shaped["co2e_t"][gas] == pytest.approx(want["co2e"][gas], rel=1e-12, abs=0)
    assert sum(shaped["co2e_t"].values()) == pytest.approx(results["total_co2e_t"], rel=1e-9, abs=1e-12)
    assert results["total_co2e_t"] == pytest.approx(want["total"], rel=1e-12, abs=0)
    if share == 0.0:  # nothing is counted: every share-adjusted figure is exactly 0, the pre-share figures stay
        assert all(v == 0.0 for v in [*shaped["mass_t"].values(), *shaped["co2e_t"].values()])
        assert results["sum_co2e_t"] == pytest.approx(sum(spec["mass"][g] * HUB_GWP[g] for g in ORDER), rel=1e-12)

    trace = line["trace"]
    blocks = _results_blocks(trace)
    for gas in ORDER:
        assert _value(blocks[f"results.gas.{gas}.mass"]) == pytest.approx(want["mass"][gas], rel=1e-12, abs=0)
        assert _value(blocks[f"results.gas.{gas}.co2e"]) == pytest.approx(want["co2e"][gas], rel=1e-12, abs=0)
        assert _value(blocks[f"results.gas.{gas}.mass"]) == shaped["mass_t"][gas]  # the line and the trace agree
        assert _value(blocks[f"results.gas.{gas}.co2e"]) == shaped["co2e_t"][gas]
    total = blocks["results.gas_total"]
    assert _value(total) == pytest.approx(want["total"], rel=1e-12, abs=0)
    assert _value(total) == pytest.approx(trace["result"]["recomputed"], rel=1e-9, abs=1e-12)  # to 1e-9
    assert [t["operand"]["step_ref"] for t in total["recomputed"]["terms"]] == [
        f"results.gas.{g}.co2e" for g in ORDER]  # one term per gas, in order
    assert [t["op"] for t in total["recomputed"]["terms"]] == [None, "+", "+"]
    jsonschema.validate(trace, SCHEMA)


def test_no_rounding_anywhere() -> None:
    line = line_of(_response("eq3", 60.0), COAL)
    factor = 60.0 / 100.0
    assert line["results"]["share_adjusted"]["mass_t"]["CO2"] == line["results"]["mass_t"]["CO2"] * factor
    blk = _results_blocks(line["trace"])["results.gas.CO2.mass"]
    assert blk["recomputed"]["result"]["value"] == line["results"]["mass_t"]["CO2"] * factor
    assert blk["recomputed"]["result"]["value"] != round(blk["recomputed"]["result"]["value"], 6)


def test_the_share_adjusted_blocks_follow_a_decision_worked_into_the_line() -> None:
    plain = line_of(worked(coal_store(), COAL, [], consolidated_shares={"fac-kc01": 50.0}), COAL)
    decided = line_of(_response("eq2", 50.0), COAL)
    assert _value(_results_blocks(plain["trace"])["results.gas.CO2.mass"]) == pytest.approx(2325.0 / 2, rel=1e-12)
    assert _value(_results_blocks(decided["trace"])["results.gas.CO2.mass"]) == pytest.approx(2378.64 / 2, rel=1e-12)
    assert decided["results"]["share_adjusted"]["mass_t"]["CO2"] == pytest.approx(2378.64 / 2, rel=1e-12)


# --- the total block's name ----------------------------------------------------------------------------------------
def test_the_total_block_is_named_from_the_line() -> None:
    line = line_of(_response("eq1", 100.0), PROPANE)
    total = _results_blocks(line["trace"])["results.gas_total"]
    assert total["display_name"] == "Total mtCO₂e of Kansas City Plant / Propane / Scope 1"
    assert total["label"] == total["display_name"]
    steps = [s for s in line["trace"]["steps"] if s["id"] == "results"]
    assert steps[0]["blocks"][-1]["id"] == "results.gas_total"  # the last block of the results


@pytest.mark.parametrize(("line", "name"), [
    ({"label": "Plant 1", "level2": "Natural gas", "scope": "s1"}, "Total mtCO₂e of Plant 1 / Natural gas / Scope 1"),
    ({"label": None, "level2": "Natural gas", "scope": "s1"}, "Total mtCO₂e of Natural gas / Scope 1"),
    ({"label": "", "level2": "Natural gas", "scope": "s1"}, "Total mtCO₂e of Natural gas / Scope 1"),
    ({"label": "  ", "level2": "", "scope": "s1"}, "Total mtCO₂e of Scope 1"),
    ({"level2": "Propane", "scope": "s2"}, "Total mtCO₂e of Propane / Scope 2"),
    ({"label": "Düsseldorf Werk 東京 🏭", "level2": "Natural gas", "scope": "s1"},
     "Total mtCO₂e of Düsseldorf Werk 東京 🏭 / Natural gas / Scope 1"),
    ({"label": "Plant", "level2": "Gas", "scope": "custom"}, "Total mtCO₂e of Plant / Gas / custom"),
    ({}, "Total mtCO₂e"),
])
def test_total_name_formats_including_a_missing_facility(line: dict[str, Any], name: str) -> None:
    assert panel_shape.total_name(line) == name



# --- output units ----------------------------------------------------------------------------------------------------
def test_output_units_are_marked_mt_and_mtco2e_and_the_data_keeps_t() -> None:
    trace = line_of(_response("eq2", 50.0), COAL)["trace"]
    assert trace["result"]["unit"] == "t CO2e" and trace["result"]["display_unit"] == "mtCO₂e"
    seen = set()
    for step in trace["steps"]:
        for blk in step["blocks"]:
            for column in blk["columns"]:
                if column.get("unit") == "t":
                    assert column["display_unit"] == "mt"
                    seen.add("mt")
                elif column.get("unit") == "t CO2e":
                    assert column["display_unit"] == "mtCO₂e"
                    seen.add("mtco2e")
                else:
                    assert "display_unit" not in column
    assert seen == {"mt", "mtco2e"}
    assert {c["display_unit"] for c in _results_blocks(trace)["results.gas.CH4.mass"]["columns"]
            if "display_unit" in c} == {"mt"}


def test_a_blocked_stationary_line_still_marks_its_result_unit() -> None:
    trace = LineTrace("k", "stationary", "blocked", TraceResult("t CO2e", None, None, None))
    panel_shape.complete(trace, {"scope": "s1"})
    assert trace.result.display_unit == "mtCO₂e" and trace.steps == []


# --- what follows a Methodology Review decision ----------------------------------------------------------------------
def test_values_that_follow_a_methodology_decision_are_marked() -> None:
    trace = line_of(_response("eq2", 50.0), COAL)["trace"]
    marks = {k: v.get("depends_on") for k, v in trace["inputs"].items()}
    for gas in ORDER:
        # E9: no confirmed Methodology factor decision here, the source is the default: still marked
        assert marks[f"ef.{gas}"] == ["ef_source"]
        assert marks[f"ef2.{gas}"] == ["ef_source"]
        assert marks[f"gwp.{gas}"] == ["gwp_set"]
    assert marks["share"] == ["share"]  # an accepted Equity Share approach decides it (MVP-437: Setup's is not read)
    for plain in ("activity.total", "unit_conversion", "hhv", "cc", "co2_per_c", "fuel_to_kg"):
        assert marks[plain] is None  # not a Methodology value
    # only the calculation method is a Methodology decision; the equation of a gas is a per-line choice
    assert {c["id"]: c.get("depends_on") for c in trace["choices"]} == {
        "method": ["method"], "equation:CO2": None, "equation:CH4": None, "equation:N2O": None,
        "ef_source": ["ef_source"], "gwp_set": ["gwp_set"], "unit_conversion": None}  # E9: marked also while the source is the default
    assert {c["id"] for c in trace["choices"]} == {"method", "equation:CO2", "equation:CH4", "equation:N2O", "ef_source",
                                              "gwp_set", "unit_conversion"}
    jsonschema.validate(trace, SCHEMA)


def test_a_reviewer_entered_ef_is_no_longer_a_methodology_value() -> None:
    from backend.tests.services.calc_trace.test_calc_trace_decisions import event

    edited = event(COAL, "input|ef.CO2|recomputed", "edited", 100.0, "kg/short_ton")
    trace = line_of(worked(coal_store(), COAL, [edited]), COAL)["trace"]
    assert trace["inputs"]["ef.CO2"]["recomputed"]["source"]["kind"] == "entered"
    assert "depends_on" not in trace["inputs"]["ef.CO2"]
    assert trace["inputs"]["ef.CH4"]["depends_on"] == ["ef_source"]


def test_the_share_operand_of_the_new_blocks_points_at_the_marked_input() -> None:
    blocks = _results_blocks(line_of(_response("eq1", 50.0), PROPANE)["trace"])
    for gas in ORDER:
        share = blocks[f"results.gas.{gas}.mass"]["recomputed"]["terms"][1]["operand"]
        assert share["input_id"] == "share" and share["value"] == 0.5


# --- outputs only ---------------------------------------------------------------------------------------------------
def test_differences_are_on_the_results_of_the_new_blocks_only() -> None:
    response = run(propane_store(), reported_activity={PROPANE: {"quantity": 2000, "unit": "gal"}},
                   reported_lines={PROPANE: 13.0}, consolidated_shares={"fac-kc01": 50.0})
    blocks = _results_blocks(line_of(response, PROPANE)["trace"])
    new = [b for i, b in blocks.items() if i.startswith("results.gas")]
    assert len(new) == 7
    for blk in new:
        for side in ("recomputed", "company"):
            assert blk[side] is not None
        for term in blk["recomputed"]["terms"] + blk["company"]["terms"]:
            assert "difference" not in term["operand"] and "differs" not in term["operand"]
        result = blk["recomputed"]["result"]
        assert result["difference"] == pytest.approx(result["value"] - blk["company"]["result"]["value"], abs=1e-15)
        assert "differs" in result
    # propane 2,000 gal on the company side, at the same share: CO2 5.72 kg per gal
    assert _value(blocks["results.gas.CO2.mass"]) == pytest.approx(2350 * 5.72 / 1e3 / 2, rel=1e-12)
    assert blocks["results.gas.CO2.mass"]["company"]["result"]["value"] == pytest.approx(
        2000 * 5.72 / 1e3 / 2, rel=1e-12)
    total = blocks["results.gas_total"]
    assert total["company"]["result"]["value"] == pytest.approx(
        line_of(response, PROPANE)["trace"]["result"]["company"], rel=1e-9)
    jsonschema.validate(line_of(response, PROPANE)["trace"], SCHEMA)


# --- biogenic CO2 -----------------------------------------------------------------------------------------------------
def test_a_biogenic_co2_term_stays_zero() -> None:
    response = run(solid_store("wood", 1000), consolidated_shares={"fac-kc01": 50.0}, **COAL_KW)
    line = next(ln for ln in response["calculation_lines"] if "biogenic_co2_reported_separately" in ln["flags"])
    blocks = _results_blocks(line["trace"])
    assert _value(blocks["results.gas.CO2.co2e"]) == 0.0
    total_terms = blocks["results.gas_total"]["recomputed"]["terms"]
    assert total_terms[0]["operand"]["value"] == 0.0
    assert _value(blocks["results.gas_total"]) == pytest.approx(line["results"]["total_co2e_t"], rel=1e-9)
    # the CO2 mass block matches share_adjusted.mass_t.CO2 (0): biogenic mass is never ordinary CO2 mass
    mass_block = blocks["results.gas.CO2.mass"]
    assert _value(mass_block) == 0.0 == line["results"]["share_adjusted"]["mass_t"]["CO2"]
    assert mass_block["recomputed"]["terms"][0]["operand"]["value"] == 0.0
    bio = blocks["results.gas.CO2.biogenic"]
    assert bio["display_name"] == "Biogenic CO₂ (mt) (share-adjusted)"
    assert _value(bio) == pytest.approx(820.0, rel=1e-12)  # 1,640 t at 50%
    assert _value(bio) == line["results"]["share_adjusted"]["biogenic_co2_t"]
    # the company gave no figure for the line: its cells are empty, never 0
    assert [i for i, b in blocks.items() if i.startswith("results.gas") and b.get("company")] == []
    assert bio["columns"][-1]["is_result"] and bio["columns"][-1]["display_unit"] == "mt"
    assert [b for b in blocks if b.startswith("results.gas.CO2")] == [
        "results.gas.CO2.mass", "results.gas.CO2.co2e", "results.gas.CO2.biogenic"]
    shaped = line["results"]["share_adjusted"]
    assert shaped["mass_t"]["CO2"] == 0.0 and shaped["co2e_t"]["CO2"] == 0.0
    assert shaped["biogenic_co2_t"] == pytest.approx(1640.0 / 2, rel=1e-12)  # reported apart, after the share
    jsonschema.validate(line["trace"], SCHEMA)


def test_every_record_of_a_mixed_line_has_its_period_and_operator() -> None:
    store = FakeStore()
    store.add_document("A", "CT-S1-FUELQTY", [_gas(750, "2025-01-01", "2025-01-31")])
    ccf = {**_gas(-1000, "2025-02-01", "2025-02-28"), "activity_quantity": (-1000, "ccf"), "activity_unit": ("ccf", None)}
    more = {**_gas(3000, "2025-03-01", "2025-03-31"), "activity_quantity": (3000, "ccf"), "activity_unit": ("ccf", None)}
    store.add_document("B", "CT-S1-FUELQTY", [ccf])
    store.add_document("C", "CT-S1-FUELQTY", [more])
    inputs = next(ln for ln in run(store)["calculation_lines"] if ln.get("trace"))["trace"]["inputs"]
    rows = [(r["period"], r["operator"]) for i, v in inputs.items() if i.startswith("activity.total") for r in v["rows"]]
    assert sorted(rows) == [("01/01/25 – 01/31/25", "+"), ("02/01/25 – 02/28/25", "−"), ("03/01/25 – 03/31/25", "+")]


def _assert_same(got: object, want: object, path: str) -> None:
    """Structural equality, with floats compared at a relative 1e-12 (summation order only)."""

    if isinstance(want, dict):
        assert isinstance(got, dict) and set(got) == set(want), path
        for key in want:
            _assert_same(got[key], want[key], f"{path}.{key}")
    elif isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want), path
        for i, (g, w) in enumerate(zip(got, want)):
            _assert_same(g, w, f"{path}[{i}]")
    elif isinstance(want, float) and not isinstance(want, bool) or isinstance(got, float) and not isinstance(got, bool):
        assert isinstance(got, (int, float)) and isinstance(want, (int, float)), path
        assert got == pytest.approx(want, rel=1e-12, abs=1e-12), path
    else:
        assert got == want, path


# --- purely additive ---------------------------------------------------------------------------------------------------
def test_the_existing_recalculation_output_for_the_stationary_fixtures_is_unchanged() -> None:
    before = json.loads(GOLDEN.read_text())
    # PRO-97: the golden's "no_regions" is re-stated: its fleet is now counted on the Company-wide diesel line
    # 17 Dec: the built-in natural gas folder is "Natural gas" (was "Natural Gas"): a name only, read back as the golden has it
    after = json.loads(json.dumps(snapshot(), sort_keys=True, ensure_ascii=False).replace('"Natural gas"', '"Natural Gas"'))
    assert set(after) == set(before)
    for name in before:
        # Equal up to float summation order: Python 3.12's sum() is compensated (exact), 3.11's is not, so a total
        # can differ in the last bits (2397.306 vs 2397.3059999999996) with the same arithmetic.
        # only coal_eq3_share_0 has a 0 share, which an approach now marks as outside the boundary
        flag = name == "coal_eq3_share_0"
        _assert_same(without_typed_share_echo(without_new(after[name]), flag),
                     without_typed_share_echo(before[name], flag), name)
    # the fixtures do exercise the stationary lines, with and without company figures, a share and decisions
    lines = [ln for name in after for ln in after[name]["calculation_lines"]]
    assert len(lines) >= 12 and all("share_adjusted" in ln["results"] for ln in lines)
    assert any(ln["trace"]["result"]["company"] is not None for ln in lines)
    assert any(ln["trace"]["result"]["recomputed"] is not None and ln["consolidated_share_pct"] != 100.0 for ln in lines)
    assert any("decisions" in ln for ln in lines)


def test_other_panels_are_untouched() -> None:
    from backend.tests.services.calc_trace.recalc_scenarios import mixed_store
    response = run(mixed_store(), grid_regions={"Kansas City Plant": "NYUP", "St Louis Plant": "RFCE"})
    for line in response["calculation_lines"]:
        if ":stationary:" in line["key"]:
            continue
        assert "share_adjusted" not in (line["results"] or {})
        text = json.dumps(line)
        assert "display_unit" not in text and "depends_on" not in text and "display_name" not in text


def test_the_category_and_scope_totals_add_the_share_adjusted_lines() -> None:
    """BE-11b: a facility at 50% counts 50% in its category and scope (the arithmetic is in ``test_share_totals``)."""

    half = run(propane_store(), consolidated_shares={"fac-kc01": 50.0})
    full = run(propane_store(), consolidated_shares={"fac-kc01": 100.0})
    # propane 2,350 gal: 13.4909035 t CO2e (see EQ1 above); half of it at 50%
    assert full["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(13.4909035, rel=1e-12)
    assert half["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(13.4909035 / 2, rel=1e-12)
    assert half["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(13.4909035 / 2, rel=1e-12)
    for gas in ORDER:
        assert half["categories"]["stationary_combustion"]["total_mass_t"][gas] == pytest.approx(
            full["categories"]["stationary_combustion"]["total_mass_t"][gas] / 2, rel=1e-12)


# --- a locked category (BE-14) ---------------------------------------------------------------------------------------
def test_a_locked_stationary_line_is_a_stub_with_no_panel_shape() -> None:
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL], "recalculation": {}, "enabledCategories": ["mobile"]}}
    store = propane_store()
    response = EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None, with_traces=True)
    stubs = [ln for ln in response["calculation_lines"] if ":stationary:" in ln["key"]]
    assert stubs and all(ln["locked"] is True and ln["results"] is None and "trace" not in ln for ln in stubs)
    assert "share_adjusted" not in json.dumps(stubs) and "display_unit" not in json.dumps(stubs)


# --- idempotence, hostile input ----------------------------------------------------------------------------------------
def test_complete_is_idempotent_and_never_duplicates_blocks() -> None:
    from backend.app.services.calc_trace import _built

    line = line_of(run(propane_store()), PROPANE)
    trace = _built("stationary", line, None)
    assert trace is not None
    panel_shape.complete(trace, line)
    first = trace.to_dict()
    panel_shape.complete(trace, line)
    assert trace.to_dict() == first
    ids = [b["id"] for s in first["steps"] for b in s["blocks"]]
    assert len(ids) == len(set(ids))


def test_a_panel_shape_failure_never_breaks_the_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: Any) -> None:
        raise RuntimeError("boom")

    line = line_of(run(propane_store()), PROPANE)
    monkeypatch.setattr(panel_shape, "complete", boom)
    from backend.app.services.calc_trace import build_trace
    trace = build_trace("stationary", line)
    assert trace is not None and trace["result"]["recomputed"] == line["results"]["total_co2e_t"]
    assert "display_unit" not in trace["result"]


def test_a_trace_that_cannot_add_the_shape_is_left_as_built() -> None:
    from backend.app.services.calc_trace import _built

    line = line_of(run(propane_store()), PROPANE)
    trace = _built("stationary", line, None)
    assert trace is not None
    trace.inputs["share"].recomputed = None  # no share to apply
    panel_shape.complete(trace, line)
    assert not any(b.id.startswith("results.gas") for s in trace.steps for b in s.blocks)
    assert math.isclose(float(trace.result.recomputed or 0), line["results"]["total_co2e_t"], rel_tol=1e-9)
    assert isinstance(trace.steps[0].blocks[0].columns[0], Column)


def test_share_adjusted_helper_edge_cases() -> None:
    line = {"scope": "s1"}
    assert panel_shape.share_adjusted({"CO2": 1.0}, {"CO2": 1.0}, 0.0)["mass_t"] == {"CH4": 0.0, "N2O": 0.0, "CO2": 0.0}
    assert list(panel_shape.share_adjusted({}, {}, 100.0)["mass_t"]) == ORDER
    assert panel_shape.total_name(line) == "Total mtCO₂e of Scope 1"
