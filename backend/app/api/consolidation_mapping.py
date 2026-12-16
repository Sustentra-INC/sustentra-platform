"""Which consolidation entity a facility belongs to (BE-11b).

* GET /v1/engagements/{id}/consolidation-mapping               every Setup facility: its share's state (s1_reader)
* PUT /v1/engagements/{id}/consolidation-mapping/{facility_id} map a facility to an entity, or take it back (s1_writer)

Since PRO-20 (15 Dec) a facility's share no longer comes from its entity: 100 under either control approach, the share
entered on its facility row under Equity Share (``services/consolidation_basis``). The mapping is still stored and
audited (add-only, ``services/consolidation_mapping``) but decides no share; GET reports each facility's share as the
recalculation reads it (``state``: ``no_approach``, ``unmapped`` when Equity Share has no share entered, else
``facility_share``).

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import consolidation_basis, consolidation_mapping
from backend.app.services.audit_log import write_audit_event
from backend.app.services.calculation_lines import facility_anchor_id
from backend.app.services.engagement_recalculation_service import setup_facilities

router = APIRouter(prefix="/v1", tags=["consolidation"])


class MappingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_field: str | None = Field(None, max_length=200, description="the entity row, e.g. entity:ab12cd; null takes the mapping back")


def _state(basis: dict[str, Any] | None, facility: dict[str, Any]) -> dict[str, Any]:
    facility_id = facility_anchor_id(facility)
    share = consolidation_basis.resolve(basis, facility.get("name"), facility_id)
    out: dict[str, Any] = {"facility_id": facility_id, "name": facility.get("name"),
                           "share_pct": None if share.unmapped else share.pct, "source": share.source}
    if share.unmapped:
        out["state"] = "unmapped"
        out["reason"] = share.source["unresolved"]
        out["candidates"] = share.source["candidates"]
    elif basis is None:
        out["state"] = "no_approach"
    else:
        out["state"] = "facility_share"
    return out


@router.get("/engagements/{engagement_id}/consolidation-mapping")
async def get_mapping(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _visible(db, engagement_id, user)
    basis = await consolidation_basis.load_basis(db, engagement["id"], engagement.get("settings"))
    return {"approach": (basis or {}).get("approach"),
            "entities": [{"entity_field": e["field_id"], "entity": e["name"], "facilities": e["facilities"]}
                         for e in (basis or {}).get("entities", [])],
            "facilities": [_state(basis, f) for f in setup_facilities(engagement.get("settings"))]}


@router.put("/engagements/{engagement_id}/consolidation-mapping/{facility_id}")
async def put_mapping(
    facility_id: str,
    body: MappingBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    facility = next((f for f in setup_facilities(engagement.get("settings"))
                     if facility_anchor_id(f) == facility_id), None)
    if facility is None:
        raise HTTPException(status_code=404, detail="unknown_facility")
    basis = await consolidation_basis.load_basis(db, engagement["id"], engagement.get("settings"))
    if basis is None:
        raise HTTPException(status_code=409, detail="no_approach_confirmed")
    if body.entity_field is not None and body.entity_field not in {e["field_id"] for e in basis["entities"]}:
        raise HTTPException(status_code=422, detail="unknown_entity")
    await consolidation_mapping.lock(db, engagement["id"], facility_id)
    stored = (await consolidation_mapping.events(db, engagement["id"])).get(facility_id)
    if (stored or {}).get("entity_field") == body.entity_field:
        raise HTTPException(status_code=409, detail="nothing_to_change")
    try:
        event = await consolidation_mapping.append(
            db, org_id=engagement["org_id"], engagement_id=engagement["id"], facility_id=facility_id,
            entity_field=body.entity_field, previous_seq=int((stored or {}).get("seq") or 0), user_id=user.id)
    except consolidation_mapping.MappingConflict as exc:
        raise HTTPException(status_code=409, detail="state_changed") from exc
    await write_audit_event(
        db, "consolidation_mapping_decision", org_id=engagement["org_id"], actor_user_id=user.id,
        actor_role=user.role, target_type="engagement", target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"),
        metadata={"facility_id": facility_id, "entity_field": body.entity_field, "seq": event["seq"]})
    basis = {**basis, "mapping": await consolidation_mapping.current(db, engagement["id"])}
    return {"seq": event["seq"], **_state(basis, facility)}
