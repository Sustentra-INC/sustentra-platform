"""BE-11g through the app: Step 2's unit conversion is chosen with one POST (``choices/unit_conversion``), stored add-only
with its audit event, refused with codes (409 no factor in the line's source, 422 not for this unit), locked with the
category, and tried out by BE-11n's preview. The engine runs for real on a fake store."""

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

CFR = "epa_40cfr98_subpart_c"
PLANT = {"facility_name": ("Facility A", None), "service_period_start": ("2025-01-01", None),
         "service_period_end": ("2025-12-31", None)}
RUN = "/v1/engagements/ENG-1/recalculation"


def add(store: FakeStore, fuel: str, quantity: float, unit: str, document: str = "D") -> None:
    store.add_document(document, "CT-S1-FUELQTY", [{**PLANT, "fuel_type": (fuel, None), "activity_quantity": (quantity, unit),
                                                   "activity_unit": (unit, None)}], org_id=str(ORG_A))


def line_of(client: TestClient, fuel: str) -> dict[str, Any]:
    return next(ln for ln in client.get(RUN).json()["calculation_lines"] if ":stationary:" in ln["key"] and fuel in ln["key"])


def test_choose_the_conversion_audit_it_and_nothing_moves(act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    add(wired, "natural_gas", 1000, "ccf")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        before = client.get(RUN).json()
        key = line_of(client, "natural-gas")["key"]
        trace = client.get(f"{RUN}/lines/{key}/trace").json()["trace"]
        pick = next(c for c in trace["choices"] if c["id"] == "unit_conversion")
        assert [o["label"] for o in pick["options"]] == ["CCF → scf × 100"] and pick["chosen_by"] == "default"
        # 422: a conversion of another unit (and one that does not exist)
        wrong = client.post(f"{BASE}/{key}/choices/unit_conversion", json={"action": "choose", "option_id": "therm_to_mmbtu"})
        assert wrong.status_code == 422 and "does not apply" in wrong.json()["detail"]
        assert client.post(f"{BASE}/{key}/choices/unit_conversion",
                           json={"action": "choose", "option_id": "nope"}).status_code == 422
        assert rows.events == []
        chosen = client.post(f"{BASE}/{key}/choices/unit_conversion", json={"action": "choose", "option_id": "ccf_to_scf"})
        assert chosen.status_code == 200, chosen.text
        after = client.get(RUN).json()
        for part in ("categories", "scope_totals", "comparisons", "rollup"):
            assert after[part] == before[part], part  # the only valid conversion is the automatic one
        shown = client.get(f"{RUN}/lines/{key}/trace").json()["trace"]
        assert next(c for c in shown["choices"] if c["id"] == "unit_conversion")["decision"]["value"] == "ccf_to_scf"
        back = client.post(f"{BASE}/{key}/choices/unit_conversion", json={"action": "revert"})
        assert back.status_code == 200
        assert client.get(RUN).json()["categories"] == before["categories"]
    assert [a["metadata"]["action"] for a in rows.audit] == ["choose", "revert"]
    assert all(a["metadata"]["id"] == "unit_conversion" for a in rows.audit)


def test_a_source_with_no_factor_for_the_result_unit_is_a_coded_409_and_writes_nothing(  # noqa: ANN001
        act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    async def methodology(db: Any, engagement_id: Any) -> dict[str, Any]:  # noqa: ANN401
        return {"s1": {"source_id": CFR, "origin": "methodology", "flag": None}, "s2": ef_source.default_scope("s2")}

    monkeypatch.setattr(ef_source, "load_choice", methodology)  # the scope's source is 40 CFR 98: no per-scf factor
    add(wired, "natural_gas", 1000, "ccf")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = line_of(client, "natural-gas")["key"]
        pick = next(c for c in client.get(f"{RUN}/lines/{key}/trace").json()["trace"]["choices"]
                    if c["id"] == "unit_conversion")
        assert not pick["options"][0]["available"] and "chosen" not in pick or pick.get("chosen") is None
        refused = client.post(f"{BASE}/{key}/choices/unit_conversion", json={"action": "choose", "option_id": "ccf_to_scf"})
        assert refused.status_code == 409 and refused.json()["code"] == "no_factor_in_source", refused.text
    assert rows.events == [] and rows.audit == []


def test_a_locked_category_takes_no_conversion(act_as, rows: Rows, wired: FakeStore,  # noqa: ANN001, F811
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    add(wired, "natural_gas", 1000, "ccf")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = line_of(client, "natural-gas")["key"]
        monkeypatch.setitem(ENGAGEMENT, "settings", {**ENGAGEMENT["settings"], "enabledCategories": ["mobile"]})
        refused = client.post(f"{BASE}/{key}/choices/unit_conversion", json={"action": "choose", "option_id": "ccf_to_scf"})
        assert refused.status_code == 409 and "category_locked" in repr(refused.json())
    assert rows.events == [] and rows.audit == []


def test_the_preview_takes_the_conversion_like_any_choice(act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    if not any(p.endswith("/recalculation/lines/{line_key}/preview") for p in app.openapi()["paths"]):
        pytest.skip("BE-11n (the preview route) is not merged in this checkout")
    add(wired, "natural_gas", 1000, "ccf")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = line_of(client, "natural-gas")["key"]
        change = {"target": "choice", "id": "unit_conversion", "action": "choose", "option_id": "ccf_to_scf"}
        shown = client.post(f"{RUN}/lines/{key}/preview", json={"changes": [change]})
        assert shown.status_code == 200, shown.text
        assert shown.json()["difference"]["line_total_co2e_t"] == 0
        bad = client.post(f"{RUN}/lines/{key}/preview", json={"changes": [{**change, "option_id": "mcf_to_scf"}]})
        assert bad.status_code == 422
        assert rows.events == [] and rows.audit == []
