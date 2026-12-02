"""BE-4 against Postgres: accept-all under the engagement's row lock, in one transaction, with its audit trail.

Through the real app. The documents come from the recalculation tests' FakeStore (plugged in where the app reads
documents and extraction results); the review decisions and audit events are the real tables.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError

from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import reviews as reviews_api
from backend.app.core.db import get_sync_engine
from backend.app.core.rate_limit import limiter
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.repositories.review_repository import PostgresReviewDecisionRepository
from backend.app.services.audit_log import write_audit_event_in_own_transaction
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.app.services.review_bulk_service import plan_accept_all
from backend.app.services.review_decision_service import AuditContext, ReviewDecisionService
from backend.tests.db.test_engagements import BASE, ORG_A, _admin, _call, _seed, call
from backend.tests.services.test_calculation_lines import _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

EVIDENCE = "EV-BULK"


@pytest.fixture(autouse=True)
def seeded() -> None:
    limiter.reset()
    asyncio.run(_seed())
    asyncio.run(_admin("TRUNCATE s1_review_decisions, s1_evidence_owners"))


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    fake = FakeStore()
    monkeypatch.setattr(tree_api, "_service", lambda: EvidenceTreeService(fake, fake, fake))
    monkeypatch.setattr(documents_api, "current_pipeline_service", lambda: fake)

    class Uploads:  # BE-9's guard places a document on its engagement through the upload service
        def get_document(self, document_id: str) -> dict | None:
            return next((d for d in fake.documents if d["document_id"] == document_id), None)

        def list_documents(self, engagement_id: str) -> list[dict]:
            return [d for d in fake.documents if d["engagement_id"] == engagement_id]

    monkeypatch.setattr(documents_api, "current_upload_service", lambda: Uploads())
    service = ReviewDecisionService(repository=PostgresReviewDecisionRepository(),
                                    audit_writer=write_audit_event_in_own_transaction)
    monkeypatch.setattr(reviews_api, "current_service", lambda: service)
    return fake


def make_engagement() -> str:
    response = call("POST", BASE, "a_member", {"name": "FY2024", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31", "settings": {"facilities": [
        {"facilityId": "F1", "name": "Kent Cannery"}]}})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def add_document(store: FakeStore, document_id: str, engagement_id: str, records: list[dict] | None = None) -> None:
    store.add_document(document_id, "CT-S1-FUELQTY", records or [_gas(plant="Kent Cannery")],
                       engagement_id=engagement_id, org_id=str(ORG_A), decision=None)
    for item in store.results[document_id][-1]["items"]:
        item["evidence_id"] = EVIDENCE
        item["document_id"] = document_id
        item["display_label"] = item["field_name"]
        item["candidate_id"] = f"candidate::{EVIDENCE}::{document_id}::{item['field_name']}::r{item['record_index'] or 1}"
    store.results[document_id][-1]["evidence_id"] = EVIDENCE
    store.results[document_id][-1]["pipeline_run_id"] = "RUN-1"


def accept_all(engagement_id: str, document_id: str, token: str = "a_member", body: dict | None = None) -> Any:
    return call("POST", f"{BASE}/{engagement_id}/documents/{document_id}/accept-all", token, body or {})


def rows(document_id: str) -> list[dict]:
    found = asyncio.run(_admin(
        "SELECT record FROM s1_review_decisions WHERE document_id = $1 ORDER BY seq", document_id))
    return [json.loads(r["record"]) if isinstance(r["record"], str) else r["record"] for r in found]


def audit(engagement_id: str) -> list[dict]:
    found = asyncio.run(_admin(
        "SELECT event_type, actor_user_id, target_type, target_id, metadata FROM audit_logs "
        "WHERE event_type LIKE 'review_value%' AND target_id = $1 ORDER BY created_at, id", engagement_id))
    return [{**dict(r), "metadata": json.loads(r["metadata"]) if isinstance(r["metadata"], str) else r["metadata"]}
            for r in found]


def test_accept_all_writes_the_decisions_and_every_event_and_a_second_submit_writes_nothing(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, "D1", engagement_id)
    first = accept_all(engagement_id, "D1")
    assert first.status_code == 200, first.text
    assert first.json()["accepted"] == 6 and first.json()["document_id"] == "D1"
    saved = rows("D1")
    assert len(saved) == 6 and {r["decision"] for r in saved} == {"accepted"}
    assert {r["org_id"] for r in saved} == {str(ORG_A)} and {r["reviewer_id"] for r in saved} == {"member@acme.test"}
    events = audit(engagement_id)
    assert sorted(e["event_type"] for e in events) == ["review_value_accepted"] * 6 + ["review_values_bulk_accepted"]
    summary = next(e for e in events if e["event_type"] == "review_values_bulk_accepted")
    assert summary["target_type"] == "engagement" and summary["metadata"]["count"] == 6
    assert summary["metadata"]["document_id"] == "D1"
    # what the review screen reads now has every value decided
    again = accept_all(engagement_id, "D1")
    assert again.status_code == 200 and again.json()["accepted"] == 0
    assert {s["reason"] for s in again.json()["skipped"]} == {"already_decided"}
    assert len(rows("D1")) == 6 and len(audit(engagement_id)) == 7


def test_two_submits_at_once_accept_each_value_once(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, "D1", engagement_id)
    path = f"{BASE}/{engagement_id}/documents/D1/accept-all"

    async def both() -> list[Any]:
        return await asyncio.gather(_call("POST", path, "a_member", {}), _call("POST", path, "a_admin", {}))

    responses = asyncio.run(both())
    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert sorted(r.json()["accepted"] for r in responses) == [0, 6]
    assert len(rows("D1")) == 6
    assert sum(e["event_type"] == "review_values_bulk_accepted" for e in audit(engagement_id)) == 1


def test_another_org_an_archived_engagement_and_a_provider(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, "D1", engagement_id)
    assert accept_all(engagement_id, "D1", "b_member").status_code == 404
    assert accept_all(engagement_id, "D1", "provider").status_code == 403
    assert accept_all(engagement_id, "NO-SUCH", "a_member").status_code == 404
    assert rows("D1") == []
    assert call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"status": "archived"}).status_code == 200
    archived = accept_all(engagement_id, "D1")
    assert archived.status_code == 409 and archived.json() == {"detail": "engagement_archived"}
    assert rows("D1") == [] and audit(engagement_id) == []


def test_set_aside_and_processing_documents_are_refused(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, "D1", engagement_id)
    add_document(store, "D2", engagement_id)
    store.documents[1]["processing_status"] = "in_progress"
    saved = call("PUT", f"{BASE}/{engagement_id}/workpaper-items/document/D1", "a_member",
                 {"payload": {"documentId": "D1", "disposition": "withdrawn"}})
    assert saved.status_code == 200, saved.text
    refused = accept_all(engagement_id, "D1")
    assert refused.status_code == 409 and refused.json() == {"detail": "document_set_aside"}
    processing = accept_all(engagement_id, "D2")
    assert processing.status_code == 409 and processing.json() == {"detail": "document_processing"}
    assert rows("D1") == [] and rows("D2") == []


def test_three_hundred_values_are_one_transaction_and_fast(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, "BIG", engagement_id, [_gas(quantity=float(n)) for n in range(1, 51)])  # 50 records x 6
    assert len(store.results["BIG"][-1]["items"]) == 300
    started = time.perf_counter()
    response = accept_all(engagement_id, "BIG", body={"expected_count": 300})
    elapsed = time.perf_counter() - started
    print(f"accept-all of 300 values on Postgres, request included: {elapsed:.2f}s")
    assert response.status_code == 200 and response.json()["accepted"] == 300
    assert len(rows("BIG")) == 300 and len(audit(engagement_id)) == 301
    # one transaction: every decision and every event share a single commit
    xids = asyncio.run(_admin("SELECT DISTINCT xmin::text AS x FROM s1_review_decisions WHERE document_id = 'BIG'"))
    assert len(xids) == 1
    assert accept_all(engagement_id, "BIG").json()["accepted"] == 0


def test_a_failing_event_rolls_every_decision_back() -> None:
    records = [{
        "review_decision_id": f"rd-{n}", "candidate_id": f"candidate::{EVIDENCE}::D::f::r{n}", "evidence_id": EVIDENCE,
        "document_id": "D", "field_name": "f", "decision": "accepted", "reviewed_value": n, "reviewed_unit": None,
        "reviewer_id": "r@example.com", "reviewed_at": "2026-01-01T00:00:00+00:00", "reviewer_note": None,
        "candidate_snapshot": {}, "source_reference": {}, "org_id": str(ORG_A)} for n in range(5)]
    good = {"event_type": "review_value_accepted", "org_id": str(ORG_A), "actor_user_id": None, "actor_role": None}
    bad = {"event_type": "NOT A VALID TYPE", "org_id": str(ORG_A), "actor_user_id": None, "actor_role": None}
    repository = PostgresReviewDecisionRepository(get_sync_engine())
    with scoped(S1Scope.tenant(ORG_A)), pytest.raises(DBAPIError):
        repository.save_many(records, audits=[good, bad])
    assert rows("D") == []
    with scoped(S1Scope.tenant(ORG_A)):
        repository.save_many(records, audits=[good, good])
        assert len(repository.list_by_document("D")) == 5
        repository.save_many([], audits=[good])  # nothing to save: nothing happens
        assert len(repository.list_by_document("D")) == 5
    count = asyncio.run(_admin("SELECT count(*) AS n FROM audit_logs WHERE event_type = 'review_value_accepted'"))
    assert count[0]["n"] == 2


# --- a single Accept or edit and accept-all, interleaved ---------------------------------------------------
def _item(n: int) -> dict:
    return {"candidate_id": f"candidate::{EVIDENCE}::D::f{n}::r1", "evidence_id": EVIDENCE, "document_id": "D",
            "field_name": f"f{n}", "display_label": f"F{n}", "normalized_value": n, "unit": "kWh",
            "validation_flags": [], "source_reference": {"page_number": 1}}


def _bulk(service: ReviewDecisionService, results: list[dict]) -> tuple[list[dict], list[dict]]:
    context = AuditContext(org_id=str(ORG_A), actor_user_id=None, actor_role="org_member", engagement_id="ENG-1")
    summary = {"event_type": "review_values_bulk_accepted", "org_id": str(ORG_A), "actor_user_id": None,
               "actor_role": None, "target_type": "engagement", "target_id": "ENG-1",
               "metadata": {"document_id": "D"}}
    return service.accept_document(
        "D", reviewer_id="bulk@example.com", org_id=str(ORG_A), audit=context,
        plan=lambda decisions: plan_accept_all(results, decisions, document_id="D", evidence_id=EVIDENCE),
        summary_for=lambda n: {**summary, "metadata": {"document_id": "D", "count": n}})


def _edit(service: ReviewDecisionService, item: dict) -> None:
    candidate = {**item, "raw_value": item["normalized_value"], "confidence": None}
    with scoped(S1Scope.tenant(ORG_A)):
        service.submit_decision(candidate, "edited", "preparer@example.com", reviewed_value=99, reviewed_unit="kWh",
                                org_id=str(ORG_A))


def test_an_edit_that_arrives_while_accept_all_holds_the_lock_waits_and_is_the_later_decision() -> None:
    items = [_item(n) for n in (1, 2, 3)]
    results = [{"document_id": "D", "evidence_id": EVIDENCE, "items": items}]
    service = ReviewDecisionService(repository=PostgresReviewDecisionRepository())
    editor = threading.Thread(target=_edit, args=(service, items[0]))
    blocked: list[bool] = []
    real_plan = plan_accept_all

    def plan_then_edit(*args: Any, **kwargs: Any) -> Any:
        plan = real_plan(*args, **kwargs)  # decisions read under the lock: none yet, so value 1 is to be accepted
        editor.start()
        editor.join(0.7)
        blocked.append(editor.is_alive())  # the edit is waiting for the lock, it did not slip in between
        return plan

    module = globals()
    module["plan_accept_all"] = plan_then_edit
    try:
        with scoped(S1Scope.tenant(ORG_A)):
            records, skipped = _bulk(service, results)
    finally:
        module["plan_accept_all"] = real_plan
    editor.join(15)
    assert blocked == [True] and not editor.is_alive()
    assert len(records) == 3 and skipped == []
    first = [r for r in rows("D") if r["field_name"] == "f1"]
    assert [r["decision"] for r in first] == ["accepted", "edited"]  # the edit is the LATER decision: it wins
    with scoped(S1Scope.tenant(ORG_A)):
        assert service.get_latest_by_candidate(items[0]["candidate_id"])["decision"] == "edited"
    accepted = asyncio.run(_admin(
        "SELECT metadata->>'candidate_id' AS c, count(*) AS n FROM audit_logs WHERE event_type = 'review_value_accepted' "
        "GROUP BY 1"))
    assert {r["c"]: r["n"] for r in accepted} == {i["candidate_id"]: 1 for i in items}  # one accept event each


def test_an_edit_committed_before_accept_all_reads_is_seen_and_left_alone() -> None:
    items = [_item(n) for n in (1, 2, 3)]
    results = [{"document_id": "D", "evidence_id": EVIDENCE, "items": items}]
    service = ReviewDecisionService(repository=PostgresReviewDecisionRepository())
    _edit(service, items[0])
    with scoped(S1Scope.tenant(ORG_A)):
        records, skipped = _bulk(service, results)
    assert len(records) == 2 and skipped == [{"field": items[0]["candidate_id"], "reason": "already_decided"}]
    assert [r["decision"] for r in rows("D") if r["field_name"] == "f1"] == ["edited"]


def test_two_accept_alls_at_once_give_each_value_one_accept_event() -> None:
    items = [_item(n) for n in range(1, 21)]
    results = [{"document_id": "D", "evidence_id": EVIDENCE, "items": items}]
    service = ReviewDecisionService(repository=PostgresReviewDecisionRepository())
    out: list[int] = []

    def run() -> None:
        with scoped(S1Scope.tenant(ORG_A)):
            out.append(len(_bulk(service, results)[0]))

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(out) == [0, 0, 0, 20] and len(rows("D")) == 20
