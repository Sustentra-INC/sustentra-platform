"""BE-2 - team-internal comments on any box, block or line of an engagement (migration 0031).

* GET    /v1/engagements/{id}/comments?target_type=&target_key=&limit=   the list, oldest first (s1_reader)
* GET    /v1/engagements/{id}/comments/summary                           live counts per target, for badges (s1_reader)
* POST   /v1/engagements/{id}/comments                                   {target_type, target_key, body} (s1_writer)
* PATCH  /v1/engagements/{id}/comments/{comment_id}                      {body}: the author only (s1_writer)
* DELETE /v1/engagements/{id}/comments/{comment_id}                      tombstone: the author or an org admin (s1_writer)
* GET    /v1/engagements/{id}/comments/{comment_id}/versions             every body the comment had (s1_reader)

Another org's engagement or comment answers 404, a provider_admin gets 403 on writes and an archived engagement
409 ``engagement_archived``. Every refusal is ``{"detail": "<code>"}``. The rules are ``services/comment_service``.
Comments are team-internal: a client portal user must never be given these routes.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import comment_service as comments
from backend.app.services.comment_service import CommentError
from backend.app.services.engagement_setup import initials_of_signer

register_coded_errors(__name__)  # BE-9: the engagement guard answers with this router's codes
router = APIRouter(prefix="/v1", tags=["engagement-comments"])


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateComment(_Body):
    # Plain strings: the service checks them and answers with a code (invalid_target_type, invalid_body ...).
    target_type: str
    target_key: str
    body: str


class EditComment(_Body):
    body: str


class CommentResponse(BaseModel):
    id: uuid.UUID
    engagement_id: uuid.UUID
    target_type: str
    target_key: str
    body: str | None  # null once deleted
    author_user_id: uuid.UUID | None
    author_name: str
    author_initials: str = ""  # the engagement's Setup team's, as stamps have them
    created_at: datetime
    edited: bool
    edited_at: datetime | None
    deleted: bool
    deleted_at: datetime | None
    deleted_by: uuid.UUID | None


class CommentListResponse(BaseModel):
    items: list[CommentResponse]
    total: int  # live (not deleted) comments matching the filters, whatever the limit
    truncated: bool  # older comments were left out by the limit; the newest are always returned


class SummaryItem(BaseModel):
    target_type: str
    target_key: str
    count: int
    latest_created_at: datetime


class SummaryResponse(BaseModel):
    items: list[SummaryItem]


class VersionItem(BaseModel):
    version: int
    body: str | None  # null once the comment is deleted
    created_at: datetime
    created_by: uuid.UUID | None


class VersionListResponse(BaseModel):
    comment_id: uuid.UUID
    deleted: bool
    items: list[VersionItem]


def _fail(exc: CommentError) -> HTTPException:
    headers = {"Retry-After": str(comments.RETRY_AFTER)} if exc.status == 429 else None
    return HTTPException(status_code=exc.status, detail=exc.code, headers=headers)


async def _engagement(db: AsyncSession, engagement_id: str, user: CurrentUser, *, write: bool) -> dict[str, Any]:
    """The shared engagement guards (``engagements._visible`` / ``require_open_engagement``), so whatever they
    check (org, later the engagement's own team) applies here too; their refusals get this module's codes."""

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


def _shown(item: dict[str, Any], engagement: dict[str, Any]) -> CommentResponse:
    initials = initials_of_signer(engagement.get("settings"), item["author_name"])
    return CommentResponse(**item, author_initials=initials)


def _meta(request: Request) -> dict[str, Any]:
    return {
        "request_id": getattr(request.state, "request_id", None),
        "ip_address": request.client.host if request.client else None,
        "user_agent": request.headers.get("user-agent"),
    }


@router.get("/engagements/{engagement_id}/comments", response_model=CommentListResponse)
async def list_comments(
    engagement_id: str,
    target_type: str | None = Query(None),
    target_key: str | None = Query(None),
    limit: int = Query(500, ge=1, le=comments.MAX_LIST),
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> CommentListResponse:
    try:
        engagement = await _engagement(db, engagement_id, user, write=False)
        found = await comments.list_comments(db, engagement, target_type=target_type, target_key=target_key,
                                             limit=limit)
    except CommentError as exc:
        raise _fail(exc) from exc
    return CommentListResponse(items=[_shown(item, engagement) for item in found["items"]], total=found["total"],
                               truncated=found["truncated"])


@router.get("/engagements/{engagement_id}/comments/summary", response_model=SummaryResponse)
async def comment_summary(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> SummaryResponse:
    try:
        engagement = await _engagement(db, engagement_id, user, write=False)
        items = await comments.summary(db, engagement)
    except CommentError as exc:
        raise _fail(exc) from exc
    return SummaryResponse(items=[SummaryItem(**item) for item in items])


@router.post("/engagements/{engagement_id}/comments", response_model=CommentResponse, status_code=201)
async def add_comment(
    engagement_id: str,
    payload: CreateComment,
    request: Request,
    response: Response,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> CommentResponse:
    try:
        engagement = await _engagement(db, engagement_id, user, write=True)
        item, created = await comments.create(
            db, engagement, user, target_type=payload.target_type, target_key=payload.target_key,
            body=payload.body, meta=_meta(request))
    except CommentError as exc:
        raise _fail(exc) from exc
    if not created:
        response.status_code = 200  # a double submit: the comment that is already there
    return _shown(item, engagement)


@router.patch("/engagements/{engagement_id}/comments/{comment_id}", response_model=CommentResponse)
async def edit_comment(
    engagement_id: str,
    comment_id: str,
    payload: EditComment,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> CommentResponse:
    try:
        engagement = await _engagement(db, engagement_id, user, write=True)
        item = await comments.edit(db, engagement, user, comment_id, body=payload.body, meta=_meta(request))
    except CommentError as exc:
        raise _fail(exc) from exc
    return _shown(item, engagement)


@router.delete("/engagements/{engagement_id}/comments/{comment_id}", response_model=CommentResponse)
async def delete_comment(
    engagement_id: str,
    comment_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> CommentResponse:
    try:
        engagement = await _engagement(db, engagement_id, user, write=True)
        item = await comments.delete(db, engagement, user, comment_id, meta=_meta(request))
    except CommentError as exc:
        raise _fail(exc) from exc
    return _shown(item, engagement)


@router.get("/engagements/{engagement_id}/comments/{comment_id}/versions", response_model=VersionListResponse)
async def comment_versions(
    engagement_id: str,
    comment_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> VersionListResponse:
    try:
        engagement = await _engagement(db, engagement_id, user, write=False)
        result = await comments.versions(db, engagement, comment_id)
    except CommentError as exc:
        raise _fail(exc) from exc
    return VersionListResponse(**result)
