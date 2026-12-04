"""Data migration: the notes written inside an examination move to Notes (``engagement_comments``).

Claire wants one universal Notes. The Verification "Add notes" and "Record examination" notes were kept inside the
``examination`` workpaper item (``payload.note``: the note of a recorded examination, ``payload.notes[]``: the notes
added to a row, each ``{text, by?, at}``). The examination STATE stays; the notes become ordinary comments on the
data point, so nobody loses one.

For every ``examination`` item, each non-blank string ``note`` and each non-blank ``notes[].text`` becomes one
comment (and its version 1):

- a whole calculation line's examination (``vr:calc:<line key>``) goes to ``calc_line`` with the line key (what the
  panel's Notes button uses). Otherwise ``target_type`` ``data_point``, ``target_key`` the item's key (``dataPointId``, e.g. ``vr:<line>:<facility>``) as
  it is when it already fits the comment key charset (``A-Za-z0-9_:.-/``, 1-200, no ``..``), else
  ``dp:<sha1 hex of the key>`` (one-to-one in practice; such a thread shows only in the engagement-wide list).
- engagement and org: the engagement's (``org_id`` is the engagement's, as RLS expects).
- author: ``payload.note``: the item's creator (``created_by``, else ``updated_by``) when that user exists, else the
  user whose email is ``examinedByLogin``, else no user and the name ``examinedBy``; ``notes[]``: the person named in
  ``by``. A comment with no user and no name is by ``Unknown author``. ``created_at``: ``note`` the item's
  ``updated_at``; ``notes[]`` the entry's own ``at`` when it is a valid time, else ``updated_at``.
- body: ``[Moved from the examination note]`` on its own line, a blank line, then the text. A text that would
  push the body past 5000 characters is cut and ends with ``…(truncated)``; the full text stays in the item.
- the comment id is derived from the item and the note's content (uuid5 of item, text, time and name), so a second
  run inserts nothing and a note added later is picked up by ``move_notes`` (it can be run again by a later migration); one audit event
  ``examination_note_moved`` per comment inserted (ids and target only, never the text).

The workpaper items are not touched. The downgrade finds the comments this migration made from its own audit events
and deletes those (and their versions) that nobody has edited or deleted since; a comment a person changed stays.

Revision ID: 0054_exam_notes_to_comments
Revises: 0050_request_reopened_notif
Create Date: 2026-12-02
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0054_exam_notes_to_comments"
down_revision: str | None = "0050_request_reopened_notif"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAMESPACE = uuid.UUID("5e3c1a52-6c6f-4d7e-9a53-0e1b7d54a0b1")
EVENT = "examination_note_moved"
PREFIX = "[Moved from the examination note]"
SUFFIX = "…(truncated)"
MAX_BODY = 5000
MAX_NAME = 200
UNKNOWN = "Unknown author"
CALC_PREFIX = "vr:calc:"
KEY_OK = re.compile(r"[A-Za-z0-9_:.\-/]{1,200}")


def comment_id(item_id: uuid.UUID, slot: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{item_id}:{slot}")


def valid_key(key: str) -> bool:
    return bool(KEY_OK.fullmatch(key)) and ".." not in key


def target_of(item_key: str) -> tuple[str, str]:
    """(target_type, target_key). A calculation line's own examination is keyed ``vr:calc:<line key>`` (the panel
    builds it as ``examinationKey("calc", line.key)``); its Notes button is a ``calc_line`` note on that same
    ``line.key``, so the note goes there. A facility's examination (``vr:<line>:<facility>``) is a ``data_point``."""

    if item_key.startswith(CALC_PREFIX) and valid_key(item_key[len(CALC_PREFIX):]):
        return "calc_line", item_key[len(CALC_PREFIX):]
    return "data_point", target_key(item_key)


def target_key(item_key: str) -> str:
    if valid_key(item_key):
        return item_key
    return "dp:" + hashlib.sha1(item_key.encode("utf-8", "surrogatepass"), usedforsecurity=False).hexdigest()


def body_of(text: str) -> str:
    head = f"{PREFIX}\n\n"
    if len(head) + len(text) <= MAX_BODY:
        return head + text
    return head + text[: MAX_BODY - len(head) - len(SUFFIX)].rstrip() + SUFFIX


def parse_time(value: Any) -> datetime | None:
    """A valid time as UTC, or None (years 1 to 9998 only, so no offset can push it out of the range Postgres and
    asyncpg take)."""

    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        at = (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, OverflowError):
        return None
    return at if 1 <= at.year <= 9998 else None


def clean(value: Any) -> str | None:
    """A non-blank string with no NUL, trimmed; else None."""

    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text and "\x00" not in text else None


def _digest(*parts: Any) -> str:
    raw = "\x1f".join("" if p is None else str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8", "surrogatepass"), usedforsecurity=False).hexdigest()


def slots(payload: Any) -> list[tuple[str, str, dict[str, Any]]]:
    """(slot, text, extra) for each non-blank note in an examination payload. The slot comes from the note's content,
    not its position, so a re-run never skips or doubles a note; the nth identical entry gets ``#n``."""

    if not isinstance(payload, dict):
        return []
    found: list[tuple[str, str, dict[str, Any]]] = []
    seen: dict[str, int] = {}

    def add(base: str, text: str, extra: dict[str, Any]) -> None:
        seen[base] = seen.get(base, 0) + 1
        found.append((base if seen[base] == 1 else f"{base}#{seen[base]}", text, extra))

    text = clean(payload.get("note"))
    if text:
        add(f"note:{_digest(text)}", text, {"by": payload.get("examinedBy"), "login": payload.get("examinedByLogin")})
    notes = payload.get("notes")
    if isinstance(notes, list):
        for entry in notes:
            if isinstance(entry, dict) and (text := clean(entry.get("text"))):
                add(f"notes:{_digest(text, entry.get('at'), entry.get('by'))}", text,
                    {"by": entry.get("by"), "at": entry.get("at"), "entry": True})
    return found


def _provider(on: bool) -> None:
    # FORCE ROW LEVEL SECURITY applies to the owner too: without the provider flag no row would be seen or written.
    op.execute(f"SELECT set_config('app.is_provider', '{'true' if on else ''}', true)")


def _items(conn: Any) -> list[Any]:
    return list(conn.execute(sa.text(
        "SELECT w.id, w.item_key, w.payload, w.created_by, w.updated_by, w.updated_at, w.engagement_id, "
        "e.org_id FROM workpaper_items w JOIN engagements e ON e.id = w.engagement_id "
        "WHERE w.kind = 'examination' ORDER BY w.engagement_id, w.item_key, w.id"
    )).mappings())


_USER = "SELECT id, email, full_name, first_name, last_name FROM users WHERE org_id = :org AND deleted_at IS NULL AND "


def _user(conn: Any, org_id: Any, user_id: Any = None, email: str | None = None) -> tuple[Any, str] | None:
    if user_id is not None:
        row = conn.execute(sa.text(_USER + "id = :id"), {"id": user_id, "org": org_id}).mappings().first()
    elif email:
        row = conn.execute(sa.text(_USER + "lower(email) = lower(:email) ORDER BY created_at LIMIT 1"),
                           {"email": email, "org": org_id}).mappings().first()
    else:
        row = None
    if row is None:
        return None
    name = (row["full_name"] or "").strip() or " ".join(
        p.strip() for p in (row["first_name"], row["last_name"]) if p and p.strip()) or row["email"]
    return row["id"], name[:MAX_NAME]


def move_notes(conn: Any) -> int:
    """Move every examination note not yet moved to a comment; returns how many were. Safe to call again (a later
    migration can, to catch notes typed since): a note already moved is found by its derived id and skipped. The
    caller sets the provider flag."""

    moved = 0
    for item in _items(conn):
        for slot, text, extra in slots(item["payload"]):
            author_id: Any = None
            name: str | None = None
            created_at = item["updated_at"]
            if extra.get("entry"):
                name = clean(extra.get("by"))
                created_at = parse_time(extra.get("at")) or created_at
            else:
                found = (_user(conn, item["org_id"], item["created_by"]) if item["created_by"] else None) \
                    or (_user(conn, item["org_id"], item["updated_by"]) if item["updated_by"] else None) \
                    or _user(conn, item["org_id"], email=clean(extra.get("login")))
                if found:
                    author_id, name = found
                else:
                    name = clean(extra.get("by"))
            cid = comment_id(item["id"], slot)
            kind, key = target_of(item["item_key"])
            body = body_of(text)
            inserted = conn.execute(sa.text(
                "INSERT INTO engagement_comments (id, org_id, engagement_id, target_type, target_key, body, "
                "author_user_id, author_name, created_at) VALUES (:id, :org, :eid, :kind, :key, :body, "
                ":uid, :name, :at) ON CONFLICT (id) DO NOTHING RETURNING id"),
                {"id": cid, "org": item["org_id"], "eid": item["engagement_id"], "kind": kind, "key": key, "body": body,
                 "uid": author_id, "name": (name or UNKNOWN)[:MAX_NAME], "at": created_at}).first()
            if inserted is None:
                continue  # already moved
            moved += 1
            conn.execute(sa.text(
                "INSERT INTO engagement_comment_versions (org_id, comment_id, version, body, created_at, created_by) "
                "VALUES (:org, :id, 1, :body, :at, :uid)"),
                {"org": item["org_id"], "id": cid, "body": body, "at": created_at, "uid": author_id})
            conn.execute(sa.text(
                "INSERT INTO audit_logs (org_id, actor_user_id, actor_role, event_type, target_type, target_id, "
                "metadata) VALUES (:org, NULL, 'system', :event, 'engagement_comment', :id, "
                "CAST(:meta AS jsonb))"),
                {"org": item["org_id"], "event": EVENT, "id": str(cid),
                 "meta": json.dumps({"engagement_id": str(item["engagement_id"]), "comment_id": str(cid),
                                     "target_type": kind, "target_key": key,
                                     "workpaper_item_id": str(item["id"]), "source": slot.split(":")[0]})})
    return moved


def upgrade() -> None:
    _provider(True)
    move_notes(op.get_bind())
    _provider(False)


def downgrade() -> None:
    conn = op.get_bind()
    _provider(True)
    # The comments this migration made, from its own audit events; one a person edited (a version above 1) or deleted
    # since stays: a migration never deletes a human's change.
    ids = [str(r[0]) for r in conn.execute(sa.text(
        "SELECT c.id FROM engagement_comments c JOIN audit_logs a ON a.event_type = :event "
        "AND a.target_type = 'engagement_comment' AND a.target_id = c.id::text "
        "WHERE c.edited_at IS NULL AND c.deleted_at IS NULL AND NOT EXISTS "
        "(SELECT 1 FROM engagement_comment_versions v WHERE v.comment_id = c.id AND v.version > 1)"),
        {"event": EVENT})]
    if ids:
        # The versions table has no DELETE policy, so FORCE row level security would hide its rows from the owner
        # (a role without BYPASSRLS): lift it for the delete and restore it, as 0034 does.
        op.execute("ALTER TABLE engagement_comment_versions NO FORCE ROW LEVEL SECURITY")
        conn.execute(sa.text("DELETE FROM engagement_comment_versions WHERE comment_id = ANY(CAST(:ids AS uuid[]))"),
                     {"ids": ids})
        op.execute("ALTER TABLE engagement_comment_versions FORCE ROW LEVEL SECURITY")
        conn.execute(sa.text("DELETE FROM engagement_comments WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": ids})
    _provider(False)
