"""PRO-161: a quantity or a heat content as the document prints it, beside the figure that is stored for it.

The read stores energy in MMBtu (electricity in MWh) and a gas heat content in MMBtu per scf, and every calculation,
decision, sign-off and saved edit is in those units. That does not change here: this module only says what the document
prints for a stored figure, so the record and the calculation panel can show it. It works from what a read has always
kept (the number as printed, the unit's word, the text around it), so it holds for a document read before it too.

Nothing is guessed. A printed pair is given only when converting it gives the stored figure; otherwise there is none and
the stored figure is shown as it is.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services import bill_alternate

QUANTITY, SECOND, UNIT, HEAT = "activity_quantity", bill_alternate.ALTERNATE_FIELD, "activity_unit", "heat_content"
CONVERTED = "unit_converted"
ROUNDED = 5e-7  # a stored energy figure is rounded to 6 decimals

# How a unit is written on the page where the read kept only the unit's own name for it.
UNIT_WORDS = {"MMBtu": "MMBtu", "Dth": "Dth", "therm": "therms", "Btu": "Btu", "kWh": "kWh", "MWh": "MWh", "GJ": "GJ",
              "scf": "scf", "ccf": "CCF", "Mcf": "Mcf", "MMcf": "MMcf", "m3": "m3", "gal": "gal", "L": "L", "bbl": "bbl",
              "kg": "kg", "lb": "lb", "short_ton": "short tons", "metric_ton": "metric tons", "GGE": "GGE", "DGE": "DGE"}

_NUMBER = re.compile(r"^-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
GAS_VOLUMES = "gas_volumes"  # on a heat content's source reference: the gas volume units the whole bill names
_GAS_VOLUME = re.compile(r"(?<![A-Za-z0-9])(?:ccf|hcf|mcf|mmcf|scf|cf|cu\.? ?ft|cubic feet)(?![A-Za-z0-9])", re.IGNORECASE)


@dataclass(frozen=True)
class Printed:
    """``number`` and ``printed_unit`` are what the document prints for the stored ``value`` in ``unit``."""

    value: float
    unit: str
    number: str
    printed_unit: str  # "": the document prints a number and does not say its unit

    @property
    def amount(self) -> Decimal:
        return Decimal(self.number.replace(",", ""))


def number_of(raw: Any) -> Decimal | None:
    """A number written plainly ("43,067", "-1,284.5"), or None. "(1,284)" and "1.284,5" are not read here."""

    text = str(raw if raw is not None and not isinstance(raw, bool) else "").strip()
    if not _NUMBER.match(text):
        return None
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


_SPACE_GROUPED = re.compile(r"-?\d{1,3}(?:[ \u00a0\u202f\u2009'\u2019]\d{3})+(?:\.\d+)?")


def figure_of(raw: Any) -> Decimal | None:
    """``number_of``, and a figure a document groups in threes by spaces or apostrophes ("27 905"), which the read of
    Sustentra's AI keeps as printed."""

    text = str(raw if raw is not None and not isinstance(raw, bool) else "").strip()
    if _SPACE_GROUPED.fullmatch(text):
        text = re.sub(r"[^\d.-]", "", text)
        return number_of(text)
    return number_of(raw)


def word_of(raw: Any) -> str:
    """The unit as printed; the usual spelling where the read kept its own name for it ("therm", "ccf")."""

    text = " ".join(str(raw or "").split())
    if text in UNIT_WORDS or fuel_units.canonical_unit(text) is None:
        return UNIT_WORDS.get(fuel_units.unit_named(text) or "", text)
    return text


def same(a: Any, b: Any) -> bool:
    return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def plain(number: Decimal) -> str:
    text = f"{number:,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _grouped(raw: Any, number: Decimal) -> str:
    """As printed, with the thousands commas a person types where the document has none. Its decimals are kept."""

    text = str(raw).strip()
    return text if "," in text and number_of(text) is not None else f"{number:,f}"


def _quantity(item: dict[str, Any], unit_text: Any) -> Printed | None:
    stored, unit, number = item.get("normalized_value"), item.get("unit"), figure_of(item.get("raw_value"))
    if CONVERTED not in (item.get("validation_flags") or []) or number is None or not isinstance(stored, (int, float)) \
            or not unit or not str(unit_text or "").strip():
        return None
    printed = fuel_units.unit_named(str(unit_text), thermal=True)
    try:
        if printed is None or printed == unit or abs(fuel_units.convert(number, printed, str(unit)) - stored) > 2 * ROUNDED:
            return None
    except fuel_units.UnitError:
        return None
    return Printed(float(stored), str(unit), _grouped(item.get("raw_value"), number), word_of(unit_text))


def gas_volumes(texts: Iterable[str]) -> list[str]:
    """The gas volume units these texts name ("CCF used" -> ["ccf"])."""

    return sorted({str(fuel_units.canonical_unit(word)) for text in texts for word in _GAS_VOLUME.findall(text)})


def _texts(items: Iterable[dict[str, Any]]) -> Iterable[str]:
    for item in items:
        reference = item.get("source_reference")
        if isinstance(reference, dict):
            yield str(reference.get("text_snippet") or "")
        if item.get("field_name") in (QUANTITY, SECOND, UNIT):
            yield str(item.get("unit") or "")
            yield str(item.get("raw_value") or "")


def _heat(item: dict[str, Any], record: Sequence[dict[str, Any]]) -> Printed | None:
    """A heat content as printed. "Therm factor 1.030" is therms per CCF where the bill is in CCF, and "Btu factor 1,030"
    Btu per cubic foot where it measures gas by volume (its text or one of its quantities says so); where nothing on the
    bill does, the number stands with no unit."""

    from backend.app.services.stationary_combustion_extractor import heat_content_as_printed  # it imports a lot

    stored, unit = item.get("normalized_value"), item.get("unit")
    reference = item.get("source_reference")
    if CONVERTED not in (item.get("validation_flags") or []) or not isinstance(stored, (int, float)) or not unit \
            or not isinstance(reference, dict):
        return None
    found = heat_content_as_printed(str(reference.get("text_snippet") or ""))
    if found is None or found[0] != str(item.get("raw_value")).strip() or found[2] != unit or not same(found[1], stored):
        return None
    number, _value, _unit, energy, per = found
    if per is not None:
        words = f"{energy}/{per}"
    else:
        volumes = {*gas_volumes(_texts(record)), *(reference.get(GAS_VOLUMES) or [])}
        words = "therms/CCF" if energy == "therm" and "ccf" in volumes else "Btu/scf" if energy == "Btu" and volumes else ""
    return Printed(float(stored), str(unit), number, words)


def of_record(items: Sequence[dict[str, Any]]) -> dict[int, Printed]:
    """What the document prints for the items of one record, by ``id(item)``: only those stored in another unit."""

    out: dict[int, Printed] = {}
    unit_text = next((i.get("raw_value") for i in items if i.get("field_name") == UNIT and i.get("raw_value")), None)
    for item in items:
        name = item.get("field_name")
        found = None
        if name == QUANTITY:
            found = _quantity(item, unit_text)
        elif name == SECOND:
            found = _quantity(item, bill_alternate.printed_unit(item))
        elif name == HEAT:
            found = _heat(item, items)
        if found is not None:
            out[id(item)] = found
    return out


def of_items(items: Iterable[dict[str, Any]]) -> dict[int, Printed]:
    groups: dict[Any, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(item.get("record_index"), []).append(item)
    return {k: v for group in groups.values() for k, v in of_record(group).items()}


def with_printed_units(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items as they are served: one stored in another unit than it is printed in has ``printed_unit``."""

    found = of_items(items)
    return [{**item, "printed_unit": found[id(item)].printed_unit} if id(item) in found else item for item in items]


@dataclass(frozen=True)
class Figure:
    """One figure of a sum: as stored, and as printed (``printed`` None: it is stored as the document has it). ``raw``:
    the printed number, for how many decimals it is printed with."""

    value: Any
    unit: Any
    printed: Printed | None = None
    raw: Decimal | None = None

    @property
    def shown(self) -> tuple[Decimal, str] | None:
        if self.printed is not None and same(self.printed.value, self.value) and self.printed.unit == self.unit:
            return self.printed.amount, self.printed.printed_unit
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            return None
        number = self.raw if self.raw is not None and same(float(self.raw), self.value) else Decimal(str(self.value))
        return number, str(self.unit or "")

    @property
    def amount(self) -> Decimal | None:
        return self.shown[0] if self.shown is not None else None


def summed(figures: Sequence[Figure]) -> tuple[Decimal, str] | None:
    """The sum of the figures as the document prints them, and their one unit; None where they have none in common."""

    added = Decimal(0)
    words: dict[str, str] = {}
    for figure in figures:
        if figure.shown is None:
            return None
        number, word = figure.shown
        unit = fuel_units.unit_named(word, thermal=True)
        if unit is None:
            return None
        words.setdefault(unit, word_of(word))
        added += number
    return (added, next(iter(words.values()))) if len(words) == 1 else None


def total(figures: Sequence[Figure], value: Any, unit: Any) -> Printed | None:
    """What the document's figures print for their stored sum ``value``: "43,067" therms for 4,306.7 MMBtu. None when none
    of them is stored in another unit, they are not all printed in one unit, or their sum is not the stored one."""

    if not any(f.printed is not None for f in figures) or isinstance(value, bool) or not isinstance(value, (int, float)) or not unit:
        return None
    found = summed(figures)
    if found is None:
        return None
    number, word = found
    printed = fuel_units.unit_named(word, thermal=True)
    try:
        worked = fuel_units.convert_exact(number, str(printed), str(unit))
    except fuel_units.UnitError:
        return None
    if printed == unit or abs(worked - value) > 2 * ROUNDED * len(figures) + 1e-9 * abs(value):
        return None
    return Printed(float(value), str(unit), plain(number), word)


def shown_as(found: Iterable[Printed], value: Any, unit: Any) -> Printed | None:
    """The one of ``found`` the document prints for this stored figure (a number, or one typed as text), else None."""

    try:
        number = float(str(value).replace(",", "")) if not isinstance(value, bool) and value is not None else None
    except ValueError:
        return None
    return next((p for p in found if number is not None and p.unit == unit and same(p.value, number)), None)
