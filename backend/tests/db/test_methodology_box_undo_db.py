"""PRO-159: "Undo accept" on a whole Methodology box, through the real app and Postgres RLS. No AI call."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.app.services import consolidation_basis
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    _admin,
    _call,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.db.test_facility_list_db import documents_now
from backend.tests.db.test_facility_shares_db import FACILITIES, save_shares, shares_of
from backend.tests.db.test_methodology_box_actions_db import accept_box, history, rows_of, sug
from backend.tests.db.test_methodology_review import act, no_known_values, record, review, suggest  # noqa: F401 - no_known_values is an autouse fixture

STATIONARY, MOBILE = "category:scope1:stationary", "category:scope1:mobile"
APPROACH = "consolidation_approach"


def box_of(eid: str, box: str) -> dict[str, Any]:
    return next(b for b in review(eid).json()["boxes"] if b["box"] == box)


def undo(eid: str, box: str, version: str | None = None, token: str = "a_member") -> Any:
    version = box_of(eid, box)["version"] if version is None else version
    return call("POST", f"{BASE}/{eid}/methodology-review/boxes/{box}/undo-accept", token, {"version": version})


def status(eid: str, field_id: str) -> tuple[str, Any]:
    decision = record(eid, field_id)["decision"] or {"status": "pending", "value": None}
    return decision["status"], decision["value"]


def undone_events() -> list[dict[str, Any]]:
    rows = asyncio.run(_admin("SELECT metadata::text AS m FROM audit_logs "
                              "WHERE event_type = 'methodology_box_accept_undone' ORDER BY created_at, id"))
    return [json.loads(r["m"]) for r in rows]


def test_every_field_goes_back_to_what_it_was_values_kept() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    assert act(eid, MOBILE, "edit", {"value": "Yes"}).status_code == 200
    before = record(eid, MOBILE)["decision"]
    assert accept_box(eid, "scope1").status_code == 200
    done = undo(eid, "scope1")
    assert done.status_code == 200, done.text
    assert sorted(done.json()["undone"]) == [MOBILE, STATIONARY]
    assert status(eid, STATIONARY) == ("pending", None)  # the suggestion is there again, waiting
    assert record(eid, STATIONARY)["suggestion"]["value"] == "Yes"
    assert record(eid, MOBILE)["decision"] == before  # edited, by the same person at the same time
    # accepted again, it is as the first time
    assert accept_box(eid, "scope1").status_code == 200
    assert status(eid, STATIONARY) == ("accepted", "Yes") and status(eid, MOBILE) == ("accepted", "Yes")


def test_history_logs_it_once_with_who_and_when() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    accept_box(eid, "scope1")
    assert undo(eid, "scope1").status_code == 200
    items = history(eid, "scope1").json()["items"]
    [entry] = [i for i in items if i["action"] == "undo_accept_box"]
    assert entry["text"] == "Undo accept on 2 items in 'Scope 1 emission categories'"
    assert entry["by"]["login"] == "member@acme.test" and entry["at"] == items[0]["at"]
    assert len(items) == 4  # the accept (one box entry, two field entries) and the one undo
    [event] = undone_events()
    assert set(event) == {"box", "count", "field_ids", "at"} and event["count"] == 2


def test_only_the_latest_accept_is_taken_back() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    accept_box(eid, "scope1")
    assert act(eid, MOBILE, "edit", {"value": "Yes"}).status_code == 200
    accept_box(eid, "scope1")
    assert undo(eid, "scope1").json()["undone"] == [MOBILE]
    assert status(eid, STATIONARY) == ("accepted", "Yes") and status(eid, MOBILE) == ("edited", "Yes")


def test_refused_when_the_box_changed_meanwhile_and_when_nothing_is_accepted() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    accept_box(eid, "scope1")
    seen = box_of(eid, "scope1")["version"]
    assert act(eid, MOBILE, "edit", {"value": "Yes"}).status_code == 200
    refused = undo(eid, "scope1", seen)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "busy_try_again"
    assert status(eid, STATIONARY) == ("accepted", "Yes") and not undone_events()
    assert undo(eid, "scope1").status_code == 200  # read again, it works
    again = undo(eid, "scope1")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "not_accepted"


def test_another_organisation_cannot_undo() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    accept_box(eid, "scope1")
    assert undo(eid, "scope1", token="b_member").status_code == 404
    assert status(eid, STATIONARY) == ("accepted", "Yes")


# --- the Organizational boundary box: its Accept covers the facility list ---------------------------------------------

def accept_boundary(eid: str) -> Any:
    facilities = call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]["facilities"]
    return call("POST", f"{BASE}/{eid}/methodology-review/boxes/boundary/accept", "a_member",
                {"facilities": facilities})


def settings_of(eid: str) -> dict[str, Any]:
    return call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]


def boundary() -> str:
    eid = create(settings={"facilities": FACILITIES})["id"]
    suggest(eid, APPROACH, sug("Operational Control"))
    return eid


def test_the_boundary_accept_takes_the_facility_list_with_it_and_undo_takes_both_back() -> None:
    eid = boundary()
    done = accept_boundary(eid)
    assert done.status_code == 200, done.text
    assert done.json()["facility_shares"]["state"] == "accepted" and done.json()["list_refused"] is None
    assert shares_of(eid)["state"] == "accepted"
    assert undo(eid, "boundary").status_code == 200
    assert status(eid, APPROACH) == ("pending", None)
    assert "facilityShares" not in settings_of(eid)
    assert [f["name"] for f in settings_of(eid)["facilities"]] == ["Kent Cannery", "Kent Plant"]  # values kept
    [entry] = [i for i in history(eid, "boundary").json()["items"] if i["action"] == "undo_accept_box"]
    assert entry["text"].startswith("Undo accept on 2 items")


def test_the_list_alone_is_accepted_again_after_an_edit_and_undone_to_the_accept_before() -> None:
    eid = boundary()
    accept_boundary(eid)
    first = settings_of(eid)["facilityShares"]
    assert save_shares(eid, None, None, None).status_code == 200  # no change: still accepted
    assert shares_of(eid)["state"] == "accepted"
    current = call("GET", f"{BASE}/{eid}", "a_member").json()
    changed = {**current["settings"], "facilities": [*current["settings"]["facilities"], {"facilityId": "F3", "name": "Kent Depot"}]}
    assert call("PATCH", f"{BASE}/{eid}", "a_member", {"settings": changed, "facilities_rev": current["facilities_rev"]}).status_code == 200
    assert shares_of(eid)["state"] == "pending"  # adding a row clears the list's accept
    done = accept_boundary(eid)  # nothing left to accept among the fields: the list alone
    assert done.status_code == 200, done.text
    assert done.json()["accepted"] == [] and shares_of(eid)["state"] == "accepted"
    assert undo(eid, "boundary").status_code == 200
    assert status(eid, APPROACH) == ("accepted", "Operational Control")  # accepted before that click
    assert shares_of(eid)["state"] == "pending"
    assert settings_of(eid)["facilityShares"]["shares"] == first["shares"]


def test_a_refused_list_keeps_the_fields_accepted_and_says_why() -> None:
    eid = create(settings={"facilities": FACILITIES})["id"]
    suggest(eid, APPROACH, sug("Equity Share"))
    done = accept_boundary(eid)
    assert done.status_code == 200, done.text
    assert done.json()["accepted"] == [APPROACH]
    assert "Enter a share for every facility" in done.json()["list_refused"]
    assert shares_of(eid)["state"] == "pending"
    again = accept_boundary(eid)
    assert again.status_code == 409 and "Enter a share for every facility" in again.json()["detail"]["message"]


# --- what the facility list's Accept changed in the settings (review of PRO-159) ---------------------------------------
def settings_now(eid: str) -> dict[str, Any]:
    return call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]


def held(eid: str) -> dict[str, Any]:
    """The facility settings as stored, without who accepted and when."""

    found = settings_now(eid)
    out = {k: found.get(k) for k in ("facilities", "facilityDraft", "facilityList", "recalculation")}
    out["facilityList"] = {k: v for k, v in (out["facilityList"] or {}).items() if k not in ("at", "by")} or None
    out["shares"] = (found.get("facilityShares") or {}).get("shares")
    return out


def accept_boundary_box(eid: str) -> None:
    listed = review(eid).json()["facility_list"]
    if listed["state"] == "pending":
        draft = settings_now(eid).get("facilityDraft") or listed
        body = {"signature": listed["signature"],
                "facilities": [{k: v for k, v in f.items() if k != "source"} for f in draft["facilities"]]}
    else:
        body = {"facilities": settings_now(eid)["facilities"]}
    done = call("POST", f"{BASE}/{eid}/methodology-review/boxes/boundary/accept", "a_member", body)
    assert done.status_code == 200 and done.json()["list_refused"] is None, done.text


def save(eid: str, **changes: Any) -> None:
    current = call("GET", f"{BASE}/{eid}", "a_member").json()
    done = call("PATCH", f"{BASE}/{eid}", "a_member",
                {"settings": {**current["settings"], **changes}, "facilities_rev": current["facilities_rev"]})
    assert done.status_code == 200 and done.json()["facilities_not_saved"] is None, done.text


def counted_share(eid: str, facility_id: str, name: str) -> float:
    basis = consolidation_basis.basis_from_records(rows_of(eid))
    basis = {**basis, "control_shares": consolidation_basis.control_shares(basis["approach"], settings_now(eid))}
    return consolidation_basis.resolve(basis, name, facility_id).pct


KC = {"facilityId": "fac-kc01", "name": "Kansas City Plant", "controlShare": {"approach": "Operational Control", "pct": 0}}


def switched_approach() -> str:
    """A site at 0% under Operational Control, accepted; then Financial Control, accepted."""

    eid = create(settings={"facilities": [KC, {"facilityId": "F2", "name": "Other"}]})["id"]
    suggest(eid, APPROACH, sug("Operational Control"))
    accept_boundary_box(eid)
    assert act(eid, APPROACH, "edit", {"value": "Financial Control"}).status_code == 200
    accept_boundary_box(eid)
    return eid


def test_undo_gives_back_a_share_the_accept_dropped_so_the_counted_figure_stays() -> None:
    eid = switched_approach()
    accepted = held(eid)
    assert "controlShare" not in accepted["facilities"][0]
    assert undo(eid, "boundary").status_code == 200
    assert settings_now(eid)["facilities"][0] == KC
    accept_boundary_box(eid)
    assert held(eid) == accepted
    assert undo(eid, "boundary").status_code == 200
    assert act(eid, APPROACH, "revert").status_code == 200
    assert counted_share(eid, "fac-kc01", "Kansas City Plant") == 0


OLD = {"facilities": [{"facilityId": "F1", "name": "Kent Cannery"},
                      {"facilityId": "F9", "name": "Old Setup Site", "gridRegion": "NWPP"}],
       "recalculation": {"grid_regions": {}, "steam_heat_content": {"Old Setup Site": 1100}}}


def waiting_over_an_older_list(monkeypatch: pytest.MonkeyPatch) -> str:
    """A company list waiting, with saved edits of it, over an older list that has a site and its grid region."""

    documents_now(monkeypatch, "Kent Cannery", "Kent Plant")
    eid = create(settings=OLD)["id"]
    suggest(eid, APPROACH, sug("Operational Control"))
    found = review(eid).json()["facility_list"]
    chosen = [{k: v for k, v in f.items() if k != "source"} for f in found["facilities"]]
    chosen[1]["name"] = "Kent Plant North"
    save(eid, facilityDraft={"signature": found["signature"], "facilities": chosen, "removed": []})
    return eid


def test_undo_gives_back_the_older_list_its_inputs_and_the_saved_edits(monkeypatch: pytest.MonkeyPatch) -> None:
    eid = waiting_over_an_older_list(monkeypatch)
    before = held(eid)
    assert before["facilityDraft"] and before["facilityList"] is None
    accept_boundary_box(eid)
    accepted = held(eid)
    assert [f["name"] for f in accepted["facilities"]] == ["Kent Cannery", "Kent Plant North"]
    assert accepted["recalculation"]["steam_heat_content"] == {}
    assert undo(eid, "boundary").status_code == 200
    assert held(eid) == before
    assert review(eid).json()["facility_list"]["state"] == "pending"
    accept_boundary_box(eid)
    assert held(eid) == accepted


def test_undo_keeps_what_was_saved_after_the_accept(monkeypatch: pytest.MonkeyPatch) -> None:
    eid = waiting_over_an_older_list(monkeypatch)
    accept_boundary_box(eid)
    typed = [{**f, "jointVenturePct": 40} if f["facilityId"] == "F1" else f for f in settings_now(eid)["facilities"]]
    save(eid, facilities=typed, recalculation={"grid_regions": {}, "steam_heat_content": {"F1": 1200}})
    assert undo(eid, "boundary").status_code == 200
    now = held(eid)
    assert [(f["facilityId"], f["name"], f.get("jointVenturePct")) for f in now["facilities"]] == [
        ("F1", "Kent Cannery", 40), ("F9", "Old Setup Site", None)]
    assert now["recalculation"]["steam_heat_content"] == {"F1": 1200, "Old Setup Site": 1100}
    assert [f.get("jointVenturePct") for f in now["facilityDraft"]["facilities"]] == [40, None]
    accept_boundary_box(eid)  # accepting the waiting list again keeps the later figure
    assert held(eid)["facilities"][0]["jointVenturePct"] == 40


def test_undo_does_not_bring_a_facility_back_over_one_typed_in_again(monkeypatch: pytest.MonkeyPatch) -> None:
    eid = waiting_over_an_older_list(monkeypatch)
    accept_boundary_box(eid)
    again = {"facilityId": "facility-new", "name": "Old Setup Site", "added": True}
    save(eid, facilities=[*settings_now(eid)["facilities"], again])
    assert undo(eid, "boundary").status_code == 200
    assert [f["facilityId"] for f in held(eid)["facilities"] if f["name"] == "Old Setup Site"] == ["facility-new"]


def test_an_accept_with_nothing_kept_is_undone_without_touching_the_list() -> None:
    eid = switched_approach()
    asyncio.run(_admin("UPDATE engagements SET settings = settings #- '{facilityShares,changed}' "
                       "#- '{facilityShares,previous,changed}' WHERE id = $1::uuid", eid))
    before = held(eid)
    assert undo(eid, "boundary").status_code == 200
    now = held(eid)
    assert {k: v for k, v in now.items() if k != "shares"} == {k: v for k, v in before.items() if k != "shares"}


def test_three_undos_at_once_restore_once(monkeypatch: pytest.MonkeyPatch) -> None:
    eid = waiting_over_an_older_list(monkeypatch)
    before = held(eid)
    accept_boundary_box(eid)
    version = box_of(eid, "boundary")["version"]

    async def three() -> list[Any]:
        url = f"{BASE}/{eid}/methodology-review/boxes/boundary/undo-accept"
        return await asyncio.gather(*(_call("POST", url, "a_member", {"version": version}) for _ in range(3)))

    assert sorted(r.status_code for r in asyncio.run(three())) == [200, 409, 409]
    assert held(eid) == before and len(undone_events()) == 1


def test_removing_every_facility_of_an_accepted_list_leaves_the_box_waiting() -> None:
    eid = create(settings={"facilities": [KC]})["id"]
    suggest(eid, APPROACH, sug("Operational Control"))
    accept_boundary_box(eid)
    assert review(eid).json()["facility_shares"]["emptied"] is False
    save(eid, facilities=[])
    shares = review(eid).json()["facility_shares"]
    assert (shares["state"], shares["emptied"]) == ("pending", True)
    refused = call("POST", f"{BASE}/{eid}/methodology-review/boxes/boundary/accept", "a_member", {"facilities": []})
    assert refused.json()["detail"]["message"] == "Add a facility to the organizational boundary first."
