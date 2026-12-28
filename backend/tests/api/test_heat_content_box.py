"""PRO-132 through the app: a line (or one part of it) whose emission factor source has per-MMBtu factors only shows its
Eq. 2 boxes in Step 3, and the heat content (HHV) is entered, changed and taken back there.

Hand-worked (Subpart C, GWP AR5 28 / 265). Distillate No. 2: 73.96 kg CO2, 3 g CH4, 0.6 g N2O per MMBtu;
1,000 gal x 0.138 = 138 MMBtu: 10.20648 + 0.000414 x 28 + 0.0000828 x 265 = 10.240014 t. 500 MMBtu: 37.1015 t.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services import ef_source
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401 - the fixtures
from backend.tests.api.test_ef_source_choice import CFR, LINES, accepted, add_fuel, stationary
from backend.tests.api.test_recalculation import wired  # noqa: F401 - the fixture
from backend.tests.services.test_engagement_recalculation_service import FakeStore

OIL = "Distillate Fuel Oil No. 2"
ONE, ENERGY = 10.20648 + 0.000414 * 28 + 0.0000828 * 265, 36.98 + 0.0015 * 28 + 0.0003 * 265
TAG = "#distillate-fuel-oil-no-2.gal"
FIXTURE = Path(__file__).parents[3] / "frontend/features/s1/tests/fixtures/heatContentLines.json"


def _served(client: TestClient, fuel: str = "distillate") -> tuple[dict[str, Any], dict[str, Any], float | None]:
    line = stationary(client, fuel)
    scope1 = client.get(LINES).json()["rollup"]["nodes"]["scope1_total"]["co2e_t"]
    return line, client.get(f"{LINES}/lines/{line['key']}/trace").json(), scope1


def _enter(client: TestClient, key: str, value: Any, unit: str = "MMBtu/gal") -> Any:
    return client.post(f"{BASE}/{key}/inputs/hhv/recomputed", json={
        "action": "edit", "value": value, "unit": unit, "reason": "supplier's certificate"})


def _box(trace: dict[str, Any], block_id: str) -> tuple[list[tuple[str, Any]], Any]:
    block = next(b for s in trace["steps"] for b in s["blocks"] if b["id"] == block_id)
    op = block["recomputed"]
    return [(t["operand"]["column"], t["operand"]["value"]) for t in op["terms"]], op["result"]["value"]


def _equation(trace: dict[str, Any], choice_id: str) -> tuple[str, list[bool]]:
    choice = next(c for c in trace["choices"] if c["id"] == choice_id)
    return choice["chosen"], [o["available"] for o in choice["options"]]


@pytest.fixture
def subpart_c(act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> FakeStore:  # noqa: ANN001, F811
    accepted(monkeypatch, CFR)
    act_as("org_member", ORG_A)
    wired.documents, wired.results, wired.reviews = [], {}, {}
    return wired


def test_the_heat_content_is_entered_in_step_3_and_taken_back(subpart_c: FakeStore, rows: Rows) -> None:  # noqa: F811
    add_fuel(subpart_c, OIL, 1000, "gallon", "OIL")
    with TestClient(app) as client:
        line, waiting, scope1 = _served(client)
        trace, key = waiting["trace"], line["key"]
        assert trace["state"] == "blocked" and scope1 is None
        assert _box(trace, "emissions.CO2") == (
            [("activity", 1000.0), ("hhv", None), ("ef", 73.96), ("conversion", 0.001)], None)
        assert _box(trace, "gwp.CH4") == ([("mass", None), ("gwp", 28.0)], None)
        assert _equation(trace, "equation:CO2") == ("eq_2", [False, True, False])
        assert trace["inputs"]["hhv"]["decidable"] and not trace["inputs"]["ef.CO2"]["decidable"]

        for value, unit in ((0.138, "Btu/gal"), (0.138, "MMBtu/scf"), (0, "MMBtu/gal"), (-0.138, "MMBtu/gal"),
                            ("abc", "MMBtu/gal"), (138, "MMBtu/gal")):
            refused = _enter(client, key, value, unit)
            assert refused.status_code in (409, 422) and isinstance(refused.json()["detail"], str), refused.text
        assert rows.events == [] and rows.audit == []

        assert _enter(client, key, 0.138).status_code == 200
        line, shown, scope1 = _served(client)
        assert line["results"]["total_co2e_t"] == pytest.approx(ONE, rel=1e-12) and scope1 == pytest.approx(ONE, rel=1e-12)
        assert shown["decisions"]["not_applied"] == []
        terms, mass = _box(shown["trace"], "emissions.CO2")
        assert terms == [("activity", 1000.0), ("hhv", 0.138), ("ef", 73.96), ("conversion", 0.001)]
        assert mass == pytest.approx(10.20648, rel=1e-12)
        assert _box(shown["trace"], "conversion") == ([("activity", 1000.0), ("factor", 1.0)], 1000.0)
        assert _equation(shown["trace"], "equation:CO2") == ("eq_2", [False, True, False])

        assert client.post(f"{BASE}/{key}/inputs/hhv/recomputed", json={"action": "revert"}).status_code == 200
        line, back, scope1 = _served(client)
        assert scope1 is None and line["results"]["total_co2e_t"] is None
        assert back["trace"]["steps"] == trace["steps"]


def test_on_a_mixed_line_only_the_part_without_a_factor_needs_it(subpart_c: FakeStore, rows: Rows) -> None:  # noqa: F811
    add_fuel(subpart_c, OIL, 1000, "gallon", "OIL")
    add_fuel(subpart_c, OIL, 500, "MMBtu", "OIL-E")
    with TestClient(app) as client:
        line, waiting, scope1 = _served(client)
        trace, key = waiting["trace"], line["key"]
        assert trace["state"] == "partial" and scope1 is None
        assert "enter the fuel's heat content (HHV) on this line" in trace["blocking"][0]["message"]
        assert _box(trace, f"emissions.CO2{TAG}")[0][1] == ("hhv", None)
        energy = _box(trace, "emissions.CO2")
        assert energy[1] == pytest.approx(36.98, rel=1e-12)
        assert _equation(trace, "equation:CO2")[0] == "eq_1" and _equation(trace, f"equation:CO2{TAG}")[0] == "eq_2"
        assert trace["inputs"]["hhv"]["decidable"] and not trace["inputs"]["ef.CO2#2"]["decidable"]

        assert _enter(client, key, 0, "MMBtu/gal").status_code == 422
        assert _enter(client, key, 138).status_code == 409 and rows.events == []
        assert _enter(client, key, 0.138).status_code == 200
        line, shown, scope1 = _served(client)
        assert scope1 == pytest.approx(ENERGY + ONE, rel=1e-12)
        assert [d["id"] for d in shown["decisions"]["applied"]] == ["hhv"] and shown["decisions"]["not_applied"] == []
        assert _box(shown["trace"], "emissions.CO2#distillate-fuel-oil-no-2.MMBtu") == energy
        assert _box(shown["trace"], f"emissions.CO2{TAG}")[0] == [
            ("activity", 1000.0), ("hhv", 0.138), ("ef", 73.96), ("conversion", 0.001)]
        assert shown["trace"]["inputs"]["hhv"]["recomputed"]["value"] == 0.138

        assert _enter(client, key, 0.14).status_code == 200  # and changed
        assert _served(client)[2] == pytest.approx(ENERGY + ONE / 0.138 * 0.14, rel=1e-12)
        for _ in range(2):
            assert client.post(f"{BASE}/{key}/inputs/hhv/recomputed", json={"action": "revert"}).status_code == 200
        _, back, scope1 = _served(client)
        assert scope1 is None and back["trace"]["steps"] == trace["steps"]


def test_a_bill_in_ccf_takes_the_heat_content_per_scf(subpart_c: FakeStore, rows: Rows) -> None:  # noqa: F811
    add_fuel(subpart_c, "natural_gas", 1000, "ccf", "GAS")
    with TestClient(app) as client:
        line, waiting, _ = _served(client, "natural-gas")
        assert _box(waiting["trace"], "emissions.CO2")[0][0] == ("activity", 100000.0)
        entered = _enter(client, line["key"], 0.001026, "MMBtu/scf")
        assert entered.status_code == 200, entered.text
        _, shown, scope1 = _served(client, "natural-gas")
        assert _box(shown["trace"], "conversion") == ([("activity", 1000.0), ("factor", 100.0)], 100000.0)
        assert _box(shown["trace"], "emissions.CO2")[0][:2] == [("activity", 100000.0), ("hhv", 0.001026)]
        assert scope1 == pytest.approx(102.6 * (53.06 + 0.001 * 28 + 0.0001 * 265) / 1000, rel=1e-12)


def test_several_parts_that_need_one_have_no_box_and_say_to_move_the_bills(subpart_c: FakeStore,
                                                                           rows: Rows) -> None:  # noqa: F811
    """A line has one heat content: with gallons and short tons on it, neither part can say whose it is."""

    add_fuel(subpart_c, OIL, 1000, "gallon", "OIL")
    add_fuel(subpart_c, OIL, 5, "short_ton", "OIL-T")
    with TestClient(app) as client:
        line, shown, scope1 = _served(client)
        assert scope1 is None and "hhv" not in shown["trace"]["inputs"] and shown["trace"]["steps"] == []
        assert "to their own calculation line" in shown["trace"]["blocking"][0]["message"]
        assert _enter(client, line["key"], 0.138).status_code in (404, 409, 422) and rows.events == []


def test_one_heat_content_is_never_used_for_two_fuels(subpart_c: FakeStore, rows: Rows) -> None:  # noqa: F811
    """A second fuel in the same unit reaches a line that has a heat content: it is the first fuel's, so the line waits."""

    records = {"input|hhv|recomputed": {"decision": {"status": "edited", "value": 0.138, "unit": "MMBtu/gal"}}}
    both = [(OIL, "gal"), ("Kerosene", "gal")]
    assert ef_source.heat_run(CFR, both[:1], records) == both[0] and ef_source.heat_run(CFR, both, records) is None
    assert ef_source.hhv_is_ambiguous(CFR, both, both[0], records)
    assert not ef_source.hhv_is_ambiguous(CFR, [both[0], (OIL, "MMBtu")], both[0], records)
    # gallons and short tons: the one entered says which part it is for
    assert ef_source.heat_run(CFR, [both[0], ("Bituminous", "short_ton")], records) == both[0]
    assert ef_source.heat_run(CFR, [both[0], ("Bituminous", "short_ton")], None) is None


def test_biomass_co2_has_no_gwp_box_while_it_waits(subpart_c: FakeStore, rows: Rows) -> None:  # noqa: F811
    add_fuel(subpart_c, "Wood and Wood Residuals", 10, "short_ton", "WOOD")
    with TestClient(app) as client:
        key = next(ln["key"] for ln in client.get(LINES).json()["calculation_lines"] if "wood" in ln["key"])
        shown = client.get(f"{LINES}/lines/{key}/trace").json()
        ids = [b["id"] for s in shown["trace"]["steps"] for b in s["blocks"]]
        assert ids == ["emissions.CO2", "emissions.CH4", "emissions.N2O", "gwp.CH4", "gwp.N2O"]


def test_the_panel_fixture_is_what_the_backend_serves(subpart_c: FakeStore, rows: Rows) -> None:  # noqa: F811
    """``heatContentLines.json``, which the page tests draw: a line waiting for its heat content and with one, plain and
    mixed."""

    made: dict[str, Any] = {}
    with TestClient(app) as client:
        add_fuel(subpart_c, OIL, 1000, "gallon", "OIL")
        for name in ("one", "mixed"):
            if name == "mixed":
                add_fuel(subpart_c, OIL, 500, "MMBtu", "OIL-E")
            for state in ("waiting", "entered"):
                if state == "entered":
                    assert _enter(client, stationary(client, "distillate")["key"], 0.138).status_code == 200
                line, shown, _ = _served(client)
                for event in rows.events:
                    event["record"]["decision"]["at"] = "2026-12-27T10:00:00Z"
                line, shown, _ = _served(client)
                made[f"{name}_{state}"] = {"line": line, "trace": shown["trace"], "decisions": shown.get("decisions")}
            client.post(f"{BASE}/{line['key']}/inputs/hhv/recomputed", json={"action": "revert"})
    assert json.loads(FIXTURE.read_text()) == json.loads(json.dumps(made))
