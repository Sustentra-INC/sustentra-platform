from __future__ import annotations

import logging
import uuid
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import anyio.from_thread
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.engagements import require_open_engagement
from backend.app.api.s1_access import (
    can_see,
    evidence_owned_by_caller,
    org_of,
    require_visible,
    s1_reader,
    s1_writer,
    visible,
)
from backend.app.core.auth import CurrentUser
from backend.app.core.config import get_settings
from backend.app.core.db import get_db_session
from backend.app.core.security import upload_too_large_detail
from backend.app.repositories.document_chunk_repository import DocumentChunkRepository
from backend.app.repositories.processing_run_repository import ProcessingRunRepository
from backend.app.services import document_audit, engagement_service, partly_read
from backend.app.services.document_render_service import render_document
from backend.app.services.document_content_service import (
    FocusError,
    UnreadableContent,
    UnsupportedContent,
    document_content,
    document_content_at,
)
from backend.app.services import file_renderer as renderer
from backend.app.services.uploader_names import with_uploader_names
from backend.app.services.ai_read_progress import summary as ai_read_summary
from backend.app.services.printed_values import with_printed_units
from backend.app.services.read_trail import without_read_trail
from backend.app.services.ai_extraction import without_same_fuel_disagreements
from backend.app.services.reviewed_evidence import (
    READ_AT,
    mark_reread_items,
    reviews_for_latest_type,
    set_aside_reason,
    superseded_ids,
)
from backend.app.services.document_processing_service import (
    STILL_READING_MESSAGE,
    DocumentProcessingService,
    Outcome,
    RunConflict,
    RunParams,
)
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.halt_text import (
    document_halt,
    plain_halt,
    plain_note,
    plain_pipeline_result,
    plain_pipeline_run,
    with_read_outcome,
)
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.parser_service import IMAGE_EXTENSIONS, ParserService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService

logger = logging.getLogger("sustentra.processing")
READ_FAILED_DETAIL = "This document could not be read. Try uploading the file again."
# Halts whose own sentence is already plain and specific; the 422 keeps it (see failed_run_error).
CURATED_HALT_CODES = frozenset({"password_protected", "document_too_long"})

router = APIRouter(prefix="/v1", tags=["documents"])

_upload_service = DocumentUploadService()
_pipeline_service = PipelineOrchestrationService()
_storage_service = _upload_service.storage_service
# The processing-run queue (migration 0015). It lives in Postgres whatever S1_STORE is.
_run_repository: Any = ProcessingRunRepository()
# The page chunks of the runs of large PDFs (migration 0018), read for the status of a run.
_chunk_repository: Any = DocumentChunkRepository()


def current_upload_service() -> DocumentUploadService:
    return _upload_service


def current_pipeline_service() -> PipelineOrchestrationService:
    return _pipeline_service


def current_run_repository() -> Any:
    return _run_repository


def current_chunk_repository() -> Any:
    return _chunk_repository


def configure_services(
    upload_service: DocumentUploadService | None = None,
    pipeline_service: PipelineOrchestrationService | None = None,
    storage_service: LocalStorageService | None = None,
    run_repository: Any | None = None,
    chunk_repository: Any | None = None,
) -> None:
    """Swap module-level services for tests and local wiring."""

    global _upload_service, _pipeline_service, _storage_service, _run_repository, _chunk_repository
    if upload_service is not None:
        _upload_service = upload_service
        if storage_service is None:
            _storage_service = upload_service.storage_service
    if pipeline_service is not None:
        _pipeline_service = pipeline_service
    if storage_service is not None:
        _storage_service = storage_service
    if run_repository is not None:
        _run_repository = run_repository
    if chunk_repository is not None:
        _chunk_repository = chunk_repository


def processing_service() -> DocumentProcessingService:
    """The executor of processing runs, over the services in use (so tests' services apply)."""

    return DocumentProcessingService(_run_repository, _upload_service, _pipeline_service, _storage_service)


class CreateDocumentRequest(BaseModel):
    file_name: str
    mime_type: str
    storage_uri: str
    document_role: str
    document_type: str | None = None
    # Ignored: the uploader is the signed-in user (SEC-001). Kept for older clients.
    uploaded_by: str | None = None
    evidence_id: str | None = None
    # Ignored: a new document always starts queued; the pipeline sets the status. Kept for older clients.
    processing_status: str | None = None


class ProcessUploadedDocumentRequest(BaseModel):
    canonical_type_id_override: str | None = None
    include_optional: bool = True
    include_deprecated: bool = False
    persist_run: bool = True


def _uploader(user: CurrentUser) -> str:
    return user.email


# The images an upload may be: what the readers open (Textract's synchronous API reads PNG,
# JPEG and TIFF; a HEIC/HEIF photo is converted to JPEG first, see services/image_pages.py). The parser
# also calls GIF, BMP, WebP and any other image/* an image, and parse-time detection stays that way so
# documents already stored behave as before; new uploads are held to this list. Keep in sync with READABLE_UPLOAD_EXTENSIONS and
# READABLE_UPLOAD_TYPES in frontend/features/s1/constants/uploads.ts, and with the 415 wording
# (frontend/features/s1/tests/uploadTypes.test.ts reads these lists and the parser's).
UPLOAD_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".heic", ".heif"})
UPLOAD_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/tiff", "image/heic", "image/heif"})
# Extensions refused whatever the media type says (the extension decides first). None now: Outlook messages
# (.msg) are read like .eml. frontend/features/s1/tests/uploadTypes.test.ts reads this set.
NOT_YET_READ_EXTENSIONS = frozenset({})  # type: frozenset[str]


def unreadable_upload_detail(file_name: str) -> str:
    return (
        f"{file_name} can't be read here. Upload a PDF, Word (.doc or .docx), Excel (.xls or .xlsx), CSV or text file, "
        "an email (.eml or .msg), or a scan or photo (PNG, JPG, TIFF or HEIC)."
    )


def is_readable_upload(file_name: str, mime_type: str | None) -> bool:
    # Same detection the parser runs (extension first, then mime type), narrowed for images
    # to the formats the readers open.
    path = Path(file_name)
    if path.suffix.lower() in NOT_YET_READ_EXTENSIONS:
        return False
    kind = ParserService.parser_kind(path, mime_type)
    if kind != "image":
        return kind is not None
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:  # the parser went by the extension
        return suffix in UPLOAD_IMAGE_EXTENSIONS
    return (mime_type or "").split(";", 1)[0].strip().lower() in UPLOAD_IMAGE_TYPES


def _require_readable(file_name: str, mime_type: str | None) -> None:
    # A file no reader can open is refused before anything is stored, so it never becomes
    # blocked evidence.
    if not is_readable_upload(file_name, mime_type):
        raise HTTPException(status_code=415, detail=unreadable_upload_detail(file_name))


def _require_evidence_slot(evidence_id: str | None, user: CurrentUser, engagement_id: str) -> None:
    # A client-supplied evidence id attaches the document to EXISTING evidence of this
    # engagement; anything else (unknown, another org's, or another engagement's) looks like
    # it does not exist. Without one, the server generates a fresh id.
    if evidence_id and not evidence_owned_by_caller(evidence_id, user, engagement_id):
        raise HTTPException(status_code=404, detail="Evidence not found.")


def _require_attachable_file(storage_uri: str, org_id: str, engagement_id: str) -> None:
    """The metadata route may only name a file stored for THIS engagement of the caller's organization,
    and that exists. Anything else (another engagement's file, another org's, a made-up path)
    looks like it does not exist: a file's address must never be enough to read it from another
    engagement's wall."""

    if not _storage_service.is_in_engagement(storage_uri, org_id, engagement_id) or not _storage_service.exists(storage_uri):
        raise HTTPException(status_code=404, detail="File not found.")


@router.post("/engagements/{engagement_id}/documents")
def create_document(
    engagement_id: str,
    payload: CreateDocumentRequest,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict = Depends(require_open_engagement),
) -> dict:
    org_id = org_of(user)
    _require_evidence_slot(payload.evidence_id, user, engagement_id)
    _require_attachable_file(payload.storage_uri, org_id, engagement_id)
    try:
        created = _upload_service.create_document_metadata(
            engagement_id=engagement_id,
            file_name=payload.file_name,
            mime_type=payload.mime_type,
            storage_uri=payload.storage_uri,
            document_role=payload.document_role,
            uploaded_by=_uploader(user),
            evidence_id=payload.evidence_id,
            document_type=payload.document_type,
            org_id=org_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    document_audit.record(document_audit.DOCUMENT_UPLOADED, request, user, created, via="metadata")
    return created


def _queue_first_read(document: dict, user: CurrentUser, request: Request | None = None) -> dict:
    """Queued mode: the upload asks for the first read and answers at once with the queued run.
    If the run can't be queued, the upload still succeeds and the client asks for the read."""
    from backend.app.api.processing_runs import run_view  # processing_runs imports this module

    service = processing_service()
    try:
        run, created = service.request(document=document, org_id=org_of(user),
                                       requested_by=_uploader(user), params=RunParams())
        if created:
            service.mark_queued(run)
            document_audit.record(document_audit.DOCUMENT_READ_REQUESTED, request, user, document, via="upload")
        view = run_view(run)
    except Exception as exc:
        # The type only, never the text or a traceback: SQL errors carry their parameters (the uploader's email).
        logger.error(
            "upload_read_not_queued",
            extra={"document_id": document.get("document_id"), "error_type": type(exc).__name__},
        )
        return document
    return {**document, "processing_status": "queued", "processing_run": view}


def _valid_client_upload_id(value: str | None) -> str | None:
    """The browser's per-file upload id, normalized; a value that is not a UUID is a 422."""

    if value is None or value == "":
        return None
    try:
        return str(uuid.UUID(value.strip()))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="client_upload_id must be a UUID.") from exc


def _answer_repeated_upload(document: dict, user: CurrentUser, request: Request | None = None) -> dict:
    """The answer for an upload id that already stored a document: that document, not a second copy.
    A read already asked for (any state) comes with it, so the client does not ask again; a document
    whose first attempt stopped before its read was asked for gets it now (asking is idempotent while
    a read is active). Whatever state the document is in since (withdrawn, duplicate), it is returned
    as it is: the same upload id is the same upload."""

    run = next(
        (r for r in current_run_repository().latest_per_document(str(document["engagement_id"]))
         if r.document_id == document["document_id"]),
        None,
    )
    if run is not None:
        from backend.app.api.processing_runs import run_view  # it imports this module

        return {**document, "processing_run": run_view(run)}
    return _queue_first_read(document, user, request) if get_settings().s1_processing == "queued" else document


class ExistingUpload:
    """``store_upload`` found the document an upload id already stored: ``answer`` is what the route returns."""

    def __init__(self, answer: dict, document: dict) -> None:
        self.answer = answer
        self.document = document


def store_upload(*, engagement_id: str, file_name: str, content: bytes, mime_type: str, document_role: str,
                 user: CurrentUser, evidence_id: str | None = None, document_type: str | None = None,
                 batch_id: str | None = None, client_upload_id: str | None = None,
                 request: Request | None = None) -> dict | ExistingUpload:
    """Store one checked file as a document of the engagement: the one place an upload becomes a document, shared by
    the upload route and by the files saved from request replies (BE-7). The caller has checked the engagement, the
    file's name, type, size and bytes. With an upload id, look-up and store happen under one lock (Postgres: an
    advisory lock, so it holds across server processes), so a retry that arrives while the first attempt is still
    being stored waits for it and then gets that document (``ExistingUpload``). Runs synchronously."""

    org_id = org_of(user)
    guard = (
        _upload_service.upload_guard(org_id=org_id, engagement_id=engagement_id, client_upload_id=client_upload_id)
        if client_upload_id
        else nullcontext()
    )
    with guard:
        if client_upload_id:
            existing = _upload_service.find_by_client_upload_id(
                engagement_id=engagement_id, org_id=org_id, client_upload_id=client_upload_id
            )
            if existing is not None:
                return ExistingUpload(_answer_repeated_upload(existing, user, request), existing)
        document = _upload_service.upload_document(
            engagement_id=engagement_id,
            file_name=file_name,
            content=content,
            mime_type=mime_type,
            document_role=document_role,
            uploaded_by=_uploader(user),
            evidence_id=evidence_id,
            document_type=document_type,
            org_id=org_id,
            batch_id=batch_id or None,
            client_upload_id=client_upload_id,
        )
    document_audit.record(document_audit.DOCUMENT_UPLOADED, request, user, document, via="upload")
    document_audit.record_exact_copy(org_id, document, _upload_service.exact_copies(engagement_id))
    return document


def first_read_of(document: dict, user: CurrentUser, request: Request | None = None) -> dict:
    """What an upload answers once the document is stored: the document with its first read asked for (queued mode),
    or as it is (inline mode: the client asks for the read)."""

    return _queue_first_read(document, user, request) if get_settings().s1_processing == "queued" else document


@router.post("/engagements/{engagement_id}/documents/upload")
async def upload_document(
    request: Request,
    engagement_id: str,
    file: UploadFile = File(...),
    document_role: str = Form("source_evidence"),
    uploaded_by: str | None = Form(None),  # ignored: the signed-in user uploads (SEC-001)
    evidence_id: str | None = Form(None),
    document_type: str | None = Form(None),
    batch_id: str | None = Form(None),
    client_upload_id: str | None = Form(None),
    user: CurrentUser = Depends(s1_writer),
    engagement: dict = Depends(require_open_engagement),
) -> dict:
    upload_id = _valid_client_upload_id(client_upload_id)
    _require_evidence_slot(evidence_id, user, engagement_id)
    if batch_id:  # one of several files uploaded together: the batch must be this engagement's
        from backend.app.api.document_batches import require_batch  # it imports this module

        require_batch(batch_id, engagement_id, user)
    if not file.filename:
        raise HTTPException(status_code=400, detail="Uploaded file name is required.")
    mime_type = file.content_type or "application/octet-stream"
    _require_readable(file.filename, mime_type)
    max_bytes = int(request.app.state.max_upload_bytes)  # INFRA-007, set by create_app
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(status_code=413, detail=upload_too_large_detail(max_bytes))
    try:
        content = await file.read()
        if len(content) > max_bytes:
            raise HTTPException(status_code=413, detail=upload_too_large_detail(max_bytes))
        stored = await run_in_threadpool(
            store_upload, engagement_id=engagement_id, file_name=file.filename, content=content,
            mime_type=mime_type, document_role=document_role, user=user, evidence_id=evidence_id,
            document_type=document_type, batch_id=batch_id, client_upload_id=upload_id, request=request)
        if isinstance(stored, ExistingUpload):
            return stored.answer
        document = stored
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await run_in_threadpool(first_read_of, document, user, request)


def with_ai_read(documents: list[dict]) -> list[dict]:
    """Each document with ``ai_read`` (``ai_read_progress.summary``) when Sustentra's AI kept progress reading it in
    parts across reader passes. Additive; never raises: a progress store that cannot be read leaves the field out."""

    store = getattr(_pipeline_service, "progress_store", None)
    ids = [str(d.get("document_id")) for d in documents if d.get("document_id")]
    if store is None or not ids:
        return documents
    try:
        grouped = store.summaries_by_documents(ids)
    except Exception as exc:
        logger.warning("ai_read_progress_unavailable", extra={"error_type": type(exc).__name__})
        return documents
    out: list[dict] = []
    for document in documents:
        view = ai_read_summary(grouped.get(str(document.get("document_id")), []))
        out.append({**document, "ai_read": view} if view is not None else document)
    return out


def latest_error_codes(engagement_id: str) -> dict[str, str | None]:
    """Each document's latest processing run's ``error_code`` (None when it has none). Never raises."""

    try:
        return {str(r.document_id): r.error_code for r in current_run_repository().latest_per_document(engagement_id)}
    except Exception:
        return {}


def latest_pipeline_runs(engagement_id: str) -> dict[str, dict]:
    """Each document's latest pipeline run of an engagement, by document id. Never raises: runs that cannot be read
    leave the documents unmarked (they show as not halted)."""

    reader = getattr(_pipeline_service, "latest_runs_by_document", None)
    if reader is None:
        return {}
    try:
        return reader(engagement_id)
    except Exception as exc:
        logger.warning("pipeline_runs_unavailable", extra={"error_type": type(exc).__name__})
        return {}


def with_halt(documents: list[dict]) -> list[dict]:
    """Each document with ``halted``, ``halt_code`` and ``halt_reason`` (plain sentence): true when its latest read
    stopped with nothing to review (a scan needing OCR, an unrecognised type, a type with no field list, a
    password). ``processing_status`` is unchanged. Additive; the same words as ``GET .../document-batches/{id}``."""

    runs: dict[str, dict[str, dict]] = {}
    codes: dict[str, dict[str, str | None]] = {}
    out: list[dict] = []
    for document in documents:
        engagement_id = str(document.get("engagement_id") or "")
        if engagement_id not in runs:
            runs[engagement_id] = latest_pipeline_runs(engagement_id) if engagement_id else {}
            codes[engagement_id] = latest_error_codes(engagement_id) if engagement_id else {}
        out.append({**document, **with_read_outcome(
            document_halt(runs[engagement_id].get(str(document.get("document_id"))), document.get("processing_status")),
            document.get("processing_status"), codes[engagement_id].get(str(document.get("document_id"))),
            document.get("ai_read")),
            **partly_read.read_fields(runs[engagement_id].get(str(document.get("document_id"))), document)})
    return out


def set_aside_states(decisions: dict[str, dict[str, Any]]) -> dict[str, str]:
    """document id -> why the reviewers' decisions leave it out (``withdrawn``, ``duplicate`` or ``superseded``),
    for the documents that are left out. The same rule the Evidence tree uses (``set_aside_reason``)."""

    superseded = superseded_ids(decisions)
    found: dict[str, str] = {}
    for document_id in {*decisions, *superseded}:
        reason = set_aside_reason(decisions, document_id, superseded)
        if reason is not None:
            found[document_id] = reason
    return found


async def with_set_aside(db: AsyncSession, engagement_id: str, documents: list[dict]) -> list[dict]:
    """Each document with ``withdrawn`` (bool) and ``set_aside`` (null, or why it is left out), read from the
    reviewers' document decisions, so a list that counts documents (Dashboard intake) can leave them out."""

    states: dict[str, str] = {}
    decisions: dict[str, dict[str, Any]] = {}
    if documents:
        try:
            engagement_uuid = uuid.UUID(str(engagement_id))
        except ValueError:
            engagement_uuid = None  # not an engagement id: no decisions can exist for it
        if engagement_uuid is not None:
            from backend.app.api.evidence_tree import document_decisions  # late: evidence_tree imports this module

            decisions = await document_decisions(db, {"id": engagement_uuid})
            states = set_aside_states(decisions)
    names = {str(d.get("document_id")): d.get("file_name") for d in documents}
    out = []
    for d in documents:
        document_id = str(d.get("document_id"))
        item = {**d, "withdrawn": states.get(document_id) == "withdrawn", "set_aside": states.get(document_id)}
        # B6: the file that counts instead of this exact copy, as the derived decisions name it (the Evidence tree's rule)
        rels = (decisions.get(document_id) or {}).get("relationships")
        exact = next((r for r in (rels if isinstance(rels, list) else [])
                      if isinstance(r, dict) and r.get("exact") and r.get("otherDocumentId")), None)
        if exact is not None and states.get(document_id) == "duplicate":
            counting = str(exact["otherDocumentId"])
            item["duplicate_of"] = {"document_id": counting, "file_name": names.get(counting), "exact": True}
        out.append(item)
    return out


@router.get("/engagements/{engagement_id}/documents")
async def list_documents(engagement_id: str, user: CurrentUser = Depends(s1_reader),
                         db: AsyncSession = Depends(get_db_session, scope="function")) -> dict:
    items = await run_in_threadpool(
        lambda: with_halt(with_ai_read(visible(_upload_service.list_documents(engagement_id), user))))
    return {
        "engagement_id": engagement_id,
        "items": await with_uploader_names(db, await with_set_aside(db, engagement_id, items)),
    }


def _type_confirmation_of(document: dict, *, always: bool = False) -> dict[str, Any] | None:
    """The confirmation of the document's current type (the type of its latest read), or None. Never raises."""

    org_id, document_id = document.get("org_id"), document.get("document_id")
    if not org_id or not document_id or not (always or get_settings().s1_ai_routing_shadow):
        return None  # no double-check, no hold, no extra lookups
    try:
        run = _pipeline_service.latest_run_for_document(document)
        type_id = (run or {}).get("canonical_type_id")
        row = _pipeline_service.type_confirmation_store.get(str(org_id), str(document_id), str(type_id)) \
            if type_id else None
    except Exception as exc:
        logger.warning("type_confirmation_unavailable", extra={"error_type": type(exc).__name__})
        return None
    if row is None:
        return None
    return {"canonical_type_id": row["canonical_type_id"], "confirmed_by": row["confirmed_by"],
            "confirmed_at": row["confirmed_at"]}


@router.get("/documents/{document_id}")
async def get_document(document_id: str, user: CurrentUser = Depends(s1_reader),
                       db: AsyncSession = Depends(get_db_session, scope="function")) -> dict:
    view = await run_in_threadpool(
        lambda: document_view(require_visible(_upload_service.get_document(document_id), user, "Document not found.")))
    return (await with_uploader_names(db, [view]))[0]


def document_view(visible_document: dict, *, confirmed_now: bool = False) -> dict:
    """One document as ``GET /documents/{id}`` shows it: with its read outcome and, when a person confirmed its type
    after the AI double-check disagreed, ``type_confirmation`` (DB-5)."""

    document = with_ai_read([visible_document])[0]
    confirmation = _type_confirmation_of(document, always=confirmed_now)
    if confirmation is not None:
        document = {**document, "type_confirmation": confirmation}
    reader = getattr(_pipeline_service, "latest_run_for_document", None)
    try:
        run = reader(document) if reader is not None else None
    except Exception as exc:
        logger.warning("pipeline_runs_unavailable", extra={"error_type": type(exc).__name__})
        run = None
    return {**document, **with_read_outcome(
        document_halt(run, document.get("processing_status")), document.get("processing_status"),
        latest_error_codes(str(document.get("engagement_id") or "")).get(str(document.get("document_id"))),
        document.get("ai_read")), **partly_read.read_fields(run, document)}


def extraction_result_view(results: list[dict], reviews: list[dict]) -> dict:
    """The body of ``GET /documents/{id}/extraction-result/latest`` from a document's visible results (oldest first,
    not empty) and its visible decisions. Shared with the engagement's review-state batch, so the two never differ."""

    latest = results[-1]
    # A re-read can leave an earlier decision on a value it no longer fits: those items say so.
    items = mark_reread_items(latest.get("items") or [], reviews_for_latest_type(results, reviews),
                              str(latest.get("canonical_type_id") or ""))
    return {
        "evidence_id": latest.get("evidence_id"),
        "document_id": latest.get("document_id"),
        "pipeline_run_id": latest.get("pipeline_run_id"),
        "canonical_type_id": latest.get("canonical_type_id"),
        "status": latest.get("status"),
        "candidate_count": latest.get("candidate_count", 0),
        # each item names the read it is from, and the page sends it back with a decision on it (PRO-135)
        "items": with_printed_units([{**i, READ_AT: latest.get("created_at")}
                                     for i in without_same_fuel_disagreements(without_read_trail(items))]),
        "created_at": latest.get("created_at"),
        # Claude's facility suggestion for a bill that names none (a suggestion, not a placement); absent otherwise
        # the model id stays in the stored record; no customer sees it
        **({"facility_suggestion": {k: v for k, v in latest["facility_suggestion"].items() if k != "model"}}
           if isinstance(latest.get("facility_suggestion"), dict) and latest["facility_suggestion"] else {}),
        # the agreement check's counts (counts and codes only); absent unless the check ran for this read
        **({"ai_check_summary": latest["ai_check_summary"]} if isinstance(latest.get("ai_check_summary"), dict) else {}),
    }


@router.get("/documents/{document_id}/extraction-result/latest")
def latest_extraction_result(document_id: str, user: CurrentUser = Depends(s1_reader)) -> dict:
    """The candidates from the document's latest persisted pipeline run (S1-BE-001),
    in the shape the workpaper's field adapter reads."""

    require_visible(_upload_service.get_document(document_id), user, "Document not found.")
    results = visible(_pipeline_service.list_extraction_results_by_document(document_id), user)
    if not results:
        raise HTTPException(status_code=404, detail="Extraction result not found.")
    from backend.app.api.reviews import current_service as review_service

    return extraction_result_view(results, visible(review_service().list_by_document(document_id), user))


# One answer carries every document's read and decisions: past this many documents the request is refused rather than
# built (it would be tens of MB). Responses are compressed by Caddy (deploy/Caddyfile: ``encode zstd gzip``).
REVIEW_STATE_MAX_DOCUMENTS = 2000
REVIEW_STATE_TOO_MANY = "This engagement has more than 2,000 documents: the review state is not served for it."


@router.get("/engagements/{engagement_id}/documents/review-state")
async def documents_review_state(engagement_id: str, user: CurrentUser = Depends(s1_reader),
                                 db: AsyncSession = Depends(get_db_session, scope="function")) -> dict:
    """What the Supporting documents screen reads for every document of the engagement, in one request: for each
    document, exactly what the three per-document reads answer (``GET /pipeline/evidence/{id}/latest-run``,
    ``GET /documents/{id}/extraction-result/latest``, ``GET /documents/{id}/reviews``), null where those answer 404.
    Same visibility as the per-document reads; the engagement guard has already run on the path."""

    settings = (await engagement_service.get_engagement(db, engagement_id) or {}).get("settings")

    def build() -> dict:
        from backend.app.api.reviews import current_service as review_service
        from backend.app.api.reviews import document_reviews_view

        documents = visible(_upload_service.list_documents(engagement_id), user)
        if len(documents) > REVIEW_STATE_MAX_DOCUMENTS:
            raise HTTPException(status_code=413, detail=REVIEW_STATE_TOO_MANY)
        ids = [str(d["document_id"]) for d in documents if d.get("document_id")]
        results = _pipeline_service.list_extraction_results_by_documents(ids)
        decisions = review_service().list_by_documents(ids)
        runs = _pipeline_service.latest_runs_by_evidence(engagement_id)
        items = []
        for document in documents:
            document_id = str(document.get("document_id") or "")
            evidence_id = document.get("evidence_id")
            run = runs.get(str(evidence_id)) if evidence_id else None
            run = run if can_see(run, user) else None
            visible_results = visible(results.get(document_id, []), user)
            visible_decisions = visible(decisions.get(document_id, []), user)
            items.append({
                "document_id": document_id,
                "evidence_id": evidence_id,
                "latest_run": (plain_pipeline_run(run) or run) if run else None,
                "extraction_result": extraction_result_view(visible_results, visible_decisions)
                if visible_results else None,
                "reviews": document_reviews_view(visible_results, visible_decisions, settings),
            })
        return {"engagement_id": engagement_id, "items": items}

    return await run_in_threadpool(build)


_NO_STORE = renderer.NO_STORE


def _stored_file(document_id: str, user: CurrentUser) -> tuple[dict, Path]:
    """The document (404 unless visible) and its file (404 when missing)."""

    document = require_visible(_upload_service.get_document(document_id), user, "Document not found.")
    missing = HTTPException(status_code=404, detail="Stored document file is missing.")
    storage_uri = str(document.get("storage_uri") or "")
    owner = document.get("org_id")
    # An owned document's file must sit in its org's folder (SEC-001); unowned
    # (pre-SEC-001, provider-only) files only need to be inside the upload root.
    if owner is not None and not _storage_service.is_owned_by(storage_uri, str(owner)):
        raise missing
    try:
        path = _storage_service.resolve_storage_uri(storage_uri)
    except ValueError:
        raise missing from None
    if not path.is_file():
        raise missing
    return document, path


# The renderer (services/file_renderer.py) serves documents and request-reply files alike; these are the documents' words.
_RENDER_MESSAGES = {
    renderer.NOT_PREVIEWABLE: "Preview is not available for this file type.",
    renderer.NO_PAGES: "Pages are not available for this file type.",
    renderer.PAGE_NOT_FOUND: "Page not found.",
    renderer.PDF_UNREADABLE: "This PDF could not be opened.",
    renderer.PAGE_UNRENDERABLE: "This PDF page could not be rendered.",
    renderer.IMAGE_UNREADABLE: "This image could not be opened.",
    renderer.PAGE_IMAGE_UNRENDERABLE: "This page could not be shown.",
}


def _render_failed(exc: renderer.RenderError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=_RENDER_MESSAGES[exc.reason])


@router.get("/documents/{document_id}/download")
def download_document(document_id: str, request: Request, user: CurrentUser = Depends(s1_reader)) -> FileResponse:
    document, path = _stored_file(document_id, user)
    document_audit.record(document_audit.DOCUMENT_DOWNLOADED, request, user, document)
    return renderer.download_response(path, document.get("file_name") or path.name)


@router.get("/documents/{document_id}/preview")
def preview_document(document_id: str, user: CurrentUser = Depends(s1_reader)) -> FileResponse:
    document, path = _stored_file(document_id, user)
    try:
        return renderer.preview_response(path, document.get("file_name"))
    except renderer.RenderError as exc:
        raise _render_failed(exc) from exc


@router.get("/documents/{document_id}/pages")
def document_pages(document_id: str, user: CurrentUser = Depends(s1_reader)) -> dict:
    """How many pages the source pane can show (an image is one page)."""

    document, path = _stored_file(document_id, user)
    try:
        return renderer.pages(path, document.get("file_name"))
    except renderer.RenderError as exc:
        raise _render_failed(exc) from exc


@router.get("/documents/{document_id}/pages/{page}/image")
def document_page_image(document_id: str, page: int, user: CurrentUser = Depends(s1_reader)) -> Response:
    """One page as a PNG (PDF), or the uploaded image itself (page 1)."""

    document, path = _stored_file(document_id, user)
    try:
        return renderer.page_image_response(path, document.get("file_name"), page)
    except renderer.RenderError as exc:
        raise _render_failed(exc) from exc


@router.get("/documents/{document_id}/content")
def document_content_view(document_id: str, response: Response, sheet: str | None = None,
                          cell: str | None = None, whole: bool = False,
                          user: CurrentUser = Depends(s1_reader)) -> dict:
    """A spreadsheet, CSV or Word/text file's content (sheets or lines), so the source pane
    can show where a value was read: these files have no page to outline it on.

    A workbook lists every sheet; one whose cells were not sent says ``loaded: false``, and
    ``sheet`` with ``whole`` reads it.

    With ``sheet`` (exact name) and optionally ``cell`` (A1), a workbook opens at that cell: only
    that sheet, a bounded window of rows around the cell, and ``focus`` marking the cell."""

    document, path = _stored_file(document_id, user)
    try:
        if sheet is None and cell is None:
            content = document_content(path, document.get("mime_type"), all_sheets=True)
        elif whole and sheet is not None and cell is None:
            content = document_content(path, document.get("mime_type"), only_sheet=sheet)
        else:
            content = document_content_at(path, document.get("mime_type"), sheet, cell)
    except FocusError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except UnsupportedContent as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except UnreadableContent as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    response.headers.update(_NO_STORE)
    return content


@router.get("/documents/{document_id}/rendered")
def document_rendered_view(document_id: str, response: Response, user: CurrentUser = Depends(s1_reader)) -> dict:
    """B-9: a Word or email file in its original layout, as sanitized HTML (no scripts, styles or remote fetches),
    with ``line_map``: where each numbered line of ``/content`` (the line a value is read from) sits in the HTML, as
    a block number (``data-b``) and a text range. Other file types: 415 (use ``/content`` or the pages)."""

    document, path = _stored_file(document_id, user)
    try:
        rendered = render_document(path, document.get("mime_type"))
    except UnsupportedContent as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except UnreadableContent as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    response.headers.update(_NO_STORE)
    return rendered


@router.get("/evidence/{evidence_id}/documents")
async def list_evidence_documents(evidence_id: str, user: CurrentUser = Depends(s1_reader),
                                  db: AsyncSession = Depends(get_db_session, scope="function")) -> dict:
    items = await run_in_threadpool(lambda: visible(_upload_service.list_documents_by_evidence(evidence_id), user))
    return {"evidence_id": evidence_id, "items": await with_uploader_names(db, items)}


def failed_run_error(run: dict) -> HTTPException:
    """A failed pipeline run as an HTTP error. A halt is about the document (unreadable,
    corrupt, unsupported), so it is a 422 with the halt message for the user; anything
    else is a server-side failure (500)."""

    halt = run.get("halt_reason") or {}
    if halt.get("message"):
        # The pipeline's own sentence (type ids, scores, parser output) stays in the run record;
        # the client gets the plain sentence for the halt's code.
        code = halt.get("code")
        if code in CURATED_HALT_CODES:
            # Written for the person to act on, with no ids or scores (an encrypted email and an
            # encrypted workbook each say what to ask the client for; a long file says its page counts).
            return HTTPException(status_code=422, detail=str(halt["message"]))
        return HTTPException(status_code=422, detail=plain_halt(code, str(halt["message"])) or READ_FAILED_DETAIL)
    # The raw error text (an exception's words) stays in the stored run and the logs.
    errors = [plain_note(item) for item in run.get("errors") or []]
    return HTTPException(status_code=500, detail=errors or ["Pipeline run failed."])


def processable_document(document_id: str, user: CurrentUser) -> dict:
    """The document a writer asks to have read: visible to them (404 otherwise), with its
    file stored in their organization's folder (400 otherwise)."""

    document = require_visible(_upload_service.get_document(document_id), user, "Document not found.")
    storage_uri = str(document.get("storage_uri"))
    if not _storage_service.is_owned_by(storage_uri, org_of(user)) or not _storage_service.exists(storage_uri):
        raise HTTPException(status_code=400, detail="Stored document file is missing.")
    return document


def refuse_archived_document(db: AsyncSession, document: dict) -> None:
    """A document of an archived engagement is not changed or re-read: 409 ``Engagement is archived.``, the answer
    the other engagement writes give. Called from a worker thread (a sync route). A document with no engagement
    is not checked."""

    if anyio.from_thread.run(engagement_service.is_archived, db, document.get("engagement_id")):
        raise HTTPException(status_code=409, detail="Engagement is archived.")


def outcome_response(outcome: Outcome) -> dict:
    """What POST .../pipeline/process has always answered for a read: the pipeline's result,
    or 400 (refused input), 404 (document gone), 422 (a halt) and 500 (anything else)."""

    if outcome.status in ("completed", "continue"):  # inline never continues: the read is as far as it got
        return plain_pipeline_result(outcome.result)
    if outcome.error_code == "invalid_request":
        raise HTTPException(status_code=400, detail=outcome.detail or outcome.error)
    if outcome.error_code == "document_missing":
        raise HTTPException(status_code=404, detail="Document not found.")
    if outcome.error_code == "file_missing":
        raise HTTPException(status_code=400, detail="Stored document file is missing.")
    if outcome.status == "retry":
        raise HTTPException(status_code=500, detail=f"Pipeline processing failed: {outcome.detail}")
    raise failed_run_error(outcome.pipeline_run)


@router.post("/documents/{document_id}/pipeline/process")
def process_uploaded_document(
    document_id: str,
    payload: ProcessUploadedDocumentRequest,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict:
    """Read the document now and answer with the pipeline's result. Kept for local tools and
    tests (POST .../processing-runs is the run-based call); it reads through the same
    executor, always inline, and the read is recorded as a processing run."""

    document = processable_document(document_id, user)
    refuse_archived_document(db, document)
    service = processing_service()
    params = RunParams(
        canonical_type_id_override=payload.canonical_type_id_override,
        include_optional=payload.include_optional,
        include_deprecated=payload.include_deprecated,
        persist_run=payload.persist_run,
    )
    try:
        run, _created = service.request(document=document, org_id=org_of(user), requested_by=_uploader(user),
                                        params=params)
    except RunConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if _created:
        document_audit.record(document_audit.DOCUMENT_READ_REQUESTED, request, user, document, via="process")
    _run, outcome = service.run_inline(run)
    if outcome is None:  # another request (or the reader) is reading it right now
        raise HTTPException(status_code=409, detail=STILL_READING_MESSAGE)
    return outcome_response(outcome)
