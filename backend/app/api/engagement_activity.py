"""BE-12 - the engagement activity log (the "Activity log" page and the audit file).

* GET /v1/engagements/{id}/activity              a page of events, newest first, cursor-paginated
* GET /v1/engagements/{id}/activity/export.csv   the same events and filters, streamed as CSV

Who: the engagement's team (org_admin / org_member of its org; a provider_admin may read, for support). Another
org's engagement is 404 ``engagement_not_found``; so is any other role, a client portal user included: the log
is team-internal and the route must not reveal that it exists. The engagement guard is the shared
``engagements._visible``, so whatever it checks (org now, the engagement's own team later) applies here too.

Every item is built by ``services/activity_log.py``: names are resolved when read, and no value, note or comment
text can appear. Every refusal is ``{"detail": "<code>"}``.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.api import documents as documents_api
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.engagements import _visible
from backend.app.core.auth import CLIENT_REFUSED_DETAIL, CLIENT_ROLE, CurrentUser, get_current_user
from backend.app.core.db import get_db_session, get_sessionmaker_dependency, set_provider, set_tenant
from backend.app.services import activity_log as log
from backend.app.services.activity_log import ActivityError

router = APIRouter(prefix="/v1", tags=["engagement-activity"])
register_coded_errors(__name__)  # BE-9: the engagement guard answers with this router's codes

TEAM_ROLES = ("org_admin", "org_member", "provider_admin")


class Actor(BaseModel):
    name: str
    initials: str
    role: str
    kind: str  # team | client | system
    user_id: str | None = None  # DA-3: null for an automatic event


class Target(BaseModel):
    type: str
    id: str
    name: str | None = None


class ActivityItem(BaseModel):
    id: str
    at: str
    actor: Actor
    event_type: str
    label: str
    target: Target
    summary: str
    count: int | None = None  # B-7: saves shown as this one row (only a run of Setup saves)
    first_at: str | None = None
    event_ids: list[str] | None = None


class ActivityPage(BaseModel):
    items: list[ActivityItem]
    next_cursor: str | None


async def activity_reader(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """The team only. Anyone else (a client, a role added later) gets the answer a stranger gets: 404."""

    if user.role == CLIENT_ROLE:  # the central denial's answer (BE-8), as every other route gives a client
        raise HTTPException(status_code=404, detail=CLIENT_REFUSED_DETAIL)
    if user.role not in TEAM_ROLES:
        raise HTTPException(status_code=404, detail="engagement_not_found")
    return user


def _fail(exc: ActivityError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.code)


async def _engagement(db: AsyncSession, engagement_id: str, user: CurrentUser) -> dict[str, Any]:
    try:
        return await _visible(db, engagement_id, user)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="engagement_not_found") from exc
        raise


def _document_names(engagement_id: str) -> Any:
    """A loader for the engagement's document names (id -> file name): one listing, read when first needed."""

    def load() -> dict[str, str]:
        listed = documents_api.current_upload_service().list_documents(engagement_id)
        return {str(d["document_id"]): str(d.get("file_name") or "") for d in listed if d.get("document_id")}

    return load


async def _filters(types: str | None, user_id: str | None, from_: str | None, to: str | None,
                   target_type: str | None, target_id: str | None) -> log.Filters:
    try:
        return log.parse_filters(types=types, user_id=user_id, from_=from_, to=to, target_type=target_type,
                                 target_id=target_id)
    except ActivityError as exc:
        raise _fail(exc) from exc


@router.get("/engagements/{engagement_id}/activity", response_model=ActivityPage, response_model_exclude_unset=True)
async def list_activity(
    engagement_id: str,
    cursor: str | None = Query(None, max_length=512),
    limit: int = Query(log.DEFAULT_LIMIT),
    types: str | None = Query(None, max_length=2000),
    user_id: str | None = Query(None, max_length=64),
    from_: str | None = Query(None, alias="from", max_length=40),
    to: str | None = Query(None, max_length=40),
    target_type: str | None = Query(None, max_length=40),
    target_id: str | None = Query(None, max_length=400),
    user: CurrentUser = Depends(activity_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> ActivityPage:
    engagement = await _engagement(db, engagement_id, user)
    try:
        size = log.check_limit(limit)
        filters = await _filters(types, user_id, from_, to, target_type, target_id)
        rows, more = await log.fetch_rows(db, engagement, filters, cursor=cursor, after=None, limit=size,
                                          as_listed=True)
        rows, more = await log.finish_last_group(db, engagement, filters, rows, more)
    except ActivityError as exc:
        raise _fail(exc) from exc
    shown = log.group_saves(rows)  # repeated Setup saves by one person show once; the CSV keeps every event
    ctx = await _context(db, engagement, shown)
    items = log.build_items(shown, ctx, str(engagement["id"]))
    return ActivityPage(items=[ActivityItem(**i) for i in items],
                        next_cursor=log.next_cursor(engagement, filters, rows, more))


async def _context(db: AsyncSession, engagement: dict[str, Any], rows: list[Any],
                   names: dict[str, str] | None = None) -> log.Context:
    """Names for a page. The document listing is a sync store call: off the event loop, once, and only when
    the page names a document."""

    loaded: dict[str, str] = {}
    if names is not None:
        loaded = names
    elif log.needs_documents(rows):
        loaded = await run_in_threadpool(_document_names(str(engagement["id"])))
    return await log.build_context(db, engagement, rows, loaded)


@router.get("/engagements/{engagement_id}/activity/export.csv")
async def export_activity(
    engagement_id: str,
    types: str | None = Query(None, max_length=2000),
    user_id: str | None = Query(None, max_length=64),
    from_: str | None = Query(None, alias="from", max_length=40),
    to: str | None = Query(None, max_length=40),
    target_type: str | None = Query(None, max_length=40),
    target_id: str | None = Query(None, max_length=400),
    user: CurrentUser = Depends(activity_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
) -> StreamingResponse:
    engagement = await _engagement(db, engagement_id, user)
    filters = await _filters(types, user_id, from_, to, target_type, target_id)
    names = await run_in_threadpool(_document_names(str(engagement["id"])))
    provider = user.is_provider
    stamp = datetime.now().strftime("%Y%m%d")

    async def stream() -> AsyncIterator[str]:
        # The request's session is closed by the time this runs: each chunk gets its own short transaction in the
        # same RLS scope, so memory stays at one chunk however long the log is.
        yield log.csv_header()
        position: tuple[datetime, uuid.UUID] | None = None
        while True:
            async with sessions() as session, session.begin():
                if provider:
                    await set_provider(session)
                else:
                    await set_tenant(session, engagement["org_id"])
                rows, more = await log.fetch_rows(session, engagement, filters, cursor=None, after=position,
                                                  limit=log.EXPORT_PAGE)
                ctx = await _context(session, engagement, rows, names)
                chunk = log.csv_rows(log.build_items(rows, ctx, str(engagement["id"])))
            if chunk:
                yield chunk
            if not (more and rows):
                return
            position = (rows[-1]["created_at"], rows[-1]["id"])

    return StreamingResponse(
        stream(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="activity-{str(engagement["id"])[:8]}-{stamp}.csv"',
                 "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
