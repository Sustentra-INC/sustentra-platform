"""BE-2: team-internal comments on any box, block or line of an engagement (migration 0031).

A comment is a note for yourself or coworkers on a Methodology review or Verification item. The record is
kept: an edit adds a version (``engagement_comment_versions``, insert-only for the app role), a delete is a
tombstone (the row stays, the API hides its body). Comments are for the team only: nothing here is meant for a
client portal user, and no route of theirs may call these functions.

Everything runs in the caller's RLS context (the request's session). Every refusal is a ``CommentError``
carrying the HTTP status and a ``detail`` code; the route turns it into ``{"detail": "<code>"}``.
Audit events carry ids and the target, never the body.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser
from backend.app.services.audit_log import write_audit_event
from backend.app.services.request_service import actor_of

TARGET_TYPES = (
    "methodology_field",
    "methodology_section",
    "calc_line",
    "verification_block",
    "document",
    "data_point",
    "page",
    "calc_box",
)
MAX_BODY = 5000
MAX_KEY = 200
DOUBLE_SUBMIT_SECONDS = 10
MAX_LIST = 1000
MAX_RAW_BODY = 64 * 1024  # abuse bound on the untrimmed text; the real limit is MAX_BODY after the trim
# A safe charset only; ".." is refused on top of it so a key can never read as a path going up.
TARGET_KEY = re.compile(r"[A-Za-z0-9_:.\-/]{1,200}")

# BE-11j: a note on one box of a calculation line's panel. The key is "<sha1 hex of the line key>:<box id>": a line key
# alone can be 200 characters, the whole target_key holds 200. The box id is a trace block id; a character the key
# charset does not allow (the "#" of a second fuel run, "emissions.CO2#2") is written "-".
_BOX_KEY = re.compile(r"([0-9a-f]{40}):(.+)")
_BOX_UNSAFE = re.compile(r"[^A-Za-z0-9_:.\-/]")

_COLUMNS = (
    "id, engagement_id, target_type, target_key, body, author_user_id, author_name, "
    "created_at, edited_at, deleted_at, deleted_by"
)


class CommentError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


def _uuid(value: str, code: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise CommentError(404, code) from None


# --- validation ----------------------------------------------------------------------

def _encodable(value: str) -> bool:
    """False for text with a lone surrogate (JSON "\\ud800"): it passes the JSON parser but cannot be stored."""

    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def check_target_type(value: Any) -> str:
    if not isinstance(value, str) or value not in TARGET_TYPES:
        raise CommentError(422, "invalid_target_type")
    return value


def check_target_key(value: Any) -> str:
    if not isinstance(value, str) or not TARGET_KEY.fullmatch(value) or ".." in value or not _encodable(value):
        raise CommentError(422, "invalid_target_key")
    return value


def clean_body(value: Any) -> str:
    """The text trimmed: 1-5000 characters (code points), no NUL (Postgres cannot store it)."""

    if not isinstance(value, str) or "\x00" in value or len(value) > MAX_RAW_BODY or not _encodable(value):
        raise CommentError(422, "invalid_body")
    body = value.strip()
    if not body or len(body) > MAX_BODY:
        raise CommentError(422, "invalid_body")
    return body


async def _document_in_engagement(engagement: Mapping[str, Any], key: str, user: CurrentUser) -> None:
    """A ``document`` key must be a document of this engagement that the caller can see (404 otherwise)."""

    from fastapi.concurrency import run_in_threadpool

    from backend.app.api import documents as documents_api  # lazy: the api package imports this service
    from backend.app.api.s1_access import can_see

    def lookup() -> dict[str, Any] | None:
        return documents_api.current_upload_service().get_document(key)

    document = await run_in_threadpool(lookup)
    if (
        document is None
        or str(document.get("engagement_id")) != str(engagement["id"])
        or not can_see(document, user)
    ):
        raise CommentError(404, "document_not_found")


def box_prefix(line_key: str) -> str:
    return hashlib.sha1(line_key.encode("utf-8"), usedforsecurity=False).hexdigest()


def box_key(line_key: str, block_id: str) -> str:
    """The ``calc_box`` target_key of one block of one line's trace (the frontend builds the same)."""

    return f"{box_prefix(line_key)}:{_BOX_UNSAFE.sub('-', block_id)}"


def _blocks_of(trace: Any) -> list[dict[str, Any]]:
    if not isinstance(trace, dict):
        return []
    return [b for step in trace.get("steps") or [] for b in step.get("blocks") or [] if isinstance(b, dict)]


async def _box_in_engagement(db: AsyncSession, engagement: Mapping[str, Any], key: str, user: CurrentUser) -> None:
    """A ``calc_box`` key must name a block of a calculation line of this engagement, as the line's trace has it now
    (404 ``calc_line_not_found`` / ``calc_box_not_found``; 409 ``category_locked`` for a BE-14 locked line). A line
    that cannot be traced has no blocks, so no boxes. One engine run, the one the trace endpoint reads."""

    found = _BOX_KEY.fullmatch(key)
    if found is None:
        raise CommentError(422, "invalid_target_key")
    from backend.app.api import recalculation as recalculation_api  # lazy: the api package imports this service

    result = await recalculation_api.traced_recalculation(db, dict(engagement), user)
    line = next((ln for ln in result.get("calculation_lines", [])
                 if ln.get("key") is not None and box_prefix(str(ln["key"])) == found.group(1)), None)
    if line is None:
        raise CommentError(404, "calc_line_not_found")
    if line.get("locked"):  # BE-14: a locked category's line is a stub, with no panel to write on
        raise CommentError(409, "category_locked")
    if not any(box_key(str(line["key"]), str(b.get("id"))) == key for b in _blocks_of(line.get("trace"))):
        raise CommentError(404, "calc_box_not_found")


async def box_note_counts(db: AsyncSession, engagement_id: Any, line_key: str) -> dict[str, int]:
    """Live (not deleted) notes per box of one line: ``{target_key: count}``. One query for the whole line."""

    rows = await db.execute(
        text("SELECT target_key, count(*) AS n FROM engagement_comments WHERE engagement_id = :eid "
             "AND target_type = 'calc_box' AND deleted_at IS NULL AND target_key LIKE :p GROUP BY target_key"),
        {"eid": engagement_id, "p": box_prefix(line_key) + ":%"},
    )
    return {r["target_key"]: int(r["n"]) for r in rows.mappings()}


def with_note_counts(trace: dict[str, Any], line_key: str, counts: Mapping[str, int]) -> dict[str, Any]:
    """``notes_count`` on every block of ``trace`` (in place; the caller's own copy). A number only, never a note's
    text."""

    for block in _blocks_of(trace):
        block["notes_count"] = counts.get(box_key(line_key, str(block.get("id"))), 0)
    return trace


async def validate_target(
    engagement: Mapping[str, Any], target_type: Any, target_key: Any, user: CurrentUser
) -> tuple[str, str]:
    kind = check_target_type(target_type)
    key = check_target_key(target_key)
    if kind == "document":
        await _document_in_engagement(engagement, key, user)
    return kind, key


# --- shaping -------------------------------------------------------------------------

def _shape(row: Mapping[str, Any]) -> dict[str, Any]:
    deleted = row["deleted_at"] is not None
    return {
        "id": row["id"],
        "engagement_id": row["engagement_id"],
        "target_type": row["target_type"],
        "target_key": row["target_key"],
        "body": None if deleted else row["body"],  # a tombstone keeps the row, never shows the text
        "author_user_id": row["author_user_id"],
        "author_name": row["author_name"],
        "created_at": row["created_at"],
        "edited": row["edited_at"] is not None,
        "edited_at": row["edited_at"],
        "deleted": deleted,
        "deleted_at": row["deleted_at"],
        "deleted_by": row["deleted_by"],
    }


async def _audit(db: AsyncSession, event: str, engagement: Mapping[str, Any], comment: Mapping[str, Any],
                 user: CurrentUser, meta: Mapping[str, Any]) -> None:
    await write_audit_event(
        db,
        event,
        org_id=engagement["org_id"],
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="engagement_comment",
        target_id=str(comment["id"]),
        request_id=meta.get("request_id"),
        ip_address=meta.get("ip_address"),
        user_agent=meta.get("user_agent"),
        # ids and the target only, never the body
        metadata={"engagement_id": str(engagement["id"]), "comment_id": str(comment["id"]),
                  "target_type": comment["target_type"], "target_key": comment["target_key"]},
    )


async def _load(db: AsyncSession, engagement_id: uuid.UUID, comment_id: str, *, lock: bool) -> dict[str, Any]:
    key = _uuid(comment_id, "comment_not_found")
    row = (await db.execute(
        text(f"SELECT {_COLUMNS} FROM engagement_comments WHERE id = :id AND engagement_id = :eid"
             + (" FOR UPDATE" if lock else "")),
        {"id": key, "eid": engagement_id},
    )).mappings().first()
    if row is None:
        raise CommentError(404, "comment_not_found")
    return dict(row)


# --- reads ---------------------------------------------------------------------------

async def list_comments(
    db: AsyncSession, engagement: Mapping[str, Any], *, target_type: str | None, target_key: str | None, limit: int
) -> dict[str, Any]:
    """The latest ``limit`` comments, oldest first. ``truncated`` says older ones were left out (the newest are
    never dropped); ``total`` counts the live comments that match, whatever the limit."""

    where = ["engagement_id = :eid"]
    params: dict[str, Any] = {"eid": engagement["id"]}
    if target_type is not None:
        where.append("target_type = :tt")
        params["tt"] = check_target_type(target_type)
    if target_key is not None:
        where.append("target_key = :tk")
        params["tk"] = check_target_key(target_key)
    clause = " AND ".join(where)
    counts = (await db.execute(
        text(f"SELECT count(*) AS n, count(*) FILTER (WHERE deleted_at IS NULL) AS live "
             f"FROM engagement_comments WHERE {clause}"), params)).mappings().one()
    rows = await db.execute(
        text(f"SELECT * FROM (SELECT {_COLUMNS} FROM engagement_comments WHERE {clause} "
             "ORDER BY created_at DESC, id DESC LIMIT :limit) latest ORDER BY created_at, id"),
        {**params, "limit": max(1, min(limit, MAX_LIST))},
    )
    return {"items": [_shape(dict(r)) for r in rows.mappings()], "total": counts["live"],
            "truncated": counts["n"] > max(1, min(limit, MAX_LIST))}


async def summary(db: AsyncSession, engagement: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Live (not deleted) comments per target, for the badges."""

    rows = await db.execute(
        text("SELECT target_type, target_key, count(*) AS count, max(created_at) AS latest_created_at "
             "FROM engagement_comments WHERE engagement_id = :eid AND deleted_at IS NULL "
             "GROUP BY target_type, target_key ORDER BY target_type, target_key"),
        {"eid": engagement["id"]},
    )
    return [dict(r) for r in rows.mappings()]


async def versions(db: AsyncSession, engagement: Mapping[str, Any], comment_id: str) -> dict[str, Any]:
    comment = await _load(db, engagement["id"], comment_id, lock=False)
    deleted = comment["deleted_at"] is not None
    rows = await db.execute(
        text("SELECT version, body, created_at, created_by FROM engagement_comment_versions "
             "WHERE comment_id = :id ORDER BY version"),
        {"id": comment["id"]},
    )
    return {
        "comment_id": comment["id"],
        "deleted": deleted,
        # the history stays on record; once the comment is deleted its text is hidden here too
        "items": [{**dict(r), "body": None if deleted else r["body"]} for r in rows.mappings()],
    }


# --- writes --------------------------------------------------------------------------

async def create(
    db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, *,
    target_type: Any, target_key: Any, body: Any, meta: Mapping[str, Any],
) -> tuple[dict[str, Any], bool]:
    """(comment, created). The same author sending the same text to the same target within 10 seconds
    gets the comment they already made (created False), not a second one."""

    kind, key = await validate_target(engagement, target_type, target_key, user)
    text_body = clean_body(body)
    if kind == "calc_box":
        await _box_in_engagement(db, engagement, key, user)
    # Two submits at once take turns here, so the second one sees the first.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"comment:{engagement['id']}:{user.id}:{kind}:{key}"},
    )
    existing = (await db.execute(
        text(f"SELECT {_COLUMNS} FROM engagement_comments WHERE engagement_id = :eid AND author_user_id = :uid "
             "AND target_type = :tt AND target_key = :tk AND body = :body AND deleted_at IS NULL "
             f"AND created_at > now() - interval '{DOUBLE_SUBMIT_SECONDS} seconds' "
             "ORDER BY created_at DESC LIMIT 1"),
        {"eid": engagement["id"], "uid": user.id, "tt": kind, "tk": key, "body": text_body},
    )).mappings().first()
    if existing is not None:
        return _shape(dict(existing)), False
    row = dict((await db.execute(
        text("INSERT INTO engagement_comments (org_id, engagement_id, target_type, target_key, body, "
             f"author_user_id, author_name) VALUES (:org, :eid, :tt, :tk, :body, :uid, :name) RETURNING {_COLUMNS}"),
        {"org": engagement["org_id"], "eid": engagement["id"], "tt": kind, "tk": key, "body": text_body,
         "uid": user.id, "name": actor_of(user).name[:200]},
    )).mappings().one())
    await db.execute(
        text("INSERT INTO engagement_comment_versions (org_id, comment_id, version, body, created_by) "
             "VALUES (:org, :id, 1, :body, :uid)"),
        {"org": engagement["org_id"], "id": row["id"], "body": text_body, "uid": user.id},
    )
    await _audit(db, "comment_added", engagement, row, user, meta)
    return _shape(row), True


async def edit(
    db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, comment_id: str, *, body: Any,
    meta: Mapping[str, Any],
) -> dict[str, Any]:
    text_body = clean_body(body)
    row = await _load(db, engagement["id"], comment_id, lock=True)
    if row["author_user_id"] is None or str(row["author_user_id"]) != str(user.id):
        raise CommentError(403, "not_author")
    if row["deleted_at"] is not None:
        raise CommentError(409, "comment_deleted")
    if row["body"] == text_body:  # nothing changed: no new version, no event
        return _shape(row)
    number = (await db.execute(
        text("SELECT coalesce(max(version), 0) + 1 FROM engagement_comment_versions WHERE comment_id = :id"),
        {"id": row["id"]},
    )).scalar_one()
    await db.execute(
        text("INSERT INTO engagement_comment_versions (org_id, comment_id, version, body, created_by) "
             "VALUES (:org, :id, :n, :body, :uid)"),
        {"org": engagement["org_id"], "id": row["id"], "n": number, "body": text_body, "uid": user.id},
    )
    updated = dict((await db.execute(
        text(f"UPDATE engagement_comments SET body = :body, edited_at = now() WHERE id = :id RETURNING {_COLUMNS}"),
        {"body": text_body, "id": row["id"]},
    )).mappings().one())
    await _audit(db, "comment_edited", engagement, updated, user, meta)
    return _shape(updated)


async def delete(
    db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, comment_id: str, *, meta: Mapping[str, Any],
) -> dict[str, Any]:
    """Tombstone it: the author or an org admin. Deleting a deleted comment changes nothing."""

    row = await _load(db, engagement["id"], comment_id, lock=True)
    is_author = row["author_user_id"] is not None and str(row["author_user_id"]) == str(user.id)
    if not (is_author or user.role == "org_admin"):
        raise CommentError(403, "not_author_or_admin")
    if row["deleted_at"] is not None:
        return _shape(row)
    deleted = dict((await db.execute(
        text("UPDATE engagement_comments SET deleted_at = now(), deleted_by = :uid WHERE id = :id "
             f"RETURNING {_COLUMNS}"),
        {"uid": user.id, "id": row["id"]},
    )).mappings().one())
    await _audit(db, "comment_deleted", engagement, deleted, user, meta)
    return _shape(deleted)
