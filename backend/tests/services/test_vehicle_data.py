"""PRO-97: CH4 and N2O from each record's own vehicle data. One Company-wide mobile line gives what the same records
give on separate lines at their own facilities' shares, for every category, gas and approach."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.services import calculation_lines as cl
from backend.app.services import line_plan
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests import pro97_golden_support as golden
from backend.tests.services import test_golden_pro97 as world
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.test_calculation_lines import _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_line_plan import _entry, _plan

REF = default_emission_factor_reference()
FUELS = {"d": ("diesel", "mobile", "diesel-fuel", "s1:mobile"), "g": ("gasoline", "mobile", "motor-gasoline", "s1:mobile"),
         "b": ("Biodiesel (100%)", "biogenic", "biodiesel-100", "biogenic:biogenic")}
PLANTS = {"kc": "Kansas City Plant", "stl": "St Louis Plant", "chi": "Chicago Plant"}
FACILITY_ID = {"kc": "fac-kc01", "stl": "fac-stl2", "chi": "fac-chi3"}
# (document, fuel, plant, gallons, vehicle type, model year, distance, distance unit)
FLEET = [
    ("T1", "d", "kc", 900, "Medium- and Heavy-Duty Vehicles", 2018, 12000, "mi"),
    ("T2", "d", "stl", 700, "Medium- and Heavy-Duty Vehicles", 2018, 9000, "km"),
    ("T3", "d", "stl", 100, "Passenger Cars", 2015, 800, "miles"),
    ("T4", "d", "chi", 250, "Industrial/Commercial Equipment", None, None, None),
    ("T5", "d", "kc", 300, "Industrial/Commercial Equipment", None, None, None),
    ("C1", "g", "kc", 400, "Passenger Cars", 2020, 11000, "mi"),
    ("C2", "g", "stl", 600, "passenger cars", 2030, 15000, "mi"),
    ("C3", "g", "chi", 50, "Light-Duty Trucks", 2012, 700, "mi"),
]


def _record(fuel: str, plant: str, gallons: float, vehicle: str | None, year: int | None, distance: float | None,
            unit: str | None) -> dict:
    record: dict = {"fuel_type": (FUELS[fuel][0], None), "activity_quantity": (gallons, "gal"),
                    "activity_unit": ("gal", None), "transaction_date": ("2025-06-01", None),
                    "facility_name": (PLANTS[plant], None)}
    if vehicle is not None:
        record["vehicle_type"] = (vehicle, None)
    if year is not None:
        record["model_year"] = (year, None)
    if distance is not None:
        record["distance"] = (distance, unit)
    return record


def _run(fleet: list[tuple], approach: str | None, *, split: bool, traces: bool = False,
         line_decisions: list[dict] | None = None, **recalculation: Any) -> dict[str, Any]:
    store, moves, plan = FakeStore(), {}, {}
    for document, fuel, plant, *rest in fleet:
        store.add_document(document, "CT-S1-MOBFUEL", [_record(fuel, plant, *rest)])
        _, category, level2, head = FUELS[fuel]
        entry = _entry("facility", FACILITY_ID[plant], PLANTS[plant]) if split else _entry()
        lines = plan.setdefault(f"{category}__{level2.replace('-', '_')}", [])
        if entry not in lines:
            lines.append(entry)
        to = f"{head}:{level2}:{FACILITY_ID[plant] if split else 'company'}"
        moves[document] = {"placements": [{"from": "supporting:unassigned", "to": to}]}
    settings = {line_plan.SETTINGS_KEY: _plan(**plan), "recalculation": recalculation}
    return EngagementRecalculationService(store, store, store).recalculate(
        world._engagement(settings, approach), _own, moves, with_traces=traces, line_decisions=line_decisions)


def _category_figures(response: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for name, category in response["categories"].items():
        if category is None:
            continue
        out[f"{name}.co2e"] = category["total_co2e"]
        out[f"{name}.biogenic"] = category["biogenic_co2_t"]
        out.update({f"{name}.{gas}": mass for gas, mass in category["total_mass_t"].items()})
    out.update({f"{scope}.co2e": part["total_co2e"] for scope, part in response["scope_totals"].items() if part})
    return out


def _line_figures(response: dict[str, Any]) -> dict[str, float]:
    """Share-adjusted gases, summed over the calculation lines by category and fuel."""

    out: dict[str, float] = {}
    for line in response["calculation_lines"]:
        results = line["results"]
        adjusted = results.get("share_adjusted")
        share = line.get("consolidated_share_pct", 100) / 100
        for gas in ("CO2", "CH4", "N2O"):
            value = adjusted["mass_t"][gas] if adjusted else results["mass_t"].get(gas, 0.0) * share
            key = f"{line['category']}.{line['level2_key']}.{gas}"
            out[key] = out.get(key, 0.0) + value
    return out


@pytest.mark.parametrize(("short", "approach"), golden.APPROACHES)
def test_a_company_wide_line_gives_what_the_facility_lines_give(short: str, approach: str | None) -> None:
    together, apart = _run(FLEET, approach, split=False), _run(FLEET, approach, split=True)
    assert [ln["key"].rsplit(":", 1)[1] for ln in together["calculation_lines"]] == ["company"] * 2
    assert len(apart["calculation_lines"]) == 6 and not together["calculation_unplaced"]
    assert _category_figures(together) == pytest.approx(_category_figures(apart), rel=1e-12)
    assert _line_figures(together) == pytest.approx(_line_figures(apart), rel=1e-12)
    assert not [n for n in together["needs_input"] if n["kind"] in ("vehicle_data", "consolidated_share")]


def test_each_record_is_worked_from_its_own_vehicle_data() -> None:
    result = _run(FLEET[:1] + FLEET[3:4], None, split=False)
    road = REF.on_road("Medium- and Heavy-Duty Vehicles", "Diesel", 2018)
    off = REF.non_road("Industrial/Commercial Equipment", "Diesel")
    [line] = result["categories"]["mobile_combustion"]["lines"]
    assert line["mass_t"]["CH4"] == pytest.approx(
        (12000 * road["ch4_g_per_mile"] + 250 * off["ch4_g_per_gallon"]) / 1e6, rel=1e-12)
    assert line["mass_t"]["N2O"] == pytest.approx(
        (12000 * road["n2o_g_per_mile"] + 250 * off["n2o_g_per_gallon"]) / 1e6, rel=1e-12)


def test_a_record_without_its_data_is_asked_for_and_the_total_says_it_is_partial() -> None:
    fleet = [FLEET[0], ("X1", "d", "kc", 100, "Passenger Cars", 2015, None, None),
             ("X2", "d", "kc", 100, "Passenger Cars", None, 500, "mi"),
             ("X3", "d", "kc", 100, None, 2015, 500, "mi"), ("X4", "d", "kc", 100, "Truck", 2015, 500, "mi")]
    result = _run(fleet, None, split=False)
    [item] = [n for n in result["needs_input"] if n["kind"] == "vehicle_data"]
    for words in ("4 records have", "its distance in miles or km", "its model year", "its vehicle type",
                  "a vehicle type with one factor"):
        assert words in item["message"]
    [line] = result["calculation_lines"]
    alone = _run(FLEET[:1], None, split=False)["calculation_lines"][0]
    assert line["results"]["mass_t"]["CH4"] == pytest.approx(alone["results"]["mass_t"]["CH4"], rel=1e-12)
    assert "ch4_n2o_need_vehicle_data" in line["flags"] and line["inputs_incomplete"]
    assert result["rollup"]["categories"]["mobile_combustion"]["status"] == "partial"


@pytest.mark.parametrize("approach", [None, "Equity Share"])
def test_no_vehicle_data_is_empty_never_zero(approach: str | None) -> None:
    fleet = [("X1", "d", "stl", 100, None, None, None, None)]
    [line] = _run(fleet, approach, split=False)["calculation_lines"]
    for held in (line["results"]["mass_t"], line["results"]["gas_co2e_t"]):
        assert held["CH4"] is None and held["N2O"] is None and held["CO2"] > 0
    if "share_adjusted" in line["results"]:
        assert line["results"]["share_adjusted"]["mass_t"]["CH4"] is None


def test_setup_vehicle_groups_of_a_fuel_worked_from_records_are_not_added_again() -> None:
    with_group = _run(FLEET[:1], None, split=False, vehicle_groups=[world.GROUP_ROAD])
    assert _category_figures(with_group) == _category_figures(_run(FLEET[:1], None, split=False))
    assert any("not used" in n["message"] for n in with_group["needs_input"] if n["kind"] == "vehicle_group")


def test_a_company_wide_biofuel_line_works_its_records_too() -> None:
    """The company-wide default (task 6 turns it on) puts vehicle biofuel on one line."""

    store = FakeStore()
    for document, gallons, distance in (("B1", 120, 1500), ("B2", 80, 1100)):
        store.add_document(document, "CT-S1-MOBFUEL", [_record("b", "kc", gallons, "Buses", None, distance, "mi")])
    move = {"placements": [{"from": "supporting:unassigned", "to": "biogenic:biogenic:biodiesel-100:company"}]}
    result = EngagementRecalculationService(store, store, store).recalculate(
        world._engagement({}, None), _own, {"B1": move, "B2": move})
    [line] = result["calculation_lines"]
    factor = REF.on_road("Buses", "Biodiesel", None)
    assert line["key"] == "biogenic:biogenic:biodiesel-100:company"
    assert line["results"]["mass_t"]["CH4"] == pytest.approx(2600 * factor["ch4_g_per_mile"] / 1e6, rel=1e-12)


@pytest.mark.parametrize("missing", [0, 1, 2])
def test_the_working_of_a_company_wide_line_holds_with_and_without_data(missing: int) -> None:
    fleet = [(d, f, p, g, v if i >= missing else None, y, m, u) for i, (d, f, p, g, v, y, m, u) in enumerate(FLEET[:2])]
    for approach in (None, "Equity Share"):
        [line] = _run(fleet, approach, split=False, traces=True)["calculation_lines"]
        assert line["trace"] is not None, (missing, approach)


@pytest.mark.parametrize("approach", [None, "Equity Share"])
@pytest.mark.parametrize("box", ["activity.total", "activity.total/{row}", "distance", "ef.CH4"])
def test_a_reviewers_change_on_a_company_wide_line_never_leaves_the_totals_apart(approach: str | None, box: str) -> None:
    [line] = _run(FLEET[:2], approach, split=False, traces=True)["calculation_lines"]
    inputs = line["trace"]["inputs"]
    inputs = inputs if isinstance(inputs, dict) else {i["id"]: i for i in inputs}
    if "{row}" in box:
        box = box.format(row=inputs["activity.total"]["rows"][0]["id"])
    value, unit = (5.0, "gal") if box.startswith("activity") else (5.0, "mi" if box == "distance" else "g/mi")
    edit = event(line["key"], f"input|{box}|recomputed", "edited", value, unit)
    store_run = _run(FLEET[:2], approach, split=False, line_decisions=[edit])
    [after] = store_run["calculation_lines"]
    category = store_run["categories"]["mobile_combustion"]["total_mass_t"]
    adjusted = after["results"].get("share_adjusted")
    held = adjusted["mass_t"] if adjusted else after["results"]["mass_t"]
    assert {g: held[g] for g in held} == pytest.approx({g: category[g] for g in held}, rel=1e-9)


# --- the review's findings -------------------------------------------------------------------------------------------
def _gear(document: str, gallons: float) -> tuple:
    return (document, "d", "kc", gallons, "Industrial/Commercial Equipment", None, None, None)


def _edited(fleet: list[tuple], box: str, value: float, **recalculation: Any) -> dict[str, Any]:
    [line] = _run(fleet, None, split=False, traces=True, **recalculation)["calculation_lines"]
    rows = line["trace"]["inputs"]["activity.total"]["rows"]
    box = box.format(*[r["id"] for r in rows])
    edit = event(line["key"], f"input|{box}|recomputed", "edited", value, "gal")
    return _run(fleet, None, split=False, traces=True, line_decisions=[edit], **recalculation)


def test_a_changed_non_road_record_moves_its_ch4_and_n2o() -> None:
    fleet = [_gear("N1", 100), _gear("N2", 200)]
    [line] = _edited(fleet, "activity.total/{1}", 2000)["calculation_lines"]
    typed = _run([_gear("N1", 100), _gear("N2", 2000)], None, split=False)["calculation_lines"][0]
    assert line["decisions"]["not_applied"] == []
    assert line["results"]["total_co2e_t"] == pytest.approx(21.811, abs=5e-4)
    for gas in ("CO2", "CH4", "N2O"):
        assert line["results"]["mass_t"][gas] == pytest.approx(typed["results"]["mass_t"][gas], rel=1e-12)
    later = {r["gas"]: r["mass_t"] for r in line["step3"]["gases"]}
    assert later["CH4"] == pytest.approx(typed["results"]["mass_t"]["CH4"], rel=1e-12)
    emissions = [b for s in line["trace"]["steps"] for b in s["blocks"] if b["id"] == "emissions.CH4"]
    assert emissions[0]["recomputed"]["result"]["value"] == pytest.approx(later["CH4"], rel=1e-12)


def test_a_typed_line_total_scales_non_road_ch4_and_n2o() -> None:
    result = _edited([_gear("N1", 100), _gear("N2", 200)], "activity.total", 2100)
    [line] = result["calculation_lines"]
    assert line["results"]["total_co2e_t"] == pytest.approx(21.811, abs=5e-4)
    assert result["categories"]["mobile_combustion"]["total_co2e"] == pytest.approx(21.811, abs=5e-4)


def test_a_changed_record_without_vehicle_data_moves_only_its_co2() -> None:
    fleet = [_gear("N1", 100), ("N2", "d", "kc", 200, None, None, None, None)]
    [before] = _run(fleet, None, split=False)["calculation_lines"]
    [after] = _edited(fleet, "activity.total/{1}", 2000)["calculation_lines"]
    assert after["results"]["mass_t"]["CH4"] == pytest.approx(before["results"]["mass_t"]["CH4"], rel=1e-12)
    assert after["results"]["mass_t"]["CO2"] > before["results"]["mass_t"]["CO2"]


def test_a_lone_setup_group_on_all_the_fuel_follows_it_and_one_with_its_own_fuel_does_not() -> None:
    lone = {k: v for k, v in world.GROUP_OFF.items() if k not in ("fuel_quantity", "fuel_unit")}
    for group, follows in ((lone, True), (world.GROUP_OFF, False)):
        store = FakeStore()
        store.add_document("S1", "CT-S1-MOBFUEL", [_record("d", "kc", 300, None, None, None, None)])
        service = EngagementRecalculationService(store, store, store)
        engagement = world._engagement({"recalculation": {"vehicle_groups": [group]}}, None)
        [line] = service.recalculate(engagement, _own, None, with_traces=True)["calculation_lines"]
        edit = event(line["key"], "input|activity.total|recomputed", "edited", 3000, "gal")
        [after] = service.recalculate(engagement, _own, None, line_decisions=[edit])["calculation_lines"]
        ratio = after["results"]["mass_t"]["CH4"] / line["results"]["mass_t"]["CH4"]
        assert ratio == pytest.approx(10 if follows else 1, rel=1e-12), group


def test_a_gas_no_record_gives_is_empty_in_the_category_the_scope_and_the_roll_up() -> None:
    result = _run([("X1", "d", "kc", 100, None, None, None, None)], None, split=False)
    category = result["categories"]["mobile_combustion"]
    for held in (category["total_mass_t"], category["total_co2e_t"], category["lines"][0]["mass_t"],
                 result["scope_totals"]["scope1"]["mass_t"]):
        assert held["CH4"] is None and held["N2O"] is None and held["CO2"] > 0
    gas_nodes = [n for n in result["rollup"]["nodes"].values()
                 if n["kind"] == "gas" and n["scope"] == "scope1" and n["gas"] in ("CH4", "N2O")]
    assert gas_nodes and all(n["mass_t"] is None and n["co2e_t"] is None for n in gas_nodes)
    for output in result["rollup"]["final_outputs"]:
        if output["node"] in ("scope1_ch4", "scope1_n2o"):
            assert output["recalculated"] is None


@pytest.mark.parametrize(("approach", "says"), [("Operational Control", True), ("Financial Control", True),
                                                (None, False)])
def test_a_record_naming_no_facility_is_named_under_control_and_counts_in_full(approach: str | None,
                                                                              says: bool) -> None:
    fleet = [FLEET[0], ("Z1", "d", "kc", 100, "Passenger Cars", 2015, 500, "mi")]
    store, moves = FakeStore(), {}
    for document, fuel, plant, *rest in fleet:
        record = _record(fuel, plant, *rest)
        if document == "Z1":
            record.pop("facility_name")
        store.add_document(document, "CT-S1-MOBFUEL", [record])
        moves[document] = {"placements": [{"from": "supporting:unassigned", "to": "s1:mobile:diesel-fuel:company"}]}
    settings = {line_plan.SETTINGS_KEY: _plan(mobile__diesel_fuel=[_entry()])}
    result = EngagementRecalculationService(store, store, store).recalculate(
        world._engagement(settings, approach), _own, moves)
    [line] = result["calculation_lines"]
    assert line["consolidated_share_pct"] == 100
    items = [n for n in result["needs_input"] if n.get("key", "").startswith("consolidated_share_no_facility:")]
    assert bool(items) is says and (not says or "Z1.pdf names no facility" in items[0]["message"])


@pytest.mark.parametrize("field", ["vehicle_type", "model_year", "distance"])
def test_vehicle_data_no_reviewer_accepted_is_never_used(field: str) -> None:
    store = FakeStore()
    store.add_document("U1", "CT-S1-MOBFUEL", [_record("d", "kc", 100, "Passenger Cars", 2015, 500, "mi")])
    store.reviews["U1"] = [r for r in store.reviews["U1"] if r["field_name"] != field]
    move = {"U1": {"placements": [{"from": "supporting:unassigned", "to": "s1:mobile:diesel-fuel:company"}]}}
    result = EngagementRecalculationService(store, store, store).recalculate(
        world._engagement({line_plan.SETTINGS_KEY: _plan(mobile__diesel_fuel=[_entry()])}, None), _own, move)
    [line] = result["calculation_lines"]
    assert line["results"]["mass_t"]["CH4"] is None and "ch4_n2o_need_vehicle_data" in line["flags"]


def test_km_and_litres_are_converted() -> None:
    fleet = [("K1", "d", "kc", 100, "Passenger Cars", 2015, 1000, "km"), _gear("N1", 100)]
    store, moves = FakeStore(), {}
    for document, fuel, plant, *rest in fleet:
        record = _record(fuel, plant, *rest)
        if document == "N1":
            record["activity_quantity"], record["activity_unit"] = (100, "L"), ("L", None)
        store.add_document(document, "CT-S1-MOBFUEL", [record])
        moves[document] = {"placements": [{"from": "supporting:unassigned", "to": "s1:mobile:diesel-fuel:company"}]}
    result = EngagementRecalculationService(store, store, store).recalculate(
        world._engagement({line_plan.SETTINGS_KEY: _plan(mobile__diesel_fuel=[_entry()])}, None), _own, moves)
    road = REF.on_road("Passenger Cars", "Diesel", 2015)
    off = REF.non_road("Industrial/Commercial Equipment", "Diesel")
    assert result["calculation_lines"][0]["results"]["mass_t"]["CH4"] == pytest.approx(
        (621.371192237334 * road["ch4_g_per_mile"] + 100 / 3.785411784 * off["ch4_g_per_gallon"]) / 1e6, rel=1e-9)


def _split_fleet(own_gallons: float = 100, **kwargs: Any) -> dict[str, Any]:
    """A lone Setup non-road group with ``own_gallons`` on its own line and 200 gal moved to a line a reviewer made."""

    store = FakeStore()
    if own_gallons:
        store.add_document("S1", "CT-S1-MOBFUEL", [_record("d", "kc", own_gallons, None, None, None, None)])
    store.add_document("S2", "CT-S1-MOBFUEL", [_record("d", "kc", 200, None, None, None, None)])
    group = {k: v for k, v in world.GROUP_OFF.items() if k not in ("fuel_quantity", "fuel_unit")}
    own = cl.normalize_evidence_lines([{"category": "mobile", "level2_label": "Diesel Fuel", "anchor_kind": "facility",
                                        "anchor_id": "fac-kc01", "label": "Pumps"}])
    # an arrangement from before 0062: the reviewer's line keeps what it had, and the group gives the fuel's CH4 and N2O
    engagement = world._engagement({"evidenceLines": own, "recalculation": {"vehicle_groups": [group]},
                                    "linesBefore0062": ["mobile:diesel-fuel", f"line:{own[0]['key']}"]}, None)
    moves = {"S2": {"placements": [{"from": "s1:mobile:diesel-fuel:vg-forklifts", "to": own[0]["key"]}]}}
    return EngagementRecalculationService(store, store, store).recalculate(engagement, _own, moves, **kwargs)


@pytest.mark.parametrize(("own_line", "value", "expected"), [(False, 1000, 12.464), (True, 2000, 21.811)])
def test_a_lone_groups_ch4_follows_the_fuels_total_whichever_line_is_edited(own_line: bool, value: float,
                                                                          expected: float) -> None:
    lines = _split_fleet(with_traces=True)["calculation_lines"]
    edited = next(ln for ln in lines if ln["key"].endswith(":fac-kc01") is own_line)
    edit = event(edited["key"], "input|activity.total|recomputed", "edited", value, "gal")
    result = _split_fleet(line_decisions=[edit], with_traces=True)
    assert result["categories"]["mobile_combustion"]["total_co2e"] == pytest.approx(expected, abs=5e-4)
    assert sum(ln["results"]["total_co2e_t"] for ln in result["calculation_lines"]) == pytest.approx(expected, abs=5e-4)


def test_scope_1_keeps_the_ch4_that_stationary_gives_and_the_data_point_of_an_unworked_gas_is_empty() -> None:
    def response(*, gas_bill: bool) -> dict[str, Any]:
        store = FakeStore()
        store.add_document("X1", "CT-S1-MOBFUEL", [_record("d", "kc", 100, None, None, None, None)])
        if gas_bill:
            store.add_document("G1", "CT-S1-FUELQTY", [_gas(100)])
        lines = {"X1": "s1:mobile:diesel-fuel:company", "G1": "s1:stationary:natural-gas:company"}
        plan = _plan(mobile__diesel_fuel=[_entry()], stationary__natural_gas=[_entry()])
        settings = {line_plan.SETTINGS_KEY: plan, "recalculation": {"reported": {"scope1_ch4": 1.0}}}
        moves = {d["document_id"]: {"placements": [{"from": "supporting:unassigned", "to": lines[d["document_id"]]}]}
                 for d in store.documents}
        return EngagementRecalculationService(store, store, store).recalculate(
            world._engagement(settings, None), _own, moves)

    with_stationary = response(gas_bill=True)
    assert with_stationary["scope_totals"]["scope1"]["mass_t"]["CH4"] > 0
    alone = response(gas_bill=False)
    assert alone["scope_totals"]["scope1"]["mass_t"]["CH4"] is None
    items = {c["key"]: c for c in alone["comparisons"]}
    for key, status in (("scope1_ch4", "incomplete"), ("scope1_n2o", "not_reported")):
        assert (items[key]["recalculated"], items[key]["difference_pct"], items[key]["status"]) == (None, None, status)
    steps = alone["categories"]["mobile_combustion"]["steps"]
    assert all(s["result"] is None for s in steps if s["label"].startswith(("Total CH4", "Total N2O")))
    assert not any("CH4" in s["inputs"] for s in steps)


def test_a_record_line_never_shows_the_vehicle_group_flag() -> None:
    [line] = _run([("X1", "d", "kc", 100, None, None, None, None)], None, split=False)["calculation_lines"]
    assert "ch4_n2o_need_vehicle_groups" not in line["flags"] and "ch4_n2o_not_calculated" in line["flags"]


def test_a_lone_group_whose_own_line_is_empty_still_follows_the_fuel() -> None:
    lines = _split_fleet(0, with_traces=True)["calculation_lines"]
    edited = next(ln for ln in lines if ln["key"].endswith(":fac-kc01"))
    edit = event(edited["key"], "input|activity.total|recomputed", "edited", 2000, "gal")
    result = _split_fleet(0, line_decisions=[edit], with_traces=True)
    assert result["categories"]["mobile_combustion"]["total_co2e"] == pytest.approx(20.773, abs=5e-4)
    assert sum(ln["results"]["total_co2e_t"] for ln in result["calculation_lines"]) == pytest.approx(20.773, abs=5e-4)


def test_a_mobile_category_of_record_lines_only_never_asks_for_vehicle_groups() -> None:
    result = _run([("X1", "d", "kc", 100, None, None, None, None)], None, split=False)
    assert "ch4_n2o_need_vehicle_groups" not in result["categories"]["mobile_combustion"]["flags"]
