"""Workpaper items (migration 0012): requests, findings and examination states saved per
engagement, through the real app and Postgres RLS. Reuses the engagement test harness.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio

import pytest

from backend.app.api.workpaper_items import ASKS_HAVE_ACTIONS
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_ADMIN,
    A_MEMBER,
    BASE,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)

ASK = {"id": "ask-1", "type": "clarify", "whatIsNeeded": "Confirm the unit · bill p.2 (m³)", "state": "not_yet_sent",
       "raisedByName": "Ann", "raisedByLogin": "member@acme.test", "raisedAt": "2026-10-12T22:00:00Z"}
FINDING = {"id": "finding-1", "sentence": "Factor too low"}


def items(engagement_id: str, token: str = "a_member", kind: str | None = None):  # noqa: ANN201
    suffix = f"?kind={kind}" if kind else ""
    return call("GET", f"{BASE}/{engagement_id}/workpaper-items{suffix}", token)


def save(engagement_id: str, kind: str, key: str, payload: dict, token: str = "a_member"):  # noqa: ANN201
    return call("PUT", f"{BASE}/{engagement_id}/workpaper-items/{kind}/{key}", token, {"payload": payload})


def test_saved_items_come_back_after_a_reload() -> None:
    engagement = create()
    first = save(engagement["id"], "finding", "finding-1", FINDING)
    assert first.status_code == 200, first.text
    save(engagement["id"], "finding", "finding-2", {"id": "finding-2", "sentence": "Unit missing"})
    save(engagement["id"], "examination", "RECALC-scope1_total", {"examinationState": "finding_raised"})

    listed = items(engagement["id"]).json()["items"]
    assert [(i["kind"], i["item_key"]) for i in listed] == [
        ("finding", "finding-1"), ("finding", "finding-2"), ("examination", "RECALC-scope1_total")]
    assert {k: v for k, v in listed[0]["payload"].items() if not k.startswith(("registered", "recorded"))} == FINDING
    assert [i["item_key"] for i in items(engagement["id"], kind="finding").json()["items"]] == [
        "finding-1", "finding-2"]


def test_saving_again_replaces_the_payload_and_keeps_who_created_it() -> None:
    engagement = create()
    save(engagement["id"], "finding", "finding-1", FINDING, token="a_member")
    updated = save(engagement["id"], "finding", "finding-1", {**FINDING, "sentence": "Factor corrected"},
                   token="a_admin").json()
    assert updated["payload"]["sentence"] == "Factor corrected"
    assert updated["created_by"] != updated["updated_by"]
    assert len(items(engagement["id"]).json()["items"]) == 1


def test_other_orgs_and_provider_admins_cannot_write() -> None:
    engagement = create()
    save(engagement["id"], "finding", "finding-1", FINDING)
    assert items(engagement["id"], token="b_member").status_code == 404
    assert save(engagement["id"], "finding", "finding-2", FINDING, token="b_member").status_code == 404
    assert items(engagement["id"], token="provider").status_code == 200  # support can read
    assert save(engagement["id"], "finding", "finding-2", FINDING, token="provider").status_code == 403
    rows = asyncio.run(_admin("SELECT count(*) AS n FROM workpaper_items"))
    assert rows[0]["n"] == 1


def test_bad_kind_key_or_payload_is_refused() -> None:
    engagement = create()
    assert save(engagement["id"], "note", "x", ASK).status_code == 422
    assert save(engagement["id"], "document", "DOC-1", {"documentId": "DOC-1", "disposition": "withdrawn"}).status_code == 200
    assert save(engagement["id"], "finding", "has space", FINDING).status_code == 422
    assert save(engagement["id"], "finding", "big", {"text": "x" * 40_000}).status_code == 422


def test_archived_engagements_take_no_new_work_and_saves_are_audited_without_values() -> None:
    engagement = create()
    save(engagement["id"], "finding", "finding-1", FINDING)
    events = asyncio.run(_admin(
        "SELECT event_type, metadata::text AS metadata FROM audit_logs WHERE event_type = 'workpaper_item_saved'"))
    assert len(events) == 1 and "Factor too low" not in events[0]["metadata"]
    call("PATCH", f"{BASE}/{engagement['id']}", body={"status": "archived"})
    assert save(engagement["id"], "finding", "finding-2", FINDING).status_code == 409


def test_asks_are_refused_and_point_at_the_request_actions() -> None:
    engagement = create()
    refused = save(engagement["id"], "ask", "ask-1", ASK)
    assert refused.status_code == 409
    assert refused.json()["detail"] == ASKS_HAVE_ACTIONS
    rows = asyncio.run(_admin("SELECT count(*) AS n FROM workpaper_items"))
    assert rows[0]["n"] == 0
    events = asyncio.run(_admin("SELECT event_type FROM audit_logs WHERE event_type = 'workpaper_item_saved'"))
    assert events == []


def test_a_quality_resolution_is_stored_for_the_recalculation_only() -> None:
    """BE-15c (migration 0049): the kind exists for the resolve action; the generic screens never list or save it."""

    from backend.app.core import db as core_db
    from backend.app.services import workpaper_item_service
    from backend.tests.db.test_engagements import APP_URL, A_MEMBER, ORG_A

    engagement = create()
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) VALUES ($1, $2, "
        "'quality_resolution', 'abcdefabcdefabcdefab', '{\"resolution\": \"not_duplicate\"}'::jsonb)",
        ORG_A, __import__("uuid").UUID(engagement["id"])))
    save(engagement["id"], "finding", "finding-1", FINDING)
    assert [i["kind"] for i in items(engagement["id"]).json()["items"]] == ["finding"]  # not in the generic list
    assert items(engagement["id"], kind="quality_resolution").status_code == 422
    assert save(engagement["id"], "quality_resolution", "abcdefabcdefabcdefab", {"resolution": "x"}).status_code == 422

    async def read_and_replace() -> tuple[list[str], str]:
        engine = core_db.create_engine(APP_URL or "", pool_size=1, max_overflow=0)
        try:
            sessionmaker = core_db.build_sessionmaker(engine)
            async with sessionmaker() as session, session.begin():
                await core_db.set_tenant(session, ORG_A)  # as the API does
                found = await workpaper_item_service.list_items(session, __import__("uuid").UUID(engagement["id"]),
                                                                "quality_resolution")
                saved = await workpaper_item_service.save_item(
                    session, org_id=ORG_A, engagement_id=__import__("uuid").UUID(engagement["id"]),
                    kind="quality_resolution", item_key="abcdefabcdefabcdefab",
                    payload={"resolution": "separate_meters"}, user_id=A_MEMBER)
                return [r["item_key"] for r in found], saved["payload"]["resolution"]
        finally:
            await engine.dispose()

    assert asyncio.run(read_and_replace()) == (["abcdefabcdefabcdefab"], "separate_meters")


def test_document_decisions_have_their_own_event_and_findings_keep_theirs(monkeypatch: pytest.MonkeyPatch) -> None:
    """DA-6: withdraw / duplicate / supersede / note on a document are ``document_decision_saved`` (with the kind of
    decision, never the payload), so the Activity log can keep them apart from findings."""

    # No uploaded documents in this test: DA-8's check that a replacement names a real document is covered by its own
    # tests, so it is switched off here to keep this test about the events.
    from backend.app.api import workpaper_items

    async def anything_goes(*_: object) -> None:
        return None

    monkeypatch.setattr(workpaper_items, "_require_known_replacements", anything_goes)

    eng = create()["id"]
    doc = "doc-7"
    for payload in ({"documentId": doc, "disposition": "withdrawn", "note": "secret reason text"},
                    {"documentId": doc, "note": "secret reason text"},
                    {"documentId": doc, "note": "secret reason text",
                     "relationships": [{"kind": "duplicate", "otherDocumentId": "doc-8"}]},
                    {"documentId": doc, "note": "secret reason text",
                     "relationships": [{"kind": "duplicate", "otherDocumentId": "doc-8"},
                                       {"kind": "supersedes", "otherDocumentId": "doc-9"}]},
                    {"documentId": doc, "note": "another secret",
                     "relationships": [{"kind": "duplicate", "otherDocumentId": "doc-8"},
                                       {"kind": "supersedes", "otherDocumentId": "doc-9"}]},
                    {"documentId": doc, "note": "another secret",
                     "relationships": [{"kind": "supersedes", "otherDocumentId": "doc-9"}]}):
        assert save(eng, "document", doc, payload).status_code == 200
    assert save(eng, "finding", "f-1", {"text": "A finding"}).status_code == 200
    rows = asyncio.run(_admin("SELECT event_type, metadata::text AS metadata FROM audit_logs "
                              "WHERE event_type IN ('document_decision_saved', 'workpaper_item_saved') "
                              "ORDER BY created_at, id"))
    import json

    decided = [json.loads(r["metadata"]) for r in rows if r["event_type"] == "document_decision_saved"]
    assert [d["decision"] for d in decided] == ["withdraw", "restore", "duplicate", "supersede", "note", "unmark"]
    assert all(d["kind"] == "document" and d["document_id"] == doc and d["item_key"] == doc for d in decided)
    assert "secret" not in " ".join(r["metadata"] for r in rows)
    assert [r["event_type"] for r in rows if r["event_type"] == "workpaper_item_saved"] == ["workpaper_item_saved"]

    got = call("GET", f"{BASE}/{eng}/activity", "a_member").json()["items"]
    docs = [i for i in got if i["event_type"] == "document_decision_saved"]
    assert [i["label"] for i in docs] == ["Document decision"] * 6
    assert docs[0]["summary"].endswith("removed the duplicate/replacing mark from (deleted)") and docs[-1]["summary"].endswith("withdrew (deleted)")  # no such uploaded document in this test
    assert docs[0]["target"]["type"] == "document" and docs[0]["target"]["id"] == doc
    assert [i["event_type"] for i in got if i["event_type"] == "workpaper_item_saved"] == ["workpaper_item_saved"]
    only = call("GET", f"{BASE}/{eng}/activity?types=document_decision_saved", "a_member").json()["items"]
    assert len(only) == 6
    assert call("GET", f"{BASE}/{eng}/activity", "b_member").status_code == 404
    assert save(eng, "document", doc, {"documentId": doc}, token="b_member").status_code == 404


def _payload(engagement_id: str, kind: str, key: str) -> dict:
    found = [i for i in items(engagement_id, kind=kind).json()["items"] if i["item_key"] == key]
    return found[0]["payload"]


def test_the_server_sets_who_registered_a_finding_and_when_ignoring_the_browser() -> None:
    """R-1: registeredBy/At and recordedBy/At come from the session and the clock; the first registration is kept."""

    engagement = create()
    asyncio.run(_admin("UPDATE users SET full_name = 'Real Member' WHERE id = $1", A_MEMBER))
    forged = {**FINDING, "registeredBy": "Somebody Else", "registeredAt": "2001-01-01T00:00:00Z",
              "recordedBy": "Forger", "recordedAt": "2001-01-01T00:00:00Z"}
    assert save(engagement["id"], "finding", "finding-1", forged).status_code == 200
    first = _payload(engagement["id"], "finding", "finding-1")
    assert first["registeredBy"] == first["recordedBy"] == "Real Member"
    assert first["registeredAt"].startswith("20") and not first["registeredAt"].startswith("2001")
    assert first["registeredAt"].endswith("Z") and len(first["registeredAt"]) == 24
    assert first["recordedAt"] == first["registeredAt"]

    # Another person edits it later: registration stays, the last save is theirs. Client values are ignored again.
    asyncio.run(_admin("UPDATE users SET full_name = 'Real Admin' WHERE id = $1", A_ADMIN))
    save(engagement["id"], "finding", "finding-1", {**forged, "sentence": "Edited"}, token="a_admin")
    second = _payload(engagement["id"], "finding", "finding-1")
    assert second["sentence"] == "Edited"
    assert (second["registeredBy"], second["registeredAt"]) == ("Real Member", first["registeredAt"])
    assert second["recordedBy"] == "Real Admin" and second["recordedAt"] >= first["recordedAt"]

    events = asyncio.run(_admin("SELECT metadata::text AS metadata FROM audit_logs WHERE event_type = 'workpaper_item_saved'"))
    assert all("client_actor_ignored" in e["metadata"] and "Somebody" not in e["metadata"] for e in events)


def test_the_server_sets_who_examined_and_when_and_undo_clears_it() -> None:
    engagement = create()
    asyncio.run(_admin("UPDATE users SET full_name = NULL WHERE id = $1", A_MEMBER))
    forged = {"examinedBy": "Someone Else", "examinedByLogin": "else@x.test", "examinedAt": "2001-01-01T00:00:00Z"}
    state = {"nextActionWith": "none"}
    save(engagement["id"], "examination", "calc:L1", {**state, "examinationState": "examined_no_exceptions", **forged})
    done = _payload(engagement["id"], "examination", "calc:L1")
    assert done["examinedBy"] == "member@acme.test"  # no full name: the login
    assert done["examinedByLogin"] == "member@acme.test"
    assert not done["examinedAt"].startswith("2001")
    assert done["examinedAt"].endswith("Z") and len(done["examinedAt"]) == 24  # the format of every server time

    # Saved again in the same state by another person: the original examiner and time stay.
    save(engagement["id"], "examination", "calc:L1",
         {"nextActionWith": "me", "examinationState": "examined_no_exceptions"}, token="a_admin")
    again = _payload(engagement["id"], "examination", "calc:L1")
    assert (again["examinedBy"], again["examinedAt"]) == (done["examinedBy"], done["examinedAt"])

    # A finding raised later keeps the stored stamp with NO client fields sent.
    save(engagement["id"], "examination", "calc:L1", {**state, "examinationState": "finding_raised"})
    raised = _payload(engagement["id"], "examination", "calc:L1")
    assert (raised["examinedBy"], raised["examinedAt"]) == (done["examinedBy"], done["examinedAt"])
    # Back to examined after a finding: a new act, a new stamp.
    save(engagement["id"], "examination", "calc:L1", {**state, "examinationState": "examined_no_exceptions"})
    assert _payload(engagement["id"], "examination", "calc:L1")["examinedAt"] > done["examinedAt"]
    # Undo removes it, even if the browser sends one.
    save(engagement["id"], "examination", "calc:L1", {**state, "examinationState": "not_examined", **forged})
    cleared = _payload(engagement["id"], "examination", "calc:L1")
    assert not {"examinedBy", "examinedByLogin", "examinedAt"} & cleared.keys()
    assert cleared["recordedBy"]

    # finding_raised on a new item never creates a stamp, whatever the browser claims.
    save(engagement["id"], "examination", "calc:L2", {**state, "examinationState": "finding_raised", **forged})
    assert "examinedBy" not in _payload(engagement["id"], "examination", "calc:L2")
    # An unknown state is refused.
    assert save(engagement["id"], "examination", "calc:L3", {"examinationState": "bogus"}).status_code == 422
    assert save(engagement["id"], "examination", "calc:L3", {"nextActionWith": "none"}).status_code == 422


def test_a_forged_save_still_exports_the_servers_registered_by_and_at() -> None:
    import io

    from openpyxl import load_workbook

    from backend.app.services.workpaper_export_service import build_workbook

    engagement = create()
    asyncio.run(_admin("UPDATE users SET full_name = 'Real Member' WHERE id = $1", A_MEMBER))
    save(engagement["id"], "finding", "finding-1",
         {**FINDING, "registeredBy": "Forger", "registeredAt": "2001-01-01T00:00:00Z"})
    listed = items(engagement["id"], kind="finding").json()["items"]
    book = load_workbook(io.BytesIO(build_workbook(
        engagement={"name": "E", "client_name": "C", "settings": {}}, recalculation={}, register={}, items=listed,
        exported_by="x")))
    row = [r for r in book["Findings"].iter_rows(min_row=2, values_only=True)][0]
    assert row[5] == "Real Member" and not str(row[6]).startswith("2001") and str(row[6]).startswith("20")


def test_document_notes_are_stamped_by_the_server_and_stored_ones_cannot_be_changed() -> None:
    engagement = create()
    asyncio.run(_admin("UPDATE users SET full_name = 'Real Member' WHERE id = $1", A_MEMBER))
    asyncio.run(_admin("UPDATE users SET full_name = 'Real Admin' WHERE id = $1", A_ADMIN))
    forged = {"id": "n-1", "text": "first", "author": "Forger", "at": "2001-01-01T00:00:00.000Z"}
    save(engagement["id"], "document", "DOC-1", {"documentId": "DOC-1", "notes": [forged]})
    first = _payload(engagement["id"], "document", "DOC-1")["notes"]
    assert first[0]["author"] == "Real Member" and not first[0]["at"].startswith("2001") and first[0]["at"].endswith("Z")

    # Another person adds a note and tries to rewrite the first note's author and time.
    again = {"documentId": "DOC-1", "notes": [
        {**first[0], "author": "Someone Else", "at": "2002-02-02T00:00:00.000Z", "text": "first"},
        {"id": "n-2", "text": "second", "author": "Forger", "at": "2001-01-01T00:00:00.000Z"}]}
    save(engagement["id"], "document", "DOC-1", again, token="a_admin")
    notes = _payload(engagement["id"], "document", "DOC-1")["notes"]
    assert (notes[0]["author"], notes[0]["at"]) == (first[0]["author"], first[0]["at"])
    assert notes[1]["author"] == "Real Admin" and not notes[1]["at"].startswith("2001")


def test_a_save_cannot_rewrite_or_delete_another_persons_stored_note() -> None:
    engagement = create()
    asyncio.run(_admin("UPDATE users SET full_name = 'Real Member' WHERE id = $1", A_MEMBER))
    asyncio.run(_admin("UPDATE users SET full_name = 'Real Admin' WHERE id = $1", A_ADMIN))
    save(engagement["id"], "document", "DOC-2", {"documentId": "DOC-2", "notes": [{"id": "n-1", "text": "original"}]})
    stored = _payload(engagement["id"], "document", "DOC-2")["notes"][0]

    # The text a save sends for a stored id is ignored.
    save(engagement["id"], "document", "DOC-2",
         {"documentId": "DOC-2", "notes": [{**stored, "text": "rewritten"}]}, token="a_admin")
    assert _payload(engagement["id"], "document", "DOC-2")["notes"] == [stored]

    # Another person leaving the note out does not delete it.
    save(engagement["id"], "document", "DOC-2", {"documentId": "DOC-2", "notes": []}, token="a_admin")
    assert _payload(engagement["id"], "document", "DOC-2")["notes"] == [stored]

    # Its own author can remove it.
    save(engagement["id"], "document", "DOC-2", {"documentId": "DOC-2", "notes": []}, token="a_member")
    assert _payload(engagement["id"], "document", "DOC-2")["notes"] == []


def test_stored_values_are_left_alone_until_the_item_is_saved_again() -> None:
    """Values already stored (saved before R-1) are kept when the same finding is saved again."""

    engagement = create()
    save(engagement["id"], "finding", "old", FINDING)
    asyncio.run(_admin(
        "UPDATE workpaper_items SET payload = payload || '{\"registeredBy\": \"Legacy Name\", \"registeredAt\": \"2025-11-01T10:00:00Z\"}'::jsonb "
        "WHERE item_key = 'old'"))
    save(engagement["id"], "finding", "old", {**FINDING, "registeredBy": "Forged"}, token="a_admin")
    kept = _payload(engagement["id"], "finding", "old")
    assert (kept["registeredBy"], kept["registeredAt"]) == ("Legacy Name", "2025-11-01T10:00:00Z")


def test_notes_are_matched_by_author_id_and_keep_their_positions() -> None:
    """Two users who share a name: one cannot remove the other's note. Older notes (no author_id) match by name."""

    engagement = create()
    asyncio.run(_admin("UPDATE users SET full_name = 'Same Name' WHERE id = ANY($1::uuid[])", [A_MEMBER, A_ADMIN]))
    key = "DOC-3"
    save(engagement["id"], "document", key, {"documentId": key, "notes": [{"id": "n-1", "text": "by member"}]},
         token="a_member")
    save(engagement["id"], "document", key,
         {"documentId": key, "notes": [_payload(engagement["id"], "document", key)["notes"][0],
                                      {"id": "n-2", "text": "by admin", "author_id": "forged"}]}, token="a_admin")
    both = _payload(engagement["id"], "document", key)["notes"]
    assert [n["id"] for n in both] == ["n-1", "n-2"]
    assert both[0]["author_id"] == str(A_MEMBER) and both[1]["author_id"] == str(A_ADMIN)

    # The admin (same name, other id) omits both: only their own note goes, and the member's stays in place.
    save(engagement["id"], "document", key, {"documentId": key, "notes": []}, token="a_admin")
    assert [n["id"] for n in _payload(engagement["id"], "document", key)["notes"]] == ["n-1"]

    # Positions: member's note kept between the client's new notes.
    save(engagement["id"], "document", key, {"documentId": key, "notes": [{"id": "n-3", "text": "x"}]},
         token="a_admin")
    assert [n["id"] for n in _payload(engagement["id"], "document", key)["notes"]] == ["n-1", "n-3"]

    # An older note with no author_id is matched by name.
    asyncio.run(_admin(
        "UPDATE workpaper_items SET payload = jsonb_set(payload, '{notes}', "
        "'[{\"id\": \"old\", \"text\": \"t\", \"author\": \"Same Name\", \"at\": \"2025-01-01T00:00:00.000Z\"}]') "
        "WHERE item_key = $1", key))
    save(engagement["id"], "document", key, {"documentId": key, "notes": []}, token="a_admin")
    assert _payload(engagement["id"], "document", key)["notes"] == []


def test_notes_without_an_id_get_one_and_are_not_duplicated_by_later_saves() -> None:
    engagement = create()
    asyncio.run(_admin("UPDATE users SET full_name = 'Real Member' WHERE id = $1", A_MEMBER))
    key = "DOC-4"
    save(engagement["id"], "document", key, {"documentId": key, "notes": [{"text": "no id"}]})
    first = _payload(engagement["id"], "document", key)["notes"]
    assert len(first) == 1 and isinstance(first[0]["id"], str) and first[0]["id"]
    # The browser echoes it back (with its id) three more times: no growth.
    for _ in range(3):
        save(engagement["id"], "document", key, {"documentId": key, "notes": _payload(engagement["id"], "document", key)["notes"]})
    assert _payload(engagement["id"], "document", key)["notes"] == first

    # An older stored note with no id, echoed without one, matches the stored copy (no duplicate, no re-stamp).
    old = {"text": "older", "author": "Legacy Person", "at": "2025-01-01T00:00:00.000Z"}
    asyncio.run(_admin(
        "UPDATE workpaper_items SET payload = jsonb_set(payload, '{notes}', $2::jsonb) WHERE item_key = $1",
        key, '[{"text": "older", "author": "Legacy Person", "at": "2025-01-01T00:00:00.000Z"}]'))
    for _ in range(3):
        save(engagement["id"], "document", key, {"documentId": key, "notes": [dict(old)]}, token="a_admin")
    assert _payload(engagement["id"], "document", key)["notes"] == [old]


def test_duplicate_note_ids_and_duplicate_idless_legacy_notes_do_not_grow_over_saves() -> None:
    engagement = create()
    key = "DOC-5"
    # Two identical legacy notes with no id, echoed back without one: the count stays constant over 3 saves.
    legacy = {"text": "same", "author": "Legacy Person", "at": "2025-01-01T00:00:00.000Z"}
    save(engagement["id"], "document", key, {"documentId": key})
    asyncio.run(_admin(
        "UPDATE workpaper_items SET payload = jsonb_set(payload, '{notes}', $2::jsonb) WHERE item_key = $1",
        key, '[{"text": "same", "author": "Legacy Person", "at": "2025-01-01T00:00:00.000Z"}, '
             '{"text": "same", "author": "Legacy Person", "at": "2025-01-01T00:00:00.000Z"}]'))
    for _ in range(3):
        save(engagement["id"], "document", key, {"documentId": key, "notes": [dict(legacy), dict(legacy)]})
        assert _payload(engagement["id"], "document", key)["notes"] == [legacy, legacy]

    # Two stored notes with one id, echoed: constant.
    asyncio.run(_admin(
        "UPDATE workpaper_items SET payload = jsonb_set(payload, '{notes}', $2::jsonb) WHERE item_key = $1",
        key, '[{"id": "dup", "text": "a", "author": "L", "at": "t1"}, {"id": "dup", "text": "b", "author": "L", "at": "t2"}]'))
    stored = _payload(engagement["id"], "document", key)["notes"]
    for _ in range(3):
        save(engagement["id"], "document", key, {"documentId": key, "notes": list(stored)})
        assert _payload(engagement["id"], "document", key)["notes"] == stored

    # One id sent twice by an API client: the second becomes a new note with a fresh id, then it is stable.
    save(engagement["id"], "document", "DOC-6", {"documentId": "DOC-6", "notes": [{"id": "x", "text": "one"}]})
    one = _payload(engagement["id"], "document", "DOC-6")["notes"]
    save(engagement["id"], "document", "DOC-6", {"documentId": "DOC-6", "notes": [one[0], {**one[0], "text": "two"}]})
    two = _payload(engagement["id"], "document", "DOC-6")["notes"]
    assert len(two) == 2 and two[0] == one[0] and two[1]["id"] != "x" and two[1]["text"] == "two"
    for _ in range(3):
        save(engagement["id"], "document", "DOC-6", {"documentId": "DOC-6", "notes": list(two)})
        assert _payload(engagement["id"], "document", "DOC-6")["notes"] == two
