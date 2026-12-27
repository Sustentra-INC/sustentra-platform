"""PRO-124: the random sequences of ``document_total_model`` over HTTP, on Postgres with RLS: the review decisions, the
saved drafts, Setup and the audit events are the real tables. More of them run in memory, on the same route functions, in
``tests/api/test_document_total_sequences.py``. Fictional data only."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.api import document_record as record_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import reviews as reviews_api
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.repositories.review_repository import PostgresReviewDecisionRepository
from backend.app.services import calculation_lines as cl
from backend.app.services import document_total as dt
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.review_bulk_service import candidate_of
from backend.tests.added_values_support import EVIDENCE, extraction_result
from backend.tests.db.test_document_record_db import BASE, DOC, make_engagement, seeded, store, url  # noqa: F401
from backend.tests.db.test_engagements import ORG_A, _admin, call, pytestmark  # noqa: F401
from backend.tests.document_total_model import Warnings, accepted_numbers, counted_lines, run_sequence, schedules
from backend.tests.services.test_engagement_recalculation_service import FakeStore

SEQUENCES, STEPS = 6, 12


class HttpDriver:
    def __init__(self, store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
        self.store, self.monkeypatch = store, monkeypatch
        self.engagement_id = make_engagement()
        self.writes = PostgresReviewDecisionRepository.run_locked
        self.drafts = record_api._save
        store.documents[:] = [{"document_id": DOC, "engagement_id": self.engagement_id, "org_id": str(ORG_A),
                               "evidence_id": EVIDENCE, "file_name": "bill.pdf", "mime_type": "application/pdf",
                               "processing_status": "completed"}]
        store.results.clear()

    def post(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        response = call(method, path, "a_member", body)
        return response.status_code, response.json()

    def show(self) -> dict[str, Any]:
        return self.post("GET", url(self.engagement_id))[1]

    def save(self, record: dict[str, Any], version: str) -> tuple[int, Any]:
        return self.post("PUT", url(self.engagement_id), {**record, "version": version})

    def accept(self) -> tuple[int, Any]:
        return self.post("POST", url(self.engagement_id, "/accept"))

    def undo(self) -> tuple[int, Any]:
        return self.post("POST", url(self.engagement_id, "/undo-accept"))

    def accept_all(self) -> tuple[int, Any]:
        return self.post("POST", f"{BASE}/{self.engagement_id}/documents/{DOC}/accept-all", {})

    def decide(self, one: dict[str, Any], decision: str, value: Any, unit: str | None) -> tuple[int, Any]:
        return self.post("PUT", f"/api/v1/evidence/{EVIDENCE}/fields/{one['field_name']}/review", {
            "candidate": candidate_of(one), "decision": decision, "reviewed_value": value, "reviewed_unit": unit,
            "reviewer_note": "checked"})

    def accept_others(self, items: list[dict[str, Any]]) -> None:
        with scoped(S1Scope.tenant(ORG_A)):
            for one in items:
                reviews_api.current_service().submit_decision(candidate_of(one), "accepted", "member@acme.test",
                                                              org_id=str(ORG_A))

    def read_again(self, items: list[dict[str, Any]]) -> None:
        self.store.results.setdefault(DOC, []).append(extraction_result(items, str(ORG_A), document_id=DOC))

    def add(self, values: list[dict[str, Any]]) -> tuple[int, Any]:
        status, body = self.post("POST", f"/api/v1/documents/{DOC}/added-values",
                                 {**values[0], "record_index": "new", "more": values[1:]})
        return 200 if status == 201 else status, body

    def decisions(self) -> list[dict[str, Any]]:
        with scoped(S1Scope.tenant(ORG_A)):
            return reviews_api.current_service().list_by_document(DOC)

    def remove(self, decision_id: str) -> tuple[int, Any]:
        response = call("DELETE", f"/api/v1/documents/{DOC}/added-values/{decision_id}", "a_member")
        return response.status_code, response.json() if response.content else None

    def setup(self, facilities: list[dict[str, Any]]) -> None:
        status, body = self.post("PATCH", f"{BASE}/{self.engagement_id}", {"settings": {"facilities": facilities}})
        assert status == 200, body

    def break_write(self, where: str | None) -> None:
        real = self.writes

        def fails(repository: Any, document_id: str, decide: Any) -> Any:
            if where == "after":  # committed, and nobody is told
                real(repository, document_id, decide)
            raise HTTPException(503, "process_died")

        async def no_draft(*args: Any, **kwargs: Any) -> None:
            raise HTTPException(503, "process_died")

        self.monkeypatch.setattr(PostgresReviewDecisionRepository, "run_locked", fails if where in ("before", "after") else real)
        self.monkeypatch.setattr(record_api, "_save", no_draft if where == "draft" else self.drafts)

    def engagement(self) -> tuple[dict[str, Any], dict[str, Any]]:
        row = self.post("GET", f"{BASE}/{self.engagement_id}")[1]
        found = asyncio.run(_admin("SELECT payload FROM workpaper_items WHERE kind = 'document' AND item_key = $1 "
                                   "AND engagement_id::text = $2", DOC, self.engagement_id))
        payload = found[0]["payload"] if found else {}
        return row, {DOC: json.loads(payload) if isinstance(payload, str) else payload}

    def service(self) -> EngagementRecalculationService:
        return EngagementRecalculationService(self.store, self.store, self.store)

    def recalculated(self) -> dict[str, Any]:
        row, decisions = self.engagement()
        with scoped(S1Scope.tenant(ORG_A)):
            return self.service().recalculate(row, lambda record: True, decisions)

    def lines(self) -> dict[tuple[str, str], float]:
        return counted_lines(self.recalculated())

    def schedules(self, result: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        row, decisions = self.engagement()
        with scoped(S1Scope.tenant(ORG_A)):
            return schedules(tree_api._service(), row, decisions, result)

    def warnings(self) -> Warnings:
        result = self.recalculated()
        return Warnings.of(result, {str(line["key"]): s["coverage"] for line, s in self.schedules(result)})

    def accepted_rows(self) -> dict[tuple[str, str], list[float]]:
        return accepted_numbers(self.schedules(self.recalculated()))

    def tree(self) -> dict[str, int]:
        row, decisions = self.engagement()
        with scoped(S1Scope.tenant(ORG_A)):
            (doc,) = tree_api._service().load(row, lambda record: True, decisions).docs
        return {**cl.tally(doc.records), "records": len(doc.records)}

    def register(self) -> list[dict[str, Any]]:
        row, decisions = self.engagement()
        with scoped(S1Scope.tenant(ORG_A)):
            return self.service().evidence_register(self.engagement_id, lambda record: True, dt.Placing.of(
                row, decisions, lambda: tree_api._service().reference))["values"]


def test_each_figure_counts_once_or_waits_through_the_real_routes(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    covered: Counter[str] = Counter()
    for seed in range(SEQUENCES):
        asyncio.run(_admin("TRUNCATE s1_review_decisions, s1_evidence_owners, workpaper_items"))
        with monkeypatch.context() as patched:
            covered.update(run_sequence(HttpDriver(store, patched), seed, STEPS))
    assert covered["accept:total"] and covered["accept:409"], covered
