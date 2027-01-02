"""Reviewer decisions on calculation lines: a method choice, or an input of a line's working (company or recomputed
side), kept add-only. ``api/calculation_line_review.py`` locks, saves and audits; the rules are
``services/review_field`` (the Methodology page's state machine) with this page's checks.

A decision targets one *stream*: a choice of the line's trace (``choice|<choice id>|``), or one side of one input
(``input|<input id>|company`` or ``|recomputed``; a row of an input is ``<input id>/<row id>``). Each stream is a
field in ``review_field``'s record shape. Storage is ``workpaper_items`` kind ``calc_line`` (migration 0028) and
add-only: every action inserts a NEW row (never an update) holding

    {line_key, stream, target: choice|input, target_id, side, seq, record}

where ``record`` is the stream's whole field record after the move and ``seq`` counts up from 1 per stream. The
row with the highest ``seq`` is the stream's current state; the earlier rows are what the reviewer decided before.
``item_key`` is a hash of (line key, stream) and ``seq``: a line key can fill the whole 200-character key limit.

A decision is shown on the trace here (``with_decisions``) and read into the line's working by
``calc_trace/decisions`` (F3b): an accepted or edited value on the recomputed side is an operand, a pending AI
suggestion never is. So a value that would reach the arithmetic is checked here first: a number above 0, in the
input's own unit, on an input a line can decide (the activity, an emission factor, a distance). The GWP, the
consolidated share, the unit conversion and the grid region are set for the whole engagement: 409, except on a
stationary line, where every field of the panel can be changed for that line (PRO-114).

A decision on a line that no longer exists (deleted or renamed) is kept and listed as orphaned, never applied to
another line (``split_orphans``).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypeGuard

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain import fuel_units
from backend.app.services import line_gwp, review_field
from backend.app.services.calc_trace import fugitive, steam
from backend.app.services.calc_trace._line import normalise_unit
from backend.app.services.calc_trace import stationary_unit as unit_choices
from backend.app.services.calc_trace.decisions import MIXED_RUNS, not_decidable, operator_of
from backend.app.services.ef_source import basis_of_decision
from backend.app.services.request_service import Actor
from backend.app.services.review_field import ReviewConflict, ReviewInvalid
from backend.app.services.workpaper_item_service import MAX_PAYLOAD_BYTES, _row, insert_item, payload_size

KIND = "calc_line"
CHOICE, INPUT = "choice", "input"
SIDES = ("company", "recomputed")
OPERATOR = "operator"  # PRO-112: a Step 1 record's + or −, its own stream (stationary panel)
CHOICE_ACTIONS = ("accept", "choose", "reject", "revert")
INPUT_ACTIONS = ("accept", "edit", "reject", "revert")
MAX_TEXT = 200  # a text value
MAX_ID = 1024  # a choice or input id: "<input>/<document id>/<candidate id>" of a real Step 1 record is ~232
MAX_UNIT = 40
MAX_NUMBER = 1e15
EXTRAS = ("reason", "unit", "document_id", "kind", "basis")  # what a revert restores beyond status and value
MAX_CITATION = 1000  # a basis stays well inside review_field.MAX_EXTRA["basis"] (4,000), so a revert keeps it
FOLLOW_SCOPE = "follow_scope"  # = ef_source.FOLLOW_SCOPE
REVIEWER_ENTERED = "reviewer_entered"  # the recomputed side's value was typed by a reviewer, with the reason
COMPANY_INPUT = "company_input"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class RecordTooLarge(ReviewInvalid):
    """The stream's record would pass the size limit of one stored row (422)."""


@dataclass
class Proposal:
    """A decision POST's move, made inside the one engine run that checks it (``recalculate(proposal=...)``): the
    engine offers the target line's automatic trace, ``make`` turns it into the stream's new record (or raises), and
    the run then works the line with that record in place, by the rules the totals use. ``stored``: the stream's current
    record, which the run is not given among the line's decisions (it says which part a heat content is for, PRO-132)."""

    line_key: str
    stream: str
    make: Callable[[dict[str, Any]], dict[str, Any]]
    stored: dict[str, Any] | None = None
    seen: bool = False
    trace: dict[str, Any] | None = None
    record: dict[str, Any] | None = None
    error: BaseException | None = None

    def offer(self, line_key: str, trace: dict[str, Any] | None) -> dict[str, Any] | None:
        if line_key != self.line_key:
            return None
        self.seen, self.trace = True, trace
        if not trace:
            return None
        try:
            self.record = self.make(trace)
        except Exception as exc:  # noqa: BLE001 - re-raised by the caller, outside the engine
            self.error = exc
            return None
        return self.record


class Refused(ReviewConflict):
    """A decision the line's working cannot take (409), with a code for the frontend: ``not_decidable`` (set for the
    whole engagement), ``mixed_line`` (the line mixes fuels or units), ``stale`` (the evidence changed under it),
    ``no_working``, ``not_counted`` (its category cannot count it)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def component_gwp_set(item: Mapping[str, Any]) -> str | None:
    """The GWP set a component GWP input asks for ("HFC-32 GWP (AR6, 100-year)"), None for any other input or when
    none is accepted."""

    found = re.search(r"\((AR\d), ", str(item.get("label") or ""))
    return found.group(1) if found and str(item.get("id") or "").startswith("component_gwp.") else None


def basis_of(trace: Mapping[str, Any], holder: Mapping[str, Any] | None = None,
             choice: Mapping[str, Any] | None = None, kept: list[str] | None = None) -> str:
    """What a recomputed decision replaces, as stored with it (compact JSON, so a revert restores it as text): the
    automatic value, its unit and factor source, and the line's grid region; for a choice, the default option. When
    any of these is different when the decision is read, the decision is stale (``calc_trace/decisions``). A stationary
    line's also says the ``part`` (fuel, unit) it is for, and a heat content what it ``kept`` (``kept_changes``)."""

    part = {"part": trace["part"]} if trace.get("part") else {}  # PRO-132: of a line of several fuels or units
    if choice is not None:
        found: dict[str, Any] = {"chosen": default_option(choice), **part}
        if str(choice.get("id", "")).startswith("equation:"):  # made once Eq. 2 could take the typical heat content
            found["eq2_typical_hhv"] = True
        if trace.get("named"):  # PRO-128: it counts for this part and no other
            found["named"] = True
        return json.dumps(found, separators=(",", ":"), ensure_ascii=False)
    side = (holder or {}).get("recomputed") or {}
    source: Mapping[str, Any] = side["source"] if isinstance(side.get("source"), Mapping) else {}
    grid = (((trace.get("inputs") or {}).get("grid_region") or {}).get("recomputed") or {})
    citation = source.get("citation")
    found = {"value": side.get("value"), "unit": side.get("unit"),
             "source": str(citation)[:MAX_CITATION] if citation else None, "grid_region": grid.get("value")}
    if gwp_set := component_gwp_set(holder or {}):
        found["gwp_set"] = gwp_set
    found |= {"part": trace["heat_part"]} if (holder or {}).get("id") == "hhv" and trace.get("heat_part") else part
    if kept:
        found["kept"] = kept
    if trace.get("named"):
        found["named"] = True
        if (holder or {}).get("id") == "share" and trace.get("shares") is not None:
            found["shares"] = trace["shares"]  # PRO-128: the facility shares it replaced, whatever is calculated
    return json.dumps(found, separators=(",", ":"), ensure_ascii=False)


def named(record: dict[str, Any], trace: Mapping[str, Any]) -> dict[str, Any]:
    """PRO-128: a decision with nothing else to store (a reject, a + or −, the company's side) says its part too."""

    decision = record.get("decision")
    if not trace.get("named") or not isinstance(decision, dict) or decision.get("basis"):
        return record
    part = {"part": trace["part"]} if trace.get("part") else {}
    decision["basis"] = json.dumps({**part, "named": True}, separators=(",", ":"), ensure_ascii=False)
    return record


def kept_changes(record: Mapping[str, Any], saved: Mapping[str, str]) -> list[str]:
    """PRO-132: the changes a heat content saved now leaves counting on the calculated part of its line, of those that do
    not say which part they are for (``saved``: stream -> when saved; all were saved before parts were stored). One made
    while the line had no heat content can only be the calculated part's. One made while it had one can be the part's the
    heat content is for: the heat content is then refused (``MIXED_RUNS``), and nothing is saved."""

    decision = record.get("decision") or {}
    if decision.get("status") in ("accepted", "edited"):  # only its value changes: what counts beside it stays
        return list(basis_of_decision(record).get("kept") or [])
    moves = sorted((m for m in record.get("history") or [] if isinstance(m, Mapping)), key=lambda m: str(m.get("at") or ""))
    for at in saved.values():
        last = next((m for m in reversed(moves) if str(m.get("at") or "") <= at), None)
        if last is not None and (last.get("action") in ("accept", "edit") or last.get("restored") == "previous"):
            raise Refused("mixed_line", f"Not applied: {MIXED_RUNS}.")
    return sorted(saved)


# --- streams and keys ------------------------------------------------------------------------------

def stream_of(target: str, target_id: str, side: str | None = None) -> str:
    return f"{target}|{target_id}|{side or ''}"


def item_key(line_key: str, stream: str, seq: int) -> str:
    digest = hashlib.sha256(f"{line_key}\x00{stream}".encode()).hexdigest()[:40]
    return f"{digest}:{seq}"


def new_record(stream: str) -> dict[str, Any]:
    return {"field_id": stream, "suggestion": None, "decision": None, "history": []}


def clean_id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_ID or _CONTROL.search(value):
        raise ReviewInvalid(f"The {what} is not valid.")
    return value


# --- the stored events -------------------------------------------------------------------------------

async def lock(db: AsyncSession, engagement_id: uuid.UUID, line_key: str) -> None:
    """Serialise the decisions on one line until the transaction ends. Add-only rows cannot be locked with
    ``FOR UPDATE`` (it needs UPDATE); a transaction advisory lock needs no grant and holds across workers."""

    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:key AS text), 0))"),
        {"key": f"calc-line-decisions:{engagement_id}:{line_key}"},
    )


async def current(db: AsyncSession, engagement_id: uuid.UUID, line_key: str | None = None, *,
                  company: bool = False) -> list[dict[str, Any]]:
    """The current event of every stream (the highest ``seq``) of the engagement, or of one line.

    ``company``: the company column's events (``target: "company"``, BE-11c) instead. They are never in the default
    read, so the line decisions, the decision routes and the decisions list never see them. ``run_recalculation`` reads
    them apart, for the lines' company side (``company_column.company_side``) and the company's method, whose accepted heat
    content moves the recomputed line (``company_column.method``)."""

    where = "engagement_id = :engagement_id AND kind = :kind" + (" AND payload ->> 'line_key' = :line_key"
                                                                  if line_key is not None else "")
    where += (" AND payload ->> 'target' = 'company'" if company
              else " AND (payload ->> 'target') IS DISTINCT FROM 'company'")
    params: dict[str, Any] = {"engagement_id": engagement_id, "kind": KIND}
    if line_key is not None:
        params["line_key"] = line_key
    rows = await db.execute(
        text(
            f"""
            SELECT DISTINCT ON (payload ->> 'line_key', payload ->> 'stream')
                   kind, item_key, payload, created_by, created_at, updated_by, updated_at
              FROM workpaper_items
             WHERE {where}
             ORDER BY payload ->> 'line_key', payload ->> 'stream', (payload ->> 'seq')::int DESC
            """
        ),
        params,
    )
    return [_row(r)["payload"] for r in rows.mappings()]


async def all_events(db: AsyncSession, engagement_id: uuid.UUID, line_key: str) -> list[dict[str, Any]]:
    """Every stored event of one line, every ``seq`` of every stream, the company column's included (the rows are
    add-only, so each is one decision ever made). For ``line_history``; the recalculation never reads this."""

    rows = await db.execute(
        text(
            """
            SELECT kind, item_key, payload, created_by, created_at, updated_by, updated_at
              FROM workpaper_items
             WHERE engagement_id = :engagement_id AND kind = :kind AND payload ->> 'line_key' = :line_key
             ORDER BY payload ->> 'stream', (payload ->> 'seq')::int
            """
        ),
        {"engagement_id": engagement_id, "kind": KIND, "line_key": line_key},
    )
    return [_row(r)["payload"] for r in rows.mappings()]


async def company_events(db: AsyncSession, engagement_id: uuid.UUID) -> list[dict[str, Any]]:
    """Every event of the company column ever stored, oldest first per stream (the rows are add-only). For
    ``company_column.method``: what a line's company values were when it was decided on."""

    rows = await db.execute(
        text(
            """
            SELECT kind, item_key, payload, created_by, created_at, updated_by, updated_at
              FROM workpaper_items
             WHERE engagement_id = :engagement_id AND kind = :kind AND payload ->> 'target' = 'company'
             ORDER BY payload ->> 'line_key', payload ->> 'stream', (payload ->> 'seq')::int
            """
        ),
        {"engagement_id": engagement_id, "kind": KIND},
    )
    return [_row(r)["payload"] for r in rows.mappings()]


async def signed_since(db: AsyncSession, engagement_id: uuid.UUID) -> dict[str, str]:
    """Since when each signed calculation line is signed, as ``{line key: stamp}``: the first signature after the last
    cancel (a line has one signature at a time, ``signoff_service.standing``). A line whose signature was cancelled is not
    in it."""

    from backend.app.services.request_service import stamp

    rows = await db.execute(
        text("SELECT target_key, min(at) AS at FROM engagement_signoffs s "
             "WHERE engagement_id = :engagement_id AND target_type = 'calc_line' AND action = 'signed' "
             "AND seq_no > (SELECT coalesce(max(c.seq_no), 0) FROM engagement_signoffs c "
             "WHERE c.engagement_id = s.engagement_id AND c.target_type = 'calc_line' AND c.target_key = s.target_key "
             "AND c.role = s.role AND c.action = 'cancelled') GROUP BY target_key"),
        {"engagement_id": engagement_id})
    return {str(r["target_key"]): stamp(r["at"]) for r in rows.mappings()}


def _name_of(by: Any) -> str:
    return str(by.get("name")) if isinstance(by, Mapping) else str(by or "")


def line_history(events: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One line's decision history, newest first: one entry per stored event (every accept, edit, reject and revert,
    of choices, inputs and company values). Read from the add-only rows, so it is not cut at the 50 events a
    record's own ``history`` keeps. ``old_*`` is the stream's decision before the move (None: no decision yet),
    ``new_*`` the decision after it (a rejection or a revert to pending has no value). ``reason`` is the one on the
    decision, if any; a revert says what it ``restored``: previous, detected or empty."""

    streams: dict[str, list[Mapping[str, Any]]] = {}
    for event in events:
        streams.setdefault(str(event["stream"]), []).append(event)
    out: list[dict[str, Any]] = []
    for stream_events in streams.values():
        before: Mapping[str, Any] = {}
        last: tuple[Any, Any] | None = None  # the previous row's last move: a row that only repeats it is no new move
        for event in sorted(stream_events, key=lambda e: int(e["seq"])):
            record = event.get("record") or {}
            after = record.get("decision") or {}
            moves = record.get("history") or []
            move: Mapping[str, Any] = moves[-1] if moves and isinstance(moves[-1], Mapping) else {}
            this = (move.get("at"), move.get("action")) if move else None
            repeat = this is not None and this == last  # a locate rerun copies the decision and its history over
            last = this if move else last
            if (move or after) and not repeat:  # a row of neither (the company column's "located" run) is no decision
                reason = after.get("reason")
                out.append({
                    "at": move.get("at") or after.get("at") or "", "by": _name_of(move.get("by") or after.get("by")),
                    "target": event["target"], "id": event["target_id"], "side": event.get("side"),
                    "seq": int(event["seq"]),
                    "action": move.get("action") or after.get("status") or "",
                    "old_status": before.get("status"), "old_value": before.get("value"), "old_unit": before.get("unit"),
                    "new_status": after.get("status", "pending"), "new_value": after.get("value"),
                    "new_unit": after.get("unit"), "reason": reason if isinstance(reason, str) and reason else None,
                    **({"restored": move["restored"]} if move.get("restored") else {}),
                })
            before = after
    out.sort(key=lambda e: (e["at"], e["seq"]), reverse=True)
    return out


async def append(db: AsyncSession, *, org_id: uuid.UUID, engagement_id: uuid.UUID, line_key: str, stream: str,
                 target: str, target_id: str, side: str | None, previous_seq: int, record: dict[str, Any],
                 user_id: uuid.UUID | None) -> dict[str, Any]:
    """Insert the next event of the stream. Never an update. Call it under ``lock``."""

    seq = previous_seq + 1
    event = {"line_key": line_key, "stream": stream, "target": target, "target_id": target_id, "side": side,
             "seq": seq, "record": record}
    if payload_size(event) > MAX_PAYLOAD_BYTES:
        raise RecordTooLarge("This decision's history is too long to record another change. Contact support if you "
                             "need more.")
    row = await insert_item(db, org_id=org_id, engagement_id=engagement_id, kind=KIND,
                            item_key=item_key(line_key, stream, seq), payload=event, user_id=user_id)
    if row is None:  # the same sequence number exists: another request got there first
        raise ReviewConflict("This decision was changed by someone else a moment ago. Reload to see the current "
                             "state.")
    return event


def records_of(events: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """``{stream: record}`` of one line's current events."""

    return {str(e["stream"]): e["record"] for e in events}


def split_orphans(events: Iterable[Mapping[str, Any]], line_keys: Iterable[str]
                  ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The current decisions on lines that exist, and those on lines that do not (deleted or renamed): kept,
    reported, never applied to another line. Each is ``public_event``."""

    known = set(line_keys)
    placed: list[dict[str, Any]] = []
    orphaned: list[dict[str, Any]] = []
    for event in events:
        (placed if event["line_key"] in known else orphaned).append(public_event(event))
    return placed, orphaned


# --- how a decision looks on the wire ----------------------------------------------------------------

def wire_decision(decision: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """A stored decision as the trace schema's ``Decision`` (``by`` is the name; the login stays in the record)."""

    if not decision:
        return None
    by = decision.get("by")
    out: dict[str, Any] = {"status": decision["status"], "by": str(by.get("name")) if isinstance(by, Mapping) else
                           str(by or ""), "at": decision.get("at", "")}
    for key in ("value", "unit", "reason", "document_id", "kind"):
        if decision.get(key) is not None or key == "value" and "value" in decision:
            out[key] = decision.get(key)
    return out


def public_record(record: Mapping[str, Any]) -> dict[str, Any]:
    return {"suggestion": record.get("suggestion"), "decision": wire_decision(record.get("decision")),
            "history": record.get("history", []), "value_history": record.get("value_history", [])}


def public_event(event: Mapping[str, Any]) -> dict[str, Any]:
    return {"line_key": event["line_key"], "target": event["target"], "id": event["target_id"],
            "side": event.get("side"), **public_record(event["record"])}


def _decide(node: dict[str, Any], record: Mapping[str, Any]) -> None:
    decision = wire_decision(record.get("decision"))
    if decision is not None:
        node["decision"] = decision
    if record.get("suggestion"):
        node["suggestion"] = copy.deepcopy(record["suggestion"])


def with_decisions(trace: Mapping[str, Any], records: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The trace with each choice's and input side's decision state on it (``decision``, ``suggestion``), for the
    frontend to show. Display only: ``chosen`` and every value and status are exactly as the trace had them, so
    no total moves (F3b reads decisions into the totals)."""

    out: dict[str, Any] = copy.deepcopy(dict(trace))
    for choice in out.get("choices") or []:
        record = records.get(stream_of(CHOICE, str(choice["id"])))
        if record:
            _decide(choice, record)
    for input_id, item in (out.get("inputs") or {}).items():
        for side in SIDES:
            record = records.get(stream_of(INPUT, input_id, side))
            if record:
                _decide(_side(item, side), record)
        for row in item.get("rows") or []:
            for side in SIDES:
                record = records.get(stream_of(INPUT, f"{input_id}/{row['id']}", side))
                if record:
                    _decide(_side(row, side), record)
            if input_id == "activity.total":
                for row in item.get("rows") or []:  # PRO-112: who switched a record's operator, when and why
                    record = records.get(stream_of(INPUT, f"{input_id}/{row['id']}", OPERATOR))
                    decision = wire_decision((record or {}).get("decision"))
                    if decision is not None:
                        row["operator_decision"] = decision
    return out


def _side(holder: dict[str, Any], side: str) -> dict[str, Any]:
    """The holder's side, made as an empty "not reported" side when the trace has none (a reviewer can enter a
    value where the company reported nothing)."""

    if not isinstance(holder.get(side), dict):
        holder[side] = {"value": None, "unit": None, "status": "not_reported"}
    node: dict[str, Any] = holder[side]
    return node


# --- finding the target in the live trace ----------------------------------------------------------

def find_choice(trace: Mapping[str, Any], choice_id: str) -> Mapping[str, Any] | None:
    return next((c for c in trace.get("choices") or [] if c.get("id") == choice_id), None)


def find_input(trace: Mapping[str, Any], input_id: str) -> tuple[Mapping[str, Any], Mapping[str, Any] | None] | None:
    """``(the input, the row or None)`` for ``input_id`` (``"<input>"`` or ``"<input>/<row id>"``); None when the
    trace has no such input or row. Input ids hold no ``/``; row ids may."""

    inputs = trace.get("inputs") or {}
    if input_id in inputs:
        return inputs[input_id], None
    base, _, row_id = input_id.partition("/")
    item = inputs.get(base)
    if item is None or not row_id:
        return None
    row = next((r for r in item.get("rows") or [] if r.get("id") == row_id), None)
    return (item, row) if row is not None else None


def from_printed(trace: Mapping[str, Any], input_id: str, side: str | None, action: str, value: Any, unit: Any,
                 fuel: str | None = None) -> tuple[Any, Any]:
    """PRO-161: a Step 1 figure entered in the unit the panel shows it in (``as_printed``: "43,070" therm), as the line's own
    unit holds it (4,307 MMBtu), and a Step 2 factor entered from that unit ("0.1" MMBtu/therm) as the line's (1). The number
    shown, saved unchanged, is the stored one to the last digit. Everything else as given, to be checked against the
    input's own unit."""

    name = input_id.split("/", 1)[0]
    step2 = name.split("#", 1)[0] == "unit_conversion"
    shown = (trace.get("as_printed") or {}).get(name.replace("unit_conversion", "activity.total", 1) if step2 else name)
    found = find_input(trace, input_id)
    if shown is None or found is None or side != "recomputed" or action != "edit" or not isinstance(unit, str):
        return value, unit
    item, row = found
    own = str((item.get("recomputed") or {}).get("unit"))
    to, _, per = unit.partition("/") if step2 else (own, "", unit)
    if fuel_units.leaves_words_out(per, fuel=fuel) or fuel_units.leaves_words_out(to, fuel=fuel):  # "'000 therm": refused, never taken as therm
        return value, unit
    if fuel_units.unit_named(per) != shown["unit_id"] or fuel_units.unit_named(to) != fuel_units.unit_named(own.split("/")[0]):
        return value, unit
    number = _input_value(str(item.get("label") or input_id), value, True)
    now = ((row or item).get("recomputed") or {}).get("value")
    on_screen = shown["factor"] if step2 else shown["rows"].get(row["id"]) if row is not None else shown["total"]
    if isinstance(number, (int, float)) and _is_number(now) and _is_number(on_screen) and abs(number) == abs(on_screen):
        return math.copysign(now, number) if number else now, own
    if step2:
        return number / fuel_units.convert_exact(1, shown["unit_id"], to), own
    return fuel_units.convert_exact(number, shown["unit_id"], own), own


def _is_number(value: Any) -> TypeGuard[float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# --- the actions ---------------------------------------------------------------------------------------

def _seeded(record: Mapping[str, Any], offered: Mapping[str, Any] | None) -> dict[str, Any]:
    """The record, holding the trace's AI suggestion when it has none of its own, so Accept can take it."""

    out = dict(record)
    if not out.get("suggestion") and isinstance(offered, Mapping) and offered.get("value") is not None:
        out["suggestion"] = copy.deepcopy(dict(offered))
    return out


def default_option(choice: Mapping[str, Any]) -> str | None:
    """The option used with no decision: ``chosen`` while nobody has decided (``chosen_by`` default)."""

    return str(choice["chosen"]) if choice.get("chosen") is not None and choice.get("chosen_by") in (
        "default", "company") else None


def decide_choice(record: Mapping[str, Any], choice: Mapping[str, Any], action: str, *, option_id: Any = None,
                  reason: Any = None, actor: Actor, now: datetime, basis: str | None = None, panel: str | None = None) -> dict[str, Any]:
    """accept (the AI's suggestion) | choose (an option) | reject | revert, on a choice of the line. The factor source and
    the GWP set of a stationary line (``panel``) are changed in one click (Claire's calculation panel spec, note L5): a
    reason may be sent and is not asked for."""

    label = str(choice.get("label") or choice["id"])
    options = {str(o["id"]): o for o in choice.get("options") or []}

    # BE-11e: a line's source and its GWP set can be left to follow what is accepted on Methodology review
    follows = str(choice.get("id")) in ("ef_source", "gwp_set")

    def validate(value: Any) -> str:
        if follows and value == FOLLOW_SCOPE:
            return value
        if str(choice.get("id")) == "unit_conversion" and isinstance(value, str) and value not in options \
                and value in unit_choices.IDS:  # BE-11g: a conversion of another unit
            raise ReviewInvalid(f"'{unit_choices.LABELS[value]}' does not apply to this line's activity data unit. "
                                f"Pick one of: {', '.join(str(o.get('label')) for o in options.values())}.")
        if not isinstance(value, str) or value not in options:
            raise ReviewInvalid(f"'{label}': {_shown(value)} is not one of this line's options.")
        option = options[value]
        if not option.get("available", True):
            why = option.get("why_unavailable")
            if str(choice.get("id")) == "unit_conversion":  # BE-11g: refused with its code, never computed
                raise Refused(str(option.get("code") or "option_not_available"),
                              f"'{option.get('label') or value}' can't be used for this line"
                              + (f": {str(why).rstrip('.')}." if why else "."))
            raise ReviewConflict(f"'{option.get('label') or value}' can't be used for this line"
                                 + (f": {str(why).rstrip('.')}." if why else "."))
        return value

    record = _seeded(record, choice.get("suggestion"))
    if action == "accept":
        return _with_basis(review_field.accept(record, label, validate, actor, now, instead="Pick an option instead."),
                           basis)
    if action == "choose":
        if option_id is None:
            raise ReviewInvalid(f"Pick an option for '{label}'.")
        if follows and option_id == default_option(choice):  # back to the scope's own source: follow it, no pin
            option_id = FOLLOW_SCOPE
        picked = validate(option_id)
        one_click = follows and panel == "stationary"
        needs_reason = picked != default_option(choice) and picked != FOLLOW_SCOPE and not one_click
        why = review_field.clean_reason(
            reason, missing=f"Say why '{label}' is not left as it is: a reason is required." if needs_reason else None)
        extra = {"reason": why} if why else {}
        if one_click and picked != FOLLOW_SCOPE:
            extra["kind"] = line_gwp.PICKED
        if basis:
            extra["basis"] = basis
        return review_field.edit(record, validate, picked, actor, now, extra=extra or None)
    if action == "reject":
        return review_field.reject(record, label, reason, actor, now)
    if action == "revert":
        return review_field.revert(record, label, validate, lambda: None, actor, now, extras=EXTRAS)
    raise ReviewInvalid(f"'{action}' is not an action on a choice.")


def _with_basis(record: dict[str, Any], basis: str | None) -> dict[str, Any]:
    if basis and isinstance(record.get("decision"), dict):
        record["decision"]["basis"] = basis
    return record


def decide_input(record: Mapping[str, Any], item: Mapping[str, Any], row: Mapping[str, Any] | None, side: str,
                 action: str, *, value: Any = None, unit: Any = None, reason: Any = None, document_id: Any = None,
                 actor: Actor, now: datetime, basis: str | None = None, panel: str | None = None,
                 switched: bool = False) -> dict[str, Any]:
    """accept (the AI's suggestion) | edit | reject | revert, on one side of an input (or of one of its rows).
    ``basis`` (``basis_of``): what a recomputed decision replaces, stored with it to tell later when it is stale.
    ``switched`` (``is_switched``): a reviewer's + or − is on this Step 1 record. That switch gives the sign, so an
    edit keeps the sign the record has without it, and reverting the switch gives that sign back."""

    if side == OPERATOR:
        return decide_operator(record, item, row, action, value=value, reason=reason, actor=actor, now=now,
                               panel=panel)
    if side not in SIDES:
        raise ReviewInvalid("The side is company, recomputed or operator.")
    holder: Mapping[str, Any] = row if row is not None else item
    label = f"{item.get('label') or item.get('id')}{' · ' + str(row.get('label') or row.get('id')) if row else ''}" \
            f" ({side})"
    sides = [s for s in (holder.get(side), holder.get("recomputed"), holder.get("company"), item.get("recomputed"),
                         item.get("company")) if isinstance(s, Mapping)]
    expected_unit = next((str(s["unit"]) for s in sides if s.get("unit")), None)
    numeric = _numeric(sides)
    own = holder.get(side)
    record = _seeded(record, own.get("suggestion") if isinstance(own, Mapping) else None)

    operand = side == "recomputed"  # this side's value is worked into the line's numbers

    # a refrigerant balance term (P_N ... R_D, or one record of it) may be 0; every other operand is above 0
    # and steam at 0 psig (atmospheric pressure)
    # and a stationary line's consolidated share (Claire: 0% is a valid share under Operational and Financial Control)
    zero_ok = fugitive.zero_allowed(str(item.get("id") or "")) or steam.zero_allowed(str(item.get("id") or "")) \
        or (panel == "stationary" and str(item.get("id") or "") == "share")

    # One record of Step 1 may be negative (a credit, a correction, a stock change: its operator is "−"), never 0
    step1_record = operand and row is not None and str(item.get("id") or "") == "activity.total"

    def validate(given: Any) -> Any:
        value = _input_value(label, given, numeric)
        if step1_record and not isinstance(value, str):
            if value == 0:
                raise ReviewInvalid(f"'{label}': enter a number, negative for a credit or a correction (not 0).")
            return value
        if operand and not isinstance(value, str) and (value < 0 if zero_ok else value <= 0):
            raise ReviewInvalid(f"'{label}': enter a number of 0 or more." if zero_ok
                                else f"'{label}': enter a number above 0.")
        return value

    if operand and action in ("accept", "edit"):
        target = str(item.get("id") or "") + (f"/{row.get('id')}" if row is not None else "")
        why = not_decidable(target, panel)
        if why is not None:
            raise Refused("not_decidable", f"'{label}' can't be changed for one line: {why}.")
    if not operand:
        basis = None
    if action == "accept":
        accepted = review_field.accept(record, label, validate, actor, now, carry=("unit",))
        decided = accepted["decision"]
        if operand and expected_unit and not isinstance(decided.get("value"), str) and not decided.get("unit"):
            raise ReviewInvalid(f"'{label}': the suggestion gives no unit. Edit the value and enter it in "
                                f"{expected_unit}.")
        if operand and decided.get("unit"):
            _unit(label, decided["unit"], expected_unit, True)
        return _with_basis(accepted, basis)
    if action == "edit":
        entered = validate(value)
        if switched and step1_record and not isinstance(entered, str):
            before = [(record.get("decision") or {}).get("value"), own.get("value") if isinstance(own, Mapping) else None]
            unswitched = next((v for v in before if isinstance(v, (int, float)) and not isinstance(v, bool)), entered)
            entered = -abs(entered) if unswitched < 0 else abs(entered)
        numeric_entry = numeric is not False and not isinstance(entered, str)
        own_unit = _unit(label, unit, expected_unit, numeric_entry)
        if side == "recomputed":
            why = review_field.clean_reason(
                reason, missing=f"Say why the recomputed value of '{label}' is changed: a reason is required.")
        else:
            why = review_field.clean_reason(reason)
        if operand and numeric_entry and expected_unit and (unit is None or (isinstance(unit, str)
                                                                             and not unit.strip())):
            raise ReviewInvalid(f"'{label}' is in {expected_unit}: enter the unit with the value.")
        extra: dict[str, Any] = {"kind": REVIEWER_ENTERED if side == "recomputed" else COMPANY_INPUT}
        if own_unit:
            extra["unit"] = own_unit
        if why:
            extra["reason"] = why
        if document_id is not None:
            extra["document_id"] = clean_id(document_id, "document id")
        if basis:
            extra["basis"] = basis
        return review_field.edit(record, validate, entered, actor, now, extra=extra)
    if action == "reject":
        return review_field.reject(record, label, reason, actor, now)
    if action == "revert":
        return review_field.revert(record, label, validate, lambda: None, actor, now, extras=EXTRAS)
    raise ReviewInvalid(f"'{action}' is not an action on an input.")


def is_switched(events: Iterable[Mapping[str, Any]], line_key: str, target_id: str) -> bool:
    """Whether a reviewer's + or − is on this Step 1 record (``activity.total/<record>``) of the line."""

    stream = stream_of(INPUT, target_id, OPERATOR)
    return any(e.get("line_key") == line_key and e.get("stream") == stream and review_field.status_of(e["record"]) == "edited"
               for e in events)


def decide_operator(record: Mapping[str, Any], item: Mapping[str, Any], row: Mapping[str, Any] | None, action: str, *,
                    value: Any = None, reason: Any = None, actor: Actor, now: datetime, panel: str | None = None
                    ) -> dict[str, Any]:
    """PRO-112: switch one Step 1 record between + and − (``inputs/activity.total/<row>/operator``). A decision like any
    other of the recomputed side: it needs a reason, is saved with who and when, is audited and ``revert`` goes back
    to the record's own sign. Only a record of the stationary panel's Step 1 has an operator to switch."""

    label = f"{item.get('label') or item.get('id')} · {(row or {}).get('label') or (row or {}).get('id')} (operator)"
    if row is None or str(item.get("id") or "") != "activity.total":
        raise ReviewInvalid("An operator belongs to one record of Step 1: use activity.total/<record>.")
    if panel != "stationary":
        raise Refused("not_decidable", f"'{label}' can't be switched: the operator of a Step 1 record is only on "
                                       "the stationary combustion panel.")
    if action not in ("edit", "revert"):
        raise ReviewInvalid(f"'{action}' is not an action on an operator: edit it to + or −, or revert it.")

    def validate(given: Any) -> str:
        sign = operator_of(given)
        if sign is None:
            raise ReviewInvalid(f"'{label}': the operator is + or −.")
        return sign

    if action == "edit":
        entered = validate(value)
        why = review_field.clean_reason(
            reason, missing=f"Say why the operator of '{label}' is changed: a reason is required.")
        return review_field.edit(record, validate, entered, actor, now,
                                 extra={"kind": REVIEWER_ENTERED, **({"reason": why} if why else {})})
    return review_field.revert(record, label, validate, lambda: None, actor, now, extras=EXTRAS)


def _shown(value: Any) -> str:
    text_ = json.dumps(value, ensure_ascii=False, default=str)
    return text_ if len(text_) <= 60 else text_[:57] + "..."


def _numeric(sides: list[Mapping[str, Any]]) -> bool | None:
    """True when the input's values are numbers, False when text, None when no side holds a value to tell by."""

    values = [s.get("value") for s in sides if s.get("value") is not None]
    if not values:
        return None
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values)


def _input_value(label: str, value: Any, numeric: bool | None) -> Any:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ReviewInvalid(f"'{label}': enter a number or text.")
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or len(stripped) > MAX_TEXT or _CONTROL.search(stripped):
            raise ReviewInvalid(f"'{label}': enter a value of at most {MAX_TEXT} characters, without control "
                                "characters.")
        if numeric is not True:
            return stripped
        try:
            number = float(stripped.replace(",", ""))
        except ValueError:
            raise ReviewInvalid(f"'{label}': enter a number.") from None
    else:
        if numeric is False:
            raise ReviewInvalid(f"'{label}': this input takes text, not a number.")
        number = value
    if not math.isfinite(number) or abs(number) > MAX_NUMBER:
        raise ReviewInvalid(f"'{label}': enter a number between -{MAX_NUMBER:.0e} and {MAX_NUMBER:.0e}.")
    return number


def _unit(label: str, given: Any, expected: str | None, numeric: bool) -> str | None:
    """The unit a value is stored in: the input's own. A different unit is refused, never converted."""

    if not numeric:
        return None
    if given is None or (isinstance(given, str) and not given.strip()):
        return expected
    if not isinstance(given, str) or len(given.strip()) > MAX_UNIT or _CONTROL.search(given):
        raise ReviewInvalid(f"'{label}': the unit is not valid.")
    given = given.strip()
    if not expected and fuel_units.leaves_words_out(given):
        raise ReviewInvalid(f"'{label}': the unit is not valid.")
    if expected and normalise_unit(given) != normalise_unit(expected):
        raise ReviewInvalid(f"'{label}' is in {expected}: enter the value in {expected} (it was {given}).")
    return given
