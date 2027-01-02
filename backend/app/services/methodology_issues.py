"""Issues on the Methodology review rows (Claire, 9 Dec): the red box on an emission factor row or a GWP row.

Two issues exist. Pure functions: nothing here reads or writes the database, and nothing here changes a number.

``mismatch``
    The emission factor values read from the company's workbook do not match the source the company states, or its GWP
    values do not match the AR it states (Claire, 9 Dec; 24 Dec).
    * A Scope 1 emission factor row (``factor:scope1:*``): the row's database (the company's words, from its summary
      documents, or the listed source picked on the row) against each CH4, N2O and CO2 factor the company column found
      on a stationary line (``ef.{gas}``), for that line's fuel, in the source's own values. The workbook need not name a
      source. A factor differs when it is more than ``FACTOR_TOLERANCE`` away. Only like is compared with like: the
      unit's mass and quantity are converted with the fixed tables (``fuel_units``), never with a heat content; where the
      source publishes a per-unit factor, that factor or its own per-MMBtu factor times its own heat content will do.
      A figure also matches when the source's, rounded to the significant digits the workbook writes, equals it.
      With several Scope 1 rows, a factor is held against a row only when every other stated row can compare it and
      differs too. A factor whose mass (or which ton) the workbook does not print is not compared.
      Nothing is raised with no workbook values, no stated source, a source that is not loaded in our database, or
      nothing comparable (no fuel, gas or unit in common; a value with no unit). Scope 2 rows (electricity, steam) are
      never compared: no electricity factor is read from a workbook.
    * A GWP row (``gwp``, ``gwp:*``) whose use is general (``methodology_gwp.use_of``): rows limited to refrigerants,
      or embedded in third-party factors, are not compared. The row's set against the set the workbook's own GWP values
      are: CH4 25 and N2O 298 is AR4, 28 and 265 is AR5, 27 (or 29.8, fossil) and 273 is AR6. Mixed values (28 with
      298, or 34 with 298) say nothing: Claire's open question 15.

``not_100_year``
    A GWP row with a 20-year or a 500-year time horizon. "Not stated" raises nothing.

Resolve. An issue has a fingerprint (what it compares). One ``resolve`` clears every open issue of the row: it stores
``{code, fingerprint, by, at, note?}`` for each as an event of the field's history, and keeps the latest of each code on
the record (``resolutions``), so the 50-event history cap cannot reopen it. An issue is resolved while a resolution with
its code and its current fingerprint is there. Change the row, or the workbook value, and the fingerprint changes: the
issue is open again. The calculation never
reads a resolution: Resolve clears the red box, and the verifier still clicks Accept.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Context, Decimal
from typing import Any

from backend.app.domain import fuel_units
from backend.app.reference.emission_factor_loader import EmissionFactorNotFoundError, emission_factor_source, fuel_key
from backend.app.services import ef_source, methodology_gwp, review_field
from backend.app.services.calculation_lines import slug
from backend.app.services.company_column.values import ENGAGEMENT_KEY, GASES
from backend.app.services.request_service import Actor, stamp

MISMATCH, NOT_100_YEAR = "mismatch", "not_100_year"
# How far (as a share of the database's factor) a workbook factor may be from it and still be the same figure rounded.
FACTOR_TOLERANCE = 0.005
_QUOTED_FACTORS = 3  # differing factors a message spells out
RESOLVE_ACTION = "resolve"  # the history event
MAX_NOTE = review_field.MAX_REASON
_FACTOR_PREFIX = f"{ef_source.ROW_PREFIX['s1']}:"  # Scope 1 only: the workbook is the stationary combustion workbook
RESOLUTIONS = "resolutions"  # the record's latest resolution per issue code
_GWP_ID = "gwp"
_BAD_HORIZONS = ("20-year", "500-year")
_MAX_WORDS = 120  # a quoted word run in a message

# What each GWP value is, per gas (IPCC AR4, AR5, AR6; AR6 methane 27 is non-fossil, 29.8 fossil).
_GWP_SET_OF: dict[str, dict[float, str]] = {
    "CH4": {25.0: "AR4", 28.0: "AR5", 27.0: "AR6", 29.8: "AR6"},
    "N2O": {298.0: "AR4", 265.0: "AR5", 273.0: "AR6"},
}

_FUEL_CATEGORIES = ("stationary", "biogenic")  # the line keys a stationary workbook value can be stored under
# The mass a factor is in, in kilograms.
_MASS_KG = {"g": 0.001, "kg": 1.0, "t": 1000.0, "lb": 0.45359237}
_EPA_UNIT = {"short ton": "short_ton", "scf": "scf", "gallon": "gal"}


@dataclass(frozen=True)
class Issue:
    code: str
    message: str
    fingerprint: str


# --- what a row holds and what the workbook says ------------------------------------------------------------------

def has_issues(field_id: str) -> bool:
    """Only the Scope 1 emission factor rows and the GWP rows can have an issue."""

    return field_id.startswith(_FACTOR_PREFIX) or field_id == _GWP_ID or field_id.startswith(f"{_GWP_ID}:")


def current_value(record: Mapping[str, Any]) -> Any:
    """The value a row stands for now: the decision's (accepted, edited, or what an added row holds), else the
    suggestion's. A rejected or removed row stands for nothing."""

    if record.get("removed"):
        return None
    decision = record.get("decision")
    if isinstance(decision, Mapping):
        if decision.get("status") == review_field.REJECTED:
            return None
        if decision.get("value") is not None:
            return decision["value"]
    suggestion = record.get("suggestion")
    return suggestion.get("value") if isinstance(suggestion, Mapping) else None


def _workbook_value(state: Mapping[str, Any] | None, value_id: str) -> tuple[Any, Any]:
    """(value, unit) of one company value: the reviewer's accepted or edited one, else what the locator found. (None,
    None) for a rejected value or none found."""

    if not state:
        return None, None
    found = ((state.get("located") or {}).get("found") or {}).get(value_id)
    found = found if isinstance(found, Mapping) else {}
    record = (state.get("decisions") or {}).get(value_id)
    decision = record.get("decision") if isinstance(record, Mapping) else None
    # a unit with a part the workbook does not print is no unit; accepting a value does not print it either
    unit = None if found.get("unit_assumed") else found.get("unit")
    if isinstance(decision, Mapping) and decision.get("set_aside"):
        return None, None  # read in a workbook that was withdrawn or replaced since
    if isinstance(decision, Mapping):
        status = decision.get("status")
        if status == review_field.EDITED:
            return decision.get("value"), decision.get("unit") or unit
        if status == review_field.ACCEPTED:
            return decision.get("value"), None if found.get("unit_assumed") else decision.get("unit") or unit
        if status == review_field.REJECTED:
            return None, None
    return found.get("value"), unit


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _fuel_of_line(line_key: str) -> str | None:
    """The reference fuel a calculation line key names (``s1:stationary:natural-gas:...``), or None."""

    parts = line_key.split(":")
    if len(parts) < 4 or parts[1] not in _FUEL_CATEGORIES:
        return None
    names = emission_factor_source(ef_source.DEFAULT_SOURCE_ID).stationary_fuel_types()
    return next((name for name in names if slug(name) == parts[2]), None)


def workbook_facts(states: Mapping[str, Mapping[str, Any]] | None) -> dict[str, Any]:
    """What the company's workbook holds that a statement can be compared with, from the company column's state
    (``company_column.column.by_line(...)``: per line and engagement-wide):
    ``{"factors": [{fuel, gas, value, unit}], "gwp": {"CH4": number, "N2O": number}}``. A factor with no unit is left
    out: it cannot be compared."""

    states = states or {}
    factors: list[dict[str, Any]] = []
    for line_key in sorted(states):
        fuel = _fuel_of_line(line_key)
        if fuel is None:
            continue
        for gas in GASES:
            value, unit = _workbook_value(states[line_key], f"ef.{gas}")
            number = _number(value)
            if number is not None and isinstance(unit, str) and unit.strip():
                factors.append({"fuel": fuel, "gas": gas, "value": number, "unit": unit.strip()})
    gwp: dict[str, float] = {}
    for gas in _GWP_SET_OF:
        number = _number(_workbook_value(states.get(ENGAGEMENT_KEY), f"gwp.{gas}")[0])
        if number is not None:
            gwp[gas] = number
    return {"factors": factors, "gwp": gwp}


# --- the two comparisons ------------------------------------------------------------------------------------------------

def _clip(words: str) -> str:
    return words if len(words) <= _MAX_WORDS else words[:_MAX_WORDS - 1].rstrip() + "…"


def _fingerprint(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _database_values(source_id: str, fuel: str, gas: str, unit: str) -> tuple[float, list[float]] | None:
    """How to compare a workbook factor in ``unit`` ("kg/MMBtu", "g/gal") with ``source_id``: (what one of the workbook's
    unit is in the source's unit, the source's figures in that unit), or None when they cannot be compared. The first
    figure is the one the source prints."""

    mass, _, per = unit.partition("/")
    mass_kg = _MASS_KG.get(mass.strip().lower())
    per_unit = fuel_units.canonical_unit(per)
    # "ton" alone is short or metric: not said, never assumed
    if mass_kg is None or per_unit is None or per.strip().lower() in ("ton", "tons"):
        return None
    try:
        row = emission_factor_source(source_id).stationary_fuel_by_key(fuel_key(fuel))
    except EmissionFactorNotFoundError:
        return None
    per_mmbtu_key, per_unit_key = ef_source.GAS_KEYS[gas]
    also: list[float] = []  # other figures of the source that are the same factor
    per_energy = (row.get("per_energy") or {}).get(per_mmbtu_key)
    try:
        if fuel_units.dimension_of(per_unit) == fuel_units.ENERGY:
            key, base, printed = per_mmbtu_key, "MMBtu", per_energy
        else:
            table = row.get("per_unit") or {}
            base = _EPA_UNIT.get(str(table.get("unit")), "")
            key, printed = per_unit_key, table.get(per_unit_key)
            heat = row.get("heat_content_hhv") or {}
            # the source's own per-MMBtu figure times its own heat content: the same factor, with less rounding
            if per_energy is not None and heat.get("value") \
                    and _EPA_UNIT.get(str(heat.get("unit", "")).split(" per ", 1)[-1]) == base:
                in_key_mass = _MASS_KG[per_mmbtu_key.split("_")[1]] / _MASS_KG[per_unit_key.split("_")[1]]
                also.append(float(per_energy) * in_key_mass * float(heat["value"]))
        if printed is None:
            return None
        quantity = fuel_units.convert_exact(1, per_unit, base)  # how much of the source's unit one workbook unit is
    except fuel_units.UnitError:
        return None
    return mass_kg / _MASS_KG[key.split("_")[1]] / quantity, [float(printed), *also]


def _compare(source_id: str, factor: Mapping[str, Any]) -> tuple[bool, float] | None:
    """(it matches, the source's printed figure in the workbook's unit), or None when they cannot be compared."""

    found = _database_values(source_id, factor["fuel"], factor["gas"], factor["unit"])
    if found is None:
        return None
    scale, figures = found
    mine = factor["value"] * scale
    matches = any(abs(mine - f) <= abs(f) * FACTOR_TOLERANCE + 1e-12 or _rounds_to(f / scale, factor["value"])
                  for f in figures)
    return matches, figures[0] / scale


MIN_SIGNIFICANT_DIGITS = 2


def _rounds_to(figure: float, value: float) -> bool:
    """True when ``figure``, rounded to the significant digits ``value`` is written with (at least
    ``MIN_SIGNIFICANT_DIGITS``, since a stored number loses its trailing zeros), is ``value``."""

    written = Decimal(repr(value)).normalize()
    if not written:
        return False
    context = Context(prec=max(MIN_SIGNIFICANT_DIGITS, len(written.as_tuple().digits)), rounding=ROUND_HALF_UP)
    return context.plus(Decimal(f"{figure:.12g}")) == written


def _factor_issues(value: Any, facts: Mapping[str, Any], others: Iterable[Any] = ()) -> list[Issue]:
    """``others``: the values of the other Scope 1 rows. A workbook factor another row's source explains is not held
    against this row, and neither is one another row's source cannot be compared with."""

    source_id = ef_source.source_of_row(value)
    factors = facts.get("factors") or []
    if source_id is None or not ef_source.is_available(source_id) or not factors:
        return []
    # the other stated rows' sources; None for one whose values are not loaded ("can't tell" for every factor)
    other_ids: list[str | None] = []
    for other in others:
        if ef_source.states_a_source(other):
            other_id = ef_source.source_of_row(other)
            other_ids.append(other_id if other_id is not None and ef_source.is_available(other_id) else None)
    differing: dict[tuple[str, str, str, float], float] = {}
    for factor in factors:
        compared = _compare(source_id, factor)
        if compared is None or compared[0]:
            continue
        # held against this row only when every other stated row can compare it and differs too
        if any(o is None or (found := _compare(o, factor)) is None or found[0] for o in other_ids):
            continue
        differing[(factor["fuel"], factor["gas"], factor["unit"], factor["value"])] = compared[1]
    if not differing:
        return []
    ordered = sorted(differing)
    quoted = [f"{fuel} {gas} {number:g} {unit} (database {differing[(fuel, gas, unit, number)]:g})"
              for fuel, gas, unit, number in ordered[:_QUOTED_FACTORS]]
    if len(ordered) > _QUOTED_FACTORS:
        quoted.append(f"{len(ordered) - _QUOTED_FACTORS} more")
    message = (f"The company's statement names '{_clip(ef_source.label_of(source_id))}', but emission factors in its "
               f"workbook don't match it: {'; '.join(quoted)}.")
    return [Issue(MISMATCH, message, _fingerprint(MISMATCH, source_id, ordered))]


def implied_set(gwp: Mapping[str, float]) -> str | None:
    """The AR the workbook's GWP values are, when every value it gives is one set's and they all agree."""

    sets = set()
    for gas, value in gwp.items():
        found = _GWP_SET_OF.get(gas, {}).get(round(float(value), 4))
        if found is None:
            return None  # a value no set has: nothing can be said
        sets.add(found)
    return next(iter(sets)) if len(sets) == 1 else None


def _gwp_issues(value: Any, facts: Mapping[str, Any]) -> list[Issue]:
    if not isinstance(value, Mapping):
        return []
    issues: list[Issue] = []
    horizon, gwp_set = value.get("horizon"), value.get("set")
    if horizon in _BAD_HORIZONS:
        issues.append(Issue(NOT_100_YEAR, f"The time horizon is {horizon}. Sustentra calculates with 100-year GWP "
                                          "values only.", _fingerprint(NOT_100_YEAR, horizon)))
    gwp = facts.get("gwp") or {}
    general = methodology_gwp.use_of(value.get("applies_to")) == methodology_gwp.GENERAL
    implied = implied_set(gwp) if gwp and general else None
    if implied is not None and isinstance(gwp_set, str) and gwp_set in ("AR4", "AR5", "AR6") and gwp_set != implied:
        values = ", ".join(f"{gas} {gwp[gas]:g}" for gas in _GWP_SET_OF if gas in gwp)
        issues.append(Issue(MISMATCH, f"The company's statement names {gwp_set}, but the GWP values in its workbook "
                                      f"({values}) are {implied}. Check which AR the company used.",
                            _fingerprint(MISMATCH, gwp_set, implied, sorted(gwp.items()))))
    return issues


def issues_of(field_id: str, record: Mapping[str, Any], facts: Mapping[str, Any] | None,
              stored: Mapping[str, Mapping[str, Any]] | None = None) -> list[Issue]:
    """Every issue the row has now (resolved or not), the one that stops the calculation first. ``stored``: every
    Methodology record of the engagement, for the other Scope 1 rows a factor row is compared with."""

    if not has_issues(field_id) or record.get("removed"):
        return []
    value = current_value(record)
    if field_id.startswith(_FACTOR_PREFIX):
        others = [current_value(r) for k, r in (stored or {}).items()
                  if k != field_id and k.startswith(_FACTOR_PREFIX) and not r.get("removed")]
        return _factor_issues(value, facts or {}, others)
    return _gwp_issues(value, facts or {})


# --- Resolve ------------------------------------------------------------------------------------------------------------

def resolution_of(record: Mapping[str, Any], issue: Issue) -> Mapping[str, Any] | None:
    """The newest resolution of this issue as it is now (same code, same fingerprint), or None: the one kept on the
    record, else a Resolve event still in the history."""

    kept = (record.get(RESOLUTIONS) or {}).get(issue.code)
    if isinstance(kept, Mapping) and kept.get("fingerprint") == issue.fingerprint:
        return kept
    for event in reversed(record.get("history") or []):
        if (isinstance(event, Mapping) and event.get("action") == RESOLVE_ACTION and event.get("code") == issue.code
                and event.get("fingerprint") == issue.fingerprint):
            return event
    return None


def open_issues(field_id: str, record: Mapping[str, Any], facts: Mapping[str, Any] | None,
                stored: Mapping[str, Mapping[str, Any]] | None = None) -> list[Issue]:
    return [i for i in issues_of(field_id, record, facts, stored) if resolution_of(record, i) is None]


def view(field_id: str, record: Mapping[str, Any], facts: Mapping[str, Any] | None,
         stored: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any] | None:
    """The row's ``issue`` on the page: the first open one, else the first resolved one, else None."""

    found = issues_of(field_id, record, facts, stored)
    if not found:
        return None
    issue = next((i for i in found if resolution_of(record, i) is None), found[0])
    event = resolution_of(record, issue)
    by = event.get("by") if event else None
    return {"code": issue.code, "message": issue.message, "resolved": event is not None,
            "resolved_by": by if isinstance(by, Mapping) else None, "resolved_at": event.get("at") if event else None}


def clean_note(note: Any) -> str | None:
    if note is not None and not isinstance(note, str):
        raise review_field.ReviewInvalid("The note must be text.")
    return review_field.clean_reason(note)


def resolve(field_id: str, record: Mapping[str, Any], label: str, facts: Mapping[str, Any] | None, actor: Actor,
            now: datetime, note: Any = None, stored: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Resolve every open issue of the row: one history event and one kept resolution per issue, nothing else changes
    (the decision, the value and the calculation stay as they are). 409 when the row has no open issue."""

    text = clean_note(note)
    pending = open_issues(field_id, record, facts, stored)
    if not pending:
        raise review_field.ReviewConflict(f"'{label}' has no open issue to resolve.")
    events: list[dict[str, Any]] = []
    for issue in pending:
        event: dict[str, Any] = {"at": stamp(now), "by": review_field.by(actor), "action": RESOLVE_ACTION,
                                 "code": issue.code, "fingerprint": issue.fingerprint}
        if text:
            event["note"] = text
        events.append(event)
    out = copy.deepcopy(dict(record))
    out[RESOLUTIONS] = {**(record.get(RESOLUTIONS) or {}),
                        **{e["code"]: {k: v for k, v in e.items() if k not in ("action", "code")} for e in events}}
    out["history"] = review_field.fit([*record.get("history", []), *events], out)
    if not out["history"] or out["history"][-1] != events[-1]:
        raise review_field.ReviewInvalid("This field's history is too long to record another change.")
    return out


def open_lines(field_ids: Iterable[str], stored: Mapping[str, Mapping[str, Any]], facts: Mapping[str, Any] | None,
               label_of: Mapping[str, str]) -> list[dict[str, str]]:
    """The lines with an open issue: ``{field_id, label, code, message}``, in the order given."""

    out = []
    for field_id in field_ids:
        record = stored.get(field_id)
        if record is None:
            continue
        for issue in open_issues(field_id, record, facts, stored):
            out.append({"field_id": field_id, "label": label_of.get(field_id, field_id), "code": issue.code,
                        "message": issue.message})
    return out
