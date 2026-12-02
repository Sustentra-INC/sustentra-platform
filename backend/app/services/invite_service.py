"""ORG-003 - invite and accept.

Invite tokens live in auth_tokens with type 'invite': the raw token is only ever in
the email link; the table stores its SHA-256 hash. TTL 24h.

create (org admin for their org, or provider admin):
- role org_admin | org_member; email lowercased; 409 if a (non-deleted) user with
  that email is already in the org; 422 if the org's seats are all taken
  (SEATED_USER_STATUSES >= organizations.max_users). The org row is locked
  (SELECT ... FOR UPDATE) first, so two invites cannot take the last seat together.
- the user is created up-front: status 'invited', no password, invited_by = actor.
- the email (link {PUBLIC_BASE_URL}/invite/accept?token=...) is sent by the route
  after the response, i.e. after the transaction has committed.
resend: only for a user still 'invited' (409 otherwise); every earlier unused
  invite token of the user is invalidated (consumed_at set) and a new one is sent.
validate / accept (public, rate limited): one generic 400 for a token that is
  unknown, expired, already used, or whose user / org is no longer invitable.
  accept checks the password policy (AUTH-003, 422 - the token stays usable),
  then sets password_hash, status 'active', and consumes the token (and any other
  invite tokens of the user) in one transaction. It does NOT create a session: the
  user signs in normally with password + email OTP.
Audit events (DB-003): user_invited, user_invite_resent, invite_accepted.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException
import anyio.to_thread
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import get_settings
from ..core.db import set_tenant
from ..core.security_primitives import BCRYPT_LIMITER, hash_password, hash_token, new_token, validate_password
from ..domain.tenancy import SEATED_USER_STATUSES
from . import engagement_member_service
from .audit_log import write_audit_event
from .org_user_service import Actor

INVITE_TTL = timedelta(hours=24)
INVITE_TTL_HOURS = 24
INVALID_INVITE_MESSAGE = "This invite link is invalid or has expired. Ask your administrator to send a new one."

_ORG_NOT_FOUND = HTTPException(status_code=404, detail="Organization not found")
_USER_NOT_FOUND = HTTPException(status_code=404, detail="User not found")
_SEATED = ", ".join(f"'{s}'" for s in SEATED_USER_STATUSES)

__all__ = ["Actor", "BULK_INVITE_MAX", "INVITE_TTL", "PendingInvite", "accept_invite", "create_bulk_invites", "enforce_invite_quota",
           "create_invite", "create_invited_user", "invite_link", "resend_invite", "validate_invite"]

# Most emails one bulk request may carry (the route's schema enforces it; 422 above).
BULK_INVITE_MAX = 50


@dataclass(frozen=True)
class PendingInvite:
    """An invite email to send once the transaction has committed."""

    to: str
    link: str


@dataclass(frozen=True)
class InviteOutcome:
    """Status code + JSON body for the public endpoints (they never raise for bad tokens)."""

    status: int
    body: dict[str, Any]


def utcnow() -> datetime:
    """Single clock for this module (tests monkeypatch it)."""
    return datetime.now(UTC)


def invite_link(token: str) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/invite/accept?token={quote(token)}"


def portal_link() -> str:
    """Where a client user who already has a password goes (BE-8): the portal, which asks them to sign in."""

    return f"{get_settings().public_base_url.rstrip('/')}/portal"


def _uuid(value: str, not_found: HTTPException) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise not_found from None


async def _audit(db: AsyncSession, actor: Actor, event: str, org_id: uuid.UUID, user_id: uuid.UUID,
                 metadata: dict[str, Any]) -> None:
    await write_audit_event(
        db, event, org_id=org_id, actor_user_id=actor.user_id, actor_role=actor.role, target_type="user",
        target_id=str(user_id), request_id=actor.request_id, ip_address=actor.ip_address,
        user_agent=actor.user_agent, metadata=metadata,
    )


async def _issue_token(db: AsyncSession, user_id: uuid.UUID, org_id: uuid.UUID) -> tuple[str, datetime]:
    """Invalidate the user's unused invite tokens and create a fresh one. Returns (raw token, expires_at)."""
    now = utcnow()
    await db.execute(
        text("UPDATE auth_tokens SET consumed_at = :now "
             "WHERE user_id = :uid AND type = 'invite' AND consumed_at IS NULL"),
        {"now": now, "uid": user_id},
    )
    token, token_hash = new_token()
    expires = now + INVITE_TTL
    await db.execute(
        text("INSERT INTO auth_tokens (user_id, org_id, type, token_hash, created_at, expires_at) "
             "VALUES (:uid, :org_id, 'invite', :hash, :now, :expires)"),
        {"uid": user_id, "org_id": org_id, "hash": token_hash, "now": now, "expires": expires},
    )
    return token, expires


async def create_invited_user(db: AsyncSession, actor: Actor, org_id: uuid.UUID, *, email: str, role: str,
                              first_name: str, last_name: str,
                              source: str) -> tuple[uuid.UUID, datetime, PendingInvite]:
    """Insert the invited user + token and audit it. No seat/duplicate checks: callers do those."""
    user_id = (await db.execute(
        text("""
            INSERT INTO users (org_id, email, first_name, last_name, full_name, role, status, invited_by)
            VALUES (:org_id, :email, :first, :last, :full, :role, 'invited', :invited_by) RETURNING id
        """),
        {"org_id": org_id, "email": email, "first": first_name, "last": last_name,
         "full": f"{first_name} {last_name}".strip(), "role": role, "invited_by": actor.user_id},
    )).scalar_one()
    token, expires = await _issue_token(db, user_id, org_id)
    await _audit(db, actor, "user_invited", org_id, user_id, {"role": role, "source": source})
    return user_id, expires, PendingInvite(to=email, link=invite_link(token))


async def _invite_row(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, expires: datetime) -> dict[str, Any]:
    row = (await db.execute(
        text("SELECT id, org_id, email, COALESCE(first_name, '') AS first_name, COALESCE(last_name, '') AS last_name, "
             "role, status, created_at FROM users WHERE id = :id AND org_id = :org_id"),
        {"id": user_id, "org_id": org_id},
    )).mappings().one()
    return {**dict(row), "user_id": row["id"], "expires_at": expires}


async def _check_engagements(db: AsyncSession, oid: uuid.UUID, engagement_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """The engagements an invite adds the person to: each must be an engagement of this org (422 otherwise)."""

    wanted = list(dict.fromkeys(engagement_ids))
    if not wanted:
        return []
    found = {r[0] for r in await db.execute(
        text("SELECT id FROM engagements WHERE org_id = :org AND id = ANY(:ids)"), {"org": oid, "ids": wanted})}
    if found != set(wanted):
        raise HTTPException(status_code=422, detail="engagement_not_in_org")
    return wanted


async def lock_org_and_check_seat(db: AsyncSession, oid: uuid.UUID, *, check_seat: bool = True) -> None:
    """Lock the org (serializes seat checks against other invites and max_users edits) and, unless told not
    to, refuse (422) when every seat is taken."""

    org = (await db.execute(text("SELECT id, max_users FROM organizations WHERE id = :id FOR UPDATE"),
                            {"id": oid})).mappings().first()
    if org is None:
        raise _ORG_NOT_FOUND
    if not check_seat:
        return
    used = (await db.execute(text(f"SELECT count(*) FROM users WHERE org_id = :org_id AND role <> 'client' AND status IN ({_SEATED})"),
                             {"org_id": oid})).scalar_one()
    if used >= org["max_users"]:
        raise HTTPException(
            status_code=422,
            detail=f"All {org['max_users']} seats are in use. Remove a user or ask your provider for more seats.",
        )


async def create_invite(db: AsyncSession, actor: Actor, org_id: str, *, email: str, role: str, first_name: str,
                        last_name: str, engagement_ids: list[uuid.UUID] | None = None
                        ) -> tuple[dict[str, Any], PendingInvite]:
    """``engagement_ids`` (BE-9): engagements of this org the person is added to as a member. They are
    checked here, before anything is written; org admins see every engagement and get no rows. The rows are
    written with the invite (the person cannot sign in before accepting, so access starts at acceptance)."""

    oid = _uuid(org_id, _ORG_NOT_FOUND)
    engagements = await _check_engagements(db, oid, engagement_ids or [])
    await lock_org_and_check_seat(db, oid, check_seat=False)
    taken = (await db.execute(
        text("SELECT 1 FROM users WHERE org_id = :org_id AND email = :email AND status <> 'deleted'"),
        {"org_id": oid, "email": email},
    )).first()
    if taken:
        raise HTTPException(status_code=409, detail="A user with this email already exists in this organization")
    from backend.app.services import client_portal_service  # local: it imports this module

    if "client" in await client_portal_service.roles_of_email_anywhere(db, email):
        raise HTTPException(status_code=409, detail="email_is_client_user")  # one email is one user, in any org
    await lock_org_and_check_seat(db, oid)
    user_id, expires, pending = await create_invited_user(
        db, actor, oid, email=email, role=role, first_name=first_name, last_name=last_name, source="invite"
    )
    if role == "org_member":
        for engagement_id in engagements:
            await engagement_member_service.add_member(
                db, org_id=oid, engagement_id=engagement_id, user_id=user_id, added_by=actor.user_id)
            await write_audit_event(
                db, "engagement_member_added", org_id=oid, actor_user_id=actor.user_id, actor_role=actor.role,
                target_type="engagement", target_id=str(engagement_id), request_id=actor.request_id,
                ip_address=actor.ip_address, user_agent=actor.user_agent,
                metadata={"user_id": str(user_id), "access": "member", "reason": "invite"})
    return await _invite_row(db, oid, user_id, expires), pending


# Invite emails are the costly thing to abuse (they go out from our domain), so they are capped per org
# and per user. Counted from audit_logs: one row per recipient, and a cancelled invite still counts.
QUOTA_ORG_INVITES_PER_HOUR = 100
QUOTA_ORG_INVITES_PER_DAY = 300
QUOTA_ORG_RESENDS_PER_HOUR = 30
QUOTA_USER_EMAILS_PER_HOUR = 60


def _wait(seconds: float) -> str:
    minutes = max(1, int(seconds // 60) + 1)
    return f"{minutes} minute{'s' if minutes != 1 else ''}" if minutes < 120 else f"{minutes // 60 + 1} hours"


async def enforce_invite_quota(db: AsyncSession, actor: Actor, org_id: str, count: int, *, resend: bool = False) -> None:
    """429 (with Retry-After and a plain message) when sending `count` more invite emails would pass a limit:
    invites 100 / org / hour and 300 / org / day, resends 30 / org / hour, and 60 emails / user / hour."""
    oid = _uuid(org_id, _ORG_NOT_FOUND)
    # Serialize with other senders in this org so two requests cannot both squeeze under the limit.
    if (await db.execute(text("SELECT 1 FROM organizations WHERE id = :id FOR UPDATE"), {"id": oid})).first() is None:
        raise _ORG_NOT_FOUND
    now = utcnow()
    rows = (await db.execute(
        text("SELECT event_type, actor_user_id, created_at FROM audit_logs WHERE org_id = :org_id "
             "AND event_type IN ('user_invited', 'user_invite_resent') AND created_at > :since ORDER BY created_at"),
        {"org_id": oid, "since": now - timedelta(days=1)},
    )).all()
    hour = now - timedelta(hours=1)
    checks = [
        ("resend", [r.created_at for r in rows if r.event_type == "user_invite_resent" and r.created_at > hour],
         QUOTA_ORG_RESENDS_PER_HOUR, 3600, resend),
        ("invite_h", [r.created_at for r in rows if r.event_type == "user_invited" and r.created_at > hour],
         QUOTA_ORG_INVITES_PER_HOUR, 3600, not resend),
        ("invite_d", [r.created_at for r in rows if r.event_type == "user_invited"],
         QUOTA_ORG_INVITES_PER_DAY, 86400, not resend),
        ("user", [r.created_at for r in rows if r.actor_user_id == actor.user_id and r.created_at > hour],
         QUOTA_USER_EMAILS_PER_HOUR, 3600, True),
    ]
    for _name, times, limit, window, applies in checks:
        if not applies or len(times) + count <= limit:
            continue
        # The wait is until enough of the oldest sends age out of the window.
        keep = max(limit - count, 0)
        free_at = times[len(times) - keep - 1] if len(times) > keep else now
        seconds = max((free_at + timedelta(seconds=window) - now).total_seconds(), 1)
        raise HTTPException(
            status_code=429,
            detail=f"Too many invitation emails sent recently. Try again in about {_wait(seconds)}.",
            headers={"Retry-After": str(int(seconds))},
        )


def name_from_email(email: str) -> tuple[str, str]:
    """A first/last name guessed from the address (jane.doe@x -> Jane, Doe), for invites that give no name.
    Only letters, digits and . _ - and space survive, so nothing odd lands in a display name."""
    local = re.sub(r"[^\w.\- ]", "", email.split("@", 1)[0])
    parts = [p for p in re.split(r"[._\-\d ]+", local) if p]
    if not parts:
        return "New", ""
    return parts[0].capitalize()[:100], " ".join(p.capitalize() for p in parts[1:])[:100]


async def create_bulk_invites(db: AsyncSession, actor: Actor, org_id: str, *, emails: list[str], valid: list[bool],
                              role: str, engagement_ids: list[uuid.UUID] | None = None) -> tuple[list[dict[str, Any]], list[PendingInvite]]:
    """Invite many people at once. One result per input email, in order, never raising for a single bad row:
    status is invited | already_member | duplicate | invalid | seat_limit. `valid[i]` is the route's email check.
    Every invite goes through create_invite, so it gets the same lock, seat check and `user_invited` audit event;
    one `users_bulk_invited` summary event (counts only, no emails) is added on top."""
    await _check_engagements(db, _uuid(org_id, _ORG_NOT_FOUND), engagement_ids or [])  # 422 before any invite
    await enforce_invite_quota(db, actor, org_id, len({e for e, ok in zip(emails, valid, strict=True) if ok}))
    results: list[dict[str, Any]] = []
    pending: list[PendingInvite] = []
    seen: set[str] = set()
    seats_full = False
    for email, ok in zip(emails, valid, strict=True):
        if not ok:
            results.append({"email": email, "status": "invalid", "user_id": None})
        elif email in seen:
            results.append({"email": email, "status": "duplicate", "user_id": None})
        elif seats_full:
            results.append({"email": email, "status": "seat_limit", "user_id": None})
        else:
            seen.add(email)
            first, last = name_from_email(email)
            try:
                row, invite = await create_invite(db, actor, org_id, email=email, role=role, first_name=first,
                                                  last_name=last, engagement_ids=engagement_ids)
            except HTTPException as exc:
                if exc.status_code == 409:
                    results.append({"email": email, "status": "already_member", "user_id": None})
                    continue
                if exc.status_code == 422:
                    seats_full = True
                    results.append({"email": email, "status": "seat_limit", "user_id": None})
                    continue
                raise
            pending.append(invite)
            results.append({"email": email, "status": "invited", "user_id": row["id"]})
    oid = _uuid(org_id, _ORG_NOT_FOUND)
    counts = {k: sum(1 for r in results if r["status"] == k) for k in
              ("invited", "already_member", "duplicate", "invalid", "seat_limit")}
    await write_audit_event(
        db, "users_bulk_invited", org_id=oid, actor_user_id=actor.user_id, actor_role=actor.role,
        target_type="org", target_id=str(oid), request_id=actor.request_id, ip_address=actor.ip_address,
        user_agent=actor.user_agent, metadata={"role": role, "requested": len(emails), **counts},
    )
    return results, pending


async def resend_invite(db: AsyncSession, actor: Actor, org_id: str, user_id: str) -> tuple[dict[str, Any],
                                                                                              PendingInvite]:
    oid = _uuid(org_id, _ORG_NOT_FOUND)
    uid = _uuid(user_id, _USER_NOT_FOUND)
    await enforce_invite_quota(db, actor, org_id, 1, resend=True)
    if (await db.execute(text("SELECT 1 FROM organizations WHERE id = :id"), {"id": oid})).first() is None:
        raise _ORG_NOT_FOUND
    user = (await db.execute(
        text("SELECT id, email, status FROM users WHERE id = :id AND org_id = :org_id AND status <> 'deleted' "
             "FOR UPDATE"),
        {"id": uid, "org_id": oid},
    )).mappings().first()
    if user is None:
        raise _USER_NOT_FOUND
    if user["status"] != "invited":
        raise HTTPException(status_code=409, detail="This user is not waiting for an invite")
    token, expires = await _issue_token(db, uid, oid)
    await _audit(db, actor, "user_invite_resent", oid, uid, {})
    return await _invite_row(db, oid, uid, expires), PendingInvite(to=user["email"], link=invite_link(token))


# --- public: validate / accept --------------------------------------------------------

async def _resolve(db: AsyncSession, token: str, *, lock: bool) -> dict[str, Any] | None:
    """The invite + invitee + org for a usable token, or None (-> the generic 400)."""
    found = (await db.execute(text("SELECT * FROM auth_resolve_invite_token(:hash)"),
                              {"hash": hash_token(token)})).mappings().first()
    if found is None or found["consumed_at"] is not None or found["expires_at"] <= utcnow():
        return None
    if found["org_id"] is None:  # invites are for org users only
        return None
    await set_tenant(db, found["org_id"])
    row = (await db.execute(
        text("SELECT u.id AS user_id, u.org_id, u.email, u.role, u.status, COALESCE(u.first_name, '') AS first_name, "
             "COALESCE(u.last_name, '') AS last_name, o.name AS org_name, o.slug AS org_slug, o.status AS org_status "
             "FROM users u JOIN organizations o ON o.id = u.org_id WHERE u.id = :id"
             + (" FOR UPDATE OF u" if lock else "")),
        {"id": found["user_id"]},
    )).mappings().first()
    if row is None or row["status"] != "invited" or row["org_status"] != "active":
        return None
    return {**dict(row), "token_id": found["token_id"]}


async def validate_invite(db: AsyncSession, token: str) -> InviteOutcome:
    invite = await _resolve(db, token, lock=False)
    if invite is None:
        return InviteOutcome(400, {"detail": INVALID_INVITE_MESSAGE})
    return InviteOutcome(200, {k: invite[k] for k in ("email", "first_name", "last_name", "org_name", "org_slug")})


async def accept_invite(db: AsyncSession, token: str, password: str, *, request_id: str | None,
                        ip_address: str | None, user_agent: str | None) -> InviteOutcome:
    invite = await _resolve(db, token, lock=True)
    if invite is None:
        return InviteOutcome(400, {"detail": INVALID_INVITE_MESSAGE})
    violations = validate_password(password, invite["email"])
    if violations:
        # The token stays usable so the user can pick a stronger password.
        return InviteOutcome(422, {"detail": "Password does not meet the requirements", "violations": violations})

    now = utcnow()
    # Single use: whichever request flips consumed_at first wins (the user row lock
    # above already serializes two accepts of the same invite).
    consumed = (await db.execute(
        text("UPDATE auth_tokens SET consumed_at = :now WHERE id = :id AND consumed_at IS NULL RETURNING id"),
        {"now": now, "id": invite["token_id"]},
    )).first()
    if consumed is None:  # pragma: no cover - only reachable in a race the row lock prevents
        return InviteOutcome(400, {"detail": INVALID_INVITE_MESSAGE})
    await db.execute(
        text("UPDATE auth_tokens SET consumed_at = :now WHERE user_id = :uid AND type = 'invite' "
             "AND consumed_at IS NULL"),
        {"now": now, "uid": invite["user_id"]},
    )
    await db.execute(
        text("UPDATE users SET password_hash = :hash, status = 'active', failed_login_count = 0, "
             "locked_until = NULL, updated_at = :now WHERE id = :id"),
        {"hash": await anyio.to_thread.run_sync(hash_password, password, limiter=BCRYPT_LIMITER), "now": now, "id": invite["user_id"]},
    )
    await write_audit_event(
        db, "invite_accepted", org_id=invite["org_id"], actor_user_id=invite["user_id"], actor_role=invite["role"],
        target_type="user", target_id=str(invite["user_id"]), request_id=request_id, ip_address=ip_address,
        user_agent=user_agent,
    )
    # No session: the user signs in with password + OTP (AUTH-005).
    return InviteOutcome(200, {
        "user_id": str(invite["user_id"]), "org_id": str(invite["org_id"]), "email": invite["email"],
        "org_slug": invite["org_slug"], "accepted_at": now.isoformat(),
    })
