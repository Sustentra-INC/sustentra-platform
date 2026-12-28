"""The period an activity record of the company's workbook is for, as its own cells print it ("Q1 2024", "Mar-24",
"01/01/25 - 01/31/25", a start and an end date).

``read`` answers only when the text says one period: a month or quarter with no year takes the year of the reporting
period, and only where that leaves one answer. Anything else keeps its printed text and no dates, so it is never matched
to a bill. Pure: no I/O.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
from collections.abc import Sequence
from datetime import date

Span = tuple[date, date]
_MONTHS = {name: n for n in range(1, 13) for name in (calendar.month_abbr[n].lower(), calendar.month_name[n].lower())} | {
    "sept": 9}
_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[t ][\d:.]+)?")
_US = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})")
_SPLIT = re.compile(r"\s+(?:-|to|through|thru)\s+|(?<=\d{2})\s*-\s*(?=\d{1,2}/)")


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold().replace("–", "-").replace("—", "-")
    return " ".join(text.split())


def _day(text: str) -> date | None:
    iso, us = _ISO.fullmatch(text), _US.fullmatch(text)
    try:
        if iso:
            return date(int(iso[1]), int(iso[2]), int(iso[3]))
        if us:
            year = int(us[3])
            return date(year + 2000 if year < 100 else year, int(us[1]), int(us[2]))
    except ValueError:
        pass
    return None


def _months(year: int, first: int, last: int) -> Span:
    return date(year, first, 1), date(year, last, calendar.monthrange(year, last)[1])


def _calendar_year(reporting: Span | None) -> int | None:
    if reporting is None:
        return None
    start, end = reporting
    return start.year if (start, end) == (date(start.year, 1, 1), date(start.year, 12, 31)) else None


def _month(number: int, year: int | None, reporting: Span | None) -> Span | None:
    if year is not None:
        return _months(year, number, number)
    if reporting is None:
        return None
    spans = [_months(y, number, number) for y in range(reporting[0].year, reporting[1].year + 1)]
    inside = [s for s in spans if reporting[0] <= s[0] and s[1] <= reporting[1]]
    return inside[0] if len(inside) == 1 else None


def _year(text: str | None) -> int | None:
    return None if not text else int(text) + (2000 if len(text) == 2 else 0)


def read(text: str, reporting: Span | None, *, month: bool = False) -> Span | None:
    """The one period ``text`` names. ``month``: its column is a month's (a date there is the first of the month, a number
    the month's)."""

    clean = _clean(text)
    if month and clean.removesuffix(".0").isdigit() and 1 <= int(clean.removesuffix(".0")) <= 12:
        return _month(int(clean.removesuffix(".0")), None, reporting)
    ends = _SPLIT.split(clean)
    if len(ends) == 2:
        start, end = _day(ends[0]), _day(ends[1])
        return (start, end) if start is not None and end is not None and start <= end else None
    day = _day(clean)
    if day is not None:
        return _month(day.month, day.year, None) if month and day.day == 1 else (day, day)
    named = re.fullmatch(r"([a-z]+)\.?(?:[ -]?'?(\d{4}|\d{2}))?", clean)
    if named and named[1] in _MONTHS:
        return _month(_MONTHS[named[1]], _year(named[2]), reporting)
    numbered = re.fullmatch(r"(\d{4})-(\d{1,2})|(\d{1,2})/(\d{4})", clean)
    if numbered:
        year, number = (numbered[1], numbered[2]) if numbered[1] else (numbered[4], numbered[3])
        return _month(int(number), int(year), None) if 1 <= int(number) <= 12 else None
    quarter = re.fullmatch(r"q([1-4])(?:[ -]?'?(\d{4}|\d{2}))?|(\d{4})[ -]?q([1-4])", clean)
    own = _calendar_year(reporting)
    if quarter and own is not None:  # a quarter of a year that is not the calendar's is not said to start in January
        number, year = int(quarter[1] or quarter[4]), _year(quarter[2] or quarter[3]) or own
        return _months(year, number * 3 - 2, number * 3)
    return None


def of_record(cells: Sequence[tuple[str, str | None]], reporting: Span | None) -> dict[str, str] | None:
    """A record's period from its period cells ``(text, role)`` (role: ``start``, ``end``, ``month``,
    ``issued``: a bill's own date, no period, or None): ``{"text",
    "start"?, "end"?}``, or None when it prints none. Cells that say different periods give no dates."""

    cells = [c for c in cells if c[1] != "issued"]
    if not cells:
        return None
    text = " – ".join(dict.fromkeys(t.strip() for t, _ in cells))[:80]
    out = {"text": text}
    starts, ends = [t for t, r in cells if r == "start"], [t for t, r in cells if r == "end"]
    spans: set[Span | None] = {read(t, reporting, month=r == "month") for t, r in cells if r not in ("start", "end")}
    if starts or ends:
        first = _day(_clean(starts[0])) if len(starts) == 1 else None
        last = _day(_clean(ends[0])) if len(ends) == 1 else None
        spans = {(first, last) if first is not None and last is not None and first <= last else None}
    span = next(iter(spans)) if len(spans) == 1 else None
    if span is not None:
        out["start"], out["end"] = span[0].isoformat(), span[1].isoformat()
    return out


def span_of_reporting(start: object, end: object) -> Span | None:
    try:
        return date.fromisoformat(str(start)[:10]), date.fromisoformat(str(end)[:10])
    except ValueError:
        return None
