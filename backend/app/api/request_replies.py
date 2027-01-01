"""BE-6: the thread under a request, replies with files, and the status they drive.

* GET    /v1/engagements/{id}/requests/{ask_id}/thread                                    the request and its replies, oldest first (s1_reader)
* POST   /v1/engagements/{id}/requests/{ask_id}/replies                                   multipart: ``body`` + 0-10 ``files``; ``Idempotency-Key`` header (s1_writer)
* DELETE /v1/engagements/{id}/requests/{ask_id}/replies/{reply_id}                        tombstone: its author only (s1_writer)
* GET    /v1/engagements/{id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/download   attachment (s1_reader)
* GET    /v1/engagements/{id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/preview    inline, PDF and PNG/JPEG only (s1_reader)
* GET    /v1/engagements/{id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/pages/{n}/image   page n as a PNG (s1_reader)

Another org's engagement, request, reply or file answers 404, a provider_admin gets 403 on writes and an archived
engagement 409 ``engagement_archived``. Every refusal is ``{"detail": "<code>"}``. The rules are
``services/request_reply_service``; upload checks are ``services/upload_validation`` (document upload's own name and type
check, then the bytes must be what the name says); serving is ``services/file_renderer``, shared with documents.
Replies never change the request's state.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.api import documents as documents_api
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.engagements import _visible, require_open_engagement
from backend.app.api.s1_access import can_see, s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session, get_sessionmaker_dependency
from backend.app.services import file_renderer as renderer
from backend.app.services.document_content_service import (
    FocusError,
    UnreadableContent,
    UnsupportedContent,
    document_content,
    document_content_at,
)
from backend.app.services import client_portal_service as portal
from backend.app.services import request_notification_service as notifications
from backend.app.services import request_reply_service as replies
from backend.app.services import request_service as rs
from backend.app.services import request_tree_service as rts
from backend.app.services.request_reply_service import ReplyError, StoredFile
from backend.app.services.otp_delivery import TaskEmailSender, get_task_email_sender
from backend.app.services.upload_validation import UploadRejected, check_file

logger = logging.getLogger("sustentra.requests")
router = APIRouter(prefix="/v1", tags=["request-replies"])
register_coded_errors(__name__)  # BE-9: the engagement guard answers with this router's codes

_REASON_CODES = {  # the renderer's reasons, as this module's codes
    renderer.NOT_PREVIEWABLE: "preview_not_available",
    renderer.NO_PAGES: "preview_not_available",
    renderer.PAGE_NOT_FOUND: "page_not_found",
    renderer.PDF_UNREADABLE: "pdf_unreadable",
    renderer.PAGE_UNRENDERABLE: "page_unrenderable",
    renderer.IMAGE_UNREADABLE: "image_unreadable",
    renderer.PAGE_IMAGE_UNRENDERABLE: "page_unrenderable",
}


def _fail(exc: ReplyError | UploadRejected) -> HTTPException:
    status = exc.status
    code = exc.code
    return HTTPException(status_code=status, detail=code)


async def _engagement(db: AsyncSession, engagement_id: str, user: CurrentUser, *, write: bool) -> dict[str, Any]:
    """The shared engagement guards (``engagements._visible`` / ``require_open_engagement``), so whatever they check (org,
    later the engagement's own team) applies here too; their refusals get this module's codes."""

    try:
        if write:
            return await require_open_engagement(engagement_id, user, db)
        return await _visible(db, engagement_id, user)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="engagement_not_found") from exc
        if exc.status_code == 409:
            raise HTTPException(status_code=409, detail="engagement_archived") from exc
        raise


def _meta(request: Request) -> dict[str, Any]:
    return {
        "request_id": getattr(request.state, "request_id", None),
        "ip_address": request.client.host if request.client else None,
        "user_agent": request.headers.get("user-agent"),
    }


def _storage() -> Any:
    """The byte store documents use."""

    return documents_api.current_upload_service().storage_service


async def _document_name(engagement: dict[str, Any], user: CurrentUser, document_id: Any) -> str | None:
    """The file name of the document a request was raised on, when it is a document of this engagement the caller can see."""

    if not document_id:
        return None

    def lookup() -> str | None:
        document = documents_api.current_upload_service().get_document(str(document_id))
        if document is None or str(document.get("engagement_id")) != str(engagement["id"]) or not can_see(document, user):
            return None
        return str(document.get("file_name") or "") or None

    try:
        return await run_in_threadpool(lookup)
    except Exception:  # a name is decoration: the thread still opens
        return None


# --- reading -----------------------------------------------------------------------------------
@router.get("/engagements/{engagement_id}/requests/{ask_id}/thread", response_model=dict[str, Any])
async def get_thread(
    engagement_id: str,
    ask_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    try:
        engagement = await _engagement(db, engagement_id, user, write=False)
        ask, found = await replies.thread(db, engagement, ask_id)
        activity = (await replies.activity(db, engagement["id"], [ask_id])).get(ask_id)
    except ReplyError as exc:
        raise _fail(exc) from exc
    summary = rts.request_summary(ask, rts.key_of(ask), None, activity)
    summary["fileName"] = await _document_name(engagement, user, summary["documentId"])
    return {"ask": summary, "replies": found}


# --- writing -----------------------------------------------------------------------------------
async def _checked(upload: UploadFile, max_bytes: int) -> tuple[bytes, Any]:
    if upload.size is not None and upload.size > max_bytes:
        raise UploadRejected(413, "file_too_large")
    content = await upload.read(max_bytes + 1)  # never more than one byte past the limit in memory
    checked = check_file(upload.filename, upload.content_type, content, max_bytes, documents_api.is_readable_upload)
    return content, checked


def _store(storage: Any, engagement: dict[str, Any], file_id: uuid.UUID, content: bytes, checked: Any) -> StoredFile:
    """Runs in a worker thread: the byte store and the PDF reader are synchronous."""

    saved = storage.save_upload(
        file_name=checked.file_name,
        content=content,
        engagement_id=str(engagement["id"]),
        evidence_id=replies.STORE_FOLDER,
        document_id=str(file_id),
        owner=str(engagement["org_id"]),
        kind="request_reply",  # marked in the byte store: never mistaken for a document's file
    )
    return StoredFile(
        id=file_id,
        checked=checked,
        sha256=replies.digest(content),
        storage_key=str(saved["storage_uri"]),
        page_count=renderer.page_count_of(checked.content_type, content),
    )


def _discard(storage: Any, keys: list[str]) -> None:
    """Best-effort removal of stored bytes whose reply was not written; a failure is logged, never raised."""

    for key in keys:
        try:
            storage.delete_upload(key)
        except Exception:
            logger.exception("request reply: could not remove unreferenced bytes %s", key)


@router.post("/engagements/{engagement_id}/requests/{ask_id}/replies", response_model=dict[str, Any], status_code=201)
async def add_reply(
    engagement_id: str,
    ask_id: str,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    body: str = Form(""),
    files: list[UploadFile] | None = File(None),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    received_by_email_from: str | None = Form(None, alias="receivedByEmailFrom", max_length=200),
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> dict[str, Any]:
    outbox = Outbox()
    reply = await create_reply(engagement_id, ask_id, request, response, body, files, idempotency_key, user, db,
                               received_by_email_from=received_by_email_from or None, outbox=outbox)
    if response.status_code != 200 and reply.get("authorKind") == rs.TEAM:  # 200: a double submit, told once already
        # BE-10: the tagged clients with portal access are told (in-app now, email after the commit).
        try:
            engagement = await _engagement(db, engagement_id, user, write=False)
            ask = await replies.load_ask(db, engagement, ask_id)
            emails = await notifications.notify_team_reply(db, engagement, ask, user)
        except ReplyError as exc:
            raise _fail(exc) from exc
        notifications.schedule_emails(background, sessions, send_email, engagement["org_id"], emails)
        if notifications.email_fallback_on():
            # the contacts without portal access get the text by email; the answer says who was and was not emailed
            notifications.schedule_message_emails(
                background, sessions, send_email, engagement["org_id"], engagement["id"], user,
                rs.request_number(ask), outbox.fallback.emails, _meta(request))
            reply = {**reply, "emails": list(outbox.fallback.report)}
    return reply


@dataclass
class Outbox:
    """Filled by ``create_reply`` for the team's route: what this reply sends by email (empty for a double submit)."""

    fallback: notifications.Fallback = field(default_factory=notifications.Fallback)


def _recorded(engagement: dict[str, Any], ask: dict[str, Any], user: CurrentUser, contact_id: str) -> replies.Author:
    """The author of an answer a team member records from a Setup contact's email, or the refusal."""

    if not notifications.email_fallback_on():
        raise ReplyError(409, "email_fallback_off")  # never saved as a team reply by mistake
    if ask.get("state") == rs.WITHDRAWN:
        raise ReplyError(409, "request_withdrawn")
    names = notifications.contact_names(engagement)
    if contact_id not in names:
        raise ReplyError(422, "unknown_contact")
    return replies.recorded_from_email(user, names[contact_id])


async def create_reply(
    engagement_id: str,
    ask_id: str,
    request: Request,
    response: Response,
    body: str,
    files: list[UploadFile] | None,
    idempotency_key: str | None,
    user: CurrentUser,
    db: AsyncSession,
    *,
    received_by_email_from: str | None = None,
    outbox: Outbox | None = None,
) -> dict[str, Any]:
    """The reply flow itself, shared by the team's route and the client portal's (BE-8): same limits, same
    validation, same idempotency, same cleanup. Who the reply is written as is ``replies.author_for``."""

    stored: list[StoredFile] = []
    try:
        engagement = await _engagement(db, engagement_id, user, write=True)
        author = replies.author_for(user, engagement)
        ask = await replies.load_ask(db, engagement, ask_id)
        if ask.get("state") == rs.NOT_YET_SENT:
            raise ReplyError(409, "request_not_sent")  # the thread starts when the request is sent
        recorded = received_by_email_from is not None
        if received_by_email_from is not None:
            author = _recorded(engagement, ask, user, received_by_email_from)
        key = replies.clean_idempotency_key(idempotency_key)
        text_body = replies.clean_body(body)
        # A browser sends an empty file part for an empty file input: that is no file.
        uploads = [u for u in files or [] if u.filename or u.size]
        if len(uploads) > replies.MAX_FILES:
            raise ReplyError(422, "too_many_files")
        if not text_body and not uploads:
            raise ReplyError(422, "empty_reply")
        await replies.lock_submission(db, engagement, user, key)
        again = await replies.existing_reply(db, engagement, user, key, ask_id)
        if again is not None:
            # a key already used for another kind of line (a team reply, another contact's answer) saves nothing new:
            # answering with that line would lose these words
            if (again.get("via") == replies.EMAIL) != recorded or (recorded and again["authorName"] != author.name):
                raise ReplyError(409, "idempotency_key_reused")
            response.status_code = 200  # a double submit: the reply that is already there
            return again
        max_bytes = int(request.app.state.max_upload_bytes)
        checked = [await _checked(upload, max_bytes) for upload in uploads]  # all of them, before any is stored
        extra: dict[str, Any] = {}
        if recorded:  # the audit trail says a team member recorded it, and for which contact (ids only)
            extra = {"recorded_by_team": True, "via": replies.EMAIL, "contact_id": received_by_email_from}
            address = portal.contact_emails(engagement.get("settings"), engagement["id"]).get(received_by_email_from or "")
            if address:
                extra["contact_email_sha256"] = portal.email_mark(address)
        elif outbox is not None and author.kind == rs.TEAM:
            outbox.fallback = await notifications.plan_fallback(db, engagement, ask, text_body, follow_up=False)
            if outbox.fallback.emails:
                try:  # refused before anything is stored or saved
                    await notifications.check_message_budget(db, engagement["org_id"], user.id,
                                                             len(outbox.fallback.emails))
                except notifications.NotificationError as exc:
                    raise HTTPException(status_code=exc.status, detail=exc.code, headers=exc.headers) from exc
                extra = {"message_emails_queued": len(outbox.fallback.emails)}
        via = replies.EMAIL if recorded else replies.PORTAL if author.kind == rs.CLIENT else None
        storage = _storage()
        try:
            for content, info in checked:
                stored.append(await run_in_threadpool(_store, storage, engagement, replies.new_file_id(), content, info))
            return await replies.add_reply(db, engagement, user, author, ask_id, body=text_body, files=stored, key=key,
                                           meta=_meta(request), via=via,
                                           recorded_by=user.id if recorded else None, audit_extra=extra)
        except BaseException:
            # Nothing was written for this reply (the transaction rolls back): do not leave its bytes behind.
            await run_in_threadpool(_discard, storage, [item.storage_key for item in stored])
            raise
    except (ReplyError, UploadRejected) as exc:
        raise _fail(exc) from exc


@router.delete("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}", response_model=dict[str, Any])
async def delete_reply(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    try:
        engagement = await _engagement(db, engagement_id, user, write=True)
        return await replies.delete_reply(db, engagement, user, ask_id, reply_id, meta=_meta(request))
    except ReplyError as exc:
        raise _fail(exc) from exc


# --- files -------------------------------------------------------------------------------------
def _path_of(storage: Any, engagement: dict[str, Any], storage_key: str) -> Path:
    """Runs in a worker thread. The file must sit in the engagement's organization's folder (SEC-001) and exist."""

    try:
        if not storage.is_owned_by(storage_key, str(engagement["org_id"])):
            raise ValueError("not this organization's file")
        path = storage.resolve_storage_uri(storage_key)
    except ValueError:
        raise ReplyError(404, "file_missing") from None
    if not path.is_file():
        raise ReplyError(404, "file_missing")
    return path


async def _served(db: AsyncSession, engagement_id: str, ask_id: str, reply_id: str, file_id: str, user: CurrentUser,
                  ) -> tuple[dict[str, Any], dict[str, Any], Path]:
    engagement = await _engagement(db, engagement_id, user, write=False)
    file = await replies.file_of(db, engagement, ask_id, reply_id, file_id)
    path = await run_in_threadpool(_path_of, _storage(), engagement, str(file["storage_key"]))
    return engagement, file, path


def _render_failed(exc: renderer.RenderError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=_REASON_CODES[exc.reason])


@router.get("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/download")
async def download_file(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    file_id: str,
    request: Request,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    try:
        engagement, file, path = await _served(db, engagement_id, ask_id, reply_id, file_id, user)
        await replies.audit_download(db, engagement, user, ask_id, file, meta=_meta(request))
    except ReplyError as exc:
        raise _fail(exc) from exc
    return await run_in_threadpool(renderer.download_response, path, file["file_name"])


@router.get("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/preview")
async def preview_file(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    file_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    try:
        _engagement_row, file, path = await _served(db, engagement_id, ask_id, reply_id, file_id, user)
        return await run_in_threadpool(renderer.preview_response, path, file["file_name"])
    except ReplyError as exc:
        raise _fail(exc) from exc
    except renderer.RenderError as exc:
        raise _render_failed(exc) from exc


@router.get("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/content")
async def file_content(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    file_id: str,
    response: Response,
    sheet: str | None = Query(None, max_length=300),
    cell: str | None = Query(None, max_length=40),
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """B-5: what a CSV, Excel, Word, text or email reply file holds, as the documents route gives it
    (``kind`` sheets or lines, ``truncated``; with ``sheet`` and ``cell`` a window around the cell and ``focus``).
    A PDF or an image has pages: 415. A view, like preview: not audited."""

    try:
        _engagement_row, file, path = await _served(db, engagement_id, ask_id, reply_id, file_id, user)
    except ReplyError as exc:
        raise _fail(exc) from exc

    def read() -> dict[str, Any]:
        if sheet is None and cell is None:
            return document_content(path, file.get("content_type"))
        return document_content_at(path, file.get("content_type"), sheet, cell)

    try:
        content = await run_in_threadpool(read)
    except FocusError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except UnsupportedContent as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except UnreadableContent as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    response.headers.update(renderer.NO_STORE)
    return content


@router.get("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/pages/{n}/image")
async def page_image(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    file_id: str,
    n: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    try:
        _engagement_row, file, path = await _served(db, engagement_id, ask_id, reply_id, file_id, user)
        if not n.isascii() or not n.isdigit() or len(n) > 6:
            raise renderer.RenderError(404, renderer.PAGE_NOT_FOUND)
        return await run_in_threadpool(renderer.page_image_response, path, file["file_name"], int(n))
    except ReplyError as exc:
        raise _fail(exc) from exc
    except renderer.RenderError as exc:
        raise _render_failed(exc) from exc
