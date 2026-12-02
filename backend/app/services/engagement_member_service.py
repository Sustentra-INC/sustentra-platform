"""BE-9 - who may see which engagement (``engagement_members``, migration 0032).

org_admin and provider_admin need no row. An org_member sees an engagement only with a live row
(``removed_at IS NULL``). Removing sets ``removed_at``; adding again inserts a new row. Every query
runs in the caller's RLS context, so another org's rows are never visible.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_NAME = "NULLIF(TRIM(COALESCE(u.first_name, '') || ' ' || COALESCE(u.last_name, '')), '')"
_MEMBER_SELECT = f"""
    SELECT m.user_id, COALESCE({_NAME}, u.email) AS name, u.email, u.role, u.status AS user_status,
           m.access, m.added_by, m.added_at
      FROM engagement_members m
      JOIN users u ON u.id = m.user_id
     WHERE m.removed_at IS NULL AND m.access = 'member' AND u.status <> 'deleted'
"""


def as_uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError):
        return None


async def _live_ids(db: AsyncSession, user_id: uuid.UUID, engagement_ids: list[str], access: str) -> set[str]:
    keys = [k for k in (as_uuid(e) for e in engagement_ids) if k is not None]
    if not keys:
        return set()
    rows = await db.execute(
        text("SELECT engagement_id FROM engagement_members "
             "WHERE user_id = :uid AND removed_at IS NULL AND access = :access AND engagement_id = ANY(:ids)"),
        {"uid": user_id, "ids": keys, "access": access})
    return {str(r[0]) for r in rows}


async def member_engagement_ids(db: AsyncSession, user_id: uuid.UUID, engagement_ids: list[str]) -> set[str]:
    """Of these engagements, the ones the user holds a live team membership (``access = 'member'``) on: one
    indexed read."""

    return await _live_ids(db, user_id, engagement_ids, "member")


async def client_engagement_ids(db: AsyncSession, user_id: uuid.UUID, engagement_ids: list[str]) -> set[str]:
    """BE-8: of these engagements, the ones a client user holds a live client membership (``access = 'client'``)
    on. Revoking removes the row, so this is the moment access ends: it is read on every portal request."""

    return await _live_ids(db, user_id, engagement_ids, "client")


async def is_member(db: AsyncSession, user_id: uuid.UUID, engagement_id: str) -> bool:
    return bool(await member_engagement_ids(db, user_id, [engagement_id]))


async def list_members(db: AsyncSession, engagement_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = await db.execute(text(_MEMBER_SELECT + " AND m.engagement_id = :eid ORDER BY m.added_at, m.user_id"),
                            {"eid": engagement_id})
    return [dict(r) for r in rows.mappings()]


async def get_member(db: AsyncSession, engagement_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, Any] | None:
    row = (await db.execute(text(_MEMBER_SELECT + " AND m.engagement_id = :eid AND m.user_id = :uid"),
                            {"eid": engagement_id, "uid": user_id})).mappings().first()
    return dict(row) if row else None


async def addable_user(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """An active or invited user of this org (RLS hides other orgs' users; org_id is checked as well)."""

    return (await db.execute(
        text("SELECT 1 FROM users WHERE id = :id AND org_id = :org AND status IN ('active', 'invited') "
             "AND role IN ('org_admin', 'org_member')"),
        {"id": user_id, "org": org_id})).first() is not None


async def add_member(db: AsyncSession, *, org_id: uuid.UUID, engagement_id: uuid.UUID, user_id: uuid.UUID,
                     added_by: uuid.UUID | None, access: str = "member", contact_id: str | None = None) -> bool:
    """Insert a live row. False when the user already has one (a double submit is not an error)."""

    row = (await db.execute(
        text("INSERT INTO engagement_members (org_id, engagement_id, user_id, access, added_by, contact_id) "
             "VALUES (:org, :eid, :uid, :access, :by, :contact) "
             "ON CONFLICT (engagement_id, user_id) WHERE removed_at IS NULL DO NOTHING RETURNING id"),
        {"org": org_id, "eid": engagement_id, "uid": user_id, "access": access, "by": added_by,
         "contact": contact_id})).first()
    return row is not None


async def live_member_count(db: AsyncSession, engagement_id: uuid.UUID) -> int:
    """Live members who can still use the engagement: active or invited people (a suspended or erased
    person's row does not keep an engagement reachable)."""

    return int((await db.execute(
        text("SELECT count(*) FROM engagement_members m JOIN users u ON u.id = m.user_id "
             "WHERE m.engagement_id = :eid AND m.removed_at IS NULL AND m.access = 'member' "
             "AND u.status IN ('active', 'invited')"),
        {"eid": engagement_id})).scalar_one())


async def org_has_active_admin(db: AsyncSession, org_id: uuid.UUID) -> bool:
    return (await db.execute(
        text("SELECT 1 FROM users WHERE org_id = :org AND role = 'org_admin' AND status = 'active' LIMIT 1"),
        {"org": org_id})).first() is not None


async def remove_member(db: AsyncSession, *, engagement_id: uuid.UUID, user_id: uuid.UUID,
                        removed_by: uuid.UUID) -> bool:
    row = (await db.execute(
        text("UPDATE engagement_members SET removed_at = now(), removed_by = :by "
             "WHERE engagement_id = :eid AND user_id = :uid AND access = 'member' AND removed_at IS NULL RETURNING id"),
        {"eid": engagement_id, "uid": user_id, "by": removed_by})).first()
    return row is not None
