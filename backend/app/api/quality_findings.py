"""The user's resolution of a possible duplicate or overlap (BE-15c).

* POST /v1/engagements/{id}/quality-findings/{finding_id}/resolve
      {resolution: not_duplicate | separate_meters | reopen, reason}

A finding (``recalculation.quality_checks[]``: a possible duplicate or overlapping days, per facility and fuel) stays
open until the user resolves it, and while it is open its category is never shown as complete (an open item
``possible_double_count``). The user decides; nothing is set aside here and no number changes:

* ``not_duplicate`` / ``separate_meters`` close the finding. Both records then count if both are accepted. The
  resolution is kept as a ``workpaper_items`` row (kind ``quality_resolution``, migration 0049) and is read back
  against the records as they are: when a record of the pair changes (its dates, quantity, unit, account, meter or
  invoice), the resolution no longer applies and the finding is open again (``stale_resolution``).
* ``reopen`` takes a resolution back.
* To count only one of the two, use what the reviewer already has: reject the value, or mark the document a
  duplicate, withdrawn or superseded. The finding then disappears (a rejected record: ``settled``).

Writes are s1_writer on an open engagement: a reader (provider_admin) gets 403, another org's engagement 404, an
archived one 409, and a client user is refused with the rest of the S1 routes. Who acted and when come from the
session. One ``quality_finding_resolved`` audit event (ids and resolution; never the reason) in the same transaction.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import re
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import recalculation as recalculation_api
from backend.app.api.engagements import require_open_engagement
from backend.app.api.s1_access import s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import data_quality_checks as quality
from backend.app.services import engagement_service, workpaper_item_service
from backend.app.services.audit_log import write_audit_event
from backend.app.services.request_service import actor_of, stamp

router = APIRouter(prefix="/v1", tags=["quality-findings"])

KIND = "quality_resolution"
FINDING_ID = re.compile(r"^[0-9a-f]{20}$")


class ResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution: Literal["not_duplicate", "separate_meters", "reopen"]
    reason: str | None = Field(None, max_length=2000)


@router.post("/engagements/{engagement_id}/quality-findings/{finding_id}/resolve", response_model=dict[str, Any])
async def resolve_finding(
    finding_id: str,
    body: ResolveBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    reason = (body.reason or "").strip()
    if body.resolution != "reopen" and not reason:
        raise HTTPException(status_code=422, detail="reason: say why these are not one bill counted twice.")
    if not FINDING_ID.fullmatch(finding_id):
        raise HTTPException(status_code=404, detail="finding_not_found")
    assert user.org_id is not None  # s1_writer excludes provider_admin
    result = await recalculation_api.run_recalculation(db, engagement, user)
    finding = next((f for f in result.get("quality_checks", []) if f.get("id") == finding_id and quality.is_flagged(f)),
                   None)
    if finding is None:
        raise HTTPException(status_code=404, detail="finding_not_found")
    if finding.get("settled"):
        raise HTTPException(status_code=409, detail="One of these records was rejected, so there is nothing to resolve.")
    now, actor = datetime.now(UTC), actor_of(user)
    await engagement_service.lock_engagement(db, str(engagement["id"]))
    row = await workpaper_item_service.save_item(
        db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=KIND, item_key=finding_id,
        payload={"resolution": body.resolution, "reason": reason or None, "by": actor.name, "by_user_id": actor.user_id,
                 "at": stamp(now), "signature": finding["signature"], "category": finding["category"],
                 "trigger": finding["trigger"]},
        user_id=user.id)
    await write_audit_event(
        db, "quality_finding_resolved", org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
        target_type="engagement", target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        metadata={"finding_id": finding_id, "resolution": body.resolution, "category": finding["category"],
                  "trigger": finding["trigger"]})  # never the reason
    payload = row["payload"]
    return {"finding_id": finding_id, "resolution": payload["resolution"],
            "resolved": None if payload["resolution"] == "reopen" else {
                "by": payload["by"], "at": payload["at"], "resolution": payload["resolution"],
                "reason": payload["reason"]}}
