"""Closing a request with its conclusion.

* POST /v1/engagements/{id}/requests/{ask_id}/conclude   ``{outcome, corrected?, material?, reason, reasonDraftedByAi?}``

The server works out the result (``services/request_conclusion``). The request ends ``resolved``, as after
``/resolve``, which stays for the old screen. The audit event carries ids and the result's code, never the reason.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, StrictBool, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import requests as requests_api
from backend.app.api.engagements import require_open_engagement
from backend.app.api.s1_access import s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import request_conclusion as conclusions
from backend.app.services import request_service as rs

router = APIRouter(prefix="/v1", tags=["requests"])


def _seen(value: str) -> str:
    if not conclusions.has_visible_text(value):
        raise ValueError("must not be empty")
    return value


class ConcludeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["no_issue", "misstatement", "nonconformity", "no_evidence"]
    corrected: StrictBool | None = None
    material: StrictBool | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=conclusions.MAX_REASON),
                      AfterValidator(_seen)]
    reasonDraftedByAi: StrictBool = False


@router.post("/engagements/{engagement_id}/requests/{ask_id}/conclude", response_model=dict[str, Any],
             dependencies=[Depends(requests_api.refuse_unstorable_text)])
async def conclude_request(
    ask_id: str,
    body: ConcludeBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    ask = await requests_api._locked(db, engagement, ask_id)
    with requests_api._rules():
        closed = conclusions.conclude(
            ask, outcome=body.outcome, corrected=body.corrected, material=body.material, reason=body.reason,
            drafted_by_ai=body.reasonDraftedByAi, actor=rs.actor_of(user), at=requests_api._now())
    saved = await requests_api._save(db, engagement, ask_id, closed, user, status_only=True)
    await requests_api._audit(db, request, user, engagement, "request_resolved", {
        "ask_id": ask_id, "request_number": rs.request_number(closed),
        "result": closed["conclusion"]["result"], "reason_drafted_by_ai": body.reasonDraftedByAi})
    return saved
