"""PRO-97 with PRO-132: on a Company-wide line of two parts, each part counts at its own facilities' share, so every
decision gives what the same decision gives on the facilities' own lines."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from backend.app.api.calculation_line_review import _mover
from backend.app.services import calc_line_review as rules
from backend.app.services import line_plan
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.request_service import Actor
from backend.tests.methodology_gate_support import ef_accepted
from backend.tests.services import test_golden_pro97 as world
from backend.tests.services.test_calculation_lines import KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_line_plan import _entry, _plan

CFR = "epa_40cfr98_subpart_c"
OIL = "Distillate Fuel Oil No. 2"
LEVEL = "s1:stationary:distillate-fuel-oil-no-2"
COMPANY, AT_KC, AT_STL = f"{LEVEL}:company", f"{LEVEL}:{KC['facilityId']}", f"{LEVEL}:{STL['facilityId']}"
SHARES = [(100, 40), (40, 100), (0, 100), (100, 0)]
# (input, side, value, unit); "<row>" is the first energy bill, 300 MMBtu (the operator is put on the second, 200)
CHANGES: dict[str, tuple[str, str, Any, str | None]] = {
    "total": ("activity.total", "recomputed", 600.0, "MMBtu"),
    "factor": ("ef.CO2", "recomputed", 75.0, "kg/MMBtu"),
    "gwp": ("gwp.CH4", "recomputed", 30.0, "t CO2e/t"),
    "conversion": ("unit_conversion", "recomputed", 1.02, "MMBtu/MMBtu"),
    "record": ("activity.total/<row>", "recomputed", 350.0, "MMBtu"),
    "operator": ("activity.total/<row>", "operator", "−", None),
    "share": ("share", "recomputed", 50.0, "%"),
}
RATE = 73.96e-3 + 3e-6 * 28 + 0.6e-6 * 265  # t CO2e per MMBtu (Subpart C, AR5)
HHV = ("hhv", "recomputed", 0.138, "MMBtu/gal")
# St Louis keeps a bill after its own 200 MMBtu is taken off, so its facility line stays a line with a figure
MIXED_PART = ((KC, 300), (STL, 200), (STL, 250))
AFTER_THE_HEAT_CONTENT = ("record", "operator", "share")  # what a line of two calculated parts still takes


class World:
    """One engagement, its records filed on a Company-wide line or on the facilities' lines, and the decisions on it."""

    def __init__(self, shares: tuple[int, int], company_wide: bool, fuels: int = 1,
                 energy: tuple[tuple[dict[str, str], float], ...] = ((KC, 300), (KC, 200)),
                 gal: dict[str, str] | None = STL) -> None:
        self.company_wide, self.events, self.clock = company_wide, [], datetime(2026, 12, 1, tzinfo=UTC)
        self.store, self.moves, self.on = FakeStore(), {}, {}
        for index, (plant, quantity) in enumerate(energy):
            self._add(f"E{index}", OIL, quantity, "MMBtu", plant)
        if gal is not None:
            self._add("G", OIL if fuels == 1 else "Kerosene", 1000, "gal", gal)
        settings: dict[str, Any] = {"facilities": [
            {**KC, "sharePct": shares[0], "jointVenturePct": shares[0]},
            {**STL, "sharePct": shares[1], "jointVenturePct": shares[1]}]}
        entries = [_entry()] if company_wide else [_entry("facility", f["facilityId"], f["name"]) for f in (KC, STL)]
        settings[line_plan.SETTINGS_KEY] = _plan(stationary__distillate_fuel_oil_no_2=entries)
        self.engagement = {**world._engagement(settings, "Equity Share"),
                           "methodology_ef_sources": ef_accepted(s1=(CFR,))}

    def _add(self, name: str, fuel: str, quantity: float, unit: str, plant: dict[str, str]) -> None:
        record = {**_gas(quantity, "2025-01-01", "2025-12-31", fuel=fuel, plant=plant["name"]),
                  "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}
        self.store.add_document(name, "CT-S1-FUELQTY", [record])
        line = COMPANY if self.company_wide else (AT_KC if plant is KC else AT_STL)
        self.on[name] = line
        if fuel != OIL:  # moved onto the diesel line, as a reviewer would
            self.moves[name] = {"placements": [{"from": "s1:stationary:kerosene:company", "to": line}]}

    def run(self, **kwargs: Any) -> dict[str, Any]:
        return EngagementRecalculationService(self.store, self.store, self.store).recalculate(
            self.engagement, _own, self.moves, line_decisions=self.events, with_traces=True, **kwargs)

    def line(self, key: str) -> dict[str, Any]:
        return next(ln for ln in self.run()["calculation_lines"] if ln["key"] == key)

    def keys(self, what: str) -> list[str]:
        """The lines a decision is made on: the Company-wide line, or the facility lines that hold what it is about."""

        if self.company_wide:
            return [COMPANY]
        if what == "gwp":  # PRO-128: a GWP is the whole line's, as its share is
            return list(dict.fromkeys(self.on.values()))
        energy = list(dict.fromkeys(line for name, line in self.on.items() if name.startswith("E")))
        return {"hhv": [self.on.get("G", "")], "record": [self.on["E0"]], "operator": [self.on["E1"]],
                "share": list(dict.fromkeys(self.on.values()))}.get(what, energy)

    def decide(self, name: str, action: str = "edit") -> list[str]:
        """The decision, made on the line's automatic trace as a decision POST makes it. Returns why it was refused."""

        input_id, side, value, unit = HHV if name == "hhv" else CHANGES[name]
        refused: list[str] = []
        for key in self.keys(name):
            inputs = self.line(key)["trace"]["inputs"]
            base = input_id.split("/")[0]
            if base not in inputs:  # PRO-128: a line of two parts names each part's inputs
                suffix = ".gal" if name == "hhv" else ".MMBtu"
                base = next((i for i in inputs if i.startswith(f"{base}#") and i.endswith(suffix)), base)
            target_id = base + input_id[len(input_id.split("/")[0]):]
            if "<row>" in input_id:
                rows = inputs[base]["rows"]
                target_id = target_id.replace("<row>", next(r["id"] for r in rows if r["id"].startswith("E1/" if name == "operator" else "E0/")))
            stream = rules.stream_of(rules.INPUT, target_id, side)
            stored = next((e for e in self.events if e["line_key"] == key and e["stream"] == stream), None)
            self.clock += timedelta(minutes=1)
            make = _mover(target=rules.INPUT, target_id=target_id, side=side, action=action,
                          inputs={"value": value, "unit": unit, "reason": "checked"},
                          record=stored["record"] if stored else rules.new_record(stream),
                          actor=Actor("u1", "Rev Iewer", "rev@example.com"), now=self.clock, switched=False)
            proposal = rules.Proposal(key, stream, make, stored=stored["record"] if stored else None)
            others = [e for e in self.events if e is not stored]
            EngagementRecalculationService(self.store, self.store, self.store).recalculate(
                self.engagement, _own, self.moves, line_decisions=others, proposal=proposal)
            if proposal.error is not None or proposal.record is None:
                refused.append(str(proposal.error))
                continue
            made = {"line_key": key, "stream": stream, "target": rules.INPUT, "target_id": target_id, "side": side,
                    "seq": (stored["seq"] if stored else 0) + 1, "record": proposal.record}
            self.events = [*others, made]
        return refused

    def figures(self) -> dict[str, float | None]:
        response = self.run()
        lines = [ln for ln in response["calculation_lines"] if ln["key"].startswith(LEVEL)]
        out: dict[str, float | None] = {
            "scope1": response["rollup"]["nodes"]["scope1_total"]["co2e_t"],
            "lines": sum(ln["results"]["total_co2e_t"] or 0.0 for ln in lines),
            "before_share": sum(ln["results"]["sum_co2e_t"] or 0.0 for ln in lines),
        }
        for gas in ("CO2", "CH4", "N2O"):
            out[f"share_adjusted.{gas}"] = sum((ln["results"]["share_adjusted"] or {}).get("co2e_t", {}).get(gas, 0.0)
                                               for ln in lines)
        out["company"] = sum(ln["results"].get("company_total_co2e_t") or 0.0 for ln in lines)
        category = response["categories"]["stationary_combustion"]
        out["category"] = category["total_co2e"] if category else None
        for gas, mass in (category["total_mass_t"] if category else {}).items():
            out[f"category.{gas}"] = mass
        out["unapplied"] = float(sum(n["kind"] == "consolidated_share" for n in response["needs_input"]))
        return out


def outside_the_boundary(shares: tuple[int, int], name: str | None) -> bool:
    """A share entered on a Company-wide line replaces every record's share. A facility line at 0% is outside the
    boundary and takes none (``test_a_share_entered_on_the_line_replaces_every_records_share``)."""

    return name == "share" and 0 in shares


def both(shares: tuple[int, int], steps: tuple[str, ...], **kwargs: Any) -> None:
    if outside_the_boundary(shares, "share" if "share" in steps else None):
        return
    together, apart = World(shares, True, **kwargs), World(shares, False, **kwargs)
    for step in steps:
        assert together.decide(step) == [], step
    # a facility line with no figure yet takes no share: there it is entered once every line has one
    for step in sorted(steps, key=lambda step: step in ("share", "gwp")):
        assert apart.decide(step) == [], step
    want, got = apart.figures(), together.figures()
    assert got == pytest.approx(want, rel=1e-9, abs=1e-9)
    line = together.line(COMPANY)
    if line["results"]["sum_co2e_t"]:
        assert line["consolidated_share_pct"] == pytest.approx(
            100 * line["results"]["total_co2e_t"] / line["results"]["sum_co2e_t"], rel=1e-9)


@pytest.mark.parametrize("fuels", [1, 2])
@pytest.mark.parametrize("name", [None, *CHANGES])
@pytest.mark.parametrize("shares", SHARES)
def test_a_change_then_the_heat_content(shares: tuple[int, int], name: str | None, fuels: int) -> None:
    both(shares, tuple(s for s in (name, "hhv") if s), fuels=fuels)


# one unit, records of both facilities: no heat content. A typed total is not here: see the module's last tests
@pytest.mark.parametrize("name", [n for n in CHANGES if n != "total"])
@pytest.mark.parametrize("shares", SHARES)
def test_a_change_on_one_part_of_two_facilities(shares: tuple[int, int], name: str) -> None:
    both(shares, (name,), energy=MIXED_PART, gal=None)


@pytest.mark.parametrize("name", [n for n in CHANGES if n != "total"])
@pytest.mark.parametrize("shares", SHARES)
def test_a_part_of_two_facilities_beside_a_heat_content(shares: tuple[int, int], name: str) -> None:
    both(shares, (name, "hhv"), energy=MIXED_PART)


@pytest.mark.parametrize("name", list(CHANGES))
def test_without_the_heat_content_the_line_stays_empty(name: str) -> None:
    line = World((100, 40), True)
    assert line.decide(name) == []
    assert line.line(COMPANY)["results"]["total_co2e_t"] is None and line.figures()["scope1"] is None


@pytest.mark.parametrize("shares", SHARES)
def test_a_typed_total_takes_the_share_of_its_parts_records(shares: tuple[int, int]) -> None:
    """A typed total names no facility: it counts at the share of the part's records as read, weighted by quantity,
    with and without a second part."""

    weighted = (300 * shares[0] + 450 * shares[1]) / 750 / 100
    for gal in (STL, None):
        world_ = World(shares, True, energy=MIXED_PART, gal=gal)
        assert world_.decide("total") == []
        second = 0.0
        if gal is not None:
            assert world_.decide("hhv") == []
            second = 1000 * 0.138 * RATE * shares[1] / 100
        assert world_.figures()["scope1"] == pytest.approx(600 * RATE * weighted + second, rel=1e-9)


@pytest.mark.parametrize("fuels", [1, 2])
@pytest.mark.parametrize("name", AFTER_THE_HEAT_CONTENT)
@pytest.mark.parametrize("shares", SHARES)
def test_the_heat_content_then_a_change(shares: tuple[int, int], name: str, fuels: int) -> None:
    both(shares, ("hhv", name), fuels=fuels)


@pytest.mark.parametrize("steps", [("share", "hhv"), ("hhv", "share")])
@pytest.mark.parametrize("shares", SHARES)
def test_a_share_entered_on_the_line_replaces_every_records_share(shares: tuple[int, int],
                                                                  steps: tuple[str, ...]) -> None:
    line = World(shares, True)
    for step in steps:
        assert line.decide(step) == []
    assert line.figures()["scope1"] == pytest.approx((500 + 1000 * 0.138) * RATE * 0.5, rel=1e-9)
    assert line.line(COMPANY)["consolidated_share_pct"] == pytest.approx(50)


def test_the_reported_case() -> None:
    line = World((100, 40), True)
    assert line.decide("total") == [] and line.decide("hhv") == []
    expected = (600 + 1000 * 0.138 * 0.4) * RATE
    assert line.figures()["scope1"] == pytest.approx(expected, rel=1e-9)
    assert expected == pytest.approx(48.6178, abs=1e-4)


@pytest.mark.parametrize("seed", range(40))
def test_random_sequences_give_what_the_facility_lines_give(seed: int) -> None:
    """Changes, their reverts and the heat content in any order. A facility line with no figure takes no share, and a
    share on the Company-wide line is the whole line's, so the facility lines enter it last."""

    pick = random.Random(seed)
    shares = pick.choice([(100, 40), (40, 100), (75, 20), (90, 90)])
    fuels = pick.choice([1, 2])
    together, apart = World(shares, True, fuels=fuels), World(shares, False, fuels=fuels)
    heat = False
    done: list[tuple[str, str]] = []
    share: str | None = None
    gwps: list[str] = []
    for _ in range(6):
        entered = [name for name, _ in done]
        name = pick.choice([*CHANGES, "hhv"])
        action = "revert" if name != "hhv" and name in entered and pick.random() < 0.35 else "edit"
        if name == "hhv" and heat:
            continue
        refused = together.decide(name, action)
        if refused:  # only what a line of two calculated parts does not take
            assert heat and name not in AFTER_THE_HEAT_CONTENT, (name, action, refused)
            continue
        heat = heat or name == "hhv"
        if name == "share":
            share = action
            done.append((name, action))
            continue
        if name == "gwp":
            gwps.append(action)
            done.append((name, action))
            continue
        done.append((name, action))
        assert apart.decide(name, action) == [], (done, name, action)
    if not heat:  # end with it: before it, the Company-wide line is empty (see above)
        assert together.decide("hhv") == [] and apart.decide("hhv") == [], done
    if share == "edit":
        assert apart.decide("share") == [], done
    for action in gwps:  # replayed: a revert goes back to the entry before it
        assert apart.decide("gwp", action) == [], done
    if share != "edit" or 0 not in shares:
        assert together.figures() == pytest.approx(apart.figures(), rel=1e-9, abs=1e-9), done
