"""GET /engagements/{id}/documents/review-state: the Supporting documents screen's three per-document reads
(latest run, latest extraction result, reviews) for every document in one request.

* it answers, for every document, exactly what the per-document routes answer (the two share their code, and the
  comparison below proves it on a hostile mix: no read, no run, a re-read, hand-added values);
* it reads the stores a fixed number of times, whatever the document count, and answers 300 documents quickly;
* who may call it (a non-member, a client user) is in test_engagement_access.py, which runs the real guard.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import documents as documents_api
from backend.app.api import pipeline as pipeline_api
from backend.app.api import reviews as reviews_api
from backend.app.main import app
from backend.app.repositories.extraction_result_repository import InMemoryExtractionResultRepository
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.repositories.review_repository import InMemoryReviewDecisionRepository
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.review_decision_service import ReviewDecisionService
from backend.tests.api.conftest import ORG_A, ORG_B, make_user, owned_upload_service, seeded_document

N = 300


def _item(evidence_id: str, document_id: str, field: str, value: Any, record: int = 1) -> dict[str, Any]:
    return {"candidate_id": f"candidate::{evidence_id}::{document_id}::{field}::r{record}", "evidence_id": evidence_id,
            "document_id": document_id, "field_name": field, "normalized_value": value, "unit": None,
            "validation_flags": [], "record_index": record,
            "source_reference": {"document_id": document_id, "page_number": 1, "text_snippet": f"{field} {value}"}}


@pytest.fixture
def world(tmp_path: Path, act_as: Any) -> Iterator[dict[str, Any]]:
    runs = InMemoryPipelineRunRepository()
    results = InMemoryExtractionResultRepository()
    decisions = InMemoryReviewDecisionRepository()
    docs = []
    for n in range(N):
        document_id, evidence_id = f"DOC-{n}", f"EV-{n}"
        docs.append({**seeded_document(evidence_id, ORG_A, document_id), "engagement_id": "ENG-1"})
        if n % 10 == 9:
            continue  # never read: no run, no result, no decisions (the per-document routes answer 404 / [])
        runs.save({"pipeline_run_id": f"RUN-{n}", "engagement_id": "ENG-1", "evidence_id": evidence_id,
                   "document_id": document_id, "processing_run_id": f"PR-{n}", "status": "completed",
                   "stage_statuses": {}, "canonical_type_id": "CT-S1-FUELQTY", "candidate_count": 4,
                   "found_candidate_count": 4, "warnings": [], "errors": [], "org_id": str(ORG_A),
                   "created_at": "2026-01-01T00:00:00+00:00"})
        items = [_item(evidence_id, document_id, f, v) for f, v in
                 (("fuel_type", "natural_gas"), ("activity_quantity", 58.92), ("activity_unit", "MMBtu"),
                  ("facility_name", "Müller Käserei – Zürich"))]
        results.save({"document_id": document_id, "evidence_id": evidence_id, "pipeline_run_id": f"RUN-{n}",
                      "canonical_type_id": "CT-S1-FUELQTY", "org_id": str(ORG_A), "candidate_count": len(items),
                      "items": items, "created_at": "2026-01-01T00:00:00+00:00"})
        if n % 3 == 0:
            for k, item in enumerate(items[:2]):
                decisions.save({"review_decision_id": f"rd-{n}-{k}", "candidate_id": item["candidate_id"],
                                "evidence_id": evidence_id, "document_id": document_id,
                                "field_name": item["field_name"], "decision": "accepted",
                                "reviewed_value": item["normalized_value"], "reviewer_id": "k.lee@example.com",
                                "reviewed_at": "2026-01-02T10:00:00+00:00", "candidate_snapshot": item,
                                "org_id": str(ORG_A)})
        if n % 7 == 0:  # a re-read after the decision: the first read's candidates are gone
            results.save({"document_id": document_id, "evidence_id": evidence_id, "pipeline_run_id": f"RUN-{n}b",
                          "canonical_type_id": "CT-S1-FUELQTY", "org_id": str(ORG_A), "candidate_count": 1,
                          "items": [_item(evidence_id, document_id, "fuel_type", "diesel", 2)],
                          "created_at": "2026-01-03T00:00:00+00:00"})
    # another organization's document under the same engagement id: never shown to org A
    docs.append({**seeded_document("EV-X", ORG_B, "DOC-X"), "engagement_id": "ENG-1"})
    results.save({"document_id": "DOC-X", "evidence_id": "EV-X", "canonical_type_id": "CT-S1-FUELQTY",
                  "org_id": str(ORG_B), "candidate_count": 0, "items": [], "created_at": "2026-01-01T00:00:00+00:00"})

    originals = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service,
                 reviews_api._service)
    pipeline = PipelineOrchestrationService(pipeline_repository=runs, extraction_result_repository=results)
    original_pipeline_api = pipeline_api.current_service()
    documents_api.configure_services(upload_service=owned_upload_service(tmp_path, docs), pipeline_service=pipeline)
    pipeline_api.configure_service(pipeline)  # the per-document latest-run route reads its own service
    reviews_api.configure_service(ReviewDecisionService(repository=decisions))
    act_as("org_member", ORG_A)
    try:
        yield {"client": TestClient(app), "results": results, "decisions": decisions, "runs": runs}
    finally:
        documents_api.configure_services(upload_service=originals[0], pipeline_service=originals[1],
                                         storage_service=originals[2])
        reviews_api.configure_service(originals[3])
        pipeline_api.configure_service(original_pipeline_api)


def test_every_document_gets_what_the_three_per_document_reads_give(world: dict[str, Any]) -> None:
    client: TestClient = world["client"]
    body = client.get("/v1/engagements/ENG-1/documents/review-state").json()
    assert body["engagement_id"] == "ENG-1"
    items = {i["document_id"]: i for i in body["items"]}
    assert len(items) == N and "DOC-X" not in items  # org B's document is not listed for org A

    for n in range(N):
        document_id, evidence_id = f"DOC-{n}", f"EV-{n}"
        item = items[document_id]
        run = client.get(f"/v1/pipeline/evidence/{evidence_id}/latest-run")
        result = client.get(f"/v1/documents/{document_id}/extraction-result/latest")
        reviews = client.get(f"/v1/documents/{document_id}/reviews")
        assert item["evidence_id"] == evidence_id
        assert item["latest_run"] == (run.json() if run.status_code == 200 else None), document_id
        assert item["extraction_result"] == (result.json() if result.status_code == 200 else None), document_id
        assert item["reviews"] == reviews.json(), document_id
    # the mix really is hostile: unread documents, decisions, and re-reads that void decisions
    assert items["DOC-9"]["latest_run"] is None and items["DOC-9"]["extraction_result"] is None
    assert items["DOC-0"]["reviews"] and all(r["applies_to_candidate_id"] is None for r in items["DOC-0"]["reviews"])
    assert any(i["reviews"] and all(r["live"] for r in i["reviews"]) for i in items.values())


def test_a_run_of_another_engagement_for_the_same_evidence_is_not_counted(world: dict[str, Any]) -> None:
    world["runs"].save({"pipeline_run_id": "RUN-other", "engagement_id": "ENG-2", "evidence_id": "EV-1",
                        "document_id": "DOC-elsewhere", "processing_run_id": "PR-x", "status": "failed",
                        "stage_statuses": {}, "org_id": str(ORG_A), "created_at": "2026-02-01T00:00:00+00:00"})
    item = next(i for i in world["client"].get("/v1/engagements/ENG-1/documents/review-state").json()["items"]
                if i["document_id"] == "DOC-1")
    assert item["latest_run"]["pipeline_run_id"] == "RUN-1" and item["latest_run"]["engagement_id"] == "ENG-1"


def test_an_engagement_over_the_cap_is_refused_with_a_clear_413(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(documents_api, "REVIEW_STATE_MAX_DOCUMENTS", N - 1)
    response = world["client"].get("/v1/engagements/ENG-1/documents/review-state")
    assert response.status_code == 413 and "more than 2,000 documents" in response.json()["detail"]


def test_it_reads_each_store_once_whatever_the_document_count(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"results_by_document": 0, "decisions_by_document": 0, "runs": 0}
    pipeline = documents_api._pipeline_service
    for name, key in (("list_extraction_results_by_document", "results_by_document"),):
        original = getattr(pipeline, name)

        def counted(*a: Any, _original: Any = original, _key: str = key, **k: Any) -> Any:
            calls[_key] += 1
            return _original(*a, **k)

        monkeypatch.setattr(pipeline, name, counted)
    review_service = reviews_api._service
    original_by_document = review_service.list_by_document

    def counted_decisions(*a: Any, **k: Any) -> Any:
        calls["decisions_by_document"] += 1
        return original_by_document(*a, **k)

    monkeypatch.setattr(review_service, "list_by_document", counted_decisions)
    original_runs = world["runs"].list_by_engagement

    def counted_runs(*a: Any, **k: Any) -> Any:
        calls["runs"] += 1
        return original_runs(*a, **k)

    monkeypatch.setattr(world["runs"], "list_by_engagement", counted_runs)

    assert world["client"].get("/v1/engagements/ENG-1/documents/review-state").status_code == 200
    # no per-document read at all; the engagement's runs are read once
    assert calls == {"results_by_document": 0, "decisions_by_document": 0, "runs": 1}


def test_300_documents_answer_in_one_request_and_quickly(world: dict[str, Any]) -> None:
    client: TestClient = world["client"]
    client.get("/v1/engagements/ENG-1/documents/review-state")  # warm up
    started = time.perf_counter()
    response = client.get("/v1/engagements/ENG-1/documents/review-state")
    batch = time.perf_counter() - started
    assert response.status_code == 200 and len(response.json()["items"]) == N
    print(f"review-state, {N} documents: {batch * 1000:.0f} ms in one request (in-memory stores)")
    assert batch < 5.0


def test_a_decision_of_another_organization_is_never_shown(world: dict[str, Any]) -> None:
    world["decisions"].save({"review_decision_id": "rd-foreign", "candidate_id": "candidate::EV-1::DOC-1::fuel_type::r1",
                             "evidence_id": "EV-1", "document_id": "DOC-1", "field_name": "fuel_type",
                             "decision": "rejected", "reviewer_id": "x@other.example", "org_id": str(ORG_B)})
    body = world["client"].get("/v1/engagements/ENG-1/documents/review-state").json()
    item = next(i for i in body["items"] if i["document_id"] == "DOC-1")
    assert all(r["review_decision_id"] != "rd-foreign" for r in item["reviews"])
    assert make_user("org_member", ORG_A).org_id == ORG_A
