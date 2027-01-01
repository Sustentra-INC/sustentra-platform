"""BE-8 - the client portal: the only routes a ``client`` user may call (besides ``/auth/me`` and ``/auth/logout``).

* GET  /v1/portal/engagements                                                                  the client's engagements
* GET  /v1/portal/engagements/{engagement_id}/requests                                          sent requests, by category
* GET  /v1/portal/engagements/{engagement_id}/requests/{ask_id}/thread                          the request and its replies
* POST /v1/portal/engagements/{engagement_id}/requests/{ask_id}/replies                         reply (multipart: ``body`` + 0-10 ``files``)
* GET  /v1/portal/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/download | preview | pages/{n}/image
* POST /v1/portal/engagements/{engagement_id}/uploads                                           a general upload (multipart ``files``; ``inquiry_line_id``)
* GET  /v1/portal/notifications                                                                 the client's own notifications (BE-10)
* POST /v1/portal/notifications/{notification_id}/read | /v1/portal/notifications/read-all      mark them read (BE-10)
* POST /v1/portal/engagements/{engagement_id}/done                                              the client's "Done" button (BE-8b)

Who may call: a ``client`` user with a live ``access = 'client'`` membership of the engagement in the path. Everyone
else (a team user, a client of another engagement, another org's client, an unknown id) gets 404. The membership is
read on every request (``engagement_guard``, and again in ``engagements._visible``), so a revoked client is refused on
the next call, live session or not.

The portal is the allow-list the rest of the API is not: these routes are marked ``allows_client`` (``core.auth``);
every other route refuses the role. Answers are built field by field in ``services/client_portal_service``; the portal
never reads comments, review decisions, values, calculations or another engagement. Replies reuse BE-6's flow
(``request_replies.create_reply``): its limits, validation, idempotency and cleanup, written as ``author_kind: client``.

Errors are ``{"detail": "<code>"}``. No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import json
import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.api import documents as documents_api
from backend.app.api import request_replies as rr
from backend.app.api.engagement_access import register_coded_errors
from backend.app.core.auth import CLIENT_REFUSED_DETAIL, CurrentUser, allows_client, get_current_user
from backend.app.core.config import get_settings
from backend.app.core.db import get_db_session, get_sessionmaker_dependency
from backend.app.services import client_portal_service as portal
from backend.app.services import document_audit
from backend.app.services import portal_inquiry_service as portal_inquiry
from backend.app.services import request_notification_service as notifications
from backend.app.services.client_portal_service import PortalError
from backend.app.services.otp_delivery import TaskEmailSender, get_task_email_sender
from backend.app.services.upload_validation import UploadRejected, refuses_macros

logger = logging.getLogger("sustentra.portal")
register_coded_errors(__name__)
router = APIRouter(prefix="/v1/portal", tags=["client-portal"])

MAX_UPLOAD_FILES = 10
MAX_DONE_BODY = 16 * 1024  # bytes: a 2000-character note is at most 8 KB in UTF-8


async def portal_user(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Only a client user is in the portal: anyone else (a team user, a provider admin) gets the 404 of a route
    that is not there."""

    if user.role != "client":
        raise HTTPException(status_code=404, detail=CLIENT_REFUSED_DETAIL)  # the role denial's code: see core.auth
    return user


async def _engagement(db: AsyncSession, engagement_id: str, user: CurrentUser, *, write: bool = False) -> dict[str, Any]:
    """The engagement, only if the client holds a live client membership of it (``engagements._visible`` applies the
    rule: 404 ``engagement_not_found`` otherwise), and, for a write, only while it is open (409)."""

    return await rr._engagement(db, engagement_id, user, write=write)


# --- reading -----------------------------------------------------------------------------------
@router.get("/engagements", response_model=dict[str, Any])
async def list_engagements(
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    return {"items": await portal.engagements_of(db, user)}


@router.get("/engagements/{engagement_id}/requests", response_model=dict[str, Any])
async def list_requests(
    engagement_id: str,
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _engagement(db, engagement_id, user)
    return {"engagementId": str(engagement["id"]), "groups": await portal.requests_of(db, engagement, user)}


@router.get("/engagements/{engagement_id}/requests/{ask_id}/thread", response_model=dict[str, Any])
async def get_thread(
    engagement_id: str,
    ask_id: str,
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _engagement(db, engagement_id, user)
    try:
        return await portal.thread_of(db, engagement, ask_id, user)
    except PortalError as exc:
        raise portal.http_error(exc) from exc


# --- reply -------------------------------------------------------------------------------------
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
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> dict[str, Any]:
    engagement = await _engagement(db, engagement_id, user, write=True)
    try:
        ask = await portal.sent_request_or_404(db, engagement, ask_id)  # a draft is not there for a client
        if ask.get("state") == "withdrawn":  # a resolved request still takes a reply (as for the team); a withdrawn one does not
            raise PortalError(409, "request_withdrawn")
        sent_files = [u for u in files or [] if u.filename or u.size]
        await _refuse_macros(sent_files, int(request.app.state.max_upload_bytes))
        replay = False
        if idempotency_key is not None:  # a replayed submit returns the earlier reply: no budget check, none used
            key = rr.replies.clean_idempotency_key(idempotency_key)
            await rr.replies.lock_submission(db, engagement, user, key)
            replay = await rr.replies.existing_reply(db, engagement, user, key, ask_id) is not None
        if sent_files and not replay:  # reply files share the client's 50-an-hour budget with general uploads
            await portal.check_upload_rate(db, user, len(sent_files))
    except PortalError as exc:
        raise portal.http_error(exc) from exc
    except rr.replies.ReplyError as exc:
        raise rr._fail(exc) from exc
    except UploadRejected as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    reply = await rr.create_reply(engagement_id, ask_id, request, response, body, files, idempotency_key, user, db)
    if response.status_code != 200:  # 200: a double submit, the reply that was already there
        meta = rr._meta(request)
        await portal.record_client_event(db, "client_reply_added", engagement, user, meta, {
            "ask_id": ask_id, "reply_id": reply["id"], "file_count": len(reply["files"])})
        emails = await portal.on_client_activity(db, engagement, user, kind="reply", ask_id=ask_id)
        notifications.schedule_emails(background, sessions, send_email, engagement["org_id"], emails)
    shown = portal.portal_reply(reply, user.id)
    assert shown is not None  # a reply that was just made is never deleted
    return shown


# --- files -------------------------------------------------------------------------------------
@router.get("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/download")
async def download_file(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    file_id: str,
    request: Request,
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    await _gate(db, engagement_id, ask_id, reply_id, user)
    return await rr.download_file(engagement_id, ask_id, reply_id, file_id, request, user, db)


@router.get("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/preview")
async def preview_file(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    file_id: str,
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    await _gate(db, engagement_id, ask_id, reply_id, user)
    return await rr.preview_file(engagement_id, ask_id, reply_id, file_id, user, db)


@router.get("/engagements/{engagement_id}/requests/{ask_id}/replies/{reply_id}/files/{file_id}/pages/{n}/image")
async def page_image(
    engagement_id: str,
    ask_id: str,
    reply_id: str,
    file_id: str,
    n: str,
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    await _gate(db, engagement_id, ask_id, reply_id, user)
    return await rr.page_image(engagement_id, ask_id, reply_id, file_id, n, user, db)


async def _refuse_macros(uploads: list[UploadFile], max_bytes: int) -> None:
    """A client may not send a macro-enabled Office file (415 ``unsupported_type``, as for an executable). Reads
    the part and rewinds it, so the normal checks and storage see it whole."""

    for upload in uploads:
        content = await upload.read(max_bytes + 1)  # never more than one byte past the limit in memory
        await upload.seek(0)
        if refuses_macros(upload.filename, content):
            raise UploadRejected(415, "unsupported_type")


async def _gate(db: AsyncSession, engagement_id: str, ask_id: str, reply_id: str, user: CurrentUser) -> None:
    """A file is served only through an engagement the client is on, a request that was sent, and a reply that is the
    team's or the client's own."""

    engagement = await _engagement(db, engagement_id, user)
    try:
        await portal.sent_request_or_404(db, engagement, ask_id)
        await portal.own_or_team_file(db, engagement, reply_id, user)
    except PortalError as exc:
        raise portal.http_error(exc) from exc


# --- a general upload --------------------------------------------------------------------------
def _store_document(engagement: dict[str, Any], user: CurrentUser, content: bytes, checked: Any,
                    client_upload_id: str | None) -> tuple[dict[str, Any], bool]:
    """Runs in a worker thread (the document stores are synchronous, and read the S1 scope bound for the request):
    one file becomes a document tagged ``uploaded_by_client`` (queued for reading later, once filed). Returns
    (the document, whether it was made now: False when another request stored this upload id meanwhile)."""

    service = documents_api.current_upload_service()
    engagement_id, org_id = str(engagement["id"]), str(engagement["org_id"])
    guard = (service.upload_guard(org_id=org_id, engagement_id=engagement_id, client_upload_id=client_upload_id)
             if client_upload_id else None)

    def store() -> tuple[dict[str, Any], bool]:
        if client_upload_id:
            existing = service.find_by_client_upload_id(
                engagement_id=engagement_id, org_id=org_id, client_upload_id=client_upload_id)
            if existing is not None:
                if existing.get("processing_status") == "failed":  # a discard that did not complete: not "uploaded"
                    raise RuntimeError("An earlier attempt at this upload failed and could not be set aside.")
                return existing, False  # the same upload id is the same upload: not a second copy
        document = service.upload_document(
            engagement_id=engagement_id, file_name=checked.file_name, content=content, mime_type=checked.content_type,
            document_role="source_evidence", uploaded_by=user.email, org_id=org_id,
            client_upload_id=client_upload_id, uploaded_by_client=True)
        document_audit.record_exact_copy(org_id, document, service.exact_copies(engagement_id))
        return document, True  # queued for reading only after its placement and audit row are written

    if guard is None:
        return store()
    with guard:
        return store()


def _earlier_upload(engagement: dict[str, Any], client_upload_id: str) -> dict[str, Any] | None:
    return documents_api.current_upload_service().find_by_client_upload_id(
        engagement_id=str(engagement["id"]), org_id=str(engagement["org_id"]), client_upload_id=client_upload_id)


def _is_whole(document: dict[str, Any]) -> bool:
    """Stored and not failed, so it only needs filing."""

    storage = documents_api.current_upload_service().storage_service
    return document.get("processing_status") != "failed" and storage.exists(str(document.get("storage_uri")))


def _discard_documents(documents: list[dict[str, Any]]) -> None:
    """Best effort, after a failed upload: remove the bytes of the files already stored in this request, and mark
    their records failed where the byte store cannot take a document's bytes away (the Postgres store removes
    only request-reply files). Never raises."""

    service = documents_api.current_upload_service()
    for document in documents:
        try:
            service.storage_service.delete_upload(str(document.get("storage_uri")))
        except Exception:
            logger.exception("portal upload: could not remove stored bytes of %s", document.get("document_id"))
        try:
            service.discard_upload(str(document["document_id"]))
        except Exception:
            logger.exception("portal upload: could not mark %s failed", document.get("document_id"))


def _upload_view(document: dict[str, Any], checked: Any) -> dict[str, Any]:
    return {"id": document["document_id"], "name": checked.file_name,  # as the client named it, not as stored
            "type": document.get("mime_type") or checked.content_type, "size": checked.size_bytes,
            "uploadedAt": document.get("uploaded_at"), "uploadedByClient": True}


@router.post("/engagements/{engagement_id}/uploads", response_model=dict[str, Any], status_code=201)
async def upload_documents(
    engagement_id: str,
    request: Request,
    background: BackgroundTasks,
    files: list[UploadFile] | None = File(None),
    client_upload_id: str | None = Form(None),
    inquiry_line_id: str | None = Form(None),
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> dict[str, Any]:
    engagement = await _engagement(db, engagement_id, user, write=True)
    try:
        upload_id = _upload_id(client_upload_id)
        uploads = [u for u in files or [] if u.filename or u.size]  # a browser's empty file part is no file
        if not uploads:
            raise PortalError(422, "no_files")
        if len(uploads) > MAX_UPLOAD_FILES:
            raise PortalError(422, "too_many_files")
        max_bytes = int(request.app.state.max_upload_bytes)
        checked = [await rr._checked(upload, max_bytes) for upload in uploads]  # all of them, before any is stored
        if any(refuses_macros(info.file_name, content) for content, info in checked):
            raise UploadRejected(415, "unsupported_type")
        await portal.check_upload_rate(db, user, len(checked))
        line = (await portal_inquiry.line_of(db, engagement, user, inquiry_line_id)  # before anything is stored
                if inquiry_line_id else None)
    except PortalError as exc:
        raise portal.http_error(exc) from exc
    except UploadRejected as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    items: list[dict[str, Any]] = []
    made: list[dict[str, Any]] = []
    names: dict[str, str] = {}  # document id -> the client's own file name
    for index, (content, info) in enumerate(checked):
        derived = str(uuid.uuid5(uuid.UUID(upload_id), str(index))) if upload_id else None
        try:
            # An upload id seen before is a repeat only if that attempt was filed. One that was stored and never filed
            # (the server stopped in between) is filed now; a failed one is set aside and the file stored again.
            # Two retries at once cannot both get here: ``check_upload_rate`` holds this client's lock to the commit.
            earlier = await run_in_threadpool(_earlier_upload, engagement, derived) if derived else None
            if earlier is not None and await portal.upload_is_filed(db, engagement, str(earlier["document_id"])):
                items.append(_upload_view(earlier, info))
                continue
            if earlier is not None and await run_in_threadpool(_is_whole, earlier):
                document, created = earlier, True
            else:
                if earlier is not None:
                    await run_in_threadpool(_discard_documents, [earlier])
                document, created = await run_in_threadpool(_store_document, engagement, user, content, info, derived)
        except ValueError as exc:  # the upload service refused it (a blank name after cleaning, ...)
            await run_in_threadpool(_discard_documents, made)
            raise HTTPException(status_code=422, detail="invalid_file") from exc
        except Exception as exc:  # the byte or record store failed: undo this request's files, answer 503
            logger.exception("portal upload failed after %d of %d files", len(made), len(checked))
            await run_in_threadpool(_discard_documents, made)
            raise HTTPException(status_code=503, detail="upload_failed") from exc
        if created:
            made.append(document)
            names[str(document["document_id"])] = info.file_name
        items.append(_upload_view(document, info))
    if made:  # a replayed upload id changes nothing: no second placement, no second event, no second hook
        try:
            for document in made:
                await portal.file_in_client_inbox(db, engagement, user, str(document["document_id"]))
            await portal.record_client_event(db, "client_upload", engagement, user, rr._meta(request), {
                "document_ids": [str(d["document_id"]) for d in made], "file_count": len(made),
                **({"inquiry_line_id": str(line["id"])} if line is not None else {})})
            if line is not None:
                await portal_inquiry.tie(db, engagement, user, line, names, rr._meta(request))
            emails = await portal.on_client_activity(db, engagement, user, kind="upload")
            if get_settings().s1_processing == "queued":  # the normal reading, last: nothing is read that is not filed
                for document in made:
                    await run_in_threadpool(documents_api._queue_first_read, document, user)
        except Exception as exc:  # the placement or the audit row failed: no document may stay without them
            logger.exception("portal upload: could not file or record %d documents", len(made))
            await run_in_threadpool(_discard_documents, made)
            raise HTTPException(status_code=503, detail="upload_failed") from exc
        notifications.schedule_emails(background, sessions, send_email, engagement["org_id"], emails)
    return {"items": items}


def _upload_id(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    try:
        return str(uuid.UUID(value.strip()))
    except ValueError:
        raise PortalError(422, "invalid_client_upload_id") from None


# --- notifications -----------------------------------------------------------------------------
def _notification_failed(exc: notifications.NotificationError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.code)


@router.get("/notifications", response_model=dict[str, Any])
async def list_notifications(
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """The client's own notifications, newest first, with the unread count (BE-10). Only those of engagements they
    still have access to."""

    return await notifications.client_notifications(db, user, unread_only=unread_only, limit=limit, offset=offset)


@router.post("/notifications/read-all", response_model=dict[str, Any])
async def read_all_notifications(
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    return {"updated": await notifications.client_mark_all_read(db, user)}


@router.post("/notifications/{notification_id}/read", response_model=dict[str, Any])
async def read_notification(
    notification_id: str,
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    try:
        return await notifications.client_mark_read(db, user, notification_id)
    except notifications.NotificationError as exc:
        raise _notification_failed(exc) from exc


# --- the "Done" button (BE-8b) -----------------------------------------------------------------
async def _json_body(request: Request) -> Any:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_DONE_BODY:
        raise HTTPException(status_code=413, detail="body_too_large")
    raw = b""
    async for chunk in request.stream():  # a chunked body has no Content-Length: stop reading at the cap
        raw += chunk
        if len(raw) > MAX_DONE_BODY:
            raise HTTPException(status_code=413, detail="body_too_large")
    if not raw.strip():
        return None
    if "json" not in request.headers.get("content-type", "").lower():
        raise HTTPException(status_code=415, detail="unsupported_type")
    try:
        return json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid_body") from None


def _done_note(body: Any) -> str | None:
    """The optional ``{note}``: no body, ``{}`` or a blank note is no note. Anything else wrong is a coded 422."""

    if body is None:
        return None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="invalid_body")
    note = body.get("note")
    if note is None:
        return None
    if not isinstance(note, str) or "\x00" in note:
        raise HTTPException(status_code=422, detail="invalid_note")
    if len(note) > portal.MAX_DONE_NOTE:
        raise HTTPException(status_code=422, detail="note_too_long")
    return note.strip() or None


@router.post("/engagements/{engagement_id}/done", response_model=dict[str, Any])
async def mark_done(
    engagement_id: str,
    request: Request,
    background: BackgroundTasks,
    user: CurrentUser = Depends(portal_user),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> dict[str, Any]:
    # The body is read here, not as a parameter: FastAPI parses a body parameter before the dependencies run, which
    # would answer a team user or an anonymous caller's malformed JSON with 422 instead of the denial.
    engagement = await _engagement(db, engagement_id, user, write=True)
    note = _done_note(await _json_body(request))
    shown, emails = await portal.mark_done(db, engagement, user, rr._meta(request), note)
    notifications.schedule_emails(background, sessions, send_email, engagement["org_id"], emails)
    return shown


# Every route here is the client's: mark them (the function the router serves is the one that is marked).
for _route in router.routes:
    allows_client(_route.endpoint)  # type: ignore[attr-defined]
