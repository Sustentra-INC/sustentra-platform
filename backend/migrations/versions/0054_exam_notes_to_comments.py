"""Data migration: the notes written inside an examination move to Notes (``engagement_comments``).

Claire wants one universal Notes. The Verification "Add notes" and "Record examination" notes were kept inside the
``examination`` workpaper item (``payload.note``: the note of a recorded examination, ``payload.notes[]``: the notes
added to a row, each ``{text, by?, at}``). The examination STATE stays; the notes become ordinary comments on the
data point, so nobody loses one.

For every ``examination`` item, each non-blank string ``note`` and each non-blank ``notes[].text`` becomes one
comment (and its version 1):

- ``target_type`` ``data_point``; ``target_key`` the item's key (``dataPointId``, e.g. ``vr:<line>:<facility>``) as
  it is when it fits the comment key charset (``A-Za-z0-9_:.-/``, 1-200, no ``..``), else escaped one-to-one
  (``-`` plus two hex digits per UTF-8 byte), else (over 200) ``dp:<sha1 hex of the key>``.
- engagement and org: the engagement's (``org_id`` is the engagement's, as RLS expects).
- author: ``payload.note``: the item's creator (``created_by``, else ``updated_by``) when that user exists, else the
  user whose email is ``examinedByLogin``, else no user and the name ``examinedBy``; ``notes[]``: the person named in
  ``by``. A comment with no user and no name is by ``Unknown author``. ``created_at``: ``note`` the item's
  ``updated_at``; ``notes[]`` the entry's own ``at`` when it is a valid time, else ``updated_at``.
- body: ``[Moved from the examination note]`` on its own line, a blank line, then the text. A text that would
  push the body past 5000 characters is cut and ends with ``…(truncated)``; the full text stays in the item.
- the comment id is derived from the item (uuid5), so a second run inserts nothing; one audit event
  ``examination_note_moved`` per comment inserted (ids and target only, never the text).

The workpaper items are not touched. The downgrade deletes only the comments (and their versions) this migration
created, found by the same derived ids.

Revision ID: 0054_exam_notes_to_comments
Revises: 0049_quality_resolution_kind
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
down_revision: str | None = "0049_quality_resolution_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAMESPACE = uuid.UUID("5e3c1a52-6c6f-4d7e-9a53-0e1b7d54a0b1")
EVENT = "examination_note_moved"
PREFIX = "[Moved from the examination note]"
SUFFIX = "…(truncated)"
MAX_BODY = 5000
MAX_NAME = 200
UNKNOWN = "Unknown author"
KEY_OK = re.compile(r"[A-Za-z0-9_:.\-/]{1,200}")
KEY_SAFE = re.compile(r"[A-Za-z0-9_:./]")


def comment_id(item_id: uuid.UUID, slot: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{item_id}:{slot}")


def target_key(item_key: str) -> str:
    if KEY_OK.fullmatch(item_key) and ".." not in item_key:
        return item_key
    out: list[str] = []
    for ch in item_key:
        if KEY_SAFE.fullmatch(ch) and not (ch == "." and out and out[-1] == "."):
            out.append(ch)
        else:
            out.extend(f"-{b:02x}" for b in ch.encode("utf-8", "surrogatepass"))
    key = "".join(out)
    if len(key) > 200:
        return "dp:" + hashlib.sha1(item_key.encode("utf-8", "surrogatepass"), usedforsecurity=False).hexdigest()
    return key


def body_of(text: str) -> str:
    head = f"{PREFIX}\n\n"
    if len(head) + len(text) <= MAX_BODY:
        return head + text
    return head + text[: MAX_BODY - len(head) - len(SUFFIX)].rstrip() + SUFFIX


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def clean(value: Any) -> str | None:
    """A non-blank string with no NUL, trimmed; else None."""

    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text and "\x00" not in text else None


def slots(payload: Any) -> list[tuple[str, str, dict[str, Any]]]:
    """(slot, text, extra) for each non-blank note in an examination payload."""

    if not isinstance(payload, dict):
        return []
    found: list[tuple[str, str, dict[str, Any]]] = []
    text = clean(payload.get("note"))
    if text:
        found.append(("note", text, {"by": payload.get("examinedBy"), "login": payload.get("examinedByLogin")}))
    notes = payload.get("notes")
    if isinstance(notes, list):
        for i, entry in enumerate(notes):
            if isinstance(entry, dict) and (text := clean(entry.get("text"))):
                found.append((f"notes:{i}", text, {"by": entry.get("by"), "at": entry.get("at"), "entry": True}))
    return found


def _provider(on: bool) -> None:
    # FORCE ROW LEVEL SECURITY applies to the owner too: without the provider flag no row would be seen or written.
    op.execute(f"SELECT set_config('app.is_provider', '{'true' if on else ''}', true)")


def _items() -> list[Any]:
    return list(op.get_bind().execute(sa.text(
        "SELECT w.id, w.item_key, w.payload, w.created_by, w.updated_by, w.updated_at, w.engagement_id, "
        "e.org_id FROM workpaper_items w JOIN engagements e ON e.id = w.engagement_id "
        "WHERE w.kind = 'examination' ORDER BY w.engagement_id, w.item_key, w.id"
    )).mappings())


def _user(conn: Any, org_id: Any, user_id: Any = None, email: str | None = None) -> tuple[Any, str] | None:
    if user_id is not None:
        row = conn.execute(sa.text(
            "SELECT id, email, full_name, first_name, last_name FROM users WHERE id = :id AND org_id = :org"),
            {"id": user_id, "org": org_id}).mappings().first()
    elif email:
        row = conn.execute(sa.text(
            "SELECT id, email, full_name, first_name, last_name FROM users WHERE org_id = :org "
            "AND lower(email) = lower(:email) LIMIT 1"), {"org": org_id, "email": email}).mappings().first()
    else:
        row = None
    if row is None:
        return None
    name = (row["full_name"] or "").strip() or " ".join(
        p.strip() for p in (row["first_name"], row["last_name"]) if p and p.strip()) or row["email"]
    return row["id"], name[:MAX_NAME]


def upgrade() -> None:
    conn = op.get_bind()
    _provider(True)
    for item in _items():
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
            key = target_key(item["item_key"])
            body = body_of(text)
            inserted = conn.execute(sa.text(
                "INSERT INTO engagement_comments (id, org_id, engagement_id, target_type, target_key, body, "
                "author_user_id, author_name, created_at) VALUES (:id, :org, :eid, 'data_point', :key, :body, "
                ":uid, :name, :at) ON CONFLICT (id) DO NOTHING RETURNING id"),
                {"id": cid, "org": item["org_id"], "eid": item["engagement_id"], "key": key, "body": body,
                 "uid": author_id, "name": (name or UNKNOWN)[:MAX_NAME], "at": created_at}).first()
            if inserted is None:
                continue  # already moved by an earlier run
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
                                     "target_type": "data_point", "target_key": key,
                                     "workpaper_item_id": str(item["id"]), "source": slot.split(":")[0]})})
    _provider(False)


def downgrade() -> None:
    conn = op.get_bind()
    _provider(True)
    ids: list[str] = []
    for item in _items():
        ids.extend(str(comment_id(item["id"], slot)) for slot, _text, _extra in slots(item["payload"]))
    if ids:
        conn.execute(sa.text("DELETE FROM engagement_comment_versions WHERE comment_id = ANY(CAST(:ids AS uuid[]))"), {"ids": ids})
        conn.execute(sa.text("DELETE FROM engagement_comments WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": ids})
    _provider(False)
