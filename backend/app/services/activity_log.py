"""BE-12 - the engagement activity log: every audit event of one engagement, as plain English.

The log is ``audit_logs`` read by ``engagement_id`` (migration 0035: a generated column that reads the engagement
from the event's target or its ``metadata.engagement_id``, so every event that names an engagement is found, old
rows included). One indexed query reads a page, newest first by the keyset ``(created_at, id)``; the actor comes
in the same query (a join on the users primary key), and every other name is resolved for the whole page at once:
document file names from one listing of the engagement's documents, request titles from one read of the
``workpaper_items`` rows, field and line names from the code's own catalogs and the engagement's settings.

What an item may say. Audit metadata holds ids, counts and names of things the reviewers themselves chose (a line,
a folder, a category); ``label`` and ``summary`` are built here from a fixed list of those keys and from nothing
else, so a value, a unit, a note, a reason or a comment body can never reach an item, whatever a future event
puts in its metadata. Names are resolved when the log is read: a document that has been deleted shows as
"(deleted)". Sustentra's AI is named "Sustentra's AI", never by a model.

``EVENT_LABELS`` is the list of events the log knows: a test finds every event type written anywhere in the code
and fails when one has no label here (or is not declared as an event no engagement owns).
"""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services import audit_query, ef_source, line_gwp
from backend.app.services import methodology_review as methodology_rules
from backend.app.services import request_conclusion, workpaper_item_service

MAX_LIMIT = 200
DEFAULT_LIMIT = 50
EXPORT_PAGE = 500
# B-7: saves of the Setup by the same person, each within this long of the one before, show as one row.
SAVE_GROUP_GAP = timedelta(minutes=5)
SAVE_GROUP_EVENT = "engagement_updated"
_TAIL_BATCH = 100
_TAIL_MAX = 2000  # most rows read past a page to finish its last group
# Undo accept takes back each value the Accept wrote, one "removed" event each, in the same transaction as its own
# event. The list shows that one event only. Same transaction time (the column's default), request, actor and
# document: nothing a reviewer removed by hand can match. The events stay stored and the CSV keeps them all.
_PART_OF_AN_UNDO = """NOT (a.event_type = 'review_value_removed' AND EXISTS (
    SELECT 1 FROM audit_logs u
     WHERE u.engagement_id = a.engagement_id AND u.engagement_id IS NOT NULL AND u.created_at = a.created_at
       AND u.event_type = 'document_record_accept_undone' AND u.org_id = a.org_id
       AND u.actor_user_id IS NOT DISTINCT FROM a.actor_user_id
       AND u.request_id IS NOT DISTINCT FROM a.request_id
       AND u.metadata ->> 'document_id' = a.metadata ->> 'document_id'))"""
MAX_TYPES = 50
DELETED = "(deleted)"
AI = "Sustentra's AI"

# --- the list of events ------------------------------------------------------------------------------
# event_type -> the short label (what kind of event it is). The summary sentence is built by ``_summary``.
EVENT_LABELS: dict[str, str] = {
    # the engagement and its Setup
    "engagement_created": "Engagement created",
    "engagement_updated": "Setup changed",
    "engagement_archived": "Engagement archived",
    "engagement_member_added": "Member added",  # PR 390
    "engagement_member_removed": "Member removed",  # PR 390
    # documents
    "document_uploaded": "Document uploaded",
    "document_downloaded": "Document downloaded",
    "document_read_requested": "Document read",
    "document_type_confirmed": "Document type confirmed",  # DB-5
    "document_exact_copy_set_aside": "Document set aside as an exact copy",  # B6
    "document_partial_accepted": "Partly read document accepted as is",  # C-1
    "document_record_accepted": "Document record accepted",  # PRO-101
    "document_record_accept_undone": "Document record Accept undone",  # PRO-101
    # value review
    "review_value_accepted": "Value accepted",
    "review_value_edited": "Value edited",
    "review_value_rejected": "Value rejected",
    "review_values_counted_in_total": "Counted in the document's total",  # PRO-124
    "review_value_added": "Value added by a reviewer",  # B-1
    "review_value_removed": "Added value removed",  # B-1
    "review_value_more_evidence_requested": "More evidence requested",
    "review_values_bulk_accepted": "Values accepted in bulk",
    # methodology and calculation lines
    "methodology_decision": "Methodology decision",
    "methodology_box_accepted": "Methodology box accepted",  # PR 2 of 4: every pending field of a box, one event
    "methodology_box_accept_undone": "Methodology box Accept undone",  # PRO-159
    "methodology_prefill": "Methodology suggestions",
    "methodology_prefill_reused": "Methodology suggestions reused",
    "line_suggestion": "Calculation line suggestions",  # PRO-97
    "calc_line_decision": "Calculation line decision",
    "company_workbook_located": "Company workbook read",  # BE-11m
    "company_value_decision": "Company value decision",  # BE-11c
    "consolidation_mapping_decision": "Consolidation mapping",
    "facility_shares_accepted": "Facility shares accepted",  # PRO-20
    "quality_finding_resolved": "Possible duplicate resolved",  # BE-15c
    # comments (never their text)
    "comment_added": "Comment added",
    "comment_edited": "Comment edited",
    "comment_deleted": "Comment deleted",
    # sign-off (PR 391)
    "signoff_signed": "Signed off",
    "signoff_cancelled": "Sign-off cancelled",
    # requests
    "request_created": "Request created",
    "request_edited": "Request edited",
    "request_sent": "Request sent",
    "request_message_sent": "Request email sent",  # R-5
    "request_message_failed": "Request email not delivered",  # R-5
    "request_resolved": "Request closed",
    "request_reopened": "Request reopened",
    "request_withdrawn": "Request withdrawn",
    "request_moved": "Request moved",
    "request_reply_added": "Reply added",  # PR 395
    "request_reply_deleted": "Reply deleted",  # PR 395
    "request_file_downloaded": "Request file downloaded",  # PR 395
    "client_invited": "Client invited",  # BE-8
    "client_access_revoked": "Client access removed",  # BE-8
    "client_reply_added": "Client replied",  # BE-8
    "client_upload": "Client uploaded files",  # BE-8
    "request_people_changed": "Request people changed",  # BE-10
    "request_follow_up": "Request reminded",  # BE-10
    "client_done": "Client marked uploads as done",  # BE-8b
    "request_category_created": "Category created",
    "request_category_renamed": "Category renamed",
    "request_category_deleted": "Category deleted",
    "request_file_saved": "File saved to Supporting documents",
    "request_file_replaced": "Document replaced",
    "evidence_arrivals_dismissed": "New arrivals dismissed",
    # Inquiry, and what Sustentra's AI drafts (sheet "Requests", B30)
    "inquiry_list_suggested": "List suggested",
    "inquiry_document_added": "Inquiry: document added",
    "inquiry_document_edited": "Inquiry: document edited",
    "inquiry_document_removed": "Inquiry: document removed",
    "inquiry_document_sent": "Inquiry: document sent",
    "inquiry_document_completed": "Inquiry: marked complete",
    "inquiry_document_unmarked": "Inquiry: unmarked",
    "inquiry_draft_request_made": "Inquiry: draft request made for a gap",
    "request_message_drafted": "Message drafted",
    "request_conclusion_drafted": "Conclusion drafted",
    # saves
    "workpaper_item_saved": "Saved",
    "document_decision_saved": "Document decision",  # DA-6: withdraw, duplicate, replacing another document, note
    # evidence lines, folders and placement
    "evidence_line_created": "Calculation line added",
    "evidence_line_renamed": "Calculation line renamed",
    "evidence_line_deleted": "Calculation line deleted",
    "evidence_level2_renamed": "Fuel renamed",
    "evidence_level2_deleted": "Fuel deleted",
    "evidence_document_moved": "Document moved",
    "evidence_document_facility_set": "Facility chosen",
    "evidence_folder_created": "Folder created",
    "evidence_folder_renamed": "Folder renamed",
    "evidence_folder_deleted": "Folder deleted",
    "evidence_document_folder_set": "Document filed",
    # workpaper downloads
    "workpaper_exported": "Workpaper downloaded",
    "workpaper_copy_downloaded": "Saved workpaper downloaded",
    # tasks that name an engagement
    "examination_note_moved": "Moved an examination note to Notes",  # migration 0054, system actor
    "task_created": "Task created",
    "task_completed": "Task completed",
    "task_cancelled": "Task cancelled",
}

# Events no engagement owns: they are never in an engagement's log (sign-in, organisation and user administration).
# Listed so the test that finds every event type in the code can tell "left out on purpose" from "forgotten".
NOT_ENGAGEMENT_EVENTS = frozenset({
    "login_fail", "account_locked", "login_throttled", "login_password_ok", "login_success", "otp_fail", "otp_resend_expired",
    "otp_resent", "logout", "password_reset_requested", "password_reset",
    "org_created", "org_updated", "org_suspended", "org_activated", "org_settings_updated",
    "user_invited", "user_invite_resent", "users_bulk_invited", "invite_accepted", "user_role_changed",
    "user_suspended", "user_reactivated", "user_deleted", "provider_admin_created",
    "assistant_question",  # B-8: spend and audit only (target_type engagement_assistant), kept out of the Activity feed
    "ai_read_restarted", "ai_read_resumed_completed",  # RD-1: ids and counts of a long read, no engagement id
})

_BY_AI = frozenset({"inquiry_list_suggested", "inquiry_draft_request_made", "request_message_drafted",
                    "request_conclusion_drafted"})
_INQUIRY_VERBS = {"inquiry_document_added": "added", "inquiry_document_edited": "edited",
                  "inquiry_document_removed": "removed", "inquiry_document_sent": "sent"}

BOX_ACCEPTED = "methodology_box_accepted"  # PR 2 of 4: one event for every field a whole-box Accept accepted
BOX_UNDONE = "methodology_box_accept_undone"  # and one for its undo (PRO-159)

# --- what a target is --------------------------------------------------------------------------------
# target_type -> the metadata key that holds its id. The same table builds the target of an item and the SQL of
# the ``target_type`` / ``target_id`` filters, so a filter finds exactly the items that report that target.
TARGET_KEYS: dict[str, str] = {
    "document": "document_id",
    "request": "ask_id",
    "methodology_field": "field_id",
    "calc_line": "line_key",
    "folder": "folder_id",
    "category": "key",
    "workpaper": "copy_id",
    "user": "user_id",
}
# Targets whose key is only meaningful for some events (``key`` and ``user_id`` appear elsewhere): LIKE pattern.
_ONLY_FOR = {"category": "request\\_category\\_%", "user": "engagement\\_member\\_%"}
_ONLY_PREFIX = {"category": "request_category", "user": "engagement_member"}
# Things only a comment or a sign-off can be about (their metadata names the type and key).
ABOUT_ONLY_TYPES = ("verification_block", "page", "data_point", "methodology_section", "calc_box", "evidence_line",
                    "summary_document")
TARGET_TYPES = ("engagement", *TARGET_KEYS, *ABOUT_ONLY_TYPES)
_COMMENT = re.compile(r"^(comment|signoff)_")  # events about a thing named by metadata target_type/target_key


class ActivityError(Exception):
    """A refusal with a code for ``{"detail": code}`` and an HTTP status."""

    def __init__(self, code: str, status: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


# --- filters -----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Filters:
    types: tuple[str, ...] | None = None
    user_id: uuid.UUID | None = None
    from_ts: datetime | None = None
    to_ts: datetime | None = None  # exclusive
    target_type: str | None = None
    target_id: str | None = None

    def fingerprint(self) -> dict[str, Any]:
        return {"types": ",".join(self.types) if self.types else None, "user_id": self.user_id,
                "from": self.from_ts, "to": self.to_ts, "target_type": self.target_type,
                "target_id": self.target_id}



def _numbered_request(meta: Mapping[str, Any]) -> str:
    """'request 12', or 'a request' when the number is not recorded (never 'request None')."""

    number = meta.get("request_number")
    return f"request {number}" if number not in (None, "") else "a request"

def _moment(raw: str, *, end: bool) -> datetime:
    """``2025-08-01`` (the whole UTC day) or a full ISO timestamp; ``to`` is inclusive of the day it names."""

    value = raw.strip()
    try:
        if len(value) == 10:
            day = date.fromisoformat(value)
            return datetime.combine(day + timedelta(days=1) if end else day, time.min, tzinfo=UTC)
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(UTC) if stamp.tzinfo else stamp.replace(tzinfo=UTC)
    except (ValueError, OverflowError):  # 9999-12-31 + 1 day, or an offset that leaves the calendar
        raise ActivityError("invalid_date") from None


def parse_filters(*, types: str | None, user_id: str | None, from_: str | None, to: str | None,
                  target_type: str | None, target_id: str | None) -> Filters:
    kinds: tuple[str, ...] | None = None
    if types is not None and types.strip():
        kinds = tuple(dict.fromkeys(t.strip() for t in types.split(",") if t.strip()))
        if len(kinds) > MAX_TYPES or any(len(t) > 64 for t in kinds):
            raise ActivityError("invalid_types")
    who: uuid.UUID | None = None
    if user_id:
        try:
            who = uuid.UUID(user_id)
        except ValueError:
            raise ActivityError("invalid_user_id") from None
    if target_type is not None and target_type not in TARGET_TYPES:
        raise ActivityError("invalid_target_type")
    if target_id is not None and len(target_id) > 300:
        raise ActivityError("invalid_target_id")
    start = _moment(from_, end=False) if from_ else None
    stop = _moment(to, end=True) if to else None
    if start and stop and stop <= start:
        raise ActivityError("invalid_date_range")
    return Filters(kinds, who, start, stop, target_type or None, target_id or None)


def check_limit(limit: int) -> int:
    if limit < 1:
        raise ActivityError("invalid_limit")
    return min(limit, MAX_LIMIT)


# --- one page of rows --------------------------------------------------------------------------------
def _scope(engagement: Mapping[str, Any], filters: Filters) -> str:
    return audit_query._scope(engagement["org_id"], {"engagement": str(engagement["id"]), "kind": "activity",
                                                      **filters.fingerprint()})


def _decode(cursor: str, scope: str) -> tuple[datetime, uuid.UUID]:
    try:
        return audit_query.decode_cursor(cursor, scope)
    except Exception as exc:  # HTTPException(400, "Invalid cursor" / scope mismatch)
        mismatch = "match" in str(getattr(exc, "detail", ""))
        raise ActivityError("cursor_mismatch" if mismatch else "invalid_cursor", 400) from None


def _target_sql(filters: Filters, params: dict[str, Any]) -> str | None:
    """The WHERE clause for the target filters, from the same table ``_target`` reports targets by."""

    kind, wanted = filters.target_type, filters.target_id
    if kind is None:
        if wanted is None:
            return None
        raise ActivityError("invalid_target_type")
    comment = "(a.event_type LIKE 'comment\\_%' OR a.event_type LIKE 'signoff\\_%')"
    if kind == "engagement":  # the events that name nothing smaller than the engagement
        if wanted is not None:
            params["tid"] = wanted
        none = " AND ".join(f"a.metadata ->> '{key}' IS NULL" for key in TARGET_KEYS.values())
        none += f" AND a.event_type NOT IN ('{BOX_ACCEPTED}', '{BOX_UNDONE}')"  # they name their fields: not engagement events
        return f"({none} AND NOT {comment}" + (" AND a.engagement_id::text = :tid)" if wanted is not None else ")")
    params["tt"] = kind
    about = f"({comment} AND a.metadata ->> 'target_type' = :tt"
    if kind not in TARGET_KEYS:
        if wanted is None:
            return f"{about})"
        params["tid"] = wanted
        return f"{about} AND a.metadata ->> 'target_key' = :tid)"
    key = TARGET_KEYS[kind]
    own = f"a.metadata ->> '{key}'"
    if kind == "methodology_field":
        # a whole-box Accept (one event naming every field it accepted in ``field_ids``) is about each of those fields
        if wanted is None:
            return f"({own} IS NOT NULL OR a.event_type IN ('{BOX_ACCEPTED}', '{BOX_UNDONE}') OR {about}))"
        params["tid"] = wanted
        return (f"({own} = :tid OR (a.event_type IN ('{BOX_ACCEPTED}', '{BOX_UNDONE}') AND CAST(a.metadata AS jsonb) -> 'field_ids' "
                f"@> to_jsonb(CAST(:tid AS text))) OR {about} AND a.metadata ->> 'target_key' = :tid))")
    if kind in _ONLY_FOR:
        own = f"(CASE WHEN a.event_type LIKE '{_ONLY_FOR[kind]}' THEN a.metadata ->> '{key}' END)"
    if wanted is None:
        return f"({own} IS NOT NULL OR {about}))"
    params["tid"] = wanted
    return f"({own} = :tid OR {about} AND a.metadata ->> 'target_key' = :tid))"


async def fetch_rows(db: AsyncSession, engagement: Mapping[str, Any], filters: Filters, *, cursor: str | None,
                     after: tuple[datetime, uuid.UUID] | None, limit: int,
                     as_listed: bool = False) -> tuple[list[Mapping[str, Any]], bool]:
    """``limit`` rows after the cursor (or after ``after``), newest first, and whether more follow. ``as_listed``: the
    rows the activity list shows, without those an Undo accept's own row stands for (pages are counted after that)."""

    where = ["a.engagement_id = :eid", "a.engagement_id IS NOT NULL", "a.org_id = :org"]
    params: dict[str, Any] = {"eid": engagement["id"], "org": engagement["org_id"], "limit": limit + 1}
    if filters.types:
        where.append("a.event_type = ANY(:types)")
        params["types"] = list(filters.types)
    if filters.user_id is not None:
        where.append("a.actor_user_id = :uid AND COALESCE(a.metadata ->> 'automatic', 'false') <> 'true'")
        params["uid"] = filters.user_id
    if filters.from_ts is not None:
        where.append("a.created_at >= :from_ts")
        params["from_ts"] = filters.from_ts
    if filters.to_ts is not None:
        where.append("a.created_at < :to_ts")
        params["to_ts"] = filters.to_ts
    if as_listed:
        where.append(_PART_OF_AN_UNDO)
    target = _target_sql(filters, params)
    if target:
        where.append(target)
    position = after
    if cursor:
        position = _decode(cursor, _scope(engagement, filters))
    if position is not None:
        params["c_at"], params["c_id"] = position
        where.append("(a.created_at, a.id) < (:c_at, :c_id)")
    statement = text(f"""
        SELECT a.id, a.event_type, a.created_at, a.actor_user_id, a.actor_role, a.metadata,
               NULLIF(trim(COALESCE(u.full_name, concat_ws(' ', u.first_name, u.last_name))), '') AS actor_name,
               u.email AS actor_email
          FROM audit_logs a LEFT JOIN users u ON u.id = a.actor_user_id
         WHERE {' AND '.join(where)}
         ORDER BY a.created_at DESC, a.id DESC
         LIMIT :limit
    """)
    if filters.types:
        statement = statement.bindparams(bindparam("types", type_=ARRAY(Text())))
    rows = (await db.execute(statement, params)).mappings().all()
    return [dict(r) for r in rows[:limit]], len(rows) > limit


# --- repeated Setup saves shown once (B-7) ------------------------------------------------------------
def _is_person_save(row: Mapping[str, Any]) -> bool:
    return (row["event_type"] == SAVE_GROUP_EVENT and row["actor_user_id"] is not None
            and not _meta(row["metadata"]).get("automatic"))


def _joins(newer: Mapping[str, Any], older: Mapping[str, Any]) -> bool:
    """``older`` (the next row down the newest-first list) belongs to the same run of saves as ``newer``."""

    return (_is_person_save(newer) and _is_person_save(older) and newer["actor_user_id"] == older["actor_user_id"]
            and timedelta(0) <= newer["created_at"] - older["created_at"] <= SAVE_GROUP_GAP)


async def finish_last_group(db: AsyncSession, engagement: Mapping[str, Any], filters: Filters,
                            rows: list[Mapping[str, Any]], more: bool) -> tuple[list[Mapping[str, Any]], bool]:
    """Rows of a page, plus the rows after it that continue its last run of saves, so a run is never split
    between two pages (the next page then starts at a row that is not part of it)."""

    rows = list(rows)
    extra = 0
    while more and rows and _is_person_save(rows[-1]) and extra < _TAIL_MAX:
        batch, more = await fetch_rows(db, engagement, filters, cursor=None,
                                       after=(rows[-1]["created_at"], rows[-1]["id"]), limit=_TAIL_BATCH,
                                       as_listed=True)
        for row in batch:
            if not _joins(rows[-1], row):
                return rows, True  # this row starts the next page
            rows.append(row)
            extra += 1
    return rows, more


def group_saves(rows: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Runs of Setup saves by the same person as one row each (newest-first order kept). The row is the newest save,
    with the union of the fields and changed keys named in ``fields`` / ``changedKeys``, the number of saves
    (``_saves``), the first save's time (``_first_at``) and every event id (``_event_ids``). The CSV is not grouped."""

    out: list[Mapping[str, Any]] = []
    run: list[Mapping[str, Any]] = []

    def close() -> None:
        if len(run) < 2:
            out.extend(run)
        else:
            meta = _meta(run[0]["metadata"])
            union = lambda key: sorted({k for r in run for k in (_meta(r["metadata"]).get(key) or []) if isinstance(k, str)})  # noqa: E731
            merged = {k: v for k, v in meta.items() if k not in ("fields", "changedKeys")}
            merged["fields"] = union("fields")
            if any("changedKeys" in _meta(r["metadata"]) for r in run):
                merged["changedKeys"] = union("changedKeys")
            merged.update({"_saves": len(run), "_first_at": run[-1]["created_at"].isoformat(),
                           "_event_ids": [str(r["id"]) for r in run]})
            out.append({**run[0], "metadata": merged})
        run.clear()

    for row in rows:
        if run and not _joins(run[-1], row):
            close()
        run.append(row)
    close()
    return out


def next_cursor(engagement: Mapping[str, Any], filters: Filters, rows: list[Mapping[str, Any]], more: bool) -> str | None:
    if not (more and rows):
        return None
    return audit_query.encode_cursor(rows[-1]["created_at"], rows[-1]["id"], _scope(engagement, filters))


# --- names -------------------------------------------------------------------------------------------
def _meta(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _text(value: Any, limit: int = 160) -> str | None:
    """A short, single-line string from metadata, or None."""

    if not isinstance(value, str):
        return None
    clean = " ".join(value.split())
    return clean[:limit] or None


def humanize(name: Any) -> str:
    """``total_kwh`` / ``assuranceLevel`` -> "total kwh" / "assurance level" (a key's name, never a value)."""

    raw = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(name or ""))
    return " ".join(re.sub(r"[_\-:.]+", " ", raw).split()).lower()


def sentence_case(value: str) -> str:
    return value[:1].upper() + value[1:]


def short_name(name: str) -> str:
    """"Claire Quinn" -> "Claire Q."; one word stays as it is."""

    parts = name.split()
    return f"{parts[0]} {parts[-1][0].upper()}." if len(parts) > 1 else name


def initials(name: str) -> str:
    parts = [p for p in re.split(r"[\s@._-]+", name) if p]
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


@dataclass
class Context:
    """The names for one page, resolved in batch."""

    engagement_name: str
    documents: dict[str, str]  # document id -> file name; an id that is not here is deleted
    requests: dict[str, str]  # ask id -> its item label; an id that is not here is deleted
    lines: dict[str, str]  # line key -> a reviewer-added line's label
    facilities: dict[str, str]  # slug of a facility id -> its name
    users: dict[str, str] = field(default_factory=dict)  # user id -> name, for the members an event names
    inquiry: dict[str, str] = field(default_factory=dict)  # Inquiry line id -> its document


def _slug(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:60].strip("-") or "none"


async def _user_names(db: AsyncSession, ids: list[str]) -> dict[str, str]:
    """Names of the users an event names (one query); a user the caller cannot see, or who is gone, is missing."""

    valid = []
    for ident in ids:
        try:
            valid.append(uuid.UUID(ident))
        except ValueError:
            continue
    if not valid:
        return {}
    statement = text("""
        SELECT id, COALESCE(NULLIF(trim(COALESCE(full_name, concat_ws(' ', first_name, last_name))), ''), email) AS name
          FROM users WHERE id = ANY(:ids)
    """).bindparams(bindparam("ids", type_=ARRAY(PGUUID())))
    found = (await db.execute(statement, {"ids": valid})).mappings().all()
    return {str(r["id"]): str(r["name"]) for r in found if r["name"]}


def needs_documents(rows: Iterable[Mapping[str, Any]]) -> bool:
    """Whether a page names a document, so the listing that resolves file names is worth reading."""

    for r in rows:
        m = _meta(r["metadata"])
        if m.get("document_id") or m.get("target_type") in ("document", "summary_document") or m.get("kind") == "document":
            return True
    return False


async def build_context(db: AsyncSession, engagement: Mapping[str, Any], rows: Iterable[Mapping[str, Any]],
                        documents: dict[str, str]) -> Context:
    """Names for the whole page: the documents from the one listing given, the requests from one query,
    everything else from the engagement row already read."""

    rows_list = list(rows)
    metas = [_meta(r["metadata"]) for r in rows_list]
    ask_ids = sorted({str(k) for m in metas for k in (
        m.get("ask_id"), m.get("item_key") if m.get("kind") == "ask" else None,
        m.get("target_key") if m.get("target_type") == "request" else None) if k})
    requests: dict[str, str] = {}
    if ask_ids:
        found = await workpaper_item_service.get_items(db, engagement["id"], "ask", ask_ids[:500])
        for item in found:
            payload = item.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            source = payload.get("source")
            source = source if isinstance(source, dict) else {}
            label = _text(source.get("itemLabel")) or _text(payload.get("itemLabel")) or "request"
            requests[str(item["item_key"])] = label
    member_ids = sorted({str(m["user_id"]) for m, r in zip(metas, rows_list, strict=True)
                         if str(r["event_type"]).startswith("engagement_member_") and m.get("user_id")})
    users: dict[str, str] = {}
    if member_ids:
        users = await _user_names(db, member_ids[:500])
    settings = engagement.get("settings") or {}
    lines = {str(line.get("key")): str(line.get("label")) for line in settings.get("evidenceLines") or []
             if isinstance(line, dict) and line.get("key") and line.get("label")}
    facilities = {_slug(f.get("facilityId")): str(f.get("name")) for f in settings.get("facilities") or []
                  if isinstance(f, dict) and f.get("facilityId") and f.get("name")}
    line_ids = sorted({str(k) for m in metas for k in (m.get("line_id"), m.get("inquiry_line_id")) if k})
    asked: dict[str, str] = {}
    if line_ids:  # removed lines are kept, so their names still show
        found_lines = await db.execute(text(
            "SELECT id::text AS id, document FROM inquiry_lines WHERE engagement_id = :e AND id::text = ANY(:ids)"
        ).bindparams(bindparam("ids", type_=ARRAY(Text()))), {"e": engagement["id"], "ids": line_ids})
        asked = {str(r.id): _text(r.document) or "" for r in found_lines}
    return Context(str(engagement.get("name") or "the engagement"), documents, requests, lines, facilities, users, asked)


def _document(ctx: Context, meta: Mapping[str, Any]) -> str:
    ident = meta.get("document_id")
    if ident is None:
        return "a document"
    return ctx.documents.get(str(ident)) or DELETED


def _line_name(ctx: Context, line_id: Any) -> str:
    name = ctx.inquiry.get(str(line_id))
    return f"'{name}'" if name else "(unnamed)"


def _request(ctx: Context, ask_id: Any) -> str:
    if ask_id is None:
        return "a request"
    label = ctx.requests.get(str(ask_id))
    return DELETED if label is None else f"the request for '{label}'"


def _field(meta: Mapping[str, Any], key: str = "field_id") -> str:
    ident = _text(meta.get(key))
    if not ident:
        return "a field"
    found = None
    try:
        found = methodology_rules.catalog_field(ident) or methodology_rules.row_field(ident)
    except Exception:  # an id the catalog does not know
        found = None
    return str(found["label"]) if found and found.get("label") else humanize(ident)


def _line(ctx: Context, key: Any) -> str:
    """A calculation line's name: a reviewer-added line's own label, else its fuel and facility from the key."""

    ident = _text(key, 220)
    if not ident:
        return "a line"
    if ident in ctx.lines:
        return ctx.lines[ident]
    parts = ident.split(":")
    if len(parts) == 4:
        fuel = sentence_case(humanize(parts[2])) or "Line"
        place = ctx.facilities.get(parts[3])
        return f"{fuel} at {place}" if place else fuel
    return sentence_case(humanize(ident))


def _legacy_box_label(key: Any) -> str | None:
    """The old combined Emission factors source box (split into Scope 1 and Scope 2), so its old events still read."""

    return methodology_rules.LEGACY_BOX_LABEL if key == methodology_rules.LEGACY_BOX else None


_PAGES = {"methodology_review": "Methodology review", "verification": "Data point review"}
_ACCEPT_LABELS = {"signoff_signed": "Document accepted", "signoff_cancelled": "Document Accept undone"}


def _is_accept(meta: Mapping[str, Any]) -> bool:
    """A summary document's Accept is stored as a sign-off event of the preparer (PRO-62)."""

    return meta.get("target_type") == "summary_document" and meta.get("role") == "preparer"


def _comment_target(ctx: Context, meta: Mapping[str, Any]) -> str:
    kind, key = str(meta.get("target_type") or ""), meta.get("target_key")
    if kind in ("methodology_field", "methodology_section"):
        if kind == "methodology_field":
            return _field({"field_id": key})
        return methodology_rules.BOX_LABELS.get(str(key)) or _legacy_box_label(key) or sentence_case(humanize(key))
    if kind == "calc_line":
        return _line(ctx, key)
    if kind == "evidence_line":
        return f"the supporting documents of {_line(ctx, key)}"
    if kind in ("document", "summary_document"):
        return ctx.documents.get(str(key)) or DELETED
    if kind == "page" and str(key) in _PAGES:
        return _PAGES[str(key)]
    if kind == "request":
        return _request(ctx, key)
    return {"verification_block": "a verification block", "calc_box": "a box of a calculation line"}.get(
        kind, "the engagement")


_VERBS = {"accept": "accepted", "choose": "chose an option for", "edit": "edited", "reject": "rejected",
          "revert": "reverted", "add_row": "added a row to", "reveal": "revealed", "remove_row": "removed a row from",
          "resolve": "resolved an issue on"}


def _count(n: Any, noun: str) -> str:
    n = n if isinstance(n, int) and not isinstance(n, bool) else 0
    return f"{n} {noun}" + ("" if n == 1 else "s")


# The settings keys of the facility list, which is edited on Methodology review and not in Setup.
_FACILITY_KEYS = frozenset({"facilities", "facilityDraft", "facilityList"})
_THE_FACILITIES = "the facilities in Methodology review"


def _changed_names(meta: Mapping[str, Any]) -> list[str]:
    # The settings keys that changed, then the other fields that changed (``settings`` itself is not a name).
    changed = meta.get("changedKeys")
    fields = meta.get("fields")
    raw = [*(changed if isinstance(changed, list) else []),
           *(f for f in (fields if isinstance(fields, list) else []) if f != "settings" or not changed)]
    return [k for k in dict.fromkeys(raw) if isinstance(k, str)]


def _keys(meta: Mapping[str, Any], *, without: frozenset[str] = frozenset()) -> str:
    names = [humanize(k) for k in _changed_names(meta) if k not in without]
    return ", ".join(names[:8]) + (" and more" if len(names) > 8 else "")


def _picked(meta: Mapping[str, Any]) -> str | None:
    """The emission factor source or GWP set picked for a line, by name. None for another choice, for a line put back on
    Methodology review's, and for an event written before the option was kept with it."""

    option, choice = meta.get("option"), meta.get("id")
    if choice == line_gwp.CHOICE_ID:
        return line_gwp.label_of(option) if option in line_gwp.OPTIONS else None
    if choice == ef_source.CHOICE_ID:
        return ef_source.label_of(option) if option in ef_source.LINE_SOURCE_IDS else None
    return None


def _summary(event: str, a: str, meta: Mapping[str, Any], ctx: Context, *, automatic: bool) -> str:
    """The sentence for one event. ``a`` is the actor as it reads in a sentence. Only whitelisted keys are used."""

    doc = lambda: _document(ctx, meta)  # noqa: E731
    ask = lambda: _request(ctx, meta.get("ask_id"))  # noqa: E731
    name = lambda key: _text(meta.get(key)) or "(unnamed)"  # noqa: E731
    match event:
        case "engagement_created":
            return f"{a} created the engagement {ctx.engagement_name}"
        case "engagement_updated":
            keys = _keys(meta, without=_FACILITY_KEYS)
            facilities = not _FACILITY_KEYS.isdisjoint(_changed_names(meta))
            saves = meta.get("_saves")
            count = f" ({saves} saves)" if isinstance(saves, int) and saves > 1 else ""
            if facilities and not keys:
                return f"{a} changed {_THE_FACILITIES}{count}"
            if facilities:
                return f"{a} changed Setup{count}: {keys}, and {_THE_FACILITIES}"
            if count:
                return f"{a} changed Setup{count}" + (f": {keys}" if keys else "")
            return f"{a} changed Setup: {keys}" if keys else f"{a} updated the engagement"
        case "engagement_archived":
            return f"{a} archived the engagement"
        case "engagement_member_added":
            who = ctx.users.get(str(meta.get("user_id"))) or DELETED
            if meta.get("reason") == "creator":
                return f"{a} was added to the engagement as its creator"
            return f"{a} added {who} to the engagement"
        case "engagement_member_removed":
            return f"{a} removed {ctx.users.get(str(meta.get('user_id'))) or DELETED} from the engagement"
        case "document_uploaded":
            return f"{a} uploaded {doc()}"
        case "document_downloaded":
            return f"{a} downloaded {doc()}"
        case "document_read_requested":
            return f"{a} asked for {doc()} to be read"
        case "document_exact_copy_set_aside":
            original = _document(ctx, {"document_id": meta.get("original_document_id")})
            return f"{a} set aside {doc()} as an exact copy of {original}"
        case "document_type_confirmed":
            return f"{a} confirmed the type of {doc()}"
        case "document_partial_accepted":
            return f"{a} accepted {doc()} as read, though Sustentra's AI read it only in part"
        case "document_record_accepted":
            return f"{a} accepted the record of {doc()}"
        case "document_record_accept_undone":
            return f"{a} undid the Accept of the record of {doc()}"
        case "review_value_accepted" | "review_value_edited" | "review_value_rejected" | \
                "review_value_more_evidence_requested":
            verb = {"review_value_accepted": "accepted", "review_value_edited": "edited",
                    "review_value_rejected": "rejected",
                    "review_value_more_evidence_requested": "asked for more evidence for"}[event]
            field = humanize(meta.get("field_name")) or "a value"
            return f"{a} {verb} {field} on {doc()}"
        case "review_values_counted_in_total":
            return f"{a} counted {_count(meta.get('count'), 'record')} on {doc()} in the document's total"
        case "review_value_added":
            field = humanize(meta.get("field_name")) or "a value"
            page = meta.get("page")
            where = f" (page {page})" if isinstance(page, int) and not isinstance(page, bool) else ""
            return f"{a} added {field} on {doc()}{where}"
        case "review_value_removed":
            field = humanize(meta.get("field_name")) or "a value"
            return f"{a} removed an added value for {field} on {doc()}"
        case "review_values_bulk_accepted":
            return f"{a} accepted {_count(meta.get('count'), 'value')} on {doc()}"
        case "methodology_decision":
            return f"{a} {_VERBS.get(str(meta.get('action')), 'changed')} {_field(meta)} in Methodology"
        case "methodology_box_accepted" | "methodology_box_accept_undone":
            box = methodology_rules.BOX_LABELS.get(str(meta.get("box"))) or _legacy_box_label(meta.get("box")) or sentence_case(humanize(meta.get("box"))) or "a section"
            did = "accepted" if event == "methodology_box_accepted" else "undid the Accept of"
            return f"{a} {did} {_count(meta.get('count'), 'item')} in {box} in Methodology"
        case "methodology_prefill":
            outcome = meta.get("outcome")
            if outcome not in (None, "ok"):
                return f"{AI} could not finish its methodology suggestions"
            made = meta.get("suggested")
            tail = f": {_count(made, 'suggestion')}" if isinstance(made, int) else ""
            return (f"{AI} suggested methodology answers automatically{tail}" if automatic
                    else f"{a} asked {AI} to suggest methodology answers{tail}")
        case "methodology_prefill_reused":
            return f"{AI}'s earlier methodology suggestions were reused" if automatic else \
                f"{a} reused {AI}'s earlier methodology suggestions"
        case "consolidation_mapping_decision":
            return f"{a} mapped a facility to a consolidation entity"
        case "facility_shares_accepted":
            return f"{a} accepted the facility shares"
        case "calc_line_decision":
            verb = _VERBS.get(str(meta.get("action")), "changed")
            line = _line(ctx, meta.get("line_key"))
            picked = _picked(meta) if meta.get("action") == "choose" else None
            return f"{a} {verb} {line}" + (f": {picked}" if picked else "")
        case "company_workbook_located":
            return f"{a} asked {AI} to find the company's values in its workbook"
        case "company_value_decision":
            verb = _VERBS.get(str(meta.get("action")), "changed")
            where = _line(ctx, meta.get("line_key")) if meta.get("line_key") else "the engagement"
            return f"{a} {verb} a company value of {where}"
        case "quality_finding_resolved":
            what = {"not_duplicate": "marked a possible duplicate as not a duplicate",
                    "separate_meters": "marked a possible duplicate as separate meters",
                    "reopen": "reopened a possible duplicate"}.get(str(meta.get("resolution")),
                                                                    "resolved a possible duplicate")
            return f"{a} {what}"
        case "comment_added" | "comment_edited" | "comment_deleted":
            verb = {"comment_added": "added a comment on", "comment_edited": "edited a comment on",
                    "comment_deleted": "deleted a comment on"}[event]
            return f"{a} {verb} {_comment_target(ctx, meta)}"
        case "signoff_signed":
            verb = "accepted" if _is_accept(meta) else "signed off"
            return f"{a} {verb} {_comment_target(ctx, meta)}"
        case "signoff_cancelled":
            if _is_accept(meta):
                return f"{a} undid the accept of {_comment_target(ctx, meta)}"
            return f"{a} cancelled the sign-off of {_comment_target(ctx, meta)}"
        case "request_created":
            return f"{a} created {ask()}"
        case "request_edited":
            return f"{a} edited {ask()}"
        case "request_sent":
            return f"{a} sent {_count(meta.get('count'), 'request')}"
        case "request_message_sent":
            return f"{a} emailed {_numbered_request(meta)} to a client contact"
        case "request_message_failed":
            return f"{a} sent {_numbered_request(meta)}, but the email to a client contact could not be delivered"
        case "request_resolved":
            result = request_conclusion.RESULTS.get(str(meta.get("result")))
            return f"{a} closed {ask()}" + (f": {result.label}" if result else "")
        case "request_reopened":
            return f"{a} reopened {ask()}"
        case "request_withdrawn":
            return f"{a} withdrew {ask()}"
        case "request_moved":
            return f"{a} moved {ask()} to another category"
        case "request_reply_added":
            if meta.get("recorded_by_team"):  # NEEDS OK (31 Dec)
                return f"{a} recorded a client contact's emailed answer on {ask()}"
            return f"{a} replied to {ask()}"
        case "request_reply_deleted":
            return f"{a} deleted a reply on {ask()}"
        case "request_file_downloaded":
            return f"{a} downloaded a file from {ask()}"
        case "client_invited":
            return f"{a} gave a client contact access to the client portal"
        case "client_access_revoked":
            why = {"contact_removed": " (the contact was removed from Setup)",
                   "contact_email_changed": " (the contact's email changed)"}.get(str(meta.get("reason")), "")
            return f"{a} removed a client contact's access to the client portal{why}"
        case "client_reply_added":
            return f"{a} (client) replied to {ask()}"
        case "client_upload":
            if meta.get("inquiry_line_id"):
                return f"{a} (client): Inquiry document {_line_name(ctx, meta.get('inquiry_line_id'))} received"
            return f"{a} (client) uploaded {_count(meta.get('file_count'), 'file')} through the portal"
        case "request_people_changed":
            return f"{a} changed who {ask()} is assigned to or tagged to"
        case "request_follow_up":
            return f"{a} reminded the client on {ask()}"
        case "inquiry_document_added" | "inquiry_document_edited" | "inquiry_document_removed" | "inquiry_document_sent":
            return f"{a} {_INQUIRY_VERBS[event]} the Inquiry document {_line_name(ctx, meta.get('line_id'))}"
        case "inquiry_document_completed":
            return f"{a} marked the Inquiry document {_line_name(ctx, meta.get('line_id'))} complete"
        case "inquiry_document_unmarked":
            return f"{a} unmarked the Inquiry document {_line_name(ctx, meta.get('line_id'))}"
        case "inquiry_draft_request_made":
            return f"{a} made a draft request for a gap: {ask()}"
        case "inquiry_list_suggested":
            return f"{a} suggested the Inquiry list"
        case "request_message_drafted":
            return f"{a} drafted a message for {ask()}"
        case "request_conclusion_drafted":
            return f"{a} drafted the conclusion for {ask()}"
        case "client_done":
            return f"{a} marked their uploads as done"
        case "request_category_created":
            return f"{a} created the request category '{name('label')}'"
        case "request_category_renamed":
            return f"{a} renamed the request category '{name('old_label')}' to '{name('new_label')}'"
        case "request_category_deleted":
            moved = meta.get("moved_requests")
            tail = f" and moved {_count(moved, 'request')}" if isinstance(moved, int) and moved else ""
            return f"{a} deleted the request category '{name('label')}'{tail}"
        case "workpaper_item_saved":
            kind = meta.get("kind")
            if kind == "ask":
                return f"{a} saved {_request(ctx, meta.get('item_key'))}"
            if kind == "document":
                return f"{a} saved changes to {_document(ctx, {'document_id': meta.get('item_key')})}"
            return f"{a} saved {humanize(kind) or 'workpaper'} changes"
        case "document_decision_saved":
            name_ = _document(ctx, {"document_id": meta.get("document_id") or meta.get("item_key")})
            return {"withdraw": f"{a} withdrew {name_}", "restore": f"{a} restored {name_}",
                    "duplicate": f"{a} marked {name_} as a duplicate",
                    "supersede": f"{a} marked {name_} as replacing another document",
                    "superseded": f"{a} marked {name_} as replaced by another document",
                    "unmark": f"{a} removed the duplicate/replacing mark from {name_}",
                    "note": f"{a} changed the note on {name_}",
                    "relationship": f"{a} changed how {name_} relates to other documents"
                    }.get(str(meta.get("decision")), f"{a} saved changes to {name_}")
        case "evidence_line_created":
            return f"{a} added the evidence line '{name('label')}'"
        case "evidence_line_renamed":
            return f"{a} renamed the evidence line '{name('old_label')}' to '{name('new_label')}'"
        case "evidence_line_deleted":
            return f"{a} deleted the evidence line '{name('label')}'"
        case "evidence_level2_renamed":
            return f"{a} renamed the fuel '{name('old_label')}' to '{name('new_label')}'"
        case "evidence_level2_deleted":
            return f"{a} deleted the fuel '{name('label')}'"
        case "evidence_document_moved":
            return f"{a} moved {doc()} from {name('from_label')} to {name('to_label')}"
        case "evidence_document_facility_set":
            return f"{a} set the facility of {doc()} to {name('facility_name')}"
        case "evidence_folder_created":
            return f"{a} created the folder '{name('folder_name')}'"
        case "evidence_folder_renamed":
            return f"{a} renamed the folder '{name('old_label')}' to '{name('new_label')}'"
        case "evidence_folder_deleted":
            return f"{a} deleted the folder '{name('folder_name')}'"
        case "evidence_document_folder_set":
            return f"{a} filed {doc()} under {name('to_label')}"
        case "request_file_saved":
            return f"{a} saved a file from {ask()} to Supporting documents as {doc()}"
        case "request_file_replaced":
            old = _document(ctx, {"document_id": meta.get("replaced_document_id")})
            return f"{a} replaced {old} with {doc()} from {ask()}"
        case "evidence_arrivals_dismissed":
            return f"{a} dismissed the new-arrival notices in Supporting documents"
        case "workpaper_exported":
            return f"{a} downloaded the workpaper"
        case "workpaper_copy_downloaded":
            return f"{a} downloaded a saved copy of the workpaper"
        case "task_created":
            return f"{a} created a task"
        case "task_completed":
            return f"{a} completed a task"
        case "task_cancelled":
            return f"{a} cancelled a task"
    return f"{a} {humanize(event)}"  # an event this version has no sentence for: never an error


def label_for(event: str) -> str:
    return EVENT_LABELS.get(event) or sentence_case(humanize(event))


def _target(event: str, meta: Mapping[str, Any], ctx: Context, engagement_id: str) -> dict[str, Any]:
    if _COMMENT.match(event) and meta.get("target_key") is not None:
        kind, key = str(meta.get("target_type") or "comment"), str(meta["target_key"])
        name = {"document": ctx.documents.get(key) or DELETED, "calc_line": _line(ctx, key),
                "evidence_line": _line(ctx, key),
                "methodology_field": _field({"field_id": key}),
                "summary_document": ctx.documents.get(key) or DELETED, "page": _PAGES.get(key),
                "request": ctx.requests.get(key) or DELETED}.get(kind)
        return {"type": kind, "id": key, **({"name": name} if name else {})}
    for kind, key in TARGET_KEYS.items():
        ident = meta.get(key)
        if ident is None or (kind in _ONLY_PREFIX and not event.startswith(_ONLY_PREFIX[kind])):
            continue
        ident = str(ident)
        names: dict[str, str | None] = {
            "document": ctx.documents.get(ident) or DELETED,
            "request": (ctx.requests.get(ident) or DELETED),
            "methodology_field": _field(meta),
            "calc_line": _line(ctx, ident),
            "folder": _text(meta.get("folder_name") or meta.get("old_label")),
            "category": _text(meta.get("label") or meta.get("old_label")),
            "workpaper": None,
            "user": ctx.users.get(ident) or DELETED,
        }
        name = names[kind]
        return {"type": kind, "id": ident, **({"name": name} if name else {})}
    return {"type": "engagement", "id": engagement_id, "name": ctx.engagement_name}


def _label_of(event: str, meta: Mapping[str, Any]) -> str:
    if event == "client_upload" and meta.get("inquiry_line_id"):
        return "Inquiry: document received"
    return (_ACCEPT_LABELS.get(event) if _is_accept(meta) else None) or label_for(event)


def build_items(rows: Iterable[Mapping[str, Any]], ctx: Context, engagement_id: str) -> list[dict[str, Any]]:
    items = []
    for r in rows:
        meta = _meta(r["metadata"])
        event = str(r["event_type"])
        automatic = r["actor_user_id"] is None or bool(meta.get("automatic"))
        actor: dict[str, Any]
        if automatic:
            by_ai = event.startswith(("methodology_prefill", "line_suggestion")) or event in _BY_AI
            actor = {"name": AI if by_ai else "Sustentra", "initials": "AI" if by_ai else "S",
                     "role": "system", "kind": "system",
                     "user_id": None}
            who = str(actor["name"])
        else:
            name = r["actor_name"] or r["actor_email"] or ("Deleted user" if r["actor_user_id"] else "Unknown")
            masked = r["actor_role"] == "provider_admin" and not r["actor_name"]
            if masked:
                name = "Sustentra support"
            kind = "client" if r["actor_role"] == "client" else "team"
            actor = {"name": name, "initials": initials(name), "role": r["actor_role"] or kind, "kind": kind,
                     "user_id": None if masked or not r["actor_user_id"] else str(r["actor_user_id"])}
            who = short_name(name)
        item = {
            "id": str(r["id"]),
            "at": r["created_at"].isoformat(),
            "actor": actor,
            "event_type": event,
            "label": _label_of(event, meta),
            "target": _target(event, meta, ctx, engagement_id),
            "summary": _summary(event, who, meta, ctx, automatic=automatic),
        }
        if isinstance(meta.get("_saves"), int):  # a run of saves shown as one row (B-7)
            item.update({"count": meta["_saves"], "first_at": meta["_first_at"], "event_ids": meta["_event_ids"]})
        items.append(item)
    return items


# --- csv ---------------------------------------------------------------------------------------------
CSV_COLUMNS = ("time_utc", "actor", "actor_role", "actor_kind", "event", "summary", "target_type", "target_id",
               "target_name", "event_id")
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def _cell(value: Any) -> str:
    """A text cell that a spreadsheet will not run as a formula (a file name can start with "=")."""

    clean = "" if value is None else str(value)
    return "'" + clean if clean.startswith(_FORMULA) else clean


def csv_header() -> str:
    out = io.StringIO()
    csv.writer(out).writerow(CSV_COLUMNS)
    return out.getvalue()


def csv_rows(items: Iterable[Mapping[str, Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    for item in items:
        target = item["target"]
        writer.writerow([_cell(v) for v in (
            item["at"], item["actor"]["name"], item["actor"]["role"], item["actor"]["kind"], item["event_type"],
            item["summary"], target["type"], target["id"], target.get("name"), item["id"])])
    return out.getvalue()
