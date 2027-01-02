"""PRO-198: Findings and conclusions.

* GET /v1/engagements/{id}/findings-fields           the fields somebody saved (s1_reader)
* PUT /v1/engagements/{id}/findings-fields/{field}   {value, base_version} (s1_writer)
* GET /v1/engagements/{id}/review-trail              who accepted and who reviewed each page (s1_reader)

Another org's engagement answers 404 ``engagement_not_found``, an archived one 409 ``engagement_archived`` on a write, a
provider_admin gets 403 on a write. Every refusal is ``{"detail": "<code>"}``; ``field_changed`` also carries
``current``. The rules are ``services/findings_page`` and ``signoff_service.review_trail``.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.engagement_signoffs import _engagement
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import findings_page
from backend.app.services import signoff_service as signoffs
from backend.app.services.audit_log import write_audit_event

register_coded_errors(__name__)  # BE-9: the engagement guard answers with this router's codes
router = APIRouter(prefix="/v1", tags=["findings-page"])


class FieldSave(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str
    base_version: int = Field(ge=0)


class FindingsField(BaseModel):
    field: str
    value: str
    version: int
    updated_by: str | None
    updated_at: datetime | None


class FindingsFieldList(BaseModel):
    items: list[FindingsField]


class TrailPerson(BaseModel):
    name: str
    initials: str
    user_id: uuid.UUID | None
    at: datetime
    mine: bool
    stale: bool
    stale_reason: str | None
    stale_parts: list[str]


class TrailPage(BaseModel):
    page: str
    accepted: list[TrailPerson] | None  # None: the page has no Accept among its sign-offs
    reviewed: list[TrailPerson]


class ReviewTrail(BaseModel):
    items: list[TrailPage]


@router.get("/engagements/{engagement_id}/findings-fields", response_model=FindingsFieldList)
async def list_findings_fields(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> FindingsFieldList:
    engagement = await _engagement(db, engagement_id, user, write=False)
    return FindingsFieldList(items=[FindingsField(**f) for f in await findings_page.list_fields(db, engagement["id"])])


@router.put("/engagements/{engagement_id}/findings-fields/{field}", response_model=FindingsField)
async def save_findings_field(
    engagement_id: str,
    field: str,
    body: FieldSave,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    engagement = await _engagement(db, engagement_id, user, write=True)
    try:
        saved, written = await findings_page.save_field(
            db, engagement, user, field=field, value=body.value, base_version=body.base_version)
    except findings_page.FieldRefused as exc:
        content: dict[str, Any] = {"detail": exc.code}
        if exc.current is not None:
            content["current"] = FindingsField(**exc.current).model_dump(mode="json")
        return JSONResponse(status_code=exc.status, content=content)
    if written:
        await write_audit_event(
            db, "workpaper_item_saved", org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
            target_type="engagement", target_id=str(engagement["id"]),
            request_id=getattr(request.state, "request_id", None),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            metadata={"engagement_id": str(engagement["id"]), "kind": findings_page.KIND, "item_key": field},
        )  # never the text
    return FindingsField(**saved)


class ReviewBasis(BaseModel):
    basis: str


@router.get("/engagements/{engagement_id}/review-basis", response_model=ReviewBasis)
async def review_basis(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    engagement = await _engagement(db, engagement_id, user, write=False)
    try:
        return ReviewBasis(basis=await signoffs.page_token(db, engagement, user))
    except signoffs.SignoffError as exc:
        return JSONResponse(status_code=exc.status, content={"detail": exc.code})


@router.get("/engagements/{engagement_id}/review-trail", response_model=ReviewTrail)
async def review_trail(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> ReviewTrail:
    engagement = await _engagement(db, engagement_id, user, write=False)
    return ReviewTrail(items=[TrailPage(**p) for p in await signoffs.review_trail(db, engagement, user)])
