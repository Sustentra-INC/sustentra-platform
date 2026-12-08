"""B-1 phase 1 against Postgres: the highlighter's route through the real app, the real review decisions and audit tables,
RLS and the engagement guards (archived, set aside, being read, locked category, roles, another org).

The documents come from the recalculation tests' FakeStore (plugged in where the app reads documents and extraction
results); the review decisions and audit events are the real tables. Fictional data only.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from backend.app.api import added_values
from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import reviews as reviews_api
from backend.app.core.rate_limit import limiter
from backend.app.repositories.review_repository import PostgresReviewDecisionRepository
from backend.app.services.audit_log import write_audit_event_in_own_transaction
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.app.services.review_decision_service import ReviewDecisionService
from backend.tests.added_values_support import DOCUMENT, EVIDENCE, extraction_result, gas_bill_items, make_pdf
from backend.tests.db.test_engagements import BASE, ORG_A, _admin, _call, _seed, call, pytestmark  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore

URL = f"/api/v1/documents/{DOCUMENT}/added-values"
PAGE = {"kind": "page", "page": 1, "region": {"x": 0.12, "y": 0.41, "width": 0.18, "height": 0.02}}
KENT = {"facilityId": "F1", "name": "Kent Cannery"}


@pytest.fixture(autouse=True)
def seeded() -> None:
    limiter.reset()
    asyncio.run(_seed())
    asyncio.run(_admin("TRUNCATE s1_review_decisions, s1_evidence_owners"))


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeStore:
    fake = FakeStore()
    pdf = make_pdf(tmp_path / "bill.pdf")
    monkeypatch.setattr(tree_api, "_service", lambda: EvidenceTreeService(fake, fake, fake))
    for module in (documents_api, reviews_api):  # the review module bound this name when it was imported
        monkeypatch.setattr(module, "current_pipeline_service", lambda: fake)

    class Uploads:  # BE-9's guard and the route place a document through the upload service
        def get_document(self, document_id: str) -> dict | None:
            return next((d for d in fake.documents if d["document_id"] == document_id), None)

        def list_documents(self, engagement_id: str) -> list[dict]:
            return [d for d in fake.documents if d["engagement_id"] == engagement_id]

        def list_documents_by_evidence(self, evidence_id: str) -> list[dict]:
            return [d for d in fake.documents if d.get("evidence_id") == evidence_id]

    monkeypatch.setattr(documents_api, "current_upload_service", lambda: Uploads())
    monkeypatch.setattr(reviews_api, "current_upload_service", lambda: Uploads())  # the review PUT bound this name
    monkeypatch.setattr(added_values, "stored_file", lambda document_id, user: (Uploads().get_document(document_id), pdf))
    service = ReviewDecisionService(repository=PostgresReviewDecisionRepository(),
                                    audit_writer=write_audit_event_in_own_transaction)
    monkeypatch.setattr(reviews_api, "current_service", lambda: service)
    monkeypatch.setattr(reviews_api, "_service", service)
    return fake


def make_engagement() -> str:
    response = call("POST", BASE, "a_member", {"name": "FY2024", "reporting_period_start": "2025-01-01",
                                               "reporting_period_end": "2025-12-31", "settings": {"facilities": [KENT]}})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def add_document(store: FakeStore, engagement_id: str, quantity: Any = None) -> None:
    store.documents.append({"document_id": DOCUMENT, "engagement_id": engagement_id, "org_id": str(ORG_A),
                            "evidence_id": EVIDENCE, "file_name": "bill.pdf", "mime_type": "application/pdf",
                            "processing_status": "completed"})
    store.results[DOCUMENT] = [extraction_result(gas_bill_items(quantity), str(ORG_A))]
    store.reviews[DOCUMENT] = []


def add(token: str = "a_member", **over: Any) -> Any:
    body = {"field_name": "activity_quantity", "record_index": None, "value": "9011.3", "unit": "MMBtu",
            "location": PAGE, "note": "Bill page 1 shows this figure", **over}
    return call("POST", URL, token, body)


def rows() -> list[dict]:
    found = asyncio.run(_admin(
        "SELECT record, xmin::text AS x FROM s1_review_decisions WHERE document_id = $1 ORDER BY seq", DOCUMENT))
    return [{**(json.loads(r["record"]) if isinstance(r["record"], str) else r["record"]), "_xmin": r["x"]} for r in found]


def audit(engagement_id: str) -> list[dict]:
    found = asyncio.run(_admin(
        "SELECT event_type, actor_user_id, target_type, target_id, metadata, xmin::text AS x FROM audit_logs "
        "WHERE event_type LIKE 'review_value%' AND target_id = $1 ORDER BY created_at, id", engagement_id))
    return [{**dict(r), "metadata": json.loads(r["metadata"]) if isinstance(r["metadata"], str) else r["metadata"]}
            for r in found]


def test_add_and_remove_write_the_decision_and_its_event_in_one_transaction(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    response = add(note="read off the bill")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["decision"] == "edited" and body["reviewed_value"] == 9011.3 and body["reviewed_unit"] == "MMBtu"
    assert body["reviewer_entered"] is True and body["reviewed_location"]["page_number"] == 1
    saved = rows()
    assert len(saved) == 1 and saved[0]["review_decision_id"] == body["review_decision_id"]
    assert saved[0]["org_id"] == str(ORG_A) and saved[0]["reviewer_id"] == "member@acme.test"
    assert saved[0]["reviewed_location"]["bounding_box"] == PAGE["region"]
    events = audit(engagement_id)
    assert [e["event_type"] for e in events] == ["review_value_added"]
    assert events[0]["target_type"] == "engagement" and events[0]["metadata"]["phase"] == 1
    assert events[0]["metadata"]["has_location"] is True and events[0]["metadata"]["page"] == 1
    assert "9011.3" not in json.dumps(events[0]["metadata"])
    assert saved[0]["_xmin"] == events[0]["x"]  # one commit: the decision and its event are never saved apart

    removed = call("DELETE", f"{URL}/{body['review_decision_id']}", "a_member")
    assert removed.status_code == 200, removed.text
    assert removed.json()["decision"] == "retracted"
    saved = rows()
    assert [r["decision"] for r in saved] == ["edited", "retracted"]  # nothing deleted
    assert saved[1]["retracts_review_decision_id"] == body["review_decision_id"]
    events = audit(engagement_id)
    assert [e["event_type"] for e in events] == ["review_value_added", "review_value_removed"]
    assert saved[1]["_xmin"] == events[1]["x"]
    assert call("DELETE", f"{URL}/{body['review_decision_id']}", "a_member").json() == {"detail": "already_removed"}
    assert len(rows()) == 2 and len(audit(engagement_id)) == 2


def test_a_later_add_on_the_same_candidate_is_a_later_decision_not_a_second_value(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    first, second = add(value="100").json(), add(token="a_admin", value="250").json()
    assert first["candidate_id"] == second["candidate_id"]
    assert [r["reviewed_value"] for r in rows()] == [100.0, 250.0]
    assert [e["event_type"] for e in audit(engagement_id)] == ["review_value_added"] * 2


def test_two_adds_at_once_are_two_decisions_on_one_candidate(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    body = {"field_name": "activity_quantity", "record_index": None, "value": "5", "unit": "MMBtu", "location": None,
            "note": "Bill page 1 shows this figure"}

    async def both() -> list[Any]:
        return await asyncio.gather(_call("POST", URL, "a_member", body), _call("POST", URL, "a_admin", body))

    assert [r.status_code for r in asyncio.run(both())] == [201, 201]
    assert len(rows()) == 2 and len({r["candidate_id"] for r in rows()}) == 1
    assert len(audit(engagement_id)) == 2


def test_an_archived_engagement_takes_no_add_and_no_removal(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    added = add().json()
    assert call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"status": "archived"}).status_code == 200
    refused = add()
    assert (refused.status_code, refused.json()) == (409, {"detail": "Engagement is archived."})
    refused = call("DELETE", f"{URL}/{added['review_decision_id']}", "a_member")
    assert (refused.status_code, refused.json()) == (409, {"detail": "Engagement is archived."})
    assert len(rows()) == 1 and len(audit(engagement_id)) == 1  # nothing was written
    assert call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"status": "active"}).status_code == 200
    assert add().status_code == 201


def test_roles_and_other_orgs(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    assert add("provider").status_code == 403
    refused = add("b_member")
    assert (refused.status_code, refused.json()) == (404, {"detail": "Document not found."})
    assert call("DELETE", f"{URL}/x", "b_member").status_code == 404
    assert call("DELETE", f"{URL}/x", "provider").status_code == 403
    assert rows() == [] and audit(engagement_id) == []
    assert add("a_admin").status_code == 201


def test_set_aside_being_read_and_locked_documents_are_refused(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    added = add().json()  # one value to take back later
    store.documents[0]["processing_status"] = "in_progress"
    for refused in (add(), call("DELETE", f"{URL}/{added['review_decision_id']}", "a_member")):
        assert (refused.status_code, refused.json()) == (409, {"detail": "document_processing"})
    store.documents[0]["processing_status"] = "completed"

    # a category that is locked: stationary is not enabled
    saved = call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"settings": {"facilities": [KENT],
                                                                              "enabledCategories": ["mobile"]}})
    assert saved.status_code == 200, saved.text
    for refused in (add(), call("DELETE", f"{URL}/{added['review_decision_id']}", "a_member")):
        assert (refused.status_code, refused.json()) == (409, {"detail": "category_locked"}), refused.text
    assert call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"settings": {"facilities": [KENT],
                                                                              "enabledCategories": None}}).status_code == 200

    withdrawn = call("PUT", f"{BASE}/{engagement_id}/workpaper-items/document/{DOCUMENT}", "a_member",
                     {"payload": {"documentId": DOCUMENT, "disposition": "withdrawn"}})
    assert withdrawn.status_code == 200, withdrawn.text
    for refused in (add(), call("DELETE", f"{URL}/{added['review_decision_id']}", "a_member")):
        assert (refused.status_code, refused.json()) == (409, {"detail": "document_set_aside"})
    assert len(rows()) == 1 and len(audit(engagement_id)) == 1  # only the first add


def test_reviews_list_carries_the_place_and_the_removal(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    added = add().json()
    call("DELETE", f"{URL}/{added['review_decision_id']}", "a_member")
    listed = call("GET", f"/api/v1/documents/{DOCUMENT}/reviews", "a_member")
    assert listed.status_code == 200, listed.text
    by_id = {d["review_decision_id"]: d for d in listed.json()}
    assert by_id[added["review_decision_id"]]["reviewed_location"]["page_number"] == 1
    assert by_id[added["review_decision_id"]]["removed_by_decision_id"] is not None
    assert [d["decision"] for d in listed.json()] == ["edited", "retracted"]


def test_a_new_record_is_saved_with_its_events_removed_again_and_refused_when_archived(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id, quantity=100)  # the read found one record, with no record index
    first = add(field_name="activity_quantity", record_index="new", value="80")
    assert first.status_code == 201, first.text
    assert first.json()["record_index"] == 1 and first.json()["added_by_reviewer"] is True
    second = add(field_name="service_period_start", record_index=1, value="2025-03-01", unit=None, location=None)
    assert second.status_code == 201 and second.json()["record_index"] == 1
    saved, events = rows(), audit(engagement_id)
    assert [r["added_by_reviewer"] for r in saved] == [True, True] and len({r["candidate_id"] for r in saved}) == 2
    assert all("::added-" in r["candidate_id"] for r in saved)
    assert [e["metadata"]["phase"] for e in events] == [2, 2] and events[0]["metadata"]["record_index"] == 1
    assert [r["_xmin"] for r in saved] == [e["x"] for e in events]  # each decision and its event in one commit
    assert all(str(v) not in ("80", "80.0") for e in events for v in e["metadata"].values())  # no value (ids are random hex)
    assert call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"status": "archived"}).status_code == 200
    refused = add(field_name="activity_quantity", record_index="new", value="5")
    assert (refused.status_code, refused.json()) == (409, {"detail": "Engagement is archived."})
    assert call("DELETE", f"{URL}/{first.json()['review_decision_id']}", "a_member").status_code == 409
    assert call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"status": "active"}).status_code == 200
    removed = [call("DELETE", f"{URL}/{d.json()['review_decision_id']}", "a_member") for d in (first, second)]
    assert [r.status_code for r in removed] == [200, 200]
    assert [r["decision"] for r in rows()] == ["edited", "edited", "retracted", "retracted"]
    assert [e["event_type"] for e in audit(engagement_id)] == ["review_value_added"] * 2 + ["review_value_removed"] * 2


def test_two_new_records_at_once_are_two_records_and_one_request_can_carry_a_whole_record(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id, quantity=100)
    one = {"field_name": "activity_quantity", "record_index": "new", "value": "80", "unit": "MMBtu", "location": None}
    two = {**one, "value": "90"}

    async def both() -> list[Any]:
        return await asyncio.gather(_call("POST", URL, "a_member", one), _call("POST", URL, "a_admin", two))

    answers = asyncio.run(both())
    assert [a.status_code for a in answers] == [201, 201], [a.text for a in answers]
    identities = {a.json()["added_record"] for a in answers}
    assert len(identities) == 2  # two records, never one merged record
    assert sorted(a.json()["record_index"] for a in answers) == [1, 2]  # each answer reports its own record's number
    for answer, month in zip(answers, ("2025-03-01", "2025-04-01")):  # each gets its period by its identity
        extra = add(field_name="service_period_start", record=answer.json()["added_record"], record_index=None,
                    value=month, unit=None, location=None)
        assert extra.status_code == 201, extra.text
    listed = call("GET", f"/api/v1/documents/{DOCUMENT}/reviews", "a_member").json()
    now = {d["added_record"]: d["record_index_now"] for d in listed if d.get("added_record")}
    assert set(now) == identities and sorted(now.values()) == [1, 2]
    # a whole record in one request: all its decisions and events commit together
    whole = add(field_name="fuel_type", record_index="new", value="natural_gas", unit=None, location=None,
                more=[{"field_name": "service_period_end", "value": "2025-05-31"},
                      {"field_name": "facility_name", "value": "Kent Cannery"}])
    assert whole.status_code == 201, whole.text
    assert len(whole.json()["decisions"]) == 3
    saved = rows()[-3:]
    assert len({r["_xmin"] for r in saved}) == 1 and {r["added_record"] for r in saved} == {whole.json()["added_record"]}
    assert len(audit(engagement_id)) == 2 + 2 + 3


def test_a_highlight_on_two_reviewed_readings_is_taken_back_whole(store: FakeStore) -> None:
    """The read gave 400 and 450 for the quantity (AI conflict); the reviewer made both 460: 460 x 53.06 / 1000 = 24.4076 t.
    A highlight of 470 is saved on both readings (one highlight). Deleting by the top-level id takes back both: the field is
    settled at 460 again (not a conflict, not 0 t) and no added card is live."""

    from backend.app.core.s1_scope import S1Scope, scoped
    from backend.app.services.review_bulk_service import candidate_of
    from backend.app.services.reviewed_evidence import group_reviewed_records

    engagement_id = make_engagement()
    add_document(store, engagement_id)
    items = gas_bill_items(None)
    first = {**items[1], "normalized_value": 400, "unit": "MMBtu", "validation_flags": ["ai_conflict"]}
    second = {**first, "candidate_id": first["candidate_id"] + "::ai2", "normalized_value": 450}
    items = [items[0], first, second, *items[2:]]
    store.results[DOCUMENT] = [extraction_result(items, str(ORG_A))]
    service = reviews_api.current_service()
    with scoped(S1Scope.tenant(ORG_A)):
        for one in (first, second):
            service.submit_decision(candidate_of(one), "edited", "member@acme.test", 460.0, "MMBtu", org_id=str(ORG_A))

    def settled() -> tuple[str, Any]:
        with scoped(S1Scope.tenant(ORG_A)):
            field = group_reviewed_records(store.documents[0], "CT-S1-FUELQTY", items,
                                           service.list_by_document(DOCUMENT))[0].fields["activity_quantity"]
        return field.status, field.value

    assert settled() == ("edited", 460.0)
    added = add(value="470", location=None)
    assert added.status_code == 201, added.text
    decisions = added.json()["decisions"]
    assert len(decisions) == 2 and len({d["entered_group"] for d in decisions}) == 1
    assert settled() == ("edited", 470.0)
    listed = call("GET", f"/api/v1/documents/{DOCUMENT}/reviews", "a_member").json()
    assert len([d for d in listed if d["live"] and d.get("reviewer_entered")]) == 2  # one highlight, two decisions

    removed = call("DELETE", f"{URL}/{added.json()['review_decision_id']}", "a_member")
    assert removed.status_code == 200, removed.text
    assert len(removed.json()["decisions"]) == 2 and {d["decision"] for d in removed.json()["decisions"]} == {"retracted"}
    assert settled() == ("edited", 460.0)  # back to the settled value: not a conflict
    assert 460.0 * 53.06 / 1000 == pytest.approx(24.4076, rel=1e-12)
    listed = call("GET", f"/api/v1/documents/{DOCUMENT}/reviews", "a_member").json()
    assert not [d for d in listed if d["live"] and d.get("reviewer_entered")]  # no live added card
    assert call("DELETE", f"{URL}/{decisions[1]['review_decision_id']}", "a_member").json() == {"detail": "already_removed"}
    assert [e["event_type"] for e in audit(engagement_id)] == ["review_value_added"] * 2 + ["review_value_removed"] * 2


def test_two_simultaneous_deletes_take_a_highlight_back_once(store: FakeStore) -> None:
    """The group is read and the retractions written under the document's lock, so the second DELETE sees the first's
    retractions: exactly one 200 and one 409, one retraction and one removal event per decision, never a second set."""

    from backend.app.core.s1_scope import S1Scope, scoped
    from backend.app.services.review_bulk_service import candidate_of

    engagement_id = make_engagement()
    add_document(store, engagement_id)
    items = gas_bill_items(None)
    first = {**items[1], "normalized_value": 400, "unit": "MMBtu", "validation_flags": ["ai_conflict"]}
    second = {**first, "candidate_id": first["candidate_id"] + "::ai2", "normalized_value": 450}
    store.results[DOCUMENT] = [extraction_result([items[0], first, second, *items[2:]], str(ORG_A))]
    with scoped(S1Scope.tenant(ORG_A)):
        for one in (first, second):
            reviews_api.current_service().submit_decision(
                candidate_of(one), "edited", "member@acme.test", 460.0, "MMBtu", org_id=str(ORG_A))

    for round_ in range(3):  # a highlight of two decisions, then a single one, taken back by two requests at once
        body = {"field_name": "activity_quantity", "record_index": None, "value": str(470 + round_), "unit": "MMBtu",
                "location": None, "note": "the bill says so"}
        added = call("POST", URL, "a_member", body)
        assert added.status_code == 201, added.text
        ids = [d["review_decision_id"] for d in added.json()["decisions"]]
        before_rows, before_events = len(rows()), len(audit(engagement_id))

        async def both() -> list[Any]:
            return await asyncio.gather(_call("DELETE", f"{URL}/{ids[0]}", "a_member"),
                                        _call("DELETE", f"{URL}/{ids[-1]}", "a_admin"))

        answers = asyncio.run(both())
        assert sorted(a.status_code for a in answers) == [200, 409], [a.text for a in answers]
        assert next(a for a in answers if a.status_code == 409).json() == {"detail": "already_removed"}
        retracted = [r for r in rows()[before_rows:] if r["decision"] == "retracted"]
        assert len(retracted) == len(ids) == 2 and {r["retracts_review_decision_id"] for r in retracted} == set(ids)
        removals = [e for e in audit(engagement_id)[before_events:] if e["event_type"] == "review_value_removed"]
        assert len(removals) == len(ids)  # one removal event per decision, none twice
    # a single-decision highlight (no twin): the same, with one retraction
    only = {"field_name": "service_period_start", "record_index": None, "value": "2025-01-02", "unit": None,
            "location": None, "note": "the bill says so"}
    single = call("POST", URL, "a_member", only).json()["review_decision_id"]
    before_rows = len(rows())

    async def pair() -> list[Any]:
        return await asyncio.gather(_call("DELETE", f"{URL}/{single}", "a_member"),
                                    _call("DELETE", f"{URL}/{single}", "a_admin"))

    answers = asyncio.run(pair())
    assert sorted(a.status_code for a in answers) == [200, 409]
    assert len([r for r in rows()[before_rows:] if r["decision"] == "retracted"]) == 1


def test_a_correction_needs_a_reason_and_an_addition_does_not(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)  # the read missed the quantity; the fuel was read
    assert add(note=None, location=None).status_code == 201  # an addition: the note is optional
    for blank in (None, "  "):
        refused = add(value="95", note=blank, location=None)  # now it replaces a reviewer's value
        assert (refused.status_code, refused.json()) == (422, {"detail": "reason_required"})
    refused = add(field_name="fuel_type", value="propane", unit=None, note=None, location=None)  # replaces what was read
    assert (refused.status_code, refused.json()) == (422, {"detail": "reason_required"})
    ok = add(field_name="fuel_type", value="propane", unit=None, note=" the bill is propane ", location=None)
    assert ok.status_code == 201 and ok.json()["reviewer_note"] == "the bill is propane"
    assert len(rows()) == 2 and len(audit(engagement_id)) == 2  # the refused ones wrote nothing


def test_a_nul_in_a_note_is_a_422_not_a_500_on_postgres(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    refused = add(note="ok\x00", location=None)
    assert (refused.status_code, refused.json()) == (422, {"detail": "note_invalid"})
    refused = add(note="fine", unit="MM\x00Btu", location=None)
    assert (refused.status_code, refused.json()) == (422, {"detail": "unit_invalid"})
    candidate = {k: v for k, v in gas_bill_items(None)[1].items() if k != "record_index"}
    path = f"/api/v1/evidence/{EVIDENCE}/fields/activity_quantity/review"
    put = call("PUT", path, "a_member", {"candidate": candidate, "decision": "rejected", "reviewer_note": "ok\x00"})
    assert (put.status_code, put.json()) == (422, {"detail": "note_invalid"})
    for invisible in ("\u200b", "\u3164"):
        put = call("PUT", path, "a_member", {"candidate": candidate, "decision": "rejected", "reviewer_note": invisible})
        assert put.status_code == 400
    assert rows() == [] and audit(engagement_id) == []
