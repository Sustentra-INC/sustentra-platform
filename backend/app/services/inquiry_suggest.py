"""Inquiry suggestions: fixed rules, no AI call. One line per calculation line; two calculation lines that would ask for
exactly the same thing (same category and facility, e.g. two vehicle groups on one fuel) give one.

Document names are the sheet's own (B11). For anything the sheet does not name, the name is left empty and a person
types it (Send needs one). Pure functions.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from backend.app.services import calculation_lines as cl
from backend.app.services import inquiry_coverage as coverage

GAS_BILLS = "Gas bills"
ELECTRICITY_BILLS = "Electricity bills"
SERVICE_LOG = "Refrigerant service log"
FUEL_CARDS = "Fuel card statements"


def document_name(line: cl.CalculationLine) -> str:
    if line.category == "purchased_energy" and line.level2 == "electricity":
        return ELECTRICITY_BILLS
    if line.category == "stationary" and line.level2 == "natural-gas":
        return GAS_BILLS
    if line.category == "fugitive":
        return SERVICE_LOG
    if line.category == "mobile":
        return FUEL_CARDS
    return ""


def _facility(line: cl.CalculationLine, setup: Mapping[str, str]) -> str:
    if line.anchor_kind in ("company", "vehicle_group"):
        return coverage.COMPANY_WIDE
    return setup.get(line.facility_id or "") or line.label


def suggestions(lines: Iterable[cl.CalculationLine], facilities: Iterable[Mapping[str, Any]],
                period: tuple[date | None, date | None]) -> list[dict[str, Any]]:
    setup = {cl.facility_anchor_id(dict(f)): str(f.get("name")) for f in facilities}
    text = coverage.period_words(*period)
    return [{"document": document_name(line), "category": line.level2_label,
             "category_key": f"{line.category}:{line.level2}", "facility": _facility(line, setup),
             "period_text": text, "source_line_key": line.key} for line in lines]


def identity(category_key: str, facility: str) -> tuple[str, str]:
    return category_key, " ".join(facility.split()).casefold()


def new_ones(found: list[dict[str, Any]], existing: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The suggestions to add. Nothing already there is changed. One is left out when its calculation line, or one asking
    for the same thing, was suggested before (removed ones included: a removed line stays removed), or when a person
    already added that category for that facility."""

    rows = list(existing)
    used = {r["source_line_key"] for r in rows if r.get("source_line_key")}
    taken = {identity(s["category_key"], s["facility"]) for s in found if s["source_line_key"] in used}
    taken |= {identity(str(r.get("category_key") or ""), str(r.get("facility") or ""))
              for r in rows if r.get("removed_at") is None}
    out = []
    for suggestion in found:
        same = identity(suggestion["category_key"], suggestion["facility"])
        if suggestion["source_line_key"] in used or same in taken:
            continue
        taken.add(same)
        out.append(suggestion)
    return out
