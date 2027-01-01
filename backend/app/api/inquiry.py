"""Inquiry: the documents an auditor asks the client for once, and tracks (sheet "Requests", B9 to B15).

* GET    /v1/engagements/{id}/inquiry                              Build and Track, with coverage worked out now (s1_reader)
* POST   /v1/engagements/{id}/inquiry/sync                         the due-date hand-over (no email)
* POST   /v1/engagements/{id}/inquiry/suggest                      add the suggested lines that are not there yet
* POST   /v1/engagements/{id}/inquiry/lines                        add a line
* PATCH  /v1/engagements/{id}/inquiry/lines/{line_id}              edit a draft; on a sent line only ``due``
* DELETE /v1/engagements/{id}/inquiry/lines/{line_id}              remove a draft (marked, never deleted)
* POST   /v1/engagements/{id}/inquiry/lines/{line_id}/send         a person sends it (email behind its setting)
* POST   /v1/engagements/{id}/inquiry/lines/{line_id}/complete     Mark complete
* POST   /v1/engagements/{id}/inquiry/lines/{line_id}/uncomplete   Unmark complete

Changes are s1_writer: another org's engagement answers 404, a provider_admin 403 and an archived engagement 409. A
client gets 404 on every route here: the portal shows none of this. Errors are ``{"detail": "<code>"}``.

Nothing here writes to a document, a review decision or a calculation, so no total can move. Each action writes one
activity event with the line's id (never its message).

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

from dataclasses import replace
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import evidence_tree as tree_api
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.request_replies import _engagement
from backend.app.api.s1_access import s1_reader, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_db_session
from backend.app.services import client_portal_service as portal
from backend.app.services import engagement_service, inquiry_coverage, inquiry_handover, inquiry_suggest
from backend.app.services import request_notification_service as notifications
from backend.app.services import inquiry_service as inquiry
from backend.app.services.audit_log import write_audit_event
from backend.app.services.engagement_recalculation_service import setup_facilities
from backend.app.services.engagement_setup import team_initials_for
from backend.app.services.inquiry_sender import NOT_SENT, InquiryMail, InquirySender, get_inquiry_sender

register_coded_errors(__name__)
router = APIRouter(prefix="/v1", tags=["inquiry"])

_BASE = "/engagements/{engagement_id}/inquiry"


def _refuse(exc: inquiry.InquiryError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.code)


def _fields(body: Any, allowed: tuple[str, ...]) -> dict[str, Any]:
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="invalid_body")
    if set(body) - set(allowed):
        raise HTTPException(status_code=422, detail="unknown_field")
    return body


async def _log(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser, event: str,
               line_id: Any = None) -> None:
    """One activity row. Without ``line_id`` it is the suggested list, which is Sustentra's AI's own row."""

    await write_audit_event(
        db, event, org_id=engagement["org_id"], actor_user_id=user.id if line_id else None,
        actor_role=user.role if line_id else "system", target_type="engagement", target_id=str(engagement["id"]),
        metadata={"line_id": str(line_id)} if line_id else {})


def _initials(engagement: dict[str, Any], user: CurrentUser) -> str:
    return team_initials_for(engagement.get("settings"), user.email, user.full_name)


async def _loaded(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> Any:
    """The Evidence tree's documents and lines, read only."""

    service = tree_api._service()
    stamp = await service.cache_stamp(db, engagement)
    loaded, _decisions = await tree_api.loaded_for(db, engagement, user, service, stamp)
    return loaded


async def _arrivals(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser,
                    rows: list[dict[str, Any]]) -> list[inquiry_coverage.Arrival]:
    if not any(r["state"] == inquiry.SENT for r in rows):
        return []  # nothing is tracked yet: no need to read the documents
    ties = await inquiry.ties(db, engagement["id"])
    names = await inquiry.upload_names(db, engagement["id"])
    return [replace(a, file_name=names.get(a.document_id) or a.file_name)  # the client's name where it was kept
            for a in inquiry_coverage.arrivals(await _loaded(db, engagement, user), ties)]


def _sites(engagement: dict[str, Any]) -> int:
    return len(setup_facilities(engagement.get("settings")))


async def _shown(db: AsyncSession, engagement: dict[str, Any],
                 views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A draft the hand-over took back is not a request anyone can open: the line shows none."""

    if any(v["requestId"] for v in views):
        hidden = await inquiry_handover.removed_drafts(db, engagement["id"])
        views = [{**v, "requestId": None} if v["requestId"] in hidden else v for v in views]
    return views


async def _view(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser, row: dict[str, Any]) -> dict[str, Any]:
    found = await _arrivals(db, engagement, user, [row])
    view = inquiry.view(row, inquiry.contacts(engagement), found, _sites(engagement))
    return (await _shown(db, engagement, [view]))[0]


async def _page(db: AsyncSession, engagement: dict[str, Any], user: CurrentUser) -> dict[str, Any]:
    rows = await inquiry.rows(db, engagement["id"])
    people, found = inquiry.contacts(engagement), await _arrivals(db, engagement, user, rows)
    return inquiry.page(await _shown(db, engagement, [
        inquiry.view(r, people, found, _sites(engagement)) for r in rows]))


async def _room(db: AsyncSession, engagement: dict[str, Any], adding: int) -> None:
    await engagement_service.lock_engagement(db, str(engagement["id"]))  # adds take turns, so the cap holds
    if len(await inquiry.rows(db, engagement["id"])) + adding > inquiry.MAX_LINES:
        raise HTTPException(status_code=422, detail="too_many_lines")


@router.get(_BASE)
async def get_inquiry(
    engagement_id: str,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    engagement = await _engagement(db, engagement_id, user, write=False)
    return await _page(db, engagement, user)


@router.post(_BASE + "/sync")
async def sync_inquiry(
    engagement_id: str,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """The due-date hand-over (``services/inquiry_handover``), for the page to call when an auditor opens it; the reader
    process also runs it every hour. Sends nothing. Answers like the GET, with ``draftsMade`` and ``draftsRemoved``."""

    engagement = await _engagement(db, engagement_id, user, write=True)
    rows = await inquiry.rows(db, engagement["id"])
    found = await _arrivals(db, engagement, user, rows)
    done = await inquiry_handover.sync(db, engagement, found, _sites(engagement))
    return {"draftsMade": done["made"], "draftsRemoved": done["removed"], **await _page(db, engagement, user)}


@router.post(_BASE + "/suggest")
async def suggest_lines(
    engagement_id: str,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Fixed rules, no AI: one line per calculation line. Only adds, so a line a person edited or removed is left as it
    is, and running it again adds nothing. Answers like the GET, with ``added``."""

    engagement = await _engagement(db, engagement_id, user, write=True)
    loaded = await _loaded(db, engagement, user)
    found = inquiry_suggest.suggestions(loaded.lines, loaded.facilities, inquiry.reporting_period(engagement))
    await engagement_service.lock_engagement(db, str(engagement["id"]))
    existing = await inquiry.rows(db, engagement["id"], removed=True)
    live = sum(r["removed_at"] is None for r in existing)
    new = inquiry_suggest.new_ones(found, existing)[:max(0, inquiry.MAX_LINES - live)]
    added = 0
    for suggestion in new:
        start, end = inquiry_coverage.parse_period(suggestion["period_text"], inquiry.reporting_period(engagement))
        values = {**suggestion, "suggested": True, "period_start": start, "period_end": end,
                  "measure": inquiry_coverage.measure_of(suggestion["category_key"], suggestion["period_text"])}
        added += await inquiry.insert(db, engagement["org_id"], engagement["id"], values) is not None
    if added:
        await _log(db, engagement, user, "inquiry_list_suggested")
    return {"added": added, **await _page(db, engagement, user)}


@router.post(_BASE + "/lines", status_code=201)
async def add_line(
    engagement_id: str,
    body: Any = Body(None),
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """An empty draft, or one with the fields given."""

    engagement = await _engagement(db, engagement_id, user, write=True)
    fields = _fields(body, inquiry.EDITABLE)
    lines = (await _loaded(db, engagement, user)).lines if {"category", "categoryKey"} & set(fields) else []
    try:
        values = inquiry.changes(fields, {}, engagement, lines)
    except inquiry.InquiryError as exc:
        raise _refuse(exc) from exc
    await _room(db, engagement, 1)
    line_id = await inquiry.insert(db, engagement["org_id"], engagement["id"], {
        **values, "added_by": user.id, "added_by_initials": _initials(engagement, user)})
    await _log(db, engagement, user, "inquiry_document_added", line_id)
    return {"line": await _view(db, engagement, user, await inquiry.locked(db, engagement["id"], str(line_id)))}


@router.patch(_BASE + "/lines/{line_id}")
async def edit_line(
    engagement_id: str,
    line_id: str,
    body: Any = Body(None),
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """A draft's fields; on a sent line only ``due``, until the line is Done. ``version`` (optional): 409
    ``line_changed`` when someone else saved first."""

    engagement = await _engagement(db, engagement_id, user, write=True)
    fields = dict(_fields(body, (*inquiry.EDITABLE, "version")))
    version = fields.pop("version", None)
    lines = (await _loaded(db, engagement, user)).lines if {"category", "categoryKey"} & set(fields) else []
    try:
        row = await inquiry.locked(db, engagement["id"], line_id, version)
        if row["state"] == inquiry.SENT:
            if set(fields) - {"due"}:
                raise inquiry.InquiryError(409, "already_sent")
            if (await _view(db, engagement, user, row))["status"] == inquiry.DONE:
                raise inquiry.InquiryError(409, "line_done")
        values = inquiry.changes(fields, row, engagement, lines)
    except inquiry.InquiryError as exc:
        raise _refuse(exc) from exc
    if any(row[column] != value for column, value in values.items()):
        row = await inquiry.update(db, engagement["id"], line_id, values)
        await _log(db, engagement, user, "inquiry_document_edited", line_id)
    return {"line": await _view(db, engagement, user, row)}


@router.delete(_BASE + "/lines/{line_id}", status_code=204)
async def remove_line(
    engagement_id: str,
    line_id: str,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Response:
    engagement = await _engagement(db, engagement_id, user, write=True)
    try:
        row = await inquiry.locked(db, engagement["id"], line_id)
        if row["state"] != inquiry.DRAFT:
            raise inquiry.InquiryError(409, "already_sent")
    except inquiry.InquiryError as exc:
        raise _refuse(exc) from exc
    await inquiry.update(db, engagement["id"], line_id, {"removed_by": user.id}, ("removed_at",))
    await _log(db, engagement, user, "inquiry_document_removed", line_id)
    return Response(status_code=204)


@router.post(_BASE + "/lines/{line_id}/send")
async def send_line(
    engagement_id: str,
    line_id: str,
    background: BackgroundTasks,
    body: Any = Body(None),
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    send: InquirySender = Depends(get_inquiry_sender),
) -> dict[str, Any]:
    """Moves the line to Track, once: a second Send, or a second auditor at the same moment, gets 409 ``already_sent``.
    The email leaves only with ``REQUEST_EMAIL_FALLBACK_ENABLED`` on; the answer says which (``email``)."""

    engagement = await _engagement(db, engagement_id, user, write=True)
    version = _fields(body, ("version",)).get("version")
    try:
        row = await inquiry.locked(db, engagement["id"], line_id)
        if row["state"] != inquiry.DRAFT:
            raise inquiry.InquiryError(409, "already_sent")
        if version is not None and version != row["version"]:
            raise inquiry.InquiryError(409, "line_changed")
        if not row["document"]:
            raise inquiry.InquiryError(422, "document_required")
        if not row["message"]:
            raise inquiry.InquiryError(422, "message_required")
        contact = inquiry.contacts(engagement).get(row["contact_id"] or "")
        if contact is None:
            raise inquiry.InquiryError(422, "contact_required")
        email = inquiry.contact_email(contact)
        if email is None:
            raise inquiry.InquiryError(422, "contact_email_required")
    except inquiry.InquiryError as exc:
        raise _refuse(exc) from exc
    contact_id = row["contact_id"]
    access = bool(await notifications.client_users(db, engagement, [contact_id]))
    revoked = not access and (await portal.portal_statuses(db, engagement["id"], [contact_id]))[contact_id][
        "status"] == "revoked"
    result = NOT_SENT
    if not revoked:  # someone took this contact's access away: no text of ours reaches them by email
        if notifications.email_fallback_on():
            try:
                await notifications.check_message_budget(db, engagement["org_id"], user.id, 1)
            except notifications.NotificationError as exc:
                raise HTTPException(status_code=exc.status, detail=exc.code, headers=exc.headers) from exc
        firm = await notifications.org_name_of(db, engagement["org_id"])
        result = send(background, InquiryMail(
            line_id, str(engagement["org_id"]), email,
            notifications.inquiry_email(engagement, row["message"], access, firm), user))
    row = await inquiry.update(db, engagement["id"], line_id, {
        "state": inquiry.SENT, "sent_by": user.id, "sent_by_initials": _initials(engagement, user),
        "email_result": result}, ("sent_at",))
    await _log(db, engagement, user, "inquiry_document_sent", line_id)
    await notifications.notify_inquiry_sent(db, engagement, contact_id)
    note = "No email was sent." if result == NOT_SENT else None
    return {"line": await _view(db, engagement, user, row),
            "email": {"sent": result != NOT_SENT, "result": result, "note": note}}


async def _mark(db: AsyncSession, engagement_id: str, line_id: str, user: CurrentUser,
                complete: bool) -> dict[str, Any]:
    engagement = await _engagement(db, engagement_id, user, write=True)
    try:
        row = await inquiry.locked(db, engagement["id"], line_id)
        if row["state"] != inquiry.SENT:
            raise inquiry.InquiryError(409, "not_sent")
        if complete:
            seen = await _view(db, engagement, user, row)
            if seen["status"] == inquiry.DONE:
                raise inquiry.InquiryError(409, "line_done")
            if not seen["received"]:
                raise inquiry.InquiryError(409, "nothing_received")
        elif row["completed_at"] is None:
            raise inquiry.InquiryError(409, "not_completed")
    except inquiry.InquiryError as exc:
        raise _refuse(exc) from exc
    if complete:
        row = await inquiry.update(db, engagement["id"], line_id, {
            "completed_by": user.id, "completed_by_initials": _initials(engagement, user)}, ("completed_at",))
        await inquiry_handover.take_back(db, engagement["id"], row)
    else:
        row = await inquiry.unmark(db, engagement["id"], line_id, user.id, _initials(engagement, user))
    await _log(db, engagement, user, "inquiry_document_completed" if complete else "inquiry_document_unmarked", line_id)
    return {"line": await _view(db, engagement, user, row)}


@router.post(_BASE + "/lines/{line_id}/complete")
async def complete_line(
    engagement_id: str,
    line_id: str,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    """Mark complete: for a document whose period cannot be read. Only once something has arrived (B13)."""

    return await _mark(db, engagement_id, line_id, user, True)


@router.post(_BASE + "/lines/{line_id}/uncomplete")
async def uncomplete_line(
    engagement_id: str,
    line_id: str,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    return await _mark(db, engagement_id, line_id, user, False)
