from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.app.api.documents import failed_run_error
from backend.app.api.engagement_access import body_guard
from backend.app.api.s1_access import (
    evidence_free_or_own,
    org_of,
    require_evidence,
    require_visible,
    s1_reader,
    s1_writer,
)
from backend.app.core.auth import CurrentUser
from backend.app.core.config import get_settings
from backend.app.services.halt_text import plain_pipeline_result, plain_pipeline_run
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService

router = APIRouter(prefix="/v1", tags=["pipeline"])

_service = PipelineOrchestrationService()


def current_service() -> PipelineOrchestrationService:
    return _service


def configure_service(service: PipelineOrchestrationService) -> None:
    global _service
    _service = service


class LocalProcessDocumentRequest(BaseModel):
    local_file_path: str
    engagement_id: str
    evidence_id: str | None = None
    document_id: str | None = None
    processing_run_id: str | None = None
    file_name: str | None = None
    mime_type: str | None = None
    canonical_type_id_override: str | None = None
    include_optional: bool = True
    include_deprecated: bool = False
    persist_run: bool = True


@router.post("/pipeline/local/process-document",
             dependencies=[Depends(body_guard("engagement_id", lambda b: b.get("engagement_id")))])
def process_local_document(payload: LocalProcessDocumentRequest, user: CurrentUser = Depends(s1_writer)) -> dict:
    # Reads an arbitrary server-side path: a local-development tool only (SEC-001).
    if get_settings().is_production_like:
        raise HTTPException(status_code=404, detail="Not Found")
    if payload.evidence_id and not evidence_free_or_own(payload.evidence_id, user, payload.engagement_id):
        raise HTTPException(status_code=404, detail="Evidence not found.")
    try:
        result = _service.process_local_document(
            local_file_path=payload.local_file_path,
            engagement_id=payload.engagement_id,
            evidence_id=payload.evidence_id,
            document_id=payload.document_id,
            processing_run_id=payload.processing_run_id,
            file_name=payload.file_name,
            mime_type=payload.mime_type,
            canonical_type_id_override=payload.canonical_type_id_override,
            include_optional=payload.include_optional,
            include_deprecated=payload.include_deprecated,
            persist_run=payload.persist_run,
            org_id=org_of(user),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - safety path
        raise HTTPException(status_code=500, detail=f"Pipeline processing failed: {exc}") from exc

    pipeline_status = (
        result.get("pipeline_run", {}).get("status") if isinstance(result, dict) else None
    )
    if pipeline_status == "failed":
        raise failed_run_error(result.get("pipeline_run", {}))

    return plain_pipeline_result(result)


@router.get("/pipeline/runs/{pipeline_run_id}")
def get_pipeline_run(pipeline_run_id: str, user: CurrentUser = Depends(s1_reader)) -> dict:
    run = require_visible(_service.get_pipeline_run(pipeline_run_id), user, "Pipeline run not found.")
    return plain_pipeline_run(run) or run


@router.get("/pipeline/evidence/{evidence_id}/latest-run")
def get_latest_run_by_evidence(evidence_id: str, user: CurrentUser = Depends(s1_reader)) -> dict:
    run = require_visible(
        _service.get_latest_run_by_evidence(evidence_id), user, "No pipeline run found for evidence."
    )
    return plain_pipeline_run(run) or run


@router.get("/pipeline/evidence/{evidence_id}/status")
def get_evidence_status(evidence_id: str, user: CurrentUser = Depends(s1_reader)) -> dict:
    require_evidence(evidence_id, user)
    status = _service.get_evidence_status(evidence_id)
    return {**status, "latest_pipeline_run": plain_pipeline_run(status.get("latest_pipeline_run"))}
