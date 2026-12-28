"""The company's calculation method for a stationary line, read from the values its workbook gives (Claire's panel spec, 24
Dec: "Equation (per gas) ... default: company's method, as identified by the system"; "Heat content ... same as company
value"; the Step 2 conversion from the unit the company's equation uses).

``identify`` answers only when the workbook leaves no doubt, from the units of its own cells:

* each gas's factor is per the unit its activity data is in, or per energy where that is energy: **Eq. 1**. With no heat
  content in the workbook the company used Eq. 1 (Claire, 30 Nov);
* a factor per unit of energy beside one heat content, on a fuel measured by volume or mass: **Eq. 2**, with that heat
  content. It is the workbook's cell or nothing: never the emission factor source's typical one in the company's name;
* a carbon content in place of the CO2 factor: **Eq. 3** for CO2.

Anything else is unknown, and the line is worked as it always was: a gas with no factor found, units that do not fit
together, two different heat contents, two cells that could both be the value, or a value only Sustentra's AI placed that
no reviewer has accepted (its cell holds the number, but what the number is has not been checked).

**A line a reviewer has already decided on does not move.** Each read says since when it says what it does
(``EARLIER``, ``since``); a line with a standing decision, or that was ever signed, keeps the method that was known when the
first of them was made (none: as it was). Pure: no I/O; ``api``-side ``attach`` reads the stored rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import text

from backend.app.domain import fuel_units
from backend.app.services.calc_trace.company_method import EQ1, EQ2, EQ3, UNKNOWN, CompanyHeat, CompanyMethod
from backend.app.services.company_column import column, panel
from backend.app.services.company_column import values as cv

ATTACHED = "company_methods"  # the engagement key ``attach`` puts ``{line key: CompanyMethod}`` under
SINCE, EARLIER = "method_since", "method_earlier"  # on a located record
MAX_EARLIER = 10


def _relevant(value_id: str) -> bool:
    return value_id.startswith(("ef.", "hhv.")) or value_id in (
        "carbon_content", "unit_conversion", "activity.total", "activity.converted")


def _per(unit: Any) -> str | None:
    """The canonical unit a rate is per: "kg/MMBtu" -> "MMBtu"."""

    parts = str(unit or "").split("/", 1) if "/" in str(unit or "") else str(unit or "").split(" per ", 1)
    return fuel_units.canonical_unit(parts[1]) or fuel_units.find_unit(parts[1]) if len(parts) == 2 else None


def _dimension(unit: str | None) -> str | None:
    try:
        return fuel_units.dimension_of(unit) if unit else None
    except fuel_units.UnitError:
        return None


def identify(state: Mapping[str, Any]) -> CompanyMethod:
    """The method the line's company values show (``column.by_line``'s ``{"located", "decisions"}``), else ``UNKNOWN``."""

    if not state.get("located"):
        return UNKNOWN
    decisions = state.get("decisions") or {}
    if any(_relevant(k) and _decided_at(decisions.get(k) or {}) is None for k in state["located"].get("ambiguous") or {}):
        return UNKNOWN
    found: dict[str, dict[str, Any]] = {}
    for value in column.company_values(state, None, None, 0.0, levels=(cv.LINE,)):
        value_id = str(value["id"])
        if not _relevant(value_id):
            continue
        unchecked = value["status"] == "suggested" and (value.get("suggestion") or {}).get("origin") != "rules"
        if unchecked:
            return UNKNOWN
        said = panel.stated(value)
        if said is not None:
            found[value_id] = said
    total = found.get("activity.total")
    unit = fuel_units.canonical_unit(str(total["unit"] or "")) if total else None
    measured = _dimension(unit)
    if measured is None:
        return UNKNOWN
    energy = measured == fuel_units.ENERGY
    heats = panel.heat_contents(found)
    if heats and (energy or any((h["value"], h["unit"]) != (heats[0]["value"], heats[0]["unit"]) for h in heats)):
        return UNKNOWN
    carbon = found.get("carbon_content")
    if carbon is not None and "ef.CO2" in found:
        return UNKNOWN
    equations: dict[str, str] = {}
    for gas in cv.GASES:
        if gas == "CO2" and carbon is not None:
            equations[gas] = EQ3
            continue
        factor = found.get(f"ef.{gas}")
        per = _dimension(_per(factor["unit"])) if factor else None
        if per is not None and per == measured:
            equations[gas] = EQ1
        elif per == fuel_units.ENERGY and heats:
            equations[gas] = EQ2
        else:
            return UNKNOWN
    heat = None
    if EQ2 in equations.values():
        said = heats[0]
        if said["value"] <= 0 or not said["unit"] or _dimension(_per(said["unit"])) != measured:
            return UNKNOWN
        heat = CompanyHeat(said["value"], str(said["unit"]), tuple(sorted((said["source"] or {}).items())))
    used = panel.used_activity(found)
    used_unit = fuel_units.canonical_unit(str(used["unit"] or "")) if used else None
    return CompanyMethod(known=True, equations=equations, heat=heat, activity_unit=used_unit)


def _said(record: Mapping[str, Any]) -> dict[str, Any]:
    """The part of a located record the method is read from, as stored on a later one."""

    return {"document_id": record.get("document_id"), "file_name": record.get("file_name"),
            "found": {k: v for k, v in (record.get("found") or {}).items() if _relevant(k)},
            "ambiguous": {k: v for k, v in (record.get("ambiguous") or {}).items() if _relevant(k)}}


def carry(before: Mapping[str, Any] | None, record: dict[str, Any]) -> dict[str, Any]:
    """The located record with since when the workbook has shown its method, and the ones an earlier read showed."""

    record[SINCE] = record.get("located_at")
    if not before:
        return record
    since = before.get(SINCE) or before.get("located_at")
    earlier = list(before.get(EARLIER) or [])
    if identify({"located": before}) == identify({"located": record}):
        record[SINCE] = since
    else:
        earlier = [*earlier, {**_said(before), SINCE: since}][-MAX_EARLIER:]
    if earlier:
        record[EARLIER] = earlier
    return record


def _decided_at(record: Mapping[str, Any]) -> str | None:
    """When a standing decision was first made; None when none stands."""

    decision = record.get("decision")
    if not isinstance(decision, Mapping) or decision.get("status") in (None, "pending"):
        return None
    moves = [str(m["at"]) for m in record.get("history") or [] if isinstance(m, Mapping) and m.get("at")]
    return min([*moves, *([str(decision["at"])] if decision.get("at") else [])], default="")


def _in_force(state: Mapping[str, Any], first: str | None) -> CompanyMethod:
    """The method on the line: today's, or the one known when the line was first decided on (``first``)."""

    now = identify(state)
    if first is None:
        return now
    located = state.get("located") or {}
    reads = [*(located.get(EARLIER) or []), {**located, SINCE: located.get(SINCE) or located.get("located_at")}]
    timeline = [(str(read.get(SINCE) or ""), identify({"located": read})) for read in reads]
    moved = [at for value_id, record in (state.get("decisions") or {}).items() if _relevant(value_id)
             if (at := str(((record or {}).get("decision") or {}).get("at") or ""))]
    if moved:  # a reviewer decided on the company's own values since
        timeline.append((max([timeline[-1][0], *moved]), now))
    known = UNKNOWN
    for since, found in timeline:
        if since and since <= first:  # both are UTC stamps of one format
            known = found
    return known


def in_force(company_events: Iterable[Mapping[str, Any]], line_events: Iterable[Mapping[str, Any]],
             signed: Mapping[str, str]) -> dict[str, CompanyMethod]:
    """``{line key: its method}`` for the lines whose company method is known. ``signed``: line key -> when it was first
    signed."""

    first = dict(signed)
    for event in line_events:
        key, at = str(event.get("line_key")), _decided_at(event.get("record") or {})
        if at is not None:
            first[key] = min(first.get(key, at), at)
    out: dict[str, CompanyMethod] = {}
    for key, state in column.by_line(company_events).items():
        if key == cv.ENGAGEMENT_KEY:
            continue
        method = _in_force(state, first.get(key))
        if method.known:
            out[key] = method
    return out


def moving(methods: Mapping[str, CompanyMethod]) -> dict[str, CompanyMethod]:
    """Those that can move a recomputed figure: a gas on another equation than the Eq. 1 every line starts from."""

    return {key: m for key, m in methods.items() if any(m.equation(gas) != EQ1 for gas in cv.GASES)}


async def methods_of(db: Any, engagement_id: uuid.UUID, company_events: list[dict[str, Any]],
                     line_events: list[dict[str, Any]] | None = None) -> dict[str, CompanyMethod]:
    """``in_force`` from the stored rows. Nothing more is read while no workbook shows a method that moves a figure."""

    from backend.app.services import calc_line_review

    if not moving({k: identify(read) for k, state in column.by_line(company_events).items()
                   for read in _reads(state)}):
        return in_force(company_events, line_events or [], {})
    if line_events is None:
        line_events = await calc_line_review.current(db, engagement_id)
    rows = await db.execute(text(
        "SELECT target_key, min(at) AS at FROM engagement_signoffs "
        "WHERE engagement_id = :eid AND target_type = 'calc_line' AND action = 'signed' GROUP BY target_key"),
        {"eid": engagement_id})
    from backend.app.services.request_service import stamp

    return in_force(company_events, line_events, {str(r["target_key"]): stamp(r["at"]) for r in rows.mappings()})


def _reads(state: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [state, *({"located": read} for read in (state.get("located") or {}).get(EARLIER) or [])]
