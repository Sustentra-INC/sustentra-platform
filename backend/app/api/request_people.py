"""BE-10: the people on a request, follow-ups, and the engagement's request notifications.

* PATCH /v1/engagements/{id}/requests/{ask_id}/people      set who it is assigned to / tagged to (s1_writer)
* POST  /v1/engagements/{id}/requests/{ask_id}/people      add people to it, keeping who is on it (s1_writer)
* POST  /v1/engagements/{id}/requests/{ask_id}/follow-up   a team reply that notifies the tagged clients again (s1_writer)
* GET   /v1/engagements/{id}/requests/activity             every request notification of the engagement (s1_reader)

Another org's engagement or request answers 404, a provider_admin 403 on writes and an archived engagement 409
``engagement_archived``. Every refusal is ``{"detail": "<code>"}``. The rules, and who is told what, are in
``services/request_notification_service``. Emails are sent after the commit and can never fail the action.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import copy
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.api import request_replies as rr
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session, get_sessionmaker_dependency
from backend.app.services import request_notification_service as notifications
from backend.app.services import request_reply_service as replies
from backend.app.services import request_service as rs
from backend.app.services import workpaper_item_service
from backend.app.services.otp_delivery import TaskEmailSender, get_task_email_sender
from backend.app.services.request_reply_service import ReplyError

router = APIRouter(prefix="/v1", tags=["request-people"])
register_coded_errors(__name__)


class PeopleBody(BaseModel):
    """Each list, when given, REPLACES the request's list ([] clears it); one that is left out is not touched."""

    model_config = ConfigDict(extra="forbid")

    assignees: list[Annotated[str, StringConstraints(max_length=64)]] | None = Field(default=None, max_length=200)
    client_contacts: list[Annotated[str, StringConstraints(max_length=200)]] | None = Field(default=None, max_length=200)


class AddPeopleBody(BaseModel):
    """The people to ADD. ``confirmed_contacts``: the client contacts the sender was told would be emailed."""

    model_config = ConfigDict(extra="forbid")

    assignees: list[Annotated[str, StringConstraints(max_length=64)]] = Field(default_factory=list, max_length=200)
    client_contacts: list[Annotated[str, StringConstraints(max_length=200)]] = Field(default_factory=list,
                                                                                    max_length=200)
    confirmed_contacts: list[Annotated[str, StringConstraints(max_length=200)]] = Field(default_factory=list,
                                                                                       max_length=200)


class FollowUpBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str | None = None  # 0-10000 characters; none: a short default line
    # the request's client contacts as the sender confirmed them; other contacts on it now refuse the follow-up
    client_contacts: list[Annotated[str, StringConstraints(max_length=200)]] | None = Field(default=None,
                                                                                           max_length=200)


def _fail(exc: notifications.NotificationError | ReplyError) -> HTTPException:
    if isinstance(exc, ReplyError):
        return rr._fail(exc)
    return HTTPException(status_code=exc.status, detail=exc.code, headers=exc.headers)


@router.patch("/engagements/{engagement_id}/requests/{ask_id}/people", response_model=dict[str, Any])
async def set_people(
    engagement_id: str,
    ask_id: str,
    body: PeopleBody,
    request: Request,
    background: BackgroundTasks,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> dict[str, Any]:
    try:
        engagement = await rr._engagement(db, engagement_id, user, write=True)
        if body.assignees is None and body.client_contacts is None:
            raise notifications.NotificationError(422, "nothing_to_change")
        ask = await replies.load_ask(db, engagement, ask_id, lock=True)
        if ask.get("state") not in (rs.NOT_YET_SENT, rs.REQUESTED):
            raise notifications.NotificationError(409, "request_closed")
        assignees, contacts = await notifications.validate_people(db, engagement, body.assignees, body.client_contacts)
    except (notifications.NotificationError, ReplyError) as exc:
        raise _fail(exc) from exc
    updated = copy.deepcopy(ask)
    if assignees is not None:
        updated["assignees"] = assignees
    if contacts is not None:
        updated["client_contacts"] = contacts
    if updated == ask:  # nothing changed: nothing recorded, nobody told
        return ask
    return await _save_people(db, engagement, ask, updated, request, background, user, sessions, send_email)


async def _save_people(db: AsyncSession, engagement: dict[str, Any], ask: dict[str, Any], updated: dict[str, Any],
                       request: Request, background: BackgroundTasks, user: CurrentUser,
                       sessions: async_sessionmaker[AsyncSession], send_email: TaskEmailSender) -> dict[str, Any]:
    """Store a request's new people under its row lock, audit it and tell those newly on it."""

    ask_id = str(ask["id"])
    if workpaper_item_service.payload_size(updated) > workpaper_item_service.MAX_PAYLOAD_BYTES:
        raise HTTPException(status_code=422, detail="request_too_large")
    row = await workpaper_item_service.update_payload(db, engagement["id"], replies.KIND, ask_id, updated, user.id)
    saved: dict[str, Any] = row["payload"]
    added_assignees = [a for a in notifications.assignees_of(saved) if a not in notifications.assignees_of(ask)]
    added_contacts = [c for c in notifications.contacts_of(saved) if c not in notifications.contacts_of(ask)]
    await replies._audit(db, "request_people_changed", engagement, user, rr._meta(request), {
        "ask_id": ask_id, "assignee_count": len(notifications.assignees_of(saved)),
        "client_contact_count": len(notifications.contacts_of(saved)), "assignees_added": added_assignees,
        "client_contacts_added": added_contacts})
    emails = await notifications.notify_assigned(db, engagement, saved, added_assignees, user)
    emails += await notifications.notify_tagged(db, engagement, saved, added_contacts)
    notifications.schedule_emails(background, sessions, send_email, engagement["org_id"], emails)
    return saved


@router.post("/engagements/{engagement_id}/requests/{ask_id}/people", response_model=dict[str, Any])
async def add_people(
    engagement_id: str,
    ask_id: str,
    body: AddPeopleBody,
    request: Request,
    background: BackgroundTasks,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> dict[str, Any]:
    """Add to who is on the request, as it is now: what a colleague added meanwhile stays, and someone already on it
    (a person who has since left the engagement, say) is not checked again. 409 ``contacts_changed`` when a contact
    would be emailed whom the sender was not told about (the request was sent meanwhile)."""

    try:
        engagement = await rr._engagement(db, engagement_id, user, write=True)
        if not body.assignees and not body.client_contacts:
            raise notifications.NotificationError(422, "nothing_to_change")
        ask = await replies.load_ask(db, engagement, ask_id, lock=True)
        if ask.get("state") not in (rs.NOT_YET_SENT, rs.REQUESTED):
            raise notifications.NotificationError(409, "request_closed")
        held_assignees, held_contacts = notifications.assignees_of(ask), notifications.contacts_of(ask)
        new_assignees, new_contacts = await notifications.validate_people(
            db, engagement, [a for a in body.assignees if a not in held_assignees],
            [c for c in body.client_contacts if c not in held_contacts])
        assignees = list(dict.fromkeys([*held_assignees, *(new_assignees or [])]))
        contacts = [*held_contacts, *(new_contacts or [])]
        if len(assignees) > notifications.MAX_PEOPLE or len(contacts) > notifications.MAX_PEOPLE:
            raise notifications.NotificationError(422, "too_many_people")
        emailable = notifications.was_open_to_clients(ask)
        if emailable and not set(new_contacts or []) <= set(body.confirmed_contacts):
            raise notifications.NotificationError(409, "contacts_changed")
    except (notifications.NotificationError, ReplyError) as exc:
        raise _fail(exc) from exc
    emailed = await notifications.client_users(db, engagement, new_contacts or []) if emailable else []
    if assignees != held_assignees or contacts != held_contacts:
        updated = copy.deepcopy(ask)
        if assignees != held_assignees:
            updated["assignees"] = assignees
        if contacts != held_contacts:
            updated["client_contacts"] = contacts
        ask = await _save_people(db, engagement, ask, updated, request, background, user, sessions, send_email)
    return {"ask": ask, "contacts_added": len(new_contacts or []), "contacts_emailed": len(emailed)}


@router.post("/engagements/{engagement_id}/requests/{ask_id}/follow-up", response_model=dict[str, Any], status_code=201)
async def follow_up(
    engagement_id: str,
    ask_id: str,
    request: Request,
    background: BackgroundTasks,
    body: FollowUpBody | None = None,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> dict[str, Any]:
    """A team reply (``message``, or a short default line) and a notification to the tagged clients with portal
    access. One per request per hour that emails somebody (429 ``follow_up_too_soon``, with ``Retry-After``); 409
    ``contacts_changed`` when the request's contacts are not the ones the sender confirmed."""

    try:
        engagement = await rr._engagement(db, engagement_id, user, write=True)
        text_body = replies.clean_body(body.message if body else None) or notifications.DEFAULT_FOLLOW_UP_TEXT
        ask = await replies.load_ask(db, engagement, ask_id, lock=True)  # the request's row lock: follow-ups take turns
        confirmed = body.client_contacts if body else None
        if confirmed is not None and set(confirmed) != set(notifications.contacts_of(ask)):
            raise notifications.NotificationError(409, "contacts_changed")
        await notifications.check_follow_up_allowed(db, engagement, ask)
        author = replies.author_for(user, engagement)
        reply = await replies.add_reply(db, engagement, user, author, ask_id, body=text_body, files=[], key=None,
                                        meta=rr._meta(request))
    except (notifications.NotificationError, ReplyError) as exc:
        raise _fail(exc) from exc
    emails = await notifications.notify_team_reply(db, engagement, ask, user, kind=notifications.FOLLOW_UP)
    notified = len(await notifications.client_users(db, engagement, notifications.contacts_of(ask)))
    await replies._audit(db, "request_follow_up", engagement, user, rr._meta(request), {
        "ask_id": ask_id, "reply_id": reply["id"], "notified": notified})
    notifications.schedule_emails(background, sessions, send_email, engagement["org_id"], emails)
    return {"reply": reply, "notified": notified}


@router.get("/engagements/{engagement_id}/requests/activity", response_model=dict[str, Any])
async def request_activity(
    engagement_id: str,
    ask_id: Annotated[str | None, Query(max_length=200)] = None,
    kind: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Every request notification of the engagement, newest first: to whom (team or client) and what became of its email."""

    if kind is not None and kind not in notifications.REQUEST_KINDS:
        raise HTTPException(status_code=422, detail="invalid_kind")
    engagement = await rr._engagement(db, engagement_id, user, write=False)
    items, total = await notifications.activity(db, engagement["id"], ask_id=ask_id, kind=kind, limit=limit, offset=offset)
    return {"items": items, "total": total}
