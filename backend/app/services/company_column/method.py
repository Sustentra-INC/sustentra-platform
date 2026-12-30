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
together, two different heat contents, two cells that could both be the value, a lower heating value anywhere on the line,
or another value than the heat content that only Sustentra's AI placed and no reviewer has accepted.

**The heat content moves a figure only once a reviewer has accepted it** (``CompanyHeat.accepted``). Until then the
company's Eq. 2 is offered beside a line that stays on Eq. 1 (``stationary.begin``).

**A line a reviewer has already decided on does not move.** With a standing decision, or once signed, it has the method its
company values showed when the first of them was made, or when a reviewer last decided on its heat content if that is later
(``in_force``), rebuilt from the add-only history. ``identify`` and
``in_force`` are pure; ``methods_of`` reads the stored rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services.calc_trace.company_method import EQ1, EQ2, EQ3, UNKNOWN, CompanyHeat, CompanyMethod
from backend.app.services.company_column import column, panel
from backend.app.services.company_column import values as cv
from backend.app.services.company_column.rules import is_lower_heating

ATTACHED = "company_methods"  # the engagement key ``attach`` puts ``{line key: CompanyMethod}`` under
LATEST = "9999"  # after every stamp


def _relevant(value_id: str) -> bool:
    return value_id.startswith(("ef.", "hhv.", "lhv.")) or value_id in (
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
    # what was accepted from a workbook that is set aside is still the reviewer's value, but no workbook shows it now
    decisions = {k: r for k, r in (state.get("decisions") or {}).items() if not ((r or {}).get("decision") or {}).get("set_aside")}
    state = {**state, "decisions": decisions}
    if any(_relevant(k) and not _stands(decisions.get(k) or {}) for k in state["located"].get("ambiguous") or {}):
        return UNKNOWN
    found: dict[str, dict[str, Any]] = {}
    accepted: list[str] = []
    refused: list[tuple[Any, Any]] = []
    for value in column.company_values(state, None, None, 0.0, levels=(cv.LINE,)):
        value_id, suggestion = str(value["id"]), value.get("suggestion") or {}
        if not _relevant(value_id):
            continue
        heat_content = value_id.startswith("hhv.")
        if value["status"] == "suggested" and suggestion.get("origin") != "rules" and not heat_content:
            return UNKNOWN
        if heat_content and value["status"] == "rejected":
            refused.append((suggestion.get("value"), suggestion.get("unit")))
        said = panel.stated(value)
        if said is None:
            continue
        if value_id.startswith("lhv.") or is_lower_heating(said["unit"]):
            return UNKNOWN  # a lower heating value is not used, nor a factor or an energy on that basis
        found[value_id] = said
        if heat_content and value["status"] != "suggested":
            accepted.append(value_id)
    for value_id in [k for k, v in found.items() if k.startswith("hhv.") and k not in accepted
                     and (v["value"], v["unit"]) in refused]:
        del found[value_id]  # the same heat content on another record of the line: rejected with it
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
        if said["value"] <= 0 or not said["unit"] or _dimension(_per(said["unit"])) != measured \
                or column.heat_mmbtu(said["value"], str(said["unit"]), str(unit)) is None:
            return UNKNOWN  # no unit printed, one that is not converted ("MBtu"), or a ton that could be two
        value_id = next(iter(accepted or sorted((k for k in found if k.startswith("hhv.")), key=cv.order_key)))
        heat = CompanyHeat(said["value"], str(said["unit"]), tuple(sorted((found[value_id]["source"] or {}).items())),
                           value_id, bool(accepted))
    used = panel.used_activity(found)
    used_unit = fuel_units.canonical_unit(str(used["unit"] or "")) if used else None
    return CompanyMethod(known=True, equations=equations, heat=heat, activity_unit=used_unit)


def _moved_at(record: Mapping[str, Any]) -> str:
    """When this state of a stream was written: a workbook read, or a reviewer's move."""

    moves = record.get("history") or []
    last = moves[-1].get("at") if moves and isinstance(moves[-1], Mapping) else None
    return str(record.get("located_at") or last or (record.get("decision") or {}).get("at") or "")


def _stands(record: Mapping[str, Any]) -> bool:
    decision = record.get("decision")
    return isinstance(decision, Mapping) and decision.get("status") not in (None, "pending")


def _decided_since(record: Mapping[str, Any]) -> str | None:
    """Since when a decision has stood on a field without a break; None when none stands. A decision taken back in full
    is not one: what was decided after it counts from then."""

    if not _stands(record):
        return None
    since: str | None = None
    for move in record.get("history") or []:
        if not isinstance(move, Mapping) or not move.get("at"):
            continue
        if move.get("action") == "revert" and move.get("restored") != "previous":
            since = None  # back to what was detected, or to nothing
        elif since is None:
            since = str(move["at"])
    return since or str((record.get("decision") or {}).get("at") or "")


def _as_of(events: Iterable[Mapping[str, Any]], until: str) -> list[Mapping[str, Any]]:
    """The state each stream of the add-only history was in at ``until`` (UTC stamps of one format)."""

    out: dict[tuple[str, str], Mapping[str, Any]] = {}
    for event in sorted(events, key=lambda e: int(e.get("seq") or 0)):
        at = _moved_at(event.get("record") or {})
        if at and at <= until:
            out[(str(event.get("line_key")), str(event.get("target_id")))] = event
    return list(out.values())


def in_force(company_events: Iterable[Mapping[str, Any]], line_events: Iterable[Mapping[str, Any]],
             signed: Mapping[str, str]) -> dict[str, CompanyMethod]:
    """``{line key: its method}`` for the lines whose company method is known. ``company_events``: every one ever stored,
    not only the current ones. ``signed``: line key -> since when it is signed (a cancelled signature is not one).

    A line that was decided on or signed has the method its company values showed at the first of those: the workbook as
    it was read then and the company values as they were decided then, each by its own time. A later read, and a decision on
    any other company value, does not reach it. **A reviewer's own move on the heat content does** (accept, edit, reject or
    revert): it says what the line is to be worked with, so the line has the method as it stood at the latest such move."""

    first = dict(signed)
    for event in line_events:
        key, at = str(event.get("line_key")), _decided_since(event.get("record") or {})
        if at is not None:
            first[key] = min(first.get(key, at), at)
    by_key: dict[str, list[Mapping[str, Any]]] = {}
    for event in company_events:
        by_key.setdefault(str(event.get("line_key")), []).append(event)
    out: dict[str, CompanyMethod] = {}
    for key, events in by_key.items():
        if key == cv.ENGAGEMENT_KEY:
            continue
        read = (column.by_line(_as_of(events, LATEST)).get(key) or {}).get("located") or {}
        if int(read.get("reader") or 0) < column.HEAT_READER:
            continue  # not read again yet: what it calls a higher heating value may be a lower one
        now = _method_at(key, events, LATEST)
        method = now
        if key in first:
            moves = [_moved_at(e.get("record") or {}) for e in events if str(e.get("target_id")).startswith("hhv.")]
            method = _method_at(key, events, max([first[key], *moves]))
            if method.heat is not None and not method.heat.accepted:  # still there to accept: as the workbook has it now
                waits = now.heat is not None and not now.heat.accepted
                method = replace(method, heat=now.heat if waits else method.heat, offers=waits)
        if method.known:
            out[key] = method
    return out


def _method_at(key: str, events: Iterable[Mapping[str, Any]], until: str) -> CompanyMethod:
    state = column.by_line(_as_of(events, until)).get(key)
    return identify(_confirmed(state, column.higher_cells(events))) if state else UNKNOWN


def _confirmed(state: Mapping[str, Any], higher: set[tuple[str, str, str]]) -> Mapping[str, Any]:
    """The state without the decisions on a heat content in a cell its own workbook does not show as a higher one: they
    move nothing. What the latest read found there is only offered. Nothing stored is changed."""

    out = {vid for vid, record in (state.get("decisions") or {}).items() if vid.startswith("hhv.")
           and _stands(record) and record["decision"].get("status") != "rejected"
           and (cell := column.decided_cell(record)) is not None and cell not in higher}
    if not out:
        return state
    return {**state, "decisions": {k: v for k, v in state["decisions"].items() if k not in out}}


def moving(methods: Mapping[str, CompanyMethod]) -> dict[str, CompanyMethod]:
    """Those that move a recomputed figure: a gas on Eq. 2 with a heat content a reviewer accepted. The company's Eq. 3
    does not by itself: it needs the carbon content a reviewer decided on the line, which a sign-off counts already."""

    return {key: m for key, m in methods.items() if m.heat is not None and m.heat.accepted and any(
        m.equation(gas) == EQ2 for gas in cv.GASES)}


async def methods_of(db: Any, engagement_id: uuid.UUID, company_events: list[dict[str, Any]],
                     line_events: list[dict[str, Any]] | None, set_aside: Mapping[str, str]) -> dict[str, CompanyMethod]:
    """``in_force`` from the stored rows. ``company_events``: the current ones; without any, nothing more is read.
    ``set_aside``: the documents that no longer count; a workbook among them shows no method, on a signed line either, as
    withdrawn evidence no longer counts on one."""

    from backend.app.services import calc_line_review

    if not company_events:
        return {}
    history = await calc_line_review.company_events(db, engagement_id)
    if line_events is None:
        line_events = await calc_line_review.current(db, engagement_id)
    signed = await calc_line_review.signed_since(db, engagement_id)
    return in_force(column.counted(history, set_aside), line_events, signed)
