from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.app.api import evidence as evidence_api
from backend.app.api.engagement_access import body_guard
from backend.app.api.s1_access import org_of, require_evidence, s1_writer, visible
from backend.app.core.auth import CurrentUser

from backend.app.services.reviewed_evidence import latest_items_per_document, reviews_for_latest_types, stale_decision_ids
from backend.app.services.s2_orchestration_service import (
    S2OrchestrationService,
    build_default_s2_orchestration_service,
)

router = APIRouter(prefix="/v1", tags=["methodology"])

_service = build_default_s2_orchestration_service()


def configure_service(service: S2OrchestrationService) -> None:
    """Swap the module-level service for tests."""

    global _service
    _service = service


class S2RunRequest(BaseModel):
    approved_evidence: dict[str, Any]
    runtime_condition_values: dict[str, Any] | None = None
    persist_methodology_values: bool = Field(default=False)


def _without_stale_fields(stored: dict[str, Any], user: CurrentUser) -> dict[str, Any]:
    """The stored approved evidence without the fields whose review decision no longer applies to the
    document's latest read (it was re-read and the value changed): they are unreviewed, so they feed no
    methodology value. A field whose decision is not known here is kept."""

    from backend.app.api.documents import current_pipeline_service as pipeline_service
    from backend.app.api.reviews import current_service as review_service

    evidence_id = str(stored.get("evidence_id") or "")
    results = visible(pipeline_service().list_extraction_results_by_evidence(evidence_id), user)
    if not results:
        return stored
    reviews = visible(review_service().list_by_evidence(evidence_id), user)
    applying = reviews_for_latest_types(results, reviews)  # a decision made before a read as another type is stale
    stale = {str(d.get("review_decision_id")) for d in reviews
             if id(d) not in {id(k) for k in applying} and d.get("review_decision_id")} | stale_decision_ids(
        latest_items_per_document(results), applying, {str(r.get("document_id")) for r in results})
    if not stale:
        return stored
    fields = stored.get("fields")
    if not isinstance(fields, list):
        return stored  # the service's own validation answers 400
    return {**stored, "fields": [f for f in fields
                                 if not isinstance(f, dict) or str(f.get("review_decision_id")) not in stale]}


@router.post("/methodology/s2/run", dependencies=[Depends(body_guard(
    "evidence_id", lambda b: (b.get("approved_evidence") or {}).get("evidence_id") if isinstance(
        b.get("approved_evidence"), dict) else None))])
def run_s2_methodology(payload: S2RunRequest, user: CurrentUser = Depends(s1_writer)) -> dict:
    # The approved evidence must belong to the caller's org. A payload without an
    # evidence id is rejected by the service's validation (400).
    approved_evidence = payload.approved_evidence
    evidence_id = approved_evidence.get("evidence_id")
    if evidence_id:
        require_evidence(str(evidence_id), user)
    if payload.persist_methodology_values:
        # Persisting replaces stored values by approved_evidence_id: use the server's own
        # record (owned by the caller), never a client-supplied copy.
        stored = evidence_api.current_service().get_by_id(str(approved_evidence.get("approved_evidence_id") or ""))
        if stored is None or stored.get("org_id") != org_of(user) or stored.get("evidence_id") != evidence_id:
            raise HTTPException(status_code=404, detail="Approved evidence not found.")
        approved_evidence = stored
    # The decision behind each field must still apply to the document's latest read; a field whose
    # decision this server does not know (a client-supplied body) is kept.
    approved_evidence = _without_stale_fields(approved_evidence, user)
    try:
        return _service.run(
            approved_evidence,
            runtime_condition_values=payload.runtime_condition_values,
            persist_methodology_values=payload.persist_methodology_values,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
