"""G1: a record shown on its line but in no total sets none of the line's flags."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.core.rate_limit import limiter
from backend.app.main import app
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_recalculation import wired  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore

RUN = "/v1/engagements/ENG-1/recalculation"


@pytest.fixture(autouse=True)
def fresh_limit() -> None:
    limiter.reset()


def _bill(quantity: float, unit: str, start: str, end: str) -> dict:
    return {"facility_name": ("Facility A", None), "service_period_start": (start, None),
            "service_period_end": (end, None), "fuel_type": ("propane", None),
            "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}


def test_an_uncounted_bill_outside_the_period_sets_no_line_flag(act_as, wired: FakeStore) -> None:  # noqa: ANN001, F811
    act_as("org_member", ORG_A)
    wired.documents, wired.results, wired.reviews = [], {}, {}
    wired.add_document("P-GAL", "CT-S1-FUELQTY", [_bill(1000, "gal", "2025-01-01", "2025-12-31")], org_id=str(ORG_A))
    wired.add_document("P-LB", "CT-S1-FUELQTY", [_bill(2000, "lb", "2024-01-01", "2024-01-31")], org_id=str(ORG_A))
    with TestClient(app) as client:
        body = client.get(RUN).json()
    line = next(ln for ln in body["calculation_lines"] if "propane" in str(ln["key"]))
    assert "calculation_failed" in line["flags"]
    assert "counted_outside_reporting_period" not in line["flags"]
    assert line["results"]["total_co2e_t"] == pytest.approx(5.74081, rel=1e-12)


def test_a_blocked_subpart_c_line_keeps_its_fuel_match_flags(act_as, wired: FakeStore,  # noqa: ANN001, F811
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    from typing import Any

    from backend.app.services import ef_source

    async def methodology(db: Any, engagement_id: Any) -> dict[str, Any]:  # noqa: ANN401
        return {"s1": {"source_id": "epa_40cfr98_subpart_c", "origin": "methodology", "flag": None},
                "s2": ef_source.default_scope("s2")}

    monkeypatch.setattr(ef_source, "load_choice", methodology)
    act_as("org_member", ORG_A)
    wired.documents, wired.results, wired.reviews = [], {}, {}
    record = {**_bill(1000, "gal", "2025-01-01", "2025-12-31"), "fuel_type": ("diesel", None)}
    wired.add_document("D-GAL", "CT-S1-FUELQTY", [record], org_id=str(ORG_A))
    with TestClient(app) as client:
        body = client.get(RUN).json()
    line = next(ln for ln in body["calculation_lines"] if "fuel-oil" in str(ln["key"]) or "diesel" in str(ln["key"]))
    assert {"calculation_failed", "no_factor_in_source", "fuel_auto_matched",
            "diesel_matched_to_distillate_fuel_oil_no_2"} <= set(line["flags"])
