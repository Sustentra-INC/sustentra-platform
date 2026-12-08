"""C6 through the app: a Subpart C line blocked for want of a heat content offers the choice ``hhv_source`` with the bills'
accepted ones as an option; the preview recalculates when it is proposed (and equals what accepting it gives); the
line calculates once the reviewer picks the bills.

Natural gas on Subpart C, 1,000 ccf and 3,000 ccf, each bill 1.03 therm/ccf = 0.103 MMBtu/ccf = 0.00103 MMBtu/scf:
4,000 ccf = 400,000 scf x 0.00103 = 412 MMBtu. CO2 = 412 x 53.06 / 1000 = 21.86072 t; CH4 = 412 g = 0.000412 t;
N2O = 41.2 g = 0.0000412 t; CO2e = 21.86072 + 0.000412 x 28 + 0.0000412 x 265 = 21.883174 t."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.core.rate_limit import limiter
from backend.app.main import app
from backend.app.services import ef_source
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_calculation_line_preview import (  # noqa: F401 - fixtures and helpers
    RUN, PLANT, accept, choose, line_of, persisted, preview, same_numbers, totals)
from backend.tests.api.test_calculation_line_review import BASE, Rows, rows  # noqa: F401
from backend.tests.api.test_recalculation import wired  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore

CFR = "epa_40cfr98_subpart_c"
CO2E = 21.86072 + 0.000412 * 28 + 0.0000412 * 265


@pytest.fixture(autouse=True)
def on_subpart_c(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter.reset()

    async def methodology(db: Any, engagement_id: Any) -> dict[str, Any]:  # noqa: ANN401
        return {"s1": {"source_id": CFR, "origin": "methodology", "flag": None}, "s2": ef_source.default_scope("s2")}

    monkeypatch.setattr(ef_source, "load_choice", methodology)


def add_bills(store: FakeStore, *rows_: tuple[str, float, tuple[float, str] | None]) -> None:
    for document, ccf, heat in rows_:
        record = {**PLANT, "fuel_type": ("natural_gas", None), "activity_quantity": (ccf, "ccf"),
                  "activity_unit": ("ccf", None)}
        if heat is not None:
            record["heat_content"] = heat
        store.add_document(document, "CT-S1-FUELQTY", [record], org_id=str(ORG_A))


def gas(client: TestClient) -> dict[str, Any]:
    return line_of(client, "natural-gas")


def hhv_choice(client: TestClient, key: str) -> dict[str, Any] | None:
    trace = client.get(f"{RUN}/lines/{key}/trace").json()["trace"]
    return next((c for c in trace["choices"] if c["id"] == "hhv_source"), None)


def test_a_blocked_line_offers_the_bills_and_the_pick_calculates_it(act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    add_bills(wired, ("B1", 1000, (1.03, "therm/ccf")), ("B2", 3000, (1.03, "therm/ccf")))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        blocked = client.get(RUN).json()
        assert [n["reason"] for n in blocked["needs_input"] if n["kind"] == "ef_source_choice"] == ["no_factor_in_source"]
        assert blocked["categories"]["stationary_combustion"] is None
        key = gas(client)["key"]
        offered = hhv_choice(client, key)
        assert offered is not None and offered["chosen"] == "default"
        assert {o["id"]: o["available"] for o in offered["options"]} == {"bill": True, "default": True}
        before = persisted(rows)

        shown = preview(client, key, choose("hhv_source", "bill", "Bills' heat content"))
        assert shown.status_code == 200, shown.text
        body = shown.json()
        assert body["before"]["line_total_co2e_t"] == 0.0
        assert body["after"]["line_total_co2e_t"] == pytest.approx(CO2E, rel=1e-12)
        assert persisted(rows) == before and totals(client)["categories"]["stationary_combustion"] is None

        accept(client, key, choose("hhv_source", "bill", "Bills' heat content"))
        same_numbers(body, client, key, "natural-gas")
        now = client.get(RUN).json()
        assert not [n for n in now["needs_input"] if n["kind"] == "ef_source_choice"]
        mass = gas(client)["results"]["mass_t"]
        assert (mass["CO2"], mass["CH4"], mass["N2O"]) == pytest.approx((21.86072, 0.000412, 0.0000412), rel=1e-12)
        assert now["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(CO2E, rel=1e-12)
        # and back to the source's typical heat content: the line asks again
        accept(client, key, choose("hhv_source", "default", "No"))
        assert [n["reason"] for n in client.get(RUN).json()["needs_input"] if n["kind"] == "ef_source_choice"] == [
            "no_factor_in_source"]


def test_the_bills_are_not_offered_without_every_bills_heat_content(act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    add_bills(wired, ("B1", 1000, (1.03, "therm/ccf")), ("B2", 3000, None))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key = gas(client)["key"]
        offered = hhv_choice(client, key)
        assert offered is not None
        bill = next(o for o in offered["options"] if o["id"] == "bill")
        assert bill["available"] is False and "accepted heat content" in bill["why_unavailable"]
        refused = client.post(f"{BASE}/{key}/choices/hhv_source", json={"action": "choose", "option_id": "bill",
                                                                         "reason": "x"})
        assert refused.status_code == 409, refused.text
        assert rows.events == [] and rows.audit == []


def test_a_line_with_no_bill_heat_content_does_not_offer_the_choice(act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    add_bills(wired, ("B1", 1000, None), ("B2", 3000, None))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        assert hhv_choice(client, gas(client)["key"]) is None


def test_a_credit_record_gets_its_own_message(act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    add_bills(wired, ("B1", 1000, (1.03, "therm/ccf")), ("B2", -200, (1.03, "therm/ccf")))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        offered = hhv_choice(client, gas(client)["key"])
        assert offered is not None
        bill = next(o for o in offered["options"] if o["id"] == "bill")
        assert bill["available"] is False
        assert "zero or negative" in bill["why_unavailable"] and "heat content is not used" not in bill["why_unavailable"]
