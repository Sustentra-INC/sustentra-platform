"""The reviewer's mapping of a facility to a consolidation entity (BE-11b): add-only decisions.

When a consolidation approach is confirmed on Methodology review and a facility's name does not tie it to exactly one
entity, its share is unknown (``consolidation_basis``). A reviewer maps the facility to an entity here, and the mapping
wins over the name. Storage is ``workpaper_items`` kind ``consolidation_map`` (migration 0042) and add-only, like the
decisions on calculation lines (0028): every decision inserts a NEW row

    {facility_id, entity_field, seq}

and the row with the highest ``seq`` of a facility is its current mapping. ``entity_field`` is the Methodology row
(``entity:...``) the facility belongs to, or null to take the mapping back.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services.workpaper_item_service import insert_item

KIND = "consolidation_map"


class MappingConflict(Exception):
    """Another decision on this facility landed first (409)."""


def item_key(facility_id: str, seq: int) -> str:
    return f"{hashlib.sha256(facility_id.encode()).hexdigest()[:40]}:{seq}"


async def lock(db: AsyncSession, engagement_id: uuid.UUID | str, facility_id: str) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:key AS text), 0))"),
                     {"key": f"consolidation-map:{engagement_id}:{facility_id}"})


async def events(db: AsyncSession, engagement_id: uuid.UUID | str) -> dict[str, dict[str, Any]]:
    """The current event of each facility (the highest ``seq``)."""

    rows = await db.execute(
        text("""
            SELECT DISTINCT ON (payload ->> 'facility_id') payload, created_by, created_at
              FROM workpaper_items
             WHERE engagement_id = :engagement_id AND kind = :kind
             ORDER BY payload ->> 'facility_id', (payload ->> 'seq')::int DESC
        """),
        {"engagement_id": engagement_id, "kind": KIND},
    )
    return {str(r["payload"]["facility_id"]): {**r["payload"], "created_by": r["created_by"],
                                               "created_at": r["created_at"]} for r in rows.mappings()}


async def current(db: AsyncSession, engagement_id: uuid.UUID | str) -> dict[str, str]:
    """``{facility id: entity field}`` of the mappings in force."""

    return {f: str(e["entity_field"]) for f, e in (await events(db, engagement_id)).items() if e.get("entity_field")}


async def append(db: AsyncSession, *, org_id: uuid.UUID, engagement_id: uuid.UUID, facility_id: str,
                 entity_field: str | None, previous_seq: int, user_id: uuid.UUID | None) -> dict[str, Any]:
    """Insert the next decision of the facility. Never an update. Call it under ``lock``."""

    seq = previous_seq + 1
    event: dict[str, Any] = {"facility_id": facility_id, "entity_field": entity_field, "seq": seq}
    row = await insert_item(db, org_id=org_id, engagement_id=engagement_id, kind=KIND,
                            item_key=item_key(facility_id, seq), payload=event, user_id=user_id)
    if row is None:
        raise MappingConflict("This facility was mapped by someone else a moment ago. Reload to see the current state.")
    return event
