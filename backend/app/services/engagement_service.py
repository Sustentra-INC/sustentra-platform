"""S1-BE-002 - engagements (migration 0008), read and written in the caller's RLS context.

The request's DB session already carries the tenant context set by
``get_current_user`` (org users: their org; provider admins: provider scope), so
every query here is filtered by Row-Level Security as well as by the API's checks.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = (
    "id, org_id, name, client_name, reporting_period_start, reporting_period_end, status, settings, "
    "created_by, created_at, updated_at, lines_before_0062"
)
# PRO-97: the Level 2s an existing engagement keeps (migration 0062). A column of its own, so older code saving settings
# neither refuses nor drops it; on a loaded engagement it is read as this setting, which is never stored or answered.
LINES_BEFORE = "linesBefore0062"

# Columns PATCH may change (settings is replaced as a whole).
UPDATABLE = ("name", "client_name", "reporting_period_start", "reporting_period_end", "status", "settings")


def _row(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    if isinstance(row.get("settings"), str):  # pragma: no cover - asyncpg returns JSONB as str without a codec
        row["settings"] = json.loads(row["settings"])
    kept = row.pop("lines_before_0062", None)
    if isinstance(kept, str):  # pragma: no cover - as above
        kept = json.loads(kept)
    if kept:
        row["settings"] = {**(row.get("settings") or {}), LINES_BEFORE: kept}
    return row


def _stored(settings: dict[str, Any] | None) -> str:
    """Settings as written: without the kept lines a loaded engagement carries (their own column)."""

    return json.dumps({k: v for k, v in (settings or {}).items() if k != LINES_BEFORE})


def _as_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def list_engagements(
    db: AsyncSession, *, include_archived: bool = False, org_id: uuid.UUID | None = None,
    member_user_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """``member_user_id``: only engagements where that user has a live membership (BE-9)."""

    where = ["TRUE"]
    params: dict[str, Any] = {}
    if not include_archived:
        where.append("status = 'active'")
    if org_id is not None:
        where.append("org_id = :org_id")
        params["org_id"] = org_id
    if member_user_id is not None:
        where.append("EXISTS (SELECT 1 FROM engagement_members m WHERE m.engagement_id = engagements.id "
                     "AND m.user_id = :member_user_id AND m.access = 'member' AND m.removed_at IS NULL)")
        params["member_user_id"] = member_user_id
    rows = await db.execute(
        text(f"SELECT {_COLUMNS} FROM engagements WHERE {' AND '.join(where)} ORDER BY updated_at DESC, id"),
        params,
    )
    return [_row(r) for r in rows.mappings()]


async def get_engagement(db: AsyncSession, engagement_id: str) -> dict[str, Any] | None:
    key = _as_uuid(engagement_id)
    if key is None:
        return None
    row = (
        await db.execute(text(f"SELECT {_COLUMNS} FROM engagements WHERE id = :id"), {"id": key})
    ).mappings().first()
    return _row(row) if row else None


async def is_archived(db: AsyncSession, engagement_id: str | None) -> bool:
    """True when the engagement exists and is archived. A missing or unreadable id is not archived: the routes
    that call this have their own existence checks."""

    if not engagement_id:
        return False
    row = await get_engagement(db, str(engagement_id))
    return row is not None and row["status"] == "archived"


async def lock_engagement(db: AsyncSession, engagement_id: str) -> dict[str, Any] | None:
    """The engagement, read again after taking its row lock (held until the transaction ends).
    Everything that changes the engagement's lines or its documents' placements takes this lock
    first, so two writers run one after the other and each reads what the other saved."""

    key = _as_uuid(engagement_id)
    if key is None:
        return None
    # NO KEY UPDATE, not UPDATE: it still makes writers take turns, but it does not block the inserts that
    # reference this row (a workpaper item takes a KEY SHARE lock on its engagement), which would deadlock.
    await db.execute(text("SELECT 1 FROM engagements WHERE id = :id FOR NO KEY UPDATE"), {"id": key})
    return await get_engagement(db, engagement_id)


async def create_engagement(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    created_by: uuid.UUID,
    name: str,
    client_name: str | None,
    reporting_period_start: date | None,
    reporting_period_end: date | None,
    settings: dict[str, Any],
) -> dict[str, Any]:
    row = (
        await db.execute(
            text(
                f"""
                INSERT INTO engagements
                  (org_id, name, client_name, reporting_period_start, reporting_period_end, settings, created_by)
                VALUES
                  (:org_id, :name, :client_name, :start, :end, CAST(:settings AS jsonb), :created_by)
                RETURNING {_COLUMNS}
                """
            ),
            {
                "org_id": org_id,
                "name": name,
                "client_name": client_name,
                "start": reporting_period_start,
                "end": reporting_period_end,
                "settings": _stored(settings),
                "created_by": created_by,
            },
        )
    ).mappings().one()
    return _row(row)


async def set_settings_only(db: AsyncSession, engagement_id: uuid.UUID, settings: dict[str, Any]) -> dict[str, Any]:
    """Replace the settings and leave ``updated_at`` alone: for settings that nothing the Evidence page is built from
    reads (the Requests tree's categories), so the Evidence cache stamp stays the same. The caller holds the row lock."""

    row = (
        await db.execute(
            text(f"UPDATE engagements SET settings = CAST(:settings AS jsonb) WHERE id = :id RETURNING {_COLUMNS}"),
            {"id": engagement_id, "settings": _stored(settings)},
        )
    ).mappings().one()
    return _row(row)


async def update_engagement(db: AsyncSession, engagement_id: uuid.UUID, changes: dict[str, Any]) -> dict[str, Any]:
    assignments = []
    params: dict[str, Any] = {"id": engagement_id}
    for column in UPDATABLE:
        if column not in changes:
            continue
        if column == "settings":
            assignments.append("settings = CAST(:settings AS jsonb)")
            params["settings"] = _stored(changes["settings"])
        else:
            assignments.append(f"{column} = :{column}")
            params[column] = changes[column]
    assignments.append("updated_at = now()")
    row = (
        await db.execute(
            text(f"UPDATE engagements SET {', '.join(assignments)} WHERE id = :id RETURNING {_COLUMNS}"), params
        )
    ).mappings().one()
    return _row(row)
