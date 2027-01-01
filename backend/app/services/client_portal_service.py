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

import hashlib
import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser
from backend.app.services import engagement_member_service as members
from backend.app.services import invite_service
from backend.app.services import request_notification_service as notifications
from backend.app.services import request_reply_service as replies
from backend.app.services import request_service as rs
from backend.app.services import request_tree_service as rts
from backend.app.services import workpaper_item_service
from backend.app.services.audit_log import write_audit_event
from backend.app.services.engagement_setup import present_settings
from backend.app.services.invite_service import PendingInvite
from backend.app.services.org_user_service import revoke_user_sessions
from backend.app.services.task_service import PendingEmail

CLIENT = "client"
SYSTEM_LINE = "Saved by the audit team"
_EMAIL = re.compile(r"^[^@\s,;<>\"'\\\x00-\x1f\x7f]+@[^@\s,;<>\"'\\\x00-\x1f\x7f]+\.[^@\s,;<>\"'\\\x00-\x1f\x7f]+\Z")
_SENT_STATES = (rs.REQUESTED, rs.RESOLVED, rs.WITHDRAWN)
MAX_CLIENT_USERS = 200  # active + invited client users per org; they take no paid team seat
UPLOADS_PER_HOUR = 50  # files one client may upload through the portal per hour
DONES_PER_HOUR = 20  # "Done" presses one client may have recorded per hour (all engagements)
DONE_REPEAT_WINDOW = timedelta(minutes=10)  # a repeat inside it with nothing new is the same Done
MAX_DONE_NOTE = 2000


def was_sent(ask: Mapping[str, Any]) -> bool:
    """Whether the request was ever SENT to the client: it carries a request number, or its history has a ``sent``
    event. This, not the state, is what makes a request visible: a draft withdrawn before it was sent has the state
    ``withdrawn`` but was never sent, and the client must never see it."""

    number = ask.get("requestNumber")
    if isinstance(number, int) and not isinstance(number, bool):
        return True
    history = ask.get("history")
    return isinstance(history, list) and any(isinstance(e, Mapping) and e.get("kind") == "sent" for e in history)


def client_visible(ask: Mapping[str, Any]) -> bool:
    return isinstance(ask, Mapping) and ask.get("state") in _SENT_STATES and was_sent(ask)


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


async def roles_of_email_anywhere(db: AsyncSession, email: str) -> set[str]:
    """The roles of the live users with this email in ANY org (one email is one user across orgs). Row-level
    security hides other orgs, so the lookup runs in provider scope for this one read, then the request's own
    scope is put back exactly as it was. Returns roles only."""

    scope = (await db.execute(text("SELECT current_setting('app.is_provider', true) AS p, "
                                   "current_setting('app.tenant_id', true) AS t"))).mappings().one()
    await db.execute(text("SELECT set_config('app.is_provider', 'true', true), set_config('app.tenant_id', '', true)"))
    found = (await db.execute(text("SELECT DISTINCT role FROM users WHERE email = :email AND status <> 'deleted'"),
                              {"email": email})).scalars().all()
    await db.execute(text("SELECT set_config('app.is_provider', :p, true), set_config('app.tenant_id', :t, true)"),
                     {"p": scope["p"] or "false", "t": scope["t"] or ""})
    return set(found)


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
    if existing is None and any(role != CLIENT for role in await roles_of_email_anywhere(db, email)):
        raise PortalError(409, "email_is_team_user")  # a team user of another org is the same person
    if existing is not None and existing["status"] not in ("invited", "active"):
        raise PortalError(409, "client_suspended")

    pending: PendingInvite | None = None
    new_user = False
    if existing is None:
        await invite_service.enforce_invite_quota(db, actor, str(org_id), 1)
        await check_client_cap(db, org_id)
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


async def check_client_cap(db: AsyncSession, org_id: Any) -> None:
    """A separate cap for client users (they take no paid team seat): 422 ``client_limit_reached``."""

    used = (await db.execute(
        text("SELECT count(*) FROM users WHERE org_id = :org AND role = 'client' AND status IN ('invited', 'active')"),
        {"org": org_id})).scalar_one()
    if used >= MAX_CLIENT_USERS:
        raise PortalError(422, "client_limit_reached")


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
                 meta: Mapping[str, Any], *, reason: str = "admin", strict: bool = True) -> bool:
    """Remove the contact's access to this engagement. True when something was removed. A contact that was never
    given access is 404 ``no_portal_access``; one already revoked is a no-op (False). Works for a contact that has
    since been removed from Setup (the id is the key). When the client user has no engagement left, their sessions
    end and an unaccepted invite link stops working. ``reason`` is recorded on the audit event (``admin``, or
    ``contact_removed`` / ``contact_email_changed`` from the Setup save); ``strict=False``: a contact that was never
    given access is not an error."""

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
        if ever is None and strict:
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
                     metadata={"contact_id": contact_id, "user_id": str(user_id), "sessions_revoked": sessions,
                               "reason": reason})
    return True


def contact_emails(settings: Mapping[str, Any] | None, engagement_id: Any) -> dict[str, str]:
    shown = present_settings(dict(settings) if isinstance(settings, Mapping) else None, engagement_id) or {}
    return {c["id"]: str(c.get("email") or "").strip().lower() for c in shown.get("clientContacts") or []
            if isinstance(c, dict) and isinstance(c.get("id"), str)}


async def revoke_changed_contacts(db: AsyncSession, engagement: Mapping[str, Any], before: Mapping[str, Any] | None,
                                  after: Mapping[str, Any] | None, actor_user: CurrentUser,
                                  meta: Mapping[str, Any]) -> list[str]:
    """The Setup save hook: a contact that was removed, or whose email changed, loses its client access at once
    (and the client's sessions end if it was their last engagement). Returns the contact ids revoked."""

    old = contact_emails(before, engagement["id"])
    new = contact_emails(after, engagement["id"])
    revoked: list[str] = []
    for contact_id, email in old.items():
        if contact_id not in new:
            reason = "contact_removed"
        elif new[contact_id] != email:
            reason = "contact_email_changed"
        else:
            continue
        if await revoke(db, engagement, contact_id, actor_user, meta, reason=reason, strict=False):
            revoked.append(contact_id)
    return revoked


async def engagement_service_lock(db: AsyncSession, engagement_id: Any) -> None:
    from backend.app.services import engagement_service

    await engagement_service.lock_engagement(db, str(engagement_id))


# --- the portal status of each contact -----------------------------------------------------

def _stamp(value: datetime | None) -> str | None:
    return rs.stamp(value) if value is not None else None


async def portal_statuses(db: AsyncSession, engagement_id: Any, contact_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """``{contact_id: {status, userId, invitedAt, lastLoginAt, lastDoneAt}}`` for these contacts, in one query. ``status``:
    ``none`` (never invited), ``invited`` (live access, invite not accepted), ``active`` (live access, signed up),
    ``revoked`` (access removed, or the client user suspended). ``lastDoneAt``: when that client last pressed Done on
    this engagement (None if never). Derived from the memberships and the user, never stored in settings."""

    out = {cid: {"status": "none", "userId": None, "invitedAt": None, "lastLoginAt": None, "lastDoneAt": None}
           for cid in contact_ids}
    if not contact_ids:
        return out
    rows = (await db.execute(
        text("SELECT m.contact_id, m.user_id, m.added_at, m.removed_at, u.status AS user_status, u.last_login_at "
             "FROM engagement_members m JOIN users u ON u.id = m.user_id "
             "WHERE m.engagement_id = :eid AND m.access = 'client' AND m.contact_id = ANY(:cids) "
             "AND u.status <> 'deleted' ORDER BY m.added_at, m.id"),
        {"eid": engagement_id, "cids": list(contact_ids)})).mappings().all()
    done = {str(r["user_id"]): r["last_done"] for r in (await db.execute(
        text("SELECT user_id, max(created_at) AS last_done FROM client_done_events WHERE engagement_id = :eid "
             "GROUP BY user_id"), {"eid": engagement_id})).mappings().all()}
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
                                  "lastLoginAt": _stamp(row["last_login_at"]),
                                  "lastDoneAt": _stamp(done.get(str(row["user_id"])))}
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
    """The engagements the client holds a live client membership of: name, client name, period, status, the
    auditor organization's display name and when this client last pressed Done (``lastDoneAt``, None if never).
    Nothing else about the engagement."""

    rows = (await db.execute(
        text("SELECT e.id, e.name, e.client_name, e.reporting_period_start, e.reporting_period_end, e.status, "
             "o.name AS auditor_name, (SELECT max(d.created_at) FROM client_done_events d WHERE d.engagement_id = e.id "
             "AND d.user_id = :uid) AS last_done_at FROM engagements e "
             "JOIN engagement_members m ON m.engagement_id = e.id AND m.user_id = :uid AND m.access = 'client' "
             "AND m.removed_at IS NULL JOIN organizations o ON o.id = e.org_id "
             "WHERE e.org_id = :org ORDER BY e.updated_at DESC, e.id"),
        {"uid": user.id, "org": user.org_id})).mappings().all()
    return [{
        "id": str(r["id"]), "name": r["name"], "clientName": r["client_name"],
        "periodStart": r["reporting_period_start"].isoformat() if r["reporting_period_start"] else None,
        "periodEnd": r["reporting_period_end"].isoformat() if r["reporting_period_end"] else None,
        "status": r["status"], "auditorName": r["auditor_name"], "lastDoneAt": _stamp(r["last_done_at"]),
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


def _request_view(ask: Mapping[str, Any], activity: rs.Activity | None,
                  counts: tuple[int, int]) -> dict[str, Any]:
    source = rts.source_of(ask)
    act = activity or rs.NO_ACTIVITY
    number = ask.get("requestNumber")
    return {
        "id": ask.get("id"),
        "requestNumber": number if isinstance(number, int) and not isinstance(number, bool) else None,
        "title": source.get("itemLabel"),
        "text": ask.get("whatIsNeeded"),
        "type": ask.get("type"),
        "status": rs.status_of(ask, act),
        "createdAt": ask.get("raisedAt"),
        "sentAt": _sent_at(ask),
        "lastActivityAt": rs.last_activity_at(ask, act),
        "replyCount": counts[0],
        "fileCount": counts[1],
    }


async def requests_of(db: AsyncSession, engagement: Mapping[str, Any],
                      user: CurrentUser) -> list[dict[str, Any]]:
    """The requests that were sent (a ``not_yet_sent`` draft, and anything in a state this version does not know,
    is not here), grouped by category: ``[{key, label, requests: [...]}]``, groups by name, requests by when
    they were raised."""

    items = await workpaper_item_service.list_items(db, engagement["id"], replies.KIND)
    sent = [i["payload"] for i in items if isinstance(i["payload"], dict) and client_visible(i["payload"])
            and isinstance(i["payload"].get("id"), str)]
    activity = await replies.activity(db, engagement["id"], [str(a["id"]) for a in sent])
    labels = _category_labels(engagement.get("settings"))
    counts = await visible_counts(db, engagement, user, await recorded_from(db, engagement, user.email))
    groups: dict[str, dict[str, Any]] = {}
    for ask in sent:
        key, label = _category_of(ask, labels)
        group = groups.setdefault(key, {"key": key, "label": label, "requests": []})
        group["requests"].append(
            _request_view(ask, activity.get(str(ask["id"])), counts.get(str(ask["id"]), (0, 0))))
    for group in groups.values():
        group["requests"].sort(key=lambda r: (str(r["createdAt"] or ""), str(r["id"])))
    return sorted(groups.values(), key=lambda g: (g["key"] == "other", g["label"].casefold(), g["key"]))


UPLOAD_LINE = "Uploaded by client: "  # the thread line of an upload on an Inquiry line: it is the file names


def _theirs_alone(body: Any, files: Any) -> bool:
    """Another contact's line that is nothing but their files: an upload line, or a reply with no words."""

    return str(body).startswith(UPLOAD_LINE) or bool(files and not body)


def email_mark(email: str) -> str:
    """What is kept of the address an emailed answer was recorded from: enough to know it again, not to read it."""

    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


async def recorded_from(db: AsyncSession, engagement: Mapping[str, Any], email: str) -> frozenset[str]:
    """The replies a team member recorded as emailed from this address. One recorded before the address was kept is
    not here: nobody can say for sure whose it is."""

    if not email:
        return frozenset()
    found = await db.execute(text(
        "SELECT metadata->>'reply_id' FROM audit_logs WHERE org_id = :o AND target_type = 'engagement' "
        "AND target_id = :e AND event_type = 'request_reply_added' AND metadata->>'contact_email_sha256' = :m"),
        {"o": engagement["org_id"], "e": str(engagement["id"]), "m": email_mark(email)})
    return frozenset(found.scalars())


async def for_the_contact(db: AsyncSession, engagement: Mapping[str, Any], found: Sequence[dict[str, Any]],
                          contact_ids: Sequence[str]) -> list[dict[str, Any]]:
    """A thread as a message to these contacts may be written from it: of the client's replies only those of the one
    contact it goes to, and none where it goes to more than one or to nobody named."""

    authors: set[str] = set()
    by_email: frozenset[str] = frozenset()
    if len(contact_ids) == 1:
        rows = await db.execute(text(
            "SELECT user_id FROM engagement_members WHERE engagement_id = :e AND contact_id = :c "
            "AND access = 'client' AND removed_at IS NULL"), {"e": engagement["id"], "c": contact_ids[0]})
        authors = {str(u) for u in rows.scalars()}
        by_email = await recorded_from(
            db, engagement, contact_emails(engagement.get("settings"), engagement["id"]).get(contact_ids[0], ""))
    return [r for r in found
            if r["authorKind"] != rs.CLIENT or str(r["authorUserId"]) in authors or r["id"] in by_email]


async def visible_counts(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser,
                         by_email: frozenset[str]) -> dict[str, tuple[int, int]]:
    """(replies, files) of each request as this client sees its thread."""

    rows = await db.execute(text(
        "SELECT r.id::text AS id, r.ask_id, r.author_kind, r.author_user_id, r.body, "
        "(SELECT count(*) FROM request_reply_files f WHERE f.reply_id = r.id) AS files "
        "FROM request_replies r WHERE r.engagement_id = :e AND r.deleted_at IS NULL AND r.author_kind <> :system "
        "AND NOT r.opening"), {"e": engagement["id"], "system": replies.SYSTEM})
    counts: dict[str, tuple[int, int]] = {}
    for row in rows.mappings():
        theirs = row["author_kind"] == rs.CLIENT and row["author_user_id"] != user.id and row["id"] not in by_email
        if theirs and _theirs_alone(row["body"], row["files"]):
            continue
        said, files = counts.get(row["ask_id"], (0, 0))
        counts[row["ask_id"]] = (said + 1, files + (0 if theirs else int(row["files"])))
    return counts


def portal_reply(reply: Mapping[str, Any], me: uuid.UUID,
                 by_email: frozenset[str] = frozenset()) -> dict[str, Any] | None:
    """One reply as a client sees it, or None when they do not (a deleted reply). Team and client replies show who
    wrote them by name; any other kind of line (a system line) shows only that the audit team saved something."""

    if reply.get("deleted"):
        return None
    kind = reply.get("authorKind")
    if kind not in (rs.TEAM, rs.CLIENT):
        return {"id": reply["id"], "kind": "system", "authorName": None, "mine": False, "body": SYSTEM_LINE,
                "createdAt": reply["createdAt"], "files": []}
    mine = str(reply.get("authorUserId")) == str(me)
    files = reply["files"]
    # another contact's file names and files are theirs (open question)
    if kind == rs.CLIENT and not mine and reply["id"] not in by_email:
        if _theirs_alone(reply["body"], files):
            return None
        files = []
    return {"id": reply["id"], "kind": kind, "authorName": reply["authorName"], "mine": mine, "body": reply["body"],
            "createdAt": reply["createdAt"],
            "files": [{k: f[k] for k in ("id", "name", "type", "size", "pageCount")} for f in files]}


async def own_or_team_file(db: AsyncSession, engagement: Mapping[str, Any], reply_id: str, user: CurrentUser) -> None:
    """404 ``file_not_found`` for a file on another contact's reply, as for a file that is not there. A reply id that
    names nothing is left to the route's own checks."""

    try:
        rid = uuid.UUID(reply_id)
    except ValueError:
        return
    if str(rid) in await recorded_from(db, engagement, user.email):
        return
    row = (await db.execute(
        text("SELECT author_kind, author_user_id FROM request_replies WHERE id = :r AND engagement_id = :e"),
        {"r": rid, "e": engagement["id"]})).first()
    if row is not None and row.author_kind == rs.CLIENT and row.author_user_id != user.id:
        raise PortalError(404, "file_not_found")


async def thread_of(db: AsyncSession, engagement: Mapping[str, Any], ask_id: str, user: CurrentUser) -> dict[str, Any]:
    """The request and its replies, oldest first. A draft (not sent) or unknown request is 404
    ``request_not_found``: a client cannot tell the two apart."""

    try:
        ask, found = await replies.thread(db, engagement, ask_id)
    except replies.ReplyError as exc:
        raise PortalError(exc.status, exc.code) from exc
    if not client_visible(ask):
        raise PortalError(404, "request_not_found")
    activity = (await replies.activity(db, engagement["id"], [ask_id])).get(ask_id)
    by_email = await recorded_from(db, engagement, user.email)
    counts = await visible_counts(db, engagement, user, by_email)
    view = _request_view(ask, activity, counts.get(ask_id, (0, 0)))
    visible = [r for r in (portal_reply(x, user.id, by_email) for x in found) if r is not None]
    return {"request": view, "replies": visible}


async def sent_request_or_404(db: AsyncSession, engagement: Mapping[str, Any], ask_id: str) -> dict[str, Any]:
    """The routes' gate: the request exists in this engagement and was sent to the client (a draft, including one
    withdrawn before it was sent, is 404 ``request_not_found``). Returns the request."""

    try:
        ask = await replies.load_ask(db, engagement, ask_id)
    except replies.ReplyError as exc:
        raise PortalError(exc.status, exc.code) from exc
    if not client_visible(ask):
        raise PortalError(404, "request_not_found")
    return ask


# --- uploads --------------------------------------------------------------------------------

async def check_upload_rate(db: AsyncSession, user: CurrentUser, count: int) -> None:
    """429 ``too_many_uploads`` (with ``Retry-After``) when ``count`` more files would pass 50 per client per
    hour, general uploads and reply files together. Counted from the audit trail (``client_upload`` and
    ``client_reply_added`` events carry ``file_count``), serialized per client by an advisory lock held until the
    request's transaction commits (which is when its own event becomes visible), so concurrent requests cannot
    both pass."""

    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"client-upload:{user.id}"})
    row = (await db.execute(
        text("SELECT COALESCE(sum((metadata->>'file_count')::int), 0) AS n, min(created_at) AS oldest "
             "FROM audit_logs WHERE event_type IN ('client_upload', 'client_reply_added') AND actor_user_id = :uid "
             "AND created_at > now() - interval '1 hour'"), {"uid": user.id})).mappings().one()
    if int(row["n"]) + count > UPLOADS_PER_HOUR:
        wait = 3600
        if row["oldest"] is not None:
            wait = max(1, int((row["oldest"] + timedelta(hours=1) - datetime.now(UTC)).total_seconds()) + 1)
        raise HTTPException(status_code=429, detail="too_many_uploads", headers={"Retry-After": str(wait)})


async def file_in_client_inbox(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser,
                               document_id: str) -> None:
    """File an uploaded document in the Evidence tree's "Uploaded by client" folder (Supporting documents). It is
    saved the way a reviewer's move is (a document decision with a placement ``* -> supporting:client_uploads``), so
    whatever the reading finds, its records stay there, feed no calculation, and are reviewed like any other until
    someone moves the document onto a line."""

    from backend.app.services import calculation_lines as cl

    await workpaper_item_service.save_item(
        db, org_id=engagement["org_id"], engagement_id=engagement["id"], kind="document", item_key=document_id,
        payload={"documentId": document_id, "placements": [{"from": cl.ALL_PLACES, "to": cl.CLIENT_UPLOADS}]},
        user_id=user.id)


async def upload_is_filed(db: AsyncSession, engagement: Mapping[str, Any], document_id: str) -> bool:
    """Whether :func:`file_in_client_inbox` was committed for the document (or someone has since moved it)."""

    found = await db.execute(
        text("SELECT 1 FROM workpaper_items WHERE engagement_id = :e AND kind = 'document' AND item_key = :k"),
        {"e": engagement["id"], "k": document_id})
    return found.first() is not None


# --- hooks and events ----------------------------------------------------------------------

async def record_client_event(db: AsyncSession, event: str, engagement: Mapping[str, Any], user: CurrentUser,
                              meta: Mapping[str, Any], metadata: dict[str, Any]) -> None:
    """``client_reply_added`` / ``client_upload`` / ``client_done``: ids and counts only."""

    await _audit(db, event, org_id=engagement["org_id"], actor=actor_of(user, meta), engagement_id=engagement["id"],
                 metadata=metadata)


async def on_client_activity(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, *, kind: str,
                             ask_id: str | None = None) -> list[PendingEmail]:
    """THE hook for what a client did, called once, in the action's transaction: after a reply (``kind`` ``reply``,
    with ``ask_id``), an upload (``upload``) or the client pressing "Done" (``client_done``, BE-8b). It writes the
    team's in-app notifications (``request_notification_service``) and RETURNS the emails to send after the commit;
    the route hands them to ``schedule_emails``. An unknown kind tells nobody."""

    return await notifications.on_client_activity(db, engagement, user, kind=kind, ask_id=ask_id)


# --- "Done" -----------------------------------------------------------------------------------

def _done_view(row: Any) -> dict[str, Any]:
    return {"doneAt": rs.stamp(row["created_at"]), "uploadsSinceLastDone": int(row["upload_count"]),
            "repliesSinceLastDone": int(row["reply_count"])}


async def mark_done(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, meta: Mapping[str, Any],
                    note: str | None) -> tuple[dict[str, Any], list[PendingEmail]]:
    """The client's Done button. Records a ``client_done_events`` row with the files and replies this client sent
    to the engagement since their previous Done, writes the audit event ``client_done`` (ids and counts, never the
    note) and calls the notification hook. Idempotent: a repeat within 10 minutes of the last Done with nothing new
    since (no upload, no reply) answers that Done again and writes nothing, so a double click notifies once; new
    files or replies make a new Done. 429 ``too_many_requests`` (with ``Retry-After``) past 20 recorded Dones per
    client per hour. Serialized per client by an advisory lock held to the end of the transaction."""

    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"client-done:{user.id}"})
    # Wait for an upload of this client that is in flight (the lock check_upload_rate holds until its commit).
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"client-upload:{user.id}"})
    last = (await db.execute(
        text("SELECT id, created_at, upload_count, reply_count, upload_total, reply_total, "
             "created_at > now() - make_interval(secs => :win) AS recent FROM client_done_events "
             "WHERE engagement_id = :eid AND user_id = :uid ORDER BY created_at DESC, id DESC LIMIT 1"),
        {"eid": engagement["id"], "uid": user.id, "win": DONE_REPEAT_WINDOW.total_seconds()})).mappings().first()
    # Running totals of everything this client sent to this engagement (files of uploads AND of replies; replies):
    # the audit trail is add-only, and "since the last Done" is the difference of totals, never a time comparison.
    totals = (await db.execute(
        text("SELECT COALESCE(sum(COALESCE((metadata->>'file_count')::int, 0)), 0) AS uploads, "
             "count(*) FILTER (WHERE event_type = 'client_reply_added') AS replies "
             "FROM audit_logs WHERE event_type IN ('client_upload', 'client_reply_added') AND actor_user_id = :uid "
             "AND engagement_id = :eid"),
        {"uid": user.id, "eid": engagement["id"]})).mappings().one()
    upload_total, reply_total = int(totals["uploads"]), int(totals["replies"])
    uploads = upload_total - (int(last["upload_total"]) if last else 0)
    replies_n = reply_total - (int(last["reply_total"]) if last else 0)
    if last is not None and last["recent"] and uploads <= 0 and replies_n <= 0:
        return _done_view(last), []  # nothing new: nobody is told again
    uploads, replies_n = max(uploads, 0), max(replies_n, 0)
    recorded = (await db.execute(
        text("SELECT count(*) AS n, min(created_at) AS oldest FROM client_done_events WHERE user_id = :uid "
             "AND created_at > now() - interval '1 hour'"), {"uid": user.id})).mappings().one()
    if int(recorded["n"]) >= DONES_PER_HOUR:
        wait = max(1, int((recorded["oldest"] + timedelta(hours=1) - datetime.now(UTC)).total_seconds()) + 1)
        raise HTTPException(status_code=429, detail="too_many_requests", headers={"Retry-After": str(wait)})
    made = (await db.execute(
        text("INSERT INTO client_done_events (org_id, engagement_id, user_id, note, upload_count, reply_count, "
             "upload_total, reply_total) VALUES (:org, :eid, :uid, :note, :uploads, :replies, :ut, :rt) "
             "RETURNING id, created_at, upload_count, reply_count"),
        {"org": engagement["org_id"], "eid": engagement["id"], "uid": user.id, "note": note, "uploads": uploads,
         "replies": replies_n, "ut": upload_total, "rt": reply_total})).mappings().one()
    await record_client_event(db, "client_done", engagement, user, meta, {
        "done_id": str(made["id"]), "upload_count": uploads, "reply_count": replies_n})
    emails = await on_client_activity(db, engagement, user, kind="client_done")
    return _done_view(made), emails
