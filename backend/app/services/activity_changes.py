"""PRO-199, rule 9: the old and new value of an edit, read from what the engagement already stores. Nothing is written,
and no value is ever put in the audit log.

* A value on a document: the add-only review decisions (``review_decision_id`` names the edit). Only for a document the
  reader can open: the caller passes decisions already filtered as every review route filters them.
* A calculation line or company value: the add-only decision rows, written in the same transaction as the event.
* A Methodology answer: the answer's own history. Its entries are matched to the edit events newest first. The old value
  is the one the edit stored (``from``); for an older edit, only what the move before it left standing for certain.

An edit whose old value cannot be established shows no values at all, never a guess.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services import activity_log as log
from backend.app.services import workpaper_item_service

_MAX_TEXT = 80


def shown(value: Any, unit: Any = None) -> str | None:
    """A stored value as text: a number with thousands separators, a short line of text, or a list of names. None for
    anything else (a structured value is not turned into a sentence by guessing)."""

    if isinstance(value, bool):
        out = "Yes" if value else "No"
    elif isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        out = f"{int(value):,}"  # 650000.0 as stored reads "650,000"
    elif isinstance(value, int | float):
        out = f"{value:,}" if abs(value) < 1e15 else str(value)
    elif isinstance(value, Mapping) and isinstance(value.get("start"), str) and isinstance(value.get("end"), str):
        basis = value.get("basis")
        out = f"{value['start']} to {value['end']}" + (f" ({basis})" if basis and basis != "Not stated" else "")
    elif isinstance(value, str):
        out = " ".join(value.split())
    elif isinstance(value, list):
        names = [v if isinstance(v, str) else (v.get("other") or v.get("option") or v.get("name"))
                 if isinstance(v, Mapping) else None for v in value]
        if not names or not all(isinstance(n, str) and n for n in names):
            return None
        out = ", ".join(str(n) for n in names)
    else:
        return None
    if not out:
        return None
    if len(out) > _MAX_TEXT:
        out = out[: _MAX_TEXT - 1] + "…"
    return f"{out} {unit}" if isinstance(unit, str) and unit.strip() else out


def _pair(old: str | None, new: str | None, unit: Any = None, old_unit: Any = None) -> str | None:
    if old is None or new is None or old == new:  # saved again as it stood: nothing changed
        return None
    if unit and unit == old_unit and old.endswith(f" {unit}"):  # "1,240 → 1,420 therms"
        old = old[: -len(unit) - 1]
    return f"{old} → {new}"


def is_value_edit(row: Mapping[str, Any]) -> bool:
    return row["event_type"] == "review_value_edited" or (
        row["event_type"] == "review_value_added" and str(row["metadata"].get("phase")) == "1")


def value_changes(events: Sequence[Mapping[str, Any]],
                  decisions: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[Any, str]:
    """``decisions``: document id -> its stored decisions, oldest first. What stood before an edit is the newest earlier
    decision on the same reading that was not taken back by then; with none, what was read."""

    out: dict[Any, str] = {}
    for event in events:
        meta = event["metadata"]
        stored = decisions.get(str(meta.get("document_id"))) or []
        at = next((i for i, d in enumerate(stored)
                   if d.get("review_decision_id") == meta.get("review_decision_id")), None)
        if at is None:
            continue
        new = stored[at]
        gone = {d.get("retracts_review_decision_id") for d in stored[:at] if d.get("decision") == "retracted"}
        prior = [d for d in stored[:at] if d.get("candidate_id") == new.get("candidate_id")
                 and d.get("decision") in ("accepted", "edited") and d.get("review_decision_id") not in gone]
        snapshot = new.get("candidate_snapshot") or {}
        if prior:
            old_value, old_unit = prior[-1].get("reviewed_value"), prior[-1].get("reviewed_unit")
        else:
            old_value, old_unit = snapshot.get("normalized_value"), snapshot.get("unit")
        unit = new.get("reviewed_unit")
        change = _pair(shown(old_value, old_unit), shown(new.get("reviewed_value"), unit), unit, old_unit)
        if change:
            out[event["id"]] = change
    return out


async def line_changes(db: AsyncSession, engagement_id: uuid.UUID,
                       events: Sequence[Mapping[str, Any]]) -> dict[Any, str]:
    if not events:
        return {}
    statement = text("""
        SELECT n.created_at, n.payload AS new, p.payload AS old
          FROM workpaper_items n
          LEFT JOIN workpaper_items p ON p.engagement_id = n.engagement_id AND p.kind = n.kind
               AND p.payload ->> 'line_key' = n.payload ->> 'line_key' AND p.payload ->> 'stream' = n.payload ->> 'stream'
               AND p.payload ->> 'seq' = ((n.payload ->> 'seq')::int - 1)::text
         WHERE n.engagement_id = :eid AND n.kind = 'calc_line' AND n.created_at = ANY(:times)""")
    rows = (await db.execute(statement, {"eid": engagement_id,
                                         "times": sorted({e["created_at"] for e in events})})).mappings().all()
    out: dict[Any, str] = {}
    for event in events:
        meta = event["metadata"]
        for row in rows:
            new = log._meta(row["new"])
            if row["created_at"] != event["created_at"] or new.get("target_id") != meta.get("id") \
                    or (meta.get("line_key") and new.get("line_key") != meta.get("line_key")):
                continue
            decision = (new.get("record") or {}).get("decision") or {}
            before = ((log._meta(row["old"]) if row["old"] else {}).get("record") or {}).get("decision") or {}
            if before.get("value") is None:  # the first decision keeps what the automatic value was
                basis = log._meta(decision.get("basis")) if isinstance(decision.get("basis"), str) else {}
                before = {"value": basis.get("value"), "unit": basis.get("unit")}
            unit = decision.get("unit")
            change = _pair(shown(before.get("value"), before.get("unit")), shown(decision.get("value"), unit),
                           unit, before.get("unit"))
            if change:
                out[event["id"]] = change
    return out


def _field_edits(record: Mapping[str, Any]) -> list[str | None]:
    """``old → new`` of each edit in an answer's history, oldest first (None where the history does not hold the old
    value). Today's suggestion is never used: a later read can replace it."""

    history = [h for h in record.get("history") or [] if isinstance(h, Mapping)]
    replaced = {d.get("at") for d in record.get("value_history") or [] if isinstance(d, Mapping)}
    standing: Any = None  # the value the moves so far certainly left on the answer
    out: list[str | None] = []
    for move in history:
        action = move.get("action")
        if action == "edit":
            out.append(_pair(shown(move["from"] if "from" in move else standing), shown(move.get("to"))))
            standing = move.get("to")
        elif action == "accept":
            # A box's Undo accept writes nothing here, so an Accept counts only if the next decision replaced it.
            standing = move.get("to") if move.get("at") in replaced else None
        elif action == "revert":
            standing = move.get("to") if move.get("restored") == "previous" else None
        elif action == "reject":
            standing = None
    return out


async def methodology_changes(db: AsyncSession, engagement_id: uuid.UUID,
                              events: Sequence[Mapping[str, Any]]) -> dict[Any, str]:
    fields = sorted({str(e["metadata"].get("field_id")) for e in events if e["metadata"].get("field_id")})
    if not fields:
        return {}
    items = await workpaper_item_service.get_items(db, engagement_id, "methodology", fields[:500])
    records = {str(i["item_key"]): log._meta(i["payload"]) for i in items}
    # every edit event of these answers, to know how far from the newest each one on the page is
    statement = text("""
        SELECT a.id, a.metadata ->> 'field_id' AS field FROM audit_logs a
         WHERE a.engagement_id = :eid AND a.engagement_id IS NOT NULL AND a.event_type = 'methodology_decision'
           AND a.metadata ->> 'action' = 'edit' AND a.metadata ->> 'field_id' = ANY(:fields)
         ORDER BY a.created_at DESC, a.id DESC""")
    newest: dict[str, list[Any]] = {}
    for row in (await db.execute(statement, {"eid": engagement_id, "fields": fields})).mappings():
        newest.setdefault(row["field"], []).append(row["id"])
    out: dict[Any, str] = {}
    for event in events:
        field = str(event["metadata"].get("field_id"))
        ids = newest.get(field, [])
        edits = _field_edits(records.get(field) or {})
        if event["id"] in ids and ids.index(event["id"]) < len(edits):
            change = edits[-1 - ids.index(event["id"])]
            if change:
                out[event["id"]] = change
    return out
