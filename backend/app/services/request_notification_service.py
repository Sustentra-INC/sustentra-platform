"""BE-10: who is told what when something happens on a request (migration 0040).

A request is a ``workpaper_items`` row (kind ``ask``). Its people live in its payload:

* ``assignees``       team users (ids) the request is assigned to; each must be an active org admin or a live team
                      member of the engagement (422 ``not_a_member``);
* ``client_contacts`` Setup client contacts (``settings.clientContacts[].id``) the request is tagged to (422
                      ``unknown_contact``). A tagged contact is told only when they have portal access: a live client
                      membership of the engagement and an active client user.

Who gets which notification (never the person who caused it):

    request_assigned   a user was put on the request                 -> that assignee
    request_sent       the request was sent, or a contact was tagged
                       on a request that is already sent             -> the tagged contacts with portal access
    request_reply      a client replied                              -> the assignees and the person who raised it
                       the team replied                              -> the tagged contacts with portal access
    request_follow_up  the team followed up                          -> the tagged contacts with portal access
    request_reopened   the team reopened a resolved request           -> the tagged contacts with portal access and
                                                                        the assignees (not the person who reopened it)
    client_upload      a client uploaded files (no request)          -> the engagement's team
    client_done        a client pressed "Done" (BE-8b)               -> the engagement's team

"The engagement's team" is its live team members; an engagement with none falls back to the org's active admins, so a
client's "Done" never goes nowhere. Admins see all of it in the engagement's activity view
(``GET /v1/engagements/{id}/requests/activity``) instead of being pinged for everything.

Every notification row is written in the action's own transaction. Emails are returned as ``PendingEmail`` and sent
AFTER the commit by ``task_service.deliver_task_emails`` (the existing sender, status tracking and "never raises"), so
an email problem is recorded as ``email_status = failed`` and can never fail the action. In-app notifications do not
depend on email at all.

Emails leave the platform, so they never carry a client name, engagement name, request title, value or file name: they
say only that something happened and link to the app or portal (a teammate's name in "<Name> assigned you a request" is
the one name, as for tasks). The in-app title may carry names. A notification write that fails is logged and skipped
(a savepoint), never failing the action it follows. A burst (many replies, many uploads) is ONE email per recipient per
ten minutes: the later rows are written with ``email_status = not_sent``. A send of several requests is one email per
client.

Audit events (ids and counts, never text): ``request_people_changed``, ``request_follow_up``.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import CurrentUser
from backend.app.core.config import get_settings
from backend.app.services import request_service as rs
from backend.app.services import workpaper_item_service
from backend.app.services.engagement_setup import present_settings
from backend.app.services.audit_log import write_audit_event
from backend.app.services.task_service import PendingEmail, deliver_task_emails
from backend.app.services.otp_delivery import usable_reply_to

logger = logging.getLogger("sustentra.request_notifications")

ASK = "ask"
ASSIGNED = "request_assigned"
SENT = "request_sent"
REPLY = "request_reply"
FOLLOW_UP = "request_follow_up"
CLIENT_UPLOAD = "client_upload"
CLIENT_DONE = "client_done"
REOPENED = "request_reopened"  # migration 0050
INQUIRY_SENT = "inquiry_sent"  # migration 0065; the client's only
REQUEST_KINDS = (ASSIGNED, SENT, REPLY, FOLLOW_UP, CLIENT_UPLOAD, CLIENT_DONE, REOPENED)

MAX_PEOPLE = 50  # assignees, and tagged contacts, per request
MAX_TITLE = 300
BURST_MINUTES = 10  # replies and uploads within this window are one email per recipient
FOLLOW_UP_EVERY_SECONDS = 3600
DEFAULT_FOLLOW_UP_TEXT = "Following up on this request."

TEAM_FOOTER = "For your security, request details, file names and client names are never sent by email."
CLIENT_FOOTER = "For your security, values and file contents are never sent by email."


class NotificationError(Exception):
    """A refusal: the HTTP status and the ``detail`` code."""

    def __init__(self, status: int, code: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(code)
        self.status, self.code, self.headers = status, code, headers


# --- small helpers -----------------------------------------------------------------------------------

def _clip(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def title_of(ask: Mapping[str, Any]) -> str:
    """What the request is called to people: its item label, else its id."""

    source = ask.get("source")
    label = source.get("itemLabel") if isinstance(source, Mapping) else None
    return _clip(" ".join(str(label or ask.get("id") or "A request").split()), MAX_TITLE)


def _ids(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def assignees_of(ask: Mapping[str, Any]) -> list[str]:
    return _ids(ask.get("assignees"))


def contacts_of(ask: Mapping[str, Any]) -> list[str]:
    return _ids(ask.get("client_contacts"))


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _full(path: str) -> str:
    return get_settings().public_base_url.rstrip("/") + path


def team_link(engagement_id: Any, ask_id: str | None = None) -> str:
    query = {"view": "evidence", "e": str(engagement_id), **({"ask": ask_id} if ask_id else {})}
    return "/?" + urlencode(query)


def client_link(engagement_id: Any, ask_id: str | None = None) -> str:
    query = {"e": str(engagement_id), **({"ask": ask_id} if ask_id else {})}
    return "/portal?" + urlencode(query)


def requester_of(ask: Mapping[str, Any]) -> uuid.UUID | None:
    """The user who raised the request: the actor of its first history event."""

    history = ask.get("history")
    if isinstance(history, list) and history and isinstance(history[0], Mapping):
        return _uuid(history[0].get("actorUserId"))
    return None


# --- who is who --------------------------------------------------------------------------------------

async def _team_users(db: AsyncSession, engagement: Mapping[str, Any], ids: Sequence[Any]) -> list[dict[str, Any]]:
    """Of these ids, the people who may still see this engagement: active non-client users of the org who are live
    team members of it or org admins (as ``validate_people``). Someone removed from the engagement, suspended or
    erased is not told."""

    keys = [k for k in (_uuid(i) for i in ids) if k is not None]
    if not keys:
        return []
    rows = (await db.execute(
        text("SELECT u.id, u.email, u.role FROM users u WHERE u.org_id = :org AND u.status = 'active' "
             "AND u.role <> 'client' AND u.id = ANY(CAST(:ids AS uuid[])) AND (u.role = 'org_admin' OR EXISTS ("
             "SELECT 1 FROM engagement_members m WHERE m.engagement_id = :eid AND m.user_id = u.id "
             "AND m.access = 'member' AND m.removed_at IS NULL)) ORDER BY u.email"),
        {"org": engagement["org_id"], "eid": engagement["id"], "ids": keys})).mappings().all()
    return [dict(r) for r in rows]


async def engagement_team(db: AsyncSession, engagement: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The engagement's live team members (active users); with none, the org's active admins."""

    rows = (await db.execute(
        text("SELECT DISTINCT u.id, u.email, u.role FROM engagement_members m JOIN users u ON u.id = m.user_id "
             "WHERE m.engagement_id = :eid AND m.access = 'member' AND m.removed_at IS NULL AND u.org_id = :org "
             "AND u.status = 'active' AND u.role <> 'client' ORDER BY u.email"),
        {"eid": engagement["id"], "org": engagement["org_id"]})).mappings().all()
    if rows:
        return [dict(r) for r in rows]
    admins = (await db.execute(
        text("SELECT id, email, role FROM users WHERE org_id = :org AND status = 'active' AND role = 'org_admin' "
             "ORDER BY email"), {"org": engagement["org_id"]})).mappings().all()
    return [dict(r) for r in admins]


async def client_users(db: AsyncSession, engagement: Mapping[str, Any], contact_ids: Sequence[str]) -> list[dict[str, Any]]:
    """The tagged contacts who have portal access: a live client membership of this engagement and an active client
    user. A contact never invited, revoked, suspended or not yet signed up is not here, so gets nothing."""

    if not contact_ids:
        return []
    rows = (await db.execute(
        text("SELECT DISTINCT ON (u.id) u.id, u.email, m.contact_id FROM engagement_members m "
             "JOIN users u ON u.id = m.user_id WHERE m.engagement_id = :eid AND m.access = 'client' "
             "AND m.removed_at IS NULL AND m.contact_id = ANY(:cids) AND u.org_id = :org AND u.role = 'client' "
             "AND u.status = 'active' ORDER BY u.id, m.added_at DESC"),
        {"eid": engagement["id"], "org": engagement["org_id"], "cids": list(contact_ids)})).mappings().all()
    return [dict(r) for r in rows]


def name_of(user: CurrentUser) -> str:
    return rs.actor_of(user).name[:200]


# --- people on a request -----------------------------------------------------------------------------

async def validate_people(db: AsyncSession, engagement: Mapping[str, Any], assignees: Sequence[str] | None,
                          contacts: Sequence[str] | None) -> tuple[list[str] | None, list[str] | None]:
    """The cleaned lists (duplicates removed, order kept; None stays None = "not given"), or the refusal."""

    clean_assignees: list[str] | None = None
    clean_contacts: list[str] | None = None
    if assignees is not None:
        parsed: list[uuid.UUID] = []
        for value in assignees:
            key = _uuid(value)
            if key is None:
                raise NotificationError(422, "not_a_member")
            if key not in parsed:
                parsed.append(key)
        if len(parsed) > MAX_PEOPLE:
            raise NotificationError(422, "too_many_people")
        if parsed:
            found = (await db.execute(
                text("SELECT u.id, u.role, EXISTS (SELECT 1 FROM engagement_members m WHERE m.engagement_id = :eid "
                     "AND m.user_id = u.id AND m.access = 'member' AND m.removed_at IS NULL) AS on_team "
                     "FROM users u WHERE u.org_id = :org AND u.status = 'active' AND u.role <> 'client' "
                     "AND u.id = ANY(CAST(:ids AS uuid[]))"),
                {"eid": engagement["id"], "org": engagement["org_id"], "ids": parsed})).mappings().all()
            allowed = {r["id"] for r in found if r["on_team"] or r["role"] == "org_admin"}
            if any(key not in allowed for key in parsed):
                raise NotificationError(422, "not_a_member")
        clean_assignees = [str(k) for k in parsed]
    if contacts is not None:
        unique = list(dict.fromkeys(contacts))
        if len(unique) > MAX_PEOPLE:
            raise NotificationError(422, "too_many_people")
        shown = present_settings(engagement.get("settings"), engagement["id"]) or {}
        known = {c.get("id") for c in shown.get("clientContacts") or [] if isinstance(c, dict)}
        if any(c not in known for c in unique):
            raise NotificationError(422, "unknown_contact")
        clean_contacts = unique
    return clean_assignees, clean_contacts


# --- writing notifications ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Mail:
    """The email that goes with a notification (the ``request_notice`` template)."""

    headline: str
    link_path: str
    detail: str = ""
    link_label: str = "Sign in to see the details"
    footer: str = TEAM_FOOTER
    subject: str | None = None


async def _recently_emailed(db: AsyncSession, org_id: Any, user_id: Any, kind: str, engagement_id: Any,
                            ask_id: str | None) -> bool:
    return (await db.execute(
        text("SELECT 1 FROM notifications WHERE org_id = :org AND user_id = :uid AND kind = :kind "
             "AND engagement_id = :eid AND COALESCE(ask_id, '') = COALESCE(CAST(:ask AS text), '') "
             "AND email_status <> 'not_sent' AND created_at > now() - make_interval(mins => :mins) LIMIT 1"),
        {"org": org_id, "uid": user_id, "kind": kind, "eid": engagement_id, "ask": ask_id, "mins": BURST_MINUTES},
    )).first() is not None


async def _notify(db: AsyncSession, engagement: Mapping[str, Any], recipients: Sequence[Mapping[str, Any]], *,
                  kind: str, ask_id: str | None, title: str, link: str, mail: Mail | None,
                  burst: bool = False, only_first_email: bool = False) -> list[PendingEmail]:
    """One notification row per recipient, and the emails to send after the commit. ``burst``: an email only when
    the recipient had none of this kind for this request in the last ten minutes. ``only_first_email``: this call
    emails each recipient once (the caller writes several rows per recipient; see ``notify_sent``)."""

    pending: list[PendingEmail] = []
    emailed: set[Any] = set()
    for person in recipients:
        send = mail is not None and not (only_first_email and person["id"] in emailed)
        if send and burst:
            send = not await _recently_emailed(db, engagement["org_id"], person["id"], kind, engagement["id"], ask_id)
        try:
            async with db.begin_nested():  # a failed write rolls back to here and never fails the action
                nid = (await db.execute(
                    text("INSERT INTO notifications (org_id, user_id, kind, engagement_id, ask_id, title, link, "
                         "email_status) VALUES (:org, :uid, :kind, :eid, :ask, :title, :link, :status) RETURNING id"),
                    {"org": engagement["org_id"], "uid": person["id"], "kind": kind, "eid": engagement["id"],
                     "ask": ask_id, "title": _clip(title, MAX_TITLE), "link": link,
                     "status": "pending" if send else "not_sent"},
                )).scalar_one()
        except Exception:  # noqa: BLE001
            logger.exception("request notification could not be written (kind %s)", kind)
            continue
        if send and mail is not None:
            emailed.add(person["id"])
            pending.append(PendingEmail(nid, str(person["email"]), "request_notice", {
                "email_subject": mail.subject or mail.headline, "headline": mail.headline, "detail": mail.detail,
                "link": _full(mail.link_path), "link_label": mail.link_label, "footer": mail.footer}))
    return pending


# --- R-5: the message a person wrote when sending requests ---------------------------------------------

MAX_SUBJECT = 160  # the most an email subject shows (otp_delivery.MAX_SUBJECT_CHARS)
MAX_MESSAGE = 6000
MAX_RECIPIENTS = 10
_SENT_BY = "Sent by {firm} through Sustentra."
_NOT_READ = " Replies to this email are not read."


def message_footer(firm: str, with_link: bool) -> str:
    if with_link:
        return _SENT_BY.format(firm=firm) + " Replies to this email are not read: answer in Sustentra through the link above."
    return _SENT_BY.format(firm=firm) + _NOT_READ


_EMAIL_SHAPE = re.compile(r"^[^@\s,;<>\"'\\\x00-\x1f\x7f]+@[^@\s,;<>\"'\\\x00-\x1f\x7f]+\.[^@\s,;<>\"'\\\x00-\x1f\x7f]+\Z")


@dataclass(frozen=True)
class MessageRecipient:
    """A Setup client contact the message is for. ``email`` is None for a contact with no usable address (nothing is
    emailed to it); ``portal_access`` says whether the contact can already sign in to the portal."""

    contact_id: str
    name: str
    email: str | None
    portal_access: bool
    account_email: str | None = None  # the portal account's own address when it differs from the contact's


@dataclass(frozen=True)
class MessageEmail:
    """One email of a send, for the background task: the notification row it also settles (when the contact has
    portal access, the BE-10 row), and the requests it is about."""

    notification_ids: tuple[uuid.UUID, ...]
    to: str
    variables: dict[str, Any]
    contact_id: str
    ask_ids: tuple[str, ...]


async def resolve_recipients(db: AsyncSession, engagement: Mapping[str, Any],
                             wanted: Sequence[tuple[str | None, str | None]]) -> list[MessageRecipient]:
    """The Setup client contacts named by id and/or email. Only contacts of this engagement's Setup can be written to
    (422 ``unknown_recipient``): the endpoint never emails an address typed into the request. Duplicates collapse."""

    if len(wanted) > MAX_RECIPIENTS:
        raise NotificationError(422, "too_many_recipients")
    shown = present_settings(engagement.get("settings"), engagement["id"]) or {}
    contacts = [c for c in shown.get("clientContacts") or [] if isinstance(c, dict) and isinstance(c.get("id"), str)]
    by_id = {c["id"]: c for c in contacts}
    by_email = {str(c.get("email") or "").strip().lower(): c for c in contacts if str(c.get("email") or "").strip()}
    chosen: dict[str, dict[str, Any]] = {}
    for contact_id, email in wanted:
        contact = by_id.get(contact_id) if contact_id else None
        if contact is None and contact_id is None and email:
            contact = by_email.get(email.strip().lower())
        if contact is None:
            raise NotificationError(422, "unknown_recipient")
        if contact_id and email and str(contact.get("email") or "").strip().lower() != email.strip().lower():
            raise NotificationError(422, "unknown_recipient")  # the id and the address name different people
        chosen.setdefault(contact["id"], contact)
    portal = {u["contact_id"]: str(u["email"]).strip().lower() for u in await client_users(db, engagement, list(chosen))}
    out: list[MessageRecipient] = []
    for contact_id, contact in chosen.items():
        address = str(contact.get("email") or "").strip().lower()
        usable = address if address and len(address) <= 320 and _EMAIL_SHAPE.match(address) else None
        out.append(MessageRecipient(contact_id, _clip(str(contact.get("name") or "").strip(), 200), usable,
                                    contact_id in portal, portal.get(contact_id)))
    return out


def stored_message(subject: str | None, body: str | None, recipients: Sequence[MessageRecipient]) -> dict[str, Any] | None:
    """What a request keeps of the message it was sent with (null when the sender gave none of it)."""

    if subject is None and body is None and not recipients:
        return None
    return {"subject": subject, "body": body,
            "recipients": [{"contactId": r.contact_id, "name": r.name, "email": r.email} for r in recipients]}


async def check_message_budget(db: AsyncSession, org_id: Any, user_id: Any, emails: int) -> None:
    """Refuse (429 ``too_many_emails``, with Retry-After) a send whose typed-text emails would pass the hourly budget of
    the person or of the org. Counted from the ``request_sent`` and ``request_reply_added`` audit events of the last hour, under an org lock so two
    sends at once cannot both pass. Called before anything is saved or sent."""

    if emails <= 0:
        return
    cfg = get_settings()
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"request-message:{org_id}"})
    row = (await db.execute(
        text("SELECT COALESCE(sum(n), 0) AS org_total, COALESCE(sum(n) FILTER (WHERE uid = :uid), 0) AS mine, "
             "extract(epoch FROM min(at) + interval '1 hour' - now()) AS wait FROM ("
             "SELECT actor_user_id AS uid, (metadata->>'message_emails_queued')::int AS n, created_at AS at "
             "FROM audit_logs WHERE org_id = :org AND event_type IN ('request_sent', 'request_reply_added') "
             "AND metadata ? 'message_emails_queued' AND created_at > now() - interval '1 hour' "
             "UNION ALL SELECT sent_by, 1, sent_at FROM inquiry_lines WHERE org_id = :org "
             "AND email_result IN ('queued', 'sent', 'failed') AND sent_at > now() - interval '1 hour') AS queued"),
        {"org": org_id, "uid": user_id})).mappings().one()
    if row["mine"] + emails > cfg.request_message_user_per_hour or row["org_total"] + emails > cfg.request_message_org_per_hour:
        wait = max(60, min(3600, int(row["wait"] or 3600)))
        raise NotificationError(429, "too_many_emails", {"Retry-After": str(wait)})


def contact_names(engagement: Mapping[str, Any]) -> dict[str, str]:
    shown = present_settings(engagement.get("settings"), engagement["id"]) or {}
    return {c["id"]: _clip(str(c.get("name") or "").strip(), 200) for c in shown.get("clientContacts") or []
            if isinstance(c, dict) and isinstance(c.get("id"), str)}


async def org_name_of(db: AsyncSession, org_id: Any) -> str:
    name = (await db.execute(text("SELECT name FROM organizations WHERE id = :id"), {"id": org_id})).scalar()
    return _clip(" ".join(str(name or "").split()), 100) or "Your audit team"


def message_emails(engagement: Mapping[str, Any], asks: Sequence[Mapping[str, Any]], recipients: Sequence[MessageRecipient],
                   subject: str | None, body: str | None, pending: list[PendingEmail], org_name: str = "Your audit team") -> tuple[list[MessageEmail], list[PendingEmail]]:
    """The emails that carry the sender's own subject and body, one per recipient with an address however many requests
    were sent, and the BE-10 emails that are still to go. A recipient who also has a BE-10 notice (portal access) gets
    the message INSTEAD of the notice, on the same notification row, so nobody is emailed twice. The link is the
    portal's: the request itself when one was sent, else the engagement's requests."""

    count = len(asks)
    one = str(asks[0]["id"]) if count == 1 else None
    default_subject = "Your audit team has sent you a request" if count == 1 else \
        f"Your audit team has sent you {count} requests"
    text_body = body or (f"Your audit team has sent you {'a request' if count == 1 else f'{count} requests'} in Sustentra.")
    rest = list(pending)
    out: list[MessageEmail] = []
    ask_ids = tuple(str(a["id"]) for a in asks)
    addresses = {p.email for p in recipients if p.email}
    for person in recipients:
        if person.email is None or any(o.to == person.email for o in out):  # one email per address, ever
            continue
        # One email per address: this message replaces the notice of the contact's portal account (whatever address
        # that account has) and any other notice that would go to the same address.
        mine = {person.email, person.account_email} - {None}
        taken = [p for p in rest if p.to.strip().lower() in mine]
        for p in taken:
            rest.remove(p)
        link = _full(client_link(engagement["id"], one)) if person.portal_access else ""
        out.append(MessageEmail(
            tuple(p.notification_id for p in taken), person.email,
            {"email_subject": subject or default_subject, "message": text_body, "link": link,
             "link_label": "Open the request in Sustentra" if one else "Open your requests in Sustentra",
             "reply_note": "" if person.portal_access else f"{org_name} will share a secure link to reply.",
             "footer": message_footer(org_name, person.portal_access)},
            person.contact_id, ask_ids))
    clash = [p for p in rest if p.to.strip().lower() in addresses]
    for p in clash:
        rest.remove(p)
    if clash and out:  # a notice to a listed address that no recipient claimed: its row is settled with that email
        out[0] = MessageEmail((*out[0].notification_ids, *(p.notification_id for p in clash)), out[0].to,
                              out[0].variables, out[0].contact_id, out[0].ask_ids)
    return out, rest


async def deliver_message_emails(sessionmaker: Any, sender: Any, org_id: Any, engagement_id: Any, actor: CurrentUser,
                                 request_number: int | None, emails: Sequence[MessageEmail], meta: Mapping[str, Any]) -> None:
    """Background task, after the commit: send each message through the shared pipeline (SES on staging, Mailpit
    locally), then record what became of it: the notification row's ``email_status`` and one audit event per email
    (``request_message_sent`` / ``request_message_failed``; ids and the request number, never the text or the address).
    Never raises."""

    from backend.app.core.db import set_tenant

    for item in emails:
        try:
            variables = answerable_by_email(item.variables, actor)
            delivered = bool(await asyncio.to_thread(sender, "request_message", item.to, variables))
        except Exception:  # noqa: BLE001 - an email problem must never break the send it follows
            logger.error("request message email failed")
            delivered = False
        try:
            async with sessionmaker() as session, session.begin():
                await set_tenant(session, uuid.UUID(str(org_id)))
                for notification_id in item.notification_ids:
                    await session.execute(
                        text("UPDATE notifications SET email_status = :s WHERE id = :id AND org_id = :org"),
                        {"s": "sent" if delivered else "failed", "id": notification_id, "org": org_id})
                await write_audit_event(
                    session, "request_message_sent" if delivered else "request_message_failed", org_id=org_id,
                    actor_user_id=actor.id, actor_role=actor.role, target_type="engagement", target_id=str(engagement_id),
                    request_id=meta.get("request_id"), ip_address=meta.get("ip_address"),
                    user_agent=meta.get("user_agent"),
                    metadata={"request_number": request_number, "contact_id": item.contact_id,
                              "ask_ids": list(item.ask_ids)})
        except Exception:  # noqa: BLE001
            logger.error("could not record the request message email result")


def schedule_message_emails(background: Any, sessions: Any, sender: Any, org_id: Any, engagement_id: Any,
                            actor: CurrentUser, request_number: int | None, emails: Sequence[MessageEmail],
                            meta: Mapping[str, Any]) -> None:
    if emails:
        background.add_task(deliver_message_emails, sessions, sender, org_id, engagement_id, actor, request_number,
                            list(emails), dict(meta))


# --- email as the fallback for contacts without portal access ------------------------------------------
# All of it is behind REQUEST_EMAIL_FALLBACK_ENABLED (off by default): off, nothing below changes anything.

def email_fallback_on() -> bool:
    return get_settings().request_email_fallback_enabled


def answerable_by_email(variables: Mapping[str, Any], actor: CurrentUser) -> dict[str, Any]:
    """The variables of a ``request_message`` email as it leaves. To a contact who has no portal link, with the
    fallback on, it carries Reply-To: the signed-in address of the team member who pressed Send (never anything a
    client typed), and says so instead of "Replies to this email are not read". Without a usable address the email
    stays as it was."""

    out = dict(variables)
    address = str(actor.email or "").strip()
    if not email_fallback_on() or out.get("link") or actor.role == "client" or not usable_reply_to(address):
        return out
    out["reply_to"] = address
    out["footer"] = str(out.get("footer") or "").removesuffix(_NOT_READ)
    return out


@dataclass(frozen=True)
class Fallback:
    """What a reply or follow-up sends by email to the contacts without portal access, and what the answer says
    about every tagged contact: ``status`` is ``queued``, ``portal`` (has access: told in the portal, as before),
    ``no_address``, ``access_removed``, ``same_address`` (another email of this send goes to that mailbox) or
    ``no_text`` (files only: nothing is attached or named in an email)."""

    emails: tuple[MessageEmail, ...] = ()
    report: tuple[dict[str, Any], ...] = ()


async def plan_fallback(db: AsyncSession, engagement: Mapping[str, Any], ask: Mapping[str, Any], message: str,
                        *, follow_up: bool) -> Fallback:
    """The emails are only the text the sender wrote to the client: no title, file name, note or value."""

    if not email_fallback_on() or not was_open_to_clients(ask) or not contacts_of(ask):
        return Fallback()
    from backend.app.services import client_portal_service as portal

    tagged = list(dict.fromkeys(contacts_of(ask)))
    shown = present_settings(engagement.get("settings"), engagement["id"]) or {}
    setup = {c["id"]: c for c in shown.get("clientContacts") or []
             if isinstance(c, dict) and isinstance(c.get("id"), str)}
    access = {u["contact_id"]: str(u["email"]).strip().lower()
              for u in await client_users(db, engagement, tagged)}
    statuses = await portal.portal_statuses(db, engagement["id"], tagged)

    def address_of(contact_id: str) -> str | None:
        value = str(setup.get(contact_id, {}).get("email") or "").strip().lower()
        return value if value and len(value) <= 320 and _EMAIL_SHAPE.match(value) else None

    taken = {a for cid in access for a in (address_of(cid), access[cid]) if a}
    firm = await org_name_of(db, engagement["org_id"])
    ask_id = str(ask["id"])
    subject = ("Your audit team is following up on a request." if follow_up
               else "Your audit team replied to a request.")
    emails: list[MessageEmail] = []
    report: list[dict[str, Any]] = []
    for contact_id in tagged:
        name = _clip(str(setup.get(contact_id, {}).get("name") or "").strip(), 200) or None
        address = address_of(contact_id)
        if contact_id in access:
            status = "portal"
        elif statuses[contact_id]["status"] == "revoked":
            status = "access_removed"  # someone took this contact's access away: no request text by email
        elif address is None:
            status = "no_address"
        elif not message:
            status = "no_text"
        elif address in taken:
            status = "same_address"
        else:
            status = "queued"
            taken.add(address)
            emails.append(MessageEmail((), address, {
                "email_subject": subject, "message": message, "link": "", "link_label": "",
                "reply_note": f"{firm} will share a secure link to reply.",
                "footer": message_footer(firm, False)}, contact_id, (ask_id,)))
        report.append({"contactId": contact_id, "name": name, "status": status})
    return Fallback(tuple(emails), tuple(report))


async def notify_inquiry_sent(db: AsyncSession, engagement: Mapping[str, Any], contact_id: str) -> None:
    """The portal notice for an Inquiry send, for a contact with access. In the app only: the email is the sender's."""

    await _notify(db, engagement, await client_users(db, engagement, [contact_id]), kind=INQUIRY_SENT, ask_id=None,
                  title="Your audit team has sent you a request", link=client_link(engagement["id"]), mail=None)


def inquiry_email(engagement: Mapping[str, Any], message: str, portal_access: bool, firm: str) -> dict[str, Any]:
    """The variables of the ``request_message`` email for one Inquiry line: the words of a request email."""

    return {"email_subject": "Your audit team has sent you a request", "message": message,
            "link": _full(client_link(engagement["id"])) if portal_access else "",
            "link_label": "Open your requests in Sustentra",
            "reply_note": "" if portal_access else f"{firm} will share a secure link to reply.",
            "footer": message_footer(firm, portal_access)}


# --- the events --------------------------------------------------------------------------------------

async def notify_assigned(db: AsyncSession, engagement: Mapping[str, Any], ask: Mapping[str, Any],
                          assignee_ids: Sequence[str], actor: CurrentUser) -> list[PendingEmail]:
    people = [p for p in await _team_users(db, engagement, assignee_ids) if p["id"] != actor.id]
    if not people:
        return []
    who, ask_id = name_of(actor), str(ask["id"])
    return await _notify(
        db, engagement, people, kind=ASSIGNED, ask_id=ask_id, title=f"{who} assigned you a request: {title_of(ask)}",
        link=team_link(engagement["id"], ask_id),
        mail=Mail(headline=f"{who} assigned you a request in Sustentra.", link_path=team_link(engagement["id"], ask_id)))


def _client_mail(engagement: Mapping[str, Any], ask: Mapping[str, Any] | None, headline: str) -> Mail:
    """A client email: a plain sentence and a portal link. No title (an item label can hold a file name or a value)."""

    ask_id = str(ask["id"]) if ask is not None else None
    return Mail(headline=headline, link_label="Open the request" if ask_id else "Open your requests",
                link_path=client_link(engagement["id"], ask_id), footer=CLIENT_FOOTER, subject=headline)


async def notify_sent(db: AsyncSession, engagement: Mapping[str, Any], asks: Sequence[Mapping[str, Any]]) -> list[PendingEmail]:
    """Requests were just sent: each tagged contact with portal access gets one notification per request and ONE email
    (the request's title when it is one request, the count when several)."""

    pending: list[PendingEmail] = []
    per_client: dict[Any, list[Mapping[str, Any]]] = {}
    people: dict[Any, dict[str, Any]] = {}
    for ask in asks:
        for person in await client_users(db, engagement, contacts_of(ask)):
            per_client.setdefault(person["id"], []).append(ask)
            people[person["id"]] = person
    for user_id, found in per_client.items():
        headline = "Your audit team has sent you a request." if len(found) == 1 else \
            f"Your audit team has sent you {len(found)} requests."
        for position, ask in enumerate(found):
            ask_id = str(ask["id"])
            pending += await _notify(
                db, engagement, [people[user_id]], kind=SENT, ask_id=ask_id, title=f"New request: {title_of(ask)}",
                link=client_link(engagement["id"], ask_id),
                mail=_client_mail(engagement, found[0] if len(found) == 1 else None, headline) if position == 0 else None)
    return pending


async def has_recipient(db: AsyncSession, engagement: Mapping[str, Any], ask: Mapping[str, Any]) -> bool:
    """Whether anyone can see or be told about this request once it is sent: a tagged client contact with portal
    access, or an assignee who may still see the engagement. A request tagged to nobody, or only to contacts who
    have not been invited (or were revoked), reaches nobody."""

    if await client_users(db, engagement, contacts_of(ask)):
        return True
    return bool(await _team_users(db, engagement, assignees_of(ask)))


async def notify_tagged(db: AsyncSession, engagement: Mapping[str, Any], ask: Mapping[str, Any],
                        contact_ids: Sequence[str]) -> list[PendingEmail]:
    """Contacts were tagged on a request that is already sent: they are told it is theirs to answer."""

    if not was_open_to_clients(ask):
        return []
    return await notify_sent(db, engagement, [{**ask, "client_contacts": list(contact_ids)}])


def was_open_to_clients(ask: Mapping[str, Any]) -> bool:
    """Sent and not withdrawn: the requests a client can see and answer (a resolved one is still theirs to read)."""

    from backend.app.services import client_portal_service as portal

    return portal.client_visible(ask) and ask.get("state") != rs.WITHDRAWN


async def notify_team_reply(db: AsyncSession, engagement: Mapping[str, Any], ask: Mapping[str, Any],
                            author: CurrentUser, *, kind: str = REPLY) -> list[PendingEmail]:
    """The team replied (or followed up): the tagged contacts with portal access. Not for a request the client cannot see."""

    if not was_open_to_clients(ask):
        return []
    people = [p for p in await client_users(db, engagement, contacts_of(ask)) if p["id"] != author.id]
    if not people:
        return []
    ask_id = str(ask["id"])
    follow_up = kind == FOLLOW_UP
    headline = "Your audit team is following up on a request." if follow_up else "Your audit team replied to a request."
    return await _notify(
        db, engagement, people, kind=kind, ask_id=ask_id,
        title=("Follow-up: " if follow_up else "Your audit team replied: ") + title_of(ask),
        link=client_link(engagement["id"], ask_id), mail=_client_mail(engagement, ask, headline),
        burst=not follow_up)


async def notify_reopened(db: AsyncSession, engagement: Mapping[str, Any], ask: Mapping[str, Any],
                          actor: CurrentUser) -> list[PendingEmail]:
    """A resolved request was reopened: the tagged contacts with portal access (a client email carries no title)
    and the assignees, never the person who reopened it. Not for a request the client cannot see (never sent)."""

    ask_id, pending = str(ask["id"]), []
    if was_open_to_clients(ask):
        clients = [p for p in await client_users(db, engagement, contacts_of(ask)) if p["id"] != actor.id]
        if clients:
            pending += await _notify(
                db, engagement, clients, kind=REOPENED, ask_id=ask_id, title=f"Request reopened: {title_of(ask)}",
                link=client_link(engagement["id"], ask_id),
                mail=_client_mail(engagement, ask, "Your audit team has reopened a request."))
    team = [p for p in await _team_users(db, engagement, assignees_of(ask)) if p["id"] != actor.id]
    if team:
        who = name_of(actor)
        pending += await _notify(
            db, engagement, team, kind=REOPENED, ask_id=ask_id, title=f"{who} reopened a request: {title_of(ask)}",
            link=team_link(engagement["id"], ask_id),
            mail=Mail(headline=f"{who} reopened a request in Sustentra.", link_path=team_link(engagement["id"], ask_id)))
    return pending


async def notify_client_reply(db: AsyncSession, engagement: Mapping[str, Any], ask: Mapping[str, Any],
                              author: CurrentUser) -> list[PendingEmail]:
    """A client replied: the assignees and the person who raised the request."""

    wanted = [*assignees_of(ask), *([str(r)] if (r := requester_of(ask)) is not None else [])]
    people = [p for p in await _team_users(db, engagement, wanted) if p["id"] != author.id]
    if not people:
        return []
    ask_id = str(ask["id"])
    return await _notify(
        db, engagement, people, kind=REPLY, ask_id=ask_id, title=f"{name_of(author)} replied: {title_of(ask)}",
        link=team_link(engagement["id"], ask_id),
        mail=Mail(headline="A client replied to a request in Sustentra.", link_path=team_link(engagement["id"], ask_id)),
        burst=True)


async def on_client_activity(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, *, kind: str,
                             ask_id: str | None = None) -> list[PendingEmail]:
    """The hook, made safe: a failure while finding or writing the notifications is logged and tells nobody; the
    client's upload, reply or Done has already happened and stands."""

    try:
        async with db.begin_nested():
            return await _on_client_activity(db, engagement, user, kind=kind, ask_id=ask_id)
    except Exception:  # noqa: BLE001
        logger.exception("client activity notification failed (kind %s)", kind)
        return []


async def _on_client_activity(db: AsyncSession, engagement: Mapping[str, Any], user: CurrentUser, *, kind: str,
                              ask_id: str | None = None) -> list[PendingEmail]:
    """What a client did, for the team. ``reply`` (with ``ask_id``), ``upload`` and ``client_done``. A kind this
    version does not know, or a request that is gone, tells nobody and never raises."""

    who = name_of(user)
    if kind == "reply" and ask_id:
        rows = await workpaper_item_service.get_items(db, engagement["id"], ASK, [ask_id])
        if not rows or not isinstance(rows[0]["payload"], dict):
            return []
        return await notify_client_reply(db, engagement, rows[0]["payload"], user)
    if kind == "upload":
        return await _notify(
            db, engagement, await engagement_team(db, engagement), kind=CLIENT_UPLOAD, ask_id=None,
            title=f"{who} uploaded files for {engagement['name']}", link=team_link(engagement["id"]),
            mail=Mail(headline="A client uploaded files in Sustentra.", link_path=team_link(engagement["id"])),
            burst=True)
    if kind in ("done", CLIENT_DONE):
        sentence = f"{who} has finished uploading for {engagement['name']}"
        return await _notify(
            db, engagement, await engagement_team(db, engagement), kind=CLIENT_DONE, ask_id=None, title=sentence,
            link=team_link(engagement["id"]),
            mail=Mail(headline="A client has finished uploading in Sustentra.", link_path=team_link(engagement["id"])))
    return []


# --- sending the emails ------------------------------------------------------------------------------

def schedule_emails(background: Any, sessions: Any, sender: Any, org_id: Any, emails: Sequence[PendingEmail]) -> None:
    """Send these after the response (= after the commit), recording each result on its notification. Never raises."""

    if emails:
        background.add_task(deliver_task_emails, sessions, sender, uuid.UUID(str(org_id)), list(emails))


# --- follow-up ---------------------------------------------------------------------------------------

async def check_follow_up_allowed(db: AsyncSession, engagement: Mapping[str, Any], ask: Mapping[str, Any]) -> None:
    """A follow-up is for a sent request that is still open and has someone tagged; once an hour per request. The
    caller holds the request's row lock, so two follow-ups at once take turns here."""

    if ask.get("state") != rs.REQUESTED:
        raise NotificationError(409, "request_not_open")
    if not contacts_of(ask):
        raise NotificationError(422, "no_client_contacts")
    last = (await db.execute(
        text("SELECT extract(epoch FROM now() - max(created_at)) FROM audit_logs WHERE org_id = :org "
             "AND event_type = 'request_follow_up' AND target_type = 'engagement' AND target_id = :eid "
             "AND metadata->>'ask_id' = :ask AND created_at > now() - make_interval(secs => :secs)"),
        {"org": engagement["org_id"], "eid": str(engagement["id"]), "ask": str(ask["id"]),
         "secs": FOLLOW_UP_EVERY_SECONDS})).scalar()
    if last is not None:
        wait = max(1, FOLLOW_UP_EVERY_SECONDS - int(last))
        raise NotificationError(429, "follow_up_too_soon", {"Retry-After": str(wait)})


# --- reading -----------------------------------------------------------------------------------------

_NAME = "COALESCE(NULLIF(TRIM(COALESCE(u.first_name, '') || ' ' || COALESCE(u.last_name, '')), ''), u.email)"


def _stamp(value: Any) -> str | None:
    return rs.stamp(value) if value is not None else None


async def activity(db: AsyncSession, engagement_id: Any, *, ask_id: str | None, kind: str | None, limit: int,
                   offset: int) -> tuple[list[dict[str, Any]], int]:
    """Every request notification of the engagement, newest first: who it went to (team or client), and what became
    of its email. The engagement is already checked by the route."""

    where = ("n.engagement_id = :eid AND n.kind = ANY(:kinds) AND (CAST(:ask AS text) IS NULL OR n.ask_id = :ask) "
             "AND (CAST(:kind AS text) IS NULL OR n.kind = :kind)")
    params = {"eid": engagement_id, "kinds": list(REQUEST_KINDS), "ask": ask_id, "kind": kind}
    total = (await db.execute(text(f"SELECT count(*) FROM notifications n WHERE {where}"), params)).scalar_one()
    rows = (await db.execute(
        text("SELECT n.id, n.kind, n.ask_id, n.title, n.read_at, n.email_status, n.created_at, n.user_id, "
             f"u.role AS user_role, {_NAME} AS user_name FROM notifications n JOIN users u ON u.id = n.user_id "
             f"WHERE {where} ORDER BY n.created_at DESC, n.id LIMIT :limit OFFSET :offset"),
        {**params, "limit": limit, "offset": offset})).mappings().all()
    return [{
        "id": str(r["id"]), "kind": r["kind"], "askId": r["ask_id"], "title": r["title"],
        "recipientUserId": str(r["user_id"]), "recipientName": r["user_name"],
        "recipientKind": "client" if r["user_role"] == "client" else "team",
        "emailStatus": r["email_status"], "readAt": _stamp(r["read_at"]), "createdAt": _stamp(r["created_at"]),
    } for r in rows], int(total)


# The client's own: only the engagements they hold a live client membership of (a revoked client reads nothing).
_CLIENT_SCOPE = ("n.org_id = :org AND n.user_id = :uid AND n.engagement_id IN (SELECT engagement_id FROM "
                 "engagement_members WHERE user_id = :uid AND access = 'client' AND removed_at IS NULL)")


def _client_shape(r: Mapping[str, Any]) -> dict[str, Any]:
    return {"id": str(r["id"]), "kind": r["kind"], "title": r["title"], "link": r["link"],
            "engagementId": str(r["engagement_id"]), "askId": r["ask_id"], "readAt": _stamp(r["read_at"]),
            "createdAt": _stamp(r["created_at"])}


_CLIENT_COLUMNS = "n.id, n.kind, n.title, n.link, n.engagement_id, n.ask_id, n.read_at, n.created_at"


async def client_notifications(db: AsyncSession, user: CurrentUser, *, unread_only: bool, limit: int,
                               offset: int) -> dict[str, Any]:
    params = {"org": user.org_id, "uid": user.id}
    rows = (await db.execute(
        text(f"SELECT {_CLIENT_COLUMNS} FROM notifications n WHERE {_CLIENT_SCOPE} "
             "AND (NOT :unread OR n.read_at IS NULL) ORDER BY n.created_at DESC, n.id LIMIT :limit OFFSET :offset"),
        {**params, "unread": unread_only, "limit": limit, "offset": offset})).mappings().all()
    unread = (await db.execute(
        text(f"SELECT count(*) FROM notifications n WHERE {_CLIENT_SCOPE} AND n.read_at IS NULL"), params)).scalar_one()
    return {"items": [_client_shape(dict(r)) for r in rows], "unreadCount": int(unread)}


async def client_mark_read(db: AsyncSession, user: CurrentUser, notification_id: str) -> dict[str, Any]:
    key = _uuid(notification_id)
    row = None
    if key is not None:
        row = (await db.execute(
            text(f"UPDATE notifications n SET read_at = COALESCE(n.read_at, now()) WHERE n.id = :id AND {_CLIENT_SCOPE} "
                 f"RETURNING {_CLIENT_COLUMNS}"),
            {"id": key, "org": user.org_id, "uid": user.id})).mappings().first()
    if row is None:
        raise NotificationError(404, "notification_not_found")
    return _client_shape(dict(row))


async def client_mark_all_read(db: AsyncSession, user: CurrentUser) -> int:
    result = await db.execute(
        text(f"UPDATE notifications n SET read_at = now() WHERE {_CLIENT_SCOPE} AND n.read_at IS NULL"),
        {"org": user.org_id, "uid": user.id})
    return int(result.rowcount or 0)  # type: ignore[attr-defined]

