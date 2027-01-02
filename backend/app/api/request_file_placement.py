"""BE-7: save or replace a reply's file into Supporting documents, and the Evidence page's "arrived from requests".

* GET  /v1/engagements/{id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/placement-suggestions   (s1_reader)
* POST /v1/engagements/{id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/save                    (s1_writer)
* POST /v1/engagements/{id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/replace                 (s1_writer)
* GET  /v1/engagements/{id}/evidence/arrivals?since=                                                    (s1_reader)
* POST /v1/engagements/{id}/evidence/arrivals/dismiss                                                   (s1_reader)

The file becomes a document through the upload's own path (``documents.store_upload``, the same checks on its name, type
and bytes, the same first read), is filed by its decision (``services/request_file_service``) and, for a replace, sets the
old document aside through the reviewers' own ``supersedes`` relationship. Save and replace are idempotent per file.
Another org's engagement, request, reply, file or document answers 404; an archived engagement 409
``engagement_archived``; every refusal is ``{"detail": "<code>"}``.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.request_replies import _engagement, _meta, _path_of, _storage
from backend.app.api.s1_access import can_see, s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session, get_sessionmaker_dependency
from backend.app.services import calculation_lines as cl
from backend.app.services import engagement_service, workpaper_item_service
from backend.app.services import request_file_read as reading
from backend.app.services import request_file_service as rfs
from backend.app.services import request_origin as ro
from backend.app.services import request_reply_service as replies
from backend.app.services import request_service as rs
from backend.app.services.audit_log import write_audit_event
from backend.app.services.request_reply_service import ReplyError
from backend.app.services.reviewed_evidence import set_aside_reason, superseded_ids
from backend.app.services.upload_validation import UploadRejected, check_file

router = APIRouter(prefix="/v1", tags=["request-file-placement"])
register_coded_errors(__name__)  # BE-9: the engagement guard answers with this router's codes

FILE_SAVED = "request_file_saved"
FILE_REPLACED = "request_file_replaced"
ARRIVALS_DISMISSED = "evidence_arrivals_dismissed"
MAX_NEW_FOLDER_LABEL = 2000  # the Evidence folders' own bound: ``clean_folder_name`` answers with the sentence


def _fail(exc: ReplyError | UploadRejected | rfs.PlacementError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.code)


def _now() -> str:
    return rs.stamp(datetime.now(UTC))


def _body(raw: Any, allowed: set[str]) -> dict[str, Any]:
    """The JSON object a client sent, or 422 ``invalid_body`` (not an object, or a field that is not one of ``allowed``)."""

    if not isinstance(raw, dict) or set(raw) - allowed:
        raise rfs.PlacementError(422, "invalid_body")
    return raw


async def _context(db: AsyncSession, request: Request, engagement_id: str, ask_id: str, reply_id: str, file_id: str,
                   user: CurrentUser, *, write: bool) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """The engagement (under the shared guards), the request and the file, every id checked against the engagement."""

    engagement = await _engagement(db, engagement_id, user, write=write)
    ask = await replies.load_ask(db, engagement, ask_id)
    file = await replies.file_of(db, engagement, ask_id, reply_id, file_id)
    if file["opening"]:  # DA-2: the team's own attachment to the request, not something the client sent
        raise ReplyError(409, "opening_file_not_placeable")
    return engagement, ask, file


async def _loaded(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> tuple[Any, Any, Any]:
    service = tree_api._service()
    stamp = await service.cache_stamp(db, engagement)
    loaded, decisions = await tree_api.loaded_for(db, engagement, user, service, stamp)
    return service, loaded, decisions


# --- the suggestions ----------------------------------------------------------------------------
@router.get("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/placement-suggestions",
            response_model=dict[str, Any])
async def placement_suggestions(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    file_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
) -> dict[str, Any]:
    try:
        engagement, ask, file = await _context(db, request, engagement_id, ask_id, reply_id, file_id, user, write=False)
    except ReplyError as exc:
        raise _fail(exc) from exc
    service, loaded, decisions = await _loaded(db, engagement, user)
    allowed = await reading.ai_allowed(db, engagement["org_id"])
    stored = reading.cached(file)
    ai_pending = False
    if stored is None:
        stored = reading.take_late(file)  # a read that outlived its ask in this process: keep it now
        if stored is not None:
            await reading.finish(sessions, file, engagement, stored, None)
    if stored is None:
        try:
            path = await run_in_threadpool(_path_of, _storage(), engagement, str(file["storage_key"]))
        except ReplyError:
            path = None  # the bytes are gone: the suggestion still comes from where the request sits
        if path is not None and await reading.claim(db, file, engagement):
            await db.commit()  # the read holds no connection: it runs on its own, outside this transaction
            stored, error = await reading.run(file, engagement, path, documents_api.current_pipeline_service(), allowed)
            await reading.finish(sessions, file, engagement, stored, error)
            ai_pending = stored is None and error == "timeout"
        elif path is not None:
            ai_pending = await reading.pending(db, file, engagement)  # another worker pays for the read
    facts = None
    if stored is not None:
        try:
            facts = rfs.read_facts(stored, loaded=loaded, reference=service.reference, settings=engagement.get("settings"),
                                   company=engagement.get("client_name"), file_name=str(file["file_name"]),
                                   ai_allowed=allowed)
        except Exception:  # a read that cannot be turned into facts is no read: the structural suggestion
            facts = None
    answer = rfs.suggestions(loaded=loaded, settings=engagement.get("settings"), decisions=decisions, ask=ask, facts=facts)
    return {**answer, "ai_pending": ai_pending}


# --- save and replace ---------------------------------------------------------------------------
class AlreadyPlaced(Exception):
    """The file was already saved or replaced, differently from this call: 409 ``already_placed``."""

    def __init__(self, action: str, document_id: str) -> None:
        super().__init__("already_placed")
        self.action, self.document_id = action, document_id


def _conflict(exc: AlreadyPlaced) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": "already_placed", "action": exc.action,
                                                  "document_id": exc.document_id})


def _identical(origin: dict[str, Any], action: str, fields: dict[str, Any]) -> bool:
    """Whether this call is the one that already happened (the only repeat that is answered 200)."""

    if origin["action"] != action:
        return False
    if action == ro.REPLACED:
        return fields.get("document_id") == origin.get("replaced_document_id")
    label = fields.get("new_folder_label")
    if label is not None:
        try:
            wanted = cl.folder_name_key(cl.clean_folder_name(label))
        except ValueError:
            return False
        return fields.get("folder_key") == cl.BLOCK_SUMMARY and wanted == cl.folder_name_key(str(origin.get("folder_name") or "\0"))
    return fields.get("folder_key") == origin.get("folder_key")


async def _repeat(user: CurrentUser, file: dict[str, Any], decisions: dict[str, dict[str, Any]], loaded: Any,
                  folders: list[rfs.Folder], action: str, fields: dict[str, Any]) -> dict[str, Any] | None:
    """What a second call for a file already saved or replaced answers: the same call again is the document that is
    already there (200, ``already_saved``), anything else is ``AlreadyPlaced`` (a replace after a save, a save after a
    replace, another folder or another document): the file is one document, never two, so its values count once."""

    found = ro.document_of_file(decisions, str(file["id"]))
    if found is None:
        return None
    document_id, origin = found
    if not _identical(origin, action, fields):
        raise AlreadyPlaced(origin["action"], document_id)
    document = await run_in_threadpool(documents_api.current_upload_service().get_document, document_id)
    if document is None or not can_see(document, user):
        return None
    now = next((d for d in loaded.docs if d.document_id == document_id), None)
    path = rfs.path_of(now.slots, folders, decisions.get(document_id)) if now is not None and now.slots else []
    folder = next((f for f in folders if f.key == origin.get("folder_key")), None)
    return {"document_id": document_id, "document": document, "already_saved": True, "action": origin["action"],
            "folder_key": origin.get("folder_key"), "folder_path": path or (list(folder.path) if folder else []),
            **({"replaced_document_id": origin["replaced_document_id"],
                "old_accepted_values_set_aside": int(origin.get("old_accepted_values_set_aside") or 0)}
               if origin.get("replaced_document_id") else {})}


async def _create_folder(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser, parent: rfs.Folder,
                         label: Any) -> tuple[rfs.Folder, dict[str, Any]]:
    """``+ New folder here``: a Block 1 folder, by the Evidence folders' own rules (one level, 50 at most, a name that is
    not taken). Anywhere else a folder is a line or a fuel, which has its own routes and anchors."""

    if parent.key != cl.BLOCK_SUMMARY:
        raise rfs.PlacementError(422, "new_folder_not_allowed")
    try:
        name = cl.clean_folder_name(label)
    except ValueError as exc:
        raise rfs.PlacementError(422, "invalid_folder_label") from exc
    folders = cl.stored_folders(engagement.get("settings"))
    if len(folders) >= cl.MAX_FOLDERS:
        raise rfs.PlacementError(422, "too_many_folders")
    if cl.folder_name_key(name) in {cl.folder_name_key(f["name"]) for f in folders}:
        raise rfs.PlacementError(409, "folder_exists")
    created = {"id": f"fld-{uuid.uuid4().hex[:12]}", "name": name, "created_by": str(user.id),
               "created_at": datetime.now(UTC).isoformat(timespec="seconds")}
    settings = {**(engagement.get("settings") or {}), "evidenceFolders": [*folders, created]}
    await engagement_service.update_engagement(db, engagement["id"], {"settings": settings})
    folder = rfs.Folder(f"{rfs.FOLDER_PREFIX}{created['id']}", (rfs.BLOCK_LABEL, name), cl.BLOCK_SUMMARY,
                        folder_id=created["id"], kind=rfs.REFERENCE)
    return folder, created


async def _checked_bytes(request: Request, engagement: dict[str, Any], file: dict[str, Any]) -> tuple[bytes, Any]:
    """The stored bytes of the reply file, through the same checks as an upload: the name and type the readers open, the
    bytes what the name says, the size within the limit. 409 ``file_changed`` when they are not the bytes that were stored."""

    path = await run_in_threadpool(_path_of, _storage(), engagement, str(file["storage_key"]))
    content = await run_in_threadpool(path.read_bytes)
    if replies.digest(content) != file["sha256"]:
        raise ReplyError(409, "file_changed")
    max_bytes = int(request.app.state.max_upload_bytes)
    return content, check_file(str(file["file_name"]), str(file["content_type"]), content, max_bytes,
                               documents_api.is_readable_upload)


async def _place(db: AsyncSession, request: Request, response: Response, engagement_id: str, ask_id: str, reply_id: str,
                 file_id: str, user: CurrentUser, action: str, raw: Any) -> dict[str, Any]:
    try:
        engagement, _ask, file = await _context(db, request, engagement_id, ask_id, reply_id, file_id, user, write=True)
        fields = _body(raw, {"folder_key", "new_folder_label"} if action == ro.SAVED else {"document_id"})
        engagement = await engagement_service.lock_engagement(db, engagement_id) or engagement  # writers take turns
        _service, loaded, decisions = await _loaded(db, engagement, user)
        folders = rfs.folders_of(loaded, engagement.get("settings"))
        again = await _repeat(user, file, decisions, loaded, folders, action, fields)
        if again is not None:
            return again
        old = old_decision = None
        created_folder: dict[str, Any] | None = None
        if action == ro.SAVED:
            folder = rfs.folder_or_refuse(folders, fields.get("folder_key"))
            if fields.get("new_folder_label") is not None:
                folder, created_folder = await _create_folder(db, engagement, user, folder, fields["new_folder_label"])
        else:
            old, old_decision = await _old_document(engagement, user, loaded, decisions, fields.get("document_id"))
            folder = rfs.old_folder(old, folders, old_decision) or rfs.Folder(
                old.slots[0].target if old.slots else cl.BLOCK_UNASSIGNED,
                (rfs.UNASSIGNED_LABELS.get(old.slots[0].target if old.slots else cl.BLOCK_UNASSIGNED, ""),),
                old.slots[0].target if old.slots else cl.BLOCK_UNASSIGNED)
            await _require_same_kind(db, file, old, loaded, engagement, ask_id)
        content, checked = await _checked_bytes(request, engagement, file)
        stored = await run_in_threadpool(
            documents_api.store_upload, engagement_id=str(engagement["id"]), file_name=checked.file_name,
            content=content, mime_type=checked.content_type, document_role="source_evidence", user=user,
            client_upload_id=ro.upload_id_of(file["id"]))
        if isinstance(stored, documents_api.ExistingUpload):  # an earlier attempt stored it and stopped before filing it
            document, answer = stored.document, stored.answer
        else:
            document, answer = stored, await run_in_threadpool(documents_api.first_read_of, stored, user)
        document_id = str(document["document_id"])
        at = _now()
        by = rs.actor_of(user).name
        set_aside = rfs.document_summary(old, loaded, folders, old_decision)["accepted_values"] if old is not None else 0
        replaced_name = str(old.document.get("file_name") or "") if old is not None else None
        path_labels = list(folder.path)
        if old is not None and created_folder is None:
            path_labels = rfs.path_of(old.slots, folders, old_decision) or path_labels
        origin = rfs.origin_record(action, ask_id=ask_id, reply_id=reply_id, file_id=str(file["id"]),
                                   user_id=str(user.id), user_name=by, at=at, folder_key=folder.key,
                                   folder_name=created_folder["name"] if created_folder else None,
                                   replaced_document_id=str(old.document_id) if old is not None else None,
                                   old_accepted_values_set_aside=set_aside if old is not None else None,
                                   folder_path=path_labels, replaced_name=replaced_name)
        if old is None:  # a save: the person picked this line
            placed_on = {folder.target: {"by": by, "at": at, "picked": True}}
        else:  # a replace: the new document inherits the note of a place a person had put the old one in
            placed_on = {t: n for t, n in rfs.person_placed(old, old_decision).items() if t == folder.target}
        payload = rfs.placement_payload(decisions.get(document_id) or {}, document_id, folder, origin,
                                        supersedes=str(old.document_id) if old is not None else None,
                                        placed_on=placed_on)
        if workpaper_item_service.payload_size(payload) > workpaper_item_service.MAX_PAYLOAD_BYTES:
            raise rfs.PlacementError(409, "too_many_saved_changes")
        await workpaper_item_service.save_item(
            db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind="document", item_key=document_id,
            payload=payload, user_id=user.id)
        await replies.add_system_line(db, engagement, ask_id,
                                      rfs.system_line(action, path_labels, by, replaced_name), by,
                                      client_response=bool(file["client_response"]))
        await _audit(db, request, user, FILE_SAVED if action == ro.SAVED else FILE_REPLACED, engagement, {
            "ask_id": ask_id, "reply_id": reply_id, "file_id": str(file["id"]), "document_id": document_id,
            "folder_key": folder.key, **({"replaced_document_id": str(old.document_id)} if old is not None else {}),
            **({"created_folder_id": created_folder["id"]} if created_folder else {})})
    except (ReplyError, UploadRejected, rfs.PlacementError) as exc:
        raise _fail(exc) from exc
    except ValueError as exc:  # the upload service's own refusal of the file: nothing was stored
        raise HTTPException(status_code=422, detail="invalid_file") from exc
    response.status_code = 201
    return {"document_id": document_id, "document": answer, "already_saved": False, "action": action,
            "folder_key": folder.key, "folder_path": path_labels,
            **({"replaced_document_id": str(old.document_id), "old_accepted_values_set_aside": set_aside}
               if old is not None else {}),
            **({"created_folder": {"id": created_folder["id"], "name": created_folder["name"]}} if created_folder else {})}


async def _old_document(engagement: dict[str, Any], user: CurrentUser, loaded: Any, decisions: dict[str, dict[str, Any]],
                        document_id: Any) -> tuple[Any, dict[str, Any] | None]:
    """The document to replace: one of THIS engagement the caller can see (404 ``document_not_found``), that is not set
    aside already (409 ``already_superseded`` / ``document_set_aside``)."""

    if not isinstance(document_id, str) or not workpaper_item_service.ITEM_KEY.match(document_id):
        raise rfs.PlacementError(404, "document_not_found")
    document = await run_in_threadpool(documents_api.current_upload_service().get_document, document_id)
    if document is None or str(document.get("engagement_id")) != str(engagement["id"]) or not can_see(document, user):
        raise rfs.PlacementError(404, "document_not_found")
    reason = set_aside_reason(decisions, document_id, superseded_ids(decisions))
    if reason == "superseded":
        raise rfs.PlacementError(409, "already_superseded")
    if reason is not None:
        raise rfs.PlacementError(409, "document_set_aside")
    old = next((d for d in loaded.docs if d.document_id == document_id), None)
    if old is None:
        raise rfs.PlacementError(404, "document_not_found")
    return old, decisions.get(document_id)


async def _require_same_kind(db: AsyncSession, file: dict[str, Any], old: Any, loaded: Any, engagement: dict[str, Any],
                             ask_id: str) -> None:
    """A Block 1 reference document is replaced only by a reference file and a supporting one only by a supporting file
    (409 ``kind_mismatch``). The file's kind is what its cached read says it is, else where its request sits."""

    ask = await replies.load_ask(db, engagement, ask_id)
    stored = reading.cached(file)
    type_id = str(stored.get("type_id") or "") if stored else ""
    kind = rfs.REFERENCE if type_id in cl.SUMMARY_TYPES else (rfs.SUPPORTING if type_id else None)
    kind = kind or rfs.request_kind(rfs.request_node(ask, loaded, engagement.get("settings")))
    if kind is not None and kind != (rfs.REFERENCE if cl.in_summary_block(old.slots) else rfs.SUPPORTING):
        raise rfs.PlacementError(409, "kind_mismatch")


async def _audit(db: AsyncSession, request: Request, user: CurrentUser, event: str, engagement: dict[str, Any],
                 metadata: dict[str, Any]) -> None:
    meta = _meta(request)
    await write_audit_event(
        db, event, org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role, target_type="engagement",
        target_id=str(engagement["id"]), request_id=meta.get("request_id"), ip_address=meta.get("ip_address"),
        user_agent=meta.get("user_agent"), metadata=metadata)  # ids only: never a file's name or text


@router.post("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/save",
             response_model=dict[str, Any], status_code=201)
async def save_file(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    file_id: str,
    request: Request,
    response: Response,
    body: Any = Body(None),
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    try:
        result = await _place(db, request, response, engagement_id, ask_id, reply_id, file_id, user, ro.SAVED, body)
    except AlreadyPlaced as exc:
        return _conflict(exc)
    if result["already_saved"]:
        response.status_code = 200
    return result


@router.post("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/replace",
             response_model=dict[str, Any], status_code=201)
async def replace_file(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    file_id: str,
    request: Request,
    response: Response,
    body: Any = Body(None),
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    try:
        result = await _place(db, request, response, engagement_id, ask_id, reply_id, file_id, user, ro.REPLACED, body)
    except AlreadyPlaced as exc:
        return _conflict(exc)
    if result["already_saved"]:
        response.status_code = 200
    return result


# --- what arrived -------------------------------------------------------------------------------
async def _dismissed_at(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> datetime | None:
    row = (await db.execute(
        text("SELECT dismissed_at FROM evidence_arrival_dismissals WHERE engagement_id = :eid AND user_id = :uid"),
        {"eid": engagement["id"], "uid": user.id})).first()
    return row[0] if row else None


async def _opened(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> frozenset[str]:
    rows = (await db.execute(
        text("SELECT document_id FROM evidence_arrival_opens WHERE engagement_id = :eid AND user_id = :uid"),
        {"eid": engagement["id"], "uid": user.id})).all()
    return frozenset(row[0] for row in rows)


@router.get("/engagements/{engagement_id}/evidence/arrivals", response_model=dict[str, Any])
async def get_arrivals(
    engagement_id: str,
    since: str | None = Query(None, max_length=64, description="only arrivals after this ISO 8601 time"),
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Documents saved or replaced from requests that this user has not opened, newest first, without what they
    dismissed (``dismissed_at``). ``values_to_accept`` is 0 where there is nothing to accept. ``opened_document_ids`` are the documents that lose their red dot for
    this user; dismissing the banner does not."""

    from backend.app.api.engagements import _visible

    engagement = await _visible(db, engagement_id, user)
    after = None
    if since is not None:
        after = rfs.parse_time(since)
        if after is None:
            raise HTTPException(status_code=422, detail="invalid_since")
    _service, loaded, decisions = await _loaded(db, engagement, user)
    dismissed = await _dismissed_at(db, engagement, user)
    opened = await _opened(db, engagement, user)
    found = rfs.arrivals(loaded, engagement.get("settings"), decisions, since=after, dismissed_at=dismissed,
                         opened=opened)
    return {"arrivals": found, "count": len(found), "opened_document_ids": sorted(opened),
            "dismissed_at": rs.stamp(dismissed) if dismissed else None}


@router.post("/engagements/{engagement_id}/evidence/arrivals/{document_id}/opened", response_model=dict[str, Any])
async def open_arrival(
    engagement_id: str,
    document_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """The signed-in user opened a document that came from a request. Only such a document of this engagement is kept;
    any other id is a 404. A view setting, like the banner's dismissal, and idempotent."""

    from backend.app.api.engagements import _visible

    engagement = await _visible(db, engagement_id, user)
    _service, loaded, decisions = await _loaded(db, engagement, user)
    if not any(d.document_id == document_id for d in loaded.docs) or not ro.origin_of(decisions.get(document_id)):
        raise HTTPException(status_code=404, detail="document_not_found")
    await db.execute(
        text("INSERT INTO evidence_arrival_opens (org_id, engagement_id, document_id, user_id) "
             "VALUES (:org, :eid, :doc, :uid) ON CONFLICT DO NOTHING"),
        {"org": engagement["org_id"], "eid": engagement["id"], "doc": document_id, "uid": user.id})
    return {"document_id": document_id}


@router.post("/engagements/{engagement_id}/evidence/arrivals/dismiss", response_model=dict[str, Any])
async def dismiss_arrivals(
    engagement_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Hide the banner for the signed-in user: what arrived up to now. A per-user setting; the dots stay."""

    from backend.app.api.engagements import _visible

    engagement = await _visible(db, engagement_id, user)
    row = (await db.execute(
        text("INSERT INTO evidence_arrival_dismissals (org_id, engagement_id, user_id, dismissed_at) "
             "VALUES (:org, :eid, :uid, now()) ON CONFLICT (engagement_id, user_id) DO UPDATE "
             "SET dismissed_at = now() RETURNING dismissed_at"),
        {"org": engagement["org_id"], "eid": engagement["id"], "uid": user.id})).one()
    await _audit(db, request, user, ARRIVALS_DISMISSED, engagement, {})
    return {"dismissed_at": rs.stamp(row[0])}


__all__ = ["router", "asyncio"]
