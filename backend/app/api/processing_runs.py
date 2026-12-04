"""Processing runs: asking for a document to be read, and following the read
(contracts/processing_run.schema.json).

* POST /documents/{id}/processing-runs (writers): with S1_PROCESSING=inline (the default) the
  document is read in this request and the finished run comes back (200); with queued the
  run is only queued (202). Asking again while a run is active returns that run (202);
  asking for a different type while it is active is a 409.
* GET /processing-runs/{run_id}: one run (404 for another organization's). A large PDF read in
  page chunks has status ``waiting_on_chunks`` while they are read and carries
  ``chunks: {total, completed, failed, failed_pages}``.
* A long document is read by Sustentra's AI in parts across reader passes (RD-1): a run (and a document) whose AI reads
  kept progress carries ``ai_read: {state, parts_done, parts_total, stop_reason, stop_reason_text, features}``.
  ``state`` is ``reading`` while passes continue (the run is ``queued`` again between passes), ``complete`` when every
  part is read, ``stopped`` when the monthly limit, a failed call or the pass limit ended it (``stop_reason`` says which).
* GET /engagements/{id}/processing-runs: each document's latest run, the one call the
  workspace polls while reads are in flight.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from backend.app.api import documents as documents_api
from backend.app.api.s1_access import can_see, org_of, s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.config import get_settings
from backend.app.repositories.document_chunk_repository import ChunkSummary
from backend.app.repositories.processing_run_repository import ProcessingRun
from backend.app.services import document_audit
from backend.app.services.document_processing_service import RunConflict, RunParams
from backend.app.services.ai_read_progress import summary as ai_read_summary
from backend.app.services.halt_text import NOT_HALTED, document_halt, is_halt_code, plain_halt

logger = logging.getLogger("sustentra.processing_runs")

router = APIRouter(prefix="/v1", tags=["processing-runs"])


class StartProcessingRunRequest(BaseModel):
    canonical_type_id_override: str | None = None
    include_optional: bool = True
    include_deprecated: bool = False


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def run_view(run: ProcessingRun, chunks: ChunkSummary | None = None,
             ai_read: dict[str, Any] | None = None, pipeline_run: dict[str, Any] | None = None) -> dict[str, Any]:
    """A run as the API returns it (ProcessingRun in contracts/processing_run.schema.json).
    ``chunks``: the run's page chunks, when it was read in chunks. ``ai_read``: the progress of Sustentra's AI reading
    a long document (``ai_read_progress.summary``), when its reads kept any. ``pipeline_run``: the run's pipeline run,
    which says whether the read halted (``halted``, ``halt_code``, ``halt_reason``; not halted when absent)."""

    view: dict[str, Any] = {
        "run_id": run.run_id,
        "document_id": run.document_id,
        "engagement_id": run.engagement_id,
        "evidence_id": run.evidence_id,
        "status": run.status,
        "created_at": _iso(run.created_at),
        "started_at": _iso(run.started_at),
        "completed_at": _iso(run.completed_at),
        "pipeline_version": get_settings().git_sha,
        "requested_by": run.requested_by,
        "attempt": run.attempts,
        "max_attempts": run.max_attempts,
        "canonical_type_id_override": run.params.get("canonical_type_id_override"),
        "pipeline_run_id": run.pipeline_run_id,
        "error_code": run.error_code,
        # A halt's raw sentence (type ids, scores, parser output) stays in the stored run; the
        # API says the plain sentence for its code. Other failures already say a plain sentence.
        "error": plain_halt(run.error_code, run.error) if is_halt_code(run.error_code) else run.error,
        # A read that stopped with nothing to review still ends ``completed``: these say why (additive)
        **(document_halt(pipeline_run) if run.status in ("completed", "failed") else NOT_HALTED),
    }
    if chunks is not None:
        view["chunks"] = {"total": chunks.total, "completed": chunks.completed, "failed": chunks.failed,
                          "failed_pages": chunks.failed_pages}
    if ai_read is not None:
        view["ai_read"] = ai_read
    return view


def run_views(runs: list[ProcessingRun]) -> list[dict[str, Any]]:
    """The runs as the API returns them, with their chunk summaries (one query for all)."""

    summaries = documents_api.current_chunk_repository().summaries([run.run_id for run in runs])
    reads = _ai_reads([run.run_id for run in runs])
    pipeline_runs = _pipeline_runs(runs)
    return [run_view(run, summaries.get(run.run_id), reads.get(run.run_id), pipeline_runs.get(str(run.pipeline_run_id)))
            for run in runs]


def _pipeline_runs(runs: list[ProcessingRun]) -> dict[str, dict[str, Any]]:
    """The pipeline runs of the finished runs, by pipeline run id: one read per engagement for a list, the run itself
    for one. Never raises: a run whose pipeline run cannot be read shows as not halted."""

    done = [r for r in runs if r.pipeline_run_id and r.status in ("completed", "failed")]
    if not done:
        return {}
    service = documents_api.current_pipeline_service()
    try:
        if len(done) == 1:
            found = service.get_pipeline_run(str(done[0].pipeline_run_id))
            return {str(done[0].pipeline_run_id): found} if found else {}
        wanted = {str(r.pipeline_run_id) for r in done}
        out: dict[str, dict[str, Any]] = {}
        for engagement_id in {r.engagement_id for r in done}:
            for found in service.latest_runs_by_document(engagement_id).values():
                if str(found.get("pipeline_run_id")) in wanted:
                    out[str(found["pipeline_run_id"])] = found
        return out
    except Exception as exc:
        logger.warning("pipeline_runs_unavailable", extra={"error_type": type(exc).__name__})
        return {}


def _ai_reads(run_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Each run's AI read progress, by run id. Never raises: a progress store that cannot be read leaves the field out."""

    store = getattr(documents_api.current_pipeline_service(), "progress_store", None)
    if store is None or not run_ids:
        return {}
    try:
        grouped = store.summaries_by_runs(run_ids)
    except Exception as exc:
        logger.warning("ai_read_progress_unavailable", extra={"error_type": type(exc).__name__})
        return {}
    return {run_id: view for run_id, states in grouped.items() if (view := ai_read_summary(states)) is not None}


def _visible(run: ProcessingRun, user: CurrentUser) -> bool:
    return can_see({"org_id": run.org_id}, user)


@router.post("/documents/{document_id}/processing-runs")
def start_processing_run(
    document_id: str,
    response: Response,
    request: Request,
    payload: StartProcessingRunRequest | None = None,
    user: CurrentUser = Depends(s1_writer),
) -> dict[str, Any]:
    document = documents_api.processable_document(document_id, user)
    body = payload or StartProcessingRunRequest()
    service = documents_api.processing_service()
    try:
        run, created = service.request(
            document=document,
            org_id=org_of(user),
            requested_by=user.email,
            params=RunParams(
                canonical_type_id_override=body.canonical_type_id_override,
                include_optional=body.include_optional,
                include_deprecated=body.include_deprecated,
            ),
        )
    except RunConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if created:
        document_audit.record(document_audit.DOCUMENT_READ_REQUESTED, request, user, document, via="run")

    if get_settings().s1_processing == "queued":
        if created:
            service.mark_queued(run)
    elif run.status == "queued":
        # Inline: read it now. A run left queued (e.g. by a switch back from queued) is read too.
        finished, outcome = service.run_inline(run)
        if outcome is not None:
            return run_view(finished, pipeline_run=((outcome.result or {}).get("pipeline_run")))
        run = finished
    response.status_code = 202
    return run_view(run) if created else run_views([run])[0]


@router.get("/processing-runs/{run_id}")
def get_processing_run(run_id: str, user: CurrentUser = Depends(s1_reader)) -> dict[str, Any]:
    run = documents_api.current_run_repository().get(run_id)
    if run is None or not _visible(run, user):
        raise HTTPException(status_code=404, detail="Processing run not found.")
    return run_views([run])[0]


@router.get("/engagements/{engagement_id}/processing-runs")
def list_processing_runs(engagement_id: str, user: CurrentUser = Depends(s1_reader)) -> dict[str, Any]:
    runs = documents_api.current_run_repository().latest_per_document(engagement_id)
    return {"engagement_id": engagement_id, "items": run_views([run for run in runs if _visible(run, user)])}
