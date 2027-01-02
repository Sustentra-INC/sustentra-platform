"""The company's activity typed under "Edit company figures" (settings.recalculation.reported_activity): a unit with a
"'000" or "million" is refused, never counted without it; one saved before is left as it is. Fictional data only."""

from __future__ import annotations

import json

import pytest

from backend.app.services.document_record import UNREADABLE_UNIT
from backend.tests.db.test_engagements import (  # noqa: F401
    ADMIN_URL, APP_URL, BASE, SETUP, _admin, asyncio, call, create, seeded)

pytestmark = pytest.mark.skipif(not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set")
KEY = "s1:stationary:natural-gas:company"


def settings(unit: str, quantity: float = 1260) -> dict:
    return {**SETUP, "recalculation": {"reported_activity": {KEY: {"quantity": quantity, "unit": unit}}}}


@pytest.mark.parametrize("unit", ["'000 kWh", "thousand therms", "MM gal", "hundreds of cubic feet"])
def test_a_marked_unit_is_refused_on_create_and_on_save(unit: str) -> None:
    refused = call("POST", BASE, "a_member", {"name": "FY2024", "reporting_period_start": "2024-01-01",
                                              "reporting_period_end": "2024-12-31", "settings": settings(unit)})
    assert refused.status_code == 422 and refused.json()["detail"] == UNREADABLE_UNIT, refused.text
    engagement = create()
    refused = call("PATCH", f"{BASE}/{engagement['id']}", "a_member", {"settings": settings(unit)})
    assert refused.status_code == 422 and refused.json()["detail"] == UNREADABLE_UNIT, refused.text


def test_a_unit_read_whole_is_saved() -> None:
    engagement = create()
    for unit in ("kWh", "thousand cubic feet", "Mlb"):
        assert call("PATCH", f"{BASE}/{engagement['id']}", "a_member", {"settings": settings(unit)}).status_code == 200


def test_one_saved_before_stays_and_does_not_stop_other_saves() -> None:
    engagement = create()
    stored = settings("'000 kWh")
    asyncio.run(_admin("UPDATE engagements SET settings = $2::jsonb WHERE id = $1", engagement["id"], json.dumps(stored)))
    again = call("PATCH", f"{BASE}/{engagement['id']}", "a_member", {"settings": {**stored, "assuranceLevel": "Reasonable"}})
    assert again.status_code == 200, again.text
    assert again.json()["settings"]["recalculation"] == stored["recalculation"]
    changed = {**stored, "recalculation": settings("'000 kWh", 1500)["recalculation"]}
    assert call("PATCH", f"{BASE}/{engagement['id']}", "a_member", {"settings": changed}).status_code == 422


@pytest.mark.parametrize(("key", "unit", "status"), [
    ("s1:stationary:bituminous:company", "thousand lbs", 422),
    ("s1:stationary:bituminous:company", "M lb", 422),
    ("s1:stationary:bituminous:company", "short tons of coal", 200),
    ("s1:stationary:natural-gas:company", "thousand btu", 422),
    ("s1:stationary:natural-gas:company", "therms of diesel", 422),
    ("s2:purchased_energy:steam:company", "thousand lbs", 200),
    ("s2:purchased_energy:steam:company", "thousand lbs used", 200),
    ("s2:purchased_energy:steam:company", "thousand btu", 200),
    ("s2:purchased_energy:electricity:company", "thousand lbs", 422)])
def test_a_unit_is_judged_as_the_line_of_its_key_reads_it(key: str, unit: str, status: int) -> None:
    engagement = create()
    sent = {**SETUP, "recalculation": {"reported_activity": {key: {"quantity": 100, "unit": unit}}}}
    done = call("PATCH", f"{BASE}/{engagement['id']}", "a_member", {"settings": sent})
    assert done.status_code == status, done.text
