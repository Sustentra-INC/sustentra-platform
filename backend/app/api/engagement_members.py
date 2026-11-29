"""BE-9 - who is on an engagement.

* GET    /v1/engagements/{engagement_id}/members            org_admin, a member of it, provider_admin (read)
* POST   /v1/engagements/{engagement_id}/members            org_admin or a member of it
* DELETE /v1/engagements/{engagement_id}/members/{user_id}  org_admin or a member of it

Another org's engagement, and an engagement an org member is not on, answer 404. Mounted with the
other S1 routers, so ``engagement_guard`` has already refused a non-member before these run.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.engagements import _visible
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import engagement_member_service, engagement_service
from backend.app.services.audit_log import write_audit_event

router = APIRouter(prefix="/v1", tags=["engagement-members"])


class AddMemberRequest(BaseModel):
    user_id: uuid.UUID


class MemberResponse(BaseModel):
    user_id: uuid.UUID
    name: str
    email: str
    role: str
    user_status: str
    access: str
    added_by: uuid.UUID | None
    added_at: datetime


class MemberListResponse(BaseModel):
    items: list[MemberResponse]


async def _audit(db: AsyncSession, request: Request, user: CurrentUser, event: str, engagement: dict[str, Any],
                 member_id: uuid.UUID) -> None:
    await write_audit_event(
        db, event, org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
        target_type="engagement", target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        metadata={"user_id": str(member_id), "access": "member"})


@router.get("/engagements/{engagement_id}/members", response_model=MemberListResponse)
async def list_engagement_members(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> MemberListResponse:
    engagement = await _visible(db, engagement_id, user)
    rows = await engagement_member_service.list_members(db, engagement["id"])
    return MemberListResponse(items=[MemberResponse(**row) for row in rows])


@router.post("/engagements/{engagement_id}/members", response_model=MemberResponse)
async def add_engagement_member(
    engagement_id: str,
    payload: AddMemberRequest,
    request: Request,
    response: Response,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> MemberResponse:
    engagement = await _visible(db, engagement_id, user)
    if not await engagement_member_service.addable_user(db, engagement["org_id"], payload.user_id):
        raise HTTPException(status_code=422, detail="user_not_in_org")
    added = await engagement_member_service.add_member(
        db, org_id=engagement["org_id"], engagement_id=engagement["id"], user_id=payload.user_id,
        added_by=user.id)
    if added:
        await _audit(db, request, user, "engagement_member_added", engagement, payload.user_id)
    response.status_code = 201 if added else 200  # already a member: nothing changes
    row = await engagement_member_service.get_member(db, engagement["id"], payload.user_id)
    assert row is not None
    return MemberResponse(**row)


@router.delete("/engagements/{engagement_id}/members/{user_id}", status_code=204)
async def remove_engagement_member(
    engagement_id: str,
    user_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    engagement = await _visible(db, engagement_id, user)
    member_id = engagement_member_service.as_uuid(user_id)
    if member_id is None:
        raise HTTPException(status_code=404, detail="member_not_found")
    # Removals of one engagement take turns: two people removing each other cannot both pass the check.
    await engagement_service.lock_engagement(db, str(engagement["id"]))
    if not await engagement_member_service.is_member(db, member_id, str(engagement["id"])):
        raise HTTPException(status_code=404, detail="member_not_found")
    target = await engagement_member_service.get_member(db, engagement["id"], member_id)
    leaves = await engagement_member_service.live_member_count(db, engagement["id"]) - (
        1 if target is not None and target["user_status"] in ("active", "invited") else 0)
    if leaves <= 0 and not await engagement_member_service.org_has_active_admin(db, engagement["org_id"]):
        raise HTTPException(status_code=409, detail="last_member")
    await engagement_member_service.remove_member(
        db, engagement_id=engagement["id"], user_id=member_id, removed_by=user.id)
    await _audit(db, request, user, "engagement_member_removed", engagement, member_id)
    return Response(status_code=204)
