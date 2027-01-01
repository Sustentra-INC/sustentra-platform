"""PRO-124: the random sequences of ``document_total_model`` on the real route functions, with the database replaced by
memory, so that many run in a few seconds. The same sequences run over HTTP on Postgres in
``tests/db/test_document_total_sequences_db.py``. Fictional data only."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from backend.app.api import added_values
from backend.app.api import document_record as record_api
from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import reviews as reviews_api
from backend.app.core.auth import CurrentUser
from backend.app.repositories.review_repository import InMemoryReviewDecisionRepository
from backend.app.services import calculation_lines as cl
from backend.app.services import document_record as rec
from backend.app.services import document_total as dt
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.app.services.review_bulk_service import candidate_of, plan_accept_all
from backend.app.services.review_decision_service import AuditContext, ReviewDecisionService
from backend.tests.added_values_support import EVIDENCE, extraction_result
from backend.tests.document_total_model import DOC, Warnings, accepted_numbers, counted_lines, run_sequence, schedules
from backend.tests.services.test_engagement_recalculation_service import FakeStore

ORG = UUID("aaaaaaaa-0000-0000-0000-0000000000e1")
ENGAGEMENT = "aaaaaaaa-1111-0000-0000-0000000000e1"
SEQUENCES, STEPS = 200, 25


class MemoryStore(FakeStore):
    service: ReviewDecisionService

    def list_by_document(self, document_id: str) -> list[dict]:
        return self.service.list_by_document(document_id)


class MemoryDriver:
    dated = False  # whether each read has its own time, as on the server, or all of them one from before every decision

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.fault: str | None = None
        self.payload: dict[str, Any] = {}
        self.engagement: dict[str, Any] = {
            "id": ENGAGEMENT, "org_id": ORG, "client_name": "Acme Foods", "settings": {}, "status": "active",
            "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31"}
        self.user = CurrentUser(id=UUID(int=1), email="member@acme.test", role="org_member", org_id=ORG, first_name="Mia",
                                last_name="Ember", full_name="Mia Ember", org_slug="acme", session_id=UUID(int=2))
        self.request: Any = SimpleNamespace(state=SimpleNamespace(), client=None, headers={})
        driver = self

        class Repository(InMemoryReviewDecisionRepository):
            def _records(self) -> list[dict]:
                return list(self._store)  # not copied at each read: nothing may change a stored decision

            def run_locked(self, document_id: str, decide: Any) -> Any:
                if driver.fault == "before":
                    raise HTTPException(503, "process_died")
                answer = super().run_locked(document_id, decide)
                if driver.fault == "after":
                    raise HTTPException(503, "process_died")
                return answer

        self.service = ReviewDecisionService(repository=Repository(), audit_writer=lambda event: None)
        self.store = store = MemoryStore()
        store.service = self.service
        store.documents.append({"document_id": DOC, "engagement_id": ENGAGEMENT, "org_id": str(ORG), "evidence_id": EVIDENCE,
                                "file_name": "bill.pdf", "processing_status": "completed"})
        uploads = SimpleNamespace(get_document=lambda document_id: store.documents[0],
                                  list_documents_by_evidence=lambda evidence_id: store.documents)

        async def engagement(*args: Any, **kwargs: Any) -> dict[str, Any]:
            return self.engagement

        async def stored(*args: Any, **kwargs: Any) -> dict[str, Any]:
            return self.payload

        async def save(db: Any, engagement: Any, user: Any, document_id: str, payload: dict, state: dict) -> None:
            if self.fault == "draft":
                raise HTTPException(503, "process_died")
            # as JSON, as the table keeps it
            self.payload = json.loads(json.dumps(record_api._with_state(document_id, payload, state)))

        for module, name, value in (
                (record_api, "_locked", engagement), (record_api, "_visible", engagement), (record_api, "_stored", stored),
                (record_api, "_save", save), (added_values, "_guard_writable", lambda *a, **k: None),
                (tree_api, "_service", lambda: EvidenceTreeService(store, store, store)),
                (documents_api, "current_pipeline_service", lambda: store),
                (documents_api, "current_upload_service", lambda: uploads),
                (reviews_api, "current_pipeline_service", lambda: store),
                (reviews_api, "current_upload_service", lambda: uploads),
                (reviews_api, "current_service", lambda: self.service), (reviews_api, "_service", self.service),
                (reviews_api, "_latest_run_id", lambda *a: None), (reviews_api, "require_evidence", lambda *a: None),
                (reviews_api, "refuse_archived_document", lambda *a: None), (reviews_api, "_refuse_if_locked", lambda *a: None),
                (reviews_api.engagement_service, "get_engagement", engagement), (reviews_api, "_saved_decision", stored)):
            monkeypatch.setattr(module, name, value)

    def run(self, route: Any, *args: Any) -> tuple[int, Any]:
        try:
            answer = asyncio.run(route(*args))
        except HTTPException as exc:
            return exc.status_code, {"detail": exc.detail}
        return (answer.status_code, json.loads(bytes(answer.body))) if isinstance(answer, JSONResponse) \
            else (200, json.loads(json.dumps(answer)))

    def show(self) -> dict[str, Any]:
        return self.run(record_api.get_record, ENGAGEMENT, DOC, self.user, None)[1]

    def save(self, record: dict[str, Any], version: str) -> tuple[int, Any]:
        body = record_api.RecordIn(**record, version=version)
        return self.run(record_api.save_record, ENGAGEMENT, DOC, body, self.request, self.user, {}, None)

    def accept(self) -> tuple[int, Any]:
        return self.run(record_api.accept_record, ENGAGEMENT, DOC, self.request, None, self.user, {}, None)

    def undo(self) -> tuple[int, Any]:
        return self.run(record_api.undo_accept, ENGAGEMENT, DOC, self.request, None, self.user, {}, None)

    def placing(self) -> dt.Placing:
        return dt.Placing.of(self.engagement, {DOC: self.payload}, lambda: tree_api._service().reference)

    def accept_all(self) -> tuple[int, Any]:
        try:
            records, _ = self.service.accept_document(
                DOC, reviewer_id="member@acme.test", org_id=str(ORG), audit=AuditContext(str(ORG), None, None),
                plan=lambda decisions: plan_accept_all(self.store.results[DOC], decisions, document_id=DOC,
                                                       evidence_id=EVIDENCE, placing=self.placing()),
                summary_for=lambda n: {"event_type": "review_values_bulk_accepted"})
        except HTTPException as exc:
            return exc.status_code, {"detail": exc.detail}
        return 200, {"accepted": len(records)}

    def decide(self, one: dict[str, Any], decision: str, value: Any, unit: str | None) -> tuple[int, Any]:
        body = reviews_api.ReviewDecisionRequest(candidate=candidate_of(one), decision=decision, reviewed_value=value,
                                                 reviewed_unit=unit, reviewer_note="checked")

        async def route() -> Any:
            return await run_in_threadpool(reviews_api.review_field, EVIDENCE, one["field_name"], body, self.request,
                                           self.user, None)

        return self.run(route)

    def accept_others(self, items: list[dict[str, Any]]) -> None:
        for one in items:
            self.service.submit_decision(candidate_of(one), "accepted", "member@acme.test", org_id=str(ORG))

    def read_again(self, items: list[dict[str, Any]]) -> None:
        result = extraction_result(items, str(ORG), document_id=DOC)
        if self.dated:
            result["created_at"] = datetime.now(timezone.utc).isoformat()
        self.store.results.setdefault(DOC, []).append(result)

    def add(self, values: list[dict[str, Any]]) -> tuple[int, Any]:
        body = added_values.AddedValueRequest(record_index="new", more=values[1:], **values[0])

        async def route() -> Any:
            return await run_in_threadpool(added_values.add_value, DOC, body, self.request, self.user, None)

        return self.run(route)

    def decisions(self) -> list[dict[str, Any]]:
        return self.service.list_by_document(DOC)

    def remove(self, decision_id: str) -> tuple[int, Any]:
        async def route() -> Any:
            return await run_in_threadpool(added_values.remove_value, DOC, decision_id, self.request, self.user, None)

        return self.run(route)

    def setup(self, facilities: list[dict[str, Any]]) -> None:
        self.engagement = {**self.engagement, "settings": {"facilities": facilities}}

    def break_write(self, where: str | None) -> None:
        self.fault = where

    def recalculated(self) -> dict[str, Any]:
        service = EngagementRecalculationService(self.store, self.store, self.store)
        return service.recalculate(self.engagement, lambda record: True, {DOC: self.payload})

    def lines(self) -> dict[tuple[str, str], float]:
        return counted_lines(self.recalculated())

    def schedules(self, result: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        return schedules(tree_api._service(), self.engagement, {DOC: self.payload}, result)

    def warnings(self) -> Warnings:
        result = self.recalculated()
        return Warnings.of(result, {str(line["key"]): s["coverage"] for line, s in self.schedules(result)})

    def accepted_rows(self) -> dict[tuple[str, str], list[float]]:
        return accepted_numbers(self.schedules(self.recalculated()))

    def tree(self) -> dict[str, int]:
        (doc,) = tree_api._service().load(self.engagement, lambda record: True, {DOC: self.payload}).docs
        return {**cl.tally(doc.records), "records": len(doc.records)}

    def register(self) -> list[dict[str, Any]]:
        service = EngagementRecalculationService(self.store, self.store, self.store)
        return service.evidence_register(ENGAGEMENT, lambda record: True, self.placing())["values"]


@pytest.mark.parametrize("dated", [False, True])
@pytest.mark.parametrize("batch", range(10))
def test_each_figure_counts_once_or_waits_whatever_is_done_to_the_document(
        batch: int, dated: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MemoryDriver, "dated", dated)
    covered: Counter[str] = Counter()
    for seed in range(batch, SEQUENCES, 10):
        with monkeypatch.context() as patched:
            covered.update(run_sequence(MemoryDriver(patched), seed, STEPS))
    # the sequences reach what they are for
    assert covered["accept:total"] and covered["accept:own"] and covered["accept:409"] and covered["accept/after"], covered


@pytest.mark.parametrize("dated", [False, True])
def test_a_record_that_counts_nothing_has_no_accepted_values_row(dated: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """PRO-148: sequence 582 ends with the counting quantity turned down; its line listed 410 it does not count."""

    monkeypatch.setattr(MemoryDriver, "dated", dated)
    run_sequence(MemoryDriver(monkeypatch), 582, 19)


def test_a_total_is_stored_apart_from_the_read(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.tests.document_total_model import SETUPS, Meter, items_of

    driver = MemoryDriver(monkeypatch)
    driver.setup(SETUPS["one"])
    driver.read_again(items_of([Meter("GM-1", 100.1), Meter("GM-2", 50.2)]))
    assert driver.accept()[0] == 200
    assert rec.KEY not in driver.payload  # nothing but review decisions
    assert all(d["document_total"] for d in driver.service.list_by_document(DOC))
