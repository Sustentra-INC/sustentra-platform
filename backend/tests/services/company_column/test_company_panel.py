"""The company side of the stationary panel is what the workbook states (``company_column.panel``), on Claire's sample A:
the cells are hand-read from it. Recomputed: the same therms on Sustentra's accepted factors."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from backend.app.services.company_column import column, panel
from backend.app.services.company_column import values as cv
from backend.app.services.company_column.values import Found, LineLocated
from backend.tests.services.calc_trace.recalc_scenarios import run
from backend.tests.services.calc_trace.test_calc_trace_decisions import block, line_of
from backend.tests.services.company_column.test_company_column_rules import (
    GVL_DIESEL, GVL_GAS, GVL_PROPANE, IRV_DIESEL, IRV_GAS, SAMPLE_A, located,
)
from backend.tests.services.test_calculation_lines import GAS_KC, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

SCHEMA = json.loads((Path(__file__).parents[4] / "contracts" / "calculation_trace.schema.json").read_text())


def trace_of(quantity: float = 33599.33, unit: str = "therm", **inputs: Any) -> dict[str, Any]:
    store = FakeStore()
    store.add_document("G1", "CT-S1-FUELQTY", [{**_gas(quantity), "activity_quantity": (quantity, unit),
                                                "activity_unit": (unit, None)}])
    return line_of(run(store, **inputs), GAS_KC)["trace"]


def values_of(line: LineLocated, engagement: LineLocated | None = None, **decided: dict[str, Any]) -> list[dict[str, Any]]:
    def state(part: LineLocated, level: str) -> dict[str, Any]:
        return {"located": column.located_record(part, document_id="WB-1", file_name="a.xlsx", at="2026-12-28T12:00:00Z",
                                                 by={"name": "Rita", "login": "r"}, ai="off", read_in_part=False,
                                                 level=level), "decisions": decided if level == cv.LINE else {}}

    return column.company_values(state(line, cv.LINE), state(engagement or LineLocated(), cv.ENGAGEMENT), None, 5.0)


def sample(key: str) -> list[dict[str, Any]]:
    a = located(SAMPLE_A)
    return values_of(a.line(key), a.engagement)


def shown(trace: dict[str, Any], block_id: str) -> dict[str, Any]:
    side = block(trace, block_id)["company"]
    return {o["column"]: o for o in [*(t["operand"] for t in side["terms"]), side["result"]]}


def test_steps_2_and_3_the_results_and_the_total_are_the_workbooks_own_cells() -> None:
    before = trace_of()
    after = panel.fill(before, sample(IRV_GAS))
    jsonschema.validate(after, SCHEMA)
    step2 = shown(after, "conversion")
    assert (step2["activity"]["value"], step2["activity"]["source"]["cell"]) == (33599.33, "G25")
    assert (step2["factor"]["value"], step2["factor"]["unit"], step2["factor"]["source"]["cell"]) == (0.1, "MMBtu/therm", "I4")
    assert (step2["converted"]["value"], step2["converted"]["source"]["cell"]) == (3359.933, "H25")
    co2 = shown(after, "emissions.CO2")
    assert (co2["ef"]["value"], co2["ef"]["unit"], co2["ef"]["source"]["sheet"]) == (53.06, "kg/MMBtu", "Emission Factors")
    assert co2["conversion"] == {"column": "conversion", "value": None}  # not a cell the workbook has: empty
    assert (co2["mass"]["value"], co2["mass"]["unit"], co2["mass"]["source"]["cell"]) == (178.278045, "t", "I25")
    assert shown(after, "gwp.CH4")["gwp"]["value"] == 30.0  # the workbook's rounded 30, not AR6's 27.0
    assert shown(after, "gwp.CH4")["co2e"]["value"] is None  # sample A has no mtCO2e per gas: never worked out
    assert shown(after, "results.gas_total")["total"]["value"] == pytest.approx(178.4705691, rel=1e-12)
    assert after["result"]["company"] == pytest.approx(178.4705691, rel=1e-12)
    # 33,599.33 therm x 0.1 x 53.06 = 178,278.04... kg on both sides: no difference in CO2 mass
    assert block(after, "emissions.CO2")["recomputed"]["result"]["differs"] is False
    total = block(after, "results.gas_total")["recomputed"]["result"]
    assert total["difference"] == pytest.approx(total["value"] - 178.4705691, abs=1e-12)
    assert after["result"]["difference"] == total["difference"]


def test_a_difference_is_on_the_results_only_and_nothing_recomputed_moves() -> None:
    before = trace_of()
    kept = copy.deepcopy(before)
    after = panel.fill(before, sample(IRV_GAS))
    assert before == kept
    for step in after["steps"]:
        for blk in step["blocks"]:
            for term in blk["recomputed"]["terms"]:
                assert "difference" not in term["operand"]
    strip = {"company", "difference", "differs"}

    def bare(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: bare(v) for k, v in value.items() if k not in strip}
        return [bare(v) for v in value] if isinstance(value, list) else value

    assert bare(after) == bare(before)


def test_a_wrong_factor_in_the_workbook_shows_as_theirs() -> None:
    line = LineLocated({"ef.CO2": Found("ef.CO2", 35.06, "kg/MMBtu", "EF", "D5", "35.06", "rules", "x")})
    after = panel.fill(trace_of(), values_of(line))
    assert shown(after, "emissions.CO2")["ef"]["value"] == 35.06
    assert shown(after, "emissions.CO2")["mass"]["value"] is None and after["result"]["company"] is None
    assert "company" not in block(after, "emissions.CH4") and "company" not in block(after, "results.gas_total")


def test_the_share_and_the_share_adjusted_mass_are_the_workbooks() -> None:
    after = panel.fill(trace_of(53849.62), sample(GVL_GAS))
    co2 = shown(after, "results.gas.CO2.mass")
    assert (co2["mass"]["value"], co2["share"]["value"], co2["mass_share"]["value"]) == (285.7260837, 0.6, 171.4356502)
    assert shown(after, "results.gas.CO2.co2e")["co2e_share"]["value"] is None  # not read from the workbook: empty
    assert after["result"]["company"] == pytest.approx(171.6207852, rel=1e-12)


def test_the_activity_a_heat_content_multiplies_is_the_fuel_not_the_energy() -> None:
    propane = shown(panel.fill(trace_of(), sample(GVL_PROPANE)), "emissions.CO2")  # Eq. 2: 385 gal x 0.091 x 62.87
    assert (propane["activity"]["value"], propane["activity"]["unit"]) == (385.0, "gal")
    assert (propane["hhv"]["value"], propane["ef"]["value"]) == (0.091, 62.87)
    diesel = shown(panel.fill(trace_of(), sample(IRV_DIESEL)), "emissions.CO2")  # two tickets, 0.1374 and 0.1371
    assert diesel["hhv"]["value"] is None and diesel["ef"]["value"] == 73.96
    pump = shown(panel.fill(trace_of(), sample(GVL_DIESEL)), "emissions.CO2")  # Eq. 1 per gallon, no conversion
    assert (pump["activity"]["value"], pump["ef"]["value"], pump["ef"]["unit"]) == (135.0, 10.21, "kg/gal") and "hhv" not in pump


def test_a_mass_is_shown_in_mt_and_the_difference_is_in_ours() -> None:
    line = LineLocated({"mass.CO2": Found("mass.CO2", 178000.0, "kg", "C", "I2", "178000", "rules", "x"),
                        "total": Found("total", 178.5, "t", "C", "Q2", "178.5", "rules", "x")})
    after = panel.fill(trace_of(), values_of(line))
    assert (shown(after, "emissions.CO2")["mass"]["value"], shown(after, "emissions.CO2")["mass"]["unit"]) == (178.0, "t")  # the spec's fixed unit
    assert shown(after, "emissions.CO2")["mass"]["source"]["quote"] == "178000"  # the cell keeps its own
    assert block(after, "emissions.CO2")["recomputed"]["result"]["difference"] == pytest.approx(178.2780449 - 178.0, abs=1e-6)
    assert after["result"]["company"] is None  # "t" of what is not said: shown as read, never compared as CO2e
    assert "difference" not in block(after, "results.gas_total")["recomputed"]["result"]


def unsaid_total(**more: Found) -> LineLocated:
    return LineLocated({"sum_co2e": Found("sum_co2e", 178500.0, "kg CO2e", "C", "L5", "178500", "rules", "x"), **more})


def test_at_a_100_percent_share_the_co2e_before_the_share_is_the_total() -> None:
    after = panel.fill(trace_of(), values_of(unsaid_total()))
    total = shown(after, "results.gas_total")["total"]
    assert (total["value"], total["unit"], total["source"]["cell"]) == (178.5, "t CO2e", "L5")
    assert after["result"]["company"] == 178.5
    jsonschema.validate(after, SCHEMA)


def test_at_any_other_share_which_co2e_it_is_stays_unsaid() -> None:
    before = trace_of()
    share = next(t["operand"] for t in block(before, "results.total")["recomputed"]["terms"] if t["operand"]["column"] == "share")
    assert share["value"] == 1.0
    share["value"] = 0.6  # the line's own
    theirs = unsaid_total(share=Found("share", 0.6, "fraction", "C", "M5", "0.6", "rules", "x"))  # the workbook's
    for trace, line in ((before, unsaid_total()), (trace_of(), theirs), (before, theirs)):
        after = panel.fill(trace, values_of(line))
        assert "company" not in block(after, "results.gas_total") and after["result"]["company"] is None


def test_a_share_the_workbook_does_not_say_plainly_leaves_the_total_empty() -> None:
    line = unsaid_total()
    line.ambiguous["share"] = [("C", "M5")]
    after = panel.fill(trace_of(), values_of(line))
    assert "company" not in block(after, "results.gas_total") and after["result"]["company"] is None


def test_a_rejected_value_is_gone_and_a_typed_one_is_the_reviewers() -> None:
    line = located(SAMPLE_A).line(IRV_GAS)
    by = {"name": "Rita", "login": "r"}
    values = values_of(line, None,
                       total={"decision": {"status": "rejected", "value": None, "by": by, "at": "x"}},
                       sum_co2e={"decision": {"status": "edited", "value": 200.0, "unit": "t CO2e", "kind": "entered",
                                              "by": by, "at": "x"}})
    after = panel.fill(trace_of(), values)
    assert "company" not in block(after, "results.gas_total") and after["result"]["company"] is None
    assert shown(after, "results.sum")["sum"]["value"] == 200.0
    assert shown(after, "results.sum")["sum"]["source"] == {"kind": "entered", "by": "Rita", "at": "x", "reason": ""}


def test_the_activity_typed_in_setup_stays_in_step_1_and_feeds_nothing_else() -> None:
    typed = {"reported_activity": {GAS_KC: {"quantity": 1440, "unit": "therm"}}}
    alone = panel.fill(trace_of(**typed), [])
    assert shown(alone, "activity")["activity"]["value"] == 1440.0
    assert all("company" not in b for s in alone["steps"] for b in s["blocks"] if b["id"] != "activity")
    beside = panel.fill(trace_of(**typed), sample(IRV_GAS))  # located, not accepted: the reviewer's stays
    assert shown(beside, "activity")["activity"]["value"] == 1440.0
    assert shown(beside, "conversion")["activity"]["value"] == 33599.33


def test_a_line_that_mixes_units_shows_the_whole_lines_total_only() -> None:
    store = FakeStore()
    store.add_document("A", "CT-S1-FUELQTY", [_gas(750)])
    store.add_document("B", "CT-S1-FUELQTY", [{**_gas(3000), "activity_quantity": (3000, "ccf"), "activity_unit": ("ccf", None)}])
    trace = line_of(run(store), GAS_KC)["trace"]
    after = panel.fill(trace, sample(IRV_GAS))
    assert all("company" not in b for s in after["steps"] for b in s["blocks"] if b["id"].startswith(("emissions.", "gwp.", "conversion")))
    assert shown(after, "results.gas_total")["total"]["value"] == pytest.approx(178.4705691, rel=1e-12)
