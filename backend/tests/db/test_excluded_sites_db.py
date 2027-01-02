"""The sites the company lists as out of scope are kept with the accepted facility list, through the API (Postgres
RLS): written by the Accept only, replaced by the next one, given back by its undo. The documents are fakes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.api import methodology_review as api
from backend.app.services import facility_tables
from backend.tests.db.test_client_portal import engagement_with_contacts, invited_client, req
from backend.tests.db.test_engagements import BASE, _admin, call, create, pytestmark, seeded  # noqa: F401
from backend.tests.db.test_facility_list_db import chosen_of, listed, listing, send
from backend.tests.db.test_facility_shares_db import approach
from backend.tests.db.test_methodology_review import review
from backend.tests.db.test_methodology_box_undo_db import accept_boundary_box, undo
from backend.tests.services.test_excluded_sites import drawn, same_figures

RENO = facility_tables.row_of("Reno Depot", {"document_id": "d1", "file_name": "Facility list.xlsx", "quote": "Reno Depot"},
                              excluded=True, reason="sold 2024")
SPARKS = facility_tables.row_of("Sparks Yard", {"document_id": "d1", "file_name": "Facility list.xlsx", "quote": "Sparks Yard"},
                                excluded=True, reason="closed")


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The company's workbook rows; change the list to stand for another document."""

    found = [RENO]
    doc = SimpleNamespace(document_id="d1", document={"file_name": "Facility list.pdf"},
                          canonical_type_id="CT-GHG-FACSRCLIST", slots=[],
                          records=[listed("Kent Cannery"), listed("Kent Plant")])

    async def loaded(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(api, "_loaded", loaded)
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: list(found))
    return found


def settings_of(eid: str) -> dict[str, Any]:
    return call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]


def left_out(eid: str) -> list[str]:
    return [s["name"] for s in (settings_of(eid).get("facilityList") or {}).get("excluded") or []]


def accept_list(eid: str) -> None:
    done = send(eid, *chosen_of(eid))
    assert done.status_code == 200, done.text


def fresh() -> str:
    eid = create(settings={})["id"]
    approach(eid, "Operational Control")
    return eid


def test_the_accept_keeps_them_and_a_newer_document_replaces_them(rows: list[Any]) -> None:
    eid = fresh()
    assert left_out(eid) == []  # nothing before the Accept
    accept_list(eid)
    assert left_out(eid) == ["Reno Depot"]
    rows[:] = [SPARKS]
    assert listing(eid)["state"] == "pending" and left_out(eid) == ["Reno Depot"]  # until it is accepted
    accept_list(eid)
    assert left_out(eid) == ["Sparks Yard"]
    rows[:] = []
    accept_list(eid)
    assert "excluded" not in settings_of(eid)["facilityList"]


def test_a_list_accepted_without_them_gains_them_by_accepting_again(rows: list[Any]) -> None:
    eid = fresh()
    accept_list(eid)
    asyncio.run(_admin("UPDATE engagements SET settings = settings #- '{facilityList,excluded}' "
                       f"WHERE id = '{eid}'::uuid"))  # as one accepted before this
    assert left_out(eid) == [] and listing(eid)["state"] == "accepted"
    assert review(eid).json()["facility_shares"]["state"] == "pending"  # so the screen shows its Accept again
    accept_boundary_box(eid)  # what the box's Accept sends for a list already accepted
    assert left_out(eid) == ["Reno Depot"]
    assert review(eid).json()["facility_shares"]["state"] == "accepted"


def test_the_lists_own_accept_brings_them_to_a_list_accepted_before(rows: list[Any]) -> None:
    eid = fresh()
    accept_list(eid)
    asyncio.run(_admin("UPDATE engagements SET settings = settings #- '{facilityList,excluded}' "
                       f"WHERE id = '{eid}'::uuid"))
    body = {"signature": listing(eid)["signature"], "facilities": settings_of(eid)["facilities"]}
    done = call("POST", f"{BASE}/{eid}/methodology-review/facility-shares/accept", "a_member", body)
    assert done.status_code == 200 and done.json()["state"] == "accepted", done.text
    assert left_out(eid) == ["Reno Depot"]
    assert review(eid).json()["facility_shares"]["state"] == "accepted"


def test_undo_of_the_boxs_accept_takes_them_back(rows: list[Any]) -> None:
    eid = fresh()
    accept_boundary_box(eid)
    assert left_out(eid) == ["Reno Depot"]
    assert undo(eid, "boundary").status_code == 200
    assert left_out(eid) == [] and listing(eid)["state"] == "pending"


def facility_list_body(eid: str) -> Any:
    signature, chosen = chosen_of(eid)
    return {"signature": signature, "facilities": chosen}


def test_no_settings_save_writes_them(rows: list[Any]) -> None:
    forged = {"signature": "s", "removed": [], "excluded": [{"name": "Kent Cannery"}]}
    eid = create(settings={"facilityList": forged})["id"]
    assert "facilityList" not in settings_of(eid)
    approach(eid, "Operational Control")
    accept_list(eid)
    stored = settings_of(eid)["facilityList"]
    current = call("GET", f"{BASE}/{eid}", "a_member").json()
    for token in ("a_member", "a_admin"):
        call("PATCH", f"{BASE}/{eid}", token, {"settings": {**current["settings"], "facilityList": forged},
                                              "facilities_rev": current["facilities_rev"]})
        assert settings_of(eid)["facilityList"] == stored
    other = call("PATCH", f"{BASE}/{eid}", "b_member", {"settings": {"facilityList": forged}})
    assert other.status_code == 404
    assert call("POST", f"{BASE}/{eid}/methodology-review/facility-shares/accept", "b_member",
                facility_list_body(eid)).status_code == 404
    assert settings_of(eid)["facilityList"] == stored


def test_a_client_writes_nothing(rows: list[Any]) -> None:
    eid, ids = engagement_with_contacts()
    from backend.tests.db.test_client_portal import DANA

    token = invited_client(eid, ids[DANA["email"]])
    before = settings_of(eid).get("facilityList")
    assert req("PATCH", f"{BASE}/{eid}", token,
               body={"settings": {"facilityList": {"excluded": [{"name": "Kent Cannery"}]}}}).status_code in (403, 404)
    assert req("POST", f"{BASE}/{eid}/methodology-review/facility-shares/accept", token,
               body={}).status_code in (403, 404)
    assert settings_of(eid).get("facilityList") == before


KENT = {"facilityId": "F1", "name": "Kent Cannery", "address": "12 Dock Rd, Albany, NY 12207", "gridRegion": "NYUP"}
TYPED_RENO = {"facilityId": "F2", "name": "Reno Depot", "address": "9 Port Way, Albany, NY 12207", "gridRegion": "NYUP"}
RENO_IN_FULL = facility_tables.row_of(
    "Reno Depot", {"document_id": "d1", "file_name": "Facility list.xlsx", "quote": "Reno Depot"}, excluded=True,
    reason="sold 2024", address=TYPED_RENO["address"], accounts=["AC-900100"], meters=["M-778899"])


def test_excluded_listed_and_excluded_again_keeps_the_first_id(rows: list[Any], monkeypatch: pytest.MonkeyPatch) -> None:
    doc = SimpleNamespace(document_id="d1", document={"file_name": "Facility list.pdf"},
                          canonical_type_id="CT-GHG-FACSRCLIST", slots=[],
                          records=[listed("Kent Cannery"), listed("Reno Depot")])

    async def loaded(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(api, "_loaded", loaded)
    eid = create(settings={"facilities": [KENT, TYPED_RENO]})["id"]
    approach(eid, "Operational Control")

    def accept(found: list[Any]) -> tuple[list[str], list[str | None]]:
        rows[:] = found
        if listing(eid)["state"] == "pending":
            accept_list(eid)
        else:
            accept_boundary_box(eid)
        settings = settings_of(eid)
        return ([f["facilityId"] for f in settings["facilities"]],
                [s.get("facilityId") for s in (settings.get("facilityList") or {}).get("excluded") or []])

    assert accept([]) == (["F1", "F2"], [])
    assert accept([RENO_IN_FULL]) == (["F1"], ["F2"])
    assert accept([]) == (["F1", "F2"], [])
    assert accept([RENO_IN_FULL]) == (["F1"], ["F2"])
    asyncio.run(_admin("UPDATE engagements SET settings = settings #- '{facilityList,excluded}' "
                       f"WHERE id = '{eid}'::uuid"))  # as accepted before the sites left out were kept
    assert accept([RENO_IN_FULL]) == (["F1"], ["F2"])


@pytest.mark.parametrize("seed", range(6))
def test_what_the_accept_route_stores_shows_the_figures_of_the_counted_bills_alone(rows: list[Any], seed: int) -> None:
    eid = create(settings={"facilities": [KENT]})["id"]
    approach(eid, "Operational Control")
    rows[:] = [RENO_IN_FULL]
    accept_list(eid)
    kept, left, held = drawn(seed)
    stored = settings_of(eid)["facilityList"]
    assert [s["name"] for s in stored["excluded"]] == ["Reno Depot"]
    same_figures(kept, left, held={**held, "settings": {**held["settings"], "facilityList": stored}})
