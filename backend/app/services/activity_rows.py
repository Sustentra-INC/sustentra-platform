"""PRO-199: the Activity log page's rows (who, action, step, one line of detail), read from ``audit_logs``.

Stored events are add-only and are never changed here: rows that belong to one action are FOLDED while they are read.

* The value events an Accept, an Undo or an Accept all writes (same transaction, person and document) show as its one row.
* A client's reply writes ``request_reply_added`` and ``client_reply_added``: one row.
* Events of one kind written together (one transaction: the fields of a typed record) show as one row with a count, as do
  a request's emails, and a run of Setup saves (B-7, as the drawer does).

A row is listed when it is the newest of its group (``_LISTED``, index lookups on ``ix_audit_logs_engagement``), so pages
are a plain keyset on ``(created_at, id)`` and an event that arrives while someone pages moves nothing.

Detail is built from ids and counts, names resolved as the drawer resolves them, and, for an edit, the old and new value
read from the engagement's own add-only records (review decisions, calculation line decisions, methodology history).
No value is written to the audit log.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services import activity_log as log

# --- steps (the Step filter and column) -------------------------------------------------------------------
STEPS: dict[str, str] = {
    "setup": "Setup",
    "documents": "Supporting documents",
    "methodology": "Methodology review",
    "verification": "Verification",
    "findings": "Findings",
    "requests": "Requests",
}
_BY_STEP: dict[str, tuple[str, ...]] = {
    # a task says nothing about a page: it is filed under Setup, where the engagement's team is
    "setup": ("engagement_created", "engagement_updated", "engagement_archived", "engagement_member_added",
              "engagement_member_removed", "client_invited", "client_access_revoked", "task_created",
              "task_completed", "task_cancelled"),
    "documents": ("document_uploaded", "document_downloaded", "document_read_requested", "document_type_confirmed",
                  "document_exact_copy_set_aside", "document_partial_accepted", "document_record_accepted",
                  "document_record_accept_undone", "review_value_accepted", "review_value_edited",
                  "review_value_rejected", "review_values_counted_in_total", "review_value_added",
                  "review_value_removed", "review_value_more_evidence_requested", "review_values_bulk_accepted",
                  "line_suggestion", "document_decision_saved", "evidence_line_created", "evidence_line_renamed",
                  "evidence_line_deleted", "evidence_level2_renamed", "evidence_level2_deleted",
                  "evidence_document_moved", "evidence_document_facility_set", "evidence_folder_created",
                  "evidence_folder_renamed", "evidence_folder_deleted", "evidence_document_folder_set",
                  "evidence_arrivals_dismissed"),
    "methodology": ("methodology_decision", "methodology_box_accepted", "methodology_box_accept_undone",
                    "methodology_prefill", "methodology_prefill_reused", "consolidation_mapping_decision",
                    "facility_shares_accepted"),
    "verification": ("calc_line_decision", "company_workbook_located", "company_value_decision",
                     "quality_finding_resolved", "examination_note_moved"),
    "findings": ("workpaper_exported", "workpaper_copy_downloaded"),
    "requests": ("request_created", "request_edited", "request_sent", "request_message_sent",
                 "request_message_failed", "request_resolved", "request_reopened", "request_withdrawn",
                 "request_moved", "request_reply_added", "request_reply_deleted", "request_file_downloaded",
                 "client_reply_added", "client_upload", "request_people_changed", "request_follow_up",
                 "client_done", "request_category_created", "request_category_renamed", "request_category_deleted",
                 "request_file_saved", "request_file_replaced"),
}
# These take their step from what they are about (``_STEP_SQL``); the value here is the one when that is not recorded.
_BY_SUBJECT: dict[str, str] = {"comment_added": "setup", "comment_edited": "setup", "comment_deleted": "setup",
                               "signoff_signed": "verification", "signoff_cancelled": "verification",
                               "workpaper_item_saved": "findings"}
STEP_OF: dict[str, str] = {**{e: step for step, events in _BY_STEP.items() for e in events}, **_BY_SUBJECT}
_ABOUT_STEP = {"methodology_field": "methodology", "methodology_section": "methodology", "calc_line": "verification",
               "calc_box": "verification", "verification_block": "verification", "data_point": "verification",
               "document": "documents", "summary_document": "documents", "evidence_line": "documents",
               "request": "requests"}
_PAGE_STEP = {"methodology_review": "methodology", "verification": "verification"}
_ITEM_STEP = {"ask": "requests", "document": "documents", "methodology": "methodology", "calc_line": "verification",
              "consolidation_map": "methodology", "quality_resolution": "verification", "examination": "verification",
              "finding": "findings"}


def _cases(subject: str, table: Mapping[str, str], otherwise: str) -> str:
    whens = " ".join(f"WHEN '{key}' THEN '{step}'" for key, step in table.items())
    return f"CASE {subject} {whens} ELSE '{otherwise}' END"


_FACILITIES = '\'["facilities", "facilityDraft", "facilityList"]\'::jsonb'
_STEP_SQL = f"""(CASE
  WHEN a.event_type LIKE 'comment\\_%' OR a.event_type LIKE 'signoff\\_%' THEN
    CASE WHEN a.metadata ->> 'target_type' = 'page' THEN {_cases("a.metadata ->> 'target_key'", _PAGE_STEP, "verification")}
    ELSE {_cases("a.metadata ->> 'target_type'", _ABOUT_STEP, "setup")} END
  WHEN a.event_type = 'workpaper_item_saved' THEN {_cases("a.metadata ->> 'kind'", _ITEM_STEP, "findings")}
  WHEN a.event_type = 'engagement_updated' AND jsonb_typeof(a.metadata -> 'changedKeys') = 'array'
       AND a.metadata -> 'changedKeys' <> '[]'::jsonb AND a.metadata -> 'changedKeys' <@ {_FACILITIES}
       AND COALESCE(a.metadata -> 'fields', '[]'::jsonb) <@ ({_FACILITIES} || '["settings"]'::jsonb) THEN 'methodology'
  ELSE {_cases("a.event_type", STEP_OF, "setup")} END)"""

# --- which rows are listed -------------------------------------------------------------------------------
_VALUE_EVENTS = ("review_value_accepted", "review_value_edited", "review_value_rejected", "review_value_removed",
                 "review_value_added", "review_value_more_evidence_requested", "review_values_counted_in_total")
_SUMMARIES = ("document_record_accepted", "document_record_accept_undone", "review_values_bulk_accepted")
_EMAILS = ("request_message_sent", "request_message_failed")


def _quoted(values: Iterable[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


# ``s`` is another event of the same engagement written by the same action as ``a``.
_SAME_ACTION = ("s.engagement_id = a.engagement_id AND s.engagement_id IS NOT NULL AND s.org_id = a.org_id "
                "AND s.actor_user_id IS NOT DISTINCT FROM a.actor_user_id "
                "AND s.request_id IS NOT DISTINCT FROM a.request_id")
# Events of one kind that read as one row.
_SAME_KIND = ("s.event_type = a.event_type "
              "AND (s.metadata ->> 'document_id') IS NOT DISTINCT FROM (a.metadata ->> 'document_id') "
              "AND (s.metadata ->> 'action') IS NOT DISTINCT FROM (a.metadata ->> 'action') "
              "AND (s.metadata ->> 'phase') IS NOT DISTINCT FROM (a.metadata ->> 'phase')")
_GROUPED = ("review_value_accepted", "review_value_edited", "review_value_rejected", "review_value_removed",
            "review_value_added", "review_value_more_evidence_requested", "document_uploaded")
_LISTED = f"""
NOT (a.event_type IN ({_quoted(_VALUE_EVENTS)}) AND EXISTS (
    SELECT 1 FROM audit_logs s WHERE {_SAME_ACTION} AND s.created_at = a.created_at
       AND s.event_type IN ({_quoted(_SUMMARIES)}) AND s.metadata ->> 'document_id' = a.metadata ->> 'document_id'))
AND NOT (a.event_type = 'request_reply_added' AND EXISTS (
    SELECT 1 FROM audit_logs s WHERE {_SAME_ACTION} AND s.created_at = a.created_at
       AND s.event_type = 'client_reply_added' AND s.metadata ->> 'reply_id' = a.metadata ->> 'reply_id'))
AND NOT (a.event_type IN ({_quoted(_GROUPED)}) AND EXISTS (
    SELECT 1 FROM audit_logs s WHERE {_SAME_ACTION} AND s.created_at = a.created_at AND {_SAME_KIND} AND s.id > a.id))
AND NOT (a.event_type IN ({_quoted(_EMAILS)}) AND a.request_id IS NOT NULL AND EXISTS (
    SELECT 1 FROM audit_logs s WHERE {_SAME_ACTION} AND s.event_type = a.event_type
       AND s.created_at >= a.created_at AND s.created_at <= a.created_at + interval '10 minutes'
       AND (s.created_at, s.id) > (a.created_at, a.id)))
"""

_AUTOMATIC = "(a.actor_user_id IS NULL OR COALESCE(a.metadata ->> 'automatic', 'false') = 'true')"
WHO_CLIENT, WHO_AI = "client", "ai"


class Query:
    """The page's filters as one WHERE clause over ``audit_logs a``."""

    def __init__(self, engagement: Mapping[str, Any], *, who: str | None, step: str | None,
                 from_ts: datetime | None, to_ts: datetime | None, since_signoff: bool) -> None:
        self.engagement = engagement
        self.fingerprint = {"who": who, "step": step, "from": from_ts, "to": to_ts, "since": since_signoff or None}
        self.where = ["a.engagement_id = :eid", "a.engagement_id IS NOT NULL", "a.org_id = :org"]
        self.params: dict[str, Any] = {"eid": engagement["id"], "org": engagement["org_id"]}
        if who == WHO_AI:
            self.where.append(_AUTOMATIC)
        elif who == WHO_CLIENT:
            self.where.append(f"a.actor_role = 'client' AND NOT {_AUTOMATIC}")
        elif who:
            try:
                self.params["uid"] = uuid.UUID(who)
            except ValueError:
                raise log.ActivityError("invalid_who") from None
            self.where.append(f"a.actor_user_id = :uid AND a.actor_role IS DISTINCT FROM 'client' AND NOT {_AUTOMATIC}")
        if step:
            if step not in STEPS:
                raise log.ActivityError("invalid_step")
            self.params["step"] = step
            self.where.append(f"{_STEP_SQL} = :step")
        if from_ts is not None:
            self.where.append("a.created_at >= :from_ts")
            self.params["from_ts"] = from_ts
        if to_ts is not None:
            self.where.append("a.created_at < :to_ts")
            self.params["to_ts"] = to_ts
        if since_signoff:  # after the latest sign-off; a document's Accept is stored as one and is not one
            self.where.append("""a.created_at > (
                SELECT s.created_at FROM audit_logs s
                 WHERE s.engagement_id = :eid AND s.engagement_id IS NOT NULL AND s.org_id = :org
                   AND s.event_type = 'signoff_signed'
                   AND NOT (s.metadata ->> 'target_type' = 'summary_document' AND s.metadata ->> 'role' = 'preparer')
                 ORDER BY s.created_at DESC LIMIT 1)""")

    def scope(self) -> str:
        return log.audit_query._scope(self.engagement["org_id"],
                                      {"engagement": str(self.engagement["id"]), "kind": "activity-log",
                                       **self.fingerprint})


_COLUMNS = f"""a.id, a.event_type, a.created_at, a.actor_user_id, a.actor_role, a.request_id, a.metadata,
       {_STEP_SQL} AS step,
       NULLIF(trim(COALESCE(u.full_name, concat_ws(' ', u.first_name, u.last_name))), '') AS actor_name,
       u.email AS actor_email"""
_FROM = "FROM audit_logs a LEFT JOIN users u ON u.id = a.actor_user_id"


async def fetch(db: AsyncSession, query: Query, *, after: tuple[datetime, uuid.UUID] | None, limit: int,
                listed: bool = True) -> tuple[list[dict[str, Any]], bool]:
    """``limit`` rows older than ``after``, newest first, and whether more follow. ``listed``: the page's rows; else
    every stored event (the export)."""

    where, params = list(query.where), {**query.params, "limit": limit + 1}
    if listed:
        where.append(_LISTED)
    if after is not None:
        params["c_at"], params["c_id"] = after
        where.append("(a.created_at, a.id) < (:c_at, :c_id)")
    columns = _COLUMNS if listed else f"""{_COLUMNS},
       CASE WHEN a.event_type = 'review_value_removed' THEN (
            SELECT s.event_type FROM audit_logs s WHERE {_SAME_ACTION} AND s.created_at = a.created_at
               AND s.event_type IN ({_quoted(_SUMMARIES)}) AND s.metadata ->> 'document_id' = a.metadata ->> 'document_id'
             LIMIT 1) END AS part_of"""
    rows = (await db.execute(text(
        f"SELECT {columns} {_FROM} WHERE {' AND '.join(where)} ORDER BY a.created_at DESC, a.id DESC LIMIT :limit"),
        params)).mappings().all()
    return [{**r, "metadata": log._meta(r["metadata"])} for r in rows[:limit]], len(rows) > limit


def _joins(newer: Mapping[str, Any], older: Mapping[str, Any]) -> bool:
    return log._joins(newer, older) and newer["step"] == older["step"]


async def page(db: AsyncSession, query: Query, *, cursor: str | None,
               limit: int) -> tuple[list[dict[str, Any]], str | None]:
    """One page of rows, each with ``members``: the events it stands for (itself first)."""

    after = log._decode(cursor, query.scope()) if cursor else None
    rows, more = await fetch(db, query, after=after, limit=limit)
    read, split = 0, False
    while not split and more and rows and log._is_person_save(rows[-1]) and read < log._TAIL_MAX:  # never split a run
        batch, more = await fetch(db, query, after=(rows[-1]["created_at"], rows[-1]["id"]), limit=log._TAIL_BATCH)
        for row in batch:
            if not _joins(rows[-1], row):
                more = split = True  # this row starts the next page
                break
            rows.append(row)
            read += 1
    next_cursor = (log.audit_query.encode_cursor(rows[-1]["created_at"], rows[-1]["id"], query.scope())
                   if more and rows else None)
    grouped: list[dict[str, Any]] = []
    for row in rows:
        if grouped and _joins(grouped[-1]["members"][-1], row):
            grouped[-1]["members"].append(row)
        else:
            grouped.append({**row, "members": [row]})
    await _add_members(db, query, grouped)
    return grouped, next_cursor


async def _add_members(db: AsyncSession, query: Query, rows: list[dict[str, Any]]) -> None:
    """The folded events of the page's rows, in one query by their times."""

    folding = [r for r in rows if r["event_type"] in (*_GROUPED, *_SUMMARIES, *_EMAILS)]
    if not folding:
        return
    times = sorted({r["created_at"] for r in folding})
    statement = text(f"SELECT {_COLUMNS} {_FROM} WHERE a.engagement_id = :eid AND a.engagement_id IS NOT NULL "
                     "AND a.org_id = :org AND a.created_at = ANY(:times) ORDER BY a.id")
    same_time: dict[datetime, list[dict[str, Any]]] = {}
    for r in (await db.execute(statement, {**query.params, "times": times})).mappings():
        same_time.setdefault(r["created_at"], []).append({**r, "metadata": log._meta(r["metadata"])})
    emails = [r for r in folding if r["event_type"] in _EMAILS and r["request_id"]]
    sent: list[dict[str, Any]] = []
    if emails:
        statement = text(f"SELECT {_COLUMNS} {_FROM} WHERE a.engagement_id = :eid AND a.engagement_id IS NOT NULL "
                         "AND a.org_id = :org AND a.created_at >= :lo AND a.created_at <= :hi "
                         f"AND a.event_type IN ({_quoted(_EMAILS)}) AND a.request_id = ANY(:rids)").bindparams(
            bindparam("rids", type_=ARRAY(Text())))
        sent = [{**r, "metadata": log._meta(r["metadata"])} for r in (await db.execute(statement, {
            **query.params, "lo": min(r["created_at"] for r in emails) - timedelta(minutes=10),
            "hi": max(r["created_at"] for r in emails), "rids": sorted({r["request_id"] for r in emails})})).mappings()]

    def same_action(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
        return a["actor_user_id"] == b["actor_user_id"] and a["request_id"] == b["request_id"]

    for row in folding:
        meta, event = row["metadata"], row["event_type"]
        if event in _EMAILS:
            if row["request_id"]:
                row["members"] = [row, *(e for e in sent if e["id"] != row["id"] and e["event_type"] == event
                                         and same_action(e, row) and e["created_at"] <= row["created_at"])]
            continue
        others = [e for e in same_time.get(row["created_at"], []) if e["id"] != row["id"] and same_action(e, row)
                  and e["metadata"].get("document_id") == meta.get("document_id")]
        if event in _SUMMARIES:
            others = [e for e in others if e["event_type"] in _VALUE_EVENTS]
        else:
            others = [e for e in others if e["event_type"] == event
                      and all(e["metadata"].get(k) == meta.get(k) for k in ("action", "phase"))]
        row["members"] = [row, *others]


# --- counts over the whole log ---------------------------------------------------------------------------
async def count_rows(db: AsyncSession, query: Query) -> int:
    """How many rows the list holds with these filters: listed events, a run of Setup saves once."""

    statement = text(f"""
        SELECT count(*) FROM (
          SELECT save, lag(save) OVER w AS newer_save, actor, lag(actor) OVER w AS newer_actor,
                 step, lag(step) OVER w AS newer_step, at, lag(at) OVER w AS newer_at
            FROM (SELECT a.id, a.created_at AS at, a.actor_user_id AS actor, {_STEP_SQL} AS step,
                         (a.event_type = 'engagement_updated' AND NOT {_AUTOMATIC}) AS save
                    FROM audit_logs a WHERE {' AND '.join([*query.where, _LISTED])}) listed
          WINDOW w AS (ORDER BY at DESC, id DESC)) r
         WHERE NOT COALESCE(save AND newer_save AND actor = newer_actor AND step = newer_step
                            AND newer_at - at <= :gap, false)""")
    return (await db.execute(statement, {**query.params, "gap": log.SAVE_GROUP_GAP})).scalar_one()


_SUMMARY_SQL = """
WITH e AS (
  SELECT a.id, a.created_at, a.event_type AS type, a.metadata AS m FROM audit_logs a
   WHERE a.engagement_id = :eid AND a.engagement_id IS NOT NULL AND a.org_id = :org AND a.event_type = ANY(:types)),
removal AS (SELECT m ->> 'review_decision_id' AS own, m ->> 'removed_review_decision_id' AS gone
              FROM e WHERE type = 'review_value_removed'),
gone AS (SELECT r.gone AS id FROM removal r WHERE r.gone IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM removal o WHERE o.gone = r.own)),
moves AS (
  -- a value: one decision on one reading of one document; a take-back removes that decision
  SELECT 'v' || COALESCE(m ->> 'document_id', '') || '|' || COALESCE(m ->> 'candidate_id', e.id::text) AS key, created_at, e.id,
         type IN ('review_value_accepted', 'review_value_edited')
           OR (type = 'review_value_added' AND m ->> 'phase' = '1') AS accepted,
         type = 'review_value_edited' OR (type = 'review_value_added' AND m ->> 'phase' = '1') AS edit
    FROM e LEFT JOIN gone g ON g.id = e.m ->> 'review_decision_id'
   WHERE type IN ('review_value_accepted', 'review_value_edited', 'review_value_added', 'review_value_rejected',
                  'review_value_more_evidence_requested') AND g.id IS NULL
  UNION ALL
  SELECT 'm' || (m ->> 'field_id'), created_at, id, m ->> 'status' = 'accepted', m ->> 'action' = 'edit'
    FROM e WHERE type = 'methodology_decision' AND m ->> 'status' IS NOT NULL
  UNION ALL
  SELECT 'm' || f.field, created_at, id, type = 'methodology_box_accepted', false
    FROM e CROSS JOIN LATERAL jsonb_array_elements_text(
           CASE WHEN jsonb_typeof(m -> 'field_ids') = 'array' THEN m -> 'field_ids' ELSE '[]'::jsonb END) AS f(field)
   WHERE type IN ('methodology_box_accepted', 'methodology_box_accept_undone')
  UNION ALL
  SELECT 'shares', created_at, id, type <> 'methodology_box_accept_undone', false
    FROM e WHERE type = 'facility_shares_accepted'
      OR (type IN ('methodology_box_accepted', 'methodology_box_accept_undone')
          AND jsonb_typeof(m -> 'count') = 'number' AND jsonb_typeof(m -> 'field_ids') = 'array'
          AND (m ->> 'count')::int > jsonb_array_length(m -> 'field_ids'))
  UNION ALL
  SELECT 'c' || concat_ws('|', m ->> 'line_key', m ->> 'target', m ->> 'id', m ->> 'side'), created_at, id,
         m ->> 'status' = 'accepted', m ->> 'action' = 'edit'
    FROM e WHERE type IN ('calc_line_decision', 'company_value_decision')),
standing AS (
  SELECT DISTINCT ON (key) accepted, bool_or(edit) OVER (PARTITION BY key) AS edited
    FROM moves ORDER BY key, created_at DESC, id DESC)
SELECT count(*) FILTER (WHERE accepted) AS accepted, count(*) FILTER (WHERE accepted AND edited) AS after_edit
  FROM standing
"""
_SUMMARY_TYPES = [*_VALUE_EVENTS[:-1], "methodology_decision", "methodology_box_accepted",
                  "methodology_box_accept_undone", "facility_shares_accepted", "calc_line_decision",
                  "company_value_decision"]


async def summary(db: AsyncSession, engagement: Mapping[str, Any]) -> dict[str, int]:
    """Values and answers a person accepted, each once, as they stand after every later Undo, take-back or new
    decision; and how many of those a person edited first."""

    statement = text(_SUMMARY_SQL).bindparams(bindparam("types", type_=ARRAY(Text())))
    row = (await db.execute(statement, {"eid": engagement["id"], "org": engagement["org_id"],
                                        "types": _SUMMARY_TYPES})).mappings().one()
    return {"accepted": row["accepted"], "after_edit": row["after_edit"]}


async def actor_ids(db: AsyncSession, engagement: Mapping[str, Any]) -> list[str]:
    """The team members who have a row, those since removed included (for the Who filter)."""

    rows = await db.execute(text(
        f"SELECT DISTINCT a.actor_user_id FROM audit_logs a WHERE a.engagement_id = :eid AND a.engagement_id IS NOT NULL "
        f"AND a.org_id = :org AND a.actor_role IS DISTINCT FROM 'client' AND NOT {_AUTOMATIC}"),
        {"eid": engagement["id"], "org": engagement["org_id"]})
    return [str(r[0]) for r in rows]
