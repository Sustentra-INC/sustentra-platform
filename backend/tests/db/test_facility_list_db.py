"""PRO-121: the company's facility list takes over on the box's one Accept, through the API (Postgres RLS). The
documents are a fake: what is read from them is tested in ``tests/services/test_facility_list.py``."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.api import methodology_review as api
from backend.app.services import facility_list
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
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory: [])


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


def chosen_of(eid: str) -> tuple[str, list[dict[str, Any]]]:
    found = listing(eid)
    return found["signature"], [{k: v for k, v in f.items() if k != "source"} for f in found["facilities"]]


def patch(eid: str, **settings: Any) -> Any:
    current = call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]
    return call("PATCH", f"{BASE}/{eid}", "a_member", {"settings": {**current, **settings}})


def test_before_an_accept_a_save_cannot_add_a_facility() -> None:
    old = [{"facilityId": "F1", "name": "Kent Cannery"}]
    eid = create(settings={"facilities": old})["id"]
    added = patch(eid, facilities=[*old, {"facilityId": "F9", "name": "Typed in"}])
    assert added.status_code == 422 and added.json()["detail"]["code"] == "facility_not_listed"
    assert patch(eid, facilities=[]).status_code == 200 and facilities_of(eid) == []


def accepted(settings: dict[str, Any] | None = None) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """An engagement whose list was accepted: its id, its settings before the Accept and after it."""

    eid = create(settings=settings or {"facilities": [{"facilityId": "F1", "name": "Kent"},
                                                      {"facilityId": "F9", "name": "Typed in by hand"}]})["id"]
    approach(eid, "Operational Control")
    before = settings_of(eid)
    done = send(eid, *chosen_of(eid))
    assert done.status_code == 200, done.text
    after = settings_of(eid)
    assert done.json()["accepted_list"] == after["facilityList"]
    return eid, before, after


def settings_of(eid: str) -> dict[str, Any]:
    return call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]


def saved(eid: str, settings: dict[str, Any], token: str = "a_member") -> dict[str, Any]:
    done = call("PATCH", f"{BASE}/{eid}", token, {"settings": settings})
    assert done.status_code == 200, done.text
    return done.json()


def save(eid: str, settings: dict[str, Any]) -> dict[str, Any]:
    return saved(eid, settings)["settings"]


@pytest.mark.parametrize("current", [True, False])
@pytest.mark.parametrize("payload", ["empty", "subset", "added", "renamed", "missing", "no ids"])
def test_no_save_adds_removes_or_renames_an_accepted_facility(payload: str, current: bool) -> None:
    eid, before, after = accepted()
    listed = after["facilities"]
    sent: dict[str, Any] = {**(after if current else before), "assuranceLevel": "Limited"}
    sent["facilities"] = {"empty": [], "subset": listed[:1], "added": [*listed, {"facilityId": "new", "name": "New"}],
                          "renamed": [{**f, "name": "Other", "listKey": "other"} for f in listed], "missing": [],
                          "no ids": [{"name": f["name"]} for f in listed]}[payload]
    if payload == "missing":
        del sent["facilities"]
    answer = saved(eid, sent)
    out = answer["settings"]
    assert answer["facilities_not_saved"] == (None if current or payload == "missing" else facility_list.NOT_SAVED)
    assert out["facilities"] == listed and out["assuranceLevel"] == "Limited"  # the rest of the save goes through
    assert out["facilityList"] == after["facilityList"] and listing(eid)["state"] == "accepted"


def test_a_save_prepared_before_the_accept_cannot_revert_it_even_with_the_same_ids() -> None:
    eid = create(settings={"facilities": [{"facilityId": "F1", "name": "Kent Cannery", "address": "old address",
                                           "accountNumbers": ["1111"]}]})["id"]
    approach(eid, "Operational Control")
    signature, chosen = chosen_of(eid)
    draft = {"signature": signature, "facilities": [{**chosen[0], "address": "draft"}, chosen[1]]}
    stale = {**settings_of(eid), "facilityDraft": draft}
    chosen[0] |= {"address": "12 Dock Rd", "accountNumbers": ["2222"], "sharePct": 0}
    assert send(eid, signature, chosen).status_code == 200
    kept = facilities_of(eid)
    out = save(eid, stale)
    assert out["facilities"] == kept and "facilityDraft" not in out
    assert kept[0]["address"] == "12 Dock Rd" and kept[0]["accountNumbers"] == ["2222"] and kept[0]["sharePct"] == 0


def test_the_fields_of_an_accepted_facility_are_still_edited_by_id() -> None:
    eid, _, after = accepted()
    first, second = after["facilities"]
    edited = {**second, "sharePct": 0, "gridRegion": "NWPP", "accountNumbers": ["4417-2290"], "meterNumbers": ["M-8823"]}
    out = save(eid, {**after, "facilities": [edited, first]})
    assert out["facilities"] == [first, edited]  # matched by id, in the accepted order
    # Only the fields sent change (null clears one), so another reviewer's newer share of the same facility stays.
    cleared = save(eid, {**out, "facilities": [{"facilityId": second["facilityId"], "accountNumbers": None}]})
    assert "accountNumbers" not in cleared["facilities"][1] and cleared["facilities"][1]["sharePct"] == 0


def test_an_unrelated_save_keeps_the_draft_and_a_newer_share() -> None:
    eid = create()["id"]
    page = {k: v for k, v in settings_of(eid).items()}  # a colleague's page, opened before the edits
    signature, chosen = chosen_of(eid)
    saved(eid, {**page, "facilityDraft": {"signature": signature, "facilities": [{**chosen[0], "sharePct": 0}, chosen[1]]}})
    out = saved(eid, {**page, "assuranceLevel": "Limited"}, "a_admin")
    assert out["settings"]["facilityDraft"]["facilities"][0]["sharePct"] == 0 and out["facilities_not_saved"] is None
    # The colleague edits the list without having seen that draft: it stays, and they are told.
    other = saved(eid, {**page, "facilityDraft": {"signature": signature, "facilities": chosen[:1]}}, "a_admin")
    assert other["facilities_not_saved"] == facility_list.NOT_SAVED
    assert len(other["settings"]["facilityDraft"]["facilities"]) == 2


def test_accept_is_refused_when_someone_else_edited_the_list_meanwhile() -> None:
    eid = create(settings={})["id"]
    approach(eid, "Operational Control")
    signature, chosen = chosen_of(eid)
    edited = [{**chosen[0], "sharePct": 0}]
    assert patch(eid, facilityDraft={"signature": signature, "facilities": edited}).status_code == 200
    refused = send(eid, signature, chosen)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "facility_list_changed"
    assert facilities_of(eid) == [] and send(eid, signature, edited).status_code == 200


def test_a_joint_venture_share_changed_in_the_document_can_be_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    def rows(jv: float) -> list[dict[str, Any]]:
        return [facility_list._row("Stockton", {"document_id": "d1", "file_name": "W.xlsx", "quote": "Stockton"}, jv=jv)]

    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory: rows(50.0))
    eid = create()["id"]
    approach(eid, "Financial Control")
    signature, chosen = chosen_of(eid)
    chosen[2]["sharePct"] = 50
    assert send(eid, signature, chosen).status_code == 200
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory: rows(40.0))
    signature, chosen = chosen_of(eid)
    assert send(eid, signature, chosen).status_code == 200
    assert facilities_of(eid)[2]["sharePct"] == facilities_of(eid)[2]["jointVenturePct"] == 40


def test_a_new_engagement_cannot_claim_an_accepted_list() -> None:
    made = create(settings={"facilityList": {"signature": "s"}, "facilities": []})
    assert "facilityList" not in made["settings"]


def test_the_accepted_list_stands_when_the_documents_are_gone_or_cannot_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    eid, _, after = accepted()

    async def none(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[])

    async def unreadable(db: Any, engagement: Any, user: Any) -> Any:
        return None

    for loaded in (none, unreadable):
        monkeypatch.setattr(api, "_loaded", loaded)
        assert listing(eid)["state"] == "accepted"
        assert save(eid, {**after, "facilities": []})["facilities"] == after["facilities"]
    fresh = create()["id"]
    assert listing(fresh)["state"] == "none"


def test_a_workbook_that_cannot_be_read_is_counted_and_does_not_reopen_the_list(monkeypatch: pytest.MonkeyPatch) -> None:
    eid, _, _ = accepted()
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory: None)
    found = listing(eid)
    assert found["state"] == "accepted" and found["blocked_by"] == ["Facility list.pdf"] and not found["unread_documents"]


def test_a_workbook_a_reviewer_moved_to_the_summary_documents_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services.calculation_lines import BLOCK_SUMMARY, BLOCK_UNASSIGNED, Slot

    row = facility_list._row("Stockton", {"document_id": "d2", "file_name": "Facility list.xlsx", "quote": "Stockton"})
    monkeypatch.setattr(api, "_workbook_rows", lambda document, inventory: [row])
    for target, names in ((BLOCK_SUMMARY, ["Stockton"]), (BLOCK_UNASSIGNED, [])):
        doc = SimpleNamespace(document_id="d2", document={"file_name": "Facility list.xlsx"}, canonical_type_id="",
                              records=[], slots=[Slot(target)])

        async def loaded(db: Any, engagement: Any, user: Any, doc: Any = doc) -> Any:
            return SimpleNamespace(docs=[doc])

        monkeypatch.setattr(api, "_loaded", loaded)
        assert [f["name"] for f in listing(create()["id"])["facilities"]] == names


def test_a_damaged_workbook_is_unread_and_not_an_empty_one(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    path = tmp_path / "list.xlsx"
    path.write_bytes(b"not a workbook")
    storage = SimpleNamespace(resolve_storage_uri=lambda uri: path, is_owned_by=lambda uri, org: True)
    monkeypatch.setattr(api.documents_api, "current_upload_service", lambda: SimpleNamespace(storage_service=storage))
    assert api._workbook_rows({"document_id": "d", "storage_uri": "local://x", "mime_type": None}, facility_list.Inventory()) is None


def test_a_draft_edit_survives_a_change_in_the_documents(monkeypatch: pytest.MonkeyPatch) -> None:
    eid = create()["id"]
    signature, chosen = chosen_of(eid)
    draft = {"signature": signature, "facilities": [{**chosen[0], "name": "Kent Main", "gridRegion": "NWPP"}, chosen[1]]}
    assert patch(eid, facilityDraft=draft).status_code == 200
    doc = SimpleNamespace(document_id="d1", document={"file_name": "Facility list.pdf"}, slots=[],
                          canonical_type_id="CT-GHG-FACSRCLIST", records=[listed("Kent Cannery"), listed("Boston")])

    async def loaded(db: Any, engagement: Any, user: Any) -> Any:
        return SimpleNamespace(docs=[doc])

    monkeypatch.setattr(api, "_loaded", loaded)
    found = listing(eid)
    assert found["state"] == "pending" and found["signature"] != signature
    assert [f["name"] for f in found["facilities"]] == ["Kent Main", "Boston"]
    assert found["facilities"][0]["gridRegion"] == "NWPP"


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
    assert listing(eid)["too_large"] is False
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
    refused = patch(eid, facilityDraft={"signature": "s", "facilities": big})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "facility_list_too_large"


def test_an_accept_over_the_limit_a_stale_signature_or_a_share_is_refused() -> None:
    eid = create(settings={})["id"]
    approach(eid, "Operational Control")
    signature, chosen = chosen_of(eid)
    huge = [{**f, "address": "x" * 300000} for f in chosen]
    refused = send(eid, signature, huge)
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "facility_list_too_large"
    assert "Remove" not in refused.json()["detail"]["message"]
    assert send(eid, "stale", chosen).json()["detail"]["code"] == "facility_list_changed"
    half = send(eid, signature, [{**chosen[0], "sharePct": 50}, chosen[1]])
    assert half.status_code == 409 and half.json()["detail"]["code"] == "facility_share_not_allowed"
    assert facilities_of(eid) == []
    assert send(eid, signature, chosen).status_code == 200
    assert send(eid, *chosen_of(eid)).json()["detail"]["code"] == "facility_list_changed"  # nothing waits
