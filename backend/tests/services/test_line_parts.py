"""PRO-128: a line whose records use different units or fuels is edited part by part."""

from __future__ import annotations

import re
from typing import Any

import pytest

from backend.app.services.calc_trace import parts
from backend.app.services.company_column import company_side
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.methodology_gate_support import ef_accepted
from backend.tests.services import test_golden_pro97 as world
from backend.tests.services.calc_trace.test_calc_trace_decisions import event, line_of
from backend.tests.services.test_calculation_lines import KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_vehicle_data import _record

CFR = "epa_40cfr98_subpart_c"
OIL = "Distillate Fuel Oil No. 2"
LINE = "s1:stationary:distillate-fuel-oil-no-2:company"
DIST, KERO = "#distillate-fuel-oil-no-2.gal", "#kerosene.gal"
# t CO2e per MMBtu (40 CFR Part 98 Subpart C, AR5)
RATE_DIST = 73.96e-3 + 3e-6 * 28 + 0.6e-6 * 265
RATE_KERO = 75.20e-3 + 3e-6 * 28 + 0.6e-6 * 265
MOVED = {"K": {"placements": [{"from": "s1:stationary:kerosene:company", "to": LINE}]}}


def two_fuels(**quantities: float) -> FakeStore:
    """Gallons of two fuels Subpart C has no per-gallon factor for, on one line."""

    store = FakeStore()
    for name, fuel in (("P", OIL), ("K", "Kerosene")):
        quantity = quantities.get(name, 1000)
        store.add_document(name, "CT-S1-FUELQTY", [{**_gas(quantity, "2025-01-01", "2025-12-31", fuel=fuel),
                                                    "activity_quantity": (quantity, "gal"),
                                                    "activity_unit": ("gal", None)}])
    return store


def work(store: FakeStore, *events: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL]}, "methodology_ef_sources": ef_accepted(s1=(CFR,))}
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, MOVED, with_traces=True, line_decisions=list(events), **kwargs)


def hhv(tag: str, value: float, status: str = "edited") -> dict[str, Any]:
    return event(LINE, f"input|hhv{tag}|recomputed", status, value, "MMBtu/gal")


def scope1(response: dict[str, Any]) -> float | None:
    return response["rollup"]["nodes"]["scope1_total"]["co2e_t"]


def test_two_heat_contents_on_one_line_are_one_each() -> None:
    response = work(two_fuels(), hhv(DIST, 0.138), hhv(KERO, 0.135))
    expected = 1000 * 0.138 * RATE_DIST + 1000 * 0.135 * RATE_KERO
    assert line_of(response, LINE)["results"]["total_co2e_t"] == pytest.approx(expected, rel=1e-9)
    assert scope1(response) == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("tag", [DIST, KERO])
def test_one_heat_content_of_two_leaves_the_line_and_the_scope_empty(tag: str) -> None:
    response = work(two_fuels(), hhv(tag, 0.138))
    assert line_of(response, LINE)["results"]["total_co2e_t"] is None
    assert scope1(response) is None


def test_a_reverted_heat_content_is_gone() -> None:
    response = work(two_fuels(), hhv(DIST, 0.138), hhv(KERO, 0.135, "pending"))
    assert scope1(response) is None


def test_a_part_reads_its_own_streams_under_the_plain_names() -> None:
    mine = hhv(DIST, 0.138)["record"]
    other = hhv(KERO, 0.135)["record"]
    records = {f"input|hhv{DIST}|recomputed": mine, f"input|hhv{KERO}|recomputed": other}
    assert parts.records_of(records, (OIL, "gal")) == {"input|hhv|recomputed": mine}


def test_the_newer_of_the_plain_and_the_parts_own_entry_counts() -> None:
    plain = hhv("", 0.138)["record"]
    plain["decision"]["basis"] = '{"part":["Distillate Fuel Oil No. 2","gal"],"named":true}'
    undone = hhv(DIST, 0.14, "pending")["record"]
    undone["history"] = [{"at": "2026-11-27T10:00:00Z"}]
    records = {"input|hhv|recomputed": plain, f"input|hhv{DIST}|recomputed": undone}
    assert parts.records_of(records, (OIL, "gal"))["input|hhv|recomputed"] is undone
    assert parts.records_of(records, ("Kerosene", "gal")) == {}


def test_a_mobile_line_of_two_fuels_in_one_unit_takes_each_fuels_factor() -> None:
    def store(names: str) -> FakeStore:
        s = FakeStore()
        for name, fuel, gallons in (("G", "Motor Gasoline", 1000), ("D", "Diesel Fuel", 500)):
            if name in names:
                record = _record("d", "kc", gallons, "Medium- and Heavy-Duty Vehicles", 2018, gallons * 10, "mi")
                s.add_document(name, "CT-S1-MOBFUEL", [{**record, "fuel_type": (fuel, None)}])
        return s

    def run(names: str, moved: dict | None = None, events: tuple = ()) -> dict:
        return EngagementRecalculationService(*[store(names)] * 3).recalculate(
            world._engagement({"facilities": world.FACILITIES}, None), _own, moved or {}, with_traces=True,
            line_decisions=list(events))

    gasoline, diesel = "s1:mobile:motor-gasoline:company", "s1:mobile:diesel-fuel:company"
    moved = {"D": {"placements": [{"from": diesel, "to": gasoline}]}}
    mixed = line_of(run("GD", moved), gasoline)
    factors = [event(gasoline, f"input|{i}|recomputed", "edited", 9.0, "kg/gal")
               for i in mixed["trace"]["inputs"] if i.startswith("ef.CO2#")]
    assert len(factors) == 2

    worked = run("GD", moved, factors)
    alone = [line_of(run(name, events=[event(key, "input|ef.CO2|recomputed", "edited", 9.0, "kg/gal")]), key)
             ["results"]["total_co2e_t"] for name, key in (("G", gasoline), ("D", diesel))]
    line = line_of(worked, gasoline)
    assert line["results"]["total_co2e_t"] == pytest.approx(sum(alone), rel=1e-12)
    assert worked["rollup"]["nodes"]["scope1_total"]["co2e_t"] == pytest.approx(sum(alone), rel=1e-12)
    assert len(line["decisions"]["applied"]) == 2 and line["decisions"]["not_applied"] == []


def test_the_share_and_gwp_of_a_line_of_two_parts_are_open_to_a_change() -> None:
    inputs = line_of(work(two_fuels(), hhv(DIST, 0.138), hhv(KERO, 0.135)), LINE)["trace"]["inputs"]
    for name in ("share", "gwp.CO2", "gwp.CH4", "gwp.N2O"):
        assert inputs[name]["decidable"] is True, (name, inputs[name].get("why_not"))
        assert "why_not" not in inputs[name]


def test_a_mobile_line_of_two_fuels_in_two_units_takes_each_fuels_factor() -> None:
    def store(names: str) -> FakeStore:
        s = FakeStore()
        for name, fuel, quantity, unit in (("G", "Motor Gasoline", 1000, "gal"),
                                           ("C", "Compressed Natural Gas (CNG)", 20000, "scf")):
            if name in names:
                record = _record("d", "kc", quantity, "Passenger Cars", 2018, 9000, "mi")
                s.add_document(name, "CT-S1-MOBFUEL", [
                    {**record, "fuel_type": (fuel, None), "activity_unit": (unit, None),
                     "activity_quantity": (quantity, unit)}])
        return s

    def run(names: str, moved: dict | None = None, events: tuple = ()) -> dict:
        return EngagementRecalculationService(*[store(names)] * 3).recalculate(
            world._engagement({"facilities": world.FACILITIES}, None), _own, moved or {}, with_traces=True,
            line_decisions=list(events))

    gasoline = "s1:mobile:motor-gasoline:company"
    gas = next(ln["key"] for ln in run("C")["calculation_lines"] if ln["step1"]["rows"])
    moved = {"C": {"placements": [{"from": gas, "to": gasoline}]}}
    mixed = line_of(run("GC", moved), gasoline)
    ids = sorted(i for i in mixed["trace"]["inputs"] if i.startswith("ef.CO2#"))
    assert ids == ["ef.CO2#compressed-natural-gas-cng.scf", "ef.CO2#motor-gasoline.gal"]

    values = {ids[0]: (0.07, "kg/scf", "C", gas), ids[1]: (9.0, "kg/gal", "G", gasoline)}
    worked = run("GC", moved, [event(gasoline, f"input|{i}|recomputed", "edited", v, u)
                               for i, (v, u, _, _) in values.items()])
    alone = sum(line_of(run(name, events=[event(key, "input|ef.CO2|recomputed", "edited", v, u)]), key)
                ["results"]["total_co2e_t"] for v, u, name, key in values.values())
    line = line_of(worked, gasoline)
    assert line["results"]["total_co2e_t"] == pytest.approx(alone, rel=1e-12)
    assert worked["rollup"]["nodes"]["scope1_total"]["co2e_t"] == pytest.approx(alone, rel=1e-12)
    assert len(line["decisions"]["applied"]) == 2 and line["decisions"]["not_applied"] == []


def test_an_unreadable_unit_and_a_single_date_on_a_line_of_two_units() -> None:
    """PRO-139 on a mixed line: a record in a unit nothing reads counts in neither part and is said; one with a single
    date counts in its unit's part. The parts are edited as without them."""

    gas_line = "s1:stationary:natural-gas:company"

    def bill(quantity: float, unit: str, date: str | None = None) -> dict[str, Any]:
        record = {**_gas(quantity), "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}
        if date is not None:
            del record["service_period_start"], record["service_period_end"]
            record["transaction_date"] = (date, None)
        return record

    def run(*extra: dict[str, Any], factor: float | None = None) -> dict[str, Any]:
        store = FakeStore()
        for name, record in enumerate([bill(6500, "therm"), bill(100000, "scf"), *extra]):
            store.add_document(f"D{name}", "CT-S1-FUELQTY", [record])
        engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                      "settings": {"facilities": [KC, STL]}, "methodology_ef_sources": ef_accepted()}
        events = [] if factor is None else [
            event(gas_line, "input|ef.CO2#natural-gas.scf|recomputed", "edited", factor, "kg/scf")]
        return EngagementRecalculationService(store, store, store).recalculate(
            engagement, _own, {}, with_traces=True, line_decisions=events)

    def total(response: dict[str, Any]) -> float:
        value = line_of(response, gas_line)["results"]["total_co2e_t"]
        assert scope1(response) == pytest.approx(value, rel=1e-12)
        return value

    for factor in (None, 0.06):
        plain = total(run(factor=factor))
        unread = run(bill(50, "widgets"), factor=factor)
        assert total(unread) == pytest.approx(plain, rel=1e-12)
        assert any("not a usable number" in item["message"] for item in unread["needs_input"])
        dated = run(bill(1000, "therm", "2025-03-15"), factor=factor)
        assert total(dated) == pytest.approx(plain + 100 * (53.06e-3 + 1e-6 * 28 + 0.1e-6 * 265), rel=1e-9)


@pytest.mark.parametrize(("tag", "value"), [("MMBtu", 60.0), ("scf", 0.06)])
def test_the_results_boxes_follow_a_parts_decision(tag: str, value: float) -> None:
    """The panel's per-gas rows and its total are the line's decided figures, not the automatic ones."""

    gas_line = "s1:stationary:natural-gas:company"
    store = FakeStore()
    for name, quantity, unit in (("T", 6500, "therm"), ("S", 100000, "scf")):
        store.add_document(name, "CT-S1-FUELQTY",
                           [{**_gas(quantity), "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}])
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL]}, "methodology_ef_sources": ef_accepted()}
    line = line_of(EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, {}, with_traces=True, line_decisions=[event(
            gas_line, f"input|ef.CO2#natural-gas.{tag}|recomputed", "edited", value,
            "kg/MMBtu" if tag == "MMBtu" else "kg/scf")]), gas_line)
    boxes = {b["id"]: b["recomputed"]["result"]["value"] for s in line["trace"]["steps"] for b in s["blocks"]
             if s["id"] == "results"}
    after = line["results"]["share_adjusted"]
    for gas in ("CO2", "CH4", "N2O"):
        assert boxes[f"results.gas.{gas}.mass"] == pytest.approx(after["mass_t"][gas], rel=1e-12)
        assert boxes[f"results.gas.{gas}.co2e"] == pytest.approx(after["co2e_t"][gas], rel=1e-12)
    total = line["results"]["total_co2e_t"]
    assert boxes["results.gas_total"] == pytest.approx(total, rel=1e-12)
    assert boxes["results.total"] == boxes["results.sum"] == pytest.approx(total, rel=1e-12)
    terms = next(b["recomputed"]["terms"] for s in line["trace"]["steps"] for b in s["blocks"] if b["id"] == "results.total")
    assert terms[0]["operand"]["value"] == pytest.approx(line["results"]["sum_co2e_t"], rel=1e-12)


def test_a_change_on_one_part_leaves_the_gas_masses_of_a_part_of_mixed_shares() -> None:
    """Gasoline of two facilities (100% and 40%) in two vehicle types, beside diesel: CO2 follows each record's fuel and
    CH4 and N2O its distance, so each gas of each part keeps its own records' shares whatever is decided."""

    gasoline, diesel = "s1:mobile:motor-gasoline:company", "s1:mobile:diesel-fuel:company"
    store = FakeStore()
    for name, fuel, facility, gallons, vehicle in (
            ("G1", "Motor Gasoline", "kc", 1000, "Medium- and Heavy-Duty Vehicles"),
            ("G2", "Motor Gasoline", "stl", 500, "Passenger Cars"),
            ("D", "Diesel Fuel", "stl", 700, "Medium- and Heavy-Duty Vehicles")):
        record = _record("d", facility, gallons, vehicle, 2018, gallons * 10, "mi")
        store.add_document(name, "CT-S1-MOBFUEL", [{**record, "fuel_type": (fuel, None)}])

    def run(*events: dict[str, Any]) -> dict[str, Any]:
        return EngagementRecalculationService(store, store, store).recalculate(
            world._engagement({"facilities": world.FACILITIES}, "Equity Share"), _own,
            {"D": {"placements": [{"from": diesel, "to": gasoline}]}}, with_traces=True, line_decisions=list(events))

    before = run()
    tag = "#diesel-fuel.gal"  # the part of one share: the other's mixed shares take no change
    side = line_of(before, gasoline)["trace"]["inputs"][f"ef.CO2{tag}"]["recomputed"]
    after = run(event(gasoline, f"input|ef.CO2{tag}|recomputed", "edited", side["value"], side["unit"]))
    assert line_of(after, gasoline)["decisions"]["applied"]
    was, now = (r["categories"]["mobile_combustion"] for r in (before, after))
    assert now["total_mass_t"] == pytest.approx(was["total_mass_t"], rel=1e-9)
    assert now["total_co2e"] == pytest.approx(was["total_co2e"], rel=1e-9)


def _compared_with(value: Any, path: str = "") -> list[str]:
    """Every company figure and difference under a line, by where it is."""

    if isinstance(value, dict):
        return [p for k, v in value.items() for p in (
            [f"{path}.{k}={v}"] if k in ("company", "difference", "differs") and v is not None
            else _compared_with(v, f"{path}.{v.get('id') if isinstance(v, dict) and v.get('id') else k}"))]
    if isinstance(value, list):
        return [p for i, v in enumerate(value)
                for p in _compared_with(v, f"{path}[{v.get('id', i) if isinstance(v, dict) else i}]")]
    return []


def _two_gases() -> FakeStore:
    store = FakeStore()
    for name, quantity, unit in (("H", 2500, "MMBtu"), ("S", 100000, "scf")):
        store.add_document(name, "CT-S1-FUELQTY", [{**_gas(quantity, "2025-01-01", "2025-12-31"),
                                                    "activity_quantity": (quantity, unit),
                                                    "activity_unit": (unit, None)}])
    return store


def _gasoline_and_diesel() -> FakeStore:
    store = FakeStore()
    for name, fuel, gallons in (("G", "Motor Gasoline", 1000), ("D", "Diesel Fuel", 500)):
        record = _record("d", "kc", gallons, "Passenger Cars", 2018, gallons * 10, "mi")
        store.add_document(name, "CT-S1-MOBFUEL", [{**record, "fuel_type": (fuel, None)}])
    return store


@pytest.mark.parametrize("how", ["workbook", "setup"])
@pytest.mark.parametrize("family, key, unit, company", [
    ("gas", "s1:stationary:natural-gas:company", "MMBtu", 2602.6),
    ("mobile", "s1:mobile:motor-gasoline:company", "gal", 5000),
])
def test_the_companys_figure_for_the_whole_line_is_compared_with_no_part(family: str, key: str, unit: str,
                                                                         company: float, how: str) -> None:
    """A line of two calculated parts: the company's activity and total are the line's, so no part says it differs from
    them, in the response or its panel, before or after a part is changed."""

    store = _two_gases() if family == "gas" else _gasoline_and_diesel()

    def run(*events: dict[str, Any]) -> dict[str, Any]:
        settings: dict[str, Any] = {"facilities": world.FACILITIES}
        if how == "setup":
            settings["recalculation"] = {"reported_activity": {key: {"quantity": company, "unit": unit}},
                                         "reported_lines": {key: 200.0}}
        engagement = world._engagement(settings, None)
        if how == "workbook":
            engagement[company_side.ATTACHED] = [
                {"target": "company", "line_key": key, "target_id": target,
                 "record": {"decision": {"status": "edited", "value": value, "unit": of}}}
                for target, value, of in (("activity.total", company, unit), ("total", 200.0, "t CO2e"))]
        moved = {"D": {"placements": [{"from": "s1:mobile:diesel-fuel:company", "to": key}]}} if family == "mobile" else {}
        return EngagementRecalculationService(store, store, store).recalculate(
            engagement, _own, moved, with_traces=True, line_decisions=list(events))

    line = line_of(run(), key)
    named = sorted(i for i in line["trace"]["inputs"] if i.startswith("ef.CO2#"))
    assert len(named) == 2 and line["reported_total_co2e_t"] == 200.0
    side = line["trace"]["inputs"][named[0]]["recomputed"]
    changed = line_of(run(event(key, f"input|{named[0]}|recomputed", "edited", side["value"] * 1.1, side["unit"])), key)
    for made in (line, changed):
        assert _compared_with(made) == []
        assert made["reported_total_co2e_t"] == 200.0
        assert made["difference_t"] == pytest.approx(made["results"]["total_co2e_t"] - 200.0)


def _differences(store: FakeStore, key: str, quantity: float, unit: str, *, cfr: bool) -> dict[str, float]:
    """Every difference the line shows against the company's activity, by where it is, the parts' names left out."""

    settings: dict[str, Any] = {"facilities": world.FACILITIES, "recalculation": {
        "reported_activity": {key: {"quantity": quantity, "unit": unit}}}}
    engagement = world._engagement(settings, None)
    if cfr:
        engagement["methodology_ef_sources"] = ef_accepted(s1=("epa_40cfr98_subpart_c",))
    moved = {"D": {"placements": [{"from": "s1:mobile:diesel-fuel:company", "to": key}]}} if "mobile" in key else {}
    line = line_of(EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, moved, with_traces=True), key)
    found = {f"{i}": item["difference"] for i, item in line["trace"]["inputs"].items()
             if item.get("difference") is not None}
    for block in (b for s in line["trace"]["steps"] for b in s["blocks"]
                  if b["id"].split("#")[0] in ("activity", "conversion", "emissions.CO2")):
        operation = block.get("recomputed") or {}
        for at, operand in enumerate([*(t["operand"] for t in operation.get("terms", [])), operation.get("result")]):
            if operand and operand.get("difference") is not None:
                found[f"{block['id']}[{at}]"] = operand["difference"]
    return {re.sub(r"#[a-z0-9-]+\.[A-Za-z]+", "", k): round(v, 6) for k, v in found.items()}


def _gas_bills(*bills: tuple[float, str]) -> FakeStore:
    store = FakeStore()
    for index, (quantity, unit) in enumerate(bills):
        store.add_document(f"B{index}", "CT-S1-FUELQTY", [{**_gas(quantity, "2025-01-01", "2025-12-31"),
                                                          "activity_quantity": (quantity, unit),
                                                          "activity_unit": (unit, None)}])
    return store


COMPANY_CASES = {
    "one calculated, therm against MMBtu": (((2500, "MMBtu"), (100000, "scf")), 25000, "therm", True),
    "one calculated, kWh against MMBtu": (((2500, "MMBtu"), (100000, "scf")), 732678, "kWh", True),
    "one calculated, MMBtu against MMBtu": (((2500, "MMBtu"), (100000, "scf")), 5000, "MMBtu", True),
    "one calculated, one record of 300": (((300, "MMBtu"), (100000, "scf")), 5000, "MMBtu", True),
    "one calculated, MMBtu against therm": (((25000, "therm"), (100000, "scf")), 2500, "MMBtu", True),
    "one calculated, therm against therm": (((25000, "therm"), (100000, "scf")), 20000, "therm", True),
    "two calculated, therm against MMBtu": (((2500, "MMBtu"), (100000, "scf")), 25000, "therm", False),
    "two calculated, MMBtu against MMBtu": (((2500, "MMBtu"), (100000, "scf")), 5000, "MMBtu", False),
    "mobile two calculated, gal": (None, 5000, "gal", False),
    "mobile two calculated, L": (None, 5000, "L", False),
}

# staging's differences on these lines (Step 1, Step 2 and the first gas), read from it
STAGING_DIFFERENCES: dict[str, dict[str, float]] = {
    "one calculated, therm against MMBtu": {
        "conversion[2]": 0.0, "emissions.CO2[0]": 0.0, "emissions.CO2[1]": 0.0, "emissions.CO2[2]": 0.0,
        "emissions.CO2[3]": 0.0
    },
    "one calculated, kWh against MMBtu": {
        "conversion[2]": -0.001107, "emissions.CO2[0]": -0.001107, "emissions.CO2[1]": 0.0, "emissions.CO2[2]": 0.0,
        "emissions.CO2[3]": -5.9e-05
    },
    "one calculated, MMBtu against MMBtu": {
        "activity.total": -2500.0, "activity[0]": -2500.0, "activity[1]": -2500.0, "conversion[0]": -2500.0,
        "conversion[1]": 0.0, "conversion[2]": -2500.0, "emissions.CO2[0]": -2500.0, "emissions.CO2[1]": 0.0,
        "emissions.CO2[2]": 0.0, "emissions.CO2[3]": -132.65
    },
    "one calculated, one record of 300": {
        "activity.total": -4700.0, "activity[0]": -4700.0, "activity[1]": -4700.0, "conversion[0]": -4700.0,
        "conversion[1]": 0.0, "conversion[2]": -4700.0, "emissions.CO2[0]": -4700.0, "emissions.CO2[1]": 0.0,
        "emissions.CO2[2]": 0.0, "emissions.CO2[3]": -249.382
    },
    "one calculated, MMBtu against therm": {
        "conversion[2]": 0.0, "emissions.CO2[0]": 0.0, "emissions.CO2[1]": 0.0, "emissions.CO2[2]": 0.0,
        "emissions.CO2[3]": 0.0
    },
    "one calculated, therm against therm": {
        "activity.total": 5000.0, "activity[0]": 5000.0, "activity[1]": 5000.0, "conversion[0]": 5000.0,
        "conversion[1]": 0.0, "conversion[2]": 500.0, "emissions.CO2[0]": 500.0, "emissions.CO2[1]": 0.0,
        "emissions.CO2[2]": 0.0, "emissions.CO2[3]": 26.53
    },
    "two calculated, therm against MMBtu": {},
    "two calculated, MMBtu against MMBtu": {},
    "mobile two calculated, gal": {},
    "mobile two calculated, L": {},
}


@pytest.mark.parametrize("case", COMPANY_CASES)
def test_the_companys_figure_is_compared_only_with_figures_of_its_unit(case: str) -> None:
    """A line of several parts shows the differences staging does (read from it on these lines), none across units."""

    bills, quantity, unit, cfr = COMPANY_CASES[case]
    store = _gas_bills(*bills) if bills else _gasoline_and_diesel()
    key = "s1:stationary:natural-gas:company" if bills else "s1:mobile:motor-gasoline:company"
    assert _differences(store, key, quantity, unit, cfr=cfr) == STAGING_DIFFERENCES[case]


def _natural_gas(store: FakeStore, company: tuple[float, str] | None, *events: dict[str, Any],
                 cfr: bool = True) -> dict[str, Any]:
    key = "s1:stationary:natural-gas:company"
    settings: dict[str, Any] = {"facilities": world.FACILITIES}
    if company:
        settings["recalculation"] = {"reported_activity": {key: {"quantity": company[0], "unit": company[1]}}}
    engagement = world._engagement(settings, None)
    if cfr:  # per-MMBtu factors only: the scf bills wait for a heat content
        engagement["methodology_ef_sources"] = ef_accepted(s1=("epa_40cfr98_subpart_c",))
    return line_of(EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, {}, with_traces=True, line_decisions=list(events)), key)


@pytest.mark.parametrize("basis", [None, '{"value": null, "unit": "MMBtu/scf", "source": null, "grid_region": null, '
                                         '"part": ["Natural Gas", "scf"], "named": true}'])
def test_a_heat_content_that_adds_a_second_part_ends_the_comparison_with_the_first(basis: str | None) -> None:
    """Saved before parts were named, or saved for its part since: with two calculated, no part shows a difference
    against the company's whole-line figure."""

    stream = "input|hhv#natural-gas.scf|recomputed" if basis else "input|hhv|recomputed"
    heat = event("s1:stationary:natural-gas:company", stream, "edited", 0.00103, "MMBtu/scf")
    if basis:
        heat["record"]["decision"]["basis"] = basis
    store = _gas_bills((2500, "MMBtu"), (100000, "scf"))
    before, after = _natural_gas(store, (2603, "MMBtu")), _natural_gas(store, (2603, "MMBtu"), heat)
    assert before["trace"]["inputs"]["activity.total#natural-gas.MMBtu"]["difference"] == pytest.approx(-103)
    assert sum(r["calculated"] for r in after["step1"]["runs"]) == 2
    named = [item for i, item in after["trace"]["inputs"].items() if "#" in i]
    boxes = [b for s in after["trace"]["steps"] if s["id"] != "results" for b in s["blocks"]]
    assert named and all(item.get("difference") is None for item in named)
    assert [p for p in _compared_with([b.get("recomputed") for b in boxes]) if ".difference" in p] == []


@pytest.mark.parametrize("name, unit, at", [("activity.total", "scf", "#natural-gas.scf"),
                                            ("ef.CO2", "kg/scf", "#natural-gas.scf"),
                                            ("ef.CO2", "kg/MMBtu", "#natural-gas.MMBtu"),
                                            ("ef.CO2", "kg/gal", "")])
def test_a_saved_company_value_stays_with_its_units_part_or_with_none(name: str, unit: str, at: str) -> None:
    """A company value saved while the line held one part: another arriving does not move it onto the first. One whose
    unit is neither part's is kept under the name it was saved on."""

    saved = event("s1:stationary:natural-gas:company", f"input|{name}|company", "edited", 777.25, unit)
    line = _natural_gas(_gas_bills((2500, "MMBtu"), (100000, "scf")), None, saved, cfr=False)
    held = [i for i, item in line["trace"]["inputs"].items()
            if ((item.get("company") or {}).get("decision") or {}).get("value") == 777.25]
    assert held == [f"{name}{at}"]


def test_a_company_value_that_both_fuels_units_fit_is_tied_to_neither() -> None:
    key = "s1:mobile:motor-gasoline:company"
    saved = event(key, "input|ef.CO2|company", "edited", 7.5, "kg/gal")
    moved = {"D": {"placements": [{"from": "s1:mobile:diesel-fuel:company", "to": key}]}}
    store = _gasoline_and_diesel()
    line = line_of(EngagementRecalculationService(store, store, store).recalculate(
        world._engagement({"facilities": world.FACILITIES}, None), _own, moved, with_traces=True,
        line_decisions=[saved]), key)
    held = [i for i, item in line["trace"]["inputs"].items()
            if ((item.get("company") or {}).get("decision") or {}).get("value") == 7.5]
    assert held == ["ef.CO2"]
