from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from backend.app.api.engagement_access import body_guard
from pydantic import BaseModel

from backend.app.api.s1_access import evidence_owned_by_caller, org_of, require_evidence, require_visible, s1_reader, s1_writer, visible
from backend.app.core.auth import CurrentUser

from backend.app.repositories import s1_stores
from backend.app.services.approved_evidence_service import ApprovedEvidenceService
from backend.app.services.reviewed_evidence import latest_items_per_document

router = APIRouter(prefix="/v1", tags=["evidence"])

_service = ApprovedEvidenceService(
    review_repository=s1_stores.review_decisions(),
    approved_repository=s1_stores.approved_evidence(),
)


def current_service():  # noqa: ANN201 - accessor for s1_access
    return _service


def configure_service(service: ApprovedEvidenceService) -> None:
    """Swap the module-level service (used by tests to inject temp repos)."""

    global _service
    _service = service


class ApprovedEvidenceProjectionRequest(BaseModel):
    engagement_id: str
    evidence_type: str


@router.get("/engagements/{engagement_id}/evidence")
def list_evidence(engagement_id: str, user: CurrentUser = Depends(s1_reader)) -> dict[str, object]:
    # Placeholder (no evidence store yet): fixed demo payload, never another org's data.
    return {
        "engagement_id": engagement_id,
        "items": [
            {
                "evidence_id": "ev_demo_001",
                "document_id": "doc_demo_001",
                "evidence_type": "utility_bill",
                "review_status": "in_review"
            }
        ]
    }


@router.get("/evidence/{evidence_id}")
def get_evidence(evidence_id: str, user: CurrentUser = Depends(s1_reader)) -> dict[str, object]:
    require_evidence(evidence_id, user)
    return {
        "evidence_id": evidence_id,
        "engagement_id": "eng_demo_001",
        "document_id": "doc_demo_001",
        "evidence_type": "utility_bill",
        "review_status": "in_review",
        "fields": []
    }


@router.post("/evidence/{evidence_id}/approved-evidence/project",
             dependencies=[Depends(body_guard("engagement_id", lambda b: b.get("engagement_id")))])
def project_approved_evidence(
    evidence_id: str,
    payload: ApprovedEvidenceProjectionRequest,
    user: CurrentUser = Depends(s1_writer),
) -> dict:
    require_evidence(evidence_id, user)
    if not evidence_owned_by_caller(evidence_id, user, payload.engagement_id):  # SEC-004: this engagement's evidence only
        raise HTTPException(status_code=404, detail="Evidence not found.")
    from backend.app.api.documents import current_pipeline_service as pipeline_service

    # The latest read of the evidence's document(s): decisions made on values a re-read changed are not projected.
    current_items: list[dict] | None = None
    read_documents: set[str] | None = None
    results = visible(pipeline_service().list_extraction_results_by_evidence(evidence_id), user)
    if results:
        current_items = latest_items_per_document(results)  # each document's own latest read
        read_documents = {str(r.get("document_id")) for r in results}
    try:
        return _service.project_by_evidence(
            evidence_id=evidence_id,
            engagement_id=payload.engagement_id,
            evidence_type=payload.evidence_type,
            org_id=org_of(user),
            current_items=current_items,
            read_documents=read_documents,
            read_results=results,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/evidence/{evidence_id}/approved-evidence/latest")
def get_latest_approved_evidence(evidence_id: str, user: CurrentUser = Depends(s1_reader)) -> dict:
    return require_visible(_service.get_latest_by_evidence(evidence_id), user, "No approved evidence found.")


@router.get("/approved-evidence/{approved_evidence_id}")
def get_approved_evidence_by_id(approved_evidence_id: str, user: CurrentUser = Depends(s1_reader)) -> dict:
    return require_visible(_service.get_by_id(approved_evidence_id), user, "Approved evidence not found.")


@router.get("/engagements/{engagement_id}/approved-evidence")
def list_approved_evidence(engagement_id: str, user: CurrentUser = Depends(s1_reader)) -> list[dict]:
    return visible(_service.list_by_engagement(engagement_id), user)
