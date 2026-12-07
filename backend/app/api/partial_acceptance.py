"""A person marks a partly read document "reviewed as is" (C-1).

* POST /v1/engagements/{id}/documents/{document_id}/partial-acceptance   body ``{"note": "<why it is fine as it is>"}``

A document is partly read when its latest read stopped in it (``services/partly_read.py``). Until each such document is
resolved, accept all skips its values (reason ``partly_read``), the totals that hold its accepted values read
``incomplete: true``, and the workpaper export and the verification sign-off are refused (409 ``partly_read_documents``).
It is resolved by a full re-read, by withdrawing the document, or by this route: the person says the document is fine as
read. The mark is kept with who, when and the note, for THAT read (its pipeline run): a later re-read that stops again
needs its own. Values accepted one by one count as they always did; nothing here changes a number.

Writers only. Answers: 404 for an engagement or document the caller cannot see (another org's too), 409
``engagement_archived``, 409 ``not_partly_read`` (the document's latest read did not stop in it), 422 for a missing or
blank note. A second mark of the same read is a 200 that changes nothing and writes no second audit event. Audit event
``document_partial_accepted`` (who and when from the event; the document id, the run id and the note).
No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.engagements import require_open_engagement
from backend.app.api.s1_access import require_visible, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import engagement_service, partly_read, workpaper_item_service
from backend.app.services.audit_log import write_audit_event

register_coded_errors(__name__)
router = APIRouter(prefix="/v1", tags=["documents"])


class PartialAcceptanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(max_length=partly_read.MAX_NOTE * 4)

    @field_validator("note")
    @classmethod
    def _required(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("note is required")
        if len(cleaned) > partly_read.MAX_NOTE:
            raise ValueError(f"note must be at most {partly_read.MAX_NOTE} characters")
        return cleaned


def _refuse(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


@router.post("/engagements/{engagement_id}/documents/{document_id}/partial-acceptance")
async def accept_partly_read_document(
    engagement_id: str,
    document_id: str,
    body: PartialAcceptanceRequest,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    try:
        await require_open_engagement(engagement_id, user, db)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise _refuse(404, "engagement_not_found") from None
        if exc.status_code == 409:
            raise _refuse(409, "engagement_archived") from None
        raise
    if not workpaper_item_service.ITEM_KEY.match(document_id):
        raise HTTPException(status_code=404, detail="Document not found.")
    engagement = await engagement_service.lock_engagement(db, engagement_id)  # the lock every Evidence write takes
    if engagement is None:
        raise _refuse(404, "engagement_not_found")
    if engagement["status"] != "active":
        raise _refuse(409, "engagement_archived")

    def read() -> tuple[dict[str, Any], dict[str, Any] | None]:
        document = require_visible(documents_api.current_upload_service().get_document(document_id), user,
                                   "Document not found.")
        if str(document.get("engagement_id")) != str(engagement["id"]):
            raise HTTPException(status_code=404, detail="Document not found.")
        return document, documents_api.current_pipeline_service().latest_run_for_document(document)

    document, run = await run_in_threadpool(read)
    if not partly_read.is_partly_read(run, document):
        raise _refuse(409, "not_partly_read")
    assert run is not None
    stored = await workpaper_item_service.get_items(db, engagement["id"], "document", [document_id], for_update=True)
    existing = stored[0]["payload"] if stored and isinstance(stored[0]["payload"], dict) else {}
    done = partly_read.resolution_of(run, existing)
    if done is not None:  # a second click, or a second tab, changes nothing and is not logged twice
        return {"document_id": document_id, "pipeline_run_id": run["pipeline_run_id"], "partly_read": True,
                "partly_read_resolved": done}
    mark = {"pipeline_run_id": str(run["pipeline_run_id"]), "by": user.email or str(user.id), "user_id": str(user.id),
            "at": datetime.now(UTC).isoformat(timespec="seconds"), "note": body.note}
    payload = {**existing, "documentId": document_id, partly_read.DECISION_KEY: mark}
    if workpaper_item_service.payload_size(payload) > workpaper_item_service.MAX_PAYLOAD_BYTES:
        raise _refuse(409, "too_many_saved_changes")
    await workpaper_item_service.save_item(
        db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind="document", item_key=document_id,
        payload=payload, user_id=user.id)
    await write_audit_event(
        db, partly_read.EVENT, org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
        target_type="engagement", target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"),
        metadata={"document_id": document_id, "pipeline_run_id": mark["pipeline_run_id"], "note": body.note})
    return {"document_id": document_id, "pipeline_run_id": mark["pipeline_run_id"], "partly_read": True,
            "partly_read_resolved": {k: mark[k] for k in ("by", "at", "note")}}
