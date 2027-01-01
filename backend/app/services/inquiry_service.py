"""Inquiry lines (``inquiry_lines``, migration 0066): the documents asked for once at the start, and then tracked.

Every read and write names the engagement, and the table's row security keeps organizations apart. A line is never
deleted: Remove marks it. What has arrived is not stored (``inquiry_coverage``). Nothing here sends anything or touches a
document, a review decision or a value.

Status is worked out, never typed: ``draft`` until sent; then ``done`` when the received documents cover the period (or
one arrived for a line with no period, or a person marked it complete), ``pending`` while a file's dates could not be
read, else ``sent``.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.security.passwords import EMAIL_RE
from backend.app.services import calculation_lines as cl
from backend.app.services import inquiry_coverage as coverage
from backend.app.services.engagement_setup import derive_initials, present_settings

TABLE = "inquiry_lines"
DRAFT, SENT = "draft", "sent"
PENDING, DONE = "pending", "done"
TRACK_ORDER = {PENDING: 0, SENT: 1, DONE: 2}
MAX_LINES = 500  # live lines of one engagement
# API field -> (column, longest)
TEXT_FIELDS = {"document": ("document", 200), "category": ("category", 120), "facility": ("facility", 120),
               "period": ("period_text", 80), "message": ("message", 4000)}
EDITABLE = (*TEXT_FIELDS, "categoryKey", "contactId", "due")
CATEGORY_KEY = re.compile(r"^[a-z_]+(:[a-z0-9-]{1,60}|:general)?$")
BOUNDARY_LABEL = "Boundary"
_COLUMNS = ("id::text AS id, document, category, category_key, facility, period_text, period_start, period_end, measure, "
            "contact_id, due, message, state, suggested, source_line_key, added_by_initials, sent_at, "
            "sent_by_initials, email_result, completed_at, completed_by_initials, removed_at, request_id, version")
_INSERTABLE = ("document", "category", "category_key", "facility", "period_text", "period_start", "period_end",
               "measure", "contact_id", "due", "message", "suggested", "source_line_key", "added_by",
               "added_by_initials")


class InquiryError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


# --- the database ---------------------------------------------------------------------------------
async def rows(db: AsyncSession, engagement_id: Any, *, removed: bool = False) -> list[dict[str, Any]]:
    kept = "" if removed else " AND removed_at IS NULL"
    found = await db.execute(text(
        f"SELECT {_COLUMNS} FROM {TABLE} WHERE engagement_id = :e{kept} ORDER BY created_at, id"),
        {"e": engagement_id})
    return [dict(r) for r in found.mappings()]


async def locked(db: AsyncSession, engagement_id: Any, line_id: str, version: Any = None) -> dict[str, Any]:
    """The line under its row lock, so two writers take turns. 404 for a removed line or another engagement's; 409
    ``line_changed`` when the caller names a version that is no longer the line's."""

    try:
        uuid.UUID(line_id)  # anything else is no line's id (and a NUL byte must not reach the database)
    except ValueError:
        raise InquiryError(404, "line_not_found") from None
    found = await db.execute(text(
        f"SELECT {_COLUMNS} FROM {TABLE} WHERE engagement_id = :e AND id::text = :id AND removed_at IS NULL "
        "FOR UPDATE"), {"e": engagement_id, "id": line_id})
    row = found.mappings().first()
    if row is None:
        raise InquiryError(404, "line_not_found")
    if version is not None and version != row["version"]:
        raise InquiryError(409, "line_changed")
    return dict(row)


async def insert(db: AsyncSession, org_id: Any, engagement_id: Any, values: Mapping[str, Any]) -> str | None:
    """The new line's id, or None when its calculation line already has a suggestion (two people suggesting at once)."""

    columns = [c for c in _INSERTABLE if c in values]
    found = await db.execute(text(
        f"INSERT INTO {TABLE} (org_id, engagement_id, {', '.join(columns)}) "
        f"VALUES (:org_id, :engagement_id, {', '.join(':' + c for c in columns)}) "
        "ON CONFLICT (engagement_id, source_line_key) DO NOTHING RETURNING id::text"),
        {"org_id": org_id, "engagement_id": engagement_id, **{c: values[c] for c in columns}})
    return found.scalar_one_or_none()


async def update(db: AsyncSession, engagement_id: Any, line_id: str, values: Mapping[str, Any],
                 stamps: Sequence[str] = ()) -> dict[str, Any]:
    """``values`` set and each column in ``stamps`` set to now, on a line the caller holds the lock of."""

    sets = [f"{c} = :{c}" for c in values] + [f"{c} = now()" for c in stamps]
    found = await db.execute(text(
        f"UPDATE {TABLE} SET {', '.join(sets)}, updated_at = now(), version = version + 1 "
        f"WHERE engagement_id = :e AND id::text = :id RETURNING {_COLUMNS}"),
        {**values, "e": engagement_id, "id": line_id})
    return dict(found.mappings().one())


async def unmark(db: AsyncSession, engagement_id: Any, line_id: str, user_id: Any, initials: str) -> dict[str, Any]:
    """Takes Mark complete off a line the caller holds the lock of. Who had marked it, and who took it off, is added to
    ``completion_history``, so neither is lost."""

    found = await db.execute(text(
        f"UPDATE {TABLE} SET completion_history = completion_history || jsonb_build_object("
        "'completedBy', completed_by, 'completedByInitials', completed_by_initials, 'completedAt', completed_at, "
        "'unmarkedBy', CAST(:user AS uuid), 'unmarkedByInitials', CAST(:initials AS text), 'unmarkedAt', now()), "
        "completed_at = NULL, completed_by = NULL, completed_by_initials = NULL, updated_at = now(), "
        f"version = version + 1 WHERE engagement_id = :e AND id::text = :id RETURNING {_COLUMNS}"),
        {"user": user_id, "initials": initials, "e": engagement_id, "id": line_id})
    return dict(found.mappings().one())


async def ties(db: AsyncSession, engagement_id: Any) -> dict[str, frozenset[str]]:
    """``{document_id: line ids}``: the files the client uploaded for a line."""

    found = await db.execute(text("SELECT document_id, line_id::text AS line_id FROM inquiry_uploads "
                                  "WHERE engagement_id = :e"), {"e": engagement_id})
    out: dict[str, set[str]] = {}
    for row in found.mappings():
        out.setdefault(row["document_id"], set()).add(row["line_id"])
    return {document: frozenset(lines) for document, lines in out.items()}


async def upload_names(db: AsyncSession, engagement_id: Any) -> dict[str, str]:
    """``{document_id: the client's own file name}`` of the files uploaded for a line."""

    found = await db.execute(text("SELECT document_id, file_name FROM inquiry_uploads WHERE engagement_id = :e"),
                             {"e": engagement_id})
    return {row["document_id"]: row["file_name"] for row in found.mappings()}


async def tie(db: AsyncSession, org_id: Any, engagement_id: Any, line_id: str, document_id: str, file_name: str,
              user_id: Any) -> None:
    await db.execute(text(
        "INSERT INTO inquiry_uploads (org_id, engagement_id, line_id, document_id, file_name, client_user_id) "
        "VALUES (:org, :e, CAST(:line AS uuid), :doc, :name, :user) ON CONFLICT (line_id, document_id) DO NOTHING"),
        {"org": org_id, "e": engagement_id, "line": line_id, "doc": document_id, "name": file_name, "user": user_id})


# --- what a person sends --------------------------------------------------------------------------
def _clean(value: Any, field: str, limit: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InquiryError(422, f"invalid_{field}")
    allowed = "\n\t" if field == "message" else ""
    value = value.replace("\r\n", "\n").strip()
    if any(unicodedata.category(ch) in ("Cc", "Cs") and ch not in allowed for ch in value):
        raise InquiryError(422, f"invalid_{field}")
    if len(value) > limit:
        raise InquiryError(422, f"{field}_too_long")
    return value


def contacts(engagement: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Setup's client contacts by id."""

    shown = present_settings(engagement.get("settings"), engagement.get("id"))
    return {c["id"]: c for c in shown.get("clientContacts") or []
            if isinstance(c, dict) and isinstance(c.get("id"), str)}


def contact_email(contact: Mapping[str, Any] | None) -> str | None:
    email = str((contact or {}).get("email") or "").strip().lower()
    return email if len(email) <= 254 and EMAIL_RE.fullmatch(email) else None


def _category_key_of(label: str, lines: Sequence[cl.CalculationLine]) -> str:
    """The category a typed name means: one of the engagement's fuels, else an emission category, else Boundary."""

    wanted = " ".join(label.split()).casefold()
    if not wanted:
        return ""
    for line in lines:
        if line.level2_label.casefold() == wanted:
            return f"{line.category}:{line.level2}"
    for key, name, _ in cl.CATEGORIES:
        if name.casefold() == wanted:
            return key
    return cl.BLOCK_SUMMARY if wanted == BOUNDARY_LABEL.casefold() else ""


def _label_of(key: str, lines: Sequence[cl.CalculationLine]) -> str:
    if key == cl.BLOCK_SUMMARY:
        return BOUNDARY_LABEL
    category, _, level2 = key.partition(":")
    for line in lines:
        if line.category == category and line.level2 == level2:
            return line.level2_label
    return cl.CATEGORY_LABEL.get(category, "")


def changes(body: Mapping[str, Any], current: Mapping[str, Any], engagement: Mapping[str, Any],
            lines: Sequence[cl.CalculationLine]) -> dict[str, Any]:
    """The columns a request's fields set, checked; ``current`` is the line as it is ({} for a new one)."""

    out: dict[str, Any] = {}
    for field, (column, limit) in TEXT_FIELDS.items():
        if field in body:
            out[column] = _clean(body[field], field, limit)
    if "categoryKey" in body:
        key = _clean(body["categoryKey"], "categoryKey", 80)
        if key and key != cl.BLOCK_SUMMARY and not (
                CATEGORY_KEY.match(key) and key.partition(":")[0] in cl.CATEGORY_LABEL):
            raise InquiryError(422, "invalid_categoryKey")
        out["category_key"] = key
        if "category" not in body:
            out["category"] = _label_of(key, lines)
    elif "category" in body and out["category"] != current.get("category"):
        out["category_key"] = _category_key_of(out["category"], lines)
    if "contactId" in body:
        contact = body["contactId"]
        if contact is not None and contact != current.get("contact_id") and (
                not isinstance(contact, str) or contact not in contacts(engagement)):
            raise InquiryError(422, "contact_not_found")
        out["contact_id"] = contact
    if "due" in body:
        due = body["due"]
        try:
            out["due"] = None if due in (None, "") else date.fromisoformat(due)
        except (TypeError, ValueError):
            raise InquiryError(422, "invalid_due") from None
    merged = {**current, **out}
    key, period = str(merged.get("category_key") or ""), str(merged.get("period_text") or "")
    if not current or "period_text" in out or "category_key" in out:
        out["period_start"], out["period_end"] = coverage.parse_period(period, reporting_period(engagement))
        out["measure"] = coverage.measure_of(key, period)
    return out


def reporting_period(engagement: Mapping[str, Any]) -> tuple[date | None, date | None]:
    found = []
    for name in ("reporting_period_start", "reporting_period_end"):
        value = engagement.get(name)
        found.append(date.fromisoformat(value[:10]) if isinstance(value, str) and value else value or None)
    return found[0], found[1]


# --- what is answered -----------------------------------------------------------------------------
def draft_message(row: Mapping[str, Any]) -> str:
    """The sheet's own sentence, shown as grey text until a person takes it (B12). "" without a document name."""

    if not row["document"]:
        return ""
    words = f"Please send the {row['document']}"
    if row["facility"]:
        words += f" for {row['facility']}"
    if row["period_text"]:
        words += f", {row['period_text']}"
    return words + "."


def view(row: Mapping[str, Any], people: Mapping[str, Mapping[str, Any]],
         found: Sequence[coverage.Arrival], sites: int) -> dict[str, Any]:
    """One line as the API answers it. A draft has no coverage: it is not being tracked yet."""

    sent = row["state"] == SENT
    seen = coverage.coverage(row, found, sites) if sent else {
        "received": [], "coversPeriod": False, "missing": None, "missingMonths": [], "missingByFacility": [],
        "noDates": False}
    completed = row["completed_at"] is not None
    if not sent:
        status = DRAFT
    elif completed or seen["coversPeriod"]:
        status = DONE
    else:
        status = PENDING if seen["noDates"] else SENT
    if status == DONE:
        seen = {**seen, "missing": None, "missingMonths": [], "missingByFacility": []}
    contact = people.get(row["contact_id"] or "")
    name = str((contact or {}).get("name") or "")
    return {
        "id": row["id"], "state": row["state"], "status": status,
        "source": {"suggested": row["suggested"], "addedBy": row["added_by_initials"]},
        "document": row["document"], "category": row["category"], "categoryKey": row["category_key"],
        "facility": row["facility"], "period": row["period_text"], "periodStart": _iso(row["period_start"]),
        "periodEnd": _iso(row["period_end"]), "measure": row["measure"],
        "to": None if contact is None else {
            "id": row["contact_id"], "name": name, "title": contact.get("title"), "initials": derive_initials(name)},
        "due": _iso(row["due"]), "message": row["message"], "draftMessage": draft_message(row),
        "sentAt": _iso(row["sent_at"]), "sentBy": row["sent_by_initials"], "emailResult": row["email_result"],
        "completed": {"by": row["completed_by_initials"], "at": _iso(row["completed_at"])} if completed else None,
        "requestId": row["request_id"], "version": row["version"], **seen,
    }


def page(views: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The Build and Track lists with the counts over them (B9, B10)."""

    build = [v for v in views if v["state"] == DRAFT]
    tracked = [v for v in views if v["state"] == SENT]
    days: dict[str, list[Mapping[str, Any]]] = {}
    for v in sorted(tracked, key=lambda v: v["sentAt"]):
        days.setdefault(v["sentAt"][:10], []).append(v)
    return {
        "notDone": sum(v["status"] != DONE for v in views),
        "build": {"lines": build, "documents": len(build),
                  "contacts": len({v["to"]["id"] for v in build if v["to"]})},
        "track": {
            "groups": [{"sentOn": day, "lines": sorted(lines, key=lambda v: TRACK_ORDER[v["status"]])}
                       for day, lines in days.items()],
            "toCome": sum(v["status"] != DONE for v in tracked),
            "inRequests": sum(v["requestId"] is not None for v in tracked),
            "toCheck": sum(v["status"] != DONE and v["noDates"] for v in tracked),
        },
    }


def _iso(value: Any) -> str | None:
    return None if value is None else value.isoformat()
