"""PRO-97: the system calculation lines of a fuel or energy type become one Company-wide line.

1. ``workpaper_items`` takes a new kind, ``line_plan`` (what Sustentra's AI read about the company's split: locations,
   stated totals and the check; settings are returned by GET engagement, so they cannot hold it).
2. A reviewer's document moves (``placements`` of a ``document`` item) that name an old system facility line now name
   that Level 2's company line. Without this the documents would fall to Unassigned supporting evidence and stop
   counting. Lines a reviewer made, lines of a stored plan, Setup vehicle group lines (they stay while Setup has the
   groups) and the lines still listed per facility (biogenic burned on site, steam, heat, cooling) are left as they are.
   The note of who put the document there is kept and marked as that person's pick, so a fuel type a single-fuel line
   gave the record is not lost. A move out of a General or unassigned folder is marked so that it still applies once
   the record has its company line.

Nothing is deleted: the earlier moves are kept beside the new ones (``before0062``). The downgrade puts them back where
the document has not been moved since, and is refused while any ``line_plan`` row exists. Deploy order is migrate, then
swap containers. Sign-offs that depend on a rewritten document become stale, since its figures may change.

Revision ID: 0062_company_wide_lines
Revises: 0061_ai_read_progress_ai_first
Create Date: 2026-12-27
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0062_company_wide_lines"
# Re-point when another PR lands first: the head of staging when this was written.
down_revision: str | None = "0061_ai_read_progress_ai_first"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("ask", "finding", "examination", "document", "methodology", "calc_line", "consolidation_map",
             "quality_resolution")
NEW_KINDS = (*OLD_KINDS, "line_plan")
BEFORE = "before0062"
# anchors that are no facility's: a named line, a group of the company's split, a Setup vehicle group
_NOT_SYSTEM = ("own-", "custom-", "country-", "entity-", "grid-", "vgrp-", "vg-", "vgid-")


def company_key(key: str, kept: set[str], planned: set[str]) -> str:
    """The company line an old system line's documents go to, or ``key`` when it is not one. Frozen here: a migration
    must not change when the app does."""

    parts = key.split(":")
    if len(parts) != 4:
        return key
    scope, category, level2, anchor = parts
    if key in kept or anchor == "company" or anchor.startswith(_NOT_SYSTEM) or f"{category}:{level2}" in planned:
        return key
    if category == "purchased_energy":
        if level2 != "electricity":
            return key
    elif category not in ("stationary", "mobile", "fugitive", "process"):  # biogenic stays per facility
        return key
    return f"{scope}:{category}:{level2}:company"


def kept_and_planned(settings: Any) -> tuple[set[str], set[str]]:
    """The keys of the reviewers' own lines (made or deleted), and the Level 2s a stored plan splits."""

    settings = settings if isinstance(settings, dict) else {}
    lines = settings.get("evidenceLines")
    kept = {str(line.get("key")) for line in lines if isinstance(line, dict)} if isinstance(lines, list) else set()
    retired = settings.get("retiredLineKeys")
    kept |= {key for key in retired if isinstance(key, str)} if isinstance(retired, list) else set()
    plan = settings.get("calculationLines")
    levels = plan.get("levels") if isinstance(plan, dict) else None
    return kept, set(levels) if isinstance(levels, dict) else set()


def rewritten(payload: dict[str, Any], kept: set[str], planned: set[str]) -> dict[str, Any] | None:
    """A document item's payload with its moves on the new keys; None when no move names an old system line."""

    moves = payload.get("placements")
    if not isinstance(moves, list):
        return None
    new: list[Any] = []
    picked: list[str] = []
    changed = False
    for move in moves:
        source, target = (move.get("from"), move.get("to")) if isinstance(move, dict) else (None, None)
        if not isinstance(source, str) or not isinstance(target, str):
            new.append(move)
            continue
        source_now, target_now = company_key(source, kept, planned), company_key(target, kept, planned)
        no_line = source == "supporting:unassigned" or source.endswith(":general")
        if no_line:
            move = {**move, "fromNoLine": True}
        changed = changed or no_line or (source_now, target_now) != (source, target)
        if target_now != target:
            picked.append(target_now)
        if source_now != target_now or source == target:
            new.append({**move, "from": source_now, "to": target_now})
    if not changed:
        return None
    noted = payload.get("placedOn")
    notes = {company_key(str(key), kept, planned): note
             for key, note in (noted.items() if isinstance(noted, dict) else [])}
    for key in picked:  # the person put it on this line, also where the line is now the one the system would choose
        notes[key] = {**(notes[key] if isinstance(notes.get(key), dict) else {}), "picked": True}
    if not new and picked:  # an empty chain reads as "placed by the system": one move in place keeps the pick
        new = [{"from": picked[-1], "to": picked[-1]}]
    out = {**payload, "placements": new, BEFORE: {
        "placements": moves, "placedOn": noted, "wrote": new}}
    if notes:
        out["placedOn"] = notes
    return out


def _check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{k}'" for k in kinds) + ")"


def _rows(where: str) -> Any:
    return op.get_bind().execute(sa.text(
        "SELECT w.id, w.payload, e.settings FROM workpaper_items w JOIN engagements e ON e.id = w.engagement_id "
        f"WHERE w.kind = 'document' AND {where}")).all()


def _save(item_id: Any, payload: dict[str, Any]) -> None:
    op.get_bind().execute(sa.text("UPDATE workpaper_items SET payload = CAST(:payload AS jsonb) WHERE id = :id"),
                          {"payload": json.dumps(payload), "id": item_id})


def upgrade() -> None:
    op.execute("LOCK TABLE workpaper_items IN EXCLUSIVE MODE")  # no save from the old app lands between read and write
    op.drop_constraint("ck_workpaper_items_kind", "workpaper_items", type_="check")
    op.create_check_constraint("ck_workpaper_items_kind", "workpaper_items", _check(NEW_KINDS))
    # FORCE ROW LEVEL SECURITY applies to the owner too: without the provider flag no row would be seen.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    for item_id, payload, settings in _rows("jsonb_typeof(w.payload -> 'placements') = 'array'"):
        found = rewritten(payload, *kept_and_planned(settings))
        if found is not None:
            _save(item_id, found)
    op.execute("SELECT set_config('app.is_provider', '', true)")


def downgrade() -> None:
    op.execute("LOCK TABLE workpaper_items IN EXCLUSIVE MODE")
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    found = op.get_bind().exec_driver_sql("SELECT count(*) FROM workpaper_items WHERE kind = 'line_plan'").scalar_one()
    if found:
        raise RuntimeError(
            f"Refusing to downgrade 0062_company_wide_lines: {found} line_plan row(s) exist in workpaper_items and the "
            "older schema cannot hold them. Export or remove them deliberately first.")
    for item_id, payload, _settings in _rows(f"w.payload -> '{BEFORE}' IS NOT NULL"):
        before = payload.pop(BEFORE)
        if payload.get("placements") == before["wrote"]:  # not moved since: put the earlier moves back
            payload["placements"] = before["placements"]
            if before["placedOn"] is None:
                payload.pop("placedOn", None)
            else:
                payload["placedOn"] = before["placedOn"]
        _save(item_id, payload)
    op.execute("SELECT set_config('app.is_provider', '', true)")
    op.drop_constraint("ck_workpaper_items_kind", "workpaper_items", type_="check")
    op.create_check_constraint("ck_workpaper_items_kind", "workpaper_items", _check(OLD_KINDS))
