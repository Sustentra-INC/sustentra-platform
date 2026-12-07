"""B-11: a single-fuel calculation line sets the fuel type of the records on it.

The one rule for "does this record wait on its fuel type", used by the recalculation (and so by the schedule, the
Evidence tree, the counts and the totals, which all read the recalculation's ``awaiting_review``) and by accept all:

* A record on a single-fuel line (a stationary, biogenic or mobile line named after one EPA fuel, such as
  ``s1:stationary:natural-gas:fac-a``) whose fuel type nobody has decided takes the line's fuel, as long as the document
  does not state another one. It no longer waits on "Fuel type"; the source is the line (``from_line`` = the line key).
* A fuel type a person accepted or edited, or that the document states, and that names another fuel than the line's, is
  kept as it is and flagged ``fuel_type_differs_from_line``. A document's stated fuel nobody has accepted still waits (it is
  not decided), a person's own value counts as it always did.
* A fuel type a person rejected, or asked more evidence for, is not touched: the person's word stands.
* A line with no single fuel (no line, a line the reviewer named in their own words, any other category) is untouched.

Pure: no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.app.domain import fuel_units
from backend.app.reference.emission_factor_loader import EmissionFactorReference
from backend.app.services.calculation_lines import CalculationLine, slug
from backend.app.services.reviewed_evidence import MOBILE, REVIEWED, STATIONARY, ReviewedRecord, resolve_fuel_name

DIFFERS_FLAG = "fuel_type_differs_from_line"
FIELD = "fuel_type"


@dataclass(frozen=True)
class FuelType:
    """What a record's fuel type is for the calculation. ``value`` is what is used (None: nothing usable yet),
    ``decided`` whether it counts as decided (a person's, or the line's), ``line_key`` the line it came from (set
    only when the line gave it), ``differs`` whether the record's own value names another fuel than its line."""

    value: Any
    decided: bool
    line_key: str | None = None
    line_fuel: str | None = None
    differs: bool = False


def single_fuel(line: CalculationLine | None, ref: EmissionFactorReference, kind: str) -> str | None:
    """The one EPA fuel a line holds, or None. ``kind`` is the record's calculation, ``"stationary"`` or ``"mobile"``:
    a stationary record is on a facility line of a stationary or biogenic fuel, a mobile one on a vehicle group line."""

    if line is None:
        return None
    if kind == "stationary":
        if line.anchor_kind != "facility" or line.category not in ("stationary", "biogenic"):
            return None
        names = ref.stationary_fuel_types()
    else:
        if line.anchor_kind != "vehicle_group" or line.category not in ("mobile", "biogenic"):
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
                 fuel_choices: dict[str, str]) -> FuelType:
    """The record's fuel type under the rule above."""

    item = record.fields.get(FIELD)
    own_decided = item is not None and item.status in REVIEWED
    kind = {STATIONARY: "stationary", MOBILE: "mobile"}.get(record.canonical_type_id)
    line_fuel = single_fuel(line, ref, kind) if kind and line is not None and line.family == kind else None
    if line_fuel is None or line is None:
        return FuelType(item.value if own_decided and item is not None else None, own_decided)
    if own_decided and item is not None:
        blank = item.value is None or not str(item.value).strip()
        differs = not blank and not _agrees(ref, str(kind), item.value, record, line_fuel, fuel_choices)
        return FuelType(item.value, True, None, line_fuel, differs)
    if item is not None and item.status != "unreviewed":  # rejected, or more evidence asked: the person's word stands
        return FuelType(None, False, None, line_fuel)
    stated = None if item is None else item.extracted
    if stated is None or not str(stated).strip() or _agrees(ref, str(kind), stated, record, line_fuel, fuel_choices):
        return FuelType(line_fuel, True, line.key, line_fuel)
    return FuelType(None, False, None, line_fuel, True)  # the document states another fuel: kept, still to be decided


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
