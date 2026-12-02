"""MVP-86 (DB-010): evidence requests change only through these actions, which check the
request's state, number sent requests and record who acted.

* POST  /v1/engagements/{id}/requests                    raise a request (201), optionally under a ``category`` (BE-5); a Methodology row ("Mark for client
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
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictInt, StringConstraints, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.api.engagements import require_open_engagement
from backend.app.api.request_categories import valid_category
from backend.app.api.s1_access import s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session, get_sessionmaker_dependency
from backend.app.services import methodology_review, request_service, workpaper_item_service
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


AskId = Annotated[str, AfterValidator(_item_key)]
RequestType = Literal["missing_document", "replace_document", "missing_data", "clarify", "confirm_or_restate"]
# ``requests_tab``: a free-text request raised from the Requests tab itself, with no document or value behind it.
AskOrigin = Literal["workspace_document", "review_value", "expected_item", "data_point", "methodology_row",
                    "requests_tab"]
# Text a person writes: surrounding spaces removed; the required ones must not be blank.
WhatIsNeeded = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
ItemLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Ref = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AskSourceIn(_Body):
    origin: AskOrigin
    documentId: Ref | None = None
    fieldKey: Ref | None = None
    itemLabel: ItemLabel
    facilityName: Short | None = None
    period: Short | None = None
    sourcePage: Annotated[int, Field(ge=1)] | None = None
    arrival: Short | None = None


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


class RequestSend(_Body):
    askIds: list[AskId] = Field(min_length=1, max_length=200)
    lineNumbers: dict[str, StrictInt] | None = None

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


class RequestWithdraw(_Body):
    reason: Reason


class SentRequest(BaseModel):
    requestNumber: int
    sentAt: str
    askIds: list[str]
    asks: list[dict[str, Any]]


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
    db: AsyncSession, engagement: dict[str, Any], ask_id: str, ask: dict[str, Any], user: CurrentUser
) -> dict[str, Any]:
    if workpaper_item_service.payload_size(ask) > MAX_PAYLOAD_BYTES:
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
_UNSAFE_KEY = re.compile(r"[^A-Za-z0-9:._-]")


async def _methodology_row_or_404(db: AsyncSession, engagement: dict[str, Any], field_id: str) -> None:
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
    body: RequestCreate,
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
    base = _ASK_METH_PREFIX + _UNSAFE_KEY.sub("_", field_id)[:150]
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
                    **({"category": body.category} if body.category else {})})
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


@router.post("/engagements/{engagement_id}/requests", status_code=201, response_model=dict[str, Any])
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
    if body.category is not None:
        valid_category(engagement, body.category)
    try:
        people = await notifications.validate_people(db, engagement, body.assignees, body.client_contacts)
    except notifications.NotificationError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    body = body.model_copy(update={"assignees": people[0], "client_contacts": people[1]})
    if body.source.origin == "methodology_row":
        made = await _methodology_follow_up(db, request, response, user, engagement, body)
        if response.status_code != 200:  # a new request (200: the open one, whose people are not touched)
            await _tell_assignees(db, engagement, made, user, background, sessions, send_email)
        return made
    if body.id.startswith(_ASK_METH_PREFIX):  # the server's own keys: a client id here could take a row's key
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
        "follow_up_of": body.linkedFromAskId,
        **({"category": body.category} if body.category else {}),  # the node it was filed under, when one was given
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
    number = await workpaper_item_service.next_request_number(db, engagement["id"])
    now = _now()
    with _rules():
        sent = request_service.send(
            {ask_id: found[ask_id] for ask_id in body.askIds},
            number,
            body.lineNumbers,
            request_service.actor_of(user),
            now,
        )
    asks = [await _save(db, engagement, ask_id, ask, user) for ask_id, ask in sent.items()]
    await _audit(db, request, user, engagement, "request_sent", {
        "request_number": number,
        "ask_ids": body.askIds,
        "count": len(body.askIds),
    })
    # BE-10: each tagged contact with portal access is told, one email however many requests.
    emails = await notifications.notify_sent(db, engagement, asks)
    notifications.schedule_emails(background, sessions, send_email, engagement["org_id"], emails)
    return SentRequest(requestNumber=number, sentAt=request_service.stamp(now), askIds=body.askIds, asks=asks)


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


@router.post("/engagements/{engagement_id}/requests/{ask_id}/resolve", response_model=dict[str, Any])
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
    saved = await _save(db, engagement, ask_id, resolved, user)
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
            await _methodology_row_or_404(db, engagement, field_id)  # a removed row: 404, as when asking
            # One open request per Methodology row: a newer one for the same row must be settled first.
            for row in await workpaper_item_service.list_items(db, engagement["id"], KIND):
                other = row["payload"]
                other_source = other.get("source") or {}
                if (row["item_key"] != ask_id and other_source.get("origin") == "methodology_row"
                        and (other_source.get("fieldKey") or "").strip() == field_id
                        and other.get("state") in _METHODOLOGY_OPEN):
                    raise RequestConflict(
                        f"{request_service.display_name(ask)} can't be reopened: this Methodology row already has an "
                        "open request. Resolve or withdraw that one first.")
    saved = await _save(db, engagement, ask_id, reopened, user)
    await _audit(db, request, user, engagement, "request_reopened", {
        "ask_id": ask_id,
        "request_number": request_service.request_number(reopened),
    })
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
    saved = await _save(db, engagement, ask_id, withdrawn, user)
    await _audit(db, request, user, engagement, "request_withdrawn", {
        "ask_id": ask_id,
        "request_number": request_service.request_number(withdrawn),  # None if it was never sent
    })
    return saved
