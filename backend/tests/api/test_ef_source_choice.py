"""BE-11e through the app: a line's emission factor source is chosen with one POST (``choices/ef_source``), stored as an
add-only decision with its audit event, moves the line, its category and the scope totals, and is switched back with
another. The engine runs for real on a fake store (as ``test_calculation_line_review``)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services import ef_source
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401 - the fixtures
from backend.tests.api.test_recalculation import ENGAGEMENT, wired  # noqa: F401 - the fixture
from backend.tests.services.test_engagement_recalculation_service import FakeStore

HUB25, HUB24, CFR = "epa_ghg_hub_2025", "epa_ghg_hub_2024", "epa_40cfr98_subpart_c"
PLANT = {"facility_name": ("Facility A", None), "service_period_start": ("2025-01-01", None),
         "service_period_end": ("2025-12-31", None)}
LINES = "/v1/engagements/ENG-1/recalculation"


def add_fuel(store: FakeStore, fuel: str, quantity: float, unit: str, document: str) -> None:
    store.add_document(document, "CT-S1-FUELQTY", [{**PLANT, "fuel_type": (fuel, None), "activity_quantity": (quantity, unit),
                                                   "activity_unit": (unit, None)}], org_id=str(ORG_A))


def stationary(client: TestClient, fuel: str) -> dict[str, Any]:
    lines = client.get(LINES).json()["calculation_lines"]
    return next(ln for ln in lines if ":stationary:" in ln["key"] and fuel in ln["key"])


def totals(client: TestClient) -> dict[str, Any]:
    body = client.get(LINES).json()
    return {part: body[part] for part in ("categories", "scope_totals", "comparisons", "rollup")}


def test_choose_a_source_for_a_line_then_switch_back_restores_every_total(act_as, rows: Rows,  # noqa: ANN001, F811
                                                                         wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "Petroleum Coke (Solid)", 1000, "MMBtu", "COKE")
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        original = totals(client)
        line = stationary(client, "petroleum-coke")
        key = line["key"]
        trace = client.get(f"{LINES}/lines/{key}/trace").json()["trace"]
        pick = next(c for c in trace["choices"] if c["id"] == "ef_source")
        assert pick["chosen"] == HUB25 and pick["chosen_by"] == "default" and "depends_on" not in pick  # unconfirmed
        assert [o["id"] for o in pick["options"]] == [HUB25, HUB24, CFR] and all(o["available"] for o in pick["options"])
        before_ch4 = line["results"]["mass_t"]["CH4"]
        assert before_ch4 == pytest.approx(0.032, rel=1e-12)

        # a different source than the default needs a reason; one request switches every gas
        no_reason = client.post(f"{BASE}/{key}/choices/ef_source", json={"action": "choose", "option_id": CFR})
        assert no_reason.status_code == 422 and "reason" in no_reason.json()["detail"], no_reason.text
        chosen = client.post(f"{BASE}/{key}/choices/ef_source",
                             json={"action": "choose", "option_id": CFR, "reason": "The company reports on 40 CFR 98"})
        assert chosen.status_code == 200, chosen.text
        assert chosen.json()["decision"]["value"] == CFR and chosen.json()["decision"]["status"] == "edited"
        moved = stationary(client, "petroleum-coke")
        assert moved["results"]["mass_t"]["CH4"] == pytest.approx(0.003, rel=1e-12)
        assert moved["results"]["mass_t"]["N2O"] == pytest.approx(0.0006, rel=1e-12)
        assert moved["ef_source"] == {"id": CFR, "scope_default": HUB25, "chosen_by": "reviewer"}
        now = totals(client)
        drop = (0.032 - 0.003) * 28 + (0.0042 - 0.0006) * 265
        assert now["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(
            original["categories"]["stationary_combustion"]["total_co2e"] - drop, rel=1e-12)
        assert now["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(
            original["scope_totals"]["scope1"]["total_co2e"] - drop, rel=1e-12)
        gas = stationary(client, "natural-gas")  # another line of the scope is untouched
        assert gas["ef_source"]["id"] == HUB25
        shown = client.get(f"{LINES}/lines/{key}/trace").json()
        assert shown["trace"]["choices"][-1]["decision"]["value"] == CFR  # the decision shows on the choice
        assert shown["decisions"]["applied"][0]["id"] == "ef_source"

        # and back: the same request with the scope's source (no reason is needed to return to the default)
        back = client.post(f"{BASE}/{key}/choices/ef_source", json={"action": "choose", "option_id": HUB25})
        assert back.status_code == 200, back.text
        assert totals(client) == original  # every total as it was, bit for bit
        assert stationary(client, "petroleum-coke")["ef_source"]["chosen_by"] == "default"
        # revert through the decision's own history works as well
        assert client.post(f"{BASE}/{key}/choices/ef_source", json={"action": "revert"}).status_code == 200
    assert [a["metadata"]["action"] for a in rows.audit] == ["choose", "choose", "revert"]
    assert all(a["event_type"] == "calc_line_decision" and a["metadata"]["id"] == "ef_source" for a in rows.audit)
    assert "40 CFR" not in repr(rows.audit)  # never a reason or a value
    assert [e["seq"] for e in rows.events] == [1, 2, 3]  # add-only: three rows for the one stream


def test_a_source_with_no_factor_for_the_line_is_refused_up_front_and_writes_nothing(act_as, rows: Rows,  # noqa: ANN001, F811
                                                                                    wired: FakeStore) -> None:  # noqa: F811
    add_fuel(wired, "Distillate Fuel Oil No. 2", 1000, "gallon", "OIL")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = stationary(client, "distillate")["key"]
        trace = client.get(f"{LINES}/lines/{key}/trace").json()["trace"]
        options = {o["id"]: o for c in trace["choices"] if c["id"] == "ef_source" for o in c["options"]}
        assert options[HUB25]["available"] and not options[CFR]["available"]
        refused = client.post(f"{BASE}/{key}/choices/ef_source",
                              json={"action": "choose", "option_id": CFR, "reason": "company database"})
        assert refused.status_code == 409 and "no per-gallon factor" in refused.json()["detail"], refused.text
        unknown = client.post(f"{BASE}/{key}/choices/ef_source", json={"action": "choose", "option_id": "ipcc_2006",
                                                                          "reason": "x"})
        assert unknown.status_code == 422
    assert rows.events == [] and rows.audit == []


def test_a_scope_on_subpart_c_asks_for_a_choice_on_a_gallon_line_and_the_pick_resolves_it(  # noqa: ANN001
        act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    async def methodology(db: Any, engagement_id: Any) -> dict[str, Any]:  # noqa: ANN401
        return {"s1": {"source_id": CFR, "origin": "methodology", "flag": None}, "s2": ef_source.default_scope("s2")}

    monkeypatch.setattr(ef_source, "load_choice", methodology)
    add_fuel(wired, "Distillate Fuel Oil No. 2", 1000, "gallon", "OIL")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        body = client.get(LINES).json()
        asked = [n for n in body["needs_input"] if n["kind"] == "ef_source_choice"]
        assert len(asked) == 1 and asked[0]["reason"] == "no_factor_in_source" and asked[0]["options"] == [HUB25, HUB24]
        key = asked[0]["line_keys"][0]
        assert body["categories"]["stationary_combustion"] is None  # nothing counted from another source
        picked = client.post(f"{BASE}/{key}/choices/ef_source",
                             json={"action": "choose", "option_id": HUB25, "reason": "gallon-based bills"})
        assert picked.status_code == 200, picked.text
        after = client.get(LINES).json()
        assert not [n for n in after["needs_input"] if n["kind"] == "ef_source_choice"]
        assert after["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(
            10.21 + 0.00041 * 28 + 0.00008 * 265, rel=1e-12)  # 1,000 gal, Hub 2025 Table 1 per-gallon factors


def test_a_locked_stationary_category_takes_no_source_decision(act_as, rows: Rows, wired: FakeStore,  # noqa: ANN001, F811
                                                              monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    add_fuel(wired, "natural_gas", 1000, "MMBtu", "GAS")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = stationary(client, "natural-gas")["key"]
        monkeypatch.setitem(ENGAGEMENT, "settings", {**ENGAGEMENT["settings"], "enabledCategories": ["mobile"]})
        refused = client.post(f"{BASE}/{key}/choices/ef_source",
                              json={"action": "choose", "option_id": CFR, "reason": "x"})
        assert refused.status_code == 409 and "category_locked" in refused.text, refused.text
        assert client.get(LINES).json()["categories"]["stationary_combustion"] is None
    assert rows.events == [] and rows.audit == []


def test_switching_back_follows_the_scope_so_a_later_methodology_change_moves_the_line(  # noqa: ANN001
        act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    add_fuel(wired, "Petroleum Coke (Solid)", 1000, "MMBtu", "COKE")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = stationary(client, "petroleum-coke")["key"]
        assert client.post(f"{BASE}/{key}/choices/ef_source", json={
            "action": "choose", "option_id": CFR, "reason": "company reports on 40 CFR 98"}).status_code == 200
        back = client.post(f"{BASE}/{key}/choices/ef_source", json={"action": "choose", "option_id": HUB25})
        assert back.status_code == 200 and back.json()["decision"]["value"] == "follow_scope", back.text

        async def methodology(db: Any, engagement_id: Any) -> dict[str, Any]:  # noqa: ANN401
            return {"s1": {"source_id": CFR, "origin": "methodology", "flag": None}, "s2": ef_source.default_scope("s2")}

        monkeypatch.setattr(ef_source, "load_choice", methodology)  # Methodology moves the scope to Subpart C
        line = stationary(client, "petroleum-coke")
        assert line["ef_source"] == {"id": CFR, "scope_default": CFR, "chosen_by": "default"}  # the line followed
        assert line["results"]["mass_t"]["CH4"] == pytest.approx(0.003, rel=1e-12)
        # a pick of the scope's own source needs no reason and is stored as following, never as a pin
        again = client.post(f"{BASE}/{key}/choices/ef_source", json={"action": "choose", "option_id": CFR})
        assert again.status_code == 200 and again.json()["decision"]["value"] == "follow_scope"
    assert [a["metadata"]["action"] for a in rows.audit] == ["choose", "choose", "choose"]  # each with its audit event
