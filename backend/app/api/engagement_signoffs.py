"""BE-3 - the reviewer's sign-off on a page, a verification block or a calculation line (migration 0033).

* POST /v1/engagements/{id}/signoffs                {target_type, target_key, action: sign|cancel, note?} (s1_writer)
* GET  /v1/engagements/{id}/signoffs                the current state of every target (s1_reader)
* GET  /v1/engagements/{id}/signoffs/history        ?target_type=&target_key= the add-only event list (s1_reader)

Another org's engagement answers 404 ``engagement_not_found``, an archived one 409 ``engagement_archived`` on a
write, a provider_admin gets 403 on a write. Every refusal is ``{"detail": "<code>"}``; ``already_signed`` also
carries ``current``. The rules are ``services/signoff_service``.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.engagement_access import register_coded_errors
from backend.app.api import partly_read as partly_read_api
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import signoff_service as signoffs
from backend.app.services.signoff_service import SignoffError

register_coded_errors(__name__)  # BE-9: the engagement guard answers with this router's codes
router = APIRouter(prefix="/v1", tags=["engagement-signoffs"])


class ShownFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_point_id: str = ""
    label: str = ""
    sentence: str = ""
    status: str = ""


class Shown(BaseModel):
    """What the Findings and conclusions page showed when Accept or Review was pressed (findings-page.md)."""

    model_config = ConfigDict(extra="forbid")

    basis: str  # GET .../review-basis, read before the page's figures
    fields: dict[str, int] = Field(default_factory=dict)  # each typed field's version; no other name
    overview: dict[str, str]
    findings: list[ShownFinding]
    accepted: list[str]  # the calculation lines shown as accepted


class SignoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Plain types: the service checks them and answers with a code (invalid_target_type, invalid_action ...).
    target_type: str
    target_key: str
    action: str
    note: str | None = None
    role: str = "reviewer"  # "preparer": a summary document's Accept (PRO-62)
    shown: Shown | None = None  # a sign of Findings and conclusions needs it (422 ``shown_required``); ignored elsewhere


class Signer(BaseModel):
    name: str
    initials: str  # "" when the name has no letter: show the name
    user_id: uuid.UUID | None


class Signature(Signer):
    """One person's standing sign-off (PRO-79)."""

    at: datetime
    mine: bool  # the caller's own: the one they can cancel
    stale: bool
    stale_reason: str | None
    stale_parts: list[str]


class SignoffState(BaseModel):
    target_type: str
    target_key: str
    role: str
    signed: bool
    by: Signer | None  # null when cancelled
    at: datetime  # when the latest event happened
    stale: bool
    stale_reason: str | None  # e.g. "methodology" or "values, documents"; null when not stale
    stale_parts: list[str]  # codes: methodology, values, lines, settings, documents, rules
    signatures: list[Signature] = []  # every standing sign-off, in signing order; by/at/stale above are the latest's


class SignoffListResponse(BaseModel):
    items: list[SignoffState]


class SignoffEvent(BaseModel):
    id: uuid.UUID
    target_type: str
    target_key: str
    action: str
    role: str
    user_id: uuid.UUID | None
    name: str
    initials: str
    note: str | None
    at: datetime


class HistoryResponse(BaseModel):
    items: list[SignoffEvent]


async def _engagement(db: AsyncSession, engagement_id: str, user: CurrentUser, *, write: bool) -> dict[str, Any]:
    """The shared engagement guards (``engagements._visible`` / ``require_open_engagement``), so whatever they
    check applies here too; their refusals get this module's codes."""

    try:
        if write:
            return await require_open_engagement(engagement_id, user, db)
        return await _visible(db, engagement_id, user)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="engagement_not_found") from exc
        if exc.status_code == 409:
            raise HTTPException(status_code=409, detail="engagement_archived") from exc
        raise


def _meta(request: Request) -> dict[str, Any]:
    return {
        "request_id": getattr(request.state, "request_id", None),
        "ip_address": request.client.host if request.client else None,
        "user_agent": request.headers.get("user-agent"),
    }


def _fail(exc: SignoffError) -> JSONResponse:
    body: dict[str, Any] = {"detail": exc.code}
    if "current" in exc.extra:
        body["current"] = SignoffState(**exc.extra["current"]).model_dump(mode="json")
    if "fields" in exc.extra:
        body["fields"] = exc.extra["fields"]
    return JSONResponse(status_code=exc.status, content=body)


def _depends_on_documents(payload: SignoffRequest) -> bool:
    """Every sign-off but the Methodology page's (it depends on the methodology only, ``signoff_service.parts_of``)."""

    try:
        kind, key = signoffs.check_target(payload.target_type, payload.target_key)
    except SignoffError:
        return False  # a bad target is answered by ``apply`` (422), as before
    return kind == signoffs.EVIDENCE_LINE or "documents" in signoffs.parts_of(kind, key)  # not a summary document: no figure is built from it


@router.post("/engagements/{engagement_id}/signoffs", response_model=SignoffState, status_code=201)
async def post_signoff(
    engagement_id: str,
    payload: SignoffRequest,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    engagement = await _engagement(db, engagement_id, user, write=True)
    if payload.action == "sign" and _depends_on_documents(payload):
        # C-1: a sign-off on figures built from documents waits until each partly read document is resolved
        stopped = await partly_read_api.refused(db, engagement, user)
        if stopped is not None:
            return stopped
    try:
        state = await signoffs.apply(
            db, engagement, user, target_type=payload.target_type, target_key=payload.target_key,
            action=payload.action, note=payload.note, role=payload.role, meta=_meta(request),
            shown=payload.shown.model_dump() if payload.shown else None)
    except SignoffError as exc:
        return _fail(exc)
    return SignoffState(**state)


@router.get("/engagements/{engagement_id}/signoffs", response_model=SignoffListResponse)
async def list_signoffs(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> SignoffListResponse:
    engagement = await _engagement(db, engagement_id, user, write=False)
    return SignoffListResponse(items=[SignoffState(**s) for s in await signoffs.current_states(db, engagement, user)])


@router.get("/engagements/{engagement_id}/signoffs/history", response_model=HistoryResponse)
async def signoff_history(
    engagement_id: str,
    target_type: str | None = Query(None),
    target_key: str | None = Query(None),
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    engagement = await _engagement(db, engagement_id, user, write=False)
    try:
        events = await signoffs.history(db, engagement, target_type=target_type, target_key=target_key)
    except SignoffError as exc:
        return _fail(exc)
    return HistoryResponse(items=[SignoffEvent(**e) for e in events])
