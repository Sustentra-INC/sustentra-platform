"""A person confirms a document's type after Sustentra's AI double-check disagreed with the rules (DB-5).

* POST /v1/engagements/{id}/documents/{document_id}/type-confirmation   body ``{"canonical_type_id": "<current type>"}``

With the double-check on (``S1_AI_ROUTING_SHADOW``), when Sustentra's AI reads another type than the rules did, every
value of that read carries the flag ``type_unconfirmed`` and "accept all" leaves them. This route records, on the server,
that a person confirmed the document's type; the flag is then no longer served for that document and type. The type is
never changed by this route (choosing another type is a re-read with ``canonical_type_id_override``).

Writers only. Answers: 404 for an engagement or document the caller cannot see (another org's too), 409
``engagement_archived``, 409 ``type_changed`` (the body's type is not the document's current type), 409
``nothing_to_confirm`` (the document's latest read has no disagreement). A second confirmation of the same type is a
200 that changes nothing and writes no second audit event. The answer is the document as ``GET /documents/{id}`` shows it.
No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.engagements import require_open_engagement
from backend.app.api.s1_access import org_of, require_visible, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import document_audit

register_coded_errors(__name__)
router = APIRouter(prefix="/v1", tags=["documents"])


class TypeConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    canonical_type_id: str = Field(min_length=1, max_length=200)


def _refuse(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


@router.post("/engagements/{engagement_id}/documents/{document_id}/type-confirmation")
async def confirm_document_type(
    engagement_id: str,
    document_id: str,
    body: TypeConfirmationRequest,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    try:
        engagement = await require_open_engagement(engagement_id, user, db)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise _refuse(404, "engagement_not_found") from None
        if exc.status_code == 409:
            raise _refuse(409, "engagement_archived") from None
        raise

    def work() -> dict[str, Any]:
        service = documents_api.current_upload_service()
        pipeline = documents_api.current_pipeline_service()
        document = require_visible(service.get_document(document_id), user, "Document not found.")
        if str(document.get("engagement_id")) != str(engagement["id"]):
            raise HTTPException(status_code=404, detail="Document not found.")
        run = pipeline.latest_run_for_document(document) or {}
        current_type = run.get("canonical_type_id")
        if current_type and body.canonical_type_id != current_type:
            raise _refuse(409, "type_changed")
        raw_routing = run.get("ai_routing")
        routing: dict[str, Any] = raw_routing if isinstance(raw_routing, dict) else {}
        if not current_type or not routing.get("disagrees"):
            raise _refuse(409, "nothing_to_confirm")
        _row, created = pipeline.type_confirmation_store.confirm(
            org_id=org_of(user), engagement_id=str(engagement["id"]), document_id=str(document["document_id"]),
            canonical_type_id=str(current_type), confirmed_by=user.email or str(user.id))
        if created:  # a second click, or a second tab, changes nothing and is not logged twice
            document_audit.record(document_audit.DOCUMENT_TYPE_CONFIRMED, request, user, document,
                                  canonical_type_id=str(current_type))
        return documents_api.document_view(document, confirmed_now=True)

    return await run_in_threadpool(work)
