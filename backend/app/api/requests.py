"""MVP-86 (DB-010): evidence requests change only through these actions, which check the
request's state, number sent requests and record who acted.

* POST  /v1/engagements/{id}/requests                    raise a request (201), optionally under a ``category`` (BE-5); JSON, or (DA-2)
                                                         multipart ``payload`` (the same JSON, as a string) + 0-10 ``files``
                                                         with an ``Idempotency-Key`` header: the files are the request's
                                                         opening message (see ``request_reply_service``); a Methodology row ("Mark for client
                                                         follow-up") has at most one open request: asking again answers
                                                         the open one (200), never a second
* PATCH /v1/engagements/{id}/requests/{ask_id}           change its text while not yet sent
* POST  /v1/engagements/{id}/requests/send               send asks together as one numbered request
* POST  /v1/engagements/{id}/requests/{ask_id}/resolve
* POST  /v1/engagements/{id}/requests/{ask_id}/withdraw

The rules are in ``request_service``; a move they refuse answers 409 with a sentence for
the user and writes nothing. Requests stay in ``workpaper_items`` (kind ``ask``) with the
frontend's payload shape, so GET .../workpaper-items, the Excel export and the assistant
read them unchanged. Request numbers are the engagement's highest number plus one, taken
under a per-engagement advisory lock, so two people sending at once get different
numbers. Each action writes one audit event carrying ids and the request number, never
the request's text, reason, link or note.

All routes are s1_writer: another org's engagement answers 404, a provider_admin 403 and
an archived engagement 409. Bodies forbid unknown fields, so a client cannot set the
state, the numbers, the history or who raised a request.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import re
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request, Response
from fastapi.routing import APIRoute
from starlette.routing import Match
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from starlette.datastructures import UploadFile as StarletteUploadFile
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.api import request_replies as rr
from backend.app.api.engagements import require_open_engagement
from backend.app.api.request_categories import valid_category
from backend.app.api.s1_access import s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session, get_sessionmaker_dependency
from backend.app.services.calculation_lines import LINE_KEY
from backend.app.services import methodology_review, request_conclusion, request_list_service, request_service
from backend.app.services import workpaper_item_service
from backend.app.services import request_reply_service as replies
from backend.app.services.upload_validation import UploadRejected
from backend.app.services import request_notification_service as notifications
from backend.app.services.audit_log import write_audit_event
from backend.app.services.otp_delivery import TaskEmailSender, get_task_email_sender
from backend.app.services.request_service import RequestConflict, RequestInvalid
from backend.app.services.workpaper_item_service import ITEM_KEY, MAX_PAYLOAD_BYTES

router = APIRouter(prefix="/v1", tags=["requests"])

KIND = "ask"
_NOT_FOUND = HTTPException(status_code=404, detail="Request not found.")


def _item_key(value: str) -> str:
    if not ITEM_KEY.match(value):
        raise ValueError("letters, digits and : . _ - only (max 200)")
    return value


def whole_number(value: Any) -> Any:
    """``Literal[1, 3, 7]`` alone would take ``true`` and ``1.0`` for 1."""

    if value is not None and type(value) is not int:
        raise ValueError("must be a whole number")
    return value


async def refuse_unstorable_text(request: Request) -> None:
    """422 for text that cannot be stored or even echoed back: half of an emoji (a lone surrogate) or a NUL, anywhere
    in the JSON body. Runs as a route dependency, so it answers before FastAPI's own validation error, which would
    repeat the broken text and fail with 500. The answer has the shape of a validation error and repeats nothing."""

    try:
        body = await request.json() if await request.body() else None
    except ValueError:
        return  # not JSON: FastAPI's own refusal
    waiting = [body]
    while waiting:
        value = waiting.pop()
        if isinstance(value, dict):
            waiting.extend(value.keys())
            waiting.extend(value.values())
        elif isinstance(value, list):
            waiting.extend(value)
        elif isinstance(value, str) and (chr(0) in value or any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)):
            raise HTTPException(status_code=422, detail=[{
                "type": "string_unicode", "loc": ["body"],
                "msg": "Input should be a valid string, unable to parse raw data as a unicode string"}])


AskId = Annotated[str, AfterValidator(_item_key)]
RequestType = Literal["missing_document", "replace_document", "missing_data", "clarify", "confirm_or_restate"]
# ``requests_tab``: a free-text request raised from the Requests tab itself, with no document or value behind it.
AskOrigin = Literal["workspace_document", "review_value", "expected_item", "data_point", "methodology_row",
                    "requests_tab", "calculation_line", "inquiry"]
# Text a person writes: surrounding spaces removed; the required ones must not be blank.
WhatIsNeeded = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
ItemLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Ref = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# A calculation input's id, e.g. "activity.total/<row>", "ef.CO2", "gwp.CH4", "ef.CO2#natural-gas.scf" (one part of a
# line): never free text (it is audited).
INPUT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._/#\-]{0,299}$")


class AskSourceIn(_Body):
    origin: AskOrigin
    documentId: Ref | None = None
    fieldKey: Ref | None = None
    itemLabel: ItemLabel
    facilityName: Short | None = None
    period: Short | None = None
    sourcePage: Annotated[int, Field(ge=1)] | None = None
    arrival: Short | None = None
    # PRO-109: ``calculation_line`` only. The line the request was raised from (its key, as in the calculation-lines
    # routes) and, optionally, the one input of that line (its input id).
    lineKey: Ref | None = None
    inputId: Ref | None = None

    @model_validator(mode="after")
    def _calculation_line(self) -> "AskSourceIn":
        if self.origin == "calculation_line":
            if not self.lineKey or not LINE_KEY.fullmatch(self.lineKey):
                raise ValueError("lineKey: a calculation line's key is required (letters, digits and : . _ - only).")
        elif self.lineKey is not None or self.inputId is not None:
            raise ValueError("lineKey and inputId are for origin calculation_line only.")
        if self.inputId is not None and not INPUT_ID.fullmatch(self.inputId):
            raise ValueError("inputId: an input id (letters, digits and : . _ / # - only, max 300).")
        return self


class RequestCreate(_Body):
    id: AskId
    type: RequestType
    whatIsNeeded: WhatIsNeeded
    source: AskSourceIn
    linkedFromAskId: AskId | None = None
    # The node of the Requests tree to file it under (validated against the tree); none: its default, worked out when read.
    category: str | None = None  # checked by ``valid_category`` (422 ``invalid_category``), not by the schema
    # BE-10: team users the request is assigned to, and Setup client contacts it is tagged to (both optional).
    assignees: list[Annotated[str, StringConstraints(max_length=64)]] | None = Field(default=None, max_length=200)
    client_contacts: list[Annotated[str, StringConstraints(max_length=200)]] | None = Field(default=None, max_length=200)


class RequestEdit(_Body):
    whatIsNeeded: WhatIsNeeded


class SendRecipient(_Body):
    """R-5: a Setup client contact to email, by id or by the address Setup holds for it (never a free address)."""

    contactId: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)] | None = None

    @field_validator("email")
    @classmethod
    def _one_line(cls, value: str | None) -> str | None:
        if value is not None and any(ch in value for ch in "\r\n\t,;<>"):
            raise ValueError("one address only")
        return value

    @model_validator(mode="after")
    def _named(self) -> "SendRecipient":
        if self.contactId is None and self.email is None:
            raise ValueError("contactId or email is required")
        return self


class RequestSend(_Body):
    askIds: list[AskId] = Field(min_length=1, max_length=200)
    lineNumbers: dict[str, StrictInt] | None = None
    # R-5 (all optional): the message as the sender edited it. Kept on every request of the send and emailed to the
    # recipients (Setup client contacts) through the notification pipeline.
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                              max_length=notifications.MAX_SUBJECT)] | None = None
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                           max_length=notifications.MAX_MESSAGE)] | None = None
    recipients: list[SendRecipient] | None = Field(default=None, max_length=notifications.MAX_RECIPIENTS)
    # The auditor's own reminder on every request of the send: 3 days when left out, null for off. Emails nobody.
    reminderDays: Annotated[Literal[1, 3, 7] | None, BeforeValidator(whole_number)] = (
        request_list_service.DEFAULT_REMINDER_DAYS)
    # The contacts checked in "To" when nothing is emailed from here ("Record as sent", "Open in mail"): kept as who the
    # request was sent to. Nobody is tagged or emailed by it.
    sentTo: list[str] | None = Field(default=None, max_length=notifications.MAX_RECIPIENTS)
    # One request that is already with the client, sent once more. Asked for by name: a double-clicked send stays refused.
    again: bool = False
    # Send again only: the latest activity the sender's page shows on the request (its ``lastActivityAt``). A client
    # reply newer than this means the page is out of date, and nothing is sent.
    seenActivityAt: Annotated[str, StringConstraints(max_length=40)] | None = None

    @field_validator("askIds")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("each request may appear only once")
        return value


class RequestResolve(_Body):
    link: Long | None = None
    note: Long | None = None

    @field_validator("link", "note")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("note")
    @classmethod
    def _unseen_is_none(cls, value: str | None) -> str | None:
        return value if value and request_conclusion.has_visible_text(value) else None


class RequestWithdraw(_Body):
    reason: Reason


class EmailRecipientOut(BaseModel):
    contact_id: str
    name: str | None = None
    kind: Literal["message", "notice"]  # message: the sender's own subject and body; notice: the standard BE-10 notice
    status: Literal["queued", "no_address"]
    portal_access: bool


class EmailOutcome(BaseModel):
    """Whether an email was queued for one request of the send. ``queued`` is true only when at least one email was
    handed to the sender (it is delivered after the response; a failure shows in the activity log)."""

    ask_id: str
    queued: bool
    reason: Literal["no_recipients", "no_address", "no_portal_access"] | None = None
    recipients: list[EmailRecipientOut] = []


class SentRequest(BaseModel):
    requestNumber: int
    sentAt: str
    askIds: list[str]
    asks: list[dict[str, Any]]
    unreached_ask_ids: list[str] = []  # sent, but nobody to notify (see ``warning``); empty when everyone is reachable
    warning: str | None = None
    emails_queued: int = 0  # R-5: emails handed to the sender for this send (0: nothing was emailed)
    email_results: list[EmailOutcome] = []  # R-5: per request, in askIds order


@contextmanager
def _rules() -> Iterator[None]:
    """Turn a refused move into 409 and malformed input into 422."""

    try:
        yield
    except RequestConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RequestInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _now() -> datetime:
    return datetime.now(UTC)


async def _locked(db: AsyncSession, engagement: dict[str, Any], ask_id: str) -> dict[str, Any]:
    """The request's payload, locked until the transaction ends (404 if there is none)."""

    if not ITEM_KEY.match(ask_id):
        raise _NOT_FOUND
    rows = await workpaper_item_service.get_items(db, engagement["id"], KIND, [ask_id], for_update=True)
    if not rows:
        raise _NOT_FOUND
    return rows[0]["payload"]


async def _save(
    db: AsyncSession, engagement: dict[str, Any], ask_id: str, ask: dict[str, Any], user: CurrentUser, *,
    status_only: bool = False,
) -> dict[str, Any]:
    """``status_only``: Close, Withdraw and Reopen are saved whatever the request's size, so that messages kept on it
    can never stop it being ended. What they add is bounded by their own fields."""

    if not status_only and workpaper_item_service.payload_size(ask) > MAX_PAYLOAD_BYTES:
        raise HTTPException(
            status_code=422,
            detail="This request's history is too long to record another change. "
                   "Withdraw it and add a new request instead.",
        )
    row = await workpaper_item_service.update_payload(db, engagement["id"], KIND, ask_id, ask, user.id)
    return row["payload"]


async def _audit(
    db: AsyncSession,
    request: Request,
    user: CurrentUser,
    engagement: dict[str, Any],
    event_type: str,
    metadata: dict[str, Any],
) -> None:
    await write_audit_event(
        db,
        event_type,
        org_id=engagement["org_id"],
        actor_user_id=user.id,
        actor_role=user.role,
        target_type="engagement",
        target_id=str(engagement["id"]),
        request_id=getattr(request.state, "request_id", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        metadata=metadata,  # ids and numbers only, never the request's text
    )


_METHODOLOGY_OPEN = (request_service.NOT_YET_SENT, request_service.REQUESTED)
_ASK_METH_PREFIX = "ASK-METH-"  # request ids the server makes for a Methodology follow-up; a client may not send one
_ASK_INQ_PREFIX = "ASK-INQ-"  # and for the draft an Inquiry gap becomes
_UNSAFE_KEY = re.compile(r"[^A-Za-z0-9:._-]")


def _methodology_base(field_id: str) -> str:
    return "ASK-METH-" + _UNSAFE_KEY.sub("_", field_id)[:150]


async def _methodology_row_or_404(db: AsyncSession, engagement: dict[str, Any], field_id: str, *,
                                  reopening: bool = False) -> None:
    if reopening and methodology_review.is_legacy_box_request_key(field_id):
        return  # a request filed on the old combined factors box can be reopened, not made again
    if field_id.startswith(methodology_review.BOX_REQUEST_PREFIX):
        # A request on a whole box (PRO-31): ``box:<box id>``, any box of the page. Nothing is stored on a box, so there
        # is no row to look for.
        if methodology_review.box_of_request_key(field_id) is None:
            raise HTTPException(status_code=404, detail={
                "code": "box_not_found", "message": "That section isn't on the Methodology Review screen."})
        return
    if methodology_review.catalog_field(field_id) is None:
        # Not one of the fixed rows: it must be a row stored on THIS engagement and not removed (an entity, a factor
        # source or a GWP set that was added by the reviewer or found by Claude).
        stored = (await workpaper_item_service.get_items(db, engagement["id"], methodology_review.KIND, [field_id])
                  if methodology_review.row_field(field_id) is not None else [])
        if not stored or stored[0]["payload"].get("removed"):
            raise HTTPException(status_code=404, detail="That Methodology row is not on this engagement.")


async def _lock_methodology_row(db: AsyncSession, engagement: dict[str, Any], field_id: str) -> None:
    """One open request per Methodology row, also under concurrency: "mark for follow-up" and "reopen" both take this
    transaction-scoped lock before they look at the row's other requests, so they run one after the other."""

    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                     {"key": f"{engagement['id']}:ask-meth:{field_id}"})


async def _methodology_follow_up(
    db: AsyncSession, request: Request, response: Response, user: CurrentUser, engagement: dict[str, Any],
    body: RequestCreate, has_files: bool = False,
) -> dict[str, Any]:
    """"Mark for client follow-up" on a Methodology row: one open request per row. The request's id is made from
    the row's id (the one in the body is not used), so two clicks, two tabs or a retry meet on the same key and the
    second gets the first's request back (200) instead of a second one. A request that was resolved or withdrawn
    is closed: asking again starts a new one under the next key. A key held by another row's request (``foo``'s
    second is ``ASK-METH-foo-2``, the same as the first of a row called ``foo-2``) is skipped, never shared."""

    field_id = (body.source.fieldKey or "").strip()
    if not ITEM_KEY.match(field_id):
        raise HTTPException(status_code=422, detail="Choose a Methodology row to follow up on.")
    await _methodology_row_or_404(db, engagement, field_id)
    await _lock_methodology_row(db, engagement, field_id)  # a reopen of this row's requests meets us here
    base = _methodology_base(field_id)
    for number in range(1, 200):
        key = base if number == 1 else f"{base}-{number}"
        for _ in range(2):  # the second pass reads a row another request put under this key a moment ago
            rows = await workpaper_item_service.get_items(db, engagement["id"], KIND, [key])
            if rows:
                held_by = rows[0]["payload"].get("source") or {}
                if held_by.get("origin") != "methodology_row" or (held_by.get("fieldKey") or "").strip() != field_id:
                    break  # another row's request holds this key (row "foo-2"'s first is "foo"'s second): next key
                if rows[0]["payload"].get("state") in _METHODOLOGY_OPEN:
                    response.status_code = 200
                    return await _honour_category(db, request, user, engagement, key, body.category)
                break  # closed: the next key
            ask = request_service.new_ask(key, body.model_dump(), request_service.actor_of(user), _now())
            row = await workpaper_item_service.insert_item(
                db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind=KIND, item_key=key,
                payload=ask, user_id=user.id)
            if row is not None:
                await _audit(db, request, user, engagement, "request_created", {
                    "ask_id": key, "type": body.type, "origin": body.source.origin, "follow_up_of": None,
                    **({"category": body.category} if body.category else {}),
                    **({"has_files": True} if has_files else {})})
                return row["payload"]
    raise HTTPException(status_code=409, detail="This row has too many earlier requests to start another.")


async def _honour_category(db: AsyncSession, request: Request, user: CurrentUser, engagement: dict[str, Any],
                           key: str, category: str | None) -> dict[str, Any]:
    """The open request a repeated follow-up answers with. A ``category`` in the repeat is honoured: the request is filed
    there (audited as a move), never silently ignored."""

    rows = await workpaper_item_service.get_items(db, engagement["id"], KIND, [key], for_update=True)
    ask = rows[0]["payload"]
    if category is None or ask.get("category") == category:
        return ask
    moved = {**ask, "category": category}
    if workpaper_item_service.payload_size(moved) > MAX_PAYLOAD_BYTES:
        raise HTTPException(status_code=422, detail="request_too_large")
    row = await workpaper_item_service.update_payload(db, engagement["id"], KIND, key, moved, user.id)
    await _audit(db, request, user, engagement, "request_moved", {
        "ask_id": key, "from": ask.get("category"), "to": category, "request_number": request_service.request_number(ask)})
    return row["payload"]


async def _tell_assignees(db: AsyncSession, engagement: dict[str, Any], ask: dict[str, Any], user: CurrentUser,
                          background: BackgroundTasks, sessions: async_sessionmaker[AsyncSession],
                          send_email: TaskEmailSender) -> None:
    """BE-10: a request created with assignees tells each of them (never the person who made it)."""

    emails = await notifications.notify_assigned(db, engagement, ask, notifications.assignees_of(ask), user)
    notifications.schedule_emails(background, sessions, send_email, engagement["org_id"], emails)


class MultipartOnlyRoute(APIRoute):
    """Matches only a ``multipart/form-data`` request, so the JSON route beside it (same path) is untouched: JSON
    create keeps FastAPI's own body parsing and its exact 422 bodies."""

    def matches(self, scope: MutableMapping[str, Any]) -> tuple[Match, MutableMapping[str, Any]]:
        match, child = super().matches(scope)
        if match == Match.FULL:
            headers = dict(scope.get("headers") or [])
            media = headers.get(b"content-type", b"").decode("latin-1").split(";", 1)[0].strip().lower()
            if media != "multipart/form-data":
                return Match.NONE, {}
        return match, child


files_router = APIRouter(prefix="/v1", tags=["requests"], route_class=MultipartOnlyRoute)


def _create_openapi() -> dict[str, Any]:
    return {"requestBody": {"required": True, "content": {
        "application/json": {"schema": RequestCreate.model_json_schema()},
        "multipart/form-data": {"schema": {"type": "object", "required": ["payload"], "properties": {
            "payload": {"type": "string", "description": "the JSON body, as a string"},
            "files": {"type": "array", "maxItems": replies.MAX_FILES, "items": {"type": "string", "format": "binary"}},
        }}}}}}


def _revalidate(exc: ValidationError) -> RequestValidationError:
    """The same 422 body FastAPI sends for a JSON body (every ``loc`` starts with ``body``)."""

    return RequestValidationError([{**e, "loc": ("body", *e["loc"])} for e in exc.errors(include_url=False)])


def _read_form(form: Any) -> tuple[RequestCreate, list[Any]]:
    """The multipart create's ``payload`` (the JSON body as a string) and its files (0-10)."""

    payload = form.get("payload")
    if not isinstance(payload, str) or not payload.strip():
        raise HTTPException(status_code=422, detail="payload_required")
    if set(form.keys()) - {"payload", "files"}:
        raise HTTPException(status_code=422, detail="unknown_form_field")
    try:
        body = RequestCreate.model_validate_json(payload)
    except ValidationError as exc:
        raise _revalidate(exc) from exc
    # A browser sends an empty file part for an empty file input: that is no file. A text where a file should be is
    # a mistake of the client.
    parts = form.getlist("files")
    if any(not isinstance(part, StarletteUploadFile) and part != "" for part in parts):
        raise HTTPException(status_code=422, detail="invalid_files")
    uploads = [part for part in parts if isinstance(part, StarletteUploadFile) and (part.filename or part.size)]
    if len(uploads) > replies.MAX_FILES:
        raise HTTPException(status_code=422, detail="too_many_files")
    return body, uploads


async def _opening_files(db: AsyncSession, request: Request, user: CurrentUser, engagement: dict[str, Any],
                         ask: dict[str, Any], key: str | None, checked: list[Any]) -> dict[str, Any]:
    """Store the checked files and write the request's opening message (one reply row, ``opening``). Bytes that end
    up unreferenced (the transaction rolls back) are removed. Known limit, as for replies: bytes are also left behind
    if the commit itself fails after this returns."""

    stored: list[replies.StoredFile] = []
    storage = rr._storage()
    try:
        for content, info in checked:
            stored.append(await run_in_threadpool(rr._store, storage, engagement, replies.new_file_id(), content, info))
        author = replies.author_for(user, engagement)
        return await replies.add_reply(db, engagement, user, author, str(ask["id"]), body="", files=stored,
                                       key=key, meta=rr._meta(request), opening=True)
    except BaseException:
        await run_in_threadpool(rr._discard, storage, [item.storage_key for item in stored])
        raise


def _methodology_ask_belongs(ask: dict[str, Any], body: RequestCreate) -> bool:
    """Does the stored ``ask`` follow up the Methodology row this create is about? Decided from what the request
    records (its origin and ``source.fieldKey``), never by parsing its id."""

    source = ask.get("source")
    return (isinstance(source, dict) and source.get("origin") == "methodology_row"
            and str(source.get("fieldKey") or "").strip() == (body.source.fieldKey or "").strip())


@files_router.post("/engagements/{engagement_id}/requests", status_code=201, response_model=dict[str, Any],
                   include_in_schema=False)
async def create_request_with_files(
    request: Request,
    response: Response,
    background: BackgroundTasks,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> dict[str, Any]:
    """DA-2: ``multipart/form-data`` create: ``payload`` + 0-10 ``files`` (the JSON route is ``create_request``)."""

    try:
        key = replies.clean_idempotency_key(request.headers.get("Idempotency-Key"))
    except replies.ReplyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    form = await request.form()
    try:
        body, uploads = _read_form(form)
        checked: list[Any] = []
        try:
            if uploads:
                await replies.lock_submission(db, engagement, user, key)
                again = await replies.existing_opening(db, engagement, user, key)
                if again is not None:  # a double submit: the request that is already there
                    ask = await replies.load_ask(db, engagement, again["askId"])
                    same = (_methodology_ask_belongs(ask, body) if body.source.origin == "methodology_row"
                            else again["askId"] == body.id)
                    if not same:
                        raise replies.ReplyError(409, "idempotency_key_reused")
                    response.status_code = 200
                    return {**ask, "openingReply": again}
                max_bytes = int(request.app.state.max_upload_bytes)
                checked = [await rr._checked(upload, max_bytes) for upload in uploads]  # all, before any is stored
        except (replies.ReplyError, UploadRejected) as exc:
            raise rr._fail(exc) from exc
        made = await _create(db, request, response, background, user, engagement, body, sessions, send_email,
                             has_files=bool(checked))
        if not checked:
            return made
        try:
            opening = await _opening_files(db, request, user, engagement, made, key, checked)
        except replies.ReplyError as exc:
            raise rr._fail(exc) from exc
        return {**made, "openingReply": opening}
    finally:
        await form.close()


@router.post("/engagements/{engagement_id}/requests", status_code=201, response_model=dict[str, Any],
             openapi_extra=_create_openapi())
async def create_request(
    body: RequestCreate,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> dict[str, Any]:
    return await _create(db, request, response, background, user, engagement, body, sessions, send_email,
                         has_files=False)


async def _create(
    db: AsyncSession, request: Request, response: Response, background: BackgroundTasks, user: CurrentUser,
    engagement: dict[str, Any], body: RequestCreate, sessions: async_sessionmaker[AsyncSession],
    send_email: TaskEmailSender, *, has_files: bool,
) -> dict[str, Any]:
    if body.category is not None:
        valid_category(engagement, body.category)
    try:
        people = await notifications.validate_people(db, engagement, body.assignees, body.client_contacts)
    except notifications.NotificationError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    body = body.model_copy(update={"assignees": people[0], "client_contacts": people[1]})
    if body.source.origin == "methodology_row":
        made = await _methodology_follow_up(db, request, response, user, engagement, body, has_files)
        if has_files and response.status_code == 200:  # the open request answers: the files would be lost
            raise HTTPException(status_code=409, detail="request_already_open")
        if response.status_code != 200:  # a new request (200: the open one, whose people are not touched)
            await _tell_assignees(db, engagement, made, user, background, sessions, send_email)
        return made
    if body.id.startswith((_ASK_METH_PREFIX, _ASK_INQ_PREFIX)):  # the server's own keys: a client id here could take a row's key
        raise HTTPException(status_code=422, detail="reserved_request_id")
    if body.linkedFromAskId is not None:
        rows = await workpaper_item_service.get_items(db, engagement["id"], KIND, [body.linkedFromAskId])
        with _rules():
            request_service.check_follow_up(rows[0]["payload"] if rows else None)
    ask = request_service.new_ask(body.id, body.model_dump(), request_service.actor_of(user), _now())
    row = await workpaper_item_service.insert_item(
        db,
        org_id=engagement["org_id"],
        engagement_id=engagement["id"],
        kind=KIND,
        item_key=body.id,
        payload=ask,
        user_id=user.id,
    )
    if row is None:
        raise HTTPException(status_code=409, detail="A request with this id already exists.")
    await _audit(db, request, user, engagement, "request_created", {
        "ask_id": body.id,
        "type": body.type,
        "origin": body.source.origin,
        **({"line_key": body.source.lineKey, **({"input_id": body.source.inputId} if body.source.inputId else {})}
           if body.source.origin == "calculation_line" else {}),  # ids only
        "follow_up_of": body.linkedFromAskId,
        **({"category": body.category} if body.category else {}),  # the node it was filed under, when one was given
        **({"has_files": True} if has_files else {}),
    })
    await _tell_assignees(db, engagement, row["payload"], user, background, sessions, send_email)
    return row["payload"]


@router.post("/engagements/{engagement_id}/requests/send", response_model=SentRequest)
async def send_requests(
    body: RequestSend,
    request: Request,
    background: BackgroundTasks,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> SentRequest:
    # The numbering lock first, then the rows in key order: see lock_request_numbers.
    await workpaper_item_service.lock_request_numbers(db, engagement["id"])
    rows = await workpaper_item_service.get_items(db, engagement["id"], KIND, body.askIds, for_update=True)
    found = {row["item_key"]: row["payload"] for row in rows}
    missing = [ask_id for ask_id in body.askIds if ask_id not in found]
    if missing:
        raise HTTPException(
            status_code=404,
            detail=f"There is no request '{missing[0]}' in this engagement, so nothing was sent. "
                   "Reload the page to see the current requests.",
        )
    try:
        message_to = await notifications.resolve_recipients(
            db, engagement, [(r.contactId, r.email) for r in body.recipients or []])
        sent_to = message_to or await notifications.resolve_recipients(
            db, engagement, [(contact_id, None) for contact_id in body.sentTo or []])
    except notifications.NotificationError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    if (body.subject is not None or body.body is not None) and not message_to:
        # typed text with nobody to send it to would be kept but never emailed: refuse rather than mislead
        raise HTTPException(status_code=422, detail="recipients_required")
    try:
        await notifications.check_message_budget(db, engagement["org_id"], user.id,
                                                 sum(1 for r in message_to if r.email))
    except notifications.NotificationError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code, headers=exc.headers) from exc
    if body.again and len(body.askIds) != 1:
        raise HTTPException(status_code=422, detail="one_request_at_a_time")
    kept_number = request_service.request_number(found[body.askIds[0]]) if body.again else None
    number = kept_number if kept_number is not None else await workpaper_item_service.next_request_number(
        db, engagement["id"])
    if body.again and body.seenActivityAt is not None:  # the row is locked: no reply can arrive between here and the send
        act = (await replies.activity(db, engagement["id"], body.askIds)).get(body.askIds[0])
        if act and any(kind == request_service.CLIENT and at > body.seenActivityAt for at, kind in act.moves):
            raise HTTPException(status_code=409, detail="Reload the page to see the current requests.")
    now = _now()
    with _rules():
        if body.again:
            ask_id = body.askIds[0]
            again = request_service.send_again(found[ask_id], request_service.actor_of(user), now)
            sent = {ask_id: {"lineNumber": 1, **again, "requestNumber": number}}
        else:
            sent = request_service.send(
                {ask_id: found[ask_id] for ask_id in body.askIds},
                number,
                body.lineNumbers,
                request_service.actor_of(user),
                now,
            )
    reminder = request_list_service.reminder(body.reminderDays, request_service.actor_of(user), now)
    if not body.again or "reminderDays" in body.model_fields_set:  # sending again keeps the request's own setting
        sent = {ask_id: {**ask, "reminder": reminder} for ask_id, ask in sent.items()}
    # R-5: every request keeps the message it was first sent with, and the contacts written to are tagged on it (so they
    # see it in the portal once they have access). Each later send is kept in ``sends``.
    kept = notifications.stored_message(body.subject, body.body, message_to)
    message = {**(kept or {}), "sentAt": request_service.stamp(now)}
    for ask_id, ask in sent.items():
        if body.again:
            before = ask.get("sends") or [ask.get("sentMessage")
                                          or {"sentAt": request_service.first_event(ask, "sent")}]
            sent[ask_id] = ask = {**ask, "sends": [*before, message]}
        if kept is not None or message_to:
            tagged = list(dict.fromkeys([*notifications.contacts_of(ask), *(r.contact_id for r in message_to)]))
            sent[ask_id] = {**ask, "client_contacts": tagged,
                            "sentMessage": (ask.get("sentMessage") if body.again else None) or message}
    # Who gets the later emails: only the contacts last written to, or named by "Record as sent". An empty ``sentTo``
    # on a first send says nobody was ticked, so nobody tagged is emailed later either.
    named = [r.contact_id for r in sent_to]
    if named or (body.sentTo is not None and not body.again):
        sent = {ask_id: {**ask, "emailContacts": named} for ask_id, ask in sent.items()}
    elif not body.again:
        sent = {ask_id: {k: v for k, v in ask.items() if k != "emailContacts"} for ask_id, ask in sent.items()}
    if sent_to:
        kept_names = [{"contactId": r.contact_id, "name": r.name} for r in sent_to]
        sent = {ask_id: {**ask, "sentTo": kept_names} for ask_id, ask in sent.items()}
    elif not body.again:  # sent to nobody in particular: never show the people of an earlier, unsent state
        sent = {ask_id: {k: v for k, v in ask.items() if k != "sentTo"} for ask_id, ask in sent.items()}
    asks = [await _save(db, engagement, ask_id, ask, user) for ask_id, ask in sent.items()]
    # BE-10: only the contacts picked in the send window are emailed, one email however many requests. On a first send
    # anyone else tagged is told in the app only; sending again tells the picked contacts alone. "Record as sent" (nobody
    # to write to) emails nobody.
    picked = [r.contact_id for r in message_to] if message_to else None
    notices = await notifications.notify_sent(db, engagement, asks, only=picked, email=bool(message_to))
    if picked is not None and not body.again:
        for ask in asks:
            others = [c for c in notifications.contacts_of(ask) if c not in picked]
            await notifications.notify_sent(db, engagement, [ask], only=others, email=False)
    messages, notices = notifications.message_emails(engagement, asks, message_to, body.subject, body.body, notices,
                                                         await notifications.org_name_of(db, engagement["org_id"]))
    results = [await _email_outcome(db, engagement, ask, message_to, picked) for ask in asks]
    queued = len(messages) + len(notices)
    await _audit(db, request, user, engagement, "request_sent", {
        "request_number": number,
        "ask_ids": body.askIds,
        "count": len(body.askIds),
        # R-5: ids and counts only, never the subject, the text or an address
        **({"message_kept": True, "recipient_contact_ids": [r.contact_id for r in message_to],
            "message_emails_queued": len(messages), "emails_queued": queued} if kept is not None else {}),
    })
    notifications.schedule_emails(background, sessions, send_email, engagement["org_id"], notices)
    notifications.schedule_message_emails(
        background, sessions, send_email, engagement["org_id"], engagement["id"], user, number, messages,
        {"request_id": getattr(request.state, "request_id", None),
         "ip_address": request.client.host if request.client else None,
         "user_agent": request.headers.get("user-agent")})
    unreached = [
        ask_id for ask_id, outcome, ask in zip(body.askIds, results, asks, strict=True)
        if not outcome.queued and not await notifications.has_recipient(db, engagement, ask)
    ]
    warnings: list[str] = []
    if unreached:
        count = len(unreached)
        warnings.append(f"{count} request{'s have' if count != 1 else ' has'} nobody to notify: "
                        "no client contact with portal access and no assignee")
    silent = [r.name or "a contact" for r in message_to if r.email is None and not r.portal_access]
    if silent:
        warnings.append("Nothing was emailed to " + ", ".join(silent) + ": no email address on file in Setup")
    standard = [r.name or "a contact" for r in message_to if r.email is None and r.portal_access]
    if standard:
        warnings.append("No email address in Setup for " + ", ".join(standard)
                        + ", so they got the standard notice at their portal account, not your message")
    return SentRequest(requestNumber=number, sentAt=request_service.stamp(now), askIds=body.askIds, asks=asks,
                       unreached_ask_ids=unreached, warning="; ".join(warnings) or None, emails_queued=queued,
                       email_results=results)


async def _email_outcome(db: AsyncSession, engagement: dict[str, Any], ask: dict[str, Any],
                         message_to: list[notifications.MessageRecipient], picked: list[str] | None) -> EmailOutcome:
    """What was queued for this request: the sender's message to the recipients with an address, and the standard
    notice to the tagged contacts with portal access that were not written to (a contact is never emailed twice).
    ``picked``: the contacts picked in the send window, the only ones emailed. Nobody to write to: nothing is queued."""

    out = [EmailRecipientOut(contact_id=r.contact_id, name=r.name or None, kind="message",
                             status="queued" if r.email else "no_address", portal_access=r.portal_access)
           for r in message_to]
    # a contact whose message could not go (no address) but who has portal access still got the standard notice
    written = {r.contact_id for r in message_to if r.email}
    names = notifications.contact_names(engagement)
    told = (notifications.contacts_of(ask) if picked is None else picked) if message_to else []
    for person in await notifications.client_users(db, engagement, told):
        if person["contact_id"] not in written:
            out.append(EmailRecipientOut(contact_id=person["contact_id"], name=names.get(person["contact_id"]) or None,
                                         kind="notice", status="queued", portal_access=True))
    tagged = notifications.contacts_of(ask)
    queued = any(r.status == "queued" for r in out)
    reason: Literal["no_recipients", "no_address", "no_portal_access"] | None = None
    if not queued:
        reason = "no_address" if out else ("no_portal_access" if tagged and message_to else "no_recipients")
    return EmailOutcome(ask_id=str(ask["id"]), queued=queued, reason=reason, recipients=out)


@router.patch("/engagements/{engagement_id}/requests/{ask_id}", response_model=dict[str, Any])
async def edit_request(
    ask_id: str,
    body: RequestEdit,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    ask = await _locked(db, engagement, ask_id)
    with _rules():
        edited = request_service.edit(ask, body.whatIsNeeded, request_service.actor_of(user), _now())
    if edited is None:  # the same text: nothing to record
        return ask
    saved = await _save(db, engagement, ask_id, edited, user)
    await _audit(db, request, user, engagement, "request_edited", {"ask_id": ask_id})
    return saved


@router.post("/engagements/{engagement_id}/requests/{ask_id}/resolve", response_model=dict[str, Any],
             dependencies=[Depends(refuse_unstorable_text)])
async def resolve_request(
    ask_id: str,
    request: Request,
    body: RequestResolve | None = Body(None),
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    body = body or RequestResolve()
    ask = await _locked(db, engagement, ask_id)
    with _rules():
        resolved = request_service.resolve(ask, body.link, body.note, request_service.actor_of(user), _now())
    saved = await _save(db, engagement, ask_id, resolved, user, status_only=True)
    await _audit(db, request, user, engagement, "request_resolved", {
        "ask_id": ask_id,
        "request_number": request_service.request_number(resolved),
    })
    return saved


@router.post("/engagements/{engagement_id}/requests/{ask_id}/reopen", response_model=dict[str, Any])
async def reopen_request(
    ask_id: str,
    request: Request,
    background: BackgroundTasks,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> dict[str, Any]:
    # Lock order is the same as "mark for follow-up": the row's lock first, then the request. A methodology request's
    # row is read unlocked here only to know which lock to take; the locked read below is the one that decides.
    peek = await workpaper_item_service.get_items(db, engagement["id"], KIND, [ask_id]) if ITEM_KEY.match(ask_id) else []
    peek_source = peek[0]["payload"].get("source") if peek else None
    if isinstance(peek_source, dict) and peek_source.get("origin") == "methodology_row":
        peek_field = (peek_source.get("fieldKey") or "").strip()
        if peek_field:
            await _lock_methodology_row(db, engagement, peek_field)
    ask = await _locked(db, engagement, ask_id)
    with _rules():
        reopened = request_service.reopen(ask, request_service.actor_of(user), _now())
        source = ask.get("source")
        field_id = (source.get("fieldKey") or "").strip() if isinstance(source, dict) else ""
        if isinstance(source, dict) and source.get("origin") == "methodology_row" and field_id:
            await _methodology_row_or_404(db, engagement, field_id, reopening=True)  # a removed row: 404, as when asking
            # One open request per Methodology row: a newer one for the same row must be settled first.
            for row in await workpaper_item_service.list_items(db, engagement["id"], KIND):
                other = row["payload"]
                other_source = other.get("source") or {}
                if (row["item_key"] != ask_id and other_source.get("origin") == "methodology_row"
                        and (other_source.get("fieldKey") or "").strip() == field_id
                        and other.get("state") in _METHODOLOGY_OPEN):
                    raise RequestConflict(
                        f"{request_service.display_name(ask)} can't be reopened: this Methodology row already has an "
                        "open request. Close or withdraw that one first.")
    saved = await _save(db, engagement, ask_id, reopened, user, status_only=True)
    await _audit(db, request, user, engagement, "request_reopened", {
        "ask_id": ask_id,
        "request_number": request_service.request_number(reopened),
    })
    # From the menu and the thread alike: the client is told in the app only, the assignees in the app and by email.
    emails = await notifications.notify_reopened(db, engagement, saved, user)
    notifications.schedule_emails(background, sessions, send_email, engagement["org_id"], emails)
    return saved


@router.post("/engagements/{engagement_id}/requests/{ask_id}/withdraw", response_model=dict[str, Any])
async def withdraw_request(
    ask_id: str,
    body: RequestWithdraw,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    ask = await _locked(db, engagement, ask_id)
    with _rules():
        withdrawn = request_service.withdraw(ask, body.reason, request_service.actor_of(user), _now())
    saved = await _save(db, engagement, ask_id, withdrawn, user, status_only=True)
    await _audit(db, request, user, engagement, "request_withdrawn", {
        "ask_id": ask_id,
        "request_number": request_service.request_number(withdrawn),  # None if it was never sent
    })
    return saved
