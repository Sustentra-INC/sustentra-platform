"""GET /v1/portal/engagements/{engagement_id}/inquiry: the documents this client was asked for (sent lines addressed to
them). The upload is the portal's own ``/uploads`` with ``inquiry_line_id``.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.inquiry import _arrivals, _sites
from backend.app.api.portal import _engagement, portal_user
from backend.app.core.auth import CurrentUser, allows_client
from backend.app.core.db import get_db_session
from backend.app.services import portal_inquiry_service as portal_inquiry

register_coded_errors(__name__)
router = APIRouter(prefix="/v1/portal", tags=["client-portal"])


@router.get("/engagements/{engagement_id}/inquiry", response_model=dict[str, Any])
async def list_inquiry(
    engagement_id: str,
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _engagement(db, engagement_id, user)
    rows = await portal_inquiry.lines_of(db, engagement, user)
    found = await _arrivals(db, engagement, user, rows)  # the team's view of what has arrived, for "missing" only
    return {"items": await portal_inquiry.answer(db, engagement, user, rows, found, _sites(engagement))}


allows_client(list_inquiry)
