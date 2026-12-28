"""BE-11g: Step 2's unit conversion as a per-line choice (Claire's seven, exactly), its default, its refusals, and its
coexistence with Eq. 2. With no choice every number is what it was."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services import calc_line_review as review
from backend.app.services.calc_trace import company_method as method_source
from backend.app.services.calc_trace.company_method import CompanyMethod
from backend.app.services.request_service import Actor
from backend.tests.services.calc_trace.recalc_scenarios import run
from backend.tests.services.calc_trace.test_calc_trace_decisions import block, event, line_of
from backend.tests.services.test_calculation_lines import _gas as _gas_record
from backend.tests.services.test_engagement_recalculation_service import FakeStore

ACTOR = Actor(user_id="u1", name="Ann Reviewer", login="ann@acme.test")
NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
GAS = "s1:stationary:natural-gas:fac-kc01"
COAL = "s1:stationary:bituminous:fac-kc01"
COAL_KW = {"fuel_choices": {"stationary:coal": "Bituminous", "stationary:wood": "Wood and Wood Residuals"}}
STREAM = "choice|unit_conversion|"
CFR = "epa_40cfr98_subpart_c"
# natural gas, Hub 2025 AR5: per scf 0.05444 kg CO2... the per-MMBtu route is used for energy; the figures below are
# read from the engine's own default run and then checked by hand against the factor and the conversion.


def store(fuel: str, quantity: float, unit: str) -> FakeStore:
    s = FakeStore()
    s.add_document("S", "CT-S1-FUELQTY", [{**_gas_record(quantity, fuel=fuel), "activity_quantity": (quantity, unit),
                                           "activity_unit": (unit, None)}])
    return s


def choice_of(response: dict, key: str) -> dict[str, Any]:
    return next(c for c in line_of(response, key)["trace"]["choices"] if c["id"] == "unit_conversion")


def decide(trace: dict, option: str, status: str = "edited") -> dict:
    return event(trace["line_key"], STREAM, status, option)


# (fuel, quantity, unit, option id, label, converted quantity (hand), result unit, factor)
CASES = [
    ("natural_gas", 1000, "MMBtu", "none", "No conversion · × 1", 1000, "MMBtu", 1),
    ("natural_gas", 650000, "therm", "therm_to_mmbtu", "therms → mmBtu · × 0.1", 65000, "MMBtu", 0.1),
    ("natural_gas", 1000, "Dth", "dth_to_mmbtu", "dekatherms → mmBtu · × 1", 1000, "MMBtu", 1),
    ("natural_gas", 1000, "ccf", "ccf_to_scf", "CCF → scf · × 100", 100000, "scf", 100),
    ("natural_gas", 100, "Mcf", "mcf_to_scf", "Mcf → scf · × 1,000", 100000, "scf", 1000),
    ("coal", 2_000_000, "lb", "lb_to_short_ton", "pounds → short tons · × 0.0005", 1000, "short_ton", 0.0005),
    ("coal", 1000, "metric_ton", "metric_ton_to_short_ton", "metric tons → short tons · × 1.10231",
     1000 * 1000 / 907.18474, "short_ton", 1000 / 907.18474),
]


@pytest.mark.parametrize("fuel,qty,unit,option,label,converted,result,factor", CASES)
def test_each_of_claires_conversions_on_a_line(fuel, qty, unit, option, label, converted, result, factor) -> None:  # noqa: ANN001
    key = GAS if fuel == "natural_gas" else COAL
    base = run(store(fuel, qty, unit), **COAL_KW)
    line = line_of(base, key)
    pick = choice_of(base, key)
    assert [o["id"] for o in pick["options"]] == [option]  # only what is valid for the activity unit
    assert pick["options"][0]["label"] == label and pick["options"][0]["available"]
    assert pick["options"][0]["result_unit"] == result
    assert pick["options"][0]["factor"] == pytest.approx(factor, rel=1e-12)
    assert pick["chosen"] == option and pick["chosen_by"] == "default"
    assert line["step2"]["result"]["quantity"] == pytest.approx(converted, rel=1e-12)
    assert line["step2"]["to_unit"] == result and line["step2"]["factor"] == pytest.approx(factor, rel=1e-12)
    conv = block(line["trace"], "conversion")
    assert conv["display_name"] == "Activity data (unit converted)" and conv["choice_id"] == "unit_conversion"
    assert conv["recomputed"]["result"]["unit"] == result
    assert conv["recomputed"]["result"]["value"] == pytest.approx(converted, rel=1e-12)
    # choosing it (the only valid one) moves nothing: every number is the default's, bit for bit
    decided = run(store(fuel, qty, unit), line_decisions=[decide(line["trace"], option)], **COAL_KW)
    assert line_of(decided, key)["results"] == line["results"] and line_of(decided, key)["step3"] == line["step3"]
    assert decided["categories"] == base["categories"] and decided["scope_totals"] == base["scope_totals"]
    assert choice_of(decided, key)["chosen_by"] == "reviewer"
    assert any(a["id"] == "unit_conversion" for a in line_of(decided, key)["decisions"]["applied"])


def test_a_hand_worked_total_through_a_conversion() -> None:
    """650,000 therms -> 65,000 MMBtu; x 53.06 kg CO2, 1 g CH4 (x28), 0.1 g N2O (x265) per MMBtu."""

    line = line_of(run(store("natural_gas", 650000, "therm")), GAS)
    assert line["results"]["total_co2e_t"] == pytest.approx(65000 * (0.05306 + 1e-6 * 28 + 1e-7 * 265), rel=1e-12)


def test_switching_a_conversion_and_back_is_bit_identical() -> None:
    base = run(store("natural_gas", 1000, "ccf"))
    pick = choice_of(base, GAS)
    chosen = review.decide_choice(review.new_record(STREAM), pick, "choose", option_id="ccf_to_scf", actor=ACTOR, now=NOW,
                                  basis=review.basis_of(line_of(base, GAS)["trace"], choice=pick))
    reverted = review.decide_choice(chosen, pick, "revert", actor=ACTOR, now=NOW)

    def stored(record: dict) -> dict:
        return {"line_key": GAS, "stream": STREAM, "target": "choice", "target_id": "unit_conversion", "side": None,
                "seq": 1, "record": record}

    decided = run(store("natural_gas", 1000, "ccf"), line_decisions=[stored(chosen)])
    assert choice_of(decided, GAS)["chosen_by"] == "reviewer"
    assert line_of(decided, GAS)["results"] == line_of(base, GAS)["results"]
    back = run(store("natural_gas", 1000, "ccf"), line_decisions=[stored(reverted)])  # the revert's own record
    assert back["categories"] == base["categories"] and back["scope_totals"] == base["scope_totals"]
    assert line_of(back, GAS)["results"] == line_of(base, GAS)["results"]
    assert line_of(back, GAS)["step2"] == line_of(base, GAS)["step2"]
    assert choice_of(back, GAS)["chosen_by"] == "default"


def test_the_rules_refuse_what_does_not_apply_or_has_no_factor() -> None:
    base = run(store("natural_gas", 1000, "ccf"))
    pick = choice_of(base, GAS)
    new = review.new_record("s")
    with pytest.raises(review.ReviewInvalid, match="does not apply to this line's activity data unit"):
        review.decide_choice(new, pick, "choose", option_id="therm_to_mmbtu", actor=ACTOR, now=NOW)
    with pytest.raises(review.ReviewInvalid, match="not one of this line's options"):
        review.decide_choice(new, pick, "choose", option_id="stone_to_kilo", actor=ACTOR, now=NOW)
    # the line's source has no per-scf factor for the result unit: refused with its code, never computed
    on_cfr = run(store("natural_gas", 1000, "ccf"), line_decisions=[event(GAS, "choice|ef_source|", "edited", CFR)],
                 accepted=("epa_ghg_hub_2025", CFR))
    blocked = choice_of(on_cfr, GAS)
    assert [o["id"] for o in blocked["options"]] == ["ccf_to_scf"]
    assert not blocked["options"][0]["available"] and blocked["options"][0]["code"] == "no_factor_in_source"
    assert blocked.get("chosen") is None  # no option can be used: nothing is claimed as chosen
    with pytest.raises(review.Refused) as caught:
        review.decide_choice(new, blocked, "choose", option_id="ccf_to_scf", actor=ACTOR, now=NOW)
    assert caught.value.code == "no_factor_in_source"
    # a line in therms on the same source is fine: its result unit has a (per-energy) factor
    ok = choice_of(run(store("natural_gas", 650000, "therm"),
                       line_decisions=[event(GAS, "choice|ef_source|", "edited", CFR)],
                 accepted=("epa_ghg_hub_2025", CFR)), GAS)
    assert ok["options"][0]["available"]


def test_units_outside_claires_list_have_no_conversion_choice() -> None:
    line = line_of(run(store("natural_gas", 1000, "kWh")), GAS)
    assert all(c["id"] != "unit_conversion" for c in line["trace"]["choices"])


def test_the_company_default_applies_when_valid_and_is_ignored_otherwise(monkeypatch: pytest.MonkeyPatch) -> None:
    base = run(store("natural_gas", 650000, "therm"))
    for wanted, by in (("therm_to_mmbtu", "company"), ("dth_to_mmbtu", "default"), ("none", "default")):
        monkeypatch.setattr(method_source, "company_method",
                            lambda line, w=wanted: CompanyMethod(known=True, unit_conversion=w))
        after = run(store("natural_gas", 650000, "therm"))
        pick = choice_of(after, GAS)
        assert (pick["chosen"], pick["chosen_by"], pick["company"]) == ("therm_to_mmbtu", by, wanted)
        assert line_of(after, GAS)["results"] == line_of(base, GAS)["results"]  # no number moves
        assert after["categories"] == base["categories"]
    monkeypatch.setattr(method_source, "company_method", lambda line: CompanyMethod(known=False, unit_conversion="x"))
    assert choice_of(run(store("natural_gas", 650000, "therm")), GAS).get("company") is None
    # a decision on a company-defaulted line is not stale
    monkeypatch.setattr(method_source, "company_method",
                        lambda line: CompanyMethod(known=True, unit_conversion="therm_to_mmbtu"))
    trace = line_of(run(store("natural_gas", 650000, "therm")), GAS)["trace"]
    decided = run(store("natural_gas", 650000, "therm"), line_decisions=[decide(trace, "therm_to_mmbtu")])
    assert not line_of(decided, GAS)["decisions"]["not_applied"]


def test_therms_on_eq1_against_ccf_with_a_heat_content_on_eq2() -> None:
    """Step 2 and an HHV never act on the same quantity: energy has no Eq. 2, and on gas volume Step 2 leaves scf and the
    heat content then turns those scf into energy once."""

    therm = line_of(run(store("natural_gas", 650000, "therm")), GAS)["trace"]
    co2 = next(c for c in therm["choices"] if c["id"] == "equation:CO2")
    assert not next(o for o in co2["options"] if o["id"] == "eq_2")["available"]  # the fuel is already energy
    ccf = run(store("natural_gas", 1000, "ccf"))
    trace = line_of(ccf, GAS)["trace"]
    assert line_of(ccf, GAS)["step2"]["to_unit"] == "scf" and trace["inputs"]["hhv"]["recomputed"]["unit"] == "MMBtu/scf"
    pick = event(GAS, "choice|equation:CO2|", "edited", "eq_2")
    pick["record"]["decision"]["basis"] = '{"chosen":"eq_1","eq2_typical_hhv":true}'
    heat = event(GAS, "input|hhv|recomputed", "edited", 0.001, "MMBtu/scf")
    after = run(store("natural_gas", 1000, "ccf"), line_decisions=[heat, pick, decide(trace, "ccf_to_scf")])
    line = line_of(after, GAS)
    assert line["step2"]["to_unit"] == "scf" and line["step2"]["result"]["quantity"] == pytest.approx(100000, rel=1e-12)
    # 1,000 ccf = 100,000 scf x 0.001 MMBtu/scf = 100 MMBtu x 53.06 kg CO2/MMBtu = 5.306 t (once)
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(5.306, rel=1e-12)
    assert not line["decisions"]["not_applied"]


def test_the_trace_without_a_choice_is_unchanged_in_its_numbers() -> None:
    plain = run(store("natural_gas", 1000, "ccf"))
    no_choice = run(store("natural_gas", 1000, "ccf"), line_decisions=[])
    assert plain == no_choice
