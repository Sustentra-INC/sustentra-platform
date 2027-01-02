"""The names and units in the engagement's records: what a line's key, a quality check or an anchor is about, and why two
figures may not be combined. No I/O."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services import ask_fuels

Tags = frozenset[tuple[str, str]]  # what a record is about: ("category" | "fuel" | "refrigerant" | "site", value)

# --- units ----------------------------------------------------------------------------------------------------

_CO2 = r"(?:\s*(?:of\s+)?CO2(?:\s*-?\s*e(?:q(?:uivalent)?)?)?(?![A-Za-z]))?"
_UNITS: tuple[tuple[str, str], ...] = (
    ("t", r"(?:(?:metric\s+)?(?:tonnes?|metric\s+tons?)|(?-i:MT|t))(?![A-Za-z])" + _CO2),
    ("ton", r"(?:short\s+)?tons?(?![A-Za-z])" + _CO2),
    ("kg", r"(?:kg|kilograms?|kilos?)(?![A-Za-z])" + _CO2),
    ("g", r"grams?(?![A-Za-z])" + _CO2),
    ("kt", r"(?:(?-i:kt|Gg)|kilotonnes?)(?![A-Za-z])" + _CO2),
    ("megatonne", r"(?:(?-i:Mt)|megatonnes?)(?![A-Za-z])" + _CO2),
    ("%", r"(?:%|percent(?:age\s+points?)?(?![A-Za-z])|per\s+cent(?![A-Za-z])|pct(?![A-Za-z]))"),
    ("mmbtu", r"mm\s?btus?(?![A-Za-z])"),
    ("therm", r"therms?(?![A-Za-z])"),
    ("dth", r"(?:dth|dekatherms?|decatherms?)(?![A-Za-z])"),
    ("kwh", r"(?:kwh|kilowatt[- ]?hours?)(?![A-Za-z])"),
    ("mwh", r"(?:mwh|megawatt[- ]?hours?)(?![A-Za-z])"),
    ("gwh", r"(?:gwh|gigawatt[- ]?hours?)(?![A-Za-z])"),
    ("gj", r"(?:gj|gigajoules?)(?![A-Za-z])"),
    ("gal", r"(?:gallons?|gals?)(?![A-Za-z])"),
    ("l", r"(?:litres?|liters?|L)(?![A-Za-z])"),
    ("scf", r"(?:scf|standard\s+cubic\s+feet)(?![A-Za-z])"),
    ("mcf", r"mcf(?![A-Za-z])"),
    ("ccf", r"ccf(?![A-Za-z])"),
    ("cf", r"(?:cf|cubic\s+feet)(?![A-Za-z0-9])"),
    ("m3", r"(?:m3|cubic\s+met(?:re|er)s?)(?![A-Za-z0-9])"),
    ("bbl", r"(?:bbls?|barrels?)(?![A-Za-z])"),
    ("lb", r"(?:lbs?|pounds?)(?![A-Za-z])"),
    ("mi", r"(?:miles?|mi)(?![A-Za-z])"),
    ("km", r"(?:km|kilomet(?:re|er)s?)(?![A-Za-z])"),
)
_UNIT = "|".join(f"(?P<u{i}>{pattern})" for i, (_, pattern) in enumerate(_UNITS))
_UNIT_AFTER = re.compile(r"[\s-]{0,2}(?:" + _UNIT + ")", re.IGNORECASE)


def unit_after(text: str, at: int) -> str:
    found = _UNIT_AFTER.match(text, at)
    return next((_UNITS[int(k[1:])][0] for k, v in found.groupdict().items() if v), "") if found else ""


# --- the refusals the lookups give the model: their wording is not approved for the screen ------------------------

SUMMARY_REFUSAL = "A value from a summary document or company workbook is reference only and is never added to others."
UNCOUNTED_REFUSAL = "Only values that are in the totals can be added together."
FLAGGED_REFUSAL = ("The quality check flags two of these records as duplicates or overlapping, so they are not added. Show the "
                   "documents, or sum of a list_records list, which names them with their figures.")
MEASURE_REFUSAL = "These measure different things and cannot be combined."
SIDE_REFUSAL = "A reported figure and a recalculated one can only be compared (difference)."
BASIS_REFUSAL = "Location-based and market-based figures can only be compared (difference)."
ZERO_REFUSAL = "A share of zero or of a negative figure cannot be worked out."
PART_REFUSAL = "The first figure is not a part of the second, so it has no share of it."
OVERLAP_REFUSAL = "These overlap (the same figure, or a total and one of its parts), so adding them counts twice."
WHOLE_REFUSAL = "A share is only of one looked-up line, category or scope total, or of both scopes together."
BOTH_REFUSAL = "Reported against recalculated is compared on one basis: location with location, market with market."


def stated_with_unit(text: str, number: Decimal, unit: str) -> bool:
    """Whether ``number`` stands in ``text`` right before ``unit`` (by any of the unit's names)."""

    for found in re.finditer(r"(?<![\w.,])\d[\d,]*(?:\.\d+)?", text):
        if _decimal(found.group(0)) != number:
            continue
        rest = text[found.end():]
        first = re.match(r"[\s-]{0,2}(?=[A-Za-z])", rest)
        if first is None:
            continue
        ends = [m.end() for m in re.finditer(r"(?:CO2e?(?![A-Za-z])|[A-Za-z]+[³3]?)", rest[first.end():])][:4]
        words = rest[first.end():]
        for end in reversed(ends):  # the longest name that is a unit: "metric tons", never its "tons"
            named = fuel_units.canonical_unit(re.sub(r"(?i)\s*co2e$", "", words[:end]), True)
            if named:
                if named == unit:
                    return True
                break
    return False


# --- what the lookups hold ------------------------------------------------------------------------------------

_CATEGORY_KEYS = (("stationary", "stationary"), ("mobile", "mobile"), ("fugitive", "fugitive"), ("process", "process"),
                  ("electricity", "electricity"), ("steam", "steam"), ("heating", "heating"), ("cooling", "cooling"))
REFRIGERANT = re.compile(r"(?<![\w-])R-?(\d{2,3}[A-Za-z]{0,2})(?![\w-])", re.IGNORECASE)


def tags_of_ref(ref: str) -> Tags:
    """The category and the fuel or refrigerant a line's key, or a category's name, is of."""

    kind, _, key = ref.partition(":")
    key, out = key.lower(), set()
    if kind != "line":
        return frozenset({("category", name) for start, name in _CATEGORY_KEYS if start in key})
    parts = key.split(":")
    if len(parts) >= 3 and parts[0] in ("s1", "s2"):
        category = parts[2] if parts[1] == "purchased_energy" else parts[1]
        out |= {("category", name) for start, name in _CATEGORY_KEYS if category.startswith(start)}
        if parts[1] != "purchased_energy" and (fuel := ask_fuels.in_key(parts[2])):
            out.add(("fuel", fuel))
        if code := REFRIGERANT.fullmatch(parts[2]):
            out.add(("refrigerant", code[1]))
    return frozenset(out)


_SHORT = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def year_month(date: str) -> tuple[int, int] | None:
    """(year, month) of a date as stored ("2025-01-31", "2025-01") or as shown ("01/31/25", "01/2025", "Jan 2025")."""

    if iso := re.match(r"(\d{4})-(\d\d)", date):
        year, month = int(iso[1]), int(iso[2])
    elif us := re.match(r"(\d\d)/(?:\d\d/)?(\d{4}|\d\d)$", date):
        year, month = int(us[2]) % 100 + 2000, int(us[1])
    elif (named := re.match(r"([A-Z][a-z]{2})[a-z]* (\d{4})$", date)) and named[1].lower() in _SHORT:
        year, month = int(named[2]), _SHORT.index(named[1].lower()) + 1
    else:
        return None
    return (year, month) if 1 <= month <= 12 else None


def _decimal(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def check_tags(row: Mapping[str, Any]) -> Tags:
    """What a quality check's coverage is about: its facility, its category and the fuel its message names."""

    site = str(row.get("facility") or "")
    message = str(row.get("message") or "").replace(site, " ") if site else str(row.get("message") or "")
    out = tags_of_ref(f"calc:{row.get('category')}") | {("fuel", ask_fuels.key_of(m.group(0))) for m in ask_fuels.pattern().finditer(message)}
    return out | ({("site", site.casefold())} if site else set())


_GENERIC_SITE = frozenset("company facility site depot plant office warehouse yard centre center building works "
                          "north south east west the main new old".split())


def site_patterns(sites: Collection[str]) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """Each listed site by its whole name, or by a word of it that no other site has."""

    out = []
    words = [w for name in sites for w in set(re.findall(r"\w+", name.casefold()))]
    for name in sites:
        called = [re.escape(name)] + [re.escape(w) for w in re.findall(r"\w+", name)
                                      if len(w) >= 3 and w.casefold() not in _GENERIC_SITE and words.count(w.casefold()) == 1]
        out.append((name.casefold(), re.compile(r"(?<!\w)(?:" + "|".join(called) + r")(?!\w)", re.IGNORECASE)))
    return tuple(out)


