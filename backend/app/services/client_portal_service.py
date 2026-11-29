"""BE-8 - the client portal: client contacts become client users, and a client reads only their own requests.

Two halves, both in the caller's RLS context (the request's session):

* the audit team's side: ``invite`` / ``resend`` / ``revoke`` a client contact (``settings.clientContacts[].id``),
  and ``portal_statuses`` (the ``portal`` object GET engagement shows on each contact, derived, never stored in
  settings);
* the client's side: ``engagements_of`` / ``requests_of`` / ``thread_of`` build the portal's answers. They are
  written as an allow-list: a portal answer is assembled field by field from the request and its replies, so an
  internal field (who raised it, its history, its resolution note, a withdrawal reason, the source document, a
  comment, a value) cannot reach a client by being added to the request later.

A client user is a ``users`` row with ``role = 'client'`` in the auditor's org (so RLS applies unchanged) and
``engagement_members`` rows with ``access = 'client'``, one per engagement, each carrying the Setup contact's id
(``contact_id``). One email is one user: an email that belongs to a team user is refused (409
``email_is_team_user``); one client can belong to several engagements. Revoking removes the engagement's row; the
engagement guard reads that row on every portal request, so access ends on the next call.

Audit events carry ids and counts only: ``client_invited``, ``client_access_revoked`` (here), and
``client_reply_added``, ``client_upload`` (written by the portal routes through ``record_client_event``).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser
from backend.app.services import engagement_member_service as members
from backend.app.services import invite_service
from backend.app.services import request_reply_service as replies
from backend.app.services import request_service as rs
from backend.app.services import request_tree_service as rts
from backend.app.services import workpaper_item_service
from backend.app.services.audit_log import write_audit_event
from backend.app.services.engagement_setup import present_settings
from backend.app.services.invite_service import PendingInvite
from backend.app.services.org_user_service import revoke_user_sessions

CLIENT = "client"
SYSTEM_LINE = "Saved by the audit team"
_EMAIL = re.compile(r"^[^@\s,;<>\"'\\\x00-\x1f\x7f]+@[^@\s,;<>\"'\\\x00-\x1f\x7f]+\.[^@\s,;<>\"'\\\x00-\x1f\x7f]+\Z")
_SENT_STATES = (rs.REQUESTED, rs.RESOLVED, rs.WITHDRAWN)


class PortalError(Exception):
    """A refusal: the HTTP status and the ``detail`` code the client gets."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


def http_error(exc: PortalError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.code)


# --- who is acting -----------------------------------------------------------------------------

async def _audit(db: AsyncSession, event: str, *, org_id: Any, actor: Mapping[str, Any], engagement_id: Any,
                 metadata: dict[str, Any]) -> None:
    await write_audit_event(
        db, event, org_id=org_id, actor_user_id=actor["user_id"], actor_role=actor["role"], target_type="engagement",
        target_id=str(engagement_id), request_id=actor.get("request_id"), ip_address=actor.get("ip_address"),
        user_agent=actor.get("user_agent"), metadata=metadata)


def actor_of(user: CurrentUser, meta: Mapping[str, Any]) -> dict[str, Any]:
    return {"user_id": user.id, "role": user.role, **{k: meta.get(k) for k in ("request_id", "ip_address", "user_agent")}}


# --- the team's side: contacts ---------------------------------------------------------------

def contact_of(engagement: Mapping[str, Any], contact_id: str) -> dict[str, Any]:
    """The Setup client contact with this stable id (404 ``contact_not_found``)."""

    shown = present_settings(engagement.get("settings"), engagement["id"]) or {}
    for entry in shown.get("clientContacts") or []:
        if isinstance(entry, dict) and entry.get("id") == contact_id:
            return entry
    raise PortalError(404, "contact_not_found")


def _contact_email(contact: Mapping[str, Any]) -> str:
    email = str(contact.get("email") or "").strip().lower()
    if not email or len(email) > 320 or not _EMAIL.match(email):
        raise PortalError(422, "contact_email_required")
    return email


def _split_name(name: Any) -> tuple[str, str]:
    parts = str(name or "").split()
    if not parts:
        return "Client", ""
    return parts[0][:100], " ".join(parts[1:])[:100]


async def _client_row(db: AsyncSession, org_id: Any, email: str) -> dict[str, Any] | None:
    row = (await db.execute(
        text("SELECT id, email, role, status FROM users WHERE org_id = :org AND email = :email "
             "AND status <> 'deleted' FOR UPDATE"),
        {"org": org_id, "email": email})).mappings().first()
    return dict(row) if row else None


async def _live_membership(db: AsyncSession, engagement_id: Any, contact_id: str) -> dict[str, Any] | None:
    row = (await db.execute(
        text("SELECT m.user_id, u.email, u.status FROM engagement_members m JOIN users u ON u.id = m.user_id "
             "WHERE m.engagement_id = :eid AND m.access = 'client' AND m.contact_id = :cid AND m.removed_at IS NULL "
             "ORDER BY m.added_at DESC LIMIT 1"),
        {"eid": engagement_id, "cid": contact_id})).mappings().first()
    return dict(row) if row else None


async def invite(db: AsyncSession, engagement: Mapping[str, Any], contact_id: str, actor_user: CurrentUser,
                 meta: Mapping[str, Any]) -> tuple[dict[str, Any], PendingInvite | None]:
    """Give a client contact portal access: create the client user (or add this engagement to an existing client
    user) and issue the invite email. Idempotent: a contact that already has live access changes nothing and sends
    nothing (``resend`` sends again). Returns (the contact's portal status, the email to send after commit)."""

    contact = contact_of(engagement, contact_id)
    email = _contact_email(contact)
    org_id, engagement_id = engagement["org_id"], engagement["id"]
    actor = invite_service.Actor(user_id=actor_user.id, role=actor_user.role, request_id=meta.get("request_id"),
                                 ip_address=meta.get("ip_address"), user_agent=meta.get("user_agent"))
    await invite_service.lock_org_and_check_seat(db, org_id, check_seat=False)  # serializes concurrent invites

    live = await _live_membership(db, engagement_id, contact_id)
    if live is not None and str(live["email"]).lower() != email:
        # The contact's email was edited after the invite: the old address still has access. Revoke it first.
        raise PortalError(409, "portal_access_for_other_email")
    existing = await _client_row(db, org_id, email)
    if existing is not None and existing["role"] != CLIENT:
        raise PortalError(409, "email_is_team_user")
    if existing is not None and existing["status"] not in ("invited", "active"):
        raise PortalError(409, "client_suspended")

    pending: PendingInvite | None = None
    new_user = False
    if existing is None:
        await invite_service.enforce_invite_quota(db, actor, str(org_id), 1)
        await invite_service.lock_org_and_check_seat(db, org_id)
        first, last = _split_name(contact.get("name"))
        user_id, _expires, pending = await invite_service.create_invited_user(
            db, actor, org_id, email=email, role=CLIENT, first_name=first, last_name=last, source="client_contact")
        new_user = True
    else:
        user_id = existing["id"]
    added = await members.add_member(db, org_id=org_id, engagement_id=engagement_id, user_id=user_id,
                                     added_by=actor_user.id, access=CLIENT, contact_id=contact_id)
    if added:
        if pending is None:
            pending = await _link_for(db, actor, org_id, existing)  # an existing client user: a fresh link / sign-in
        await _audit(db, "client_invited", org_id=org_id, actor=actor_of(actor_user, meta), engagement_id=engagement_id,
                     metadata={"contact_id": contact_id, "user_id": str(user_id), "new_user": new_user})
    statuses = await portal_statuses(db, engagement_id, [contact_id])
    return statuses[contact_id], pending if added else None


async def _link_for(db: AsyncSession, actor: invite_service.Actor, org_id: Any,
                    existing: Mapping[str, Any] | None) -> PendingInvite | None:
    """The email for a client user who already exists and was just given another engagement: still waiting for
    their first sign-in (a new invite link), or active (the sign-in page: they just sign in)."""

    assert existing is not None
    if existing["status"] == "invited":
        _row, pending = await invite_service.resend_invite(db, actor, str(org_id), str(existing["id"]))
        return pending
    return PendingInvite(to=str(existing["email"]), link=invite_service.portal_link())


async def resend(db: AsyncSession, engagement: Mapping[str, Any], contact_id: str, actor_user: CurrentUser,
                 meta: Mapping[str, Any]) -> tuple[dict[str, Any], PendingInvite]:
    """A new invite link for a contact who was invited and has not accepted (409 ``already_accepted``); the
    earlier links stop working. 404 ``invite_not_found`` when the contact has no live access."""

    contact_of(engagement, contact_id)
    live = await _live_membership(db, engagement["id"], contact_id)
    if live is None:
        raise PortalError(404, "invite_not_found")
    if live["status"] != "invited":
        raise PortalError(409, "already_accepted")
    actor = invite_service.Actor(user_id=actor_user.id, role=actor_user.role, request_id=meta.get("request_id"),
                                 ip_address=meta.get("ip_address"), user_agent=meta.get("user_agent"))
    _row, pending = await invite_service.resend_invite(db, actor, str(engagement["org_id"]), str(live["user_id"]))
    statuses = await portal_statuses(db, engagement["id"], [contact_id])
    return statuses[contact_id], pending


async def revoke(db: AsyncSession, engagement: Mapping[str, Any], contact_id: str, actor_user: CurrentUser,
                 meta: Mapping[str, Any]) -> bool:
    """Remove the contact's access to this engagement. True when something was removed. A contact that was never
    given access is 404 ``no_portal_access``; one already revoked is a no-op (False). Works for a contact that has
    since been removed from Setup (the id is the key). When the client user has no engagement left, their sessions
    end and an unaccepted invite link stops working."""

    engagement_id = engagement["id"]
    await engagement_service_lock(db, engagement_id)
    removed = (await db.execute(
        text("UPDATE engagement_members SET removed_at = now(), removed_by = :by "
             "WHERE engagement_id = :eid AND access = 'client' AND contact_id = :cid AND removed_at IS NULL "
             "RETURNING user_id"),
        {"by": actor_user.id, "eid": engagement_id, "cid": contact_id})).all()
    if not removed:
        ever = (await db.execute(
            text("SELECT 1 FROM engagement_members WHERE engagement_id = :eid AND access = 'client' "
                 "AND contact_id = :cid LIMIT 1"), {"eid": engagement_id, "cid": contact_id})).first()
        if ever is None:
            raise PortalError(404, "no_portal_access")
        return False
    for (user_id,) in removed:
        left = (await db.execute(
            text("SELECT 1 FROM engagement_members WHERE user_id = :uid AND access = 'client' "
                 "AND removed_at IS NULL LIMIT 1"), {"uid": user_id})).first()
        sessions = 0
        if left is None:
            sessions = await revoke_user_sessions(db, user_id)
            await db.execute(text("UPDATE auth_tokens SET consumed_at = now() "
                                  "WHERE user_id = :uid AND type = 'invite' AND consumed_at IS NULL"), {"uid": user_id})
        await _audit(db, "client_access_revoked", org_id=engagement["org_id"], actor=actor_of(actor_user, meta),
                     engagement_id=engagement_id,
                     metadata={"contact_id": contact_id, "user_id": str(user_id), "sessions_revoked": sessions})
    return True


async def engagement_service_lock(db: AsyncSession, engagement_id: Any) -> None:
    from backend.app.services import engagement_service

    await engagement_service.lock_engagement(db, str(engagement_id))


# --- the portal status of each contact -----------------------------------------------------

def _stamp(value: datetime | None) -> str | None:
    return rs.stamp(value) if value is not None else None


async def portal_statuses(db: AsyncSession, engagement_id: Any, contact_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """``{contact_id: {status, userId, invitedAt, lastLoginAt}}`` for these contacts, in one query. ``status``:
    ``none`` (never invited), ``invited`` (live access, invite not accepted), ``active`` (live access, signed up),
    ``revoked`` (access removed, or the client user suspended). Derived from the memberships and the user, never
    stored in settings."""

    out = {cid: {"status": "none", "userId": None, "invitedAt": None, "lastLoginAt": None} for cid in contact_ids}
    if not contact_ids:
        return out
    rows = (await db.execute(
        text("SELECT m.contact_id, m.user_id, m.added_at, m.removed_at, u.status AS user_status, u.last_login_at "
             "FROM engagement_members m JOIN users u ON u.id = m.user_id "
             "WHERE m.engagement_id = :eid AND m.access = 'client' AND m.contact_id = ANY(:cids) "
             "AND u.status <> 'deleted' ORDER BY m.added_at, m.id"),
        {"eid": engagement_id, "cids": list(contact_ids)})).mappings().all()
    for row in rows:  # oldest first: the latest membership of a contact wins
        if row["removed_at"] is not None:
            status = "revoked"
        elif row["user_status"] == "invited":
            status = "invited"
        elif row["user_status"] == "active":
            status = "active"
        else:
            status = "revoked"
        out[row["contact_id"]] = {"status": status, "userId": str(row["user_id"]), "invitedAt": _stamp(row["added_at"]),
                                  "lastLoginAt": _stamp(row["last_login_at"])}
    return out


async def attach_portal(db: AsyncSession, engagement: dict[str, Any]) -> dict[str, Any]:
    """Add ``portal`` to every client contact of an engagement answer (``EngagementResponse``-shaped dict with
    ``id`` and ``settings``). Answers for contacts without an id are left as they are."""

    settings = engagement.get("settings")
    contacts = settings.get("clientContacts") if isinstance(settings, dict) else None
    if not isinstance(contacts, list):
        return engagement
    ids = [c["id"] for c in contacts if isinstance(c, dict) and isinstance(c.get("id"), str)]
    found = await portal_statuses(db, engagement["id"], ids)
    for contact in contacts:
        if isinstance(contact, dict) and contact.get("id") in found:
            contact["portal"] = found[contact["id"]]
    return engagement


# --- the client's side ---------------------------------------------------------------------

async def engagements_of(db: AsyncSession, user: CurrentUser) -> list[dict[str, Any]]:
    """The engagements the client holds a live client membership of: name, client name, period, status and the
    auditor organization's display name. Nothing else about the engagement."""

    rows = (await db.execute(
        text("SELECT e.id, e.name, e.client_name, e.reporting_period_start, e.reporting_period_end, e.status, "
             "o.name AS auditor_name FROM engagements e "
             "JOIN engagement_members m ON m.engagement_id = e.id AND m.user_id = :uid AND m.access = 'client' "
             "AND m.removed_at IS NULL JOIN organizations o ON o.id = e.org_id "
             "WHERE e.org_id = :org ORDER BY e.updated_at DESC, e.id"),
        {"uid": user.id, "org": user.org_id})).mappings().all()
    return [{
        "id": str(r["id"]), "name": r["name"], "clientName": r["client_name"],
        "periodStart": r["reporting_period_start"].isoformat() if r["reporting_period_start"] else None,
        "periodEnd": r["reporting_period_end"].isoformat() if r["reporting_period_end"] else None,
        "status": r["status"], "auditorName": r["auditor_name"],
    } for r in rows]


def _category_labels(settings: Mapping[str, Any] | None) -> dict[str, str]:
    labels: dict[str, str] = {}
    for tab in rts.TABS:
        for node in rts.walk(rts.system_nodes(tab)):
            labels[node["key"]] = node["label"]
    for entry in rts.stored_categories(settings):
        labels[entry["key"]] = entry["label"]
    return labels


def _category_of(ask: Mapping[str, Any], labels: Mapping[str, str]) -> tuple[str, str]:
    """(key, label) of the group a request is shown in: its stored category when it is a known node, else the
    one 'Other requests' group. Labels are the Requests tree's own names; a fuel node nobody named here falls
    back to its id, made readable."""

    key = rts.key_of(ask)
    if key and key in labels:
        return key, labels[key]
    if key and rts.looks_like_fuel_key(key):
        return key, key.split(":", 1)[1].replace("-", " ").replace("_", " ").capitalize()
    return "other", "Other requests"


def _sent_at(ask: Mapping[str, Any]) -> str | None:
    history = ask.get("history")
    if isinstance(history, list):
        for event in history:
            if isinstance(event, Mapping) and event.get("kind") == "sent" and isinstance(event.get("at"), str):
                return event["at"]
    return None


def _request_view(ask: Mapping[str, Any], activity: rs.Activity | None) -> dict[str, Any]:
    source = rts.source_of(ask)
    act = activity or rs.NO_ACTIVITY
    state = ask.get("state")
    number = ask.get("requestNumber")
    return {
        "id": ask.get("id"),
        "requestNumber": number if isinstance(number, int) and not isinstance(number, bool) else None,
        "title": source.get("itemLabel"),
        "text": ask.get("whatIsNeeded"),
        "type": ask.get("type"),
        "status": rs.derive_status(state, act.last_reply_kind),
        "createdAt": ask.get("raisedAt"),
        "sentAt": _sent_at(ask),
        "lastActivityAt": rs.last_activity_at(ask, act),
        "replyCount": act.reply_count,
        "fileCount": act.file_count,
    }


async def requests_of(db: AsyncSession, engagement: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The requests that were sent (a ``not_yet_sent`` draft, and anything in a state this version does not know,
    is not here), grouped by category: ``[{key, label, requests: [...]}]``, groups by name, requests by when
    they were raised."""

    items = await workpaper_item_service.list_items(db, engagement["id"], replies.KIND)
    sent = [i["payload"] for i in items if isinstance(i["payload"], dict) and i["payload"].get("state") in _SENT_STATES
            and isinstance(i["payload"].get("id"), str)]
    activity = await replies.activity(db, engagement["id"], [str(a["id"]) for a in sent])
    labels = _category_labels(engagement.get("settings"))
    groups: dict[str, dict[str, Any]] = {}
    for ask in sent:
        key, label = _category_of(ask, labels)
        group = groups.setdefault(key, {"key": key, "label": label, "requests": []})
        group["requests"].append(_request_view(ask, activity.get(str(ask["id"]))))
    for group in groups.values():
        group["requests"].sort(key=lambda r: (str(r["createdAt"] or ""), str(r["id"])))
    return sorted(groups.values(), key=lambda g: (g["key"] == "other", g["label"].casefold(), g["key"]))


def portal_reply(reply: Mapping[str, Any], me: uuid.UUID) -> dict[str, Any] | None:
    """One reply as a client sees it, or None when they do not (a deleted reply). Team and client replies show who
    wrote them by name; any other kind of line (a system line) shows only that the audit team saved something."""

    if reply.get("deleted"):
        return None
    kind = reply.get("authorKind")
    if kind not in (rs.TEAM, rs.CLIENT):
        return {"id": reply["id"], "kind": "system", "authorName": None, "mine": False, "body": SYSTEM_LINE,
                "createdAt": reply["createdAt"], "files": []}
    return {"id": reply["id"], "kind": kind, "authorName": reply["authorName"],
            "mine": str(reply.get("authorUserId")) == str(me), "body": reply["body"], "createdAt": reply["createdAt"],
            "files": [{k: f[k] for k in ("id", "name", "type", "size", "pageCount")} for f in reply["files"]]}


async def thread_of(db: AsyncSession, engagement: Mapping[str, Any], ask_id: str, user: CurrentUser) -> dict[str, Any]:
    """The request and its replies, oldest first. A draft (not sent) or unknown request is 404
    ``request_not_found``: a client cannot tell the two apart."""

    try:
        ask, found = await replies.thread(db, engagement, ask_id)
    except replies.ReplyError as exc:
        raise PortalError(exc.status, exc.code) from exc
    if ask.get("state") not in _SENT_STATES:
        raise PortalError(404, "request_not_found")
    activity = (await replies.activity(db, engagement["id"], [ask_id])).get(ask_id)
    view = _request_view(ask, activity)
    visible = [r for r in (portal_reply(x, user.id) for x in found) if r is not None]
    return {"request": view, "replies": visible}


async def sent_request_or_404(db: AsyncSession, engagement: Mapping[str, Any], ask_id: str) -> None:
    """The reply routes' gate: the request exists in this engagement and has been sent."""

    try:
        ask = await replies.load_ask(db, engagement, ask_id)
    except replies.ReplyError as exc:
        raise PortalError(exc.status, exc.code) from exc
    if ask.get("state") not in _SENT_STATES:
        raise PortalError(404, "request_not_found")


# --- hooks and events ----------------------------------------------------------------------

async def record_client_event(db: AsyncSession, event: str, engagement: Mapping[str, Any], user: CurrentUser,
                              meta: Mapping[str, Any], metadata: dict[str, Any]) -> None:
    """``client_reply_added`` / ``client_upload``: ids and counts only."""

    await _audit(db, event, org_id=engagement["org_id"], actor=actor_of(user, meta), engagement_id=engagement["id"],
                 metadata=metadata)


async def on_client_activity(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, *, kind: str,
                             ask_id: str | None = None) -> None:
    """THE hook for BE-10 (notifications for client actions): called once after a client reply (``kind``
    ``reply``, with ``ask_id``) or a client upload (``kind`` ``upload``), in the request's transaction. It does
    nothing yet; BE-10 puts the in-app notification and the email to the team here and nowhere else."""

    return None
