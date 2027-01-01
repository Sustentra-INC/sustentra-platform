"""PRO-121: the company's facility list takes over on the box's one Accept, through the API (Postgres RLS). The
documents are a fake: what is read from them is tested in ``tests/services/test_facility_list.py``."""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.api import methodology_review as api
from backend.app.services import facility_list, facility_tables
from backend.tests.db.test_engagements import BASE, _admin, _call, call, create, pytestmark, seeded  # noqa: F401
from backend.tests.db.test_facility_shares_db import accept, approach
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _elec, _engagement, _own, _service
from backend.tests.services.test_facility_tables import grid
from backend.tests.db.test_methodology_review import SUGGESTION, act, review, suggest


def value(text: str) -> Any:
    return SimpleNamespace(value=None, extracted=text, status="unreviewed", source_reference=None)


def listed(name: str, status: str = "") -> Any:
    return SimpleNamespace(fields={"facility_name": value(name), "operating_status": value(status)})


RENO = facility_tables.row_of("Reno Depot", {"document_id": "d1", "file_name": "Facility list.xlsx", "quote": "Reno Depot"},
                              excluded=True, reason="sold 2024")


@pytest.fixture(autouse=True)
def documents(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = SimpleNamespace(document_id="d1", document={"file_name": "Facility list.pdf"},
                          canonical_type_id="CT-GHG-FACSRCLIST", slots=[],
                          records=[listed("Kent Cannery"), listed("Kent Plant")])

    async def loaded(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(api, "_loaded", loaded)
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: [RENO])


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
    signature, chosen = chosen_of(eid)
    approach(eid, "Operational Control")
    assert accept(eid).json()["detail"]["code"] == "facility_list_changed"  # the list must be sent
    assert send(eid, "old", chosen).status_code == 409
    for other in ([*chosen, {"facilityId": "new", "name": "Added"}], chosen[:1], [{**chosen[0], "name": "x"}, chosen[1]]):
        assert send(eid, signature, other).json()["detail"]["code"] == "facility_list_changed"  # not what the server has
    assert [f["name"] for f in facilities_of(eid)] == ["Kent Cannery", "Typed in by hand"]  # nothing taken over yet
    done = send(eid, signature, chosen)
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "accepted" and len(done.json()["facilities"]) == 2
    now = call("GET", f"{BASE}/{eid}", "a_member").json()
    assert done.json()["facilities_rev"] == now["facilities_rev"]  # the page's next save is made from it
    assert [(f["facilityId"], f["name"]) for f in facilities_of(eid)] == [
        ("F1", "Kent Cannery"), (chosen[1]["facilityId"], "Kent Plant")]
    assert listing(eid)["state"] == "accepted"


def exclusion(eid: str) -> dict[str, Any]:
    return next(f for f in review(eid).json()["fields"] if f["field_id"] == "exclusion:boundary")


def test_an_out_of_scope_facility_is_named_with_its_reason_in_the_boundary_exclusions() -> None:
    from backend.app.services import methodology_known as known

    eid = create()["id"]
    assert exclusion(eid)["suggestion"]["value"] == "Reno Depot (sold 2024)"
    assert act(eid, "exclusion:boundary", "accept").status_code == 200
    assert [e["name"] for e in listing(eid)["excluded"]] == ["Reno Depot"]
    assert "boundary:entities" not in known.from_setup({"settings": {"facilities": [{"name": "Kent"}]}})


def test_a_facility_the_decided_exclusions_do_not_name_stays_in_the_list() -> None:
    eid = create()["id"]
    suggest(eid, "exclusion:boundary", {**SUGGESTION, "value": "Leased warehouses"})  # the AI's, or a reviewer's own words
    for _ in ("suggested", "accepted"):
        found = listing(eid)
        assert found["excluded"] == [] and [f["name"] for f in found["facilities"]] == ["Kent Cannery", "Kent Plant", "Reno Depot"]
        assert act(eid, "exclusion:boundary", "accept").status_code in (200, 409)


def test_a_rejected_exclusions_item_names_nobody_so_every_facility_stays_in_the_list() -> None:
    eid = create()["id"]
    assert [e["name"] for e in listing(eid)["excluded"]] == ["Reno Depot"]
    assert act(eid, "exclusion:boundary", "reject", {"reason": "Reno is ours"}).status_code == 200
    found = listing(eid)
    assert found["excluded"] == [] and [f["name"] for f in found["facilities"]] == ["Kent Cannery", "Kent Plant", "Reno Depot"]


def chosen_of(eid: str) -> tuple[str, list[dict[str, Any]]]:
    found = listing(eid)
    return found["signature"], [{k: v for k, v in f.items() if k != "source"} for f in found["facilities"]]


def patch(eid: str, made_from: str | None = None, token: str = "a_member", **settings: Any) -> Any:
    """A save of the page's whole settings with its facility changes, made from the box as it is now or as given."""

    current = call("GET", f"{BASE}/{eid}", "a_member").json()
    page = {k: v for k, v in current["settings"].items() if k not in ("facilities", "facilityDraft")}
    return call("PATCH", f"{BASE}/{eid}", token, {"settings": {**page, **settings},
                                                  "facilities_rev": made_from or current["facilities_rev"]})


def rev(eid: str) -> str:
    return str(call("GET", f"{BASE}/{eid}", "a_member").json()["facilities_rev"])


def saved(done: Any) -> dict[str, Any]:
    assert done.status_code == 200, done.text
    assert done.json()["facilities_not_saved"] is None
    return done.json()["settings"]


def refused(done: Any) -> None:
    assert done.status_code == 200, done.text
    assert done.json()["facilities_not_saved"] == facility_list.NOT_SAVED


def accepted(settings: dict[str, Any] | None = None) -> str:
    eid = create(settings=settings or {"facilities": [{"facilityId": "F1", "name": "Kent"}]})["id"]
    approach(eid, "Operational Control")
    done = send(eid, *chosen_of(eid))
    assert done.status_code == 200, done.text
    assert done.json()["accepted_list"] == call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]["facilityList"]
    return eid


def shares_state(eid: str) -> str:
    return review(eid).json()["facility_shares"]["state"]


@pytest.mark.parametrize("is_accepted", [True, False])
@pytest.mark.parametrize("token", ["a_member", "a_admin"])
def test_a_change_made_from_an_older_version_is_refused_for_anyone(is_accepted: bool, token: str) -> None:
    eid = accepted() if is_accepted else create(settings={"facilities": [{"facilityId": "F1", "name": "Kent"}]})["id"]
    first, before = rev(eid), facilities_of(eid)
    now = saved(patch(eid, first, facilities=[{**before[0], "sharePct": 0}, *before[1:]]))["facilities"]
    refused(patch(eid, first, token, facilities=[{**before[0], "name": "Other"}, *before[1:]]))  # the second tab
    signature, chosen = chosen_of(eid)
    refused(patch(eid, first, token, facilityDraft={"signature": signature, "facilities": chosen[:1]}))
    assert facilities_of(eid) == now
    # A page that does not say which version it has (one from before this) changes nothing either.
    current = call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]
    refused(call("PATCH", f"{BASE}/{eid}", token, {"settings": {**current, "facilities": []}}))
    assert facilities_of(eid) == now


def test_a_second_tab_cannot_replace_the_saved_edits_of_a_waiting_list() -> None:
    eid = create()["id"]
    signature, chosen = chosen_of(eid)
    first = rev(eid)
    draft = {"signature": signature, "facilities": [{**chosen[0], "sharePct": 0}, chosen[1]]}
    saved(patch(eid, first, facilityDraft=draft))
    refused(patch(eid, first, facilityDraft={"signature": signature, "facilities": chosen[:1]}))
    out = patch(eid, first, "a_admin", assuranceLevel="Limited")  # an unrelated save goes through and keeps them
    assert saved(out)["facilityDraft"] == draft and out.json()["settings"]["assuranceLevel"] == "Limited"


OURS = [{"facilityId": "F1", "name": "Kent", "sharePct": 60}]
THEIRS = [{"facilityId": "F1", "name": "Kent", "sharePct": 75}]


def while_someone_saves(eid: str, facilities: list[dict[str, Any]], method: str, path: str, body: dict[str, Any]) -> Any:
    """The answer to a request sent while someone else's save of the facilities is under way: it is committed after it."""

    import asyncpg

    async def run() -> Any:
        other = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        try:
            tx = other.transaction()
            await tx.start()
            await other.execute("UPDATE engagements SET settings = jsonb_set(settings, '{facilities}', $2::jsonb) WHERE id = $1::uuid",
                                eid, json.dumps(facilities))
            ours = asyncio.ensure_future(_call(method, f"{BASE}/{eid}{path}", "a_member", body))
            await asyncio.sleep(1.5)
            assert not ours.done()
            await tx.commit()
            return await asyncio.wait_for(ours, 20)
        finally:
            await other.close()

    return asyncio.run(run())


def test_a_save_and_an_accept_wait_for_a_save_under_way_and_then_see_it() -> None:
    eid = accepted({})
    before = facilities_of(eid)
    saved(patch(eid, facilities=OURS))
    refused(while_someone_saves(eid, THEIRS, "PATCH", "", {"settings": {"facilities": before}, "facilities_rev": rev(eid)}))
    assert facilities_of(eid) == THEIRS
    done = while_someone_saves(eid, OURS, "POST", "/methodology-review/facility-shares/accept", {"signature": "", "facilities": THEIRS})
    assert done.json()["detail"]["code"] == "facility_list_changed" and facilities_of(eid) == OURS
    assert shares_state(eid) == "pending"


def test_an_accept_makes_every_older_page_older() -> None:
    eid = create(settings={"facilities": [{"facilityId": "F1", "name": "Kent Cannery"}]})["id"]
    first = rev(eid)
    approach(eid, "Operational Control")
    signature, chosen = chosen_of(eid)
    assert send(eid, signature, chosen).status_code == 200
    kept = facilities_of(eid)
    refused(patch(eid, first, facilities=[]))
    refused(patch(eid, first, facilityDraft={"signature": signature, "facilities": chosen[:1]}))
    assert facilities_of(eid) == kept and listing(eid)["state"] == "accepted"


def test_an_edit_of_an_accepted_list_clears_the_accept_and_keeps_what_is_not_shown() -> None:
    eid = create(settings={})["id"]
    approach(eid, "Operational Control")
    signature, chosen = chosen_of(eid)
    full = {**chosen[0], "address": "12 Dock Rd", "gridRegion": "NWPP", "accountNumbers": ["4417-2290"], "meterNumbers": ["M-8823"]}
    saved(patch(eid, facilityDraft={"signature": signature, "facilities": [full, chosen[1]]}))
    assert send(eid, signature, [full, chosen[1]]).status_code == 200 and shares_state(eid) == "accepted"
    for edited in ([{**full, "name": "Kent Main"}, chosen[1]],
                   [{**full, "name": "Kent Main"}, chosen[1], {"facilityId": "new-1", "name": "Troy", "added": True}],
                   [{**full, "name": "Kent Main"}, {"facilityId": "new-1", "name": "Troy", "added": True}]):
        assert saved(patch(eid, facilities=edited))["facilities"] == edited
        assert shares_state(eid) == "pending" and listing(eid)["state"] == "accepted"
        assert send(eid, "", chosen).json()["detail"]["code"] == "facility_list_changed"  # not what the page of another shows
        assert send(eid, "", edited).status_code == 200 and shares_state(eid) == "accepted"
    assert saved(patch(eid, facilities=[]))["facilities"] == []


def documents_now(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    doc = SimpleNamespace(document_id="d1", document={"file_name": "Facility list.pdf"}, slots=[],
                          canonical_type_id="CT-GHG-FACSRCLIST", records=[listed(n) for n in names])

    async def loaded(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(api, "_loaded", loaded)
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: [])


@pytest.mark.parametrize("before_accept", [True, False])
def test_what_the_reviewer_did_survives_a_new_document(monkeypatch: pytest.MonkeyPatch, before_accept: bool) -> None:
    eid = create(settings={})["id"] if before_accept else accepted({})
    signature, chosen = chosen_of(eid)
    mine = [{**chosen[0], "name": "Kent Main", "gridRegion": "NWPP"}, {"facilityId": "new-1", "name": "Troy", "added": True}]
    if before_accept:
        saved(patch(eid, facilityDraft={"signature": signature, "facilities": mine, "removed": ["kent plant"]}))
    else:
        saved(patch(eid, facilities=mine))
    documents_now(monkeypatch, "Kent Cannery", "Kent Plant", "Boston")
    found = listing(eid)
    assert found["state"] == "pending" and [f["name"] for f in found["facilities"]] == ["Kent Main", "Boston", "Troy"]
    assert found["facilities"][0]["gridRegion"] == "NWPP" and found["facilities"][0]["facilityId"] == chosen[0]["facilityId"]
    approach(eid, "Financial Control")
    assert send(eid, *chosen_of(eid)).status_code == 200
    documents_now(monkeypatch, "Kent Cannery", "Kent Plant", "Boston", "Dover")  # and the one after it
    assert [f["name"] for f in listing(eid)["facilities"]] == ["Kent Main", "Boston", "Dover", "Troy"]


def test_an_accepted_facility_the_documents_drop_stays_until_removed_and_a_hand_added_one_is_not_excluded(
        monkeypatch: pytest.MonkeyPatch) -> None:
    eid = accepted({})
    saved(patch(eid, facilities=[*facilities_of(eid), {"facilityId": "new-1", "name": "Reno Depot", "added": True}]))
    documents_now(monkeypatch, "Kent Cannery", "Boston")
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: [RENO])
    signature, chosen = chosen_of(eid)
    assert listing(eid)["excluded"] == [] and not (exclusion(eid)["suggestion"] or {}).get("value")
    assert [f["name"] for f in chosen] == ["Kent Cannery", "Boston", "Reno Depot", "Kent Plant"]
    assert send(eid, signature, chosen).status_code == 200
    assert [f["name"] for f in facilities_of(eid)] == [f["name"] for f in chosen]
    saved(patch(eid, facilities=[f for f in facilities_of(eid) if f["name"] != "Kent Plant"]))
    documents_now(monkeypatch, "Kent Cannery", "Boston", "Dover")
    assert [f["name"] for f in listing(eid)["facilities"]] == ["Kent Cannery", "Boston", "Dover", "Reno Depot"]


def test_a_document_value_a_save_would_refuse_is_not_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    eid = create()["id"]
    approach(eid, "Operational Control")
    bad = facility_tables.row_of("Lodi", {"document_id": "d1", "file_name": "x.xlsx", "quote": "Lodi"}, accounts=["no digits"])
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: [bad])
    before = facilities_of(eid)
    assert send(eid, *chosen_of(eid)).status_code == 422 and facilities_of(eid) == before


def test_a_facility_with_no_name_is_not_accepted() -> None:
    eid = accepted({})
    edited = [*facilities_of(eid), {"facilityId": "new-1", "name": "", "added": True}]
    saved(patch(eid, facilities=edited))
    assert send(eid, "", edited).json()["detail"] == "Every facility needs a name."


def test_a_joint_venture_share_changed_in_the_document_can_be_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    def rows(jv: float) -> list[dict[str, Any]]:
        return [facility_tables.row_of("Stockton", {"document_id": "d1", "file_name": "W.xlsx", "quote": "Stockton"}, jv=jv)]

    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: rows(50.0))
    eid = create()["id"]
    approach(eid, "Financial Control")
    signature, chosen = chosen_of(eid)
    chosen[2]["controlShare"] = {"approach": "Financial Control", "pct": 50}
    saved(patch(eid, facilityDraft={"signature": signature, "facilities": chosen}))
    assert send(eid, signature, chosen).status_code == 200
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: rows(40.0))
    signature, chosen = chosen_of(eid)
    assert send(eid, signature, chosen).status_code == 200
    assert facilities_of(eid)[2]["controlShare"]["pct"] == facilities_of(eid)[2]["jointVenturePct"] == 40


def test_a_new_engagement_cannot_claim_an_accepted_list() -> None:
    made = create(settings={"facilityList": {"signature": "s"}, "facilities": []})
    assert "facilityList" not in made["settings"]


def test_the_accepted_list_stands_when_the_documents_are_gone_or_cannot_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    eid = accepted()

    async def none(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[])

    async def unreadable(db: Any, engagement: Any, user: Any) -> Any:
        return None

    for loaded in (none, unreadable):
        monkeypatch.setattr(api, "_loaded", loaded)
        assert listing(eid)["state"] == "accepted"
    fresh = create()["id"]
    assert listing(fresh)["state"] == "none"


def test_a_workbook_that_cannot_be_read_is_counted_and_does_not_reopen_the_list(monkeypatch: pytest.MonkeyPatch) -> None:
    eid = accepted()
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: None)
    found = listing(eid)
    assert found["state"] == "accepted" and found["blocked_by"] == ["Facility list.pdf"] and not found["unread_documents"]


def test_a_workbook_a_reviewer_moved_to_the_summary_documents_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services.calculation_lines import BLOCK_SUMMARY, BLOCK_UNASSIGNED, Slot

    row = facility_tables.row_of("Stockton", {"document_id": "d2", "file_name": "Facility list.xlsx", "quote": "Stockton"})
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: [row])
    for target, names in ((BLOCK_SUMMARY, ["Stockton"]), (BLOCK_UNASSIGNED, [])):
        doc = SimpleNamespace(document_id="d2", document={"file_name": "Facility list.xlsx"}, canonical_type_id="",
                              records=[], slots=[Slot(target)])

        async def loaded(db: Any, engagement: Any, user: Any, doc: Any = doc) -> Any:
            return SimpleNamespace(docs=[doc])

        monkeypatch.setattr(api, "_loaded", loaded)
        assert [f["name"] for f in listing(create()["id"])["facilities"]] == names


def test_two_sites_with_one_name_are_accepted_and_a_row_that_is_unread_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[bool] = []

    def rows(document: Any, inventory: Any, is_list: bool, ghg_workbook: bool = False) -> list[dict[str, Any]]:
        asked.append(is_list)
        source = {"document_id": "d1", "file_name": "Sites.xlsx", "quote": "Warehouse"}
        return [facility_tables.row_of("Warehouse", source, address="1 A St"), facility_tables.row_of("Warehouse", source, address="2 B St"),
                RENO, facility_tables.unread_row("As of Right Mall", source)]

    monkeypatch.setattr(api, "_workbook_rows", rows)
    eid = create()["id"]
    approach(eid, "Operational Control")
    found = listing(eid)
    assert set(asked) == {True} and found["excluded"] == []  # typed as the facility list: every row of it is read or named
    assert (found["unread"], found["unread_rows"]) == (1, [{"file_name": "Sites.xlsx", "count": 1, "rows": ["As of Right Mall"]}])
    signature, chosen = chosen_of(eid)
    chosen[-1]["controlShare"] = {"approach": "Operational Control", "pct": 0}
    names = [f["name"] for f in chosen]
    assert {"Warehouse (1 A St)", "Warehouse (2 B St)"} < set(names) and len({f["facilityId"] for f in chosen}) == len(chosen)
    saved(patch(eid, facilityDraft={"signature": signature, "facilities": chosen}))
    assert send(eid, signature, chosen).status_code == 200 and [f["name"] for f in facilities_of(eid)] == names
    again = listing(eid)
    assert again["state"] == "accepted" and [f["facilityId"] for f in again["facilities"]] == [f["facilityId"] for f in chosen]


def test_a_damaged_workbook_is_unread_and_not_an_empty_one(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    path = tmp_path / "list.xlsx"
    path.write_bytes(b"not a workbook")
    storage = SimpleNamespace(resolve_storage_uri=lambda uri: path, is_owned_by=lambda uri, org: True)
    monkeypatch.setattr(api.documents_api, "current_upload_service", lambda: SimpleNamespace(storage_service=storage))
    assert api._workbook_rows({"document_id": "d", "storage_uri": "local://x", "mime_type": None}, facility_tables.Inventory()) is None


def many(count: int) -> list[Any]:
    return [listed(f"Riverside Distribution Center {i}") for i in range(count)]


def test_500_facilities_with_numbers_are_accepted_and_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = SimpleNamespace(document_id="d1", document={"file_name": "Facility list.pdf"}, slots=[],
                          canonical_type_id="CT-GHG-FACSRCLIST", records=many(500))

    async def loaded(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(api, "_loaded", loaded)
    eid = create()["id"]
    approach(eid, "Operational Control")
    signature, chosen = chosen_of(eid)
    full = [{**f, "address": f"{i} Industrial Parkway, Springfield, IL 62701", "gridRegion": "SRMW", "sharePct": 100,
             "accountNumbers": [f"4417-2290-{i}-{n}" for n in range(4)],
             "meterNumbers": [f"M-88231-{i}-{n}" for n in range(4)]} for i, f in enumerate(chosen)]
    assert patch(eid, facilityDraft={"signature": signature, "facilities": full}).status_code == 200
    assert send(eid, signature, full).status_code == 200
    assert len(facilities_of(eid)) == 500
    # The rest of the settings has its 64 KB to itself.
    assert patch(eid, scopeBoundaryStatement="y" * 60000).status_code == 200
    assert patch(eid, scopeBoundaryStatement="y" * 70000).json()["detail"] == "settings_too_large"


def test_a_draft_is_checked_and_has_its_own_cap() -> None:
    eid = create()["id"]
    assert patch(eid, facilityDraft={"facilities": []}).status_code == 422
    assert patch(eid, facilityDraft={"signature": "s", "facilities": [{"name": "A", "sharePct": 200}]}).status_code == 422
    big = [{"facilityId": f"f{i}", "name": "n", "address": "x" * 500} for i in range(1000)]  # over 500 KB
    large = patch(eid, facilityDraft={"signature": "s", "facilities": big})
    assert patch(eid, facilityDraft={"signature": "s", "facilities": [], "removed": [1]}).status_code == 422
    assert large.status_code == 422 and large.json()["detail"]["code"] == "facility_list_too_large"


def test_an_accept_with_a_stale_signature_or_a_share_the_approach_does_not_allow_is_refused() -> None:
    eid = create(settings={})["id"]
    approach(eid, "Operational Control")
    signature, chosen = chosen_of(eid)
    assert send(eid, "stale", chosen).json()["detail"]["code"] == "facility_list_changed"
    halved = [{**chosen[0], "controlShare": {"approach": "Operational Control", "pct": 50}}, chosen[1]]
    saved(patch(eid, facilityDraft={"signature": signature, "facilities": halved}))
    half = send(eid, signature, halved)
    assert half.status_code == 409 and half.json()["detail"]["code"] == "facility_share_not_allowed"
    assert facilities_of(eid) == []
    saved(patch(eid, facilityDraft={"signature": signature, "facilities": chosen}))
    assert send(eid, signature, chosen).status_code == 200
    assert send(eid, *chosen_of(eid)).status_code == 200 and send(eid, "", chosen[:1]).json()["detail"]["code"] == "facility_list_changed"  # not the list


# --- one name at several addresses, from the file through Accept --------------------------------------------------------
def workbook(monkeypatch: pytest.MonkeyPatch, *rows: list[str]) -> None:
    documents_now(monkeypatch)
    entries = facility_tables.from_grid(grid({"Sites": [["Site", "Address", "City", "State"], *rows]}), "d1", "Sites.xlsx", is_list=True)
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: entries)


KENT_SITE, RENO_SITE = ["Warehouse", "12 Dock Rd", "Kent", "WA"], ["Warehouse", "12 Dock Rd", "Reno", "NV"]
AT_KENT, AT_RENO = "Warehouse (12 Dock Rd, Kent, WA)", "Warehouse (12 Dock Rd, Reno, NV)"


def accept_now(eid: str) -> dict[str, dict[str, Any]]:
    done = send(eid, *chosen_of(eid))
    assert done.status_code == 200, done.text
    return {f["name"]: f for f in facilities_of(eid)}


def with_region_and_share(eid: str) -> dict[str, Any]:
    """The one accepted facility, with a region and a share of the reviewer's, accepted again."""

    saved(patch(eid, facilities=[{**facilities_of(eid)[0], "gridRegion": "NWPP", "controlShare": {"approach": "Operational Control", "pct": 0}}]))
    assert send(eid, None, facilities_of(eid)).status_code == 200
    return facilities_of(eid)[0]


def test_sites_in_two_cities_are_two_accepted_facilities(monkeypatch: pytest.MonkeyPatch) -> None:
    workbook(monkeypatch, KENT_SITE, RENO_SITE)
    eid = create()["id"]
    approach(eid, "Operational Control")
    now = accept_now(eid)
    assert list(now) == [AT_KENT, AT_RENO] and len({f["facilityId"] for f in now.values()}) == 2
    assert listing(eid)["state"] == "accepted"


@pytest.mark.parametrize("both", [True, False])
def test_a_new_list_never_gives_a_site_the_id_the_share_or_the_region_of_another(monkeypatch: pytest.MonkeyPatch, both: bool) -> None:
    workbook(monkeypatch, KENT_SITE)
    eid = create()["id"]
    approach(eid, "Operational Control")
    assert list(accept_now(eid)) == ["Warehouse"]  # a name of its own stays as written
    kent = with_region_and_share(eid)
    workbook(monkeypatch, RENO_SITE, *([KENT_SITE] if both else []))
    now = accept_now(eid)
    assert set(now) == {AT_KENT, AT_RENO}  # the accepted site stays, whether the new list has it or not
    assert {k: now[AT_KENT].get(k) for k in ("facilityId", "gridRegion", "controlShare")} == {k: kent[k] for k in ("facilityId", "gridRegion", "controlShare")}
    assert now[AT_RENO]["facilityId"] != kent["facilityId"] and not {"gridRegion", "controlShare"} & set(now[AT_RENO])


def test_a_removed_site_does_not_come_back_under_the_id_of_another(monkeypatch: pytest.MonkeyPatch) -> None:
    workbook(monkeypatch, KENT_SITE, RENO_SITE)
    eid = create()["id"]
    approach(eid, "Operational Control")
    before = accept_now(eid)
    saved(patch(eid, facilities=[before[AT_KENT]]))
    workbook(monkeypatch, RENO_SITE, KENT_SITE, ["Troy", "1 A St", "Troy", "NY"])
    found = listing(eid)
    assert [(f["name"], f["facilityId"]) for f in found["facilities"]][0] == (AT_KENT, before[AT_KENT]["facilityId"])
    assert [f["name"] for f in found["facilities"]] == [AT_KENT, "Troy"] and found["removed"] == ["warehouse @@ 12 dock rd, reno, nv"]
    workbook(monkeypatch, ["Warehouse", "7 Elm St", "Boise", "ID"])  # another site of that name is not the removed one
    assert not {f["facilityId"] for f in listing(eid)["facilities"] if "Boise" in f["name"]} & {f["facilityId"] for f in before.values()}


def figures(eid: str, *bills: tuple[str, str, dict[str, Any]]) -> dict[str, float]:
    """The Scope 2 figure of each facility, by its id, with these bills placed on the stored list: (facility id, type, record).
    A facility with none must be asked about."""

    store = FakeStore()
    for i, (_, kind, record) in enumerate(bills):
        store.add_document(f"B{i}", kind, [record])
    settings = call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]
    result = _service(store).recalculate(_engagement(**settings), _own, {f"B{i}": {"facilityId": f} for i, (f, _, _) in enumerate(bills)})
    out = {line["facility_id"]: round(line["results"]["total_co2e_t"], 2) for line in result["calculation_lines"] if line["results"]}
    assert {f for f, _, _ in bills} - {f for f, t in out.items() if t} == {n["key"] for n in result["needs_input"]}
    return {f: t for f, t in out.items() if t}


def steam(klb: float) -> dict[str, Any]:
    return {"energy_type": ("steam", None), "activity_quantity": (klb, "klb"), "activity_unit": ("klb", None), "facility_name": ("Warehouse", None),
            "service_period_start": ("2025-01-01", None), "service_period_end": ("2025-01-31", None)}


def test_a_mailing_address_never_sets_the_grid_region(monkeypatch: pytest.MonkeyPatch) -> None:
    documents_now(monkeypatch)
    rows = [["Site", "Address", "Mailing address"], ["Kent", "1 A St, Kent, WA 98032", "500 HQ Way, St Louis, MO 63101"]]
    entries = facility_tables.from_grid(grid({"Sites": rows}), "d1", "Sites.xlsx", is_list=True)
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: entries)
    eid = create()["id"]
    approach(eid, "Operational Control")
    kent = accept_now(eid)["Kent"]
    assert kent["address"] == "1 A St, Kent, WA 98032"
    assert figures(eid, (kent["facilityId"], "CT-S2-ELEC", _elec(1000, "Kent", "1 A St, Kent, WA 98032"))) == {kent["facilityId"]: 288.18}


@pytest.mark.parametrize("saved_by", ["id", "name"])
def test_steam_stays_with_its_site_when_a_new_list_names_another(monkeypatch: pytest.MonkeyPatch, saved_by: str) -> None:
    workbook(monkeypatch, KENT_SITE)
    kent = "facility-warehouse"
    key = kent if saved_by == "id" else "Warehouse"  # by name only in what was stored before
    inputs = {"steam_heat_content": {key: 1100}, "grid_regions": {key: "NWPP"}}
    eid = create(settings={"recalculation": inputs} if saved_by == "name" else {})["id"]
    approach(eid, "Operational Control")
    assert accept_now(eid)["Warehouse"]["facilityId"] == kent
    assert saved(patch(eid, recalculation=inputs))["recalculation"] == inputs
    before = figures(eid, (kent, "CT-S2-THERMAL", steam(1000)))
    assert before == {kent: 73.04}
    workbook(monkeypatch, RENO_SITE, KENT_SITE)
    done = send(eid, *chosen_of(eid))
    assert done.json()["recalculation"] == {"steam_heat_content": {kent: 1100}, "grid_regions": {kent: "NWPP"}}  # the page takes it over
    now = {f["name"]: f for f in facilities_of(eid)}
    assert now[AT_KENT]["gridRegion"] == "NWPP" and "gridRegion" not in now[AT_RENO]
    reno = now[AT_RENO]["facilityId"]
    assert figures(eid, (reno, "CT-S2-THERMAL", steam(1000)), (kent, "CT-S2-THERMAL", steam(1000))) == before  # Reno's is asked for
    # Kent is removed: what was saved for it goes with it, never to the site that is left
    saved(patch(eid, facilities=[now[AT_RENO]]))
    assert figures(eid, (reno, "CT-S2-THERMAL", steam(1000))) == {}


@pytest.mark.parametrize("value", [1100, 1150])  # the old page's autosave, and one that changes the value
@pytest.mark.parametrize("saved_by", ["id", "name"])
def test_a_page_opened_before_the_list_changed_never_gives_its_value_to_another_site(
        monkeypatch: pytest.MonkeyPatch, saved_by: str, value: int) -> None:
    documents_now(monkeypatch)
    key = "facility-warehouse" if saved_by == "id" else "Warehouse"
    eid = create(settings={"facilities": [{"facilityId": "facility-warehouse", "name": "Warehouse", "added": True}],
                           "recalculation": {"steam_heat_content": {key: 1100}, "grid_regions": {key: "NWPP"}}})["id"]
    old = {"steam_heat_content": {key: value, "Truro": 1000}, "grid_regions": {key: "NWPP", "Truro": "NEWE"}}  # Truro: on a bill only
    assert saved(patch(eid, recalculation=old))["recalculation"] == old  # a name may be saved again while it is stored
    page = call("GET", f"{BASE}/{eid}", "a_member").json()

    def save_old_page() -> dict[str, Any]:
        sent = {k: v for k, v in page["settings"].items() if k not in ("facilities", "facilityDraft")}
        done = call("PATCH", f"{BASE}/{eid}", "a_member", {"settings": sent, "facilities_rev": page["facilities_rev"]})
        return dict(saved(done)["recalculation"])

    new = {"facilityId": "facility-new", "name": "Warehouse", "added": True}
    # renamed, and another site typed in under the old name
    saved(patch(eid, facilities=[{**facilities_of(eid)[0], "name": "Kent WH"}, new]))
    now = save_old_page()
    kept = {"facility-warehouse"}  # what is stored for the site stays its own, and the new one is asked
    assert set(now["steam_heat_content"]) == set(now["grid_regions"]) == {*kept, "Truro"}
    assert set(figures(eid, ("facility-new", "CT-S2-THERMAL", steam(1000)), ("facility-warehouse", "CT-S2-THERMAL", steam(1000)))) == kept
    # the first removed: neither its name nor its id comes back
    saved(patch(eid, facilities=[new]))
    now = save_old_page()
    assert set(now["steam_heat_content"]) == set(now["grid_regions"]) == {"Truro"}
    assert figures(eid, ("facility-new", "CT-S2-THERMAL", steam(1000))) == {}


@pytest.mark.parametrize("order", ["ABC", "BAC", "CBA", "CAB"])
def test_steam_of_three_typed_sites_stays_when_a_list_is_accepted_and_the_first_is_removed(monkeypatch: pytest.MonkeyPatch, order: str) -> None:
    documents_now(monkeypatch)
    rows = facility_tables.from_grid(grid({"Sites": [["Site"], ["Warehouse"], ["Troy"]]}), "d1", "Sites.xlsx", is_list=True)
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: rows)
    klb, btu = {"A": 1000, "B": 5000, "C": 2000}, {"A": 1000, "B": 1200, "C": 1100}
    eid = create(settings={"facilities": [{"facilityId": f, "name": "Warehouse", "added": True} for f in order],
                           "recalculation": {"steam_heat_content": btu}})["id"]
    approach(eid, "Operational Control")
    right = {f: round(klb[f] * btu[f] / 1000 * 464.79 / 7000, 2) for f in order}
    bills = {f: (f, "CT-S2-THERMAL", steam(klb[f])) for f in order}
    assert figures(eid, *bills.values()) == pytest.approx(right, abs=0.011)
    assert send(eid, *chosen_of(eid)).status_code == 200
    assert {"A", "B", "C"} < {f["facilityId"] for f in facilities_of(eid)}  # the list's own Warehouse could be any of them
    assert figures(eid, *bills.values()) == pytest.approx(right, abs=0.011)
    saved(patch(eid, facilities=[f for f in facilities_of(eid) if f["facilityId"] != order[0]]))
    assert figures(eid, *(bills[f] for f in order[1:])) == pytest.approx({f: right[f] for f in order[1:]}, abs=0.011)


def test_a_list_with_a_line_that_could_be_a_site_says_so_and_can_be_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    workbook(monkeypatch, KENT_SITE, ["Total", "", "98032"], ["Warehouse", "", "", ""], ["Quillfern Packaging Troy"])
    eid = create()["id"]
    approach(eid, "Operational Control")
    assert listing(eid)["unread_rows"] == [{"file_name": "Sites.xlsx", "count": 3, "rows": ["Total, 98032", "Warehouse", "Quillfern Packaging Troy"]}]
    assert list(accept_now(eid)) == ["Warehouse"]


@pytest.mark.parametrize("gone", ["renamed", "removed"])
def test_a_page_opened_before_the_list_changed_changes_no_saved_input_of_a_facility(monkeypatch: pytest.MonkeyPatch, gone: str) -> None:
    """It holds a value under a name no facility has any more: that name's next site must be asked, not given the value."""

    documents_now(monkeypatch)
    kent, depot = ({"facilityId": f"facility-{n.lower()}", "name": n, "added": True} for n in ("Kent", "Depot"))
    eid = create(settings={"facilities": [kent, depot], "recalculation": {
        "steam_heat_content": {"Depot": 1100}, "grid_regions": {"Kent": "SRMW"}}})["id"]
    page = call("GET", f"{BASE}/{eid}", "a_member").json()
    assert page["settings"]["recalculation"]["steam_heat_content"] == {"Depot": 1100}
    saved(patch(eid, facilities=[kent, *([{**depot, "name": "Depot North"}] if gone == "renamed" else [])]))
    saved(patch(eid, recalculation={"steam_heat_content": {}, "grid_regions": {"facility-kent": "NWPP"}}))  # chosen since
    for made_from in ({"facilities_rev": page["facilities_rev"]}, {}):  # and a page that names no version
        sent = {**{k: v for k, v in page["settings"].items() if k != "facilities"}, "assuranceLevel": f"L{len(made_from)}"}
        sent["recalculation"] = {**sent["recalculation"], "fuel_choices": {"diesel": "diesel"}}
        now = saved(call("PATCH", f"{BASE}/{eid}", "a_member", {"settings": sent, **made_from}))
        assert now["recalculation"]["grid_regions"] == {"facility-kent": "NWPP"} and not now["recalculation"]["steam_heat_content"]
        assert now["assuranceLevel"] == f"L{len(made_from)}" and now["recalculation"]["fuel_choices"] == {"diesel": "diesel"}
    new = {"facilityId": "facility-new", "name": "Depot", "added": True}
    saved(patch(eid, facilities=[*facilities_of(eid), new]))
    assert figures(eid, ("facility-new", "CT-S2-THERMAL", steam(1000))) == {}


@pytest.mark.parametrize("documents_say", ["entity rows", "only a facility that is out"])
@pytest.mark.parametrize("before", ["never accepted", "accepted before the lists"])
def test_a_facility_in_use_is_never_dropped_when_no_document_lists_facilities(
        monkeypatch: pytest.MonkeyPatch, documents_say: str, before: str) -> None:
    """The present facilities stay, editable, with one Accept, and so do their bills' figures."""

    out = documents_say == "only a facility that is out"
    documents_now(monkeypatch)
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory, is_list, ghg_workbook=False: [RENO] if out else [])
    held = [{"facilityId": "F1", "name": "Kent Cannery", "gridRegion": "NWPP"}, {"facilityId": "F9", "name": "Hill Office", "gridRegion": "NWPP"},
            {"facilityId": "F10", "name": "Troy", "gridRegion": "NYUP", "added": True}]
    eid = create(settings={"facilities": held[:1] if before != "never accepted" else held})["id"]
    approach(eid, "Operational Control")
    if before != "never accepted":  # the later two typed in after the shares were accepted
        assert accept(eid).status_code == 200
        saved(patch(eid, facilities=held))
    if not out:
        suggest(eid, "entity:abcdef0123", {**SUGGESTION, "value": {"name": "Acme", "facilities": ["Kent Cannery", "Boston"], "included": "Yes"}})
    bills = [(f["facilityId"], "CT-S2-ELEC", _elec(100, f["name"], "")) for f in held]
    figure = figures(eid, *bills)
    assert set(figure) == {"F1", "F9", "F10"} and all(figure.values())
    found = listing(eid)
    assert found["state"] == "none" and found["facilities"] == []
    assert [e["name"] for e in found["excluded"]] == (["Reno Depot"] if out else [])
    done = send(eid, found["signature"], facilities_of(eid))
    assert done.status_code == 200 and done.json()["state"] == "accepted"
    assert facilities_of(eid) == held and figures(eid, *bills) == figure
    saved(patch(eid, facilities=[{**held[0], "name": "Kent"}, *held[1:]]))  # still editable
    assert shares_state(eid) == "pending" and send(eid, "", facilities_of(eid)).status_code == 200
    assert [f["facilityId"] for f in facilities_of(eid)] == ["F1", "F9", "F10"]


def test_a_kept_facility_stays_when_edits_were_saved_and_the_documents_then_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its share was accepted before the lists and no document names it: it is served without a ``source``, as is one added."""

    documents_now(monkeypatch, "Kent Cannery")
    kept = {"facilityId": "F9", "name": "Salem Works", "gridRegion": "NWPP"}
    eid = create(settings={"facilities": [{"facilityId": "F1", "name": "Kent Cannery"}]})["id"]
    documents_now(monkeypatch)
    approach(eid, "Operational Control")
    saved(patch(eid, facilities=[*facilities_of(eid), kept]))
    assert accept(eid).status_code == 200
    documents_now(monkeypatch, "Kent Cannery")
    signature, chosen = chosen_of(eid)
    assert [f["name"] for f in chosen] == ["Kent Cannery", "Salem Works"]
    added = {"facilityId": "new-1", "name": "Salem Annex", "added": True}
    chosen[1]["gridRegion"] = "RFCE"
    saved(patch(eid, facilityDraft={"signature": signature, "facilities": [*chosen, added]}))
    served = {f["name"]: "source" in f for f in listing(eid)["facilities"]}
    assert served == {"Kent Cannery": True, "Salem Annex": False, "Salem Works": False}
    documents_now(monkeypatch, "Kent Cannery", "Kent Plant")
    signature, chosen = chosen_of(eid)
    assert send(eid, signature, chosen).status_code == 200
    now = {f["name"]: f for f in facilities_of(eid)}
    assert set(now) == {"Kent Cannery", "Kent Plant", "Salem Annex", "Salem Works"}
    assert (now["Salem Works"]["facilityId"], now["Salem Works"]["gridRegion"]) == ("F9", "RFCE")


def inputs_of(eid: str) -> dict[str, Any]:
    held = call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]["recalculation"]
    return {k: held.get(k) for k in ("steam_heat_content", "grid_regions")}


@pytest.mark.parametrize("by", ["the facilities changed", "nothing but the inputs changed"])
def test_a_value_entered_on_an_open_page_is_saved_whatever_a_colleague_changed_meanwhile(monkeypatch: pytest.MonkeyPatch, by: str) -> None:
    documents_now(monkeypatch)
    kent, reno = ({"facilityId": f"facility-{n.lower()}", "name": n, "added": True} for n in ("Kent", "Reno"))
    eid = create(settings={"facilities": [kent, reno], "recalculation": {
        "steam_heat_content": {"facility-kent": 1170.0, "facility-reno": 1000}, "grid_regions": {"facility-kent": "SRMW"}}})["id"]
    tab = call("GET", f"{BASE}/{eid}", "a_member").json()  # tab B opens
    if by == "the facilities changed":
        saved(patch(eid, facilities=[{**kent, "address": "1 A St, Kent, WA 98032"}, reno]))
    # and a colleague changes one input and adds another
    saved(patch(eid, recalculation={"steam_heat_content": {"facility-kent": 1170, "facility-reno": 1050},
                                    "grid_regions": {"facility-kent": "SRMW", "facility-reno": "NWPP"}}))

    def save(**inputs: Any) -> dict[str, Any]:
        sent = {k: v for k, v in tab["settings"].items() if k != "facilities"}
        saved(call("PATCH", f"{BASE}/{eid}", "a_member", {
            "settings": {**sent, "recalculation": {**sent["recalculation"], **inputs}}, "facilities_rev": tab["facilities_rev"]}))
        return inputs_of(eid)

    theirs = {"steam_heat_content": {"facility-kent": 1170, "facility-reno": 1050},
              "grid_regions": {"facility-kent": "SRMW", "facility-reno": "NWPP"}}
    assert save() == theirs  # what tab B only sends back undoes nothing
    now = save(steam_heat_content={"facility-kent": 1200, "facility-reno": 1000}, grid_regions={"facility-kent": "RFCE"})
    assert now == {"steam_heat_content": {"facility-kent": 1200, "facility-reno": 1050},
                   "grid_regions": {"facility-kent": "RFCE", "facility-reno": "NWPP"}}
    assert save(grid_regions={"facility-kent": "RFCE", "facility-reno": "NEWE"})["grid_regions"]["facility-reno"] == "NEWE"  # chosen here


def test_a_page_with_no_version_fills_a_gap_and_replaces_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    documents_now(monkeypatch)
    kent = {"facilityId": "facility-kent", "name": "Kent", "added": True}
    eid = create(settings={"facilities": [kent], "recalculation": {"grid_regions": {"facility-kent": "SRMW"}}})["id"]
    sent = {"recalculation": {"grid_regions": {"facility-kent": "RFCE"}, "steam_heat_content": {"facility-kent": 1200, "facility-gone": 600}}}
    saved(call("PATCH", f"{BASE}/{eid}", "a_member", {"settings": sent}))
    assert inputs_of(eid) == {"grid_regions": {"facility-kent": "SRMW"}, "steam_heat_content": {"facility-kent": 1200}}


def test_an_input_is_removed_only_by_a_page_that_showed_it(monkeypatch: pytest.MonkeyPatch) -> None:
    documents_now(monkeypatch)
    kent = {"facilityId": "facility-kent", "name": "Kent", "added": True}
    eid = create(settings={"facilities": [kent], "recalculation": {"steam_heat_content": {"facility-kent": 1000}}})["id"]
    first = rev(eid)
    saved(patch(eid, recalculation={"steam_heat_content": {"facility-kent": 1100}}))
    saved(patch(eid, first, recalculation={"steam_heat_content": {}}))
    assert inputs_of(eid)["steam_heat_content"] == {"facility-kent": 1100}
    saved(patch(eid, recalculation={"steam_heat_content": {}}))
    assert inputs_of(eid)["steam_heat_content"] == {}


@pytest.mark.parametrize(("field", "mine", "theirs", "newer"), [("steam_heat_content", 1150, 1000, 1050), ("grid_regions", "NWPP", "SRMW", "RFCE")])
def test_a_value_cleared_on_an_open_page_is_removed_whatever_a_colleague_changed_meanwhile(
        monkeypatch: pytest.MonkeyPatch, field: str, mine: Any, theirs: Any, newer: Any) -> None:
    documents_now(monkeypatch)
    reno, boise = ({"facilityId": f"facility-{n.lower()}", "name": n, "added": True} for n in ("Reno", "Boise"))
    eid = create(settings={"facilities": [reno, boise], "recalculation": {field: {"facility-reno": mine, "facility-boise": theirs}}})["id"]
    first = rev(eid)
    saved(patch(eid, facilities=[reno, {**boise, "address": "7 Elm St, Boise, ID 83702"}]))
    saved(patch(eid, recalculation={field: {"facility-reno": mine, "facility-boise": newer}}))
    saved(patch(eid, first, recalculation={field: {"facility-boise": theirs}}))  # Clear on Reno, from the page opened before
    assert inputs_of(eid)[field] == {"facility-boise": newer}
    saved(patch(eid, first, recalculation={field: {}}))  # it never showed Boise's newer value
    assert inputs_of(eid)[field] == {"facility-boise": newer}


def test_an_older_page_cannot_remove_a_value_that_moved_to_the_facilitys_id_and_one_with_no_version_removes_nothing(
        monkeypatch: pytest.MonkeyPatch) -> None:
    documents_now(monkeypatch)
    depot = {"facilityId": "facility-depot", "name": "Depot", "added": True}
    eid = create(settings={"facilities": [depot], "recalculation": {"steam_heat_content": {"Depot": 1100}}})["id"]
    page = call("GET", f"{BASE}/{eid}", "a_member").json()
    saved(patch(eid, facilities=[{**depot, "name": "Depot North"}]))
    for left in ({"Depot": 1100}, {}):
        saved(patch(eid, page["facilities_rev"], recalculation={"steam_heat_content": left}))
        assert inputs_of(eid)["steam_heat_content"] == {"facility-depot": 1100}
    saved(call("PATCH", f"{BASE}/{eid}", "a_member", {"settings": {"recalculation": {"steam_heat_content": {}}}}))
    assert inputs_of(eid)["steam_heat_content"] == {"facility-depot": 1100}


@pytest.mark.parametrize("accepted_before_reports", [True, False])
def test_an_accepted_list_stays_accepted_when_a_report_states_a_grid_region(
        monkeypatch: pytest.MonkeyPatch, accepted_before_reports: bool) -> None:
    """A list accepted before the tables in reports were read (no ``reports`` mark on its shares) stays as it was even when a report
    names a further facility; one accepted since goes back to waiting for that, and never for a grid region."""

    def rows(*names: str, region: str = "", report: bool = False) -> None:
        source = {"document_id": "d2" if report else "d1", "file_name": "Plan.docx", "quote": "x"}
        found = [{**facility_tables.row_of(name, source), **({"region": region} if region else {}),
                  **({"report": True} if report else {})} for name in names]
        monkeypatch.setattr(api, "_workbook_rows", lambda *a, **k: found)

    rows("Kent Cannery")
    eid = create()["id"]
    pending = listing(eid)
    assert all("gridRegion" not in f for f in pending["facilities"])
    approach(eid, "Operational Control")
    assert send(eid, *chosen_of(eid)).status_code == 200
    if accepted_before_reports:
        asyncio.run(_admin("UPDATE engagements SET settings = settings #- '{facilityShares,reports}' WHERE id = $1::uuid", eid))
    stored = facilities_of(eid)
    rows("Kent Cannery", region="NWPP", report=True)
    for _ in ("first load", "reload"):
        assert listing(eid)["state"] == "accepted" and facilities_of(eid) == stored
    rows("Kent Cannery", "Birch Annex", region="NWPP", report=True)
    assert listing(eid)["state"] == ("accepted" if accepted_before_reports else "pending")
    assert facilities_of(eid) == stored
    version = next(b for b in review(eid).json()["boxes"] if b["box"] == "boundary")["version"]
    undone = call("POST", f"{BASE}/{eid}/methodology-review/boxes/boundary/undo-accept", "a_member", {"version": version})
    assert undone.status_code == 200, undone.text
    found = listing(eid)
    assert found["state"] == "pending"
    # only beside the document that states it: Kent Cannery is shown with the list that names it, not with the report
    regions = {f["name"]: f.get("gridRegion") for f in found["facilities"]}
    assert regions["Kent Cannery"] is None and regions["Birch Annex"] == "NWPP"


def test_a_typed_list_accepted_before_report_tables_were_read_does_not_go_back_to_waiting(
        monkeypatch: pytest.MonkeyPatch) -> None:
    found: list[dict[str, Any]] = []
    monkeypatch.setattr(api, "_workbook_rows", lambda *a, **k: found)

    async def loaded(db: Any, engagement: Any, user: Any) -> Any:
        doc = SimpleNamespace(document_id="d2", document={"file_name": "Plan.docx"}, slots=[], records=[],
                              canonical_type_id="CT-GHG-FACSRCLIST")
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(api, "_loaded", loaded)
    eid = create(settings={"facilities": [{"facilityId": "F1", "name": "Typed Depot"}]})["id"]
    approach(eid, "Operational Control")
    assert accept(eid).status_code == 200
    asyncio.run(_admin("UPDATE engagements SET settings = settings #- '{facilityShares,reports}' WHERE id = $1::uuid", eid))
    found.append({**facility_tables.row_of("Birch Annex", {"document_id": "d2", "file_name": "Plan.docx", "quote": "x"}),
                  "report": True})
    assert listing(eid)["state"] == "none" and [f["name"] for f in facilities_of(eid)] == ["Typed Depot"]
    assert accept(eid).status_code == 200  # accepting the same list again leaves it read as before
    assert listing(eid)["state"] == "none"
