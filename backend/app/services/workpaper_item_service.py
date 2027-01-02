"""Workpaper items (migration 0012): requests, findings and examination states per
engagement, read and written in the caller's RLS context like ``engagement_service``."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

KINDS = ("ask", "finding", "examination", "document", "methodology", "calc_line", "consolidation_map", "quality_resolution",
         "findings_field")
# An item's key (a request's id, a finding's id ...): it appears in URLs.
ITEM_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._\-]{0,199}$")
MAX_PAYLOAD_BYTES = 32 * 1024

_COLUMNS = "kind, item_key, payload, created_by, created_at, updated_by, updated_at"


def _row(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    if isinstance(row.get("payload"), str):  # pragma: no cover - asyncpg returns JSONB as str without a codec
        row["payload"] = json.loads(row["payload"])
    return row


async def list_items(db: AsyncSession, engagement_id: uuid.UUID, kind: str | None = None) -> list[dict[str, Any]]:
    # An unfiltered list leaves out ``calc_line``: one row per decision ever made on a calculation line, read only
    # through ``calc_line_review``, never by the screens' generic list or the workpaper export.
    # ``quality_resolution`` (BE-15c) is written by the resolve action and read by the recalculation, the same way.
    # ``line_plan`` (PRO-97) holds what the line suggestion read and checked: never in a response.
    # ``findings_field`` (PRO-198) is the Findings and conclusions page's typed text, read only through its own route.
    where = "engagement_id = :engagement_id" + (
        " AND kind = :kind" if kind else " AND kind NOT IN ('calc_line', 'quality_resolution', 'line_plan', 'findings_field')")
    params: dict[str, Any] = {"engagement_id": engagement_id}
    if kind:
        params["kind"] = kind
    rows = await db.execute(
        text(f"SELECT {_COLUMNS} FROM workpaper_items WHERE {where} ORDER BY created_at, item_key"), params
    )
    return [_row(r) for r in rows.mappings()]


async def save_item(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    engagement_id: uuid.UUID,
    kind: str,
    item_key: str,
    payload: dict[str, Any],
    user_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Create the item, or replace its payload if it exists (latest save wins)."""

    row = (
        await db.execute(
            text(
                f"""
                INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by)
                VALUES (:org_id, :engagement_id, :kind, :item_key, CAST(:payload AS jsonb), :user_id, :user_id)
                ON CONFLICT (engagement_id, kind, item_key) DO UPDATE
                  SET payload = EXCLUDED.payload, updated_by = EXCLUDED.updated_by, updated_at = now()
                RETURNING {_COLUMNS}
                """
            ),
            {
                "org_id": org_id,
                "engagement_id": engagement_id,
                "kind": kind,
                "item_key": item_key,
                "payload": json.dumps(payload, ensure_ascii=False),
                "user_id": user_id,
            },
        )
    ).mappings().one()
    return _row(row)


# Who did it and when are the server's to say (R-1): never read from a saved payload.
SERVER_STAMPED = {
    "finding": ("registeredBy", "registeredAt", "recordedBy", "recordedAt"),
    "examination": ("examinedBy", "examinedByLogin", "examinedAt", "recordedBy", "recordedAt"),
}


EXAMINATION_STATES = ("not_examined", "examined_no_exceptions", "finding_raised")


def stamp_actors(
    kind: str,
    payload: dict[str, Any],
    stored: dict[str, Any] | None,
    *,
    name: str,
    login: str,
    now: str,
) -> tuple[dict[str, Any], bool]:
    """The payload with its actor and time fields set by the server, and whether the browser sent a different value.

    * finding: ``registeredBy``/``registeredAt`` are the person and time of the first save; each stored one is kept on
      later saves, a missing one is filled in. ``recordedBy``/``recordedAt`` are those of this save.
    * examination (decided by the state and what is stored, never by fields the browser sends):
      ``examined_no_exceptions`` keeps the stored stamp if the stored state is the same, else stamps now;
      ``finding_raised`` keeps any stored stamp and never creates one; ``not_examined`` removes it.
      ``recordedBy``/``recordedAt`` are those of this save. An unknown state raises ``ValueError``.

    A value the browser sent for any of these is dropped. Values already stored are kept, never re-derived."""

    fields = SERVER_STAMPED.get(kind)
    if fields is None:
        return payload, False
    kept = stored if isinstance(stored, dict) else {}
    sent = {k: payload[k] for k in fields if k in payload}
    out = {k: v for k, v in payload.items() if k not in fields}
    out["recordedBy"], out["recordedAt"] = name, now
    if kind == "finding":
        out["registeredBy"] = kept.get("registeredBy") or name
        out["registeredAt"] = kept.get("registeredAt") or now
    else:
        state = out.get("examinationState")
        if state not in EXAMINATION_STATES:
            raise ValueError("examinationState")
        had = bool(kept.get("examinedAt"))
        if state == "examined_no_exceptions" and not (had and kept.get("examinationState") == state):
            out["examinedBy"], out["examinedByLogin"], out["examinedAt"] = name, login, now
        elif state != "not_examined" and had:
            out["examinedAt"] = kept["examinedAt"]
            out["examinedBy"] = kept.get("examinedBy") or name
            if kept.get("examinedByLogin"):
                out["examinedByLogin"] = kept["examinedByLogin"]
    overridden = any(out.get(k) != v for k, v in sent.items() if k not in ("recordedBy", "recordedAt"))
    return out, overridden


def stamp_notes(payload: dict[str, Any], stored: dict[str, Any] | None, *, author: str, author_id: str, now: str) -> dict[str, Any]:
    """A document decision's ``notes[]`` with ``author`` and ``at`` set by the server.

    A note whose ``id`` is stored is kept exactly as stored (text, author and time: a save cannot change them); any
    other note gets the session user and the server's time. A stored note the browser leaves out is kept unless the
    person saving is that note's author (a person may remove their own note, nobody else's): matched by ``author_id``
    when the note has one, by name only for older notes that have none. Kept notes stay at their original positions."""

    notes = payload.get("notes")
    if not isinstance(notes, list):
        return payload
    old = stored.get("notes") if isinstance(stored, dict) else None
    old_notes = [n for n in old if isinstance(n, dict)] if isinstance(old, list) else []
    by_id: dict[str, list[int]] = {}
    idless: dict[tuple[Any, Any, Any], list[int]] = {}
    for i, n in enumerate(old_notes):
        if isinstance(n.get("id"), str):
            by_id.setdefault(n["id"], []).append(i)
        else:
            idless.setdefault((n.get("author"), n.get("at"), n.get("text")), []).append(i)
    out: list[Any] = []
    matched: set[int] = set()
    used_ids: set[str] = set()
    for note in notes:
        if not isinstance(note, dict):
            out.append(note)
            continue
        sent_id = note.get("id") if isinstance(note.get("id"), str) else None
        pool = by_id.get(sent_id, []) if sent_id is not None else \
            idless.get((note.get("author"), note.get("at"), note.get("text")), [])
        found = next((i for i in pool if i not in matched), None)  # each stored note matches one echoed note
        if found is not None:
            matched.add(found)
            out.append(old_notes[found])
            if sent_id is not None:
                used_ids.add(sent_id)
            continue
        new_id = sent_id if sent_id is not None and sent_id not in by_id and sent_id not in used_ids \
            else f"n-{uuid.uuid4().hex}"
        used_ids.add(new_id)
        out.append({**note, "id": new_id, "author": author, "author_id": author_id, "at": now})
    for position, note in enumerate(old_notes):
        if position in matched:
            continue
        mine = note["author_id"] == author_id if note.get("author_id") else note.get("author") == author
        if not mine:
            out.insert(min(position, len(out)), note)
    return {**payload, "notes": out}


def payload_size(payload: dict[str, Any]) -> int:
    """The payload's size as MAX_PAYLOAD_BYTES counts it: UTF-8 bytes, as it is stored."""

    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


async def get_items(
    db: AsyncSession,
    engagement_id: uuid.UUID,
    kind: str,
    keys: Sequence[str],
    *,
    for_update: bool = False,
) -> list[dict[str, Any]]:
    """The engagement's items of ``kind`` with these keys, ordered by key. ``for_update``
    locks them until the transaction ends; locking in key order means two writers that
    lock overlapping sets cannot deadlock."""

    statement = text(
        f"""
        SELECT {_COLUMNS} FROM workpaper_items
         WHERE engagement_id = :engagement_id AND kind = :kind AND item_key = ANY(:keys)
         ORDER BY item_key
         {"FOR UPDATE" if for_update else ""}
        """
    ).bindparams(bindparam("keys", type_=ARRAY(Text())))
    rows = await db.execute(statement, {"engagement_id": engagement_id, "kind": kind, "keys": list(keys)})
    return [_row(r) for r in rows.mappings()]


async def insert_item(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    engagement_id: uuid.UUID,
    kind: str,
    item_key: str,
    payload: dict[str, Any],
    user_id: uuid.UUID | None,
) -> dict[str, Any] | None:
    """Create the item. None when one with this key already exists: it is never replaced."""

    row = (
        await db.execute(
            text(
                f"""
                INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by)
                VALUES (:org_id, :engagement_id, :kind, :item_key, CAST(:payload AS jsonb), :user_id, :user_id)
                ON CONFLICT (engagement_id, kind, item_key) DO NOTHING
                RETURNING {_COLUMNS}
                """
            ),
            {
                "org_id": org_id,
                "engagement_id": engagement_id,
                "kind": kind,
                "item_key": item_key,
                "payload": json.dumps(payload, ensure_ascii=False),
                "user_id": user_id,
            },
        )
    ).mappings().one_or_none()
    return _row(row) if row is not None else None


async def update_payload(
    db: AsyncSession,
    engagement_id: uuid.UUID,
    kind: str,
    item_key: str,
    payload: dict[str, Any],
    user_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Replace an existing item's payload. The caller has locked the row and checked it."""

    row = (
        await db.execute(
            text(
                f"""
                UPDATE workpaper_items
                   SET payload = CAST(:payload AS jsonb), updated_by = :user_id, updated_at = now()
                 WHERE engagement_id = :engagement_id AND kind = :kind AND item_key = :item_key
                RETURNING {_COLUMNS}
                """
            ),
            {
                "engagement_id": engagement_id,
                "kind": kind,
                "item_key": item_key,
                "payload": json.dumps(payload, ensure_ascii=False),
                "user_id": user_id,
            },
        )
    ).mappings().one()
    return _row(row)


async def lock_request_numbers(db: AsyncSession, engagement_id: uuid.UUID) -> None:
    """Serialise request numbering for one engagement until the transaction ends.

    A transaction-scoped advisory lock: it needs no grants, is released at commit or
    rollback, and holds across API workers. Take it before any row lock (``get_items``
    with ``for_update``), so a send never holds a request another send is waiting for.
    """

    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:key AS text), 0))"),
        {"key": f"workpaper-request-number:{engagement_id}"},
    )


async def next_request_number(db: AsyncSession, engagement_id: uuid.UUID) -> int:
    """One more than the highest request number on the engagement's requests, so numbering
    continues after requests numbered in the browser before MVP-86. Call it while holding
    ``lock_request_numbers``. Numbers outside 1 to 999,999,999 (only a hand-edited row
    could hold one) are ignored, so they cannot stop every later send."""

    # CASE, not a WHERE filter, guards the cast: Postgres may evaluate WHERE terms in any order.
    value = (
        await db.execute(
            text(
                """
                SELECT COALESCE(MAX(n), 0)::bigint + 1
                  FROM (SELECT CASE WHEN jsonb_typeof(payload->'requestNumber') = 'number'
                                    THEN floor((payload->>'requestNumber')::numeric) END AS n
                          FROM workpaper_items
                         WHERE engagement_id = :engagement_id AND kind = 'ask') AS numbers
                 WHERE n BETWEEN 1 AND 999999999
                """
            ),
            {"engagement_id": engagement_id},
        )
    ).scalar_one()
    return int(value)
