"""BE-1 - "Engagement setup" settings: client contacts, engagement team, materiality threshold.

These live in ``engagements.settings`` (JSONB) next to the other Setup keys. The API layer
(``api/engagements.py``) calls ``prepare_setup_settings`` before saving and ``present_settings``
before answering; the sign-off code calls ``team_initials_for``.

Every problem raises ``SetupSettingsError`` carrying one machine-readable ``code`` (the route turns it
into ``422 {"detail": "<code>"}``). Nothing here raises for hostile input in any other way.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.security.passwords import EMAIL_RE

MAX_CONTACTS = 25
MAX_TEAM = 50
MAX_TEXT = 120
MAX_TITLE = 80
MAX_EMAIL = 254

_ID_RE = re.compile(r"[0-9a-f]{32}")
_MATERIALITY_RE = re.compile(r"\s*(\d+(?:\.\d+)?)\s*%?\s*")
_INITIALS_RE = re.compile(r"[A-Za-z]{1,4}")
_LEGACY_NS = uuid.UUID("5c1e5e0e-0b1e-4c3a-9a55-0d1e5b3a7c11")  # stable ids for entries stored before ids existed
_CONTACT_OPTIONAL = ("company", "title", "phone")


class SetupSettingsError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _new_id() -> str:
    return uuid.uuid4().hex


def _text(value: Any, *, limit: int, code: str) -> str | None:
    """A trimmed optional text: None/"" -> None; wrong type or too long -> ``code``."""

    if value is None:
        return None
    if not isinstance(value, str):
        raise SetupSettingsError(code)
    value = value.strip()
    if len(value) > limit:
        raise SetupSettingsError(code)
    return value or None


def _email(value: Any, *, code: str) -> str:
    if not isinstance(value, str):
        raise SetupSettingsError(code)
    value = value.strip().lower()
    if len(value) > MAX_EMAIL or not EMAIL_RE.fullmatch(value):
        raise SetupSettingsError(code)
    return value


def _keep_id(entry: dict[str, Any], seen: set[str], code: str) -> str:
    """The id the client sent back (kept), or a new one. A malformed or repeated id is a 422."""

    raw = entry.get("id")
    if raw is None or raw == "":
        fresh = _new_id()
    elif isinstance(raw, str) and _ID_RE.fullmatch(raw):
        fresh = raw
    else:
        raise SetupSettingsError(code)
    if fresh in seen:
        raise SetupSettingsError(code)
    seen.add(fresh)
    return fresh


# ------------------------------------------------------------------------------ contacts

def _contacts(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise SetupSettingsError("contacts_invalid")
    if len(value) > MAX_CONTACTS:
        raise SetupSettingsError("too_many_contacts")
    out: list[dict[str, Any]] = []
    ids: set[str] = set()
    emails: set[str] = set()
    for entry in value:
        if not isinstance(entry, dict):
            raise SetupSettingsError("contacts_invalid")
        name = _text(entry.get("name"), limit=MAX_TEXT, code="contact_name_invalid")
        if not name:
            raise SetupSettingsError("contact_name_required")
        email = _email(entry.get("email"), code="contact_email_invalid")
        if email in emails:
            raise SetupSettingsError("contact_email_duplicate")
        emails.add(email)
        item: dict[str, Any] = {"id": _keep_id(entry, ids, "contact_id_invalid"), "name": name, "email": email}
        for key in _CONTACT_OPTIONAL:
            val = _text(entry.get(key), limit=MAX_TEXT, code="contact_field_invalid")
            if val:
                item[key] = val
        out.append(item)
    return out


def _contact_view(settings: dict[str, Any], engagement_id: Any) -> list[dict[str, Any]] | None:
    """The contacts to answer with: the stored list, else the one old contact with a stable id."""

    stored = settings.get("clientContacts")
    if isinstance(stored, list):
        return [c for c in stored if isinstance(c, dict)]
    legacy = settings.get("clientContact")
    if isinstance(legacy, dict) and any(legacy.values()):
        return [{**legacy, "id": uuid.uuid5(_LEGACY_NS, f"{engagement_id}:clientContact").hex}]
    return None


# ------------------------------------------------------------------------------ team

def derive_initials(name: str | None) -> str:
    """First letters of the first and last words, upper-case ("Dana Reyes" -> "DR", "Dana" -> "D")."""

    words = [w for w in re.split(r"\s+", (name or "").strip()) if w]
    letters: list[str] = []
    for word in ([words[0], words[-1]] if len(words) > 1 else words):
        folded = unicodedata.normalize("NFKD", word)
        first = next((c for c in folded if c.isascii() and c.isalpha()), "")
        if first:
            letters.append(first.upper())
    return "".join(letters)


def _initials(value: Any) -> str:
    if not isinstance(value, str):
        raise SetupSettingsError("team_initials_invalid")
    cleaned = re.sub(r"[.\s]", "", value)
    if not cleaned:
        raise SetupSettingsError("team_initials_required")
    if not (cleaned.isascii() and _INITIALS_RE.fullmatch(cleaned)):
        raise SetupSettingsError("team_initials_invalid")
    return cleaned.upper()


def _team(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise SetupSettingsError("team_invalid")
    if len(value) > MAX_TEAM:
        raise SetupSettingsError("too_many_team_members")
    out: list[dict[str, Any]] = []
    ids: set[str] = set()
    for entry in value:
        if not isinstance(entry, dict):
            raise SetupSettingsError("team_invalid")
        name = _text(entry.get("name"), limit=MAX_TEXT, code="team_name_invalid")
        if not name:
            raise SetupSettingsError("team_name_required")
        if "initials" in entry:
            initials = _initials(entry["initials"])
        elif entry.get("login") is not None and "email" not in entry:
            # Old saves sent {name, login} with no initials: derive them rather than reject the save.
            initials = derive_initials(name)
            if not initials:
                raise SetupSettingsError("team_initials_required")
        else:
            raise SetupSettingsError("team_initials_required")
        item: dict[str, Any] = {"id": _keep_id(entry, ids, "team_id_invalid"), "name": name, "initials": initials}
        title = _text(entry.get("title"), limit=MAX_TITLE, code="team_title_invalid")
        if title:
            item["title"] = title
        raw_email = entry.get("email")
        if raw_email is not None and raw_email != "":
            item["email"] = _email(raw_email, code="team_email_invalid")
        login = _text(entry.get("login"), limit=MAX_EMAIL, code="team_login_invalid")
        if login:  # the sign-in name the current frontend matches on: kept as it was sent
            item["login"] = login
        user_id = entry.get("userId")
        if user_id is not None and user_id != "":
            if not isinstance(user_id, str):
                raise SetupSettingsError("team_user_not_in_org")
            item["userId"] = user_id.strip()
        out.append(item)
    return out


def _team_view(settings: dict[str, Any], engagement_id: Any) -> list[dict[str, Any]] | None:
    raw = settings.get("engagementTeam")
    if not isinstance(raw, list):
        return None
    out: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        name = item.get("name") if isinstance(item.get("name"), str) else ""
        login = item.get("login") if isinstance(item.get("login"), str) else None
        if not item.get("id"):
            basis = f"{engagement_id}:team:{login or name}"
            item["id"] = uuid.uuid5(_LEGACY_NS, basis).hex
        if not item.get("initials"):
            item["initials"] = derive_initials(name)
        if not item.get("email") and login:
            item["email"] = login
        out.append(item)
    return out


def team_initials_for(settings: dict[str, Any] | None, email: str | None = None, name: str | None = None) -> str:
    """A signer's initials: the team member with that email (or sign-in name), else the one with exactly
    that name, else initials derived from the name (or from the email's local part)."""

    team = _team_view(settings or {}, "") or []
    wanted = (email or "").strip().lower()
    if wanted:
        for member in team:
            candidates = {str(member.get(k) or "").strip().lower() for k in ("email", "login")}
            if wanted in candidates and member.get("initials"):
                return str(member["initials"])
    exact = (name or "").strip()
    if exact:
        for member in team:
            if str(member.get("name") or "").strip() == exact and member.get("initials"):
                return str(member["initials"])
    if exact:
        return derive_initials(exact)
    if wanted:
        return derive_initials(" ".join(p for p in re.split(r"[._\-+]+", wanted.split("@")[0]) if p))
    return ""


# ------------------------------------------------------------------------------ materiality

def parse_materiality(value: Any) -> Decimal:
    """A percentage 0 < x <= 100 with at most 4 decimals, from a number or "5" / "5%". Else 422."""

    if isinstance(value, bool):
        raise SetupSettingsError("invalid_materiality")
    try:
        if isinstance(value, (int, float)):
            number = Decimal(str(value))
        elif isinstance(value, str):
            match = _MATERIALITY_RE.fullmatch(value)
            if not match:
                raise SetupSettingsError("invalid_materiality")
            number = Decimal(match.group(1))
        else:
            raise SetupSettingsError("invalid_materiality")
    except InvalidOperation as exc:
        raise SetupSettingsError("invalid_materiality") from exc
    if not number.is_finite() or not (Decimal(0) < number <= Decimal(100)):
        raise SetupSettingsError("invalid_materiality")
    if number != number.quantize(Decimal("0.0001")):
        raise SetupSettingsError("invalid_materiality")
    return number


def _materiality_text(number: Decimal) -> str:
    return f"{format(number.normalize(), 'f')}%"


def materiality_pct(settings: dict[str, Any]) -> float | None:
    raw = settings.get("materialityThreshold")
    if raw is None:
        return None
    try:
        return float(parse_materiality(raw))
    except SetupSettingsError:
        return None  # an old free-text value: the recalculation falls back to its default


# ------------------------------------------------------------------------------ entry points

def normalize_setup_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``settings`` with the BE-1 keys validated and in their stored shape (sync part)."""

    out = dict(settings)
    out.pop("materialityThresholdPct", None)  # derived, read-only
    if "clientContacts" in out:
        contacts = _contacts(out["clientContacts"])
        out["clientContacts"] = contacts
        if contacts:  # the current frontend reads the single contact: mirror the first
            out["clientContact"] = {k: v for k, v in contacts[0].items() if k != "id"}
        else:
            out.pop("clientContact", None)
    if "engagementTeam" in out:
        out["engagementTeam"] = _team(out["engagementTeam"])
    if "materialityThreshold" in out:
        raw = out["materialityThreshold"]
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            del out["materialityThreshold"]
        else:
            out["materialityThreshold"] = _materiality_text(parse_materiality(raw))
    return out


async def prepare_setup_settings(db: AsyncSession, settings: dict[str, Any], org_id: Any) -> dict[str, Any]:
    """``normalize_setup_settings`` plus the check that every ``userId`` is an active user of ``org_id``."""

    out = normalize_setup_settings(settings)
    wanted: set[uuid.UUID] = set()
    for member in out.get("engagementTeam") or []:
        if "userId" in member:
            try:
                wanted.add(uuid.UUID(member["userId"]))
            except ValueError as exc:
                raise SetupSettingsError("team_user_not_in_org") from exc
    if wanted:
        rows = await db.execute(
            text("SELECT id FROM users WHERE id = ANY(:ids) AND org_id = :org AND status = 'active' "
                 "AND deleted_at IS NULL"),
            {"ids": list(wanted), "org": org_id},
        )
        if wanted - {r[0] for r in rows}:
            raise SetupSettingsError("team_user_not_in_org")
    for member in out.get("engagementTeam") or []:
        if "userId" in member:
            member["userId"] = str(uuid.UUID(member["userId"]))
    return out


def present_settings(settings: dict[str, Any] | None, engagement_id: Any) -> dict[str, Any]:
    """The settings as the API answers: old shapes read as the new ones, plus the derived percentage."""

    if not isinstance(settings, dict):
        return {}
    out = dict(settings)
    contacts = _contact_view(out, engagement_id)
    if contacts is not None:
        out["clientContacts"] = contacts
    team = _team_view(out, engagement_id)
    if team is not None:
        out["engagementTeam"] = team
    pct = materiality_pct(out)
    if pct is not None:
        out["materialityThresholdPct"] = pct
    return out
