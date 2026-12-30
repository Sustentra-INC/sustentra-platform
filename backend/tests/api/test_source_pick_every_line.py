"""Two accepted sources hold a line: every kind of line offers the choice in its panel, calculates on the pick and asks
again after Revert. Through the app, with the real engine on a fake store (as ``test_ef_source_choice``)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services import ef_source
from backend.app.services import workpaper_export_service as workpaper
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401 - the fixtures
from backend.tests.api.test_recalculation import ENGAGEMENT, wired  # noqa: F401 - the fixture
from backend.tests.methodology_gate_support import ef_accepted
from backend.tests.services.test_engagement_recalculation_service import FakeStore

HUB25, HUB24 = "epa_ghg_hub_2025", "epa_ghg_hub_2024"
LINES = "/v1/engagements/ENG-1/recalculation"
YEAR = {"service_period_start": ("2025-01-01", None), "service_period_end": ("2025-12-31", None)}


def _bill(facility: str, quantity: float, unit: str, **more: str) -> dict[str, Any]:
    return {**YEAR, "facility_name": (facility, None), "activity_quantity": (quantity, unit),
            "activity_unit": (unit, None), **{k: (v, None) for k, v in more.items()}}


GROUP = {"fuel": "Diesel Fuel", "vehicle_type": "Heavy-Duty Trucks", "factor_fuel_type": "Diesel", "on_road": True,
         "model_year": 2020, "distance": 1000.0, "distance_unit": "mi"}
KINDS = {
    "electricity, several facilities": (":electricity:", [
        ("CT-S2-ELEC", _bill("Facility A", 1200, "MWh", energy_type="electricity")),
        ("CT-S2-ELEC", _bill("Facility B", 800, "MWh", energy_type="electricity"))]),
    "electricity, one facility with no grid region": (":electricity:", [
        ("CT-S2-ELEC", _bill("Facility A", 1200, "MWh", energy_type="electricity")),
        ("CT-S2-ELEC", _bill("Nowhere", 800, "MWh", energy_type="electricity"))]),
    "steam": (":steam:", [("CT-S2-THERMAL", _bill("Facility A", 1000, "MMBtu", energy_type="steam"))]),
    "mobile": (":mobile:", [("CT-S1-MOBFUEL", _bill("Facility A", 500, "gal", fuel_type="diesel"))]),
    "stationary": (":stationary:", [("CT-S1-FUELQTY", _bill("Facility A", 1000, "MMBtu", fuel_type="natural_gas"))]),
}


@pytest.mark.parametrize("kind", KINDS)
def test_the_line_offers_the_choice_calculates_on_it_and_asks_again_after_revert(  # noqa: ANN001
        kind: str, act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    async def two_each(db: Any, engagement_id: Any) -> dict[str, Any]:  # noqa: ANN401
        return ef_accepted(s1=(HUB25, HUB24), s2=(HUB25, HUB24))

    monkeypatch.setattr(ef_source, "load_choice", two_each)
    monkeypatch.setitem(ENGAGEMENT["settings"], "recalculation",
                        {"grid_regions": {"Facility A": "NYUP", "Facility B": "RFCE"}, "vehicle_groups": [GROUP]})
    part, documents = KINDS[kind]
    wired.documents = [d for d in wired.documents if d["document_id"] != "BILL-A"]
    for index, (canonical, record) in enumerate(documents):
        wired.add_document(f"DOC-{index}", canonical, [record], org_id=str(ORG_A))
    act_as("org_member", ORG_A)

    def line(client: TestClient) -> dict[str, Any]:
        body = client.get(LINES).json()
        assert any(part in ln["key"] for ln in body["calculation_lines"]), [ln["key"] for ln in body["calculation_lines"]] + body["needs_input"]
        return next(ln for ln in body["calculation_lines"] if part in ln["key"])

    def figure(found: dict[str, Any]) -> Any:
        return (found.get("results") or {}).get("total_co2e_t")

    def waits_for(client: TestClient, key: str) -> list[str]:
        trace = client.get(f"{LINES}/lines/{key}/trace").json()["trace"]
        return [b["message"] for b in trace["blocking"] if b["input_id"].startswith("methodology.")]

    def pick(client: TestClient, key: str) -> dict[str, Any]:
        trace = client.get(f"{LINES}/lines/{key}/trace").json()["trace"]
        return next(c for c in trace["choices"] if c["id"] == "ef_source")

    with TestClient(app) as client:
        key = line(client)["key"]
        assert figure(line(client)) is None
        assert client.get(LINES).json()["methodology_gate"]["awaiting"] == []  # nothing left to accept
        said = waits_for(client, key)  # the panel asks for the choice, not for an accept that was already given
        assert said and all("Choose one on the line." in m and "Awaiting Accept" not in m for m in said), said
        choice = pick(client, key)
        assert choice["label"] == "Emission factor source" and not choice.get("chosen")  # nothing pre-chosen
        assert [o["id"] for o in choice["options"] if o["available"]] == [
            HUB25, HUB24, *(["epa_40cfr98_subpart_c"] if kind == "stationary" else [])]  # PRO-162: a stationary line's own
        posted = client.post(f"{BASE}/{key}/choices/ef_source",
                             json={"action": "choose", "option_id": HUB25, "reason": "the company's database"})
        assert posted.status_code == 200, posted.text
        assert line(client)["ef_source"]["id"] == HUB25 and pick(client, key)["chosen"] == HUB25
        if "no grid region" not in kind:  # that line still waits for its region
            assert figure(line(client)) > 0
        history = client.get(f"{BASE}/{key}/history")
        assert history.status_code == 200 and "ef_source" in history.text, history.text
        assert client.post(f"{BASE}/{key}/choices/ef_source", json={"action": "revert"}).status_code == 200
        assert figure(line(client)) is None and not pick(client, key).get("chosen")


def test_one_accepted_source_offers_no_choice_on_an_electricity_line(act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        line = next(ln for ln in client.get(LINES).json()["calculation_lines"] if ":electricity:" in ln["key"])
        trace = client.get(f"{LINES}/lines/{line['key']}/trace").json()["trace"]
    assert line["results"]["total_co2e_t"] > 0 and "ef_source" not in [c["id"] for c in trace["choices"]]


def test_the_workpaper_says_waiting_on_inputs_when_nothing_is_left_to_accept() -> None:
    held = {"status": "awaiting_methodology", "reason": "methodology_not_accepted"}
    nothing = workpaper._nothing_to_accept({"methodology_gate": {"awaiting": []}})
    assert nothing and not workpaper._nothing_to_accept({"methodology_gate": {"awaiting": ["gwp_set"]}})
    assert workpaper._source_status(held, nothing) == "Waiting on inputs"
    assert workpaper._source_status(held) == "Awaiting Accept on Methodology review"
