"""BE-6: the replies under a request, with their files (migration 0034).

A request is a ``workpaper_items`` row (kind ``ask``); its thread is ``request_replies`` (oldest first) and
``request_reply_files``. Replies are immutable: a delete is a tombstone (the row, its text and its files stay on record;
the API hides them). A reply never changes the request's state: its status is derived (``request_service.derive_status``).

Who may post is decided in ONE place, ``author_for``: today a team member (``author_kind`` ``team``); the client role
(BE-8) adds its branch there and nothing else moves. Whoever may read the engagement may read its replies and files
(the routes' engagement guard); every id here (``ask_id``, ``reply_id``, ``file_id``) is checked against the
engagement in the path, so another engagement's or organization's id is a 404, never data.

Everything runs in the caller's RLS context (the request's session). Every refusal is a ``ReplyError`` carrying the HTTP
status and a ``detail`` code. Audit events carry ids and counts, never the text or a file's name.

File bytes go to the byte store documents use (``DocumentUploadService.storage_service``), which is synchronous: the
route runs those calls in a worker thread, and a failure after the bytes were stored leaves unreferenced bytes, never a
reply without them.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser
from backend.app.services import request_service as rs
from backend.app.services.audit_log import write_audit_event
from backend.app.services.request_service import Activity, actor_of
from backend.app.services.upload_validation import CheckedFile

KIND = "ask"
SYSTEM = "system"  # author_kind of a line the app writes in the thread (BE-7: a file saved, a document replaced)
MAX_BODY = 10000
MAX_RAW_BODY = 64 * 1024  # abuse bound on the untrimmed text; the real limit is MAX_BODY after the trim
MAX_FILES = 10
IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9._:\-]{1,128}")
STORE_FOLDER = "request-replies"  # the "evidence" folder of the byte store's path

_REPLY_COLUMNS = (
    "id, engagement_id, ask_id, author_user_id, author_name, author_kind, body, created_at, edited_at, deleted_at, "
    "deleted_by, idempotency_key, opening, client_response"
)


class ReplyError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


@dataclass(frozen=True)
class Author:
    kind: str  # rs.TEAM | rs.CLIENT
    user_id: uuid.UUID
    name: str


def author_for(user: CurrentUser, engagement: Mapping[str, Any]) -> Author:
    """Who a reply from ``user`` on ``engagement`` is written as, or the refusal. The one place that decides who may post
    (the routes already required the s1 writer role and an open engagement of the caller's organization). The client
    role (BE-8) is the second branch: a client user posts as ``client``. That the engagement is one they hold a live
    client membership of is checked before this runs (the portal's guard, and ``engagements._visible``)."""

    if user.org_id is None or str(user.org_id) != str(engagement["org_id"]):
        raise ReplyError(403, "forbidden")  # a provider admin reads; support never speaks for a team
    kind = rs.CLIENT if user.role == "client" else rs.TEAM
    return Author(kind=kind, user_id=user.id, name=actor_of(user).name[:200])


# --- validation ----------------------------------------------------------------------

def _encodable(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate (JSON "\ud800") passes the parser but cannot be stored
        return False
    return True


def clean_body(value: Any) -> str:
    """The text trimmed: 0-10000 characters (code points), no NUL (Postgres cannot store it)."""

    if value is None:
        return ""
    if not isinstance(value, str) or "\x00" in value or len(value) > MAX_RAW_BODY or not _encodable(value):
        raise ReplyError(422, "invalid_body")
    body = value.strip()
    if len(body) > MAX_BODY:
        raise ReplyError(422, "invalid_body")
    return body


def clean_idempotency_key(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not IDEMPOTENCY_KEY.fullmatch(value):
        raise ReplyError(422, "invalid_idempotency_key")
    return value


def _uuid(value: str, code: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise ReplyError(404, code) from None


# --- reading -------------------------------------------------------------------------

async def load_ask(db: AsyncSession, engagement: Mapping[str, Any], ask_id: str, *, lock: bool = False) -> dict[str, Any]:
    """The request's payload, only when it is a request of THIS engagement (404 ``request_not_found``)."""

    from backend.app.services import workpaper_item_service

    if not workpaper_item_service.ITEM_KEY.match(ask_id):
        raise ReplyError(404, "request_not_found")
    rows = await workpaper_item_service.get_items(db, engagement["id"], KIND, [ask_id], for_update=lock)
    if not rows or not isinstance(rows[0]["payload"], dict):
        raise ReplyError(404, "request_not_found")
    return rows[0]["payload"]


def _file_shape(row: Mapping[str, Any]) -> dict[str, Any]:
    return {"id": str(row["id"]), "name": row["file_name"], "type": row["content_type"],
            "size": int(row["size_bytes"]), "pageCount": row["page_count"]}


def _reply_shape(row: Mapping[str, Any], files: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    deleted = row["deleted_at"] is not None
    return {
        "id": str(row["id"]),
        "askId": row["ask_id"],
        "authorUserId": str(row["author_user_id"]) if row["author_user_id"] else None,
        "authorName": row["author_name"],
        "authorKind": row["author_kind"],
        "body": None if deleted else row["body"],  # a tombstone keeps who and when, never what
        "createdAt": rs.stamp(row["created_at"]),
        "editedAt": rs.stamp(row["edited_at"]) if row["edited_at"] else None,
        # added by the team for an answer the client gave outside the portal: ``authorName`` is who added it
        "clientResponse": bool(row.get("client_response")),
        "opening": bool(row.get("opening")),  # DA-2: the files the request was created with (never a reply)
        "deleted": deleted,
        "deletedAt": rs.stamp(row["deleted_at"]) if deleted else None,
        "files": [] if deleted else [_file_shape(f) for f in files],
    }


async def _files_of(db: AsyncSession, engagement_id: Any, reply_ids: Sequence[Any]) -> dict[Any, list[dict[str, Any]]]:
    found: dict[Any, list[dict[str, Any]]] = {rid: [] for rid in reply_ids}
    if not reply_ids:
        return found
    rows = await db.execute(
        text("SELECT id, reply_id, file_name, content_type, size_bytes, page_count FROM request_reply_files "
             "WHERE engagement_id = :eid AND reply_id = ANY(CAST(:ids AS uuid[])) ORDER BY reply_id, position"),
        {"eid": engagement_id, "ids": list(reply_ids)},
    )
    for row in rows.mappings():
        found[row["reply_id"]].append(dict(row))
    return found


async def thread(db: AsyncSession, engagement: Mapping[str, Any], ask_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(the ask's payload, its replies oldest first with their files). Deleted replies stay as tombstones."""

    ask = await load_ask(db, engagement, ask_id)
    rows = [dict(r) for r in (await db.execute(
        text(f"SELECT {_REPLY_COLUMNS} FROM request_replies WHERE engagement_id = :eid AND ask_id = :ask "
             "ORDER BY created_at, id"),
        {"eid": engagement["id"], "ask": ask_id},
    )).mappings()]
    files = await _files_of(db, engagement["id"], [r["id"] for r in rows])
    return ask, [_reply_shape(r, files[r["id"]]) for r in rows]


async def activity(db: AsyncSession, engagement_id: Any, ask_ids: Sequence[str] | None = None, *,
                   include_recorded: bool = True) -> dict[str, Activity]:
    """Each request's replies summarised (replies that are not deleted), for the list and the tree. One query.
    ``include_recorded`` False: without the client responses the team added (the client portal, which hides them)."""

    rows = await db.execute(
        text("SELECT r.ask_id, r.author_kind, r.client_response, r.created_at, "
             "(SELECT count(*) FROM request_reply_files f WHERE f.reply_id = r.id) AS file_count "
             "FROM request_replies r WHERE r.engagement_id = :eid AND r.deleted_at IS NULL AND r.author_kind <> :system "
             "AND NOT r.opening AND (:recorded OR NOT r.client_response)"),  # DA-2: the opening files are not a reply
        {"eid": engagement_id, "system": SYSTEM, "recorded": include_recorded},
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows.mappings():
        if ask_ids is None or row["ask_id"] in ask_ids:
            grouped.setdefault(row["ask_id"], []).append(dict(row))
    return {ask_id: rs.summarize_replies(found) for ask_id, found in grouped.items()}


# --- writing -------------------------------------------------------------------------

async def _audit(db: AsyncSession, event: str, engagement: Mapping[str, Any], user: CurrentUser,
                 meta: Mapping[str, Any], metadata: dict[str, Any]) -> None:
    await write_audit_event(
        db, event,
        org_id=engagement["org_id"],
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="engagement",
        target_id=str(engagement["id"]),
        request_id=meta.get("request_id"),
        ip_address=meta.get("ip_address"),
        user_agent=meta.get("user_agent"),
        metadata=metadata,  # ids and counts only: never the text or a file's name
    )


async def lock_submission(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, key: str | None) -> None:
    """Two submits of the same idempotency key take turns here, so the second sees the first's reply."""

    if key is not None:
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                         {"k": f"request-reply:{engagement['id']}:{user.id}:{key}"})


async def existing_reply(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, key: str | None,
                         ask_id: str) -> dict[str, Any] | None:
    """The reply this author already made under ``key`` (a double submit), else None. The same key on another request
    is a mistake of the client (409 ``idempotency_key_reused``), never a second reply there."""

    if key is None:
        return None
    row = (await db.execute(
        text(f"SELECT {_REPLY_COLUMNS} FROM request_replies WHERE engagement_id = :eid AND author_user_id = :uid "
             "AND idempotency_key = :key"),
        {"eid": engagement["id"], "uid": user.id, "key": key},
    )).mappings().first()
    if row is None:
        return None
    if row["ask_id"] != ask_id or row["opening"]:  # an opening message's key (DA-2) belongs to the create route only
        raise ReplyError(409, "idempotency_key_reused")
    files = await _files_of(db, engagement["id"], [row["id"]])
    return _reply_shape(dict(row), files[row["id"]])


async def existing_opening(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, key: str | None
                           ) -> dict[str, Any] | None:
    """DA-2: the opening message this author already made under ``key`` (a double submit of a create with files), else
    None. A key already used for a reply is a mistake of the client (409 ``idempotency_key_reused``)."""

    if key is None:
        return None
    row = (await db.execute(
        text(f"SELECT {_REPLY_COLUMNS} FROM request_replies WHERE engagement_id = :eid AND author_user_id = :uid "
             "AND idempotency_key = :key"),
        {"eid": engagement["id"], "uid": user.id, "key": key},
    )).mappings().first()
    if row is None:
        return None
    if not row["opening"]:
        raise ReplyError(409, "idempotency_key_reused")
    files = await _files_of(db, engagement["id"], [row["id"]])
    return _reply_shape(dict(row), files[row["id"]])


@dataclass(frozen=True)
class StoredFile:
    """A checked file whose bytes are already in the byte store."""

    id: uuid.UUID
    checked: CheckedFile
    sha256: str
    storage_key: str
    page_count: int | None


def new_file_id() -> uuid.UUID:
    return uuid.uuid4()


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


async def add_reply(
    db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, author: Author, ask_id: str, *,
    body: str, files: Sequence[StoredFile], key: str | None, meta: Mapping[str, Any], opening: bool = False,
    client_response: bool = False,
) -> dict[str, Any]:
    """A reply with its files. ``opening`` (DA-2) writes the request's opening message instead: the files a request was
    created with. It is not a reply: no ``request_reply_added`` event (the create's own audit event carries the count)."""

    if not opening:
        # The request's row lock: a reply and a send, close or withdraw of the same request take turns. The reply's time
        # is read after the lock (clock_timestamp, not the transaction's start), so it sorts after whatever it waited for.
        state = (await load_ask(db, engagement, ask_id, lock=True)).get("state")
        if state == rs.NOT_YET_SENT:
            raise ReplyError(409, "request_not_sent")
        if client_response and state != rs.REQUESTED:
            raise ReplyError(409, "request_not_open")
        if author.kind == rs.CLIENT and state == rs.WITHDRAWN:  # withdrawn while the reply's files were on their way
            raise ReplyError(409, "request_withdrawn")
    reply = (await db.execute(
        text("INSERT INTO request_replies (org_id, engagement_id, ask_id, author_user_id, author_name, author_kind, "
             "body, idempotency_key, opening, client_response, created_at) "
             "VALUES (:org, :eid, :ask, :uid, :name, :kind, :body, :key, :opening, :recorded, clock_timestamp()) "
             f"RETURNING {_REPLY_COLUMNS}"),
        {"org": engagement["org_id"], "eid": engagement["id"], "ask": ask_id, "uid": author.user_id,
         "name": author.name, "kind": author.kind, "body": body, "key": key, "opening": opening,
         "recorded": client_response},
    )).mappings().one()
    stored: list[dict[str, Any]] = []
    for position, item in enumerate(files, start=1):
        row = (await db.execute(
            text("INSERT INTO request_reply_files (id, org_id, engagement_id, reply_id, position, file_name, "
                 "content_type, size_bytes, sha256, storage_key, page_count) VALUES (:id, :org, :eid, :reply, :pos, "
                 ":name, :type, :size, :sha, :key, :pages) "
                 "RETURNING id, reply_id, file_name, content_type, size_bytes, page_count"),
            {"id": item.id, "org": engagement["org_id"], "eid": engagement["id"], "reply": reply["id"], "pos": position,
             "name": item.checked.file_name, "type": item.checked.content_type, "size": item.checked.size_bytes,
             "sha": item.sha256, "key": item.storage_key, "pages": item.page_count},
        )).mappings().one()
        stored.append(dict(row))
    if not opening:
        await _audit(db, "request_reply_added", engagement, user, meta, {
            "ask_id": ask_id, "reply_id": str(reply["id"]), "author_kind": author.kind, "file_count": len(files),
            **({"client_response": True} if client_response else {})})
    return _reply_shape(dict(reply), stored)


async def add_system_line(db: AsyncSession, engagement: Mapping[str, Any], ask_id: str, text_: str,
                          actor_name: str, *, client_response: bool = False) -> dict[str, Any]:
    """A line the app writes in the thread ("Saved to <path> by <name>"): ``author_kind`` system, no author user (nobody
    can delete it), ``author_name`` the person it is about. It is not a reply: it never changes the request's status or
    its reply counts (``activity`` leaves it out). ``client_response``: it is about a file of a client response the team
    added, so the client portal does not show it."""

    row = (await db.execute(
        text("INSERT INTO request_replies (org_id, engagement_id, ask_id, author_user_id, author_name, author_kind, "
             "body, client_response, created_at) VALUES (:org, :eid, :ask, NULL, :name, :kind, :body, :recorded, "
             f"clock_timestamp()) RETURNING {_REPLY_COLUMNS}"),
        {"org": engagement["org_id"], "eid": engagement["id"], "ask": ask_id, "name": actor_name[:200],
         "kind": SYSTEM, "body": text_[:MAX_BODY], "recorded": client_response},
    )).mappings().one()
    return _reply_shape(dict(row), [])


async def delete_reply(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, ask_id: str, reply_id: str, *,
                       meta: Mapping[str, Any]) -> dict[str, Any]:
    """Tombstone a reply: its author only (403 ``not_author``). Deleting a deleted reply changes nothing."""

    rid = _uuid(reply_id, "reply_not_found")
    row = (await db.execute(
        text(f"SELECT {_REPLY_COLUMNS} FROM request_replies WHERE id = :id AND engagement_id = :eid AND ask_id = :ask "
             "FOR UPDATE"),
        {"id": rid, "eid": engagement["id"], "ask": ask_id},
    )).mappings().first()
    if row is None:
        raise ReplyError(404, "reply_not_found")
    if row["author_user_id"] is None or str(row["author_user_id"]) != str(user.id):
        raise ReplyError(403, "not_author")
    if row["opening"]:
        raise ReplyError(409, "opening_files_locked")  # the request's own attachment: withdraw the request instead
    if row["deleted_at"] is None:
        row = (await db.execute(
            text("UPDATE request_replies SET deleted_at = now(), deleted_by = :uid WHERE id = :id "
                 f"RETURNING {_REPLY_COLUMNS}"),
            {"uid": user.id, "id": rid},
        )).mappings().one()
        await _audit(db, "request_reply_deleted", engagement, user, meta, {
            "ask_id": ask_id, "reply_id": str(rid), "author_kind": row["author_kind"]})
    return _reply_shape(dict(row), [])


async def file_of(db: AsyncSession, engagement: Mapping[str, Any], ask_id: str, reply_id: str,
                  file_id: str) -> dict[str, Any]:
    """A file of a reply that is not deleted, only through ITS engagement, request and reply (404 ``file_not_found``
    for anything else: another organization's, another engagement's, another request's, a deleted reply's)."""

    rid, fid = _uuid(reply_id, "file_not_found"), _uuid(file_id, "file_not_found")
    row = (await db.execute(
        text("SELECT f.id, f.reply_id, f.file_name, f.content_type, f.size_bytes, f.page_count, f.storage_key, "
             "f.sha256, f.read_result, r.opening, r.client_response "
             "FROM request_reply_files f JOIN request_replies r ON r.id = f.reply_id "
             "WHERE f.id = :fid AND f.reply_id = :rid AND f.engagement_id = :eid AND r.engagement_id = :eid "
             "AND r.ask_id = :ask AND r.deleted_at IS NULL"),
        {"fid": fid, "rid": rid, "eid": engagement["id"], "ask": ask_id},
    )).mappings().first()
    if row is None:
        raise ReplyError(404, "file_not_found")
    return dict(row)


async def audit_download(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, ask_id: str,
                         file: Mapping[str, Any], *, meta: Mapping[str, Any]) -> None:
    await _audit(db, "request_file_downloaded", engagement, user, meta, {
        "ask_id": ask_id, "reply_id": str(file["reply_id"]), "file_id": str(file["id"])})
