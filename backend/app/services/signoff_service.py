"""BE-3: reviewer sign-off on a page, a verification block or a calculation line (migration 0033).

Add-only: signing and cancelling each INSERT an event into ``engagement_signoffs``; the current state of a target
is its latest event for the role. Anyone with write access may sign or cancel (no role is assigned; the same person
may be preparer and reviewer). Nothing is locked or versioned: the workpaper carries the latest sign-offs.

Stale: a sign-off is ``stale`` when something under it changed after it was signed. It is never removed.
Computed from the existing add-only timestamps in two queries (see ``_change_times``):

* ``page:methodology_review``: the latest methodology field change (``workpaper_items`` kind ``methodology``,
  ``updated_at``; the engagement's own bookkeeping row is left out, and so is a row nobody has touched).
* ``page:verification`` and every ``verification_block``: the latest value review decision (``s1_review_decisions``
  of the engagement's documents) or calculation-line decision (``workpaper_items`` kind ``calc_line``) of the WHOLE
  engagement. Which values feed a block is not resolvable cheaply, so a block is engagement-wide (documented).
* ``calc_line:<key>``: a decision on that line, or any value review decision of the engagement (values feed lines).

Every refusal is a ``SignoffError`` with the HTTP status and a ``detail`` code. Audit events carry the target and
role, never the note.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser
from backend.app.services import engagement_service
from backend.app.services.audit_log import write_audit_event
from backend.app.services.engagement_setup import team_initials_for
from backend.app.services.methodology_review import META_KEY
from backend.app.services.request_service import actor_of

TARGET_TYPES = ("page", "verification_block", "calc_line")
PAGE_KEYS = ("methodology_review", "verification")
DEFAULT_ROLE = "reviewer"
ACTIONS = ("sign", "cancel")
MAX_NOTE = 500
MAX_RAW_NOTE = 8 * 1024
TARGET_KEY = re.compile(r"[A-Za-z0-9_:.\-]{1,200}")
MAX_HISTORY = 5000
_COLUMNS = "id, target_type, target_key, action, role, seq_no, user_id, name, initials, note, at"


class SignoffError(Exception):
    def __init__(self, status: int, code: str, extra: Mapping[str, Any] | None = None) -> None:
        super().__init__(code)
        self.status, self.code, self.extra = status, code, dict(extra or {})


def _encodable(value: str) -> bool:
    """False for text with a lone surrogate: it passes the JSON parser but cannot be stored."""

    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def check_target_type(value: Any) -> str:
    if not isinstance(value, str) or value not in TARGET_TYPES:
        raise SignoffError(422, "invalid_target_type")
    return value


def check_key_shape(value: Any) -> str:
    if not isinstance(value, str) or not TARGET_KEY.fullmatch(value) or not _encodable(value):
        raise SignoffError(422, "invalid_target_key")
    return value


def check_target(target_type: Any, target_key: Any) -> tuple[str, str]:
    kind = check_target_type(target_type)
    key = check_key_shape(target_key)
    if kind == "page" and key not in PAGE_KEYS:
        raise SignoffError(422, "invalid_target_key")
    return kind, key


def clean_note(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or "\x00" in value or len(value) > MAX_RAW_NOTE or not _encodable(value):
        raise SignoffError(422, "invalid_note")
    note = value.strip()
    if len(note) > MAX_NOTE:
        raise SignoffError(422, "invalid_note")
    return note or None


def check_action(value: Any) -> str:
    if not isinstance(value, str) or value not in ACTIONS:
        raise SignoffError(422, "invalid_action")
    return value


def signer_of(engagement: Mapping[str, Any], user: CurrentUser) -> tuple[str, str]:
    """(name, initials) of the signer: the team entry by email, else by name, else derived. Initials can be ""
    (a name with no letter): the row keeps "" and the UI shows the name."""

    name = actor_of(user).name
    settings = engagement.get("settings")
    initials = team_initials_for(settings if isinstance(settings, dict) else None, email=user.email,
                                 name=(user.full_name or "").strip() or name)
    return name, initials


# --- reads ---------------------------------------------------------------------------

def _event(row: Any) -> dict[str, Any]:
    return {"id": row["id"], "target_type": row["target_type"], "target_key": row["target_key"],
            "action": row["action"], "role": row["role"], "user_id": row["user_id"], "name": row["name"],
            "initials": row["initials"], "note": row["note"], "at": row["at"]}


async def _change_times(db: AsyncSession, engagement_id: uuid.UUID) -> dict[str, Any]:
    """The latest change times: methodology fields, value review decisions and calc-line decisions overall (one
    query), and per calc line (a second)."""

    row = (await db.execute(
        text(
            """
            SELECT
              (SELECT max(updated_at) FROM workpaper_items
                WHERE engagement_id = :eid AND kind = 'methodology' AND item_key <> :meta
                  AND (jsonb_typeof(payload->'decision') = 'object'
                       OR jsonb_array_length(CASE WHEN jsonb_typeof(payload->'history') = 'array'
                                                  THEN payload->'history' ELSE '[]'::jsonb END) > 0
                       OR jsonb_array_length(CASE WHEN jsonb_typeof(payload->'value_history') = 'array'
                                                  THEN payload->'value_history' ELSE '[]'::jsonb END) > 0
                       OR payload->>'user_added' = 'true' OR payload->>'removed' = 'true')
              ) AS methodology,
              (SELECT max(created_at) FROM s1_review_decisions
                WHERE document_id IN (SELECT document_id FROM s1_documents
                                       WHERE engagement_id = CAST(:eid AS text))
              ) AS values_at,
              (SELECT max(created_at) FROM workpaper_items WHERE engagement_id = :eid AND kind = 'calc_line'
              ) AS lines_at
            """
        ),
        {"eid": engagement_id, "meta": META_KEY},
    )).mappings().one()
    per_line = (await db.execute(
        text("SELECT payload->>'line_key' AS line_key, max(created_at) AS at FROM workpaper_items "
             "WHERE engagement_id = :eid AND kind = 'calc_line' GROUP BY 1"),
        {"eid": engagement_id},
    )).mappings().all()
    return {"methodology": row["methodology"], "values": row["values_at"], "lines": row["lines_at"],
            "per_line": {r["line_key"]: r["at"] for r in per_line}}


def _latest(*times: datetime | None) -> datetime | None:
    present = [t for t in times if t is not None]
    return max(present) if present else None


def _stale(changes: Mapping[str, Any], target_type: str, target_key: str, signed_at: datetime
           ) -> tuple[bool, str | None]:
    if target_type == "page" and target_key == "methodology_review":
        changed, reason = changes["methodology"], "methodology_changed"
    elif target_type == "calc_line":
        changed = _latest(changes["per_line"].get(target_key), changes["values"])
        reason = "line_or_values_changed"
    else:  # the verification page and every block: engagement-wide
        changed, reason = _latest(changes["values"], changes["lines"]), "values_changed"
    if changed is not None and changed > signed_at:
        return True, reason
    return False, None


def _state(event: Mapping[str, Any], changes: Mapping[str, Any]) -> dict[str, Any]:
    signed = event["action"] == "signed"
    stale, reason = _stale(changes, event["target_type"], event["target_key"], event["at"]) if signed \
        else (False, None)
    return {
        "target_type": event["target_type"], "target_key": event["target_key"], "role": event["role"],
        "signed": signed,
        "by": {"name": event["name"], "initials": event["initials"], "user_id": event["user_id"]}
        if signed else None,
        "at": event["at"],
        "stale": stale, "stale_reason": reason,
    }


async def _latest_events(db: AsyncSession, engagement_id: uuid.UUID, *, target_type: str | None = None,
                         target_key: str | None = None) -> list[dict[str, Any]]:
    where = "engagement_id = :eid"
    params: dict[str, Any] = {"eid": engagement_id}
    if target_type is not None and target_key is not None:
        where += " AND target_type = :tt AND target_key = :tk"
        params |= {"tt": target_type, "tk": target_key}
    rows = (await db.execute(
        text(f"SELECT DISTINCT ON (target_type, target_key, role) {_COLUMNS} FROM engagement_signoffs "
             f"WHERE {where} ORDER BY target_type, target_key, role, seq_no DESC"), params)).mappings().all()
    return [_event(r) for r in rows]


async def current_states(db: AsyncSession, engagement: Mapping[str, Any]) -> list[dict[str, Any]]:
    events = await _latest_events(db, engagement["id"])
    if not events:
        return []
    changes = await _change_times(db, engagement["id"])
    return [_state(e, changes) for e in events]


async def history(db: AsyncSession, engagement: Mapping[str, Any], *, target_type: str | None,
                  target_key: str | None) -> list[dict[str, Any]]:
    where = "engagement_id = :eid"
    params: dict[str, Any] = {"eid": engagement["id"]}
    if target_type is not None:
        where += " AND target_type = :tt"
        params["tt"] = check_target_type(target_type)
    if target_key is not None:
        where += " AND target_key = :tk"
        params["tk"] = check_key_shape(target_key)
    rows = (await db.execute(
        text(f"SELECT {_COLUMNS} FROM engagement_signoffs WHERE {where} "
             f"ORDER BY at, target_type, target_key, seq_no LIMIT {MAX_HISTORY}"), params)).mappings().all()
    return [_event(r) for r in rows]


# --- writes --------------------------------------------------------------------------

async def _check_line(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, line_key: str) -> None:
    from backend.app.api import recalculation as recalculation_api  # lazy: the api package imports services

    result = await recalculation_api.traced_recalculation(db, dict(engagement), user, with_line_decisions=False)
    keys = {str(ln["key"]) for ln in result.get("calculation_lines", []) if ln.get("key") is not None}
    if line_key not in keys:
        raise SignoffError(404, "line_not_found")


async def apply(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, *, target_type: Any,
                target_key: Any, action: Any, note: Any, meta: Mapping[str, Any]) -> dict[str, Any]:
    """Sign or cancel; returns the target's new state. The engagement row lock makes the writers of one
    engagement take turns, so two clicks at once give one event and one 409; the UNIQUE (..., seq_no) index
    backs it up."""

    kind, key = check_target(target_type, target_key)
    verb = check_action(action)
    text_note = clean_note(note)
    if kind == "calc_line":
        await _check_line(db, engagement, user, key)
    name, initials = signer_of(engagement, user)

    if await engagement_service.lock_engagement(db, str(engagement["id"])) is None:  # pragma: no cover
        raise SignoffError(404, "engagement_not_found")
    latest = await _latest_events(db, engagement["id"], target_type=kind, target_key=key)
    current = next((e for e in latest if e["role"] == DEFAULT_ROLE), None)
    signed = current is not None and current["action"] == "signed"
    if verb == "sign" and signed:
        assert current is not None
        raise SignoffError(409, "already_signed",
                           {"current": _state(current, await _change_times(db, engagement["id"]))})
    if verb == "cancel" and not signed:
        raise SignoffError(409, "not_signed")

    seq_no = (await db.execute(
        text("SELECT coalesce(max(seq_no), 0) + 1 FROM engagement_signoffs WHERE engagement_id = :eid "
             "AND target_type = :tt AND target_key = :tk AND role = :role"),
        {"eid": engagement["id"], "tt": kind, "tk": key, "role": DEFAULT_ROLE})).scalar_one()
    try:
        async with db.begin_nested():
            row = (await db.execute(
                text("INSERT INTO engagement_signoffs (org_id, engagement_id, target_type, target_key, action, "
                     "role, seq_no, user_id, name, initials, note, at) VALUES (:org, :eid, :tt, :tk, :action, "
                     ":role, :seq, :uid, :name, :initials, :note, clock_timestamp()) "
                     f"RETURNING {_COLUMNS}"),
                {"org": engagement["org_id"], "eid": engagement["id"], "tt": kind, "tk": key,
                 "action": "signed" if verb == "sign" else "cancelled", "role": DEFAULT_ROLE, "seq": seq_no,
                 "uid": user.id, "name": name, "initials": initials, "note": text_note})).mappings().one()
    except IntegrityError:  # another writer got the same seq_no first (the lock should prevent it)
        raise SignoffError(409, "already_signed" if verb == "sign" else "not_signed") from None
    event = _event(row)
    await write_audit_event(
        db, "signoff_signed" if verb == "sign" else "signoff_cancelled",
        org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
        target_type="engagement_signoff", target_id=str(event["id"]),
        request_id=meta.get("request_id"), ip_address=meta.get("ip_address"), user_agent=meta.get("user_agent"),
        metadata={"engagement_id": str(engagement["id"]), "target_type": kind, "target_key": key,
                  "role": DEFAULT_ROLE})
    return _state(event, await _change_times(db, engagement["id"]))
