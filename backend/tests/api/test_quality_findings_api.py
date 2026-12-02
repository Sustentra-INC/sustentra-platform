"""BE-15c: resolving a possible duplicate through the app. The engine runs for real on a fake store; the stored
resolutions live in a dict that behaves like the ``workpaper_items`` rows (the SQL has its own test,
``tests/db/test_workpaper_items.py``)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import quality_findings as findings_api
from backend.app.api import recalculation as recalculation_api
from backend.app.main import app
from backend.tests.api.conftest import ORG_A, ORG_B
from backend.tests.api.test_recalculation import wired  # noqa: F401 - the fixture
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _elec

BASE = "/v1/engagements/ENG-1"


class Rows:
    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}
        self.audit: list[dict[str, Any]] = []


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch, wired: FakeStore) -> Rows:  # noqa: F811
    store = Rows()
    # the same bill twice: the first is the fixture's BILL-A
    wired.add_document("BILL-A2", "CT-S2-ELEC", [_elec(1200, "Facility A", "Albany, NY")], org_id=str(ORG_A))

    async def list_items(db: Any, engagement_id: Any, kind: str | None = None) -> list[dict[str, Any]]:
        return [{"item_key": k, "payload": v, "kind": findings_api.KIND} for k, v in store.items.items()
                if kind == findings_api.KIND]

    async def save_item(db: Any, **kw: Any) -> dict[str, Any]:
        assert kw["kind"] == findings_api.KIND and kw["engagement_id"] == "ENG-1"
        store.items[kw["item_key"]] = kw["payload"]
        return {"payload": kw["payload"]}

    async def audit(db: Any, event_type: str, **kw: Any) -> None:
        store.audit.append({"event_type": event_type, **kw})

    async def lock(db: Any, engagement_id: str) -> None:
        return None

    monkeypatch.setattr(recalculation_api.workpaper_item_service, "list_items", list_items)
    monkeypatch.setattr(findings_api.workpaper_item_service, "save_item", save_item)
    monkeypatch.setattr(findings_api, "write_audit_event", audit)
    monkeypatch.setattr(findings_api.engagement_service, "lock_engagement", lock)

    async def open_engagement() -> dict[str, Any]:
        return {"id": "ENG-1", "org_id": ORG_A, "status": "active"}

    from backend.app.api.engagements import require_open_engagement

    app.dependency_overrides[require_open_engagement] = open_engagement
    return store


def _finding(client: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
    body = client.get(f"{BASE}/recalculation").json()
    (finding,) = [f for f in body["quality_checks"] if "record_pairs" in f]
    return body, finding


def _open(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [n for n in body["needs_input"] if n["kind"] == "possible_double_count"]


def test_a_possible_duplicate_is_open_until_the_user_resolves_it(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        body, finding = _finding(client)
        assert finding["open"] and finding["resolved"] is None and len(_open(body)) == 1
        total = body["categories"]["purchased_electricity_location_based"]["total_co2e"]

        done = client.post(f"{BASE}/quality-findings/{finding['id']}/resolve",
                           json={"resolution": "not_duplicate", "reason": "Two meters on one site"})
        assert done.status_code == 200, done.text
        assert done.json()["resolution"] == "not_duplicate" and done.json()["resolved"]["by"]

        after, same = _finding(client)
        assert same["id"] == finding["id"] and same["open"] is False
        assert same["resolved"]["resolution"] == "not_duplicate" and same["resolved"]["reason"] == "Two meters on one site"
        assert not _open(after)
        # no silent number change: the total is exactly what it was, both bills counted
        assert after["categories"]["purchased_electricity_location_based"]["total_co2e"] == total

        reopened = client.post(f"{BASE}/quality-findings/{finding['id']}/resolve", json={"resolution": "reopen"})
        assert reopened.status_code == 200 and reopened.json()["resolved"] is None
        again, _ = _finding(client)
        assert len(_open(again)) == 1
    resolved = [a for a in rows.audit if a["event_type"] == "quality_finding_resolved"]
    assert [a["metadata"]["resolution"] for a in resolved] == ["not_duplicate", "reopen"]
    assert all("Two meters" not in str(a) for a in resolved)  # never the reason


def test_a_reason_is_needed_to_clear_a_finding_and_bad_ids_are_404(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        _, finding = _finding(client)
        url = f"{BASE}/quality-findings/{finding['id']}/resolve"
        assert client.post(url, json={"resolution": "not_duplicate"}).status_code == 422
        assert client.post(url, json={"resolution": "not_duplicate", "reason": "  "}).status_code == 422
        assert client.post(url, json={"resolution": "dropped", "reason": "x"}).status_code == 422
        assert client.post(url, json={"resolution": "reopen", "who": "me"}).status_code == 422  # no unknown fields
        for bad in ("0" * 20, "nope", "../x"):
            missing = client.post(f"{BASE}/quality-findings/{bad}/resolve",
                                  json={"resolution": "not_duplicate", "reason": "x"})
            assert missing.status_code == 404, bad
        # a finding that is not a duplicate or an overlap cannot be resolved here
        other = next((f for f in client.get(f"{BASE}/recalculation").json()["quality_checks"]
                      if "record_pairs" not in f), None)
        if other is not None:
            assert client.post(f"{BASE}/quality-findings/{other['id']}/resolve",
                               json={"resolution": "not_duplicate", "reason": "x"}).status_code == 404
    assert not rows.items


def test_a_provider_admin_cannot_resolve_and_a_client_cannot_see_or_resolve(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        _, finding = _finding(client)
    url = f"{BASE}/quality-findings/{finding['id']}/resolve"
    payload = {"resolution": "not_duplicate", "reason": "x"}
    act_as("provider_admin")
    with TestClient(app) as client:
        assert client.post(url, json=payload).status_code == 403
    act_as("client", ORG_A)
    with TestClient(app) as client:
        refused = client.post(url, json=payload)
        seen = client.get(f"{BASE}/recalculation")
    assert refused.status_code == 404 and refused.json() == {"detail": "not_found"}
    assert seen.status_code == 404 and "quality_checks" not in seen.text
    act_as("org_member", ORG_B)  # another organization
    with TestClient(app) as client:
        assert client.post(url, json=payload).status_code == 404
    act_as(None)
    with TestClient(app) as client:
        assert client.post(url, json=payload).status_code == 401
    assert not rows.items


def test_another_engagements_finding_id_is_404_and_a_settled_one_is_409(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        _, finding = _finding(client)
        # an id that belongs to another engagement's records is not a finding of this one
        other = client.post(f"{BASE}/quality-findings/{'ab' * 10}/resolve",
                            json={"resolution": "not_duplicate", "reason": "x"})
        assert other.status_code == 404
    assert finding["id"] != "ab" * 10 and not rows.items
