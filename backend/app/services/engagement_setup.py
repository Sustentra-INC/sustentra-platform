"""BE-1 - "Engagement setup" settings: client contacts, engagement team, materiality threshold.

These live in ``engagements.settings`` (JSONB) next to the other Setup keys. The API layer
(``api/engagements.py``) calls ``prepare_setup_settings`` before saving and ``present_settings``
before answering; the sign-off code calls ``team_initials_for``.

Every problem raises ``SetupSettingsError`` carrying one machine-readable ``code`` (the route turns it
into ``422 {"detail": "<code>"}``). Nothing here raises for hostile input in any other way.

Principle: strict on what the user changed, lenient on what they did not. The frontend sends the whole
GET result back on every autosave, and old data may not satisfy today's rules (a team member with no
name, a "0%" threshold ...). An incoming entry that equals the stored entry with the same id (after the
same read view GET applies) passes through unchanged; new or changed entries are fully validated.
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.security.passwords import EMAIL_RE
from backend.app.services import category_lock

MAX_CONTACTS = 25
MAX_TEAM = 50
MAX_TEXT = 120
MAX_TITLE = 80
MAX_EMAIL = 254

_ID_RE = re.compile(r"[0-9a-f]{32}")
_MATERIALITY_RE = re.compile(r"\s*(\d+(?:\.\d+)?)\s*%?\s*")
_LEGACY_NS = uuid.UUID("5c1e5e0e-0b1e-4c3a-9a55-0d1e5b3a7c11")  # stable ids for entries stored before ids existed
_CONTACT_OPTIONAL = ("company", "title", "phone")


class SetupSettingsError(ValueError):
    """``entry`` (DA-9) says which list entry a ``contact_*`` / ``team_*`` problem is about:
    ``{"list": "clientContacts" | "engagementTeam", "index": <position in the sent list>, "id": <the id the client
    sent for it, else null>}``. None for a problem with the whole list or another setting."""

    def __init__(self, code: str, entry: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.entry = entry


def _entry_ref(list_name: str, index: int, raw: Any) -> dict[str, Any]:
    raw_id = raw.get("id") if isinstance(raw, dict) else None
    return {"list": list_name, "index": index, "id": raw_id if isinstance(raw_id, str) and raw_id else None}


def _at(exc: SetupSettingsError, list_name: str, index: int, raw: Any) -> SetupSettingsError:
    """``exc`` with the entry it is about (kept if it already names one)."""

    if exc.entry is None:
        exc.entry = _entry_ref(list_name, index, raw)
    return exc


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


def _is_email(value: Any) -> bool:
    return isinstance(value, str) and len(value.strip()) <= MAX_EMAIL and bool(EMAIL_RE.fullmatch(value.strip()))


def _pick_id(entry: dict[str, Any], seen: set[str], code: str) -> str:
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


def _comparable(entry: dict[str, Any]) -> dict[str, Any]:
    """An entry without its empty values and the derived flag, for 'is it unchanged'."""

    return {k: v for k, v in entry.items() if k not in ("initialsDerived", "portal") and v is not None and v != ""}


def _stored_match(entry: dict[str, Any], stored: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    raw = entry.get("id")
    return stored.get(raw) if isinstance(raw, str) else None


# ------------------------------------------------------------------------------ contacts

def _contact_view(settings: dict[str, Any], engagement_id: Any) -> list[dict[str, Any]] | None:
    """The contacts to answer with: the stored list, else the one old contact (with a stable id) when it
    has a name or an email (the frontend's empty default reads as no contacts)."""

    stored = settings.get("clientContacts")
    if isinstance(stored, list):
        return [c for c in stored if isinstance(c, dict)]
    legacy = settings.get("clientContact")
    if isinstance(legacy, dict):
        if any(str(legacy.get(k) or "").strip() for k in ("name", "email")):
            return [{**legacy, "id": uuid.uuid5(_LEGACY_NS, f"{engagement_id}:clientContact").hex}]
        return []
    return None


def _validate_contact(entry: Any, ids: set[str]) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise SetupSettingsError("contacts_invalid")
    name = _text(entry.get("name"), limit=MAX_TEXT, code="contact_name_invalid")
    if not name:
        raise SetupSettingsError("contact_name_required")
    email = _email(entry.get("email"), code="contact_email_invalid")
    item: dict[str, Any] = {"id": _pick_id(entry, ids, "contact_id_invalid"), "name": name, "email": email}
    for key in _CONTACT_OPTIONAL:
        val = _text(entry.get(key), limit=MAX_TEXT, code="contact_field_invalid")
        if val:
            item[key] = val
    return item


def _contacts(value: Any, stored_view: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise SetupSettingsError("contacts_invalid")
    if len(value) > MAX_CONTACTS:
        raise SetupSettingsError("too_many_contacts")
    stored = {c["id"]: c for c in stored_view if isinstance(c.get("id"), str)}
    out: list[dict[str, Any]] = []
    changed: list[bool] = []
    ids: set[str] = set()
    for index, entry in enumerate(value):
        before = _stored_match(entry, stored) if isinstance(entry, dict) else None
        if before is not None and _comparable(entry) == _comparable(before):
            if before["id"] in ids:
                raise SetupSettingsError("contact_id_invalid", _entry_ref("clientContacts", index, entry))
            ids.add(before["id"])
            out.append(dict(before))
            changed.append(False)
        else:
            try:
                out.append(_validate_contact(entry, ids))
            except SetupSettingsError as exc:
                raise _at(exc, "clientContacts", index, entry) from exc
            changed.append(True)
    for i, item in enumerate(out):  # a new or edited email must not repeat another contact's
        if changed[i]:
            mail = str(item["email"]).strip().lower()
            if any(j != i and str(o.get("email") or "").strip().lower() == mail for j, o in enumerate(out)):
                raise SetupSettingsError("contact_email_duplicate", _entry_ref("clientContacts", i, value[i]))
    return out


def _mirror(contact: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in contact.items() if k != "id"}


def _apply_contacts(out: dict[str, Any], stored: dict[str, Any], engagement_id: Any) -> None:
    view = _contact_view(stored, engagement_id) or []
    if "clientContacts" in out:
        contacts = _contacts(out["clientContacts"], view)
        out["clientContacts"] = contacts
        if contacts:  # the current frontend reads the single contact: mirror the first
            out["clientContact"] = _mirror(contacts[0])
        else:
            out.pop("clientContact", None)
        return
    if not isinstance(stored.get("clientContacts"), list):
        return  # nothing stored in the new shape: an old-style write of clientContact alone is as before
    # An old-UI save never sends clientContacts: keep the stored list; its clientContact edits entry 0.
    contacts = [dict(c) for c in view]
    incoming = out.get("clientContact")
    if contacts and isinstance(incoming, dict) and any(str(incoming.get(k) or "").strip() for k in ("name", "email")):
        first = contacts[0]
        if _comparable(incoming) != _comparable(_mirror(first)):
            try:
                merged = _validate_contact({**_mirror(first), **incoming, "id": first["id"]}, set())
            except SetupSettingsError:
                raise  # the old UI never sent a clientContacts list or an id: no entry to point at
            if any(str(c.get("email") or "").strip().lower() == merged["email"] for c in contacts[1:]):
                raise SetupSettingsError("contact_email_duplicate")
            for key in _CONTACT_OPTIONAL:  # fields the old UI cleared are cleared
                if key not in incoming or not incoming.get(key):
                    merged.pop(key, None)
            contacts[0] = merged
    out["clientContacts"] = contacts
    if contacts:
        out["clientContact"] = _mirror(contacts[0])
    else:
        out.pop("clientContact", None)


# ------------------------------------------------------------------------------ team

def derive_initials(name: str | None) -> str:
    """First letters of the first and last words that have a letter, upper-case ("Dana Reyes" -> "DR",
    "Dana" -> "D", "Łukasz Ørsted" -> "ŁØ", "李雷" -> "李"). "" only when the name has no letter."""

    words = [w for w in re.split(r"\s+", (name or "").strip()) if any(c.isalpha() for c in w)]
    if not words:
        return ""
    picked = [words[0], words[-1]] if len(words) > 1 else words
    return "".join(next(c for c in w if c.isalpha()).upper()[:1] for w in picked)


def _initials(value: Any) -> str:
    """Explicit initials: 1-4 letters (any script) after dropping dots and spaces; digits and punctuation fail."""

    if not isinstance(value, str):
        raise SetupSettingsError("team_initials_invalid")
    cleaned = re.sub(r"[.\s]", "", value)
    if not cleaned:
        raise SetupSettingsError("team_initials_required")
    upper = cleaned.upper()
    if not cleaned.isalpha() or not 1 <= len(upper) <= 4:
        raise SetupSettingsError("team_initials_invalid")
    return upper


def _team_view(settings: dict[str, Any], engagement_id: Any) -> list[dict[str, Any]] | None:
    raw = settings.get("engagementTeam")
    if not isinstance(raw, list):
        return None
    out: list[dict[str, Any]] = []
    used: set[str] = set()
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        name = item.get("name") if isinstance(item.get("name"), str) else ""
        login = item.get("login") if isinstance(item.get("login"), str) else None
        if not (isinstance(item.get("id"), str) and item["id"]):
            # Unique even when two old entries share a login: the position is part of the id.
            item["id"] = uuid.uuid5(_LEGACY_NS, f"{engagement_id}:team:{index}:{login or name}").hex
        if item["id"] in used:  # a stored duplicate id must not make two entries one
            item["id"] = uuid.uuid5(_LEGACY_NS, f"{engagement_id}:team:{index}:{item['id']}").hex
        used.add(item["id"])
        if not item.get("initials"):
            item["initials"] = derive_initials(name)
            item["initialsDerived"] = True
        else:
            item["initialsDerived"] = bool(item.get("initialsDerived"))
        if not item.get("email") and login and _is_email(login):
            item["email"] = login.strip()
        out.append(item)
    return out


def _validate_team_member(entry: dict[str, Any], ids: set[str], before: dict[str, Any] | None) -> dict[str, Any]:
    name = _text(entry.get("name"), limit=MAX_TEXT, code="team_name_invalid")
    if not name:
        raise SetupSettingsError("team_name_required")
    raw_initials = entry.get("initials")
    if raw_initials is None or (isinstance(raw_initials, str) and not re.sub(r"[.\s]", "", raw_initials)):
        initials, derived = derive_initials(name), True  # none given: derived from the name
        if not initials:
            raise SetupSettingsError("team_initials_required")
    else:
        initials = _initials(raw_initials)
        derived = False
        if before is not None and before.get("name") != name:
            # Still the initials the server derived for the old name: follow the rename.
            was_derived = bool(before.get("initialsDerived")) or entry.get("initialsDerived") is True
            if was_derived and initials == before.get("initials"):
                initials, derived = derive_initials(name) or initials, True
        elif before is None and entry.get("initialsDerived") is True and initials == derive_initials(name):
            derived = True
        elif before is not None and before.get("initialsDerived") and initials == before.get("initials"):
            derived = True  # unchanged initials of a derived entry stay derived
    item: dict[str, Any] = {"id": _pick_id(entry, ids, "team_id_invalid"), "name": name, "initials": initials,
                            "initialsDerived": derived}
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
    return item


def _sign_ins(member: dict[str, Any]) -> set[str]:
    """What a sign-off can find a team entry by: its email and sign-in name, in lower case."""

    return {v for k in ("email", "login") if (v := str(member.get(k) or "").strip().lower())}


def _team(value: Any, stored_view: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], set[str]]:
    """The validated team and the userIds that are new or changed (only those are checked against the org)."""

    if not isinstance(value, list):
        raise SetupSettingsError("team_invalid")
    if len(value) > MAX_TEAM:
        raise SetupSettingsError("too_many_team_members")
    stored = {m["id"]: m for m in stored_view}
    picked = {sign_in: m for m in stored_view if m.get("userId") for sign_in in _sign_ins(m)}
    claimed: set[str] = set()
    out: list[dict[str, Any]] = []
    check_users: set[str] = set()
    ids: set[str] = set()
    for index, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise SetupSettingsError("team_invalid")
        sent = entry  # the entry as the client sent it (its id, for the error's reference)
        before = _stored_match(entry, stored)
        if before is None and not entry.get("id") and entry.get("login") is not None:
            # The old UI sends {name, login} with no id: the stored entry with the same pair is that one.
            before = next((m for m in stored_view if m["id"] not in claimed and m.get("name") == entry.get("name")
                           and m.get("login") == entry.get("login")), None)
            entry = {**entry, "id": before["id"]} if before else entry
            if before is not None and _comparable(entry) != _comparable(before):
                entry = {**before}  # same name and login: what else the old UI sends is not an edit
        if before is not None and _comparable(entry) == _comparable(before) and before["id"] not in claimed:
            claimed.add(before["id"])
            ids.add(before["id"])
            out.append(dict(before))
            continue
        try:
            item = _validate_team_member(entry, ids, before)
        except SetupSettingsError as exc:
            raise _at(exc, "engagementTeam", index, sent) from exc
        if "userId" not in item:  # a picked person stays picked, under their own name, also when the userId is dropped
            tied = before if before and before.get("userId") else next(
                (picked[k] for k in sorted(_sign_ins(item)) if k in picked), None)
            if tied is not None:
                if item["name"] != tied.get("name"):
                    raise SetupSettingsError("team_name_invalid", _entry_ref("engagementTeam", index, sent))
                item["userId"] = tied["userId"]
        if before is not None:
            claimed.add(before["id"])
        if "userId" in item and (before is None or before.get("userId") != item["userId"]):
            check_users.add(item["userId"])
        out.append(item)
    _refuse_second_rows(out, value, stored)
    return out, check_users


def _refuse_second_rows(team: list[dict[str, Any]], sent_team: list[Any], stored: dict[str, dict[str, Any]]) -> None:
    """A new row, or one whose email or sign-in name changed, may not share either with a picked person's row: a
    sign-off would show whichever of the two comes first."""

    for index, member in enumerate(team):
        before = stored.get(member["id"])
        if before is not None and _sign_ins(before) == _sign_ins(member):
            continue
        if any(other.get("userId") and _sign_ins(other) & _sign_ins(member)
               for at, other in enumerate(team) if at != index):
            raise SetupSettingsError("team_name_invalid", _entry_ref("engagementTeam", index, sent_team[index]))


def team_initials_for(settings: dict[str, Any] | None, email: str | None = None, name: str | None = None) -> str:
    """A signer's initials: the team member with that email (or old sign-in name), else the one with
    exactly that name, else initials derived from the name (or from the email's local part).
    Returns "" when there is nothing to derive from (no letter in the name or email): callers must handle it."""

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
        return derive_initials(exact)
    if wanted:
        return derive_initials(" ".join(p for p in re.split(r"[._\-+]+", wanted.split("@")[0]) if p))
    return ""


def initials_of_signer(settings: dict[str, Any] | None, by: str | None, stored: str | None = None) -> str:
    """The initials a stamp shows for ``by`` (a name, or the e-mail of a person with no name): the ones ``stored`` when it
    was signed, else Setup's for them (``team_initials_for``)."""

    if stored:
        return stored
    email = by if by and "@" in by else None
    return team_initials_for(settings, email, None if email else by)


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
        return None  # an old free-text or out-of-range value: the recalculation reads it as it always did


# ------------------------------------------------------------------------------ entry points

def _normalize(settings: dict[str, Any], stored: dict[str, Any] | None, engagement_id: Any) -> tuple[dict[str, Any], set[str]]:
    stored = stored if isinstance(stored, dict) else {}
    out = dict(settings)
    out.pop("materialityThresholdPct", None)  # derived, read-only
    _apply_contacts(out, stored, engagement_id)
    check_users: set[str] = set()
    if "engagementTeam" in out:
        out["engagementTeam"], check_users = _team(out["engagementTeam"], _team_view(stored, engagement_id) or [])
    if "materialityThreshold" in out:
        raw = out["materialityThreshold"]
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            del out["materialityThreshold"]
        elif not (isinstance(raw, str) and raw == stored.get("materialityThreshold")):  # unchanged: kept verbatim
            out["materialityThreshold"] = _materiality_text(parse_materiality(raw))
    if "enabledCategories" not in out and stored.get("enabledCategories") is not None:
        out["enabledCategories"] = stored["enabledCategories"]  # a save that does not know the key keeps the lock
    if "enabledCategories" in out:  # BE-14: only an explicit null clears it
        try:
            enabled = category_lock.normalize(out["enabledCategories"], stored.get("enabledCategories"))
        except category_lock.EnabledCategoriesError as exc:
            raise SetupSettingsError(exc.code) from exc
        if enabled is None:
            del out["enabledCategories"]
        else:
            out["enabledCategories"] = enabled
    return out, check_users


def normalize_setup_settings(settings: dict[str, Any], stored: dict[str, Any] | None = None,
                             engagement_id: Any = "") -> dict[str, Any]:
    """A copy of ``settings`` with the BE-1 keys validated and in their stored shape (no database)."""

    return _normalize(settings, stored, engagement_id)[0]


async def prepare_setup_settings(db: AsyncSession, settings: dict[str, Any], org_id: Any,
                                 stored: dict[str, Any] | None = None, engagement_id: Any = "") -> dict[str, Any]:
    """``normalize_setup_settings`` plus the check that every new or changed ``userId`` is an active user
    of ``org_id``."""

    out, check_users = _normalize(settings, stored, engagement_id)
    team = out.get("engagementTeam") or []
    sent_team = settings.get("engagementTeam")  # the saved list keeps the sent order: same index, the sent id

    stored_by_id = {m["id"]: m for m in _team_view(stored if isinstance(stored, dict) else {}, engagement_id) or []}

    def _not_in_org(bad: set[str]) -> SetupSettingsError:
        for index, member in enumerate(team):  # the first new or changed entry naming one of the bad users
            before = stored_by_id.get(member.get("id"))
            if before is not None and before.get("userId") == member.get("userId"):
                continue  # unchanged: it was not checked
            if member.get("userId") in bad:
                sent = sent_team[index] if isinstance(sent_team, list) and index < len(sent_team) else None
                return SetupSettingsError("team_user_not_in_org", _entry_ref("engagementTeam", index, sent))
        return SetupSettingsError("team_user_not_in_org")

    wanted: set[uuid.UUID] = set()
    for raw in sorted(check_users):
        try:
            wanted.add(uuid.UUID(raw))
        except ValueError as exc:
            raise _not_in_org({raw}) from exc
    if wanted:
        rows = await db.execute(
            text("SELECT id FROM users WHERE id = ANY(:ids) AND org_id = :org AND status = 'active' "
                 "AND role <> 'client' AND deleted_at IS NULL"),
            {"ids": list(wanted), "org": org_id},
        )
        missing = wanted - {r[0] for r in rows}
        if missing:
            raise _not_in_org({raw for raw in check_users if uuid.UUID(raw) in missing})
    for member in out.get("engagementTeam") or []:
        if member.get("userId") in check_users:
            member["userId"] = str(uuid.UUID(member["userId"]))
    await _check_picked_names(db, team, sent_team, stored_by_id, org_id)
    return out


async def _check_picked_names(db: AsyncSession, team: list[dict[str, Any]], sent_team: Any,
                              stored_by_id: dict[str, dict[str, Any]], org_id: Any) -> None:
    """A new or changed entry with a ``userId`` carries that account's own name (or its email): a picked person's
    name is not typed over, so one person's sign-off can't show another's initials."""

    kept = {(m.get("userId"), m.get("name")) for m in stored_by_id.values()}
    changed: list[tuple[int, uuid.UUID, str, set[str]]] = []
    for index, member in enumerate(team):
        before = stored_by_id.get(member["id"])
        if not member.get("userId") or (before is not None and before.get("userId") == member["userId"]
                                        and before.get("name") == member.get("name")
                                        and _sign_ins(before) == _sign_ins(member)):
            continue
        changed.append((index, uuid.UUID(member["userId"]), str(member.get("name")), _sign_ins(member)))
    if not changed:
        return
    rows = (await db.execute(
        text("SELECT id, email, TRIM(COALESCE(first_name, '') || ' ' || COALESCE(last_name, '')) AS name "
             "FROM users WHERE org_id = :org AND (id = ANY(:ids) OR lower(email) = ANY(:emails))"),
        {"ids": [user_id for _, user_id, _, _ in changed], "org": org_id,
         "emails": sorted({k for *_, sign_ins in changed for k in sign_ins})},
    )).all()
    names = {row.id: {row.name.strip(), row.email} for row in rows}
    owners = {row.email.lower(): row.id for row in rows}
    for index, user_id, name, sign_ins in changed:
        named = (str(user_id), name) in kept or name in names.get(user_id, set())
        if not named or any(owners.get(k, user_id) != user_id for k in sign_ins):  # their name, and not another's sign-in
            sent = sent_team[index] if isinstance(sent_team, list) and index < len(sent_team) else None
            raise SetupSettingsError("team_name_invalid", _entry_ref("engagementTeam", index, sent))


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
