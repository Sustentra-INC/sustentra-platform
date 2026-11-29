"""Accept all on one document (BE-4).

* POST /v1/engagements/{id}/documents/{document_id}/accept-all   accept every value of the document with no decision yet

Writers only (``s1_writer``). The preparer first handles the bad values (edits them, leaves a comment or an
inquiry), then accepts the rest of the document in one go. It is exactly the Accept click on each value: the same
candidate, the same record and the same audit event per value as ``PUT /v1/evidence/{id}/fields/{field}/review``
(``ReviewDecisionService``), plus one summary event, ``review_values_bulk_accepted``.

Which values: the ones the document-review screen shows (``services/review_bulk_service.py``). Refused: a document
set aside (409 ``document_set_aside``), a Block 1 reference document (409 ``reference_document``), a document still
being read (409 ``document_processing``), an archived engagement (409), another org's engagement or document (404).

One request is one unit under the engagement's row lock (the lock every Evidence write takes): the decisions and
every audit event commit together or not at all, and a second submit waits, then finds every value decided and
accepts none. No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import reviews as reviews_api
from backend.app.api.engagements import require_open_engagement
from backend.app.api.s1_access import org_of, require_evidence, s1_writer, visible
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.repositories.s1_postgres import EvidenceOwnedElsewhere
from backend.app.services import engagement_service
from backend.app.services import calculation_lines as cl
from backend.app.services.review_bulk_service import INVALID, plan_accept_all
from backend.app.services.review_decision_service import AuditContext

router = APIRouter(prefix="/v1", tags=["reviews"])

BULK_ACCEPTED = "review_values_bulk_accepted"
# A document in one of these states is being read: its values are about to be replaced.
READING_STATES = frozenset({"queued", "in_progress"})
MAX_FIELD_KEYS = 20000
MAX_KEY_LENGTH = 600


class AcceptAllRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Also accept the values a warning flagged (unit unclear, estimated read, ...): the preparer chose to.
    include_flagged: bool = False
    # Only these values (candidate ids, as listed by GET /documents/{id}/extraction-result/latest; the review
    # screen's ``candidate:<id>`` key works too). Null: every value of the document.
    field_keys: list[Annotated[str, Field(max_length=MAX_KEY_LENGTH)]] | None = Field(default=None, max_length=MAX_FIELD_KEYS)
    # The number of values the preparer saw being accepted. When the document has changed and it is another number,
    # nothing is accepted (409 ``count_changed``).
    expected_count: int | None = Field(default=None, ge=0, le=10_000_000)


def _refuse(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


async def _lock_engagement(db: AsyncSession, engagement_id: str) -> dict[str, Any]:
    """The engagement under its row lock, as it stands now (the lock every Evidence write takes)."""

    row = await engagement_service.lock_engagement(db, engagement_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Engagement not found.")
    if row["status"] != "active":
        raise HTTPException(status_code=409, detail="Engagement is archived.")
    return row


@router.post("/engagements/{engagement_id}/documents/{document_id}/accept-all")
async def accept_all(
    engagement_id: str,
    document_id: str,
    body: AcceptAllRequest,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    _open: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    engagement = await _lock_engagement(db, engagement_id)

    # Where the document stands on the Evidence page: the one definition of set aside and of Block 1.
    service = tree_api._service()
    stamp = await service.cache_stamp(db, engagement)
    loaded, _decisions = await tree_api.loaded_for(db, engagement, user, service, stamp)
    state = next((d for d in loaded.docs if d.document_id == document_id), None)
    aside = next((d for d in loaded.aside if d.document_id == document_id), None)
    if state is None and aside is None:  # not this engagement's, or not visible to the caller's org
        raise HTTPException(status_code=404, detail="Document not found.")
    if aside is not None:
        raise _refuse(409, "document_set_aside")
    assert state is not None
    if cl.in_summary_block(state.slots):
        raise _refuse(409, "reference_document")
    if str(state.document.get("processing_status") or "").lower() in READING_STATES:
        raise _refuse(409, "document_processing")
    evidence_id = str(state.document.get("evidence_id") or "")
    if evidence_id:
        require_evidence(evidence_id, user)

    # The values and the decisions are read now, under the lock: what a double submit left is seen.
    results = visible(documents_api.current_pipeline_service().list_extraction_results_by_document(document_id), user)
    reviews = visible(reviews_api.current_service().list_by_document(document_id), user)
    plan = plan_accept_all(results, reviews, include_flagged=body.include_flagged, field_keys=body.field_keys)

    decisions = reviews_api.current_service()
    reviewer_id = user.email
    records, unbuildable = decisions.prepare_accepts(plan.accept, reviewer_id, org_of(user))
    skipped = [*plan.skipped, *({"field": str(c.get("candidate_id") or ""), "reason": INVALID} for c, _ in unbuildable)]

    if body.expected_count is not None and body.expected_count != len(records):
        return JSONResponse(status_code=409, content={"detail": "count_changed", "current_count": len(records)})

    if records:
        latest = results[-1]
        context = AuditContext(
            org_id=org_of(user),
            actor_user_id=user.id,
            actor_role=user.role,
            engagement_id=str(engagement["id"]),
            pipeline_run_id=str(latest["pipeline_run_id"]) if latest.get("pipeline_run_id") else None,
            request_id=getattr(request.state, "request_id", None),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
        summary = {
            "event_type": BULK_ACCEPTED,
            "org_id": context.org_id,
            "actor_user_id": user.id,
            "actor_role": user.role,
            "target_type": "engagement",
            "target_id": str(engagement["id"]),
            "request_id": context.request_id,
            "ip_address": context.ip_address,
            "user_agent": context.user_agent,
            # ids and counts only: never a value, a unit or a file name
            "metadata": {"document_id": document_id, "engagement_id": str(engagement["id"]), "count": len(records),
                         "include_flagged": body.include_flagged},
        }
        try:
            decisions.save_accepts(records, context, summary)
        except EvidenceOwnedElsewhere:
            raise HTTPException(status_code=404, detail="Document not found.") from None

    return {
        "accepted": len(records),
        "accepted_fields": [r["candidate_id"] for r in records],
        "skipped": skipped,
        "document_id": document_id,
    }
