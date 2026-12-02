"""Sign-in throttling: a growing wait per identity and IP, and a budget for second-factor misses (sweep M2 + M4).

Why not a lock on the account: a lock anyone can trigger is a way to keep a named user out forever, and a lock that
answers 429 for real accounts and 401 for unknown ones tells a stranger which emails exist. So

* **Password misses** are throttled per (what the caller typed, client IP): ``pw`` rows. 5 attempts, then a wait of
  1 minute, then 5, then 15 (the cap). Only the guessing IP waits, so a stranger cannot hold a user out from
  elsewhere, and the row exists for an unknown email exactly as for a real one, so both answer alike (same status,
  body and, because the check runs before any lookup or bcrypt, the same timing).
* **Spread-out guessing** (many IPs, one identity) cannot be stopped by a per-IP count, and must not become a lock:
  ``pw_acct`` counts misses of the identity from all IPs, and while it is high each IP's allowance drops from 5 to 2.
  The owner at his usual IP can still sign in with the right password.
* **Second-factor misses** are counted per user across every challenge and resend (``otp`` rows): 10 per 30 minutes,
  then a wait of 5, 15, then 30 minutes. Only someone who passed the password step can cause them. While waiting, the
  password step still checks the password first and answers 401 for a wrong one, so the wait is only visible to
  someone who knows the password.

An attempt is charged BEFORE it is checked, under a row lock, and refunded (the row deleted) when it succeeds, so
parallel guesses cannot all slip through one count. A wait is never extended by attempts made during it.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

PW = "pw"
PW_ACCOUNT = "pw_acct"
OTP = "otp"


@dataclass(frozen=True)
class Policy:
    attempts: int  # charges allowed in a window; the last one sets the wait
    window: timedelta  # a count older than this starts over
    waits: tuple[timedelta, ...]  # by level: the wait the 1st, 2nd, 3rd+ time in a row
    memory: timedelta = timedelta(hours=1)  # quiet for this long and the level starts over


PASSWORD = Policy(5, timedelta(minutes=15), (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15)))
PASSWORD_UNDER_PRESSURE = Policy(2, PASSWORD.window, PASSWORD.waits)
OTP_MISSES = Policy(10, timedelta(minutes=30), (timedelta(minutes=5), timedelta(minutes=15), timedelta(minutes=30)))
# Misses of one identity from all IPs, within the window, after which each IP gets PASSWORD_UNDER_PRESSURE.
PRESSURE_AFTER = 20
KEEP_ROWS = timedelta(days=1)


@dataclass(frozen=True)
class Throttled:
    retry_after: int  # whole seconds, at least 1


@dataclass(frozen=True)
class Charge:
    """What counting one attempt decided: ``refused`` (a wait is running: do not check it), and ``began`` (this
    attempt reached the limit, so the next one will be refused; it stands only if this one then fails)."""

    refused: Throttled | None = None
    began: Throttled | None = None


def identity(org_slug: str | None, email: str) -> str:
    """The digest of what the caller typed (company slug and email, lower-cased): the same for a real and an unknown account."""

    raw = f"{(org_slug or '').strip().lower()}\n{email.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()


def user_subject(user_id: object) -> str:
    return hashlib.sha256(f"user:{user_id}".encode()).hexdigest()


def _retry_after(until: datetime, now: datetime) -> int:
    return max(1, math.ceil((until - now).total_seconds()))


async def _lock_row(db: AsyncSession, scope: str, subject: str, ip: str, now: datetime) -> dict:
    await db.execute(
        text("INSERT INTO login_throttle (scope, subject, ip, window_started_at, updated_at) "
             "VALUES (:scope, :subject, :ip, :now, :now) ON CONFLICT DO NOTHING"),
        {"scope": scope, "subject": subject, "ip": ip, "now": now},
    )
    row = (await db.execute(
        text("SELECT fail_count, window_started_at, blocked_until, level, updated_at FROM login_throttle "
             "WHERE scope = :scope AND subject = :subject AND ip = :ip FOR UPDATE"),
        {"scope": scope, "subject": subject, "ip": ip},
    )).mappings().one()
    return dict(row)


async def charge(db: AsyncSession, scope: str, subject: str, ip: str, now: datetime, policy: Policy) -> Charge:
    """Count one attempt. Not ``refused``: go ahead (and call ``release`` if it turns out right).

    The attempt that reaches the policy's limit is still allowed, and starts the wait, so the next one is refused
    even if this one fails. An attempt made during a wait is refused and changes nothing."""

    row = await _lock_row(db, scope, subject, ip, now)
    blocked_until = row["blocked_until"]
    if blocked_until is not None and blocked_until > now:
        return Charge(refused=Throttled(_retry_after(blocked_until, now)))

    count, window_started, level = int(row["fail_count"]), row["window_started_at"], int(row["level"])
    if blocked_until is not None or now - window_started > policy.window:
        count, window_started = 0, now  # a wait that has ended, or an old count: start over
    if now - row["updated_at"] > policy.memory:
        level = 0

    count += 1
    new_block: datetime | None = None
    if count >= policy.attempts:
        new_block = now + policy.waits[min(level, len(policy.waits) - 1)]
        level += 1
    await db.execute(
        text("UPDATE login_throttle SET fail_count = :count, window_started_at = :window, blocked_until = :until, "
             "level = :level, updated_at = :now WHERE scope = :scope AND subject = :subject AND ip = :ip"),
        {"count": count, "window": window_started, "until": new_block, "level": level, "now": now,
         "scope": scope, "subject": subject, "ip": ip},
    )
    return Charge(began=Throttled(_retry_after(new_block, now)) if new_block else None)


async def blocked(db: AsyncSession, scope: str, subject: str, ip: str, now: datetime) -> Throttled | None:
    """The wait on this row, if one is running (nothing is counted)."""

    until = (await db.execute(
        text("SELECT blocked_until FROM login_throttle WHERE scope = :scope AND subject = :subject AND ip = :ip"),
        {"scope": scope, "subject": subject, "ip": ip},
    )).scalar_one_or_none()
    if until is not None and until > now:
        return Throttled(_retry_after(until, now))
    return None


async def release(db: AsyncSession, scope: str, subject: str, ip: str) -> None:
    await db.execute(
        text("DELETE FROM login_throttle WHERE scope = :scope AND subject = :subject AND ip = :ip"),
        {"scope": scope, "subject": subject, "ip": ip},
    )


async def release_subject(db: AsyncSession, subject: str) -> None:
    """Every row of a subject (all IPs), for a password reset: the owner proved who they are."""

    await db.execute(text("DELETE FROM login_throttle WHERE subject = :subject"), {"subject": subject})


async def under_pressure(db: AsyncSession, subject: str, now: datetime) -> bool:
    """True while this identity is being guessed at from many places."""

    row = (await db.execute(
        text("SELECT fail_count, window_started_at FROM login_throttle "
             "WHERE scope = :scope AND subject = :subject AND ip = ''"),
        {"scope": PW_ACCOUNT, "subject": subject},
    )).first()
    return bool(row and row.fail_count >= PRESSURE_AFTER and now - row.window_started_at <= PASSWORD.window)


async def count_miss(db: AsyncSession, subject: str, now: datetime) -> None:
    """One wrong password for this identity, from any IP (feeds ``under_pressure``; it never blocks)."""

    await db.execute(
        text("INSERT INTO login_throttle (scope, subject, ip, fail_count, window_started_at, updated_at) "
             "VALUES (:scope, :subject, '', 1, :now, :now) "
             "ON CONFLICT (scope, subject, ip) DO UPDATE SET "
             "fail_count = CASE WHEN login_throttle.window_started_at < :stale THEN 1 "
             "                  ELSE login_throttle.fail_count + 1 END, "
             "window_started_at = CASE WHEN login_throttle.window_started_at < :stale THEN :now "
             "                         ELSE login_throttle.window_started_at END, "
             "updated_at = :now"),
        {"scope": PW_ACCOUNT, "subject": subject, "now": now, "stale": now - PASSWORD.window},
    )


async def purge_old(db: AsyncSession, now: datetime) -> None:
    await db.execute(text("DELETE FROM login_throttle WHERE updated_at < :cutoff"), {"cutoff": now - KEEP_ROWS})
