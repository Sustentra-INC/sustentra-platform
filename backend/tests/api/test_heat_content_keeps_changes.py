"""PRO-132: a change already saved on the calculated part of a mixed line keeps counting, on that part and unchanged, when
the heat content (HHV) of the other part is saved, and the revert of the heat content brings the line back as it was
(sheet, "Supporting Documents(B3)" row 24: changes the user made are not overridden).

Hand-worked (Subpart C, GWP AR5): 500 MMBtu = 300 + 200, at 73.96 kg CO2, 3 g CH4, 0.6 g N2O; 1,000 gal x 0.138 = 10.240014 t.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any
from urllib.parse import quote, unquote

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services import ef_source
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401 - the fixtures
from backend.tests.api.test_ef_source_choice import CFR, LINES, add_fuel, stationary
from backend.tests.api.test_heat_content_box import ENERGY, OIL, ONE, _enter, _id, _served, subpart_c  # noqa: F401
from backend.tests.api.test_recalculation import wired  # noqa: F401 - the fixture
from backend.tests.methodology_gate_support import ef_accepted
from backend.tests.services.calc_trace.test_calc_trace_decisions import event, line_of
from backend.tests.services.test_calculation_lines import KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own

DIESEL = "s1:stationary:distillate-fuel-oil-no-2:fac-kc01"
FIRST = "#distillate-fuel-oil-no-2.MMBtu"
CO2, CH4, N2O = 73.96e-3, 3e-6 * 28, 0.6e-6 * 265  # t CO2e per MMBtu
RATE = CO2 + CH4 + N2O
MIXED = "this line mixes fuels or units"
# what a reviewer can change on the calculated part today: (input, side, value, unit, the part's CO2e, before the share)
CHANGES: dict[str, tuple[str, str, Any, str | None, float]] = {
    "ef": ("ef.CO2", "recomputed", 75.0, "kg/MMBtu", 500 * (0.075 + CH4 + N2O)),
    "gwp": ("gwp.CH4", "recomputed", 30.0, "t CO2e/t", 500 * (CO2 + 3e-6 * 30 + N2O)),
    "total": ("activity.total", "recomputed", 600.0, "MMBtu", 600 * RATE),
    "record": ("activity.total/<row>", "recomputed", 350.0, "MMBtu", 550 * RATE),
    "operator": ("activity.total/<row>", "operator", "−", None, 100 * RATE),
    "conversion": ("unit_conversion", "recomputed", 1.02, "MMBtu/MMBtu", 510 * RATE),
    "share": ("share", "recomputed", 50.0, "%", 500 * RATE),
}


def _gallons(name: str, value: float = 0.138) -> float:
    """The gallons' CO2e beside a change: a GWP is the whole line's (PRO-128), every other input one part's."""

    return ONE * value / 0.138 + (1000 * value * 3e-6 * 2 if name == "gwp" else 0.0)


def _mixed(store: FakeStore) -> None:
    add_fuel(store, OIL, 1000, "gallon", "OIL")
    add_fuel(store, OIL, 300, "MMBtu", "OIL-E1")
    add_fuel(store, OIL, 200, "MMBtu", "OIL-E2")


def _change(client: TestClient, key: str, name: str) -> Any:
    input_id, side, value, unit, _ = CHANGES[name]
    trace = client.get(f"{LINES}/lines/{key}/trace").json()["trace"]
    bill = "OIL-E2" if side == "operator" else "OIL-E1"
    total = unquote(_id(client, key, "activity.total", ".MMBtu"))
    row = next(r["id"] for r in trace["inputs"][total]["rows"] if bill in r["id"])
    named = input_id if input_id == "share" or input_id.startswith("gwp.") else \
        unquote(_id(client, key, input_id.split("/")[0], ".MMBtu")) + input_id[len(input_id.split("/")[0]):]
    return client.post(f"{BASE}/{key}/inputs/{quote(named.replace('<row>', row))}/{side}", json={
        "action": "edit", "value": value, "reason": "checked with the plant", **({"unit": unit} if unit else {})})


def _undo(client: TestClient, key: str) -> None:
    named = _id(client, key, "hhv", ".gal")
    assert client.post(f"{BASE}/{key}/inputs/{named}/recomputed", json={"action": "revert"}).status_code == 200


def _op(op: dict[str, Any] | None) -> Any:
    return None if op is None else ([(t["op"], t["operand"]["column"], t["operand"]["value"], t["operand"]["unit"])
                                     for t in op["terms"]], op["result"]["value"], op["result"]["unit"])


def _part(line: dict[str, Any], shown: dict[str, Any]) -> dict[str, Any]:
    """Every figure of the calculated part: its boxes, inputs, records and Step 3 rows, and what is said of the changes."""

    trace = shown["trace"]
    tagged = any(FIRST in b["id"] for s in trace["steps"] for b in s["blocks"])
    boxes = {b["id"].removesuffix(FIRST): _op(b["recomputed"]) for s in trace["steps"] for b in s["blocks"]
             if (b["id"].endswith(FIRST) or b["id"] == "conversion" if tagged else "#" not in b["id"])
             and not b["id"].startswith("results.")}
    inputs = {i.removesuffix(FIRST): ((item["recomputed"] or {}).get("value"), (item["recomputed"] or {}).get("status"),
                  [(r["id"], r["recomputed"]["value"], r["recomputed"]["status"], r.get("operator"))
                   for r in item.get("rows") or []])
              for i, item in trace["inputs"].items() if i.endswith(FIRST) or "#" not in i and i != "hhv"}
    return {"boxes": boxes, "inputs": inputs, "rows": line["step3"]["gases"][:3],
            "step1": line["step1"]["total"], "step2": {k: v for k, v in line["step2"].items() if k != "runs"},
            "share": line["consolidated_share_pct"],
            "applied": [{**d, "id": d["id"].replace(FIRST, "")} for d in (shown.get("decisions") or {}).get("applied", [])
                        if not d["id"].startswith("hhv")],
            "not_applied": (shown.get("decisions") or {}).get("not_applied", [])}


@pytest.mark.parametrize("names", [*([n] for n in CHANGES), ["ef", "gwp", "record", "conversion", "share"]],
                         ids=lambda n: "+".join(n))
def test_a_saved_change_keeps_counting_when_the_heat_content_is_saved(subpart_c: FakeStore, rows: Rows,  # noqa: F811
                                                                      names: list[str]) -> None:
    _mixed(subpart_c)
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        for name in names:
            assert _change(client, key, name).status_code == 200
        line, shown, _ = _served(client)
        before, waiting = _part(line, shown), copy.deepcopy((line, shown))
        assert len(before["applied"]) == len(names) and before["not_applied"] == []

        for value in (0.138, 0.14):  # entered, then changed
            assert _enter(client, key, value).status_code == 200
            line, shown, scope1 = _served(client)
            assert _part(line, shown) == before
            own = CHANGES[names[0]][4] if len(names) == 1 else 1.02 * 550 * (0.075 + 3e-6 * 30 + N2O)
            share = 0.5 if "share" in names else 1.0
            total = share * (own + _gallons("gwp" if "gwp" in names else names[0], value))
            assert scope1 == pytest.approx(total, rel=1e-12) and line["results"]["total_co2e_t"] == pytest.approx(total, rel=1e-12)
            results = {b["id"]: b["recomputed"]["result"]["value"] for s in shown["trace"]["steps"] for b in s["blocks"]
                       if b["id"].startswith("results.")}
            assert results["results.total"] == pytest.approx(total, rel=1e-12)
            heat = line["step3"]["gases"][3:]
            assert sum(r["co2e_t"] for r in heat) == pytest.approx(
                _gallons("gwp" if "gwp" in names else names[0], value), rel=1e-12)
        _undo(client, key)  # back to the first heat content
        assert _part(*_served(client)[:2]) == before
        _undo(client, key)
        again = _served(client)
        undone = again[1]["trace"]["inputs"][next(i for i in again[1]["trace"]["inputs"] if i.startswith("hhv#"))]["recomputed"].pop("decision")  # who took it back, and when
        assert undone["status"] == "pending"
        assert again[:2] == waiting


@pytest.mark.parametrize("name", list(CHANGES))
def test_in_the_other_order_the_line_ends_the_same(subpart_c: FakeStore, rows: Rows, name: str) -> None:  # noqa: F811
    """The heat content first: the line of two calculated parts takes the change (PRO-128), and ends where the first
    order ends."""

    _mixed(subpart_c)
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200
        assert _served(client)[2] == pytest.approx(ENERGY + ONE, rel=1e-12)
        assert _change(client, key, name).status_code == 200
        share = 0.5 if name == "share" else 1.0
        total = share * (CHANGES[name][4] + _gallons(name))
        line, _, scope1 = _served(client)
        assert scope1 == pytest.approx(total, rel=1e-12)
        assert line["results"]["total_co2e_t"] == pytest.approx(total, rel=1e-12)


def test_a_change_made_on_the_fuel_oil_in_gallons_is_never_used_for_the_other_part(subpart_c: FakeStore,  # noqa: F811
                                                                                   rows: Rows) -> None:  # noqa: F811
    """The line had only the gallons, with their heat content, when the factor was changed. A bill in MMBtu arrives: both
    parts have the same automatic factor, and the change is the gallons' (PRO-128: it stays counted there)."""

    add_fuel(subpart_c, OIL, 1000, "gallon", "OIL")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200 and _change_ef(client, key).status_code == 200
        add_fuel(subpart_c, OIL, 500, "MMBtu", "OIL-E")
        line, shown, _ = _served(client)
        assert _part(line, shown)["boxes"]["emissions.CO2"][1] == pytest.approx(36.98, rel=1e-12)
        assert shown["decisions"]["not_applied"] == []
        assert line["results"]["total_co2e_t"] == pytest.approx(500 * RATE + 138 * (0.075 + CH4 + N2O), rel=1e-12)
        _undo(client, key)  # the gallons wait again; the other part is as it was
        line, shown, _ = _served(client)
        assert line["results"]["total_co2e_t"] is None
        assert _part(line, shown)["boxes"]["emissions.CO2"][1] == pytest.approx(36.98, rel=1e-12)


def _change_ef(client: TestClient, key: str) -> Any:
    return client.post(f"{BASE}/{key}/inputs/{_id(client, key, 'ef.CO2', '.MMBtu')}/recomputed", json={
        "action": "edit", "value": 75.0, "unit": "kg/MMBtu", "reason": "checked with the plant"})


def _as_saved_before(rows: Rows) -> None:  # noqa: F811
    """The stored decisions as they were before this change: their basis does not name the part, and nor does their
    stream."""

    for saved in rows.events:
        saved["stream"] = re.sub(r"#[^|/]+", "", saved["stream"])
        for decision in (saved["record"]["decision"], *(saved["record"].get("value_history") or [])):
            if decision.get("basis"):
                found = json.loads(decision["basis"])
                decision["basis"] = json.dumps({k: v for k, v in found.items() if k not in ("part", "kept", "named", "shares")})


def test_a_change_saved_before_the_deploy_is_kept_when_only_one_part_can_hold_it(subpart_c: FakeStore,  # noqa: F811
                                                                                rows: Rows) -> None:  # noqa: F811
    _mixed(subpart_c)
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _change_ef(client, key).status_code == 200
        _as_saved_before(rows)
        before = _part(*_served(client)[:2])
        assert _enter(client, key, 0.138).status_code == 200
        line, shown, scope1 = _served(client)
        assert _part(line, shown) == before and scope1 == pytest.approx(CHANGES["ef"][4] + ONE, rel=1e-12)


def test_a_change_that_can_be_either_parts_refuses_the_heat_content(subpart_c: FakeStore, rows: Rows) -> None:  # noqa: F811
    """Saved before the deploy while the gallons had a heat content, so it can be theirs: nothing is saved."""

    add_fuel(subpart_c, OIL, 1000, "gallon", "OIL")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200 and _change_ef(client, key).status_code == 200
        _undo(client, key)
        _as_saved_before(rows)
        add_fuel(subpart_c, OIL, 500, "MMBtu", "OIL-E")
        before, saved = _served(client), copy.deepcopy(rows.events)
        refused = _enter(client, key, 0.138)
        assert refused.status_code == 409 and refused.json()["code"] == "mixed_line" and MIXED in refused.json()["detail"]
        assert rows.events == saved and _served(client) == before


def test_a_heat_content_saved_before_the_deploy_moves_nothing(subpart_c: FakeStore, rows: Rows) -> None:  # noqa: F811
    """The gallons' heat content and factor, both saved before; the MMBtu bill came later. The change was not counted on
    the mixed line, and still is not."""

    add_fuel(subpart_c, OIL, 1000, "gallon", "OIL")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200 and _change_ef(client, key).status_code == 200
        _as_saved_before(rows)
        add_fuel(subpart_c, OIL, 500, "MMBtu", "OIL-E")
        assert _served(client)[2] == pytest.approx(ENERGY + ONE, rel=1e-12)
        assert _enter(client, key, 0.14).status_code == 200  # changed now: only the gallons move
        _, shown, scope1 = _served(client)
        assert scope1 == pytest.approx(ENERGY + ONE * 0.14 / 0.138, rel=1e-12)
        assert [n["id"] for n in shown["decisions"]["not_applied"]] == ["ef.CO2"]


def test_two_fuels_with_one_heat_content(subpart_c: FakeStore, rows: Rows) -> None:  # noqa: F811
    """Saved before the deploy it still gives both fuels a figure, as it did; saved now it is one fuel's."""

    both = [(OIL, "gal"), ("Kerosene", "gal")]
    old = {"input|hhv|recomputed": {"decision": {"status": "edited", "value": 0.138, "unit": "MMBtu/gal"}}}
    new = copy.deepcopy(old)
    new["input|hhv|recomputed"]["decision"]["basis"] = json.dumps({"part": list(both[0])})
    assert [ef_source.hhv_is_anothers(r, old) for r in both] == [False, False]
    assert [ef_source.hhv_is_anothers(r, new) for r in both] == [False, True]  # and alone: whatever else is on the line
    assert ef_source.heat_run(CFR, both, new) == both[0] and ef_source.heat_run(CFR, both, old) is None
    # gallons and short tons: the one entered says which part it is for
    assert ef_source.heat_run(CFR, [both[0], ("Bituminous", "short_ton")], old) == both[0]
    assert ef_source.heat_run(CFR, [both[0], ("Bituminous", "short_ton")], None) is None
    # the part it was entered for is gone: the one that needs a heat content now is shown, and waits for its own
    assert ef_source.heat_run(CFR, [both[1], (OIL, "MMBtu")], new) == both[1]


TWO = 20.651148  # 138 MMBtu of each: distillate 10.240014 t + kerosene at 75.20 kg CO2, 3 g CH4, 0.6 g N2O, 10.411134 t


@pytest.mark.parametrize("energy, before", [(False, TWO), (True, TWO + ENERGY)])
def test_two_fuels_on_one_line_keep_the_figure_a_heat_content_saved_before_gave_them(energy: bool, before: float) -> None:
    """A kerosene bill moved to the distillate line, both in gallons, with one heat content saved before the deploy: the
    figures of commit 8c9c8681, before the ticket."""

    store = FakeStore()
    for name, fuel, quantity, unit in (("P", OIL, 1000, "gal"), ("K", "Kerosene", 1000, "gal"),
                                       *([("E", OIL, 500, "MMBtu")] if energy else [])):
        store.add_document(name, "CT-S1-FUELQTY", [{**_gas(quantity, "2025-01-01", "2025-12-31", fuel=fuel),
                                                    "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}])
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL]}, "methodology_ef_sources": ef_accepted(s1=(CFR,))}
    moved = {"K": {"placements": [{"from": "s1:stationary:kerosene:fac-kc01", "to": DIESEL}]}}
    saved = event(DIESEL, "input|hhv|recomputed", "edited", 0.138, "MMBtu/gal")
    response = EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, moved, with_traces=True, line_decisions=[saved])
    assert line_of(response, DIESEL)["results"]["total_co2e_t"] == pytest.approx(before, rel=1e-9)
    assert response["rollup"]["nodes"]["scope1_total"]["co2e_t"] == pytest.approx(before, rel=1e-9)


def test_the_heat_content_of_a_line_with_a_changed_factor_can_be_changed_and_previewed(subpart_c: FakeStore,  # noqa: F811
                                                                                       rows: Rows) -> None:  # noqa: F811
    """One part or two: the category is checked with the new heat content in it, and a preview saves nothing."""

    add_fuel(subpart_c, OIL, 1000, "gallon", "OIL")
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200 and _change_ef(client, key).status_code == 200
        assert _enter(client, key, 0.14).status_code == 200
        assert _served(client)[2] == pytest.approx(140 * (0.075 + CH4 + N2O), rel=1e-12)
        for event_ in rows.events:  # the same line with no change on it, and a second part
            event_["record"]["decision"] = {"status": "pending", "value": None}
        add_fuel(subpart_c, OIL, 500, "MMBtu", "OIL-E")
        assert _change_ef(client, key).status_code == 200
        before, saved = _served(client), len(rows.events)
        shown = client.post(f"{LINES}/lines/{key}/preview", json={"changes": [
            {"target": "input", "id": unquote(_id(client, key, "hhv", ".gal")), "side": "recomputed", "action": "edit", "value": 0.138,
             "unit": "MMBtu/gal", "reason": "supplier's certificate"}]})
        assert shown.status_code == 200, shown.text
        assert shown.json()["after"]["line_total_co2e_t"] == pytest.approx(CHANGES["ef"][4] + ONE, rel=1e-12)
        assert len(rows.events) == saved and _served(client) == before


@pytest.mark.parametrize("name", ["gwp", "share"])
def test_a_heat_content_taken_back_is_entered_again_after_a_whole_line_change(subpart_c: FakeStore,  # noqa: F811
                                                                              rows: Rows, name: str) -> None:  # noqa: F811
    _mixed(subpart_c)
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        assert _enter(client, key, 0.138).status_code == 200 and _change(client, key, name).status_code == 200
        first = _served(client)[2]
        _undo(client, key)
        assert _served(client)[2] is None
        again = _enter(client, key, 0.138)
        assert again.status_code == 200, again.text
        assert _served(client)[2] == pytest.approx(first, rel=1e-12)
