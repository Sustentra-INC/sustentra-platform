"""PRO-128: a decision saved by the code before parts were edited on their own gives the figure and the status it gave
there, before and after any further change to another input.

``backend/tests/fixtures/decisions_saved_before_parts.json`` holds decisions written by that code (staging, 6b41ab92) with
what it showed for them: each input decided on its own, with a heat content before or after it, on lines of one and of two
parts, stationary and mobile, at equal and different shares. To write it again, copy this file into that code and run it
with ``WRITE_DECISIONS=<path of the fixture>``. Every case runs, with every tenth change; ``EVERY_MOVE=1`` makes every
change on every case (about half an hour)."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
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
from backend.tests.services.test_vehicle_data import _record

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "decisions_saved_before_parts.json"
CFR = "epa_40cfr98_subpart_c"
OIL = "Distillate Fuel Oil No. 2"
DIESEL_LINE = "s1:stationary:distillate-fuel-oil-no-2:company"
GAS_LINE = "s1:stationary:natural-gas:company"
GASOLINE_LINE = "s1:mobile:motor-gasoline:company"
MOVED_DIESEL = "s1:mobile:diesel-fuel:company"
HEAT = {"gal": (0.138, "MMBtu/gal"), "scf": (0.00103, "MMBtu/scf")}


def _bill(quantity: float, unit: str, fuel: str, plant: dict[str, str]) -> dict[str, Any]:
    return {**_gas(quantity, "2025-01-01", "2025-12-31", fuel=fuel, plant=plant["name"]),
            "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}


# name: (kind, line, shares of Kansas City and St Louis, bills there when the decisions are saved, bills that came later)
SHAPES: dict[str, tuple[str, str, tuple[int, int], list[tuple[Any, ...]], list[tuple[Any, ...]]]] = {
    "oil, two parts, shares 100 and 40": ("oil", DIESEL_LINE, (100, 40),
                                          [(300, "MMBtu", OIL, KC), (200, "MMBtu", OIL, KC), (1000, "gal", OIL, STL)], []),
    "oil, two parts, equal shares": ("oil", DIESEL_LINE, (100, 100),
                                     [(300, "MMBtu", OIL, KC), (200, "MMBtu", OIL, STL), (1000, "gal", OIL, STL)], []),
    "oil, one part": ("oil", DIESEL_LINE, (100, 40), [(300, "MMBtu", OIL, KC), (200, "MMBtu", OIL, STL)], []),
    "gas, two parts, shares 40 and 100": ("gas", GAS_LINE, (40, 100),
                                          [(250000, "MMBtu", "natural_gas", KC), (250000, "scf", "natural_gas", STL)], []),
    "gas, two parts, equal shares": ("gas", GAS_LINE, (100, 100),
                                     [(2500, "MMBtu", "natural_gas", KC), (100000, "scf", "natural_gas", STL)], []),
    "oil, the second part came later": ("oil", DIESEL_LINE, (100, 40), [(1000, "gal", OIL, STL)],
                                        [(500, "MMBtu", OIL, KC)]),
    "gas by Subpart C, shares 40 and 100": ("cfr gas", GAS_LINE, (40, 100),
                                            [(250000, "MMBtu", "natural_gas", KC), (250000, "scf", "natural_gas", STL)], []),
    "gas by Subpart C, equal shares": ("cfr gas", GAS_LINE, (100, 100),
                                       [(2500, "MMBtu", "natural_gas", KC), (100000, "scf", "natural_gas", STL)], []),
    "gas, the second part came later": ("gas", GAS_LINE, (100, 40), [(100000, "scf", "natural_gas", STL)],
                                        [(2500, "MMBtu", "natural_gas", KC)]),
    "mobile, one part": ("mobile", GASOLINE_LINE, (100, 100), [("G", "Motor Gasoline", 1000)], []),
    "mobile, the second part came later": ("mobile", GASOLINE_LINE, (100, 100), [("G", "Motor Gasoline", 1000)],
                                           [("D", "Diesel Fuel", 500)]),
}


class Line:
    def __init__(self, shape: str, later: bool = True, events: list[dict[str, Any]] | None = None) -> None:
        kind, self.key, shares, bills, after = SHAPES[shape]
        self.kind, self.even = kind, shares[0] == shares[1]
        self.events, self.clock = list(events or []), datetime(2026, 12, 1, tzinfo=UTC)
        self.store, self.moves = FakeStore(), {}
        for index, bill in enumerate([*bills, *(after if later else [])]):
            if kind == "mobile":
                name, fuel, gallons = bill
                record = _record("d", "kc", gallons, "Medium- and Heavy-Duty Vehicles", 2018, gallons * 10, "mi")
                self.store.add_document(name, "CT-S1-MOBFUEL", [{**record, "fuel_type": (fuel, None)}])
                if name == "D":
                    self.moves[name] = {"placements": [{"from": MOVED_DIESEL, "to": GASOLINE_LINE}]}
            else:
                self.store.add_document(f"B{index}", "CT-S1-FUELQTY", [_bill(*bill)])
        if kind == "mobile":
            self.engagement = world._engagement({"facilities": world.FACILITIES}, None)
            return
        settings: dict[str, Any] = {"facilities": [
            {**KC, "sharePct": shares[0], "jointVenturePct": shares[0]},
            {**STL, "sharePct": shares[1], "jointVenturePct": shares[1]}]}
        planned = "stationary__distillate_fuel_oil_no_2" if kind == "oil" else "stationary__natural_gas"
        settings[line_plan.SETTINGS_KEY] = _plan(**{planned: [_entry()]})
        self.engagement = world._engagement(settings, "Equity Share")
        if kind != "gas":
            self.engagement["methodology_ef_sources"] = ef_accepted(s1=(CFR,))

    def run(self, **kwargs: Any) -> dict[str, Any]:
        return EngagementRecalculationService(self.store, self.store, self.store).recalculate(
            self.engagement, _own, self.moves, line_decisions=self.events, with_traces=True, **kwargs)

    def shown(self) -> dict[str, Any]:
        """The figures, what is said of each decision, and every part's emissions."""

        response = self.run()
        line = next(ln for ln in response["calculation_lines"] if ln["key"] == self.key)
        said = line.get("decisions") or {}
        results = line.get("results") or {}
        category = response["categories"][f"{'mobile' if self.kind == 'mobile' else 'stationary'}_combustion"] or {}
        inputs = (line.get("trace") or {}).get("inputs") or {}
        return {
            "share": ((inputs.get("share") or {}).get("recomputed") or {}).get("value"),
            "company": sorted({f"{_name(i)}={item['company'].get('value')}" for i, item in inputs.items()
                               if (item.get("company") or {}).get("value") is not None}),
            "unbuilt": any(e.get("reason") == "line_not_traceable" for e in said.get("not_applied", [])),
            "figures": {"scope1": response["rollup"]["nodes"]["scope1_total"]["co2e_t"],
                        "line": results.get("total_co2e_t"), "sum": results.get("sum_co2e_t"),
                        **{f"mass.{g}": (results.get("mass_t") or {}).get(g) for g in ("CO2", "CH4", "N2O")},
                        **{f"category.{g}": (category.get("total_mass_t") or {}).get(g) for g in ("CO2", "CH4", "N2O")}},
            "said": sorted({f"{kind} {e['target']} {_name(e['id'])} {e.get('side') or ''}"
                            for kind in ("applied", "not_applied") for e in said.get(kind, [])}),
            "boxes": {b["id"]: b["recomputed"]["result"]["value"]
                      for s in (line.get("trace") or {}).get("steps", []) for b in s["blocks"]
                      if b["id"].startswith("emissions.") and b.get("recomputed")},
        }

    def trace(self) -> dict[str, Any]:
        line = next(ln for ln in self.run()["calculation_lines"] if ln["key"] == self.key)
        return line.get("trace") or {}

    def decide(self, move: dict[str, Any], action: str = "edit") -> bool:
        """The decision, made as a decision POST makes it. False when it is refused (nothing is saved)."""

        target, target_id, side = move["target"], move["id"], move.get("side")
        stream = rules.stream_of(target, target_id, side)
        stored = next((e for e in self.events if e["stream"] == stream), None)
        self.clock += timedelta(minutes=1)
        inputs = {"reason": "checked", "value": move.get("value"), "unit": move.get("unit"),
                  "option_id": move.get("value")}
        if target == rules.CHOICE and action == "edit":
            action = "choose"
        make = _mover(target=target, target_id=target_id, side=side, action=action, inputs=inputs,
                      record=stored["record"] if stored else rules.new_record(stream),
                      actor=Actor("u1", "Rev Iewer", "rev@example.com"), now=self.clock, switched=False)
        proposal = rules.Proposal(self.key, stream, make, stored=stored["record"] if stored else None)
        others = [e for e in self.events if e is not stored]
        try:
            EngagementRecalculationService(self.store, self.store, self.store).recalculate(
                self.engagement, _own, self.moves, line_decisions=others, proposal=proposal)
        except Exception:  # noqa: BLE001 - a refused move
            return False
        if proposal.error is not None or proposal.record is None:
            return False
        self.events = [*others, {"line_key": self.key, "stream": stream, "target": target, "target_id": target_id,
                                 "side": side, "seq": (stored["seq"] if stored else 0) + 1, "record": proposal.record}]
        return True


def _name(target_id: str) -> str:
    """The input's id without the part it names."""

    head, slash, row = target_id.partition("/")
    return head.split("#")[0] + slash + row


def moves(trace: dict[str, Any], same: bool = False) -> list[dict[str, Any]]:
    """Every change a reviewer can make on the line: each open input, one record of it, its operator and each equation.
    ``same``: each input entered at the value it has, so that nothing has a reason to move."""

    found: list[dict[str, Any]] = []
    for input_id, item in (trace.get("inputs") or {}).items():
        name = input_id.split("#")[0]
        side = item.get("recomputed") or {}
        value, unit = side.get("value"), side.get("unit") or (item.get("company") or {}).get("unit")
        if name == "grid_region" or not (item.get("decidable") or name == "share"):
            continue
        if same:
            if isinstance(value, (int, float)):
                found.append({"target": "input", "id": input_id, "side": "recomputed", "value": value, "unit": unit})
            continue
        if name == "hhv":
            per = "scf" if input_id.endswith("scf") or (unit or "").endswith("scf") else "gal"
            value, unit = (value * 1.1 if value else HEAT[per][0]), unit or HEAT[per][1]
        elif name == "share":
            value = 36.0
        elif name.startswith("gwp."):
            value = 31.0
        elif isinstance(value, (int, float)):
            value = value * 1.1
        else:
            continue
        found.append({"target": "input", "id": input_id, "side": "recomputed", "value": value, "unit": unit})
        rows = [r for r in item.get("rows") or [] if isinstance((r.get("recomputed") or {}).get("value"), (int, float))]
        if name == "activity.total" and rows:
            row = rows[0]
            found.append({"target": "input", "id": f"{input_id}/{row['id']}", "side": "recomputed",
                          "value": row["recomputed"]["value"] * 1.2, "unit": row["recomputed"].get("unit") or unit})
            if "operator" in row:
                found.append({"target": "input", "id": f"{input_id}/{rows[-1]['id']}", "side": "operator",
                              "value": "−"})
    for input_id, item in (trace.get("inputs") or {}).items():
        if not same and input_id in ("activity.total", "ef.CO2"):
            unit = (item.get("company") or {}).get("unit") or (item.get("recomputed") or {}).get("unit")
            found.append({"target": "input", "id": input_id, "side": "company", "value": 123.5, "unit": unit})
    for choice in trace.get("choices") or []:
        if same or not choice["id"].startswith("equation:"):
            continue
        open_to = [o["id"] for o in choice.get("options") or [] if o.get("available")]
        other = next((o for o in open_to if o != choice.get("chosen")), open_to[0] if open_to else None)
        if other is not None:
            found.append({"target": "choice", "id": choice["id"], "side": None, "value": other})
    return found


def refusals(trace: dict[str, Any]) -> list[dict[str, Any]]:
    """Every rejection of an open input or choice, and every choice picked as it stands."""

    found = [{"target": "input", "id": i, "side": "recomputed", "value": None, "action": "reject"}
             for i, item in (trace.get("inputs") or {}).items()
             if i != "grid_region" and (item.get("decidable") or i == "share")]
    for choice in trace.get("choices") or []:
        picked = choice.get("chosen") or next((o["id"] for o in choice.get("options") or [] if o.get("available")), None)
        common = {"target": "choice", "id": choice["id"], "side": None, "value": picked}
        found.append({**common, "action": "reject"})
        if picked is not None and not choice["id"].startswith("equation:"):
            found.append(common)
    return found


def _again(found: list[dict[str, Any]], step: dict[str, Any]) -> dict[str, Any]:
    """The same move on the line as it is now: under its own id, else the first of its name."""

    same = [m for m in found if m["side"] == step["side"] and m.get("action") == step.get("action")]
    return next((m for m in same if m["id"] == step["id"]),
                next((m for m in same if m["id"].split("#")[0] == step["id"].split("#")[0]), step))


def _write(path: str) -> None:
    cases = []
    for shape in SHAPES:
        start = Line(shape, later=False).trace()
        first = [*moves(start), *refusals(start)]
        orders: list[tuple[dict[str, Any], ...]] = [(m,) for m in first]
        for heat in (m for m in moves(start) if m["id"].split("#")[0] == "hhv"):
            after = Line(shape, later=False)
            after.decide(heat)
            now = after.trace()
            orders += [(heat, m) for m in [*moves(now), *refusals(now)] if m["id"].split("#")[0] != "hhv"]
            orders += [(m, heat) for m in first if m["id"].split("#")[0] != "hhv"]
        seen = set()
        for steps in orders:
            line = Line(shape, later=False)
            for step in steps:
                now = line.trace()
                line.decide(_again([*moves(now), *refusals(now)], step), step.get("action", "edit"))
            key = json.dumps([(e["stream"], e["record"]["decision"].get("status"),
                               e["record"]["decision"].get("value")) for e in line.events])
            if not line.events or key in seen:
                continue
            seen.add(key)
            saved = Line(shape, events=line.events)
            taken_back = []
            for event in line.events:
                undone = Line(shape, events=line.events)
                undone.clock += timedelta(days=1)
                if undone.decide({"target": event["target"], "id": event["target_id"], "side": event["side"]},
                                 "revert"):
                    taken_back.append({"stream": event["stream"], "shown": _kept(undone.shown())})
            cases.append({"shape": shape, "events": line.events, "shown": _kept(saved.shown()),
                          "taken_back": taken_back})
    Path(path).write_text(json.dumps(cases, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")


def _kept(shown: dict[str, Any]) -> dict[str, Any]:
    return {key: shown[key] for key in ("figures", "said", "share", "company", "unbuilt")}


@lru_cache
def _cases() -> list[dict[str, Any]]:
    return json.loads(FIXTURE.read_text(encoding="utf-8")) if FIXTURE.exists() else []


def _same(shown: dict[str, Any], before: dict[str, Any], what: str) -> None:
    assert shown["figures"] == pytest.approx(before["figures"], rel=1e-9, abs=1e-9), what
    # a working that could not be built then says so of its decisions; built now, only its figures are compared
    assert before.get("unbuilt") or shown["said"] == before["said"], what
    assert set(before["company"]) <= set(shown["company"]), what  # nothing the company's side showed is gone
    assert shown["share"] == pytest.approx(before["share"], rel=1e-9) or before["share"] is None, what


def _others(said: list[str], move: dict[str, Any]) -> list[str]:
    name = _name(move["id"])
    changed = f" {name} {move.get('side') or ''}"
    return [s for s in said if not s.endswith(changed)
            # a typed total wins over its records, as it did
            and not (name == "activity.total" and " input activity.total/" in s)]


def test_write_the_decisions() -> None:
    path = os.environ.get("WRITE_DECISIONS")
    if not path:
        pytest.skip("only run to write the fixture, inside the code that saved the decisions")
    _write(path)


# every case runs, in tests small enough for the shards to share them
CHUNK = 10


def _chunks() -> list[Any]:
    held = {shape: sum(c["shape"] == shape for c in _cases()) for shape in SHAPES}
    return [pytest.param(shape, start, id=f"{shape}-{start // CHUNK}")
            for shape, count in held.items() for start in range(0, max(count, 1), CHUNK)]


@pytest.mark.parametrize("shape, start", _chunks())
def test_saved_decisions_hold_before_and_after_any_change(shape: str, start: int) -> None:
    cases = [c for c in _cases() if c["shape"] == shape][start:start + CHUNK]
    assert cases
    wrong: list[str] = []

    def check(shown: dict[str, Any], expected: dict[str, Any], what: str) -> None:
        try:
            _same(shown, expected, what)
        except AssertionError:
            moved = {k: (expected["figures"][k], v) for k, v in shown["figures"].items()
                     if v != pytest.approx(expected["figures"][k], rel=1e-9, abs=1e-9)}
            wrong.append(f"{what}: {moved} {sorted(set(shown['said']) ^ set(expected['said']))} "
                         f"share {expected['share']} {shown['share']} lost {set(expected['company']) - set(shown['company'])}")

    for index, case in enumerate(cases):
        name = " then ".join(f"{e['stream']}={e['record']['decision'].get('value')}" for e in case["events"])
        line = Line(shape, events=case["events"])
        line.clock += timedelta(days=1)
        before = line.shown()
        check(before, case["shown"], f"[{name}] on deploy")
        for back in case["taken_back"]:
            undone = Line(shape, events=case["events"])
            undone.clock += timedelta(days=1)
            event = next(e for e in case["events"] if e["stream"] == back["stream"])
            trace_ids = undone.trace().get("inputs") or {}
            target_id = event["target_id"]
            if target_id not in trace_ids and event["target"] == "input":  # a part's inputs are under its own names
                head = target_id.split("/")[0]
                tagged = [i for i in trace_ids if i.split("#")[0] == head]
                suffix = tagged[0] if tagged else head
                target_id = suffix + target_id[len(head):]
            if undone.decide({"target": event["target"], "id": target_id, "side": event["side"]}, "revert"):
                check(undone.shown(), back["shown"], f"[{name}] with {event['stream']} taken back")
        trace = line.trace()
        saved = list(line.events)
        every = [(s, m) for s in (True, False) for m in moves(trace, s) if line.even or not (
            # where the facilities' shares differ, typing the share or the total the line shows is a change of it
            s and _name(m["id"]) in ("share", "activity.total"))]
        if not os.environ.get("EVERY_MOVE"):  # every tenth change, from a different one for each case
            every = every[(start + index) % 10::10]
        for same, move in every:
            line.events = saved
            stream = rules.stream_of(move["target"], move["id"], move.get("side"))
            if any(e["stream"] == stream for e in saved) or not line.decide(move):
                continue
            after, what = line.shown(), f"[{name}] after {move['id']} {move.get('side') or ''}={move['value']}"
            if same:
                check({**after, "said": _others(after["said"], move)},
                      {**before, "said": _others(before["said"], move)}, f"{what} (as it was)")
            else:
                # a − on a part's record can leave the line uncounted either way: what is said then follows the
                # working, as staging's did; only that nothing drops out of it is asked
                said = (_others(after["said"], move), _others(before["said"], move))
                if move.get("side") == "operator" and before["figures"]["line"] is None:
                    said = tuple(sorted(s.split(" ", 1)[1] for s in held) for held in said)
                if said[0] != said[1] and not before.get("unbuilt"):
                    wrong.append(f"{what}: {sorted(set(_others(after['said'], move)) ^ set(_others(before['said'], move)))}")
                tag = move["id"].split("/")[0].partition("#")[2]
                if tag:  # the other part's emissions stay
                    kept = {k: v for k, v in before["boxes"].items() if "#" in k and not k.endswith(tag)}
                    if {k: after["boxes"].get(k) for k in kept} != pytest.approx(kept, rel=1e-9):
                        wrong.append(f"{what}: the other part's emissions moved")
            if line.decide(move, "revert"):
                check(line.shown(), before, f"{what}, taken back")
    assert not wrong, f"{len(wrong)} of {len(cases)} cases:\n" + "\n".join(wrong[:25])


def _stored(stream: str, value: float, unit: str, at: str, was: float | None, source: str | None) -> dict[str, Any]:
    """A distillate change as staging stored it, its part in the basis."""

    target, target_id, side = stream.split("|")
    basis = {"value": was, "unit": unit, "source": source, "grid_region": None, "part": [OIL, "gal"]}
    by = {"name": "Rev Iewer", "login": "rev@example.com"}
    decision = {"status": "edited", "value": value, "kind": "reviewer_entered", "unit": unit, "reason": "checked",
                "basis": json.dumps(basis), "by": by, "at": at}
    return {"line_key": DIESEL_LINE, "stream": stream, "target": target, "target_id": target_id, "side": side, "seq": 1,
            "record": {"field_id": stream, "suggestion": None, "decision": decision, "history": []}}


def test_an_old_change_stays_on_its_part_when_both_fuels_need_a_heat_content() -> None:
    """Distillate's heat content and CH4 factor, saved by staging; Kerosene in gallons is moved onto the line and gets
    its own heat content. Each fuel is worked with its own, before and after Distillate's is entered again."""

    line = Line("oil, one part", events=[
        _stored("input|hhv|recomputed", 0.14, "MMBtu/gal", "2026-11-01T00:01:00.000Z", None, None),
        _stored("input|ef.CH4|recomputed", 2.7, "g/MMBtu", "2026-11-01T00:02:00.000Z", 3.0,
                "EPA 40 CFR Part 98 Subpart C (eCFR as of 2026-11-25), Table C-2, row 3")])
    line.store = FakeStore()
    for name, fuel in (("G", OIL), ("K", "Kerosene")):
        line.store.add_document(name, "CT-S1-FUELQTY", [_bill(1000, "gal", fuel, STL)])
    line.moves = {"K": {"placements": [{"from": "s1:stationary:kerosene:company", "to": line.key}]}}
    expected = pytest.approx((1000 * 0.14 * 2.7 + 1000 * 0.135 * 3.0) / 1e6)
    for part, value in (("kerosene", 0.135), ("distillate", 0.14)):
        input_id = next(i for i in line.trace()["inputs"] if i.startswith("hhv#") and part in i)
        assert line.decide({"target": "input", "id": input_id, "side": "recomputed", "value": value,
                            "unit": "MMBtu/gal"})
        shown = line.shown()
        assert shown["figures"]["mass.CH4"] == expected
        assert not [s for s in shown["said"] if s.startswith("not_applied")]


def test_a_choice_whose_parts_bills_leave_the_working_is_still_said() -> None:
    """The MMBtu record taken off leaves the line uncounted and the scf calculation gone from it: the equation chosen
    for that calculation is said to be not applied, not dropped."""

    case = next(c for c in _cases() if c["shape"] == "gas by Subpart C, shares 40 and 100" and len(c["events"]) == 1
                and c["events"][0]["stream"] == "choice|equation:CO2#natural-gas.scf|"
                and c["events"][0]["record"]["decision"]["status"] == "edited")
    line = Line("gas by Subpart C, shares 40 and 100", events=case["events"])
    line.clock += timedelta(days=1)
    assert line.decide(next(m for m in moves(line.trace()) if m.get("side") == "operator"))
    assert "not_applied choice equation:CO2 " in line.shown()["said"]
