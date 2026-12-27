"""B-11: a single-fuel calculation line sets the fuel type of the records a person placed on it.

The one rule for "does this record wait on its fuel type", used by the recalculation (and so by the schedule, the
Evidence tree, the counts and the totals, which all read the recalculation's ``awaiting_review``) and by accept all.

The system places a bill by the fuel it reads in it, so an automatic placement is the reading again, never a decision:
a bill the system placed keeps waiting on its fuel type until a person accepts it (accept all clears them in one click).
Only a PERSON's placement counts (a reviewer moved the document onto the line: the stored ``placements`` decision).
For a record a person placed on a single-fuel line (a stationary, biogenic or mobile line named after one EPA fuel):

* a fuel type nobody has decided takes the line's fuel (``line_key`` says where from, ``placed_by``/``placed_at`` who and
  when, when the move recorded them), as long as the document does not state another fuel;
* a fuel type a person accepted or edited, or that the document states, naming another fuel than the line's, is kept and
  flagged ``fuel_type_differs_from_line`` (a stated one nobody accepted still waits, a person's own counts as it always did);
* a pending suggestion of Sustentra's AI naming another fuel is treated like a stated one: the record keeps waiting for
  a person to accept or reject the fuel, flagged ``fuel_type_differs_from_line``;
* a fuel type a person rejected, or asked more evidence for, is not touched: the person's word stands.

Anything else (no line, a line the reviewer named in their own words, a bill the system placed) is unchanged.

Pure: no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from backend.app.domain import fuel_units
from backend.app.reference.emission_factor_loader import EmissionFactorReference
from backend.app.services.calculation_lines import CalculationLine, slug
from backend.app.services.reviewed_evidence import MOBILE, REVIEWED, STATIONARY, ReviewedRecord, resolve_fuel_name

DIFFERS_FLAG = "fuel_type_differs_from_line"
FROM_LINE_FLAG = "fuel_type_from_line"
FIELD = "fuel_type"


@dataclass(frozen=True)
class FuelType:
    """What a record's fuel type is for the calculation. ``value`` is what is used (None: nothing usable yet),
    ``decided`` whether it counts as decided (a person's, or the line's), ``line_key`` the line it came from (set
    only when the line gave it), ``differs`` whether a reading (the record's own value, the document's, or the AI's)
    names another fuel than the line's, ``own`` that reading."""

    value: Any
    decided: bool
    line_key: str | None = None
    line_fuel: str | None = None
    differs: bool = False
    own: Any = None
    placed_by: str | None = None
    placed_at: str | None = None


def single_fuel(line: CalculationLine | None, ref: EmissionFactorReference, kind: str) -> str | None:
    """The one EPA fuel a line holds, or None. ``kind`` is the record's calculation, ``"stationary"`` or ``"mobile"``:
    a stationary record is on a stationary line of a stationary or biogenic fuel, a mobile one on a mobile line."""

    if line is None:
        return None
    if kind == "stationary":
        if line.family != "stationary":
            return None
        names = ref.stationary_fuel_types()
    else:
        # A mobile line on a facility waits for the record's fuel type to be accepted until the plan places records
        # (PRO-97 task 6), so no figure moves before then.
        if line.family != "mobile" or line.category not in ("mobile", "biogenic") or line.anchor_kind == "facility":
            return None
        names = [row["fuel_type"] for row in ref.data["mobile_co2"]]
    found = [name for name in names if slug(name) == line.level2]
    return found[0] if len(set(found)) == 1 else None


def _agrees(ref: EmissionFactorReference, kind: str, value: Any, record: ReviewedRecord, line_fuel: str,
            fuel_choices: dict[str, str]) -> bool:
    unit = record.unit_of("activity_quantity") or record.best("activity_unit")
    canonical = fuel_units.canonical_unit(str(unit)) if unit else None
    resolved = resolve_fuel_name(ref, kind, str(value).strip(), canonical, fuel_choices)[0]
    return resolved is not None and resolved.lower() == line_fuel.lower()


def fuel_type_of(record: ReviewedRecord, line: CalculationLine | None, ref: EmissionFactorReference,
                 fuel_choices: dict[str, str], placed: Mapping[str, Any] | None = None) -> FuelType:
    """The record's fuel type under the rule above. ``placed``: None when the system placed the record, else the
    stored note of the person's move onto its line (``{"by": name, "at": time}``, either may be missing)."""

    item = record.fields.get(FIELD)
    own_decided = item is not None and item.status in REVIEWED
    kind = {STATIONARY: "stationary", MOBILE: "mobile"}.get(record.canonical_type_id)
    line_fuel = single_fuel(line, ref, kind) if kind and line is not None and line.family == kind else None
    if line_fuel is None or line is None or placed is None or kind is None:
        return FuelType(item.value if own_decided and item is not None else None, own_decided)
    by, at = placed.get("by"), placed.get("at")
    if own_decided and item is not None:
        blank = item.value is None or not str(item.value).strip()
        differs = not blank and not _agrees(ref, kind, item.value, record, line_fuel, fuel_choices)
        return FuelType(item.value, True, None, line_fuel, differs, item.value if differs else None)
    if item is not None and item.status != "unreviewed":  # rejected, or more evidence asked: the person's word stands
        return FuelType(None, False, None, line_fuel)
    stated = None if item is None else item.extracted
    if stated is not None and str(stated).strip() and not _agrees(ref, kind, stated, record, line_fuel, fuel_choices):
        return FuelType(None, False, None, line_fuel, True, stated)  # the document states another fuel: kept, to be decided
    suggested = None if item is None or not item.ai_pending else item.ai_value
    ai_differs = suggested is not None and str(suggested).strip() != "" and not _agrees(
        ref, kind, suggested, record, line_fuel, fuel_choices)
    if ai_differs:  # Sustentra's AI read another fuel: as for a differing stated fuel, a person decides it first
        return FuelType(None, False, None, line_fuel, True, suggested)
    return FuelType(line_fuel, True, line.key, line_fuel, False, None,
                    by if isinstance(by, str) else None, at if isinstance(at, str) else None)


def differs_from_line(item: dict[str, Any], record_kind: str, unit: Any, line_fuel: str, ref: EmissionFactorReference,
                      fuel_choices: dict[str, str]) -> bool:
    """For accept all: whether a stored ``fuel_type`` value (an extraction item) names another fuel than the line's.
    A blank value names none."""

    value = item.get("normalized_value")
    if value is None or not str(value).strip():
        return False
    canonical = fuel_units.canonical_unit(str(unit)) if unit else None
    resolved = resolve_fuel_name(ref, record_kind, str(value).strip(), canonical, fuel_choices)[0]
    return resolved is None or resolved.lower() != line_fuel.lower()
