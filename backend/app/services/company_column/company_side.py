"""The company side of a calculation line: which company figure it is (Sky, 15 Dec; Claire, 16 Dec).

A line's company side (``reported_total_co2e_t``, ``difference_t``, ``status``, the ``company`` working and
``results.company_total_co2e_t`` / ``difference_to_company_t``) is fed by the line's company figures: its total
(t CO2e) and its annual activity (quantity and unit). They come from one of two places, and ``choose`` is THE rule
between them (the one place it is stated):

1. ``"workbook"``: the company column's values ``total`` and ``activity.total`` (``docs/company-column.md``) a reviewer
   **accepted** or **edited**. A suggested, rejected, not found or reverted-to-pending value is not one. A value whose
   unit is missing, unknown, or not of the right kind (a total that is not a CO2e mass, an activity that is not a unit
   of the conversion table) is never used; it is listed in ``unusable`` and the line is flagged.
2. ``"typed"``: ``reported_lines`` / ``reported_activity`` typed under "Edit company figures" on Verification.

The workbook wins for the whole line when it has at least one usable figure: the line's two company figures always
come from one place (never a workbook total beside a typed activity). Otherwise the typed figures, else none (the
company side stays empty, ``company_source`` null).

Company figures are claims: nothing here touches the recomputed side, and a company value never fills in for a
missing recomputed one (the Methodology gate empties the recomputed side whatever this chooses). Pure: no I/O.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services import review_field
from backend.app.services.calc_trace import ops
from backend.app.services.company_column import column
from backend.app.services.company_column import values as cv

ATTACHED = "company_workbook_events"  # the engagement key ``attach`` puts the company column's current events under
WORKBOOK, TYPED = "workbook", "typed"
TOTAL_ID, ACTIVITY_ID = "total", "activity.total"
TOTAL_UNIT = "t CO2e"
UNUSABLE_FLAG = "company_workbook_unit_not_usable"


@dataclass(frozen=True)
class CompanySide:
    """A line's company figures and where they come from (``source`` None: the line has none)."""

    total_co2e_t: float | None = None
    activity: dict[str, Any] | None = None  # {quantity, unit}
    source: str | None = None
    unusable: tuple[dict[str, Any], ...] = ()  # confirmed workbook values not used: {id, value, unit, message}


@dataclass
class WorkbookFigures:
    """The confirmed workbook figures of one line, units checked."""

    total_co2e_t: float | None = None
    activity: dict[str, Any] | None = None
    unusable: list[dict[str, Any]] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return self.total_co2e_t is not None or self.activity is not None


def _confirmed(state: Mapping[str, Any], value_id: str) -> tuple[Any, Any] | None:
    """(value, unit) of an accepted or edited value, as the company column shows it; None for any other status."""

    spec = cv.spec(value_id, cv.LINE)
    if spec is None:
        return None
    shown = column.company_value(spec, state.get("located"), (state.get("decisions") or {}).get(value_id), [], 0.0)
    if shown["status"] not in (review_field.ACCEPTED, review_field.EDITED):
        return None
    value = shown.get("value")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return float(value), shown.get("unit")


def _total_in_t(value: float, unit: Any) -> float | None:
    """The total in t CO2e through the company column's unit machinery (E3); None when the unit is not a CO2e mass."""

    if not isinstance(unit, str) or not unit.strip():
        return None
    if ops.same_unit(unit, TOTAL_UNIT):
        return value
    return column._converted(value, unit, TOTAL_UNIT)  # noqa: SLF001 - the one conversion the comparisons use


def _activity_unit(unit: Any) -> str | None:
    if not isinstance(unit, str) or not unit.strip():
        return None
    return fuel_units.canonical_unit(unit) or fuel_units.find_unit(unit)


def _fits(unit: str, line_units: Iterable[str]) -> bool:
    """The activity's unit converts to at least one unit the line's records are counted in (none known: it fits)."""

    known = [u for u in (_activity_unit(x) for x in line_units) if u is not None]
    if not known:
        return True
    for target in known:
        try:
            fuel_units.convert_exact(1, unit, target)
            return True
        except fuel_units.UnitError:
            continue
    return False


def workbook_figures(state: Mapping[str, Any] | None, line_units: Iterable[str] = ()) -> WorkbookFigures:
    """One line's confirmed ``total`` and ``activity.total`` (``state`` as ``column.by_line`` gives it); ``line_units``:
    the units the line's records are counted in, for the activity's kind."""

    out = WorkbookFigures()
    if not state:
        return out
    total = _confirmed(state, TOTAL_ID)
    if total is not None:
        converted = _total_in_t(*total)
        if converted is not None and converted < 0:
            out.unusable.append({"id": TOTAL_ID, "value": total[0], "unit": total[1],
                                 "message": "The company's total from its workbook is below 0, so it is not used."})
        elif converted is None:
            out.unusable.append({"id": TOTAL_ID, "value": total[0], "unit": total[1],
                                 "message": "The company's total from its workbook has no unit of CO2e mass "
                                            "(t CO2e, kg CO2e, ...), so it is not used. Edit it with its unit."})
        else:
            out.total_co2e_t = converted
    activity = _confirmed(state, ACTIVITY_ID)
    if activity is not None:
        value, unit = activity
        canonical = _activity_unit(unit)
        if value < 0 or canonical is None:
            out.unusable.append({"id": ACTIVITY_ID, "value": value, "unit": unit,
                                 "message": "The company's activity from its workbook is below 0 or has no unit that "
                                            "can be converted, so it is not used. Edit it with its unit."})
        elif not _fits(canonical, line_units):
            out.unusable.append({"id": ACTIVITY_ID, "value": value, "unit": unit,
                                 "message": "The company's activity from its workbook is in a unit of another kind "
                                            "than the line's, so it is not used. Edit it with its unit."})
        else:
            out.activity = {"quantity": value, "unit": str(unit).strip()}
    return out


def choose(typed_total: float | None, typed_activity: Mapping[str, Any] | None,
           workbook: WorkbookFigures | None) -> CompanySide:
    """THE precedence of a line's company figures: confirmed workbook values, else the typed ones, else none."""

    unusable = tuple(workbook.unusable) if workbook else ()
    if workbook is not None and workbook.usable:
        return CompanySide(workbook.total_co2e_t, dict(workbook.activity) if workbook.activity else None,
                           WORKBOOK, unusable)
    if typed_total is not None or typed_activity is not None:
        return CompanySide(typed_total, dict(typed_activity) if typed_activity is not None else None, TYPED, unusable)
    return CompanySide(unusable=unusable)


def resolve(reported_lines: Mapping[str, float], reported_activity: Mapping[str, Mapping[str, Any]],
            events: Iterable[Mapping[str, Any]] | None,
            line_units: Mapping[str, Iterable[str]] | None = None) -> dict[str, CompanySide]:
    """Every line's company side, from the typed figures and the company column's current events. ``line_units``:
    per line key, the units its records are counted in."""

    states = column.by_line(events or [])
    states.pop(cv.ENGAGEMENT_KEY, None)  # engagement-wide values are no line's figure
    keys = set(reported_lines) | set(reported_activity) | set(states)
    return {key: choose(reported_lines.get(key), reported_activity.get(key), workbook_figures(states.get(key), (line_units or {}).get(key, ())))
            for key in sorted(keys)}


def mark_line(line: dict[str, Any], side: CompanySide | None) -> None:
    """``company_source`` on a served line: where its company figures came from, null when it shows none."""

    results = line.get("results") if isinstance(line.get("results"), Mapping) else {}
    shows = line.get("reported_total_co2e_t") is not None or (results or {}).get("company_total_co2e_t") is not None \
        or line.get("company") is not None
    line["company_source"] = side.source if side is not None and shows else None
    if side is not None and side.unusable:
        line["company_workbook_unusable"] = [dict(u) for u in side.unusable]
        line["flags"] = sorted({*(line.get("flags") or []), UNUSABLE_FLAG})
