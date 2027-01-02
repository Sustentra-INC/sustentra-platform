"""Figures, periods and lists in words, as the screens show them. No I/O."""

from __future__ import annotations

import calendar
import math
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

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
    return f"{shown} {unit if shown == '1' else _SHOWN.get(unit.strip().casefold(), unit)}".strip()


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


def quoted(text: str, limit: int = 400) -> str:
    """A record's own words, in quotation marks, on one line and never cut without saying so."""

    words = " ".join(str(text).split())
    return f"“{words if len(words) <= limit else words[:limit - 1].rstrip() + '…'}”"


def listed(heading: str, items: Sequence[str]) -> str:
    return heading + "\n\n" + "\n".join(f"- {item}" for item in items)
