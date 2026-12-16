"""Actions on a whole Methodology box (PR 2 of 4): Accept the box, and the box's history.

A box is a view of fields (``methodology_review.BOXES``); nothing is stored on it. These are pure functions over the
stored records (the API locks, saves and audits), plus one read of the audit log for the box's own events.

Accept a whole box (PRO-37). ``plan_accept`` takes every field of the box through the same
``methodology_review.accept`` a single Accept uses, so the stored decision, the value history and the calculation
are exactly what accepting each field one by one would give. A field that cannot be accepted is never an error for
the others: it is listed in ``skipped`` with a code and a sentence. The codes:

    not_shown         the field (or the whole box, a scope box Scopes covered leaves out) is not on the page
    already_decided   accepted, edited or rejected already (Revert it first to decide again)
    nothing_to_accept nothing was suggested and no value is set
    cannot_accept     the value to accept no longer fits the field (the sentence says why)
    history_full      the record is too large to take one more event
    needs_single_choice  accepting it would leave the GWP choice blocked (two general sets, or a horizon the data does not
                      hold and an issue was resolved): the calculation would stop. Left for a single Accept.
    would_stop_calculation  a Scope 2 emission factor source row naming a source that holds no electricity or no steam and
                      heat table (40 CFR Part 98 Subpart C): the recalculation then sets aside all purchased electricity
                      or all steam and heat (``scope2_source.lacks``). Left for a single Accept.

A box with an open issue is not accepted at all (Claire, 9 Dec): ``open_issue_lines`` lists the lines of the box that have
one (``methodology_issues``) and the API answers 409 ``box_has_open_issues`` before ``plan_accept`` runs. Resolve clears the
issue; the verifier then clicks Accept.

Box history (PRO-35). ``history_items`` merges the events every field of the box keeps (newest 50 each, ruling Q14)
with the box's own events (a whole-box Accept, kept in the audit log with ids only), newest first. Each entry says
what changed in plain words: ``label``, ``from_text`` and ``to_text``, and who and when.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services import methodology_review as rules
from backend.app.services import ef_source, methodology_gwp, methodology_issues, review_field, scope2_source, workpaper_item_service
from backend.app.services.request_service import Actor, stamp

BOX_ACCEPTED_EVENT = "methodology_box_accepted"
NOT_SHOWN, ALREADY_DECIDED, NOTHING_TO_ACCEPT = "not_shown", "already_decided", "nothing_to_accept"
CANNOT_ACCEPT, HISTORY_FULL = "cannot_accept", "history_full"
BOX_HAS_OPEN_ISSUES = "box_has_open_issues"
LINE_HAS_OPEN_ISSUE = "line_has_open_issue"
NEEDS_SINGLE_CHOICE = "needs_single_choice"
WOULD_STOP_CALCULATION = "would_stop_calculation"
BUSY_CODES = ("40P01", "40001", "55P03")  # deadlock, serialization failure, lock not available


def busy_detail() -> dict[str, str]:
    return {"code": "busy_try_again", "message": "Someone else is saving this section. Try again."}


def is_busy(exc: BaseException) -> bool:
    """Whether a database error is a deadlock, a serialization failure or a lock timeout: the move is retried by hand."""

    orig = getattr(exc, "orig", exc)
    for error in (orig, getattr(orig, "__cause__", None)):
        if error is not None and (getattr(error, "sqlstate", None) in BUSY_CODES
                                  or getattr(error, "pgcode", None) in BUSY_CODES):
            return True
    return False


def lock_order(keys: Iterable[str]) -> tuple[list[str], list[str]]:
    """The order every Methodology writer that locks several records takes them in: the fixed fields first (sorted), then
    the rows (sorted). The automatic read locks its fixed fields, then the stale rows; a box Accept takes the same two
    steps, so the two can never wait on each other in a circle."""

    ordered = sorted(set(keys))
    return [k for k in ordered if rules.box_of_row(k) is None], [k for k in ordered if rules.box_of_row(k) is not None]


async def lock_records(db: AsyncSession, engagement_id: Any, keys: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Lock these stored records until the transaction ends, in ``lock_order``; the payloads of those that exist."""

    out: dict[str, dict[str, Any]] = {}
    for step in lock_order(keys):
        if step:
            for row in await workpaper_item_service.get_items(db, engagement_id, rules.KIND, step, for_update=True):
                out[row["item_key"]] = row["payload"]
    return out

BOX_NOT_FOUND_MESSAGE = "That section isn't on the Methodology Review screen."  # ruling Q10
DEFAULT_HISTORY_LIMIT = 50
MAX_HISTORY_LIMIT = 200
MAX_WORDS = 300  # a value in words is cut here


def not_found_detail() -> dict[str, str]:
    return {"code": "box_not_found", "message": BOX_NOT_FOUND_MESSAGE}


def field_ids_of(box: str, stored: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Every field id the box holds now: its fixed fields in the sheet's order, then the rows stored on the engagement
    that sit in it (read from the report or added by the reviewer), oldest first, a removed row left out."""

    rows = [key for key, record in stored.items()
            if key != rules.META_KEY and rules.box_of_row(key) == box and not record.get("removed")]
    return [*rules.BOX_FIELDS[box], *rows]


def open_issue_lines(box: str, stored: Mapping[str, Mapping[str, Any]], facts: Mapping[str, Any] | None
                     ) -> list[dict[str, str]]:
    """The lines of the box that are on the page, are not accepted yet, and have an open issue (``{field_id, label,
    code, message}``), in the order the plan takes them. A line accepted before issues existed keeps its red box (it
    still needs Resolve) but does not stop the box. ``facts`` is what the company's workbook says
    (``methodology_issues.workbook_facts``)."""

    if not rules.box_shown(box, stored):
        return []
    meta = {**rules.new_meta(), **(stored.get(rules.META_KEY) or {})}
    shown: list[str] = []
    labels: dict[str, str] = {}
    for field_id in sorted(field_ids_of(box, stored)):
        field, record = _definition(field_id), stored.get(field_id)
        if field is None or record is None or not rules.is_shown(field, record, meta, stored):
            continue
        if rules.status_of(record) == review_field.ACCEPTED:
            continue
        shown.append(field_id)
        labels[field_id] = str(field["label"])
    return methodology_issues.open_lines(shown, stored, facts, labels)


def box_issue_detail(box: str, lines: list[dict[str, str]]) -> dict[str, Any]:
    """The 409 body of a box Accept stopped by open issues."""

    names = ", ".join(f"'{line['label']}'" for line in lines)
    many = len(lines) != 1
    return {"code": BOX_HAS_OPEN_ISSUES, "box": box, "lines": lines,
            "message": f"'{rules.BOX_LABELS[box]}' can't be accepted while {names} {'have' if many else 'has'} an open "
                       f"issue. Resolve {'them' if many else 'it'} first."}


def line_issue_detail(field_id: str, label: str, issue: methodology_issues.Issue) -> dict[str, Any]:
    """The 409 body of a single Accept stopped by an open issue."""

    return {"code": LINE_HAS_OPEN_ISSUE, "field_id": field_id,
            "message": f"'{label}' has an open issue: {issue.message} Resolve it first.",
            "issue": {"code": issue.code, "message": issue.message}}


def _skip(field: Mapping[str, Any], code: str, reason: str) -> dict[str, str]:
    return {"field_id": str(field["field_id"]), "label": str(field["label"]), "code": code, "reason": reason}


def _definition(field_id: str) -> dict[str, Any] | None:
    return rules.catalog_field(field_id) or rules.row_field(field_id)


def plan_accept(box: str, stored: Mapping[str, Mapping[str, Any]], actor: Actor, now: datetime, max_year: int,
                ) -> tuple[list[tuple[str, dict[str, Any]]], list[dict[str, str]]]:
    """The box's Accept without touching anything: ``(accepted, skipped)``. ``accepted`` is each field id with its new
    record (field-id order, the order the rows are locked in); ``skipped`` every other field of the box with why.
    ``stored`` holds every Methodology record of the engagement (the page-state item included) as it is now."""

    meta = {**rules.new_meta(), **(stored.get(rules.META_KEY) or {})}
    box_on_page = rules.box_shown(box, stored)
    accepted: list[tuple[str, dict[str, Any]]] = []
    skipped: list[dict[str, str]] = []
    for field_id in sorted(field_ids_of(box, stored)):
        field = _definition(field_id)
        if field is None:
            continue
        record = stored.get(field_id) or rules.new_record(field_id)
        label = field["label"]
        if not box_on_page or not rules.is_shown(field, record, meta, stored):
            skipped.append(_skip(field, NOT_SHOWN, f"'{label}' is not shown on the page, so it was left alone."))
            continue
        status = rules.status_of(record)
        if status not in (rules.PENDING, rules.EDITED):  # an edited field waits for Accept, which the box gives it
            skipped.append(_skip(field, ALREADY_DECIDED, f"'{label}' is already {status}."))
            continue
        try:
            updated = rules.accept(record, field, actor, now, max_year, box=box)
        except rules.MethodologyConflict:  # pending with no suggestion and no value (or nothing left of an older one)
            skipped.append(_skip(field, NOTHING_TO_ACCEPT, f"There is nothing to accept for '{label}'."))
            continue
        except rules.MethodologyInvalid as exc:
            skipped.append(_skip(field, CANNOT_ACCEPT, str(exc)))
            continue
        if not updated["history"] or workpaper_item_service.payload_size(updated) > workpaper_item_service.MAX_PAYLOAD_BYTES:
            skipped.append(_skip(field, HISTORY_FULL, f"'{label}' has too much history to record another change."))
            continue
        accepted.append((field_id, updated))
    return _keep_scope2_source_workable(_keep_gwp_workable(accepted, skipped, stored), skipped, stored), skipped


def _gwp_ok(records: Mapping[str, Mapping[str, Any]]) -> bool:
    return bool(methodology_gwp.choice_from_records(records)["supported"])


def _keep_gwp_workable(accepted: list[tuple[str, dict[str, Any]]], skipped: list[dict[str, str]],
                       stored: Mapping[str, Mapping[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """A whole-box Accept never blocks the calculation. Confirming two general GWP sets ("keep one"), or a 20 or 500 year
    horizon (an open issue stops the box before this, a resolved one does not), stops every total; one click on a box
    must not do that. A GWP row whose
    acceptance leaves the choice blocked is skipped (``needs_single_choice``) and left for its own Accept. Several rows
    that only conflict with each other are all left. Other boxes: a Scope 1 source with no factor for one fuel or unit
    only flags that line (no figure for it, per line, from the line's own data), and a confirmed consolidation approach
    counts a facility no entity names as 0 with an open item, by design (the same as accepting each field), so neither
    is guarded here. A Scope 2 source with no table is ``_keep_scope2_source_workable``."""

    is_gwp = lambda i: i == methodology_gwp.FIELD_ID or i.startswith(f"{methodology_gwp.FIELD_ID}:")  # noqa: E731
    candidates = [(i, r) for i, r in accepted if is_gwp(i)]
    if not candidates:
        return accepted
    base = dict(stored)

    def blocked(subset: list[tuple[str, dict[str, Any]]]) -> bool:
        return not _gwp_ok({**base, **dict(subset)})

    left = []
    for item in candidates:
        if blocked([item]):
            left.append(item)  # blocked by itself (a horizon the data does not hold) or against what is confirmed
    keep = [c for c in candidates if c not in left]
    if keep and blocked(keep):  # each is fine alone but they conflict: leave all of them
        left += keep
        keep = []
    gone = {i for i, _ in left}
    for item_id in sorted(gone):
        field = _definition(item_id) or {"field_id": item_id, "label": item_id}
        skipped.append(_skip(field, NEEDS_SINGLE_CHOICE, f"Accepting '{field['label']}' here would stop the calculation. "
                                                           "Accept one GWP set on its own."))
    return [(i, r) for i, r in accepted if i not in gone]


# --- history --------------------------------------------------------------------------------------------------------

def _clip(words: str) -> str:
    return words if len(words) <= MAX_WORDS else words[:MAX_WORDS - 1].rstrip() + "…"


def _day(value: Any) -> str:
    return str(value)


def value_words(field: Mapping[str, Any], value: Any) -> str:
    """A value in plain words for the history. Never raises: a value that is not the shape its field takes is shown as
    it is stored. ``None`` is "nothing"."""

    if value is None:
        return "nothing"
    try:
        value = rules.upgrade_value(str(field["field_id"]), value)
        kind = field["kind"]
        words: str
        if kind == "text" and field.get("link") and isinstance(value, Mapping):
            # text and its weblink, as the export prints them
            words = str(value["text"]) + (f" ({value['url']})" if value.get("url") else "")
        elif kind in ("text", "enum", "year"):
            words = str(value)
        elif kind == "date_range":
            words = f"{_day(value['start'])} to {_day(value['end'])}" + (f" ({value['basis']})" if value.get("basis") else "")
        elif kind == "multiselect":
            words = "; ".join(f"{e['option']} ({e['wording']})" if e.get("wording") else str(e["option"]) for e in value)
        elif kind == "entry_list":
            words = "; ".join(f"{e['source_type']}: {e['method']}" for e in value)
        elif kind == "gwp":
            words = f"{rules.GWP_SET_LABELS.get(value['set'], value['set'])}, {value['horizon']}"
            words += f"; applies to: {value['applies_to']}" if value.get("applies_to") else ""
        elif kind == "factor":
            words = f"{value['database']}, {value['edition']}" if value.get("edition") else str(value["database"])
        elif kind == "entity":
            parts = [str(value["name"])]
            if value.get("facilities"):
                parts.append("Facilities: " + ", ".join(str(f) for f in value["facilities"]))
            for key, label in (("equity_share_pct", "Equity share"), ("financial_control", "Financial control")):
                if value.get(key) is not None:
                    parts.append(f"{label}: {value[key]}%")
            if value.get("included") is not None:
                parts.append(f"Included: {value['included']}")
            words = "; ".join(parts)
        else:
            words = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (KeyError, TypeError, ValueError, AttributeError):
        words = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return _clip(words or "nothing")


def field_entries(field: Mapping[str, Any], record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The events of one field as history entries (oldest first), each with the value before and after.

    ``from`` is worked out here from the event before (nothing is stored for it): the value after the earlier event, or
    the suggestion for the first one. When the record has dropped its oldest events (it keeps 50) the first kept event
    has no known ``from`` (``None``, "unknown" in words). A revert's ``to`` is the value it restored (nothing when it
    went back to no value)."""

    events = [e for e in record.get("history") or [] if isinstance(e, Mapping)]
    suggestion = record.get("suggestion") if isinstance(record.get("suggestion"), Mapping) else None
    truncated = (len(events) >= review_field.MAX_HISTORY or bool(record.get("previous_lost"))
                 or bool(record.get("history_trimmed")))
    known = not truncated
    current: Any = suggestion.get("value") if suggestion else None
    out: list[dict[str, Any]] = []
    for event in events:
        action = str(event.get("action") or "")
        before = current if known else None
        if action == "revert" and event.get("restored") == "detected" and event.get("to") is None:
            after = suggestion.get("value") if suggestion else None  # back to what was suggested
        elif action in ("accept", "edit", "revert"):
            after = event.get("to")
        elif action == "reject":
            after = None
        elif action == "add_row":
            after = None
        else:  # remove_row and anything this version does not know: the value stays
            after = before
        entry: dict[str, Any] = {
            "scope": "field", "at": event.get("at"), "by": event.get("by"), "field_id": field["field_id"],
            "label": field["label"], "box": rules.box_of_field(str(field["field_id"])), "action": action,
            "from": before, "to": after,
            "from_text": value_words(field, before) if known else "unknown",
            "to_text": "rejected" if action == "reject" else value_words(field, after),
            "edited": action == "edit",
        }
        if event.get("restored"):
            entry["restored"] = event["restored"]
        if event.get("box"):
            entry["via_box_accept"] = True
        if action == methodology_issues.RESOLVE_ACTION:
            entry["code"] = event.get("code")
            if event.get("note"):
                entry["note"] = event["note"]
        entry["text"] = _sentence(entry)
        out.append(entry)
        known = True
        current = after
    return out


_VERBS = {"accept": "Accepted", "edit": "Edited", "reject": "Rejected", "revert": "Reverted", "add_row": "Added a row",
          "remove_row": "Removed a row", "resolve": "Resolved"}
_ISSUE_WORDS = {methodology_issues.MISMATCH: "mismatch", methodology_issues.NOT_100_YEAR: "not 100-year issue"}


def _sentence(entry: Mapping[str, Any]) -> str:
    """The entry in one plain line: ``Edited 'Consolidation approach': Equity Share → Operational Control``."""

    verb = _VERBS.get(str(entry["action"]), "Changed")
    label = entry["label"]
    if entry["action"] in ("add_row", "remove_row"):
        return f"{verb}: {label}"
    if entry["action"] == methodology_issues.RESOLVE_ACTION:
        return f"{verb} the {_ISSUE_WORDS.get(str(entry.get('code')), 'issue')} on '{label}'"
    return f"{verb} '{label}': {entry['from_text']} → {entry['to_text']}"


def box_entries(rows: list[Mapping[str, Any]], box: str) -> list[dict[str, Any]]:
    """The audit log's whole-box Accepts as history entries. ``rows`` come from ``box_events``. An Accept made on the
    old combined ``factors`` box is kept in the Scope 1 or Scope 2 box that holds the rows it accepted (a row id says
    which); one that accepted none of this box's rows is left out."""

    out = []
    prefix = rules.LEGACY_BOX_ROW_PREFIX.get(box)
    for row in rows:
        raw_meta = row.get("metadata")
        if prefix and isinstance(raw_meta, Mapping) and raw_meta.get("box") == rules.LEGACY_BOX:
            mine = [i for i in raw_meta.get("field_ids") or [] if isinstance(i, str) and i.startswith(prefix)]
            if not mine:
                continue
            row = {**row, "metadata": {**raw_meta, "field_ids": mine, "count": len(mine)}}
        raw = row.get("metadata")
        meta: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
        count = meta.get("count") if isinstance(meta.get("count"), int) and not isinstance(meta.get("count"), bool) else 0
        at = meta.get("at") if isinstance(meta.get("at"), str) else stamp(row["created_at"])
        email = str(row.get("actor_email") or "")
        by = {"name": str(row.get("actor_name") or email), "login": email}
        ids = [i for i in meta.get("field_ids") or [] if isinstance(i, str)]
        out.append({"scope": "box", "at": at, "by": by, "box": box, "action": "accept_box", "count": count,
                    "field_ids": ids, "label": rules.BOX_LABELS.get(box, box),
                    "text": f"Accepted {count} item{'' if count == 1 else 's'} in '{rules.BOX_LABELS.get(box, box)}'"})
    return out


async def box_events(db: AsyncSession, engagement: Mapping[str, Any], box: str, limit: int) -> list[dict[str, Any]]:
    """The box's own events from the audit log (ids only): a whole-box Accept with who and when. Newest first."""

    statement = text("""
        SELECT a.created_at, a.metadata, u.email AS actor_email,
               NULLIF(trim(COALESCE(u.full_name, concat_ws(' ', u.first_name, u.last_name))), '') AS actor_name
          FROM audit_logs a LEFT JOIN users u ON u.id = a.actor_user_id
         WHERE a.engagement_id = :eid AND a.org_id = :org AND a.event_type = :event AND (
                 a.metadata ->> 'box' = :box
                 OR (a.metadata ->> 'box' = :legacy AND CAST(:prefix AS text) <> '' AND EXISTS (
                       SELECT 1 FROM jsonb_array_elements_text(COALESCE(a.metadata::jsonb -> 'field_ids', '[]'::jsonb)) AS f(id)
                        WHERE f.id LIKE CAST(:prefix AS text) || '%')))
         ORDER BY a.created_at DESC, a.id DESC
         LIMIT :limit
    """)
    # the old combined ``factors`` box's Accepts are read into the Scope 1 / Scope 2 box (``box_entries`` sorts them)
    legacy = rules.LEGACY_BOX if box in rules.LEGACY_BOX_ROW_PREFIX else box
    result = await db.execute(statement, {"eid": engagement["id"], "org": engagement["org_id"], "event": BOX_ACCEPTED_EVENT,
                                          "box": box, "legacy": legacy,
                                          "prefix": rules.LEGACY_BOX_ROW_PREFIX.get(box, ""), "limit": limit})
    return box_entries([dict(r) for r in result.mappings()], box)


def merge_history(box: str, stored: Mapping[str, Mapping[str, Any]], box_level: list[dict[str, Any]], limit: int,
                  ) -> list[dict[str, Any]]:
    """Every field's events and the box's own, newest first, at most ``limit``. Two entries at the same moment keep the
    box's own first (it is the headline of the field events it made), then field id order. A removed row's events stay
    (they happened)."""

    entries: list[dict[str, Any]] = list(copy.deepcopy(box_level))
    ids = [*rules.BOX_FIELDS[box], *(k for k in stored if k != rules.META_KEY and rules.box_of_row(k) == box)]
    for field_id in ids:
        record, field = stored.get(field_id), _definition(field_id)
        if record and field:
            entries += field_entries(field, record)

    # newest first; among equal moments the box's entry before its fields', then the later field id, then the later
    # event of one field (its position in the record's history)
    order = sorted(enumerate(entries), key=lambda p: (str(p[1].get("at") or ""), 1 if p[1]["scope"] == "box" else 0,
                                                      str(p[1].get("field_id") or ""), p[0]), reverse=True)
    return [entry for _, entry in order][:limit]


def _keep_scope2_source_workable(accepted: list[tuple[str, dict[str, Any]]], skipped: list[dict[str, str]],
                                 stored: Mapping[str, Mapping[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """A Scope 2 source row that would make the scope calculate on a source with no electricity table or no steam and
    heat table stops all purchased electricity or all steam and heat (the recalculation never uses another source in its
    place: ``engagement_recalculation_service``, "R-4"). Such a row is skipped (``would_stop_calculation``) and left for
    its own Accept. Rows are tried in order on top of what is already confirmed, so a normal row in the same box still
    accepts, and a later row that does not change the scope's source (the first confirmed row names it) is fine."""

    prefix = f"{ef_source.ROW_PREFIX['s2']}:"

    def missing(records: Mapping[str, Mapping[str, Any]]) -> list[str]:
        source = str(ef_source.scope_choice(records, "s2")["source_id"])
        return [t for t in (scope2_source.ELECTRICITY, scope2_source.THERMAL) if scope2_source.lacks(source, t)]

    if not any(i.startswith(prefix) for i, _ in accepted):
        return accepted
    already = missing(stored)
    kept: dict[str, dict[str, Any]] = {}
    gone: set[str] = set()
    for item_id, record in accepted:
        if not item_id.startswith(prefix):
            continue
        lacking = [t for t in missing({**stored, **kept, item_id: record}) if t not in already]
        if lacking:
            gone.add(item_id)
            field = _definition(item_id) or {"field_id": item_id, "label": item_id}
            what = " or ".join(scope2_source.WHAT[t] for t in lacking)
            skipped.append(_skip(field, WOULD_STOP_CALCULATION,
                                 f"Accept this source on its own: Sustentra has no Scope 2 {what} in it, so purchased "
                                 "electricity or steam and heat would stop being calculated."))
        else:
            kept[item_id] = record
    return [(i, r) for i, r in accepted if i not in gone]
