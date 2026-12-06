"""DB-5: POST /v1/engagements/{id}/documents/{doc_id}/type-confirmation.

Stores in memory; the engagement lookup and the audit writer are stubbed (the Postgres side is in
tests/db/test_type_confirmations_db.py). No AI call is made here."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.api import documents as documents_api
from backend.app.api import type_confirmation as route
from backend.app.core.db import get_db_session
from backend.app.main import app
from backend.app.repositories.document_repository import InMemoryDocumentRepository
from backend.app.repositories.extraction_result_repository import InMemoryExtractionResultRepository
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.services import document_audit
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.type_confirmation import TYPE_UNCONFIRMED
from backend.tests.api.conftest import ORG_A, ORG_B

ENG = "ENG-1"
FUEL, REFR = "CT-S1-FUELQTY", "CT-S1-REFRSVC"
URL = "/v1/engagements/{eng}/documents/{doc}/type-confirmation"


@pytest.fixture
def env(tmp_path: Path, act_as: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    storage = LocalStorageService(tmp_path / "uploads")
    documents = InMemoryDocumentRepository()
    uploads = DocumentUploadService(storage_service=storage, document_repository=documents,
                                    clock=lambda: "2026-01-01T00:00:00+00:00")
    runs, results = InMemoryPipelineRunRepository(), InMemoryExtractionResultRepository()
    pipeline = PipelineOrchestrationService(pipeline_repository=runs, extraction_result_repository=results)
    originals = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service)
    documents_api.configure_services(upload_service=uploads, pipeline_service=pipeline, storage_service=storage)
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(document_audit, "write_audit_event_in_own_transaction", events.append)
    from backend.app.core.config import get_settings

    monkeypatch.setattr(documents_api, "get_settings",
                        lambda: get_settings().model_copy(update={"s1_ai_routing_shadow": True}))  # the double-check is on
    state = {"status": "active"}

    async def open_engagement(engagement_id: str, user: Any, db: Any) -> dict[str, Any]:
        if engagement_id != ENG:
            raise HTTPException(status_code=404, detail="Engagement not found.")
        if state["status"] != "active":
            raise HTTPException(status_code=409, detail="Engagement is archived.")
        return {"id": ENG, "org_id": ORG_A, "status": "active"}

    async def no_db() -> Iterator[None]:
        yield None

    monkeypatch.setattr(route, "require_open_engagement", open_engagement)
    app.dependency_overrides[get_db_session] = no_db
    act_as("org_member", ORG_A)

    def add(doc: str = "D", *, org: Any = ORG_A, engagement: str = ENG, run_type: str | None = FUEL,
            disagrees: bool | None = True, flagged: bool = True) -> str:
        documents.save({
            "document_id": doc, "engagement_id": engagement, "evidence_id": "EV-1", "file_name": f"{doc}.pdf",
            "mime_type": "application/pdf", "storage_uri": f"local-data/uploads/{org}/{engagement}/EV-1/{doc}.pdf",
            "document_role": "source_evidence", "document_type": None, "uploaded_by": "seed@example.com",
            "uploaded_at": "2026-01-01T00:00:00+00:00", "processing_status": "completed", "org_id": str(org)})
        runs.save({"pipeline_run_id": f"RUN-{doc}", "engagement_id": engagement, "evidence_id": "EV-1",
                   "document_id": doc, "status": "completed", "canonical_type_id": run_type, "org_id": str(org),
                   **({"ai_routing": {"canonical_type_id": REFR, "quote": "q", "line": "L1", "reason_code": "title",
                                      "page_number": 1, "used": False, "disagrees": disagrees,
                                      "review_required": True}} if disagrees is not None else {})})
        results.save({"document_id": doc, "evidence_id": "EV-1", "canonical_type_id": run_type, "org_id": str(org),
                      "pipeline_run_id": f"RUN-{doc}", "candidate_count": 1, "created_at": "2026-01-01T00:00:00+00:00",
                      "items": [{"candidate_id": f"candidate::EV-1::{doc}::fuel_type", "evidence_id": "EV-1",
                                 "document_id": doc, "field_name": "fuel_type", "normalized_value": "diesel",
                                 "validation_flags": [TYPE_UNCONFIRMED] if flagged else []}]})
        return doc

    try:
        yield {"client": TestClient(app), "add": add, "events": events, "state": state, "act_as": act_as,
               "pipeline": pipeline}
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        documents_api.configure_services(upload_service=originals[0], pipeline_service=originals[1],
                                         storage_service=originals[2])


def _post(env: dict[str, Any], doc: str = "D", type_id: str | None = FUEL, eng: str = ENG):
    return env["client"].post(URL.format(eng=eng, doc=doc), json={"canonical_type_id": type_id})


def _confirmed(env: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in env["events"] if e["event_type"] == "document_type_confirmed"]


def test_a_confirmation_is_stored_audited_once_and_answers_the_document(env: dict[str, Any]) -> None:
    env["add"]()
    response = _post(env)
    assert response.status_code == 200
    body = response.json()
    assert body["document_id"] == "D" and body["type_confirmation"]["canonical_type_id"] == FUEL
    assert body["type_confirmation"]["confirmed_by"] == "org_member.aaaaaaaa@example.com"
    (event,) = _confirmed(env)
    assert event["target_type"] == "engagement" and event["target_id"] == ENG
    assert event["metadata"] == {"document_id": "D", "canonical_type_id": FUEL}
    # a second click (or second tab) is a no-op success: same row, no second audit event
    again = _post(env)
    assert again.status_code == 200 and again.json()["type_confirmation"] == body["type_confirmation"]
    assert len(_confirmed(env)) == 1


def test_the_hold_is_lifted_where_the_values_are_served(env: dict[str, Any]) -> None:
    env["add"]()
    url = "/v1/documents/D/extraction-result/latest"
    assert env["client"].get(url).json()["items"][0]["validation_flags"] == [TYPE_UNCONFIRMED]
    assert _post(env).status_code == 200
    assert env["client"].get(url).json()["items"][0]["validation_flags"] == []
    assert "type_confirmation" in env["client"].get("/v1/documents/D").json()


def test_a_document_nobody_confirmed_shows_no_confirmation(env: dict[str, Any]) -> None:
    env["add"]()
    assert "type_confirmation" not in env["client"].get("/v1/documents/D").json()


def test_another_orgs_document_is_a_404_and_nothing_is_stored(env: dict[str, Any]) -> None:
    env["add"]("X", org=ORG_B)
    response = _post(env, "X")
    assert response.status_code == 404 and not _confirmed(env)
    assert env["pipeline"].type_confirmation_store.confirmed_pairs(str(ORG_B), ["X"]) == set()
    assert _post(env, "missing").status_code == 404


def test_a_document_of_another_engagement_is_a_404(env: dict[str, Any]) -> None:
    env["add"]("Y", engagement="ENG-2")
    assert _post(env, "Y").status_code == 404 and not _confirmed(env)
    assert _post(env, "Y", eng="ENG-9").status_code == 404  # an engagement the caller cannot see


def test_a_type_that_is_not_the_documents_current_type_is_409_type_changed(env: dict[str, Any]) -> None:
    env["add"]()
    response = _post(env, type_id=REFR)
    assert response.status_code == 409 and response.json()["detail"] == "type_changed"
    assert not _confirmed(env)


def test_nothing_to_confirm_without_a_disagreement(env: dict[str, Any]) -> None:
    env["add"]("A", disagrees=None, flagged=False)   # the AI agreed: no ai_routing record
    env["add"]("B", disagrees=False, flagged=False)
    env["add"]("C", run_type=None, disagrees=None, flagged=False)  # no type at all
    for doc in ("A", "B", "C"):
        response = _post(env, doc)
        assert response.status_code == 409 and response.json()["detail"] == "nothing_to_confirm", doc
    assert not _confirmed(env)


def test_an_archived_engagement_is_409(env: dict[str, Any]) -> None:
    env["add"]()
    env["state"]["status"] = "archived"
    response = _post(env)
    assert response.status_code == 409 and response.json()["detail"] == "engagement_archived"
    assert not _confirmed(env)


def test_only_a_writer_may_confirm_and_the_body_is_checked(env: dict[str, Any]) -> None:
    env["add"]()
    env["act_as"]("provider_admin")
    assert _post(env).status_code == 403
    env["act_as"]("org_member", ORG_A)
    for bad in (None, "", " " * 0):
        assert _post(env, type_id=bad).status_code == 422
    assert env["client"].post(URL.format(eng=ENG, doc="D"), json={"canonical_type_id": FUEL, "x": 1}).status_code == 422
    assert not _confirmed(env)


def test_with_the_double_check_off_the_document_view_does_no_confirmation_lookup(env: dict[str, Any],
                                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    env["add"]()
    assert _post(env).status_code == 200
    store = env["pipeline"].type_confirmation_store
    seen: list[str] = []
    original = store.get
    monkeypatch.setattr(store, "get", lambda *a: (seen.append("get"), original(*a))[1])
    from backend.app.core.config import get_settings

    monkeypatch.setattr(documents_api, "get_settings", lambda: get_settings().model_copy(update={"s1_ai_routing_shadow": False}))
    assert "type_confirmation" not in env["client"].get("/v1/documents/D").json() and seen == []
    monkeypatch.setattr(documents_api, "get_settings", lambda: get_settings().model_copy(update={"s1_ai_routing_shadow": True}))
    assert "type_confirmation" in env["client"].get("/v1/documents/D").json() and seen == ["get"]
