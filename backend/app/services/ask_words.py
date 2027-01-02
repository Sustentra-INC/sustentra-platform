"""Figures, periods and lists in words, as the screens show them. No I/O."""

from __future__ import annotations

import calendar
import math
import re
import unicodedata
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from backend.app.domain import fuel_units

# --- a record's own words ------------------------------------------------------------------------------------

_MARKS = str.maketrans({c: "’" for c in "\"“”„‟«»‹›＂〝〞〟❝❞❮❯「」『』"})


def plain(text: Any) -> str:
    """A record's text inside a sentence: never a source token, a mark or a line break of its own."""

    shown = "".join(c for c in str(text) if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cn"))
    return " ".join(shown.replace("[", "(").replace("]", ")").replace("*", "").split())


def quoted(text: Any, limit: int = 400) -> str:
    """A record's own words or a name, in quotation marks that none of its own can close: on one line, and never cut
    without saying so."""

    words = plain(text).translate(_MARKS)
    return f"“{words if len(words) <= limit else words[:limit - 1].rstrip() + '…'}”"


def named(names: Iterable[str]) -> str:
    return joined(quoted(name, 120) for name in names)


# --- figures and dates as the screens show them ---------------------------------------------------------------
# The same rules as the web app's ``utils/verificationTable.ts``: whole tonnes of CO2e, one decimal for a gas,
# MM/DD/YY for a date. Rounded here, so the model only ever sees what a screen shows.



def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _half_up(value: Any, places: int) -> float:
    """Ties away from zero on the decimal as written, as the web app's formatting does."""

    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def tonnes(value: Any) -> Any:
    if not is_number(value):
        return value
    out = math.floor(value + 0.5)
    return gas_tonnes(value) if value and not out else out  # never 0 for what is not nothing


def percent(value: Any) -> Any:
    if not is_number(value):
        return value
    out = _half_up(value, 1)
    return gas_tonnes(value) if value and not out else out


def gas_tonnes(value: Any) -> Any:
    if not is_number(value) or value == 0:
        return value
    places = 1 if abs(value) >= 0.1 else 1 - Decimal(str(value)).adjusted()
    return _half_up(value, places)


def quantity(value: Any) -> Any:
    if not is_number(value) or value == 0:
        return value
    digits = Decimal(str(value)).adjusted()
    if digits < 0:
        return _half_up(value, 3 - digits)
    out = _half_up(value, max(2, 5 - (digits + 1)))
    return int(out) if out.is_integer() else out


_SHOWN = {"gallon": "gallons", "therm": "therms", "mile": "miles", "liter": "liters", "pound": "pounds", "barrel": "barrels",
          "tco2e": "t CO2e"}


def amount(value: Any, unit: str) -> str:
    """"1,234.5 kWh". CO2e is rounded before it comes here, so it only gets its separators."""

    shown = f"{Decimal(str(value)):,f}"
    shown = shown.rstrip("0").rstrip(".") if "." in shown else shown
    if unit == "%":
        return f"{shown}%"
    unit = plain(unit)
    if len(unit) > 12 and fuel_units.canonical_unit(unit.replace("CO2e", ""), True) is None:  # words, not a unit
        return f"{shown} {quoted(unit, 40)}"
    return f"{shown} {unit if shown == '1' else _SHOWN.get(unit.casefold(), unit)}".strip()


def unit_of(text: str) -> tuple[str | None, str]:
    """(the unit a whole label names, " CO2e" when it is of that): never a unit merely mentioned inside other words."""

    shown = text.strip().replace("₂", "2")
    base = re.sub(r"(?i)\s*co2e$", "", shown)
    return fuel_units.canonical_unit(base, True), " CO2e" if base != shown else ""


def in_unit(number: Decimal, unit: str, goal: str) -> Decimal | None:
    """The number in another unit of the same kind (kWh and MWh, gal and gallons); None when they are not of one kind."""

    if unit == goal:
        return number
    (a, of), (b, other) = unit_of(unit), unit_of(goal)
    if not a or not b or of != other:
        return None
    try:
        return number if a == b else Decimal(str(fuel_units.convert_exact(number, a, b)))
    except fuel_units.UnitError:
        return None


def joined(parts: Iterable[str], last: str = "and") -> str:
    every = list(parts)
    return every[0] if len(every) == 1 else f"{', '.join(every[:-1])} {last} {every[-1]}" if every else ""


def stretch(keys: Iterable[str], last: str = "and") -> str:
    """"March, October and November 2025", "January to April and September to December 2025": four months or more in a row, or
    three that are all there is, by their ends; a year is written once, after its last month."""

    years: dict[str, list[int]] = {}
    for key in sorted(set(keys)):
        years.setdefault(key[:4], []).append(int(key[5:7]))
    out = []
    for year, held in years.items():
        runs: list[list[int]] = []
        for m in held:
            if runs and runs[-1][-1] == m - 1:
                runs[-1].append(m)
            else:
                runs.append([m])
        names: list[str] = []
        for run in runs:
            ends = len(run) > 3 or (len(run) == 3 and len(held) == 3)
            called = [calendar.month_name[m] for m in run]
            names += [f"{called[0]} to {called[-1]}"] if ends else called
        out.append(f"{joined(names, last)} {year}")
    return joined(out, last)


def day(iso: str) -> date | None:
    try:
        return date.fromisoformat(iso.strip()[:10])
    except ValueError:
        return None


def period(start: str, end: str) -> str:
    """A period in words: whole months by name, anything else by its dates (MM/DD/YY)."""

    a, b = day(start or end), day(end or start)
    if a is None or b is None or b < a:
        return ""
    if a == b:
        return a.strftime("%m/%d/%y")
    if a.day != 1 or b.day != calendar.monthrange(b.year, b.month)[1]:
        return f"{a:%m/%d/%y} to {b:%m/%d/%y}"
    first, last = (f"{calendar.month_name[x.month]} {x.year}" for x in (a, b))
    if a.year != b.year:
        return f"{first} to {last}"
    short = calendar.month_name[a.month]
    return last if a.month == b.month else f"{short} {'and' if b.month == a.month + 1 else 'to'} {last}"


def counted(n: int, one: str, many: str = "") -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def listed(heading: str, items: Sequence[str]) -> str:
    return heading + "\n\n" + "\n".join(f"- {item}" for item in items)
