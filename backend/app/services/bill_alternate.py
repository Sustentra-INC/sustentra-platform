"""The same usage printed twice on a gas bill, in two units (E7, R40): "1,000 CCF" and "Billed therms: 1,037".

The reader keeps one of them as the record's quantity (the primary) and keeps the other beside it (the alternate), so a
reviewer sees both and the line's company unit can decide which one counts. Only one ever counts: the record's
``activity_quantity`` is whichever is chosen and the other is its ``alternate_quantity`` (``reviewed_evidence``).

This module only finds the second quantity on a bill's rows. It is deliberately narrow, natural gas only, a volume and
an energy figure, and silent when unsure (two different candidates, a rate, a year-to-date line, money, or a number
that is not within 20% of what the first quantity is worth at a typical heat content): a missed alternate costs
nothing, a wrong one would offer a number that is not the bill's usage.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from backend.app.domain import fuel_units

ALTERNATE_FIELD = "alternate_quantity"
BASIS_FIELD = "quantity_basis"
BASIS_LABEL = "Quantity that counts"
ALTERNATE_LABEL = "Second quantity printed for the same usage"
PRIMARY, ALTERNATE = "primary", "alternate"
TWO_QUANTITIES_FLAG = "two_quantities"  # on quantity_basis: bulk accept never decides which quantity counts

# MMBtu per scf of natural gas, Hub Table 1 (0.001026): the typical value a second quantity is checked against.
TYPICAL_MMBTU_PER_SCF = 0.001026
BAND = (0.8, 1.25)

_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_UNIT = r"therms?|thms?|ccf|mcf|dth|dekatherms?|mmbtu|scf"
_USAGE_WORD = r"(?:total|billed|metered|usage|used|consumption|consumed|delivered|gas)"
# "Billed Therms", "Total therms used", "Therms billed": a label that names a unit and says it is the usage.
_LABEL = re.compile(rf"^(?:(?:{_USAGE_WORD})\s+)*(?P<unit>{_UNIT})(?:\s+{_USAGE_WORD})*\s*[:=]?\s*$", re.IGNORECASE)
_LABEL_NUMBER = re.compile(
    rf"^(?P<label>(?:(?:{_USAGE_WORD})\s+)*(?:{_UNIT})(?:\s+{_USAGE_WORD})*)\s*[:=]?\s*(?P<num>{_NUM})$", re.IGNORECASE)
_NUMBER_UNIT = re.compile(
    rf"^(?P<num>{_NUM})\s*(?P<unit>{_UNIT})(?:\s+{_USAGE_WORD})*$", re.IGNORECASE)
_NUMBER = re.compile(rf"^(?P<num>{_NUM})$")
_NOT_THIS = re.compile(
    r"\b(?:ytd|years?|annual|months?|last|prior|previous|avg|average|daily|day|budget|estimated|est|history|factor|"
    r"rate|per|charge|capacity|reading|read)\b|\bto date\b|\b(?:19|20)\d{2}\b|[$€£%@]", re.IGNORECASE)


@dataclass(frozen=True)
class Alternate:
    number: str  # as printed
    unit: str  # as printed
    cells: list[Any]
    row: Any


def _has_usage_word(label: str) -> bool:
    return re.search(rf"\b{_USAGE_WORD}\b", label, re.IGNORECASE) is not None


def _read(text: str, label_cell: bool) -> tuple[str, str] | None:
    """(number, unit) of one cell's text, or None."""

    text = " ".join(text.split())
    hit = _LABEL_NUMBER.match(text)
    if hit and _has_usage_word(hit.group("label")):
        unit = re.search(_UNIT, hit.group("label"), re.IGNORECASE)
        return (hit.group("num"), unit.group(0)) if unit else None
    hit2 = _NUMBER_UNIT.match(text)
    if hit2 and (re.search(rf"\b{_USAGE_WORD}\b", text, re.IGNORECASE) or not label_cell):
        return hit2.group("num"), hit2.group("unit")
    return None


def _plausible(primary_scf: float, number: str, unit: str) -> bool:
    """The second quantity is worth about what the first one is, at a typical heat content."""

    try:
        value = float(number.replace(",", ""))
        energy_unit = fuel_units.canonical_unit(unit) or fuel_units.find_unit(unit)
        if energy_unit is None or fuel_units.dimension_of(energy_unit) != fuel_units.ENERGY:
            return False
        mmbtu = fuel_units.convert_exact(value, energy_unit, "MMBtu")
    except (ValueError, fuel_units.UnitError):
        return False
    typical = primary_scf * TYPICAL_MMBTU_PER_SCF
    return typical > 0 and BAND[0] * typical <= mmbtu <= BAND[1] * typical


def find_alternate(rows: Sequence[Any], primary_value: float, primary_unit: str, fuel: str | None) -> Alternate | None:
    """The one other quantity of the bill that is the same usage in the other of volume and energy, or None.

    ``primary_value`` and ``primary_unit``: the record's own quantity (its canonical unit, as read)."""

    if fuel != "natural_gas":
        return None
    try:
        dimension = fuel_units.dimension_of(primary_unit)
        if dimension != fuel_units.GAS_VOLUME:
            return None  # a primary in energy: the other is a volume, which the company unit never needs
        primary_scf = fuel_units.convert_exact(primary_value, primary_unit, "scf")
    except fuel_units.UnitError:
        return None
    found: dict[tuple[str, str], Alternate] = {}
    for row in rows:
        line = " ".join(cell.text for cell in row.cells)
        if _NOT_THIS.search(line) and not _LABEL_NUMBER.match(" ".join(line.split())):
            continue
        cells = list(row.cells)
        for position, cell in enumerate(cells):
            text = " ".join(cell.text.split())
            if _NOT_THIS.search(text):
                continue
            read = _read(text, label_cell=True)
            use = [cell]
            if read is None and _LABEL.match(text) and _has_usage_word(text) and position + 1 < len(cells):
                nxt = " ".join(cells[position + 1].text.split())
                number = _NUMBER.match(nxt)
                unit = re.search(_UNIT, text, re.IGNORECASE)
                if number and unit and not _NOT_THIS.search(nxt):
                    read, use = (number.group("num"), unit.group(0)), [cell, cells[position + 1]]
            if read is None:
                continue
            number_text, unit_text = read
            if not _plausible(primary_scf, number_text, unit_text):
                continue
            canonical = fuel_units.canonical_unit(unit_text) or fuel_units.find_unit(unit_text)
            found.setdefault((number_text.replace(",", ""), str(canonical)), Alternate(number_text, unit_text, use, row))
    return next(iter(found.values())) if len(found) == 1 else None


def printed_unit(item: dict[str, Any]) -> str | None:
    """The unit word the bill prints for a second quantity that was converted ("therms" for "1,037" recorded as
    103.7 MMBtu): of the unit words in the text it was read from, the one that gives the recorded figure. None when the
    quantity was not converted or none does."""

    if item.get("field_name") != ALTERNATE_FIELD or "unit_converted" not in (item.get("validation_flags") or []):
        return None
    try:
        printed = float(str(item.get("raw_value")).replace(",", ""))
        recorded = float(item.get("normalized_value"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    reference = item.get("source_reference")
    text = str(reference.get("text_snippet") or "") if isinstance(reference, dict) else ""
    for found in re.finditer(rf"\b(?:{_UNIT})\b", text, re.IGNORECASE):
        try:
            worked = fuel_units.normalize_quantity(printed, found.group(0))
        except fuel_units.UnitError:
            continue
        if worked.unit == item.get("unit") and abs(worked.value - recorded) <= 1e-6 * max(abs(recorded), 1):
            return found.group(0)
    return None


def with_printed_units(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items as they are served: a converted second quantity with ``printed_unit``."""

    return [{**item, "printed_unit": unit} if (unit := printed_unit(item)) else item for item in items]
