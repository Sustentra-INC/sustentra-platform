"""PRO-128 through the API: a mobile line of two fuels in two units, and in one, each fuel changed on its own."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from backend.app.api import evidence_tree
from backend.app.main import app
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401 - the fixtures
from backend.tests.api.test_ef_source_choice import LINES
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_recalculation import wired  # noqa: F401 - the fixture
from backend.tests.services.test_engagement_recalculation_service import FakeStore
from backend.tests.services.test_vehicle_data import _record

GASOLINE_LINE = "s1:mobile:motor-gasoline:company"
ROW = "activity.total/G/G:1:activity_quantity"


def _add(store: FakeStore, name: str, fuel: str, quantity: float, unit: str) -> None:
    record = _record("d", "kc", quantity, "Passenger Cars", 2018, 9000, "mi")
    store.add_document(name, "CT-S1-MOBFUEL", [
        {**record, "fuel_type": (fuel, None), "activity_unit": (unit, None), "activity_quantity": (quantity, unit)}],
        org_id=str(ORG_A))


def _served(client: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
    line = next(ln for ln in client.get(LINES).json()["calculation_lines"] if ln["key"] == GASOLINE_LINE)
    return line, client.get(f"{LINES}/lines/{GASOLINE_LINE}/trace").json()["trace"]


def _post(client: TestClient, input_id: str, value: float, unit: str, side: str = "recomputed") -> None:
    made = client.post(f"{BASE}/{GASOLINE_LINE}/inputs/{quote(input_id, safe='')}/{side}",
                       json={"action": "edit", "value": value, "unit": unit, "reason": "checked"})
    assert made.status_code == 200, made.text


@pytest.mark.parametrize("fuel, short, unit, quantity, from_line", [
    ("Compressed Natural Gas (CNG)", "compressed-natural-gas-cng", "scf", 20000,
     "s1:mobile:compressed-natural-gas-cng:company"),
    ("Diesel Fuel", "diesel-fuel", "gal", 500, "s1:mobile:diesel-fuel:company"),
])
def test_a_second_fuel_arrives_and_each_is_changed_on_its_own(
        act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch, fuel: str, short: str,  # noqa: ANN001, F811
        unit: str, quantity: float, from_line: str) -> None:
    act_as("org_member", ORG_A)
    wired.documents, wired.results, wired.reviews = [], {}, {}
    moves: dict[str, dict[str, Any]] = {}

    async def decisions(db: Any, engagement: Any) -> dict[str, dict[str, Any]]:  # noqa: ANN401
        return moves

    monkeypatch.setattr(evidence_tree, "document_decisions", decisions)
    _add(wired, "G", "Motor Gasoline", 1000, "gal")
    with TestClient(app) as client:
        # entered while the line holds one fuel: a record's value and a company figure
        _post(client, ROW, 1200, "gal")
        _post(client, "activity.total", 1111, "gal", "company")
        _post(client, "ef.CO2", 9.5, _served(client)[1]["inputs"]["ef.CO2"]["recomputed"]["unit"])
        _add(wired, "O", fuel, quantity, unit)
        moves["O"] = {"documentId": "O", "placements": [{"from": from_line, "to": GASOLINE_LINE}]}
        line, trace = _served(client)
        said = line.get("decisions") or {"applied": [], "not_applied": []}
        # what was saved counts or is said not to, once; the company's figure is still shown
        assert [e["id"].endswith("activity_quantity") or e["id"].startswith("ef.CO2") for e in said["applied"]] == [
            True, True] and said["not_applied"] == []
        assert any(((i.get("company") or {}).get("decision") or {}).get("value") == 1111
                   for i in trace["inputs"].values())
        assert {b["label"] for s in trace["steps"] for b in s["blocks"] if b["label"].startswith("CO₂ (")} == {
            "CO₂ (Motor Gasoline)", f"CO₂ ({fuel})"}
        ids = sorted(i for i in trace["inputs"] if i.startswith("ef.CO2#"))
        assert ids == sorted(["ef.CO2#motor-gasoline.gal", f"ef.CO2#{short}.{unit}"])
        before = line["results"]["mass_t"]["CO2"]
        for named in ids:
            side = trace["inputs"][named]["recomputed"]
            _post(client, named, side["value"] * 2, side["unit"])
        after, _ = _served(client)
        assert after["results"]["mass_t"]["CO2"] == pytest.approx(before * 2, rel=1e-9)
