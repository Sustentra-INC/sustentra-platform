"""The company column's values (``docs/company-column.md`` section 1): ids, labels, steps, and what a locator returns.

A value id names one company value of a stationary calculation line (``activity.total``, ``ef.CH4``,
``activity.record.3``) or of the engagement (``gwp.CO2``, ``scope1.co2e``). Pure: no I/O.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

GASES = ("CO2", "CH4", "N2O")
GAS_LABEL = {"CO2": "CO₂", "CH4": "CH₄", "N2O": "N₂O"}
LINE, ENGAGEMENT = "line", "engagement"
ENGAGEMENT_KEY = "company-workbook"  # the line key engagement-wide values are stored under (never a calculation line)

# (id, step, label) of one value per line, in panel order; a gas value is one per gas.
_LINE: tuple[tuple[str, str, str], ...] = (
    ("identity", "activity", "Calculation line in the workbook"),
    ("activity.total", "activity", "Activity data: total"),
    ("unit_conversion", "conversion", "Unit conversion"),
    ("activity.converted", "conversion", "Activity data (unit converted)"),
    ("carbon_content", "emissions", "Carbon content (CC)"),
    ("ef.{gas}", "emissions", "{label} emission factor"),
    ("mass.{gas}", "emissions", "{label} mass (mt)"),
    ("co2e.{gas}", "emissions", "{label} (mtCO₂e)"),
    ("sum_co2e", "results", "Gases added (mtCO₂e)"),
    ("share", "results", "Consolidated share (%)"),
    ("mass_share.{gas}", "results", "{label} mass (mt) (share-adjusted)"),
    ("total", "results", "Total (mtCO₂e)"),
)
_ENGAGEMENT: tuple[tuple[str, str, str], ...] = (
    ("gwp.{gas}", "emissions", "{label} GWP"),
    ("ef_source", "emissions", "Emission factor source"),
    ("category.stationary.co2e", "totals", "Stationary combustion total (mtCO₂e)"),
    ("category.stationary.{gas}", "totals", "Stationary combustion {label} (mt)"),
    ("scope1.co2e", "totals", "Scope 1 total (mtCO₂e)"),
)
# Values a line can have any number of (one per record): ``activity.record.<n>``, ``hhv.<n>``.
# ``lhv.<n>``: a lower (net) heating value, shown as what it is and never used as an HHV.
MULTI = {"activity.record": ("activity", "Activity data: record {n}"), "hhv": ("emissions", "Heat content (HHV) {n}"),
         "lhv": ("emissions", "Heat content (LHV) {n}")}
TEXT_VALUES = frozenset({"identity", "ef_source"})
_MULTI_ID = re.compile(r"^(activity\.record|hhv|lhv)\.([1-9][0-9]{0,3})$")


def _expand(spec: tuple[tuple[str, str, str], ...]) -> list[tuple[str, str, str, str | None]]:
    out: list[tuple[str, str, str, str | None]] = []
    for value_id, step, label in spec:
        if "{gas}" in value_id:
            out += [(value_id.format(gas=g), step, label.format(label=GAS_LABEL[g]), g) for g in GASES]
        else:
            out.append((value_id, step, label, None))
    return out


LINE_VALUES = _expand(_LINE)
ENGAGEMENT_VALUES = _expand(_ENGAGEMENT)
LINE_IDS = frozenset(v[0] for v in LINE_VALUES)
ENGAGEMENT_IDS = frozenset(v[0] for v in ENGAGEMENT_VALUES)


@dataclass(frozen=True)
class Spec:
    id: str
    level: str
    step: str
    label: str
    gas: str | None = None


def spec(value_id: str, level: str) -> Spec | None:
    """The value ``value_id`` of a line (``level`` "line") or of the engagement; None when there is no such value."""

    table = LINE_VALUES if level == LINE else ENGAGEMENT_VALUES
    for found, step, label, gas in table:
        if found == value_id:
            return Spec(found, level, step, label, gas)
    multi = _MULTI_ID.fullmatch(value_id) if level == LINE else None
    if multi:
        step, label = MULTI[multi.group(1)]
        return Spec(value_id, level, step, label.format(n=multi.group(2)))
    return None


def order_key(value_id: str) -> tuple[int, int]:
    """Panel order: identity, records, total, conversion, HHVs, ... (records and HHVs by number)."""

    ids = [v[0] for v in LINE_VALUES] + [v[0] for v in ENGAGEMENT_VALUES]
    multi = _MULTI_ID.fullmatch(value_id)
    if multi:
        anchor = "activity.total" if multi.group(1) == "activity.record" else "carbon_content"
        return ids.index(anchor) * 2 - 1, int(multi.group(2))
    return (ids.index(value_id) * 2, 0) if value_id in ids else (len(ids) * 2, 0)


@dataclass(frozen=True)
class Found:
    """One company value located in the workbook: the cell it is in and the value that cell holds."""

    value_id: str
    value: float | str
    unit: str | None
    sheet: str
    cell: str
    quote: str  # the cell's text as saved
    origin: str  # "rules" | "ai"
    reason: str  # how it was found, in a few plain words
    also_in: tuple[tuple[str, str], ...] = ()  # other cells holding the same value: (sheet, cell)
    parts: tuple[tuple[str, str, str], ...] = ()  # the identity's cells: (what, sheet, cell)
    unit_assumed: bool = False  # the unit holds a mass (or a kind of ton) the workbook does not print
    period: Mapping[str, str] | None = None  # an activity record's own period: {text, start?, end?} (``periods``)

    def suggestion(self, document_id: str, file_name: str | None, at: str) -> dict[str, object]:
        """As stored and shown: the trace's ``Suggestion`` shape plus where else it is printed."""

        source: dict[str, object] = {"kind": "workbook_cell", "document_id": document_id, "sheet": self.sheet,
                                     "cell": self.cell, "quote": self.quote}
        if file_name:
            source["file_name"] = file_name
        out: dict[str, object] = {"origin": self.origin, "value": self.value, "unit": self.unit,
                                  "reason": self.reason, "quote": self.quote, "source": source, "suggested_at": at}
        if self.also_in:
            out["also_in"] = [{"sheet": s, "cell": c} for s, c in self.also_in]
        if self.period:
            out["period"] = dict(self.period)
        if self.unit_assumed:
            out["unit_assumed"] = True
        if self.parts:
            out["parts"] = [{"what": w, "sheet": s, "cell": c} for w, s, c in self.parts]
        return out


@dataclass
class LineLocated:
    found: dict[str, Found] = field(default_factory=dict)
    ambiguous: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # value id -> cells that all fit
    refused: set[str] = field(default_factory=set)  # "sheet!row" of rows that are not the line's: vehicles


@dataclass
class Located:
    """What a locator run found: per line key, and engagement-wide."""

    lines: dict[str, LineLocated] = field(default_factory=dict)
    engagement: LineLocated = field(default_factory=LineLocated)
    ai: str = "off"  # off | not_needed | used | limit_reached | failed
    read_in_part: bool = False
    # (line key, value id, sheet, row) -> the row is not this line's to read: about vehicles, or it may be
    refuses: Callable[[str, str, str, int], bool] = field(default=lambda *_: False, repr=False, compare=False)
    # (sheet, cell) -> a heat content there is a lower (net) heating value, by its header, its row or a note
    lower_at: Callable[[str, str], bool] = field(default=lambda *_: False, repr=False, compare=False)
    # (value id, sheet, cell): whether the figure there may be in thousands or millions of its unit
    scaled_at: Callable[[str, str, str], bool] = field(default=lambda *_: False, repr=False, compare=False)
    dropped: dict[str, int] = field(default_factory=dict)  # AI answers dropped by the cell check, by reason

    def line(self, key: str) -> LineLocated:
        return self.lines.setdefault(key, LineLocated())


def _has_unit(value_id: str) -> bool:
    return is_line_total(value_id) or value_id in ("carbon_content", "unit_conversion") or \
        value_id.startswith(("activity.record.", "ef.", "hhv.", "category.", "scope1."))


def drop_uncertain_units(found: dict[str, Found]) -> None:
    """A number is filled in only when its unit is certain: one the workbook prints no unit for, or whose unit holds a
    mass it does not print (``unit_assumed``), is left empty. ``lhv.*`` stays: it is never used, only remembered."""

    for value_id, item in list(found.items()):
        if _has_unit(value_id) and (not item.unit or item.unit_assumed or "None" in item.unit):
            del found[value_id]


def is_line_total(value_id: str) -> bool:
    """Whether a value adds a line's records up, as a quantity or as emissions."""

    return value_id in ("activity.total", "activity.converted", "total", "sum_co2e") or \
        value_id.startswith(("mass.", "co2e.", "mass_share."))


def adds_up(total: float, records: float) -> bool:
    return math.isclose(total, records, rel_tol=0.001)


def totals_off_the_records_tab(found: Mapping[str, tuple[Any, Any]]) -> list[str]:
    """Of ``{value id: (sheet, value)}``, the totals that are not the line's records' own: not on the one tab the records
    are on, nor on a tab whose activity total is what they add up to."""

    records = [(str(sheet), value) for k, (sheet, value) in found.items() if k.startswith("activity.record.")]
    if not records:
        return []
    tabs = {sheet for sheet, _ in records}
    theirs = tabs if len(tabs) == 1 else set()
    total, amounts = found.get("activity.total"), [v for _, v in records]
    if total is not None and isinstance(total[1], (int, float)) and all(isinstance(v, (int, float)) for v in amounts) \
            and adds_up(total[1], math.fsum(amounts)):
        theirs = theirs | {str(total[0])}
    return [k for k, (sheet, _) in found.items() if is_line_total(k) and str(sheet) not in theirs]
