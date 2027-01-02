"""How a date or time cell reads on the sheet, for the source pane only.

The parsers take a date as ISO text ("2025-01-01T00:00:00"), which stays what is read, stored and matched. This is
the text the pane prints over it: the cell's own number format where it is one this can follow, else the plain date,
with the time only when there is one.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# Excel's built-in "short date" formats (ids 14 and 22, as openpyxl names them) follow the reader's own locale on
# screen, so the file does not say how they look: they are printed as the plain date.
_LOCALE_FORMATS = {"mm-dd-yy", "m/d/yy h:mm"}

_TOKEN = re.compile(
    r'"(?P<quoted>[^"]*)"'
    r"|\\(?P<escaped>.)"
    r"|_(?P<space>.)"
    r"|\*(?P<fill>.)"
    r"|\[(?P<bracket>[^\]]*)\]"
    r"|(?P<half>AM/PM|A/P)"
    r"|(?P<code>y+|m+|d+|h+|s+)"
    r"|(?P<literal>[-/ :,.()])",
    re.IGNORECASE,
)
_COLOUR = re.compile(r"(Black|Blue|Cyan|Green|Magenta|Red|White|Yellow|Color\s*\d+)", re.IGNORECASE)
_LOCALE = re.compile(r"\$[^-]*(?:-([0-9A-Fa-f]+))?")


def shown_date(value: date | time, number_format: str | None = None) -> str:
    """The text the pane prints for a date, date-time or time cell."""

    formatted = _formatted(value, number_format) if number_format else None
    return formatted if formatted is not None else _plain(value)


def _clock(value: datetime | time) -> str:
    return value.strftime("%H:%M:%S" if value.second else "%H:%M")


def _plain(value: date | time) -> str:
    if isinstance(value, time):
        return _clock(value)
    if isinstance(value, datetime):
        day = value.date().isoformat()
        return f"{day} {_clock(value)}" if (value.hour, value.minute, value.second) != (0, 0, 0) else day
    return value.isoformat()


def _tokens(number_format: str) -> list[tuple[str, str]] | None:
    """The first section of a format as (kind, text); None when it holds something not followed here."""

    found: list[tuple[str, str]] = []
    position = 0
    english = True
    while position < len(number_format):
        if number_format[position] == ";":
            break
        match = _TOKEN.match(number_format, position)
        if match is None:
            return None
        position = match.end()
        kind = match.lastgroup or ""
        text = match.group(kind)
        if kind in ("quoted", "escaped", "literal"):
            found.append(("text", text))
        elif kind == "space":
            found.append(("text", " "))
        elif kind == "bracket":
            locale = _LOCALE.fullmatch(text)
            if locale:
                tag = int(locale.group(1) or "0", 16)
                if tag & 0xFFFF in (0xF800, 0xF400):  # the system's long date or time
                    return None
                english = tag == 0 or tag & 0x3FF == 0x09
            elif not _COLOUR.fullmatch(text):  # elapsed time ([h]) and conditions
                return None
        elif kind == "half":
            found.append(("half", text))
        elif kind == "code":
            found.append((text[0].lower(), text.lower()))
    # Month and day names in another language are not written here.
    if not english and any(k in "md" and len(t) > 2 for k, t in found):
        return None
    return found


def _formatted(value: date | time, number_format: str) -> str | None:
    if number_format.lower() in _LOCALE_FORMATS:
        return None
    tokens = _tokens(number_format)
    if tokens is None:
        return None
    codes = [i for i, (kind, _) in enumerate(tokens) if kind in ("y", "m", "d", "h", "s")]
    if not codes:
        return None
    # "m" is minutes right after hours or right before seconds, else the month.
    for at, index in enumerate(codes):
        kind, text = tokens[index]
        if kind == "m" and len(text) <= 2 and (
                (at > 0 and tokens[codes[at - 1]][0] == "h")
                or (at + 1 < len(codes) and tokens[codes[at + 1]][0] == "s")):
            tokens[index] = ("minute", text)
    kinds = {kind for kind, _ in tokens}
    if isinstance(value, time) and kinds & {"y", "m", "d"}:
        return None
    day = value if isinstance(value, date) else date(1900, 1, 1)
    clock = value.time() if isinstance(value, datetime) else value if isinstance(value, time) else time()
    twelve = "half" in kinds
    out: list[str] = []
    for kind, text in tokens:
        width = len(text)
        if kind == "y":
            out.append(f"{day.year % 100:02d}" if width <= 2 else f"{day.year:04d}")
        elif kind == "m":
            name = _MONTHS[day.month - 1]
            out.append(str(day.month) if width == 1 else f"{day.month:02d}" if width == 2
                       else name[:3] if width == 3 else name[0] if width == 5 else name)
        elif kind == "d":
            name = _DAYS[day.weekday()]
            out.append(str(day.day) if width == 1 else f"{day.day:02d}" if width == 2
                       else name[:3] if width == 3 else name)
        elif kind == "h":
            hour = (clock.hour % 12 or 12) if twelve else clock.hour
            out.append(f"{hour:02d}" if width > 1 else str(hour))
        elif kind in ("minute", "s"):
            number = clock.minute if kind == "minute" else clock.second
            out.append(f"{number:02d}" if width > 1 else str(number))
        elif kind == "half":
            half = "AM" if clock.hour < 12 else "PM"
            out.append(half if width > 3 else (text[0] if clock.hour < 12 else text[2]))
        else:
            out.append(text)
    return "".join(out)
