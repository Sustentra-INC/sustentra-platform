"""PRO-199: the Activity log page's rows (who, action, step, one line of detail), read from ``audit_logs``.

Stored events are add-only and are never changed here: rows that belong to one action are FOLDED while they are read.

* The value events an Accept, an Undo or an Accept all writes (same transaction, person and document) show as its one row.
* A client's reply writes ``request_reply_added`` and ``client_reply_added``: one row.
* Events of one kind written together (one transaction: the fields of a typed record) show as one row with a count, as do
  a request's emails, and a run of Setup saves (B-7, as the drawer does).

A row is listed when it is the newest of its group (``_LISTED``, index lookups on ``ix_audit_logs_engagement``), so pages
are a plain keyset and an event that arrives while someone pages moves nothing. The order is time, then, among events of
one moment, a cancelled signature below every other event (signing again writes "cancelled" and "signed" together), then id.

Detail is built from ids and counts, names resolved as the drawer resolves them, and, for an edit, the old and new value
read from the engagement's own add-only records (review decisions, calculation line decisions, methodology history).
The counts of listed rows are worked out in one pass with window functions (``_LISTED_ROWS``); the page itself reads
``_listed`` row by row. The two say the same thing and change together.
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
from backend.app.services import signoff_service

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
                  "evidence_arrivals_dismissed", log.VALUES_EDITED),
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
def _listed(email_bounds: str) -> str:
    """Whether ``a`` is the event its row is shown as. ``email_bounds``: the date filters, on ``s``: a run of emails is
    shown as its newest email inside them, never hidden behind one that is outside."""

    return f"""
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
       AND (s.created_at, s.id) > (a.created_at, a.id){email_bounds}))
"""


# The same rule as ``_listed`` for every event of the engagement at once. ``inside``: within the date filters.
_LISTED_ROWS = f"""
    SELECT *, bool_or(type IN ({_quoted(_SUMMARIES)})) OVER (PARTITION BY at, actor, rid, doc) AS has_summary,
           bool_or(type = 'client_reply_added') OVER (PARTITION BY at, actor, rid, reply) AS has_client,
           row_number() OVER (PARTITION BY at, actor, rid, type, doc, action, phase ORDER BY id DESC) AS nth,
           min(at) FILTER (WHERE inside) OVER (PARTITION BY actor, rid, type ORDER BY at DESC, id DESC
                                               ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS newer_at
      FROM e"""
_NOT_FOLDED = f"""
    NOT (type IN ({_quoted(_VALUE_EVENTS)}) AND doc IS NOT NULL AND has_summary)
    AND NOT (type = 'request_reply_added' AND reply IS NOT NULL AND has_client)
    AND NOT (type IN ({_quoted(_GROUPED)}) AND nth > 1)
    AND NOT COALESCE(type IN ({_quoted(_EMAILS)}) AND rid IS NOT NULL AND newer_at <= at + interval '10 minutes', false)"""

_AUTOMATIC = "(a.actor_user_id IS NULL OR COALESCE(a.metadata ->> 'automatic', 'false') = 'true')"
# What Sustentra's AI itself did, also when a person asked it to (the row names that person; Who = AI still finds it).
_AI_WORK = ("(a.event_type IN ('methodology_prefill', 'methodology_prefill_reused', 'company_workbook_located') "
            "OR (a.event_type = 'line_suggestion' AND COALESCE(a.metadata ->> 'outcome', '') <> 'dismissed'))")
WHO_CLIENT, WHO_AI = "client", "ai"


def _rank(alias: str) -> str:
    """Among events of one moment, a cancelled signature is below everything else."""

    return f"({alias}.event_type <> 'signoff_cancelled')"


async def last_signoff(db: AsyncSession, engagement: Mapping[str, Any]) -> datetime | None:
    """When the latest signature that still stands was made (``signoff_service.standing``: one later cancelled does not).
    A document's Accept is stored as a sign-off and is not one."""

    rows = await db.execute(text(f"""
        SELECT a.event_type, a.created_at AS at, a.actor_user_id AS user_id, a.metadata ->> 'target_type' AS target_type,
               a.metadata ->> 'target_key' AS target_key, a.metadata ->> 'role' AS role
          FROM audit_logs a WHERE a.engagement_id = :eid AND a.engagement_id IS NOT NULL AND a.org_id = :org
           AND a.event_type IN ('signoff_signed', 'signoff_cancelled')
         ORDER BY a.created_at, {_rank("a")}, a.id"""), {"eid": engagement["id"], "org": engagement["org_id"]})
    targets: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for r in rows.mappings():
        if r["target_type"] == "summary_document" and r["role"] == "preparer":
            continue
        targets.setdefault((r["target_type"], r["target_key"], r["role"]), []).append(
            {**r, "action": "signed" if r["event_type"] == "signoff_signed" else "cancelled", "name": None})
    return max((e["at"] for events in targets.values() for e in signoff_service.standing(events)), default=None)


class Query:
    """The page's filters as WHERE clauses over ``audit_logs a``. ``since``: with ``since_signoff``, the time of the
    latest standing signature (``last_signoff``), None when there is none."""

    def __init__(self, engagement: Mapping[str, Any], *, who: str | None, step: str | None,
                 from_ts: datetime | None, to_ts: datetime | None, since_signoff: bool,
                 since: datetime | None = None) -> None:
        self.engagement = engagement
        self.fingerprint = {"who": who, "step": step, "from": from_ts, "to": to_ts, "since": since_signoff or None}
        self.base = ["a.engagement_id = :eid", "a.engagement_id IS NOT NULL", "a.org_id = :org"]
        self.params: dict[str, Any] = {"eid": engagement["id"], "org": engagement["org_id"]}
        self.filters: list[str] = []
        times: list[str] = []  # the date filters, on ``{t}.created_at``
        if who == WHO_AI:
            self.filters.append(f"({_AUTOMATIC} OR {_AI_WORK})")
        elif who == WHO_CLIENT:
            self.filters.append(f"a.actor_role = 'client' AND NOT {_AUTOMATIC}")
        elif who:
            try:
                self.params["uid"] = uuid.UUID(who)
            except ValueError:
                raise log.ActivityError("invalid_who") from None
            self.filters.append(f"a.actor_user_id = :uid AND a.actor_role IS DISTINCT FROM 'client' AND NOT {_AUTOMATIC}")
        if step:
            if step not in STEPS:
                raise log.ActivityError("invalid_step")
            self.params["step"] = step
            self.filters.append(f"{_STEP_SQL} = :step")
        if from_ts is not None:
            times.append("{t}.created_at >= :from_ts")
            self.params["from_ts"] = from_ts
        if to_ts is not None:
            times.append("{t}.created_at < :to_ts")
            self.params["to_ts"] = to_ts
        if since_signoff:
            if since is None:
                times.append("false")
            else:
                times.append("{t}.created_at > :since_ts")
                self.params["since_ts"] = since
        self.filters += [t.format(t="a") for t in times]
        self.inside = " AND ".join(t.format(t="a") for t in times) or "true"
        self.email_bounds = "".join(f" AND {t.format(t='s')}" for t in times)
        self.where = [*self.base, *self.filters]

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
        where.append(_listed(query.email_bounds))
    if after is not None:
        params["c_at"], params["c_id"] = after
        where.append("a.created_at <= :c_at")  # the index; the order among one moment's events is the next line
        where.append(f"(a.created_at, {_rank('a')}, a.id) < "
                     f"(:c_at, (SELECT {_rank('c')} FROM audit_logs c WHERE c.id = :c_id), :c_id)")
    columns = _COLUMNS if listed else f"""{_COLUMNS},
       CASE WHEN a.event_type IN ({_quoted(_VALUE_EVENTS)}) THEN (
            SELECT s.event_type FROM audit_logs s WHERE {_SAME_ACTION} AND s.created_at = a.created_at
               AND s.event_type IN ({_quoted(_SUMMARIES)}) AND s.metadata ->> 'document_id' = a.metadata ->> 'document_id'
             LIMIT 1) END AS part_of,
       CASE a.event_type
            WHEN 'request_reply_added' THEN EXISTS (
                 SELECT 1 FROM audit_logs s WHERE {_SAME_ACTION} AND s.created_at = a.created_at
                    AND s.event_type = 'client_reply_added' AND s.metadata ->> 'reply_id' = a.metadata ->> 'reply_id')
            WHEN 'review_values_bulk_accepted' THEN EXISTS (
                 SELECT 1 FROM audit_logs s WHERE {_SAME_ACTION} AND s.created_at = a.created_at
                    AND s.event_type IN ('review_value_accepted', 'review_value_edited', 'review_value_added')
                    AND s.metadata ->> 'document_id' = a.metadata ->> 'document_id')
            END AS said_elsewhere"""
    rows = (await db.execute(text(
        f"SELECT {columns} {_FROM} WHERE {' AND '.join(where)} "
        f"ORDER BY a.created_at DESC, {_rank('a')} DESC, a.id DESC LIMIT :limit"),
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
                         "AND a.org_id = :org AND a.created_at <= :hi "
                         f"AND a.event_type IN ({_quoted(_EMAILS)}) AND a.request_id = ANY(:rids) "
                         "ORDER BY a.created_at DESC, a.id DESC").bindparams(
            bindparam("rids", type_=ARRAY(Text())))
        sent = [{**r, "metadata": log._meta(r["metadata"])} for r in (await db.execute(statement, {
            **query.params, "hi": max(r["created_at"] for r in emails), "rids": sorted({r["request_id"] for r in emails})})).mappings()]

    def same_action(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
        return a["actor_user_id"] == b["actor_user_id"] and a["request_id"] == b["request_id"]

    for row in folding:
        meta, event = row["metadata"], row["event_type"]
        if event in _EMAILS:
            if row["request_id"]:
                chain = [row]  # as listed: each email at most 10 minutes before the one after it
                for e in sent:  # newest first
                    if e["id"] != row["id"] and e["event_type"] == event and same_action(e, row) \
                            and e["created_at"] <= chain[-1]["created_at"] and _within(query, e["created_at"]):
                        if chain[-1]["created_at"] - e["created_at"] > timedelta(minutes=10):
                            break
                        chain.append(e)
                row["members"] = chain
            continue
        others = [e for e in same_time.get(row["created_at"], []) if e["id"] != row["id"] and same_action(e, row)
                  and e["metadata"].get("document_id") == meta.get("document_id")]
        if event in _SUMMARIES:
            others = [e for e in others if e["event_type"] in _VALUE_EVENTS]
        else:
            others = [e for e in others if e["event_type"] == event
                      and all(e["metadata"].get(k) == meta.get(k) for k in ("action", "phase"))]
        row["members"] = [row, *others]


def _within(query: Query, at: datetime) -> bool:
    p = query.params
    if query.fingerprint["since"] and ("since_ts" not in p or at <= p["since_ts"]):
        return False
    return not ("from_ts" in p and at < p["from_ts"]) and not ("to_ts" in p and at >= p["to_ts"])


# --- counts over the whole log ---------------------------------------------------------------------------
async def count_rows(db: AsyncSession, query: Query) -> tuple[int, int]:
    """(rows the list holds with these filters, rows it holds with none): listed events, a run of Setup saves once."""

    hit = " AND ".join(query.filters) or "true"
    runs = """count(*) FILTER (WHERE NOT COALESCE(save AND newer_save AND actor = newer_actor AND step = newer_step
                                              AND newer - at <= :gap, false))"""
    window = """SELECT save, actor, step, at, lag(save) OVER w AS newer_save, lag(actor) OVER w AS newer_actor,
                        lag(step) OVER w AS newer_step, lag(at) OVER w AS newer
                   FROM listed {only} WINDOW w AS (ORDER BY at DESC, rank DESC, id DESC)"""
    statement = text(f"""
        WITH e AS (
          SELECT a.id, a.created_at AS at, a.actor_user_id AS actor, a.request_id AS rid, a.event_type AS type,
                 a.metadata ->> 'document_id' AS doc, a.metadata ->> 'reply_id' AS reply,
                 a.metadata ->> 'action' AS action, a.metadata ->> 'phase' AS phase, {_STEP_SQL} AS step,
                 (a.event_type = 'engagement_updated' AND NOT {_AUTOMATIC}) AS save, {_rank('a')} AS rank,
                 COALESCE({hit}, false) AS hit, COALESCE({query.inside}, false) AS inside
            FROM audit_logs a WHERE {' AND '.join(query.base)}),
        listed AS MATERIALIZED (SELECT id, at, actor, step, save, rank, hit FROM ({_LISTED_ROWS}) f WHERE {_NOT_FOLDED})
        SELECT (SELECT {runs} FROM ({window.format(only="WHERE hit")}) r) AS shown,
               (SELECT {runs} FROM ({window.format(only="")}) r) AS total""")
    row = (await db.execute(statement, {**query.params, "gap": log.SAVE_GROUP_GAP})).mappings().one()
    return row["shown"], row["total"]


_LINE_SQL = """
SELECT line_key FROM (
  SELECT DISTINCT ON (key) accepted, line_key FROM (
    SELECT concat_ws('|', a.event_type, a.metadata ->> 'line_key', a.metadata ->> 'target', a.metadata ->> 'id',
                     a.metadata ->> 'side') AS key,
           a.metadata ->> 'status' = 'accepted' AS accepted, a.metadata ->> 'line_key' AS line_key, a.created_at, a.id
      FROM audit_logs a WHERE a.engagement_id = :eid AND a.engagement_id IS NOT NULL AND a.org_id = :org
       AND a.event_type IN ('calc_line_decision', 'company_value_decision')) moves
   ORDER BY key, created_at DESC, id DESC) standing
 WHERE accepted
"""


async def accepted_line_values(db: AsyncSession, engagement: Mapping[str, Any]) -> list[str | None]:
    """Calculation line and company values whose latest decision is an Accept, each as its line key (None: a
    company-wide value). An edit here is final, so none of them is "after an edit"."""

    row = await db.execute(text(_LINE_SQL), {"eid": engagement["id"], "org": engagement["org_id"]})
    return list(row.scalars())


async def actor_ids(db: AsyncSession, engagement: Mapping[str, Any]) -> list[str]:
    """The team members who have a row, those since removed included (for the Who filter)."""

    rows = await db.execute(text(
        f"SELECT DISTINCT a.actor_user_id FROM audit_logs a WHERE a.engagement_id = :eid AND a.engagement_id IS NOT NULL "
        f"AND a.org_id = :org AND a.actor_role IS DISTINCT FROM 'client' AND NOT {_AUTOMATIC}"),
        {"eid": engagement["id"], "org": engagement["org_id"]})
    return [str(r[0]) for r in rows]
