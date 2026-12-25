"""PRO-121: the company's facility list takes over on the box's one Accept, through the API (Postgres RLS). The
documents are a fake: what is read from them is tested in ``tests/services/test_facility_list.py``."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.api import methodology_review as api
from backend.tests.db.test_engagements import BASE, call, create, pytestmark, seeded  # noqa: F401
from backend.tests.db.test_facility_shares_db import accept, approach
from backend.tests.db.test_methodology_review import no_known_values, review  # noqa: F401


def value(text: str) -> Any:
    return SimpleNamespace(value=None, extracted=text, status="unreviewed", source_reference=None)


def listed(name: str, status: str = "") -> Any:
    return SimpleNamespace(fields={"facility_name": value(name), "operating_status": value(status)})


@pytest.fixture(autouse=True)
def documents(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = SimpleNamespace(document_id="d1", document={"file_name": "Facility list.pdf"},
                          canonical_type_id="CT-GHG-FACSRCLIST", slots=[],
                          records=[listed("Kent Cannery"), listed("Kent Plant"), listed("Reno Depot", "Out of scope")])

    async def loaded(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(api, "_loaded", loaded)
    monkeypatch.setattr(api, "_workbook_rows", lambda document: [])


def listing(eid: str) -> dict[str, Any]:
    return review(eid).json()["facility_list"]


def send(eid: str, signature: str, facilities: list[dict[str, Any]]) -> Any:
    return call("POST", f"{BASE}/{eid}/methodology-review/facility-shares/accept", "a_member",
                {"signature": signature, "facilities": facilities})


def facilities_of(eid: str) -> list[dict[str, Any]]:
    return call("GET", f"{BASE}/{eid}", "a_member").json()["settings"].get("facilities") or []


def test_the_company_list_takes_over_on_accept_and_keeps_matching_ids() -> None:
    eid = create(settings={"facilities": [{"facilityId": "F1", "name": "Kent Cannery"},
                                          {"facilityId": "F9", "name": "Typed in by hand"}]})["id"]
    found = listing(eid)
    assert found["state"] == "pending" and [f["name"] for f in found["facilities"]] == ["Kent Cannery", "Kent Plant"]
    assert found["facilities"][0]["facilityId"] == "F1" and [e["name"] for e in found["excluded"]] == ["Reno Depot"]
    chosen = [{k: v for k, v in f.items() if k != "source"} for f in found["facilities"]]
    approach(eid, "Operational Control")
    assert accept(eid).json()["detail"]["code"] == "facility_list_changed"  # the list must be sent
    assert send(eid, "old", chosen).status_code == 409
    assert send(eid, found["signature"], [*chosen, {"facilityId": "new", "name": "Added"}]).status_code == 422
    refused = send(eid, found["signature"], [{**chosen[0], "sharePct": 40}, chosen[1]])
    assert refused.json()["detail"]["code"] == "facility_share_not_allowed"
    assert [f["name"] for f in facilities_of(eid)] == ["Kent Cannery", "Typed in by hand"]  # nothing taken over yet
    chosen[1]["address"] = "1 Mill St"
    done = send(eid, found["signature"], chosen)
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "accepted" and len(done.json()["facilities"]) == 2
    assert [(f["facilityId"], f["name"]) for f in facilities_of(eid)] == [
        ("F1", "Kent Cannery"), (chosen[1]["facilityId"], "Kent Plant")]
    assert listing(eid)["state"] == "accepted"


def test_an_out_of_scope_facility_is_suggested_for_the_boundary_exclusions() -> None:
    from backend.app.services import methodology_known as known

    excluded = [{"name": "Reno Depot", "source": {"document_id": "d1", "file_name": "Facility list.pdf"}}]
    wanted = known.from_excluded(excluded)["exclusion:boundary"]
    assert wanted["value"] == "Reno Depot" and wanted["origin"] == "evidence"
    assert "boundary:entities" not in known.from_setup({"settings": {"facilities": [{"name": "Kent"}]}})
