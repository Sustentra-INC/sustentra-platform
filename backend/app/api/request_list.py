"""The Requests page's list and its reminder.

* GET /v1/engagements/{id}/requests/list               every request, flat, with its tab and the tab counts (s1_reader)
* PUT /v1/engagements/{id}/requests/{ask_id}/reminder  ``{days: 1|3|7|null}`` on a sent request (s1_writer)

Neither sends anything. The rules are in ``services/request_list_service``.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, BeforeValidator, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import requests as requests_api
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.request_categories import _context
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import request_list_service as lists
from backend.app.services import request_reply_service as replies
from backend.app.services import request_service as rs
from backend.app.services import workpaper_item_service

router = APIRouter(prefix="/v1", tags=["requests"])


class ReminderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: Annotated[Literal[1, 3, 7] | None, BeforeValidator(requests_api.whole_number)]  # required: null turns it off


@router.get("/engagements/{engagement_id}/requests/list", response_model=dict[str, Any])
async def list_requests(
    engagement_id: str,
    tz: str | None = Query(None, description="the viewer's IANA time zone; UTC when missing or unknown"),
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _visible(db, engagement_id, user)
    stored = await workpaper_item_service.list_items(db, engagement["id"], requests_api.KIND)
    rows = [(r["item_key"], r["payload"]) for r in stored if isinstance(r["payload"], dict) and not rs.removed_draft(r["payload"])]
    settings = engagement.get("settings")
    context = (await _context(db, engagement, user)
               if lists.needs_documents([ask for _key, ask in rows], settings) else None)
    zone = lists.zone_of(tz)
    return lists.build_list(rows, await replies.activity(db, engagement["id"]), lists.Categories(settings, context),
                            requests_api._now().astimezone(zone).date(), zone)


@router.put("/engagements/{engagement_id}/requests/{ask_id}/reminder", response_model=dict[str, Any])
async def set_reminder(
    ask_id: str,
    body: ReminderBody,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Setting it counts the days from today again. A draft takes its reminder when it is sent."""

    ask = await requests_api._locked(db, engagement, ask_id)
    if ask.get("state") != rs.REQUESTED:
        raise HTTPException(status_code=409, detail="request_not_open")
    updated = {**ask, "reminder": lists.reminder(body.days, rs.actor_of(user), requests_api._now())}
    return await requests_api._save(db, engagement, ask_id, updated, user)
