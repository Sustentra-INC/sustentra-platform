"""COMP-002 - reading an org's audit log (org admin for their org, provider admin for any).

- Newest first: ORDER BY created_at DESC, id DESC. The (created_at, id) pair is the
  keyset, so pages never skip or repeat a row, even when many events share one
  timestamp (one transaction writes several with the same now()).
- The cursor is opaque to clients: urlsafe base64 of "<created_at iso>|<id>|<scope>",
  where scope fingerprints the org + filters. A cursor that does not decode -> 400
  "Invalid cursor"; one used with another org or other filters -> 400 (filters must be
  sent again, unchanged, with each page).
- to_date = 9999-12-31 means no upper bound.
- Filters: event_type (exact), user_id (events BY or ABOUT that user), from_date /
  to_date (dates, UTC, both inclusive).
- Scope: WHERE org_id = :org plus RLS (tenant scope for an org admin). Events with
  no org (provider-only actions, failed logins for unknown accounts) never appear.
- Display names: the actor / target user's name (or email) when the caller can see
  that user. Under tenant RLS an org admin cannot see provider admins, so their
  actions show as "Sustentra"; erased users (COMP-001) show as "Deleted User".
  IP addresses and user agents are not returned.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

MAX_LIMIT = 100
DEFAULT_LIMIT = 50

_ORG_NOT_FOUND = HTTPException(status_code=404, detail="Organization not found")
_BAD_CURSOR = HTTPException(status_code=400, detail="Invalid cursor")
# A cursor only continues the query it came from (idea from jackguo2005's COMP-002 branch).
_CURSOR_SCOPE = HTTPException(status_code=400, detail="Cursor does not match the requested organization or filters")


def _scope(org_id: uuid.UUID, filters: dict[str, Any]) -> str:
    """Short fingerprint of the org + filters a cursor belongs to."""
    canonical = json.dumps({"org": str(org_id), **{k: str(v) if v is not None else None for k, v in filters.items()}},
                           sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def encode_cursor(created_at: datetime, row_id: uuid.UUID, scope: str) -> str:
    raw = f"{created_at.isoformat()}|{row_id}|{scope}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str, scope: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        stamp, row_id, cursor_scope = raw.split("|", 2)
        created_at = datetime.fromisoformat(stamp)
        if created_at.tzinfo is None:
            raise ValueError("naive timestamp")
        parsed = created_at, uuid.UUID(row_id)
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise _BAD_CURSOR from None
    if cursor_scope != scope:
        raise _CURSOR_SCOPE
    return parsed


# Events written before the price left the audit trail may carry these; no customer sees what the AI cost or ran on.
_NEVER_SHOWN = ("cost_usd", "cost_microusd", "model")


def _metadata(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return {k: v for k, v in value.items() if k not in _NEVER_SHOWN} if isinstance(value, dict) else {}


def _display(name: str | None, email: str | None, role: str | None, user_id: Any) -> str | None:
    if name:
        return name
    if email:
        return email
    if role == "provider_admin":
        return "Sustentra"
    return None if user_id is None else "Unknown user"


def _system_actor(user_id: Any, metadata: Any) -> str | None:
    """An event no signed-in person caused (an automatic read) names its actor in its metadata."""

    actor = _metadata(metadata).get("actor") if user_id is None else None
    return actor if isinstance(actor, str) and actor else None


async def list_events(db: AsyncSession, org_id: str, *, event_type: str | None, user_id: uuid.UUID | None,
                      from_date: date | None, to_date: date | None, cursor: str | None,
                      limit: int) -> tuple[list[dict[str, Any]], str | None]:
    try:
        oid = uuid.UUID(str(org_id))
    except ValueError:
        raise _ORG_NOT_FOUND from None
    if (await db.execute(text("SELECT 1 FROM organizations WHERE id = :id"), {"id": oid})).first() is None:
        raise _ORG_NOT_FOUND

    where = ["a.org_id = :org_id", "a.event_type <> 'document_values_edited'"]  # PRO-199: activity_log.VALUES_EDITED
    params: dict[str, Any] = {"org_id": oid, "limit": limit + 1}
    if event_type:
        where.append("a.event_type = :event_type")
        params["event_type"] = event_type
    if user_id is not None:
        where.append("(a.actor_user_id = :user_id OR (a.target_type = 'user' AND a.target_id = :user_id_text))")
        params["user_id"] = user_id
        params["user_id_text"] = str(user_id)
    if from_date is not None:
        where.append("a.created_at >= :from_ts")
        params["from_ts"] = datetime.combine(from_date, time.min, tzinfo=UTC)
    if to_date is not None and to_date < date.max:  # date.max: no upper bound (and no overflow)
        where.append("a.created_at < :to_ts")
        params["to_ts"] = datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=UTC)
    scope = _scope(oid, {"event_type": event_type, "user_id": user_id, "from_date": from_date, "to_date": to_date})
    if cursor:
        params["c_at"], params["c_id"] = decode_cursor(cursor, scope)
        where.append("(a.created_at, a.id) < (:c_at, :c_id)")

    rows = (await db.execute(
        text(f"""
            SELECT a.id, a.event_type, a.created_at, a.actor_user_id, a.actor_role, a.target_type, a.target_id,
                   a.metadata,
                   NULLIF(trim(COALESCE(au.full_name, concat_ws(' ', au.first_name, au.last_name))), '') AS actor_name,
                   au.email AS actor_email,
                   NULLIF(trim(COALESCE(tu.full_name, concat_ws(' ', tu.first_name, tu.last_name))), '') AS target_name,
                   tu.email AS target_email, tu.role AS target_role
              FROM audit_logs a
              LEFT JOIN users au ON au.id = a.actor_user_id
              LEFT JOIN users tu ON a.target_type = 'user' AND tu.id::text = a.target_id
             WHERE {" AND ".join(where)}
             ORDER BY a.created_at DESC, a.id DESC
             LIMIT :limit
        """),
        params,
    )).mappings().all()

    more = len(rows) > limit
    rows = rows[:limit]
    items = [{
        "id": r["id"],
        "event_type": r["event_type"],
        "created_at": r["created_at"],
        "actor_user_id": r["actor_user_id"],
        "actor_role": r["actor_role"],
        "actor": (_display(r["actor_name"], r["actor_email"], r["actor_role"], r["actor_user_id"])
                  or _system_actor(r["actor_user_id"], r["metadata"])),
        "target_type": r["target_type"],
        "target_id": r["target_id"],
        "target": (_display(r["target_name"], r["target_email"], r["target_role"], r["target_id"])
                   if r["target_type"] == "user" else None),
        "metadata": _metadata(r["metadata"]),
    } for r in rows]
    next_cursor = encode_cursor(rows[-1]["created_at"], rows[-1]["id"], scope) if more and rows else None
    return items, next_cursor
