"""Blend GWPs per set, component decisions, and gases that are not counted."""

from __future__ import annotations

import io
from typing import Any

import jsonschema
import pytest
from openpyxl import load_workbook

from backend.app.reference.emission_factor_loader import EmissionFactorNotFoundError, default_emission_factor_reference
from backend.app.services import emissions_calculator as calc

from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.signoff_service import CALCULATION_RULES_VERSION
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.methodology_gate_support import ef_accepted, gwp_accepted
from backend.tests.services.calc_trace.test_calc_trace_decisions import SCHEMA, block, event, line_of
from backend.tests.services.calc_trace.test_calc_trace_fugitive import T_PER_LB, gwp_event, rec
from backend.tests.services.test_calculation_lines import KC, STL
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own

REF = default_emission_factor_reference()
T = 1000 * T_PER_LB

# What 1 t of each blend counts, t CO2e, under AR4, AR5 and AR6: the 30 Hub Table 12 blends and R-448A.
COUNTS = {
    "R-401A": (16.12, 18, 21.32),
    "R-401B": (13.64, 15, 18.04),
    "R-401C": (18.6, 21, 24.6),
    "R-402A": (2100, 1902, 2244),
    "R-402B": (1330, 1205, 1421.2),
    "R-403B": (3443.7, 3471, 3623.1),
    "R-404A": (3921.6, 3943, 4728),
    "R-406A": (0, 0, 0),
    "R-407A": (2107, 1923, 2262.2),
    "R-407B": (2803.5, 2547, 3001.1),
    "R-407C": (1773.85, 1624, 1907.93),
    "R-407D": (1627.25, 1487, 1747.65),
    "R-408A": (2301.2, 2430, 2934.4),
    "R-409A": (0, 0, 0),
    "R-410A": (2087.5, 1924, 2255.5),
    "R-410B": (2228.75, 2048, 2403.95),
    "R-411A": (13.64, 15, 18.04),
    "R-411B": (3.72, 4, 4.92),
    "R-414A": (0, 0, 0),
    "R-414B": (0, 0, 0),
    "R-417A": (2346, 2127, 2507.84),
    "R-422A": (3142.95, 2847, 3358.69),
    "R-422D": (2728.95, 2473, 2916.69),
    "R-424A": (2439.6, 3104, 2607.8),
    "R-426A": (1508.4, 1371, 1613.64),
    "R-428A": (3606.5, 3417, 4060.5),
    "R-434A": (3245.4, 3075, 3654.28),
    "R-507A": (3985, 3985, 4775),
    "R-508A": (13214, 11607, 13258),
    "R-508B": (13396, 11698, 13412),
    "R-448A": (1385.8, 1273.22, 1494.16),
}


def test_the_table_holds_every_hub_blend() -> None:
    assert set(COUNTS) == {r["ashrae"] for r in REF.data["gwp_refrigerant_blends"]} | {"R-448A"}
    assert len(COUNTS) == 31


@pytest.mark.parametrize("gas", list(COUNTS))
def test_each_blend_counts_one_gwp_in_each_set(gas: str) -> None:
    for gwp_set, expected in zip(("AR4", "AR5", "AR6"), COUNTS[gas]):
        result = calc.refrigerants([calc.RefrigerantUse(gas, "kg", serviced=1000)], REF, gwp_set=gwp_set)
        assert result.total_co2e == pytest.approx(expected, rel=1e-9), gwp_set


def test_the_rules_version_names_this_change() -> None:
    assert CALCULATION_RULES_VERSION == "2026-12-28-several-sources-and-plain-residual-mix"


def run(*records: tuple[str, str], gwp_set: str = "AR6", line_decisions: list[dict] | None = None,
        gwps: dict[str, Any] | None = None, **recalculation: Any) -> dict:
    """1000 lb serviced per (gas, plant)."""

    store = FakeStore()
    store.add_document("LOG", "CT-S1-REFRSVC", [rec(g, "2025-04-01", added=1000, plant=p) for g, p in records])
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL], "recalculation": {"refrigerant_gwps": gwps or {}, **recalculation}},
                  "methodology_gwp": gwp_accepted(gwp_set), "methodology_ef_sources": ef_accepted()}
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, with_traces=True, line_decisions=line_decisions)


def scope1(response: dict) -> float:
    total = response["scope_totals"]["scope1"]["total_co2e"]
    assert response["rollup"]["nodes"]["scope1_total"]["co2e_t"] == pytest.approx(total)
    return total


def split(response: dict, gas: str) -> dict:
    return response["rollup"]["categories"]["fugitive_refrigerants"]["gas_split"][gas]


def asks(response: dict, kind: str = "refrigerant_gwp") -> list[dict]:
    return [n for n in response["needs_input"] if n["kind"] == kind]


KC_PLANT, STL_PLANT = "Kansas City Plant", "St Louis Plant"


def key(gas: str, plant: str = "kc01") -> str:
    return f"s1:fugitive:{gas.lower()}:fac-{plant}"


# --- gases outside the seven, written by name -------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["HFO-1234yf", "HFO-1234ze(E)", "HCFO-1233zd", "R-1336mzz(Z)", "Propane", "Ammonia",
                                  "NH3", "isobutane", "n-butane", "isopentane", "propylene", "R-22/CFC-12",
                                  "R-290/R-600a", "R-1234yf (HFO-1234yf)"])
def test_a_gas_outside_the_seven_is_listed_as_excluded_and_asks_nothing(name: str) -> None:
    response = run(("R-410A", KC_PLANT), (name, KC_PLANT), gwps={name: {"value": 500, "gwp_set": "AR6"}})
    assert scope1(response) == pytest.approx(T * 2255.5)
    assert list(response["rollup"]["categories"]["fugitive_refrigerants"]["gas_split"]) == ["R-410A"]
    assert not response["needs_input"] or all(not n["kind"].startswith("refrigerant") for n in response["needs_input"])
    [left_out] = [e for e in response["excluded"] if e["canonical_type_id"] == "CT-S1-REFRSVC"]
    assert left_out["reason"] == ("montreal_protocol_gas" if name == "R-22/CFC-12" else "outside_seven_gases")
    assert response["rollup"]["nodes"]["scope1_total"]["status"] == "complete"


def test_co2_as_a_refrigerant_is_one_of_the_seven() -> None:
    for name in ("CO2", "R-744", "carbon dioxide"):
        assert scope1(run((name, KC_PLANT))) == pytest.approx(T)


@pytest.mark.parametrize("name", ["50% HFC-32 / 50% HFC-125", "R-32/125 (50/50)", "R134a/R-404A"])
@pytest.mark.parametrize("gwp_set", ["AR5", "AR6"])
def test_a_written_mixture_is_not_its_first_gas_and_asks_for_a_gwp(name: str, gwp_set: str) -> None:
    response = run((name, KC_PLANT), gwp_set=gwp_set)
    assert response["categories"]["fugitive_refrigerants"] is None
    [ask] = asks(response)
    assert ask["key"] == name.upper() and ask["not_in_reference"]
    entered = run((name, KC_PLANT), gwp_set=gwp_set, gwps={name: {"value": 2000, "gwp_set": gwp_set}})
    assert scope1(entered) == pytest.approx(T * 2000)
    found = split(entered, name.upper())
    assert found["flags"] == ["gas_split_unknown"]
    # the make-up is unknown: no HFC or PFC mass is stated
    assert {g: v["mass_t"] for g, v in found["groups"].items()} == {"HFCs": None, "PFCs": None}


def test_a_negative_amount_of_an_unknown_make_up_stays_negative_and_unsplit() -> None:
    store = FakeStore()
    store.add_document("LOG", "CT-S1-REFRSVC", [rec("R-32/125", "2025-04-01", "disposal", capacity=10, recovered=10),
                                                 rec("R-32/125", "2025-05-01", "installation", added=4, capacity=4)])
    result = calc.refrigerants([calc.RefrigerantUse("R-32/125", "kg", serviced=-500, gwp_override=2000,
                                                    gwp_override_source="x")], REF, gwp_set="AR6")
    assert result.total_co2e == pytest.approx(-1000)
    assert REF.gas_groups("R-32/125", "AR6") is None


def test_a_hydrocarbon_in_a_blend_rules_out_one_entered_gwp() -> None:
    # R-417A: HFC-125, HFC-134a and butane. No HCFC, the butane alone rules the entered value out.
    response = run(("R-417A", KC_PLANT), gwps={"R-417A": {"value": 9999, "gwp_set": "AR6"}})
    assert scope1(response) == pytest.approx(T * 2507.84)
    [ask] = asks(response, "refrigerant_gwp_not_used")
    assert ask["message"].startswith("The R-417A GWP you entered (9,999) is not counted")
    assert "its butane is outside Scope 1" in ask["message"] and "counts 2,507.84" in ask["message"]


def test_the_not_counted_item_lists_the_parts_and_says_nothing_untrue() -> None:
    [ask] = asks(run(("R-406A", KC_PLANT), gwps={"R-406A": {"value": 1943, "gwp_set": "AR6"}}),
                 "refrigerant_gwp_not_used")
    assert "its HCFC-22, HCFC-142b and isobutane are outside Scope 1" in ask["message"]
    assert "R-406A has no HFC or PFC, so it counts nothing. Clear your value." in ask["message"]
    assert "enter a component" not in ask["message"] and "nan" not in ask["message"]
    # after a line decision the item gives the figure the line now counts on
    decided = run(("R-402A", KC_PLANT), gwps={"R-402A": {"value": 2989, "gwp_set": "AR6"}},
                  line_decisions=[gwp_event(key("r-402a"), "HFC-125", 4000)])
    [ask] = asks(decided, "refrigerant_gwp_not_used")
    assert "counts 2,400" in ask["message"]
    assert scope1(decided) == pytest.approx(T * 2400)


def test_an_excluded_components_value_is_reported_from_the_document() -> None:
    response = run(("R-448A", KC_PLANT))
    # HFO-1234yf 20% x 0.501 and HFO-1234ze(E) 7% x 1.37
    assert split(response, "R-448A")["excluded"]["co2e_t"] == pytest.approx(T * (0.20 * 0.501 + 0.07 * 1.37))


@pytest.mark.parametrize("gas", ["R-406A"])
def test_a_gas_left_out_is_marked_on_its_line(gas: str) -> None:
    response = run((gas, KC_PLANT))
    [line] = [ln for ln in response["calculation_lines"] if ln["counts_toward"] == "fugitive"]
    labels = [b["label"] for s in line["trace"]["steps"] if s["id"] in ("gwp", "results") for b in s["blocks"]]
    assert "Line total (not counted)" in labels and any(x.endswith("(not counted)") for x in labels[:-1])


# --- component decisions ----------------------------------------------------------------------------------------------


def test_confirming_a_component_at_its_own_value_keeps_the_hub_blend_gwp() -> None:
    plain = run(("R-424A", KC_PLANT), gwp_set="AR5")
    assert scope1(plain) == pytest.approx(T * 3104)
    hfc125 = REF.gwp("HFC-125", "AR5").value
    same = run(("R-424A", KC_PLANT), gwp_set="AR5",
               line_decisions=[gwp_event(key("r-424a"), "HFC-125", hfc125)])
    assert scope1(same) == pytest.approx(T * 3104)
    other = run(("R-424A", KC_PLANT), gwp_set="AR5", line_decisions=[gwp_event(key("r-424a"), "HFC-125", 4000)])
    assert scope1(other) != pytest.approx(T * 3104)


def test_decided_components_are_what_the_hfc_and_pfc_rows_split() -> None:
    decided = run(("R-508B", KC_PLANT), line_decisions=[gwp_event(key("r-508b"), "PFC-116", 20000)])
    row = next(ln for ln in decided["calculation_lines"] if ln["counts_toward"] == "fugitive")
    parts = {c: share for c, share in REF.blend_parts("R-508B") or []}
    hfc = T * parts["HFC-23"] * REF.gwp("HFC-23", "AR6").value
    pfc = T * parts["PFC-116"] * 20000
    groups = split(decided, "R-508B")["groups"]
    assert (groups["HFCs"]["co2e_t"], groups["PFCs"]["co2e_t"]) == (pytest.approx(hfc), pytest.approx(pfc))
    assert row["results"]["total_co2e_t"] == pytest.approx(hfc + pfc)


def test_two_lines_with_one_total_but_different_components_do_not_agree() -> None:
    plants = (("R-410A", KC_PLANT), ("R-410A", STL_PLANT))
    # 0.5 x 777 + 0.5 x 3640 is the total 0.5 x 677 + 0.5 x 3740 makes: the parts still differ
    first = [gwp_event(key("r-410a"), "HFC-32", 871), gwp_event(key("r-410a"), "HFC-125", 3640)]
    second = [gwp_event(key("r-410a", "stl2"), "HFC-32", 1771), gwp_event(key("r-410a", "stl2"), "HFC-125", 2740)]
    response = run(*plants, line_decisions=first + second)
    assert scope1(response) == pytest.approx(2 * T * 2255.5)
    refused = [r["reason"] for ln in response["calculation_lines"] if ln["counts_toward"] == "fugitive"
               for r in ln.get("decisions", {}).get("not_applied", [])]
    assert refused == ["gwp_waits_for_other_lines"] * 4


def test_a_typed_component_gwp_leaves_one_figure_on_the_company_side() -> None:
    decided = run(("R-402A", KC_PLANT), line_decisions=[gwp_event(key("r-402a"), "HFC-125", 4000)],
                  reported_activity={key("r-402a"): {"quantity": 500, "unit": "lb"}})
    line = line_of(decided, key("r-402a"))
    expected = 500 * T_PER_LB * 2400
    assert line["company"]["results"]["total_co2e_t"] == pytest.approx(expected)
    assert line["results"]["company_total_co2e_t"] == pytest.approx(expected)
    assert block(line["trace"], "co2e")["company"]["result"]["value"] == pytest.approx(expected)


def test_a_component_gwp_goes_stale_when_the_set_changes() -> None:
    typed = gwp_event(key("r-402a"), "HFC-125", 4000)
    typed["record"]["decision"]["basis"] = (
        '{"value":3170,"unit":"t CO2e/t","source":null,"grid_region":null,"gwp_set":"AR5"}')
    response = run(("R-402A", KC_PLANT), line_decisions=[typed])
    assert scope1(response) == pytest.approx(T * 2244)
    line = line_of(response, key("r-402a"))
    assert [r["reason"] for r in line["decisions"]["not_applied"]] != []


def test_a_refused_component_gwp_leaves_the_lines_quantity_edit_counted() -> None:
    plants = (("R-402A", KC_PLANT), ("R-402A", STL_PLANT))
    response = run(*plants, line_decisions=[gwp_event(key("r-402a"), "HFC-125", 4000),
                                            event(key("r-402a"), "input|P_S|recomputed", "edited", 2000, "lb")])
    line = line_of(response, key("r-402a"))
    assert [r["id"] for r in line["decisions"]["not_applied"]] == ["component_gwp.HFC-125"]
    assert [r["id"] for r in line["decisions"]["applied"]] == ["P_S"]
    assert line["results"]["total_co2e_t"] == pytest.approx(2 * T * 2244)
    assert scope1(response) == pytest.approx(3 * T * 2244)
    jsonschema.validate(line["trace"], SCHEMA)


def test_a_blocked_line_keeps_the_component_gwp_typed_on_it() -> None:
    # R-32/125 is a mixture of unknown make-up; R-407C's components are all there: a blocked line needs a gas without
    # an AR4 value, so the value is taken away.
    typed = gwp_event(key("r-448a"), "HFC-125", 3000)
    second = event(key("r-448a"), "input|component_gwp.HFC-32|recomputed", "edited", 700, "t CO2e/t")
    with pytest.MonkeyPatch.context() as patched:
        real = type(REF).gwp

        def none_for_these(self: Any, gas: str, gwp_set: str | None = None, source: str = "x") -> Any:
            if gas in ("HFC-32", "HFC-125", "HFC-134a"):
                raise EmissionFactorNotFoundError("none")
            return real(self, gas, gwp_set, source)

        patched.setattr(type(REF), "gwp", none_for_these)
        response = run(("R-448A", KC_PLANT), line_decisions=[typed, second])
    line = line_of(response, key("r-448a"))
    assert line["trace"]["state"] == "blocked"
    inputs = line["trace"]["inputs"]
    assert (inputs["component_gwp.HFC-125"]["recomputed"]["value"],
            inputs["component_gwp.HFC-32"]["recomputed"]["value"]) == (3000, 700)


# --- open items and the workpaper -------------------------------------------------------------------------------------


def test_only_a_gwp_the_reference_lacks_is_said_to_be_not_in_the_document() -> None:
    [lacking] = asks(run(("R-32/125", KC_PLANT)))
    [other_set] = asks(run(("R-454B", KC_PLANT), gwps={"R-454B": {"value": 2000, "gwp_set": "AR5"}}))
    assert lacking["not_in_reference"] is True and "not_in_reference" not in other_set


def test_a_composition_that_cannot_be_read_is_an_error() -> None:
    for composition in ("50% HFC-32, half HFC-125", "50% HFC-32, 40% HFC-125"):
        with pytest.MonkeyPatch.context() as patched:
            patched.setitem(REF._gwp, "r-410a", {**REF._gwp["r-410a"], "composition": composition})
            with pytest.raises(ValueError, match="R-410A"):
                REF.blend_parts("R-410A")


def test_the_workpaper_says_what_is_not_counted() -> None:
    response = run(("R-406A", KC_PLANT), ("R-290", KC_PLANT), ("R-402A", KC_PLANT),
                   gwps={"R-402A": {"value": 2989, "gwp_set": "AR6"}})
    book = load_workbook(io.BytesIO(build_workbook(engagement={"name": "Fictional Co FY2025"}, recalculation=response,
                                                   register={"documents": [], "values": []}, items=[],
                                                   exported_by="a@example.test")))
    summary = [str(v) for row in book["Summary"].iter_rows(values_only=True) for v in row if v]
    assert any("The R-402A GWP you entered (2,989) is not counted" in v for v in summary)
    lines = {row[1] for row in book["Working"].iter_rows(min_row=2, values_only=True)}
    assert "R-406A (not counted)" in lines and "R-402A" in lines
    cells = [str(v) for sheet in book for row in sheet.iter_rows(values_only=True) for v in row if v]
    assert not any("excluded_gas" in v for v in cells)
    assert any("Has a gas outside the seven, which is not counted." in v for v in cells)
    assert "Not one of the seven gases, not counted in Scope 1" in cells


@pytest.mark.parametrize("added", [1000, -1000])
def test_an_unknown_make_up_has_an_empty_roll_up_mass_and_keeps_its_negative_mark(added: float) -> None:
    store = FakeStore()
    store.add_document("LOG", "CT-S1-REFRSVC", [rec("R-32/125", "2025-04-01", added=added)])
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL], "recalculation": {
                      "refrigerant_gwps": {"R-32/125": {"value": 2000, "gwp_set": "AR6"}}}},
                  "methodology_gwp": gwp_accepted("AR6"), "methodology_ef_sources": ef_accepted()}
    response = EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None)
    assert scope1(response) == pytest.approx(added * T_PER_LB * 2000)
    for key in ("scope1_hfcs", "scope1_pfcs"):
        node = response["rollup"]["nodes"][key]
        assert node["mass_t"] is None and node["co2e_t"] is None
        assert node["lower_bound"] is (added > 0)


def test_hcfc_142b_in_a_blend_is_left_out_on_its_ar6_value() -> None:
    response = run(("R-409A", KC_PLANT))
    assert scope1(response) == 0
    # HCFC-22 60% x 1,960, HCFC-124 25% x 597, HCFC-142b 15% x 2,300
    assert split(response, "R-409A")["excluded"]["co2e_t"] == pytest.approx(T * (0.60 * 1960 + 0.25 * 597 + 0.15 * 2300))


def test_the_panel_shows_an_excluded_component_with_its_value_outside_the_sum() -> None:
    response = run(("R-402A", KC_PLANT))
    trace = line_of(response, key("r-402a"))["trace"]
    part = block(trace, "component.HCFC-22")
    assert part["label"] == "HCFC-22 · 38% of the blend (not counted)"
    assert part["recomputed"]["result"]["value"] == pytest.approx(T * 0.38 * 1960)
    summed = block(trace, "components.sum")["recomputed"]
    assert [t["operand"]["step_ref"] for t in summed["terms"]] == ["component.HFC-125"]
    assert summed["result"]["value"] == pytest.approx(T * 0.60 * 3740)


@pytest.mark.parametrize("name", ["R-116", "R-218"])
def test_a_saved_decision_on_a_renamed_gas_still_finds_its_line(name: str) -> None:
    # saved under staging's key, made from the name written; the gas the reference holds is PFC-116 or PFC-218
    saved = event(key(name), "input|P_S|recomputed", "edited", 2000, "lb")
    response = run((name, KC_PLANT), line_decisions=[saved])
    line = line_of(response, key(name))
    assert [r["id"] for r in line["decisions"]["applied"]] == ["P_S"]
    assert not line["decisions"]["not_applied"]
    value = REF.gwp(name.replace("R-", "PFC-"), "AR6").value
    assert scope1(response) == pytest.approx(2 * T * value)
