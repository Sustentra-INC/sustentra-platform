"""Scope 2 purchased electricity: deterministic extraction for CT-S2-ELEC.

Reads utility electricity bills for the location-based inputs listed in "Data from
Evidence (Scope 2)" of the GHG Required Data workbook:

    determinant  facility_name, service_address, supplier_name (the utility)
    matching key account_number
    prorate      service_period_start, service_period_end
    input        energy_type, activity_quantity, activity_unit

Market-based inputs (certificate coverage, REC retirement statements) come from the
company workbook and certificate documents, not the bill, so they are not read here.

The layout engine (visual rows, label/value lookup, usage tables, bounding boxes) is
the EXT-001 one; this module swaps the vocabulary. The energy type is electricity and
a quantity only counts when its unit is kWh or MWh. Quantities are normalized to MWh
because grid emission factors (eGRID, EPA GHG Emission Factors Hub) are per MWh.
Demand (kW), reactive power (kVARh) and power/load factors are never read as
consumption.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services import bill_notes
from backend.app.services.stationary_combustion_extractor import (
    _GREETING,
    _MAIL_HEADER,
)
from backend.app.services.stationary_combustion_extractor import (
    _ALL_LABELS as _BASE_LABELS,
)
from backend.app.services.stationary_combustion_extractor import (
    _GENERIC_PRODUCT_HEADERS,
    _block_names,
    _STREET_LINE_RE,
    _is_a_site_name,
    _name_key,
    CONF_LETTERHEAD,
    CONF_NEXT_CELL,
    CONF_SAME_CELL,
    DOCUMENT_FIELDS,
    DOCUMENT_TITLE_WORDS,
    ELECTRIC_UNITS,
    Cell,
    HALT_UNREADABLE,
    HALT_UNSUPPORTED,
    POSSIBLE_DOUBLE_COUNT,
    RECORD_FIELDS,
    ExtractionOutcome,
    Located,
    Row,
    StationaryCombustionExtractor,
    _PRODUCT_HEADERS,
    UsageRecord,
    with_blank_rows,
    _norm,
    parse_dates,
    parse_number,
    record_number,
    scale_said,
)

CANONICAL_TYPE_ID = "CT-S2-ELEC"
ENERGY_TYPE = "electricity"
TARGET_UNIT = "MWh"

# Whole-word electricity cues. "Electric" also covers utility names such as
# "Pacific Gas and Electric", which is fine: on this document type the energy is power.
_ELECTRIC_RE = re.compile(r"(?<![a-z0-9])(electricity|electrical|electric|kwh|mwh|kilowatt[- ]hours?)(?![a-z0-9])")

ENERGY_TYPE_LABELS: tuple[tuple[str, ...], ...] = (
    ("energy type", "service type", "commodity", "utility type", "service"),
)
# The workbook's common labels ("Total kWh", "kWh Used", "Usage (kWh)", "Total Usage",
# "Total Consumption", "Billed kWh", "kWh This Period") plus their usual longer forms, then
# generic fallbacks. The longest label that prefixes a cell wins, so "Total kWh Used" needs
# its own entry: "total kwh" alone would leave "Used" behind and read the cell as a phrase.
QUANTITY_LABELS: tuple[tuple[str, ...], ...] = (
    ("total kwh used", "total kwh billed", "total kwh consumed", "kwh used this period", "kwh this period",
     "total kwh", "kwh used", "kwh consumed", "kwh delivered", "billed kwh", "net kwh",
     "total mwh used", "total mwh", "mwh used",
     "total electricity consumption", "total electricity used", "electricity consumption", "electricity used",
     "total energy used", "energy consumption", "energy used", "energy usage",
     "total usage", "total consumption", "billed usage", "usage", "consumption", "kwh"),
)


# A labelled total-usage line: "Total usage this period: 272,759 kWh", "Electricity used for the billing period:
# 41,200 kWh", "Net consumption (kWh): 9,100". The label is a usage word, optionally led by total / net / billed and
# followed by a "this ... period" phrase; anything else in the label (last year, average, peak, demand, a month)
# is not this bill's usage, and the value must carry its own kWh or MWh unit.
# "thousand", "thousands", "'000", "'000s", "(000)", "(000s)", "000s": a unit given in thousands.
_K = r"(?:thousands?|['\u2019]000s?|\(000s?\)|000s)"
_X1000 = r"[x\u00d7*]\s*1,?000(?![\d,.])"  # "kWh x 1000": a figure to be multiplied by 1,000
_K_AFTER = rf"(?:\(\s*(?:thousands?|['\u2019]?000s?|{_X1000})\s*\)|{_K}|{_X1000})"  # after the unit: "kWh ('000)", "kWh (000)", "kWh thousands"
_SPACES = "\u00a0\u2007\u2009\u202f "  # a space, no-break space, figure space, thin space, narrow no-break space
_USAGE_LABEL = (
    r"(?:(?:total|net|billed|metered|current)\s+)?(?:(?:electric(?:ity)?|energy)\s+)?"
    r"(?:usage|use|used|consumption|consumed)"
    r"(?:\s+(?:this|for\s+the|for\s+this|during\s+the|during\s+this|in\s+the|in\s+this)\s+"
    r"(?:(?:billing|service|statement|usage|read|reading)\s+)?(?:period|cycle))?"
    rf"(?:\s*\(\s*(?:{_K}\s*)?(?:kwh|mwh)(?:\s*{_K_AFTER})?\s*\))?")
# A figure with its unit. A thousands-spaced figure ("186 420 kWh") is one number; a unit given in thousands
# ("'000 kWh", "thousand kWh", "kWh ('000)") sits around kWh and is read by ``_thousands_marker``.
_USAGE_VALUE = (rf"(?P<num>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|[1-9]\d{{0,2}}(?:[{_SPACES}]\d{{3}})+(?:\.\d+)?"
                rf"|\d+(?:\.\d+)?)\s*(?P<scale>{_K}\s*)?(?P<unit>kwh|mwh)"
                rf"(?:\s*{_K_AFTER})?(?![a-z0-9])")
_TOTAL_USAGE_LINE = re.compile(rf"^{_USAGE_LABEL}\s*[:=]\s*{_USAGE_VALUE}", re.IGNORECASE)
_TOTAL_USAGE_LABEL_ONLY = re.compile(rf"^{_USAGE_LABEL}\s*:?\s*$", re.IGNORECASE)
_TOTAL_USAGE_VALUE_ONLY = re.compile(rf"^{_USAGE_VALUE}$", re.IGNORECASE)


# A heading that names a service: the total-usage line under one that is not electricity is not this reader's.
_ELECTRIC_HEADING_RE = re.compile(r"\b(?:electric|electricity|electrical|power)\b")
_FUEL_CHARGE_RE = re.compile(
    r"\b(?:fuel|power|energy)\s+(?:and\s+purchased\s+power\s+)?(?:cost\s+)?(?:adjustment|recovery|cost|charge|surcharge|clause|factor)s?"
    r"(?:\s+(?:clause|charge|factor|rider))?\b")
_OTHER_SERVICE_HEADING_RE = re.compile(
    r"\b(?:natural gas|gas|propane|water|sewer|sewage|wastewater|steam|chilled|heating oil|fuel oil|oil|fuel|diesel)\b")

# Words that name an electric utility in a plain-text letterhead ("Riverside Electric Utility",
# "Valley Power and Light", "Southern California Edison", "Pedernales Electric Cooperative").
_SENTENCE = re.compile(r"^\s*(?:your|thank|please|this|here|we|you)\b|\b(?:is|are|was|were)\b", re.IGNORECASE)
_UTILITY_NAME_RE = re.compile(
    r"\b(company|co\.|inc\.?|llc|ltd\.?|corp\.?|utility|utilities|power|light|electric|energy|edison"
    r"|cooperative|co-op|authority)\b",
    re.I,
)


# Street-type and direction words, written out, so "100 Main St" and "100 Main Street" are one site.
_STREET_WORDS = {
    "st": "street", "str": "street", "ave": "avenue", "av": "avenue", "rd": "road", "blvd": "boulevard", "dr": "drive",
    "ln": "lane", "ct": "court", "hwy": "highway", "pkwy": "parkway", "pl": "place", "cir": "circle",
    "ter": "terrace", "trl": "trail", "sq": "square", "ste": "suite", "rte": "route", "tpke": "turnpike",
    "expy": "expressway", "ext": "extension", "aly": "alley", "cres": "crescent", "plz": "plaza",
    "n": "north", "s": "south", "e": "east",
    "w": "west", "ne": "northeast", "nw": "northwest", "se": "southeast", "sw": "southwest",
}
_DIRECTIONS = frozenset({"north", "south", "east", "west", "northeast", "northwest", "southeast", "southwest"})


_UNIT_PART = re.compile(r"^(?:suite|ste|unit|apt|apartment|floor|fl|bldg|building|#)\b", re.IGNORECASE)
_UNIT_WORD = re.compile(r"(?<![\w])(?:#\s*|(?:unit|suite|ste|apt|apartment)\.?\s*#?\s*)(?=\w)", re.IGNORECASE)
# "Bldg A", "Building A", "Floor 2", "Fl 2": the kind is kept with the identifier, so "Bldg A" and "Floor A" differ.
_KIND_WORD = re.compile(r"(?<![\w])(bldg|building|floor|fl)\.?\s*#?\s*(\w+)", re.IGNORECASE)
_KIND_KEY = {"bldg": "bldg", "building": "bldg", "floor": "floor", "fl": "floor"}
_ORDINALS = {"first": "1st", "second": "2nd", "third": "3rd", "fourth": "4th", "fifth": "5th", "sixth": "6th",
             "seventh": "7th", "eighth": "8th", "ninth": "9th", "tenth": "10th", "eleventh": "11th", "twelfth": "12th"}


_STREET_TYPES = frozenset({"street", "avenue", "road", "boulevard", "drive", "lane", "court", "highway", "parkway",
                           "place", "circle", "terrace", "trail", "square", "way", "plaza", "pike", "route", "row",
                           "turnpike", "expressway", "loop", "walk", "path", "alley", "crescent"})
# A type written before its number ("Route 9", "Highway 9 North", "Rte 1"): the number is part of the street.
_NUMBERED_TYPES = frozenset({"route", "highway", "turnpike", "expressway", "interstate"})
_SELF_TYPED = frozenset({"broadway"})  # a name that is its own type: "100 Broadway"
_ROUTE_NUMBER = re.compile(r"^\d{1,4}[a-z]?$")
_TRAILING_STATE_ZIP = re.compile(r"\s+(?:[A-Za-z]{2}\s+)?\d{5}(?:-\d{4})?$|\s+[A-Za-z]{2}$")


def _kind_units(text: str) -> str:
    return _KIND_WORD.sub(lambda m: f" unit {_KIND_KEY[m.group(1).lower()]}{m.group(2).lower()} ", text)


def _street_end(words: list[str]) -> int | None:
    """The index of the last word of the street name (its type, a route number after a numbered type, a direction
    after either), or None when no street type is found."""

    for i, word in enumerate(words):
        if i == 0:
            continue
        end: int | None = None
        if word in _SELF_TYPED and i == 1:
            end = i
        elif word in _NUMBERED_TYPES and i + 1 < len(words) and _ROUTE_NUMBER.match(words[i + 1]):
            end = i + 1  # "Route 9", "Highway 9", "County Route 5"
        elif i >= 2 and word in _STREET_TYPES:
            end = i
            if i + 1 < len(words) and _ROUTE_NUMBER.match(words[i + 1]) and not re.fullmatch(r"\d{5}", words[i + 1]):
                end = i + 1  # "County Road 5"
        if end is not None:
            if end + 1 < len(words) and words[end + 1] in _DIRECTIONS | {"extension"}:
                end += 1  # "100 Main St N" and "100 Main St S" are two streets; "100 Main St Ext" is a third
            return end
    return None


def _street_and_unit(address: str) -> tuple[str, str]:
    """(street number and name, unit) of an address, ignoring case, punctuation, abbreviations, a name before the
    number, and whatever follows the street: city, state and zip, with or without commas. A unit written "#2",
    "Unit 2", "Suite 2", "Ste 2" or "Apt 2" is one thing; "Fifth" and "5th" are one street. A building or floor keeps
    its kind ("Bldg A", "Floor 2")."""

    parts = [part.strip() for part in address.split(",") if part.strip()]
    start = next((i for i, part in enumerate(parts) if re.match(r"\d", part)), 0)
    parts = parts[start:] or [address]
    unit = ""
    for part in parts[1:]:
        if _UNIT_PART.match(part):
            unit = " ".join(_name_key(_UNIT_WORD.sub(" ", _kind_units(part))).replace("unit ", "", 1).split()[:1])
            break
    head = _UNIT_WORD.sub(" unit ", _kind_units(parts[0]))
    words = [_ORDINALS.get(word, word) for word in _name_key(head).split()]
    words = [_STREET_WORDS.get(word, word) for word in words]
    if "unit" in words:
        at = words.index("unit")
        unit = unit or (words[at + 1] if at + 1 < len(words) else "")
        words = words[:at]
    end = _street_end(words)
    if end is not None:
        words = words[:end + 1]  # what follows the street is the city, state and zip
    else:
        words = _TRAILING_STATE_ZIP.sub("", " ".join(words)).split()
    return " ".join(words), unit


def _city(address: str) -> str:
    """The first word of the city written after the street ("100 Main St, Springfield IL" -> "springfield"), or ""."""

    parts = [part.strip() for part in address.split(",") if part.strip()]
    start = next((i for i, part in enumerate(parts) if re.match(r"\d", part)), 0)
    parts = parts[start:] or [address]
    words = [_STREET_WORDS.get(w, w) for w in _name_key(_UNIT_WORD.sub(" unit ", _kind_units(parts[0]))).split()]
    if "unit" in words:
        words = words[:words.index("unit")]
    end = _street_end(words)
    rest = [" ".join(words[end + 1:])] if end is not None else []
    for part in parts[1:]:
        if not _UNIT_PART.match(part) and not re.match(r"\d", part):
            rest.append(part)
    for text in rest:
        for word in _name_key(text).split():
            if word in _DIRECTIONS or word.isdigit() or len(word) < 3:
                continue
            return word
    return ""


def _site_key(address: str) -> str:
    street, unit = _street_and_unit(address)
    return f"{street} unit {unit}" if unit else street


def _is_prefix(short: str, long: str) -> bool:
    a, b = short.split(), long.split()
    return len(a) >= 2 and len(a) < len(b) and b[:len(a)] == a and a[0][:1].isdigit()


def _same_street(short: str, long: str) -> bool:
    """One street written shorter: "100 main" and "100 main street". The number and name are the same and what the
    longer adds is its street type, nothing else: "100 oak" is not "100 oak ridge road", "100 main street" is not
    "100 main street extension", "100 broadway" is not "100 broadway east" (``_streets_unclear`` holds those)."""

    return _is_prefix(short, long) and len(long.split()) == len(short.split()) + 1 \
        and long.split()[-1] in _STREET_TYPES


def _street_groups(streets: set[str]) -> dict[str, str] | None:
    """Each street mapped to the one it is written out as (a shorter form to its longer one), or None when a shorter
    form fits two longer ones that differ ("100 main street" beside "... north" and "... south")."""

    out = {street: street for street in streets}
    for short in sorted(streets, key=len):
        longer = [s for s in streets if _same_street(short, s)]
        longest = [s for s in longer if not any(_same_street(s, t) for t in longer)]
        if len(longest) > 1:
            return None
        if longest:
            out[short] = longest[0]
    return out


def _site_keys(addresses: Sequence[str]) -> dict[str, str]:
    """A key for each address. Addresses of one street number and name are one site, unless every one of them names a
    unit and the units differ (then each unit is a site): "100 Main St, Suite 100" and "100 Main St" are not two.
    A street written shorter ("100 Main" beside "100 Main St") is the same street. Streets that cannot be told apart
    that way keep their own keys (``_streets_unclear`` says so)."""

    info = {address: _street_and_unit(address) for address in addresses}
    groups = _street_groups({street for street, _ in info.values()}) or {s: s for s, _ in info.values()}
    info = {a: (groups[street], unit) for a, (street, unit) in info.items()}
    out: dict[str, str] = {}
    for street in {street for street, _ in info.values()}:
        members = [a for a, (st, _) in info.items() if st == street]
        units = {info[a][1] for a in members}
        split = len(units) > 1 and "" not in units
        for a in members:
            out[a] = f"{street} unit {info[a][1]}" if split else street
    return out


def _streets_unclear(addresses: Sequence[str]) -> bool:
    """True when the streets cannot be told apart safely: a short form fits two longer ones, or one street name is
    written with two different cities ("100 Main St, Springfield" and "100 Main St, Dayton"): held, never one."""

    streets = {_street_and_unit(a)[0] for a in addresses}
    if _street_groups(streets) is None:
        return True
    if any(_is_prefix(short, long) and not _same_street(short, long) for short in streets for long in streets):
        return True  # "100 Oak" beside "100 Oak Ridge Rd": the shorter may be either street
    by_street: dict[str, set[str]] = {}
    for address in addresses:
        city = _city(address)
        if city:
            by_street.setdefault(_street_and_unit(address)[0], set()).add(city)
    return any(len(cities) > 1 for cities in by_street.values())


_NET_LINE_RE = re.compile(r"^net\s+(?:[a-z]+\s+)?(?:usage|use|used|consumption|energy|kwh|mwh)\b")


def _is_net_line(row: Row) -> bool:
    """A "Net usage: 9,000 kWh" line: a figure after a label that begins with "net"."""

    return len(row.cells) <= 3 and any(_NET_LINE_RE.match(_norm(c.text)) for c in row.cells[:1]) \
        and any(re.search(r"\d", c.text) for c in row.cells)


_OTHER_PERIOD_RE = re.compile(
    r"\b(?:last|prior|previous|history|annual|average|avg|year|years|12[- ]month|twelve[- ]month|to date|ytd)\b")
# A label that says the figure is this bill's own ("Usage this period", "Total usage for the billing period").
_THIS_PERIOD_RE = re.compile(
    r"\b(?:this|current)\s+(?:(?:billing|service|statement|usage|read|reading)\s+)?(?:period|cycle|bill|statement)\b"
    r"|\bfor\s+(?:the|this)\s+(?:billing|service|statement)\s+(?:period|cycle)\b")
_ENERGY_FIGURE_RE = re.compile(r"\d\s*(?:kwh|mwh)\b")
_CURRENT_COLUMN_RE = re.compile(r"\b(?:this|current|present|billed|actual)\b")
# A column of another period's figures. ("Previous" alone is a meter reading, not another period.)
_LAST_PERIOD_COLUMN_RE = re.compile(
    r"\b(?:last|prior|previous)\s+(?:year|month|period|bill|billing\s+period)\b|\bsame\s+(?:month|period)\b"
    r"|\byears?\s+ago\b|\b12[- ]month\b|\byear[- ]to[- ]date\b|\bytd\b|\baverage\b")


# A bare heading (one cell, no figure, a few words) that names another period: "Last year", "12 Month Usage History",
# "Your usage over the last 12 months", "Comparison to last year", "Year ago", "Last year - January 2024". The words
# are searched for, not matched whole: headings are written many ways.
_OTHER_HEADING_WORDS = re.compile(
    r"\b(?:last|prior|previous|past)\s+(?:year|month|period|bill|billing\s+period|cycle|(?:\d{1,2}|twelve|thirteen)\s+months?)\b"
    r"|\b(?:a\s+)?years?\s+ago\b|\bhistor(?:y|ical)\b|\b(?:12|13|24|twelve|thirteen)[- ]months?\b|\bcompar(?:ison|isons|ed)\b"
    r"|\byear[- ]to[- ]date\b|\bytd\b|\bannual\b|\bsame\s+(?:period|month)\s+last\s+year\b")
# Lines that are not headings whatever they say: a balance, a payment, a meter reading, a due date, a thank-you.
_NOT_A_HEADING = re.compile(r"[$\u20ac\u00a3]|\b(?:payments?|paid|pay|balance|readings?|read|due|amount|thank|thanks)\b")
HEADING_WORDS = 8  # a heading is short; a longer line is a sentence
_THIS_HEADING_RE = re.compile(
    r"(?:your\s+)?(?:this|current)\s+(?:year|month|period|billing\s+period|bill|cycle|statement|charges|usage"
    r"|(?:period|month)['\u2019]?s?\s+(?:charges|usage))(?:\s+(?:usage|charges))?")


def _bare_heading(text: str) -> str:
    """A line's text as a heading: lower case, without a closing colon or a trailing parenthesis."""

    return re.sub(r"\s*\([^)]*\)\s*$", "", _norm(text).strip(" :")).strip(" :")


def _is_other_heading(text: str, this_line: bool = False) -> bool:
    """A bare heading line that names another period (see ``_OTHER_HEADING_WORDS``): no kWh figure, at most
    ``HEADING_WORDS`` words, and nothing of a balance, a payment or a meter reading."""

    low = _norm(text).strip(" :")
    heading = _bare_heading(text)
    if not heading or _ENERGY_FIGURE_RE.search(low) or len(heading.split()) > HEADING_WORDS:
        return False
    if _NOT_A_HEADING.search(low) or _THIS_HEADING_RE.fullmatch(heading):
        return False
    if this_line and re.match(r"compared\s+(?:with|to)\b", heading):
        return False  # "Compared with last year" above a line that says it is this period's: a remark, not a block heading
    return _OTHER_HEADING_WORDS.search(low) is not None


def _is_this_heading(text: str) -> bool:
    """"This year", "Current period", "This period", "Current charges": a heading of this bill's block."""

    return _THIS_HEADING_RE.fullmatch(_bare_heading(text)) is not None


def _own_label(row: Row) -> str:
    """The words a row's first cell puts before its figure: "usage this period" of "Usage this period: 12,000 kWh"."""

    text = _norm(row.cells[0].text) if row.cells else ""
    return re.split(r"[:=]|\d", text, maxsplit=1)[0].strip()


def _own_label_says_this(row: Row) -> bool:
    label = _own_label(row)
    return _THIS_PERIOD_RE.search(label) is not None and _OTHER_PERIOD_RE.search(label) is None


def _heading_block(rows: Sequence[Row], position: int) -> bool | None:
    """Whether the line sits in a block opened by a heading that names another period ("Last year", "Last year (Jan
    2024)", "Same period last year", "Prior year"): True, whatever the line calls itself, even when lines without a
    figure stand between (a "Period: Jan 2024" line). False in a block opened by "This year", "Current period" or
    "This period". The block ends at a line with a figure of its own (the first one belongs to the heading), at a
    table header or at a page break: None, the line is judged by its own label."""

    page = rows[position].page
    for above in range(position - 1, max(position - 9, -1), -1):
        row = rows[above]
        if row.page != page:
            return None
        text = _norm(row.text)
        if _ENERGY_FIGURE_RE.search(text):
            return None
        if len(row.cells) >= 2 and not re.search(r"\d", text):
            return None  # the header of a table
        if len(row.cells) != 1:
            continue
        if _is_this_heading(text):
            return False
        if _is_other_heading(text, _own_label_says_this(rows[position])):
            return True
    return None


def _about_another_period(rows: Sequence[Row], position: int) -> bool:
    """A usage line right under a heading about another period ("Your last 12 months", "Usage history"). A line that
    says in its own label that it is this period's ("Usage this period") is this bill's wherever it stands, and a line
    above that carries a kWh figure of its own ("Average daily usage: 387 kWh") is a line, not a heading."""

    decided = _heading_block(rows, position)
    if decided is not None:
        return decided
    label = _own_label(rows[position])
    says_this = _THIS_PERIOD_RE.search(label) is not None and _OTHER_PERIOD_RE.search(label) is None
    if says_this:
        # "Usage this period" is this bill's wherever it stands, except right under a heading that names another
        # period ("Last year", "Same period last year"): then the line is that period's, whatever it calls itself.
        if position > 0 and rows[position - 1].page == rows[position].page:
            if len(rows[position - 1].cells) == 1 and _is_other_heading(rows[position - 1].text, True):
                return True
        return False
    if any(not _ENERGY_FIGURE_RE.search(_norm(c.text)) and _OTHER_PERIOD_RE.search(_norm(c.text))
           for c in rows[position].cells):
        return True  # "Your last 12 months | Total usage: 3,200,000 kWh": the box title sits on the line
    page = rows[position].page
    for above in range(position - 1, max(position - 3, -1), -1):
        if rows[above].page != page:
            break
        text = _norm(rows[above].text)
        if _ENERGY_FIGURE_RE.search(text):
            if _own_label_says_this(rows[above]):
                return False  # a line that is this period's own ends the block of the heading above it
            continue  # a line with a figure of its own ("Average daily usage: 387 kWh") is a line, not a heading
        if len(rows[above].cells) == 1 and _is_this_heading(text):
            return False  # "This year", "Current period", "Current charges": this bill's block
        if len(rows[above].cells) == 1 and _is_other_heading(text, _own_label_says_this(rows[position])):
            return True  # only a bare heading names another period: a balance, a reading or a date above does not
    return False


# --- figures ---------------------------------------------------------------------------------------------------
# A figure whose thousands are separated by a space ("186 420"), a no-break space or a thin space is one number: exactly
# three digits per group. Three or more groups with plain spaces ("12 345 678") are more likely separate figures (the
# columns of a table) than one number, so they are never joined.
_SPACED_FIGURE = re.compile(
    rf"(?<![\w.,])(?P<int>[1-9]\d{{0,2}}(?:[{_SPACES}]\d{{3}})+)(?P<dec>[.,]\d+)?(?!\d)(?![{_SPACES}]\d)")
_AMBIGUOUS = object()
# Three or more groups with plain spaces ("12 345 678", "12 345 678 kWh"), wherever the figure was found.
_PLAIN_RUN_RE = re.compile(r"[-(]?\d{1,3}(?: \d{3}){2,}(?:[.,]\d+)?\)?(?:\s*[A-Za-z][\w ./]*)?")


def _joined_figure(match: re.Match[str]) -> Any:
    """The figure of a thousands-spaced match written with commas ("186,420"), or ``_AMBIGUOUS``."""

    whole = match.group("int")
    if whole.count(" ") >= 2:
        return _AMBIGUOUS
    digits = re.sub(f"[{_SPACES}]", "", whole)
    decimal = match.group("dec") or ""
    return digits + decimal if decimal.startswith(",") else f"{int(digits):,}{decimal}"


def _join_spaced(figure: str) -> str | None:
    """``figure`` ("186 420", "186\u00a0420") as "186,420"; any other text unchanged; None for an ambiguous run
    ("12 345 678"), which is not read."""

    match = _SPACED_FIGURE.fullmatch(figure.strip())
    if match is None:
        return figure
    joined = _joined_figure(match)
    return None if joined is _AMBIGUOUS else str(joined)


# A unit given in thousands: "'000 kWh", "thousand kWh", "kWh ('000)", "kWh (000s)", "kWh in thousands".
_THOUSANDS_UNIT = re.compile(
    r"(?<![\d,.])(?:thousands?|['’]000s?|\(000s?\)|000s)\s*(?:of\s+)?(?:kwh|mwh|kilowatt)"
    r"|(?:kwh|mwh)\s*(?:\(\s*(?:thousands?|['’]?000['’]?s?)\s*\)|thousands?\b|['’]000s?|000s\b"
    r"|\(?\s*in\s+thousands?\b|,\s*(?:['’]000s?|000s\b|(?:in\s+)?thousands?\b))"
    r"|[(\[]\s*000\s+(?:of\s+)?(?:kwh|mwh)")
# "kWh x 1000" / "kWh (x1,000)": said right after the unit, and only where nothing prices the figure.
_X1000_UNIT = re.compile(r"(?:kwh|mwh)\s*\(?\s*" + _X1000)
_X1000_AFTER_FIGURE = re.compile(r"\d\s*(?:kwh|mwh)\s*\(?\s*" + _X1000)
_PRICING = re.compile(r"[$\u00a2\u20ac\u00a3]|/\s*(?:kwh|mwh)|\b(?:price|prices|pricing|rate|rates|per|tariff|charge|charges|cost|costs|amount|"
                      r"blocks?|multiplier|constant)\b")
# A line of the sheet that says its energy figures are in thousands ("All usage in thousands of kWh").
_THOUSANDS_NOTE = re.compile(r"\b(?:in|of|x|\()\s*(?:thousands?|['’]000s?|000s|000\))|(?<![\w.,])" + _X1000)
_MONEY_WORDS = re.compile(r"[$€£]|\b(?:usd|eur|gbp|dollars?|costs?|amounts?|charges?|currency|revenue|prices?|pricing|"
                          r"rates?|per|tariffs?)\b")
_ENERGY_WORDS = re.compile(r"\b(?:kwh|mwh|kilowatt|usage|consumption|energy|quantit(?:y|ies))\b")
_NOTE_UNITS = re.compile(r"\b(kvarh|kvah|kwh|mwh|gwh|kilowatt[- ]hours?)\b")
_READING_WORDS = re.compile(r"\b(?:reading|readings|read|previous|prior|opening|closing|begin|beginning|start)\b")
THOUSANDS_KEY = "thousands"  # UsageRecord.extra: where the record's unit says it is in thousands


_THOUSANDS_MARK = re.compile(
    r"(?<=[(\[,])\s*000(?=\s+(?:kwh|mwh)|\s*[)\]])|(?<![\d,.])(?:\(\s*(?:(?:in\s+)?thousands?|['’]?000s?)\s*\)|(?:thousands?(?:\s+of)?|['’]000s?|000s)(?![a-z0-9])|" + _X1000 + r")",
    re.IGNORECASE)


def _without_thousands(text: str | None) -> str | None:
    """``text`` without a thousands marker ("'000 kWh" gives "kWh"); other text is unchanged."""

    if not text or not re.search(r"kwh|mwh", text, re.IGNORECASE):
        return text
    return " ".join(_THOUSANDS_MARK.sub(" ", text).split())


def _says_thousands(text: str | None) -> bool:
    low = _norm(text or "")
    if not low:
        return False
    return (_THOUSANDS_UNIT.search(low) is not None
            or (_X1000_UNIT.search(low) is not None and _PRICING.search(low) is None))


def _is_thousands_note(text: str) -> bool:
    low = _norm(text)
    return (_THOUSANDS_NOTE.search(low) is not None and _ENERGY_WORDS.search(low) is not None
            and _MONEY_WORDS.search(low) is None)


def detect_electricity(text: str) -> tuple[str, str] | None:
    """(energy_type, matched cue) when ``text`` names electricity, else None."""

    match = _ELECTRIC_RE.search(_norm(text))
    return (ENERGY_TYPE, match.group(0)) if match else None


# Time-of-use lines that are parts of a total ("On-Peak kWh", "Off-Peak kWh", "Part-Peak", "Shoulder").
_COMPONENT_RE = re.compile(
    r"(?<![a-z])(?:(?:on|off|mid|part|super[- ]?off)[- ]?peak|shoulder|peak)(?![a-z])")
_TOTAL_RE = re.compile(r"^total(?![a-z])")
TOU_TOLERANCE = 0.005  # parts add up to their total within half a percent
TOU_NOTE = ("Time-of-use lines (on-peak, off-peak) were read as separate records because no total line adds "
            "up to them. Check that none of them is counted twice.")
# The header text of a table row's context ("Meter | Register | Usage | <row text>"), the row's own cells excluded.
_HEADER_SEPARATOR = " | "


def _labels(record: UsageRecord) -> list[str]:
    """The text cells of the record's row (the quantity cell and bare numbers left out)."""

    row = record.quantity.row
    if row is None:
        return []
    return [_norm(cell.text) for cell in row.cells
            if cell not in record.quantity.cells and re.search(r"[a-z]", _norm(cell.text))]


def _is_part(record: UsageRecord) -> bool:
    """A time-of-use line: the peak label can sit in any text cell of the row (the register or the
    description, not only the first), and a row that is a part is never also a total."""

    return any(_COMPONENT_RE.search(label) for label in _labels(record))


def _is_total(record: UsageRecord) -> bool:
    return not _is_part(record) and any(_TOTAL_RE.match(label) for label in _labels(record))


def _block_key(record: UsageRecord) -> str:
    context = record.quantity.context or ""
    return context.split(_HEADER_SEPARATOR, 1)[0]


def _blocks(records: list[UsageRecord]) -> list[list[UsageRecord]]:
    """Records grouped by table and meter: a new block starts when the table header changes or a different
    meter id begins (a line with no meter id belongs to the meter above it)."""

    blocks: list[list[UsageRecord]] = []
    meter: str | None = None
    for record in records:
        hint = _norm(record.hint) if record.hint else None
        if hint is not None and (_COMPONENT_RE.search(hint) or _TOTAL_RE.match(hint)):
            hint = None  # a peak or total label in the meter column is a line, not another meter
        new = (not blocks or _block_key(blocks[-1][0]) != _block_key(record)
               or (hint is not None and meter is not None and hint != meter)
               or (_is_total(record) and any(_is_total(r) for r in blocks[-1])))  # a second total: a table again
        if new:
            blocks.append([])
            meter = None
        blocks[-1].append(record)
        if hint is not None:
            meter = hint
    return blocks


# A meter detail table: "Meter | Previous read | Current read | Multiplier | kWh used".
_METER_HEADER_RE = re.compile(r"^meter(?:\s*(?:number|no\.?|id|#))?$")
_READ_HEADER_RE = re.compile(r"^(?:previous|prior|present|current|start|end)(?:\s+meter)?(?:\s+read(?:ing)?)?$")
_USED_HEADER_RE = re.compile(r"^(?:(kwh|mwh)\s+(?:used|usage|consumed)|(?:usage|used|consumption)\s*\(?(kwh|mwh)\)?)$")
_FIGURE_WITH_UNIT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:kwh|mwh)\b")
_MONTH_YEAR_RE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?[ -]((?:19|20)\d\d)\b", re.IGNORECASE)
_SITE_LABEL_RE = re.compile(
    r"\b(?:service|premises?|site|facility|supply) (?:address|location)\b|\b(?:remit|bill to|mail)")
_MONEY_AMOUNT_RE = re.compile(r"[$€£]\s?\d")
_TOTAL_CELL_RE = re.compile(r"\b(?:total|usage|subtotal)\b")
_ACCOUNT_IN_LINE_RE = re.compile(r"\baccount(?:\s*(?:number|no\.?|#))?\s*:?\s*([A-Z0-9][A-Z0-9-]*\d[A-Z0-9-]*)", re.IGNORECASE)
_DAY = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}"
_SERVICE_DATES_RE = re.compile(rf"\b(?:service|billing period)\b:?\s*({_DAY})(?:,\s*(\d{{4}}))?\s*(?:to|-|–)\s*({_DAY}),\s*(\d{{4}})",
                               re.IGNORECASE)


def _under(cell: Cell, at: int, header: Cell, header_at: int) -> bool:
    """Whether a cell stands in a header cell's column: by place on the page, else by position in the row."""

    if cell.box and header.box:
        return (cell.box["left"] < header.box["left"] + header.box["width"] + 0.005
                and header.box["left"] < cell.box["left"] + cell.box["width"] + 0.005)
    return (cell.column if cell.column is not None else at) == (header.column if header.column is not None else header_at)


class ElectricityExtractor(StationaryCombustionExtractor):
    """Builds CT-S2-ELEC candidates: one record per metered usage line (or one per bill)."""

    _tou_headings: dict[int, str] = {}  # id of a table's only record -> the time-of-use label on the row above its header
    _hold_note: str | None = None  # why an electricity bill was held (set while reading, read when nothing was read)

    CANONICAL_TYPE_ID = CANONICAL_TYPE_ID
    SUMS_TIME_OF_USE = True  # on-/off-peak columns with no total: their sum, flagged summed_time_of_use
    PRODUCT_HEADERS: tuple[str, ...] = _PRODUCT_HEADERS  # exactly as before: a "Fuel Type" column is the stationary reader's alone
    RUN_LOG_WITHOUT_FUEL = False  # a run log with no fuel named is stationary fuel use only
    CHECKS_UNIT_FIT = False  # the fuel-and-unit fit rule is the combusted fuels' alone
    TWO_COLUMN_USAGE = False  # "Month | kWh" stays unread here: Scope 2 reads tables of three or more columns
    HEADLINE_QUANTITY = False  # only the natural gas reader reads a number in large type over a unit
    PERIOD_ROWS = False  # quarters and months listed one per row are read only for stationary fuel
    INLINE_TOTAL_QUANTITY = False  # ... or "TOTAL 1,273.1 THERMS" inside a line of a statement
    FUEL_LABEL_GROUPS = ENERGY_TYPE_LABELS
    QUANTITY_LABEL_GROUPS = QUANTITY_LABELS
    QTY_EXCLUDE = StationaryCombustionExtractor.QTY_EXCLUDE + (
        "demand", "kvar", "power factor", "load factor",
    )
    ALL_LABELS = _BASE_LABELS + tuple(
        label for group in (ENERGY_TYPE_LABELS + QUANTITY_LABELS) for label in group
    )

    def _fuel(self, text: str) -> tuple[str, str] | None:
        return detect_electricity(text)

    def _quantity_header_score(self, text: str) -> int:
        score = super()._quantity_header_score(text)
        # Time-of-use bills list on-peak, off-peak and total kWh: prefer the total.
        if score and "total" in text and fuel_units.find_unit(text) in ELECTRIC_UNITS:
            score += 1
        return score

    def _letterhead(self, rows: Sequence[Row]) -> Located | None:
        """The utility name at the top of the bill.

        Laid-out PDFs use the base rule (largest text near the top). Plain text has no
        geometry, so the first top line that names an electric utility is taken.
        """

        found = super()._letterhead(rows)
        if found is not None or not rows:
            return found
        first_page = [r for r in rows if (r.page or 1) == (rows[0].page or 1)
                      and not _MAIL_HEADER.match(r.text)][:4]  # an email's header lines are not its letterhead
        if any(c.box for r in first_page for c in r.cells):
            return None
        for row in first_page:
            if len(row.cells) != 1:
                continue
            text = row.cells[0].text
            name = re.split(r"\s+[-–—|]\s+", text)[0].strip()
            if _norm(name).startswith(DOCUMENT_TITLE_WORDS) or "electricity" in _norm(name):
                continue  # "Electricity Bill", "Statement of Account" are titles, not names
            if _SENTENCE.search(name) or _GREETING.match(name):
                continue  # "Your April 2025 electric statement is ready" is a sentence, not a name
            if _UTILITY_NAME_RE.search(name) and self._looks_like_org_name(name):
                return Located(name, [row.cells[0]], row, CONF_LETTERHEAD - 0.05, context=text)
        return None

    def _quantity_records(self, rows: Sequence[Row]) -> list[UsageRecord]:
        """Scope 2 counts the energy drawn from the grid: a "kWh used / delivered" figure is preferred to a "Net usage"
        line (net of on-site generation), whichever comes first. A bill with only a net figure is read and flagged."""

        net_rows = [row for row in rows if _is_net_line(row)]
        if not net_rows:
            return self._gross_quantity_records(rows)
        # the net lines left blank (the rows keep their positions: the readers address rows by index)
        blanked = [replace(row, cells=[]) if any(row is n for n in net_rows) else row for row in rows]
        records = self._gross_quantity_records(blanked)
        if self._table_fits(records):
            return records
        records = self._gross_quantity_records(rows)
        for record in records:
            if any(record.quantity.row is n for n in net_rows):
                record.net_generation = True
        return records

    def _gross_quantity_records(self, rows: Sequence[Row]) -> list[UsageRecord]:
        """The usual reads, then (when none of them found a kWh or MWh line) the labelled total-usage line: a file that
        also holds a gas or water statement has a usage table in another unit, which the table read returns first
        and which would otherwise hide this statement's own total."""

        records = super()._quantity_records(rows)
        if self._table_fits(records):
            return records
        return self._total_usage_line(rows) or records

    def _labeled_quantity_records(self, rows: Sequence[Row],
                                  label_groups: tuple[tuple[str, ...], ...] | None = None) -> list[UsageRecord]:
        if label_groups is not None:
            return super()._labeled_quantity_records(rows, label_groups)
        found, held = self._usage_lines(rows)
        if held:
            return []
        return found or self._vetted(rows, super()._labeled_quantity_records(rows, None))

    def _table_records_core(self, rows: Sequence[Row], header_row: Row, columns: dict[str, int]) -> list[UsageRecord]:
        """A charges table ("Description | Quantity | Unit | Rate | Amount") describes its lines ("On-peak energy",
        "Delivery", "Supply"), not the energy they are for: the shared read drops every line whose description names no
        electricity, and a bill then falls back to the figure beside a bare "kWh" label, which is the rate. A line of a
        kWh table is read when its description names no other service (gas, water, steam, fuel)."""

        records = super()._table_records_core(rows, header_row, columns)
        if any(_join_spaced(r.quantity.raw) is None for r in records):
            self._hold_note = self.PLAIN_RUN  # "12 345 678" in one cell is not one figure: none is read
            records = [r for r in records if _join_spaced(r.quantity.raw) is not None]
        product = columns.get("product")
        if (self.CANONICAL_TYPE_ID != CANONICAL_TYPE_ID or product is None or product >= len(header_row.cells)
                or _norm(header_row.cells[product].text).strip(" :#") not in _GENERIC_PRODUCT_HEADERS):
            return records
        if any(self._usage_lines(rows)):
            return records  # the bill's own labelled total-usage line is read before the lines of its charges
        wider = super()._table_records_core(
            rows, header_row, {k: v for k, v in columns.items() if k not in ("product", "product_alt")})
        sections = self._electric_sections(rows)
        kept = [r for r in wider if r.quantity.row is not None and _join_spaced(r.quantity.raw) is not None
                and self._is_electric_line(rows, r, sections)]
        chosen = kept if len(kept) > len(records) else records
        chosen = [r for r in chosen if (n := parse_number(r.quantity.raw)) is None or n[0] != 0]  # a fee row is no usage
        # A line that describes another period's energy ("December energy", "Prior period adjustment", "Reverse
        # estimated usage") is not read with this bill's period: left out. Riders and adjustments of this bill
        # ("Fuel cost adjustment", "Storm recovery") are not another period's. A bill whose lines leave it unclear
        # which are this period's is held.
        period = self._iso_period(self._document_period(rows))
        flagged = [r for r in chosen if self._names_another_period(r, period)]
        lines = self._charge_lines(rows, header_row, columns["quantity"])
        if not flagged and not any(self._row_names_another_period(row, period) for row in lines):
            return self._one_usage(chosen)
        # The shared read counts one usage priced on several lines once: a line of another period may have taken the
        # place of an equal line of this one ("December energy 6,000" / "January energy 6,000"): held.
        read_rows = {id(r.quantity.row) for r in chosen}
        for record in flagged:
            number = parse_number(record.quantity.raw)
            if any(id(row) not in read_rows and not self._row_names_another_period(row, period)
                   and number is not None and (m := parse_number(row.cells[columns["quantity"]].text)) is not None
                   and m[0] == number[0] for row in lines):
                return self._hold(self.OTHER_PERIOD)
        remaining = [r for r in chosen if r not in flagged]
        if len(remaining) > 1 and any(self._REBILL_LINE.search(label) for r in chosen for label in _labels(r)):
            return self._hold(self.OTHER_PERIOD)  # a bill that reverses or rebills a line: which of the rest is this period's is not clear
        if not remaining:
            return self._hold(self.OTHER_PERIOD)
        return self._one_usage(remaining)

    def _one_usage(self, records: list[UsageRecord]) -> list[UsageRecord]:
        """A bill has one usage for its site and period. Several lines are read only when they are time-of-use parts
        (on-, off-, mid-peak) or lines of clearly different meters; equal figures were already counted once (the
        same usage priced on several lines). Lines that disagree, or a negative line (an adjustment), hold the bill."""

        if any((n := parse_number(r.quantity.raw)) is not None and n[0] < 0 for r in records):
            return self._hold(self.CHARGES_DISAGREE)
        if len(records) < 2 or all(_is_part(r) for r in records):
            return records
        blocks = [_block_names(r) for r in records]
        if all(blocks) and len(set(blocks)) == len(blocks):
            return records  # the tiers of one rate ("First 500 kWh", "Next 500 kWh"), each its own block
        meters = [_norm(r.hint) for r in records if r.hint]
        if len(meters) == len(records) and len(set(meters)) == len(meters):
            return records
        return self._hold(self.CHARGES_DISAGREE)

    def _meter_records(self, rows: Sequence[Row]) -> list[UsageRecord]:
        """One record per meter of a bill's meter detail tables (meter, readings, kWh used). Empty, so that the bill is
        read the other ways, when there is none or any part is unclear: a meter twice, a line with no figure, a printed
        total that is not the sum, or several tables whose sites cannot be told."""

        if self.CANONICAL_TYPE_ID != CANONICAL_TYPE_ID or any(self._site_block_heading(r) for r in rows if not r.hidden):
            return []  # "Site: name | address" blocks have their own rules
        if any(_says_thousands(c.text) or _is_thousands_note(c.text) or _SPACED_FIGURE.search(c.text)
               or _PLAIN_RUN_RE.fullmatch(c.text.strip()) or _X1000_AFTER_FIGURE.search(_norm(c.text))
               for r in rows for c in r.cells):
            return []  # figures written another way: the usual read knows the scales and the holds
        if any("unmetered" in _norm(r.text) for r in rows):
            return []  # usage no meter line holds
        tables: list[tuple[int, int, list[UsageRecord]]] = []  # header position, position after the table, records
        for position, row in enumerate(rows):
            texts = [_norm(c.text).strip(" :") for c in row.cells]
            meter = next((i for i, t in enumerate(texts) if _METER_HEADER_RE.match(t)), None)
            used = next((i for i, t in enumerate(texts) if _USED_HEADER_RE.match(t)), None)
            if row.hidden or meter is None or used is None or not any(_READ_HEADER_RE.match(t) for t in texts):
                continue
            if not all(_METER_HEADER_RE.match(t) or _USED_HEADER_RE.match(t) or _READ_HEADER_RE.match(t)
                       or t in ("multiplier", "constant", "difference") for t in texts):
                return []  # a site, address, account or date column: each row's own is the usual read's to keep
            found = _USED_HEADER_RE.match(texts[used])
            unit = "kWh" if "kwh" in (found.group(1) or found.group(2)) else "MWh"  # type: ignore[union-attr]
            records: list[UsageRecord] = []
            end = position + 1
            for end in range(position + 1, len(rows)):
                below = rows[end]
                if below.page != row.page or any(_METER_HEADER_RE.match(_norm(c.text).strip(" :")) for c in below.cells):
                    break
                ids = [c for i, c in enumerate(below.cells) if _under(c, i, row.cells[meter], meter)]
                figures = [c for i, c in enumerate(below.cells) if _under(c, i, row.cells[used], used)]
                label = " ".join(ids[0].text.split()) if ids else ""
                if _TOTAL_CELL_RE.search(_norm(label)) and records and not re.search(r"\d", below.text):
                    break  # a heading ("Usage history"), not a total
                if _TOTAL_CELL_RE.search(_norm(label)):
                    total = parse_number((figures or below.cells)[-1].text)  # a plain-text total line is shorter
                    read = [parse_number(r.quantity.raw) for r in records]
                    if total is None or abs(total[0] - math.fsum(n[0] for n in read if n)) > 0.5:
                        return []
                    break
                if any(self._PRICE_HEADER.search(_norm(c.text)) for c in [*ids, *figures]):
                    break  # the charges under the meters
                if not re.search(r"\d", label) or " " in label:
                    if records and ids and figures:
                        break
                    continue  # a line of a side column, level with the table
                number = parse_number(figures[0].text) if len(figures) == 1 else None
                if number is None or number[0] < 0:
                    return []
                quantity = Located(figures[0].text, [figures[0]], below, CONF_SAME_CELL, context=below.text)
                record = UsageRecord(quantity=quantity, unit_raw=unit, hint=label, hint_kind="meter",
                                     unit_located=Located(unit, [row.cells[used]], row, CONF_SAME_CELL),
                                     quantity_header=row.cells[used].text)
                record.extra["meter"] = Located(label, [ids[0]], below, CONF_SAME_CELL, context=below.text)
                records.append(record)
            if not records:
                return []
            tables.append((position, end, records))
        everything = [r for _, _, records in tables for r in records]
        if len({_norm(r.hint or "") for r in everything}) != len(everything):
            return []
        if len(tables) > 1:
            above = 0
            for position, end, records in tables:
                if not self._place_meters(rows[above:position], rows[position].page, records):
                    return []
                above = end
        return everything

    def _names_off_money_lines(self, rows: Sequence[Row], values: dict[str, Located | None]) -> None:
        """A bill with a meter table often prints a side column level with its account and charge lines. A facility or
        supplier taken from a line with an amount of money is such a charge line: the side column alone is read."""

        header = next((c for r in rows for c in r.cells if _METER_HEADER_RE.match(_norm(c.text).strip(" :")) and c.box), None)
        side = [replace(r, cells=cells) for r in rows if header is not None and header.box
                and (cells := [c for c in r.cells if c.box and c.box["left"] + c.box["width"] < header.box["left"]])]
        side = [replace(r, index=i) for i, r in enumerate(side)]
        for name, read in (("facility_name", lambda r: self._facility(r)[0]), ("supplier_name", self._supplier)):
            found = values.get(name)
            if found is not None and found.row is not None and _MONEY_AMOUNT_RE.search(found.row.text):
                values[name] = read(side) if side else None

    def _place_meters(self, block: Sequence[Row], page: int | None, records: list[UsageRecord]) -> bool:
        """Give one of several meter tables the site printed above it: its name, address, account and dates."""

        block = [r for r in block if r.page == page]
        if any(_SITE_LABEL_RE.search(_norm(r.text)) for r in block):
            return False  # the bill labels its site, or the address above the table is where to pay
        for position in range(len(block) - 1, -1, -1):
            row = block[position]
            cell = row.cells[0] if row.cells else None
            if cell is not None and _STREET_LINE_RE.match(" ".join(cell.text.split())):
                break
        else:
            return False
        address = Located(" ".join(cell.text.split()), [cell], row, CONF_SAME_CELL, context=cell.text)
        name = next((r for r in reversed(block[:position]) if len(r.cells) == 1 and _is_a_site_name(r.text)), None)
        if name is None:
            return False
        site = Located(" ".join(name.text.split()), [name.cells[0]], name, CONF_SAME_CELL, context=name.text)
        account = start = end = None
        for below in block[position:]:
            if (hit := _ACCOUNT_IN_LINE_RE.search(below.text)) is not None:
                account = Located(hit.group(1), [below.cells[0]], below, CONF_SAME_CELL, context=below.text)
            if (hit := _SERVICE_DATES_RE.search(" ".join(below.text.split()))) is not None:
                first, first_year, last, last_year = hit.groups()
                start, end = (Located(f"{day}, {year}", [below.cells[0]], below, CONF_SAME_CELL, context=below.text)
                              for day, year in ((first, first_year or last_year), (last, last_year)))
        for record in records:
            record.extra["site"], record.extra["address"] = site, address
            if account is not None:
                record.extra["account"] = account
            record.start, record.end = start, end
        return True

    _metered = False  # this read's records come from a meter detail table

    OTHER_PERIOD = "its charge lines name another period, so which line is this period's is not clear"
    _REBILL_LINE = re.compile(r"\b(?:revers\w*|rebill\w*|re-bill\w*|back[- ]?bill\w*)\b")

    @staticmethod
    def _charge_lines(rows: Sequence[Row], header_row: Row, quantity: int) -> list[Row]:
        """The rows right under a table's header whose quantity cell is a figure."""

        found: list[Row] = []
        for row in rows[header_row.index + 1:]:
            if row.page != header_row.page or len(row.cells) != len(header_row.cells) \
                    or parse_number(row.cells[quantity].text) is None:
                break
            found.append(row)
        return found

    def _row_names_another_period(self, row: Row, period: tuple[str, str] | None) -> bool:
        probe = UsageRecord(quantity=Located("0", [], row, 0.0), unit_raw=None, unit_located=None, hint=None)
        return self._names_another_period(probe, period)

    _MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                    "november", "december")
    _MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
              r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
    _MONTH_WORD = re.compile(rf"(?<![a-z])({_MONTH})(?![a-z])")
    _MONTH_RANGE = re.compile(rf"(?<![a-z]){_MONTH}\.?\s*(?:-|\u2013|\u2014|to|through|thru)\s*{_MONTH}(?![a-z])")
    _NUMERIC_MONTH = re.compile(r"(?<![\d/.-])(?:(0?[1-9]|1[0-2])/((?:19|20)\d\d)|((?:19|20)\d\d)-(0[1-9]|1[0-2]))(?![\d/-])")
    # Words that make a line another period's. A rider or an adjustment of this bill is not (only a prior or previous
    # adjustment is, by "prior" / "previous"); a bare year or "correct" is not.
    _OTHER_PERIOD_LINE = re.compile(
        r"\b(?:prior|previous|prev|rebill\w*|re-bill\w*|revers\w*|true[- ]?up|back[- ]?bill\w*|ytd|year[- ]to[- ]date)\b")

    _METER_READING = re.compile(r"\b(?:previous|prior|present|current|last)\s+(?:meter\s+)?read(?:ing)?s?\b")
    _NUMERIC_RANGE = re.compile(
        r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?\s*(?:-|\u2013|to)\s*(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])")
    _NAMED_RANGE = re.compile(
        rf"(?<![a-z])({_MONTH})\.?\s*(\d{{1,2}})\s*(?:-|\u2013|to|through)\s*(?:({_MONTH})\.?\s*)?(\d{{1,2}})(?![\d/])")

    def _spans(self, label: str, period: tuple[str, str] | None) -> list[tuple[date, date, str]] | None:
        """The date ranges written in ``label`` ("Energy Dec 15 - Jan 14", "12/15-01/14", "01/01/25-01/31/25"), each
        placed inside the bill's period, or None when one of them is not inside it (or there is no period to place it
        in). A range without a year takes the year that puts it inside the period."""

        def month_of(word: str) -> int:
            return next(i for i, full in enumerate(self._MONTH_NAMES, 1) if full.startswith(word[:3]))

        def year_of(text: str | None) -> int | None:
            return None if not text else int(text) + (2000 if len(text) == 2 else 0)

        found: list[tuple[int, int, int | None, int, int, int | None, str]] = []
        for hit in self._NUMERIC_RANGE.finditer(label):
            found.append((int(hit.group(1)), int(hit.group(2)), year_of(hit.group(3)), int(hit.group(4)),
                          int(hit.group(5)), year_of(hit.group(6)), hit.group(0)))
        for hit in self._NAMED_RANGE.finditer(label):
            first = month_of(hit.group(1))
            found.append((first, int(hit.group(2)), None, month_of(hit.group(3)) if hit.group(3) else first,
                          int(hit.group(4)), None, hit.group(0)))
        out: list[tuple[date, date, str]] = []
        for m1, d1, y1, m2, d2, y2, text in found:
            span = self._place(period, m1, d1, y1, m2, d2, y2) if period is not None else None
            if span is None:
                return None
            out.append((span[0], span[1], text))
        return out

    def _ranges_outside(self, label: str, period: tuple[str, str] | None) -> str | None:
        """``label`` with the date ranges inside the bill's own period taken out, or None when it holds a range that is
        not inside the bill's period."""

        spans = self._spans(label, period)
        if spans is None:
            return None
        for _, _, text in spans:
            label = label.replace(text, " ")
        return label

    @staticmethod
    def _place(period: tuple[str, str], m1: int, d1: int, y1: int | None, m2: int, d2: int,
               y2: int | None) -> tuple[date, date] | None:
        """The (first, last) dates of a range of month and day, with or without years, when it falls within the
        bill's period; None otherwise."""

        start, end = date.fromisoformat(period[0]), date.fromisoformat(period[1])
        years = [y1] if y1 is not None else sorted({start.year, end.year})
        for year in years:
            try:
                first = date(year, m1, d1)
                last_year = y2 if y2 is not None else (year if (m2, d2) >= (m1, d1) else year + 1)
                last = date(last_year, m2, d2)
            except ValueError:
                return None
            if start - timedelta(days=1) <= first <= last <= end + timedelta(days=1):
                return first, last
        return None

    @staticmethod
    def _covers(period: tuple[str, str] | None, first: date, last: date) -> bool:
        """Whether a range is the bill's whole period, a day either way."""

        if period is None:
            return False
        start, end = date.fromisoformat(period[0]), date.fromisoformat(period[1])
        return abs((first - start).days) <= 1 and abs((last - end).days) <= 1

    def _sub_range(self, record: UsageRecord, period: tuple[str, str] | None) -> tuple[date, date] | None:
        """The part of the bill's period a charge line is for ("Energy 01/01-01/14" on a January bill), or None when
        it names no range or a range that is the whole period."""

        for label in _labels(record):
            for first, last, _ in self._spans(label, period) or []:
                if not self._covers(period, first, last):
                    return first, last
        return None

    def _own_whole_period(self, row: Row, period: tuple[str, str] | None) -> bool:
        """A line whose dates are a range, with years, of exactly the bill's period ("Energy 01/01/25-01/31/25")."""

        spans = [span for cell in row.cells for span in (self._spans(_norm(cell.text), period) or [])]
        return bool(spans) and all(self._covers(period, first, last) for first, last, _ in spans)

    def _names_another_period(self, record: UsageRecord, period: tuple[str, str] | None) -> bool:
        """A charge line that is another period's: it says prior / previous / rebill / reverse / true-up, or it names a
        month (or a month and year) as its subject other than the bill's own (any month when the bill spans two).
        A month inside a parenthesis ("(Winter Oct-May)") or a range of months is a season or a tariff, not a period."""

        one_month = period is not None and period[0][:7] == period[1][:7]
        for label in _labels(record):
            label = self._METER_READING.sub(" ", label)  # "(previous read 1,000, present read 13,000)"
            if self._OTHER_PERIOD_LINE.search(label):
                return True
            outside = self._ranges_outside(label, period)
            if outside is None:
                return True
            label = outside
            text = self._MONTH_RANGE.sub(" ", re.sub(r"\([^)]*\)", " ", label))
            for hit in self._NUMERIC_MONTH.finditer(text):
                year, month = (hit.group(2), hit.group(1)) if hit.group(1) else (hit.group(3), hit.group(4))
                if not one_month or period is None or period[0][:7] != f"{year}-{int(month):02d}":
                    return True
            for hit in self._MONTH_WORD.finditer(text):
                name = hit.group(1)
                if name == "may" and not re.search(
                        r"^\s*may\s+(?:energy|usage|charges?|electric\w*|service|kwh|consumption)\b|\bmay\s*$", text):
                    continue  # "may vary"
                number = next(i for i, full in enumerate(self._MONTH_NAMES, 1) if full.startswith(name[:3]))
                if not one_month or period is None or number != int(period[0][5:7]):
                    return True
        return False

    def _iso_period(self, period: tuple[Located | None, Located | None]) -> tuple[str, str] | None:
        """(first date, last date) of a period as iso dates, or None when it is not stated whole."""

        first, last = period
        if first is None or last is None:
            return None
        starts = parse_dates(first.raw)
        ends = parse_dates(last.raw)
        return (starts[0], ends[-1]) if starts and ends else None

    def _is_electric_line(self, rows: Sequence[Row], record: UsageRecord, sections: Sequence[bool]) -> bool:
        """A kWh or MWh line of a table whose description names no other service."""

        row = record.quantity.row
        if row is None or self._record_unit(record, None) not in ELECTRIC_UNITS:
            return False
        if record.start is not None or record.end is not None or any(parse_dates(c.text) for c in row.cells):
            return False  # a line with dates of its own is a period of its own: the bill's period would be the wrong one
        for label in _labels(record):
            label = _FUEL_CHARGE_RE.sub(" ", label)
            if _OTHER_SERVICE_HEADING_RE.search(label) and not _ELECTRIC_HEADING_RE.search(label):
                return False
        return row.index < len(rows) and sections[row.index]

    def _vetted(self, rows: Sequence[Row], records: list[UsageRecord]) -> list[UsageRecord]:
        """The labelled read, checked against what surrounds it: a figure that is another period's (a "Your last 12
        months" box, a "last year" column) or a rate beside a unit is not this bill's usage. The column of this period
        is read instead when the table names it; otherwise nothing is read (held)."""

        out: list[UsageRecord] = []
        for record in records:
            row = record.quantity.row
            if row is None or row.index >= len(rows) or rows[row.index] is not row:
                out.append(record)
                continue
            label = record.quantity.label_cell
            at = row.cells.index(label) if label is not None and label in row.cells else None
            if (label is not None and at is not None and at > 0 and _norm(label.text).strip(" :") in ("kwh", "mwh")
                    and self._is_numeric_cell(row.cells[at - 1].text)):
                continue  # "5,000 | kWh | 0.50": the figure before the unit is the quantity, the one after is its rate
            if _about_another_period(rows, row.index):
                continue
            out.extend(self._this_period_column(rows, record))
        return out

    def _this_period_column(self, rows: Sequence[Row], record: UsageRecord) -> list[UsageRecord]:
        """A figure under a "last year" column of a table that also has a "this period" column: the figure in the same
        row under "this period" (one of them, or nothing). The record itself when it is not under another period's
        column."""

        row, cells = record.quantity.row, record.quantity.cells
        if row is None or not cells:
            return [record]
        for above in range(row.index - 1, max(row.index - 4, -1), -1):
            head = rows[above]
            if head.page != row.page or len(head.cells) < 2 or any(re.search(r"\d", c.text) for c in head.cells):
                continue
            heads = [_norm(c.text) for c in head.cells]
            if not any(_LAST_PERIOD_COLUMN_RE.search(t) for t in heads):
                continue
            # the figures of the line, its label left out: the label column has no heading of its own
            label = record.quantity.label_cell if record.quantity.label_cell is not cells[0] else None
            values = replace(row, cells=[c for c in row.cells if c is not label])
            if len(values.cells) == len(head.cells) and not any(c.box for c in head.cells):
                assigned = dict(enumerate(values.cells))
            else:
                assigned = self._assign_columns(values, head.cells)
            column = next((i for i, c in assigned.items() if c is cells[0]), None)
            if column is None:
                return [record]
            if not _LAST_PERIOD_COLUMN_RE.search(heads[column]):
                return [record]
            current = [assigned[i] for i, t in enumerate(heads)
                       if i in assigned and not _LAST_PERIOD_COLUMN_RE.search(t)
                       and _CURRENT_COLUMN_RE.search(t)]
            current = [c for c in current if parse_number(c.text) is not None]
            if len(current) != 1:
                return []
            number = parse_number(current[0].text)
            assert number is not None
            quantity = Located(number[1], [current[0]], row, record.quantity.confidence, record.quantity.label_cell,
                               context=record.quantity.context)
            unit_raw = record.unit_raw if self._find_unit(current[0].text) is None else current[0].text
            return [replace(record, quantity=quantity, unit_raw=unit_raw)]
        return [record]

    def _electric_sections(self, rows: Sequence[Row]) -> list[bool]:
        """For each row, False when the nearest service heading at or above it on its page names another service (gas,
        water, steam, fuel) and not electricity: a gas statement billed in kWh is not purchased electricity. One pass:
        each row takes the heading it prints itself, else the one in force on the row above."""

        sections: list[bool] = []
        electric = True
        for position, row in enumerate(rows):
            if position and rows[position - 1].page != row.page:
                electric = True
            named = self._service_named(row)
            if named is not None:
                electric = named
            sections.append(electric)
        return sections

    def _service_named(self, row: Row) -> bool | None:
        """True or False when a short heading of the row names electricity or another service; None without one."""

        for cell in reversed(row.cells):
            text = _FUEL_CHARGE_RE.sub(" ", _norm(cell.text)).strip()  # "Fuel adjustment clause" is a charge, not a service
            if not text or len(text.split()) > 8 or re.search(r"\d", text):
                continue
            if _ELECTRIC_HEADING_RE.search(text):
                return True
            if _OTHER_SERVICE_HEADING_RE.search(text):
                return False
        return None

    def _total_usage_line(self, rows: Sequence[Row]) -> list[UsageRecord]:
        return self._usage_lines(rows)[0]

    def _usage_lines(self, rows: Sequence[Row]) -> tuple[list[UsageRecord], bool]:
        """The bill's labelled total-usage line (see ``_TOTAL_USAGE_LINE``): the first one, as the labelled read
        takes the first. The figure is in the same cell, or in the cell beside a label that stands alone.

        A bill whose usage lines each sit under their own meter and their own service address (two or more different
        sites) is one record per line, each with its own address: meters at different sites are never merged and
        never read as one. The second value is True when the lines contradict each other or a figure is not clear:
        the bill is held (nothing is read from it, here or by the shared labelled read)."""

        found: list[tuple[int, UsageRecord]] = []
        other_period = False
        sections = self._electric_sections(rows)
        for position, row in enumerate(rows):
            if row.hidden or not sections[position]:
                continue
            for at, cell in enumerate(row.cells):
                text = " ".join(cell.text.split())
                match = _TOTAL_USAGE_LINE.match(text)
                confidence = CONF_SAME_CELL
                value_cell = cell
                if match is None and _TOTAL_USAGE_LABEL_ONLY.match(text) and at + 1 < len(row.cells):
                    value_cell = row.cells[at + 1]
                    match = _TOTAL_USAGE_VALUE_ONLY.match(" ".join(value_cell.text.split()))
                    confidence = CONF_NEXT_CELL
                if match is None:
                    continue
                if _about_another_period(rows, position):
                    other_period = True
                    break
                num, unit = _join_spaced(match.group("num")), match.group("unit")
                if num is None:
                    self._hold_note = self.PLAIN_RUN
                    return [], True  # "12 345 678 kWh": not one figure, so none is read
                quantity = Located(num, [value_cell], row, confidence, label_cell=cell, context=row.text)
                unit_located = Located(unit, [value_cell], row, confidence)
                record = UsageRecord(quantity=quantity, unit_raw=unit, unit_located=unit_located, hint=None)
                found.extend((position, r) for r in self._this_period_column(rows, record))
                break
        if not found and other_period:
            self._hold_note = self.OTHER_PERIOD_USAGE
        if len(found) < 2:
            return [record for _, record in found], False
        sites = self._sites_of_usage_lines(rows, found)
        if sites is None:
            figures = {n[0] for _, r in found if (n := parse_number(r.quantity.raw)) is not None}
            from backend.app.services.statement_segments import split_statements  # it imports the shared reader

            if len(figures) > 1 and split_statements(list(rows)).parts is None:  # not several statements of one file
                self._hold_note = self.DIFFERENT_USAGE_LINES
                return [], True  # two usage lines, no sites to tell them apart, different figures: never the first
            return [found[0][1]], False
        return sites, not sites

    # "Service address: 100 Main St", "Premises: 100 Main St", "Meter A - 100 Main St": the street part of a line.
    _SITE_LABEL = re.compile(r"^(?:(?:service|premises|site|location|supply)\s+(?:address|location|point)|premises|"
                             r"service\s+at|location)\s*[:\-]\s*", re.IGNORECASE)
    _METER_LINE = re.compile(r"^meter\b\s*(?:no\.?|number|id|#)?\s*[:#]?\s*(?P<id>[A-Za-z0-9][\w-]*)\s*(?:[-:,|]\s*(?P<rest>.*))?$",
                             re.IGNORECASE)

    SITES_UNCLEAR = "several sites, layout not clear"
    TABLES_UNCLEAR = "several meter tables that are neither parts of one usage nor different meters"
    PLAIN_RUN = "a figure written as three or more groups separated by plain spaces (\"12 345 678\") is not clearly one number"
    DIFFERENT_USAGE_LINES = "it has several usage lines with different figures and nothing says which is this bill's"
    OTHER_PERIOD_USAGE = "its usage lines are under a heading for another period, so none is this period's"
    CHARGES_DISAGREE = "charge lines disagree on usage"

    def _sites_of_usage_lines(self, rows: Sequence[Row],
                              found: list[tuple[int, UsageRecord]]) -> list[UsageRecord] | None:
        """One record per usage line when the bill is one of the clean several-site layouts, else a hold.

        Several sites are read only when every site's block runs address line, usage line(s), next address; the
        first address comes before its usage; no address or meter line follows the last usage (unless it repeats the
        last site); no site is left without its usage or split from it by a page; and the periods are either the
        bill's one period printed before the first address (none inside the blocks) or exactly one period printed
        between each site's own address and its usage. Anything else with more than one site is held (empty list),
        with the reason ``SITES_UNCLEAR``. None (the caller keeps its first line) when the bill is not of several
        sites. A line with no address of its own that equals the sum of the others is the bill's total and is left
        out."""

        events = self._address_rows(rows)
        if len(found) >= 2 and _streets_unclear([address for _, address in events]):
            return self._hold(self.SITES_UNCLEAR)  # "100 Main St" beside "100 Main St N" and "100 Main St S"
        key_of = _site_keys([address for _, address in events])
        if len(set(key_of.values())) >= 2 and len(found) >= 2:
            if not self._clean_layout(rows, found, events, key_of):
                return self._hold(self.SITES_UNCLEAR)
        sited: list[tuple[UsageRecord, tuple[Row, Cell, str, str | None]]] = []
        loose: list[UsageRecord] = []
        floor = -1
        positions: list[int] = []
        for position, record in found:
            site = self._site_above(rows, position, floor)
            floor = position
            if site is None:
                loose.append(record)
            else:
                sited.append((record, site))
                positions.append(position)
        if len(sited) < 2:
            return None
        key_of = {**key_of, **_site_keys([site[2] for _, site in sited] + [a for _, a in events])}
        keys = [key_of[site[2]] for _, site in sited]
        sites_of_meter: dict[str, set[str]] = {}
        for (_, site), key in zip(sited, keys):
            if site[3] is not None:
                sites_of_meter.setdefault(_name_key(site[3]), set()).add(key)
        if any(len(places) > 1 for places in sites_of_meter.values()):
            return self._hold(self.SITES_UNCLEAR)  # one meter id at two addresses: the page contradicts itself
        periods = [self._block_period(rows, site[0].index, position) for (_, site), position in zip(sited, positions)]
        own_periods = any(p is not None for p in periods)
        keep: list[int] = []
        for key in dict.fromkeys(keys):
            members = [i for i, k in enumerate(keys) if k == key]
            if len({self._iso_period(p) if (p := periods[i]) is not None else None for i in members}) > 1:
                return self._hold(self.SITES_UNCLEAR)  # one site in two periods: which is which is not clear
            chosen = self._one_site(sited, members)
            if chosen is None:
                return self._hold(self.SITES_UNCLEAR)
            keep.extend(chosen)
        figures = [parse_number(sited[i][0].quantity.raw) for i in keep]
        wanted = sum(n[0] for n in figures if n is not None)
        for record in loose:
            total = parse_number(record.quantity.raw)
            if total is None or None in figures or abs(total[0] - wanted) > TOU_TOLERANCE * max(abs(wanted), 1e-9):
                return self._hold(self.SITES_UNCLEAR)  # a line that is neither a site's nor the sum of them
        out: list[UsageRecord] = []
        for i in keep:
            record, (row, cell, address, meter) = sited[i]
            record.extra["address"] = Located(address, [cell], row, CONF_SAME_CELL, context=cell.text)
            if meter is not None:
                record.hint, record.hint_kind = meter, "meter"
            own = periods[i]
            if own_periods and own is not None and own[0] is not None and own[1] is not None:
                record.start, record.end = own
            out.append(record)
        return out

    # "Site: Cobalt Street Warehouse | 2275 Cobalt Street, Aurora, CO": a summary bill heads each site's block with its
    # name and address, and gives the site its own meter table under it. Only a site or service label counts: a
    # "Facility:" or "Location:" line (a head office, a billing contact) does not make a bill one of several sites.
    _SITE_BLOCK_HEADING = re.compile(
        r"^(?:(?:service\s+)?site|service\s+(?:address|location))\s*:\s*(?P<name>.+)$", re.IGNORECASE)
    _TOTAL_ROW = re.compile(r"^(?:(?:site|bill|facility|grand|account)\s+)?total\b")

    def _site_block_heading(self, row: Row) -> tuple[Cell, str, Cell, str] | None:
        """(name cell, name, address cell, address) when the row heads a site's block: the site's name after "Site:" and
        a street address, in the row's next cell or after a bar in the same cell. None for anything else."""

        for at, cell in enumerate(row.cells):
            matched = self._SITE_BLOCK_HEADING.match(" ".join(cell.text.split()))
            if matched is None:
                continue
            name = matched.group("name").strip()
            address_cell, address = cell, ""
            if " | " in name:
                name, address = (part.strip() for part in name.split(" | ", 1))
            elif at + 1 < len(row.cells):
                address_cell, address = row.cells[at + 1], " ".join(row.cells[at + 1].text.split())
            if name and address and not _STREET_LINE_RE.match(name) and _STREET_LINE_RE.match(address):
                return cell, name, address_cell, address
        return None

    def _usage_table_records(self, rows: Sequence[Row], csv_two_columns: bool = False) -> list[UsageRecord]:
        """A bill that heads each of several sites ("Site: name | address") and gives each its own meter table is one
        record per site and meter, each with its own site name, address and period. The shared read stops at the first
        table, which left every site after the first unread. A bill of one site is read as it was. A bill of several
        sites is held when one site has no meter table of its own, or its tables cannot be told apart (see
        ``_site_records``): one site of several is never taken for the bill, nor the first table for the site."""

        self._tou_headings = {}
        headings = [(position, found) for position, row in enumerate(rows)
                    if not row.hidden and (found := self._site_block_heading(row)) is not None]
        if len(set(_site_keys([found[3] for _, found in headings]).values())) < 2:
            # One site: several meter tables follow the same rules as a site's (summed time-of-use parts, one record per
            # meter, anything else held). The first table alone is never taken for the bill.
            tables = [] if csv_two_columns else self._site_tables(rows, -1, len(rows), set())
            if len(tables) < 2:
                return super()._usage_table_records(rows, csv_two_columns)
            records = self._combined_tables(tables)
            return records if records else self._hold(self.TABLES_UNCLEAR)
        names = {_name_key(found[1]) for _, found in headings}
        out: list[UsageRecord] = []
        ends = [position for position, _ in headings[1:]] + [len(rows)]
        for (position, (name_cell, name, address_cell, address)), end in zip(headings, ends):
            block = self._site_records(rows, position, end, names)
            if not block:
                return self._hold(self.SITES_UNCLEAR)
            clear, period = self._site_period(rows, position, end, block)
            if not clear:
                return self._hold(self.SITES_UNCLEAR)  # two different periods inside one site's block
            for record in block:
                record.extra["site"] = Located(name, [name_cell], rows[position], CONF_SAME_CELL, context=name_cell.text)
                record.extra["address"] = Located(address, [address_cell], rows[position], CONF_SAME_CELL,
                                                  context=address_cell.text)
                if period is not None and period[0] is not None and period[1] is not None:
                    record.start, record.end = period
            out.extend(block)
        return out

    def _site_tables(self, rows: Sequence[Row], start: int, end: int, names: set[str]) -> list[list[UsageRecord]]:
        """The usage tables of this reader's kind between a site's heading and the next heading (across a page break).
        Left out: a table that lists the sites or a combined total (the bill's summary), and a table that only prices
        usage already read (the charges table: its header has a rate, price, amount or $ column, and every figure is one
        already read, or the sum of those). Equal figures alone never leave a table out: two meters, or an on-peak and
        an off-peak part, can read the same. A one-cell time-of-use label ("On-peak") on the row directly above a
        table's header is kept for ``_sum_parts``."""

        tables: list[list[UsageRecord]] = []
        seen: list[float] = []
        for position in range(start + 1, end):
            header = self._usage_header(rows[position])
            if header is None:
                continue
            records = self._table_records(rows, rows[position], header)
            if not records or not self._table_fits(records) or self._lists_sites(records, names):
                continue
            figures = [n[0] if (n := parse_number(r.quantity.raw)) is not None else None for r in records]
            if tables and self._prices(rows[position]) and None not in figures and all(
                    any(abs(v - w) <= TOU_TOLERANCE * max(abs(w), 1e-9) for w in (*seen, sum(seen))) for v in figures):  # type: ignore[operator]
                continue
            read_rows = {id(r.quantity.row) for t in tables for r in t}
            if tables and all(r.quantity.row is not None and id(r.quantity.row) in read_rows for r in records):
                continue  # its rows were read with an earlier table (that table ran on past this header)
            label = self._tou_heading(rows[position - 1]) if position > start + 1 else None
            if label is None and tables and all(self._repeats(r, [k for t in tables for k in t]) for r in records) \
                    and not self._new_period(rows, start, records):
                continue  # the same meter's same reading printed again (a repeated block): not a second usage
            if label is not None:
                self._tou_headings[id(records[0])] = label
            tables.append(records)
            seen.extend(v for v in figures if v is not None)
        return tables

    _PRICE_HEADER = re.compile(r"\$|(?<![a-z])(?:rate|price|amount|cost|charges?)(?![a-z])")

    def _prices(self, row: Row) -> bool:
        """A header row with a rate, price, amount or $ column: a charges table's."""

        return any(self._PRICE_HEADER.search(_norm(cell.text)) for cell in row.cells)

    def _new_period(self, rows: Sequence[Row], start: int, records: list[UsageRecord]) -> bool:
        """Whether two different periods are printed from the block's start to this table's last line: the same meter
        and figure in another month is a second reading, not a reprint."""

        own = {id(r.quantity.row) for r in records if r.quantity.row is not None}
        last = max((i for i, row in enumerate(rows) if id(row) in own), default=len(rows) - 1)
        found = {self._iso_period(p) for i in range(max(start + 1, 0), last + 1)
                 if (p := self._document_period([rows[i]])) != (None, None)}
        return len(found) > 1

    def _repeats(self, record: UsageRecord, kept: list[UsageRecord]) -> bool:
        """The record is one already kept, printed again: the same meter id, column and figure, no time-of-use part."""

        def tou(r: UsageRecord) -> bool:
            return _is_part(r) or bool(_COMPONENT_RE.search(_norm(r.quantity_header or ""))) or id(r) in self._tou_headings

        figure = parse_number(record.quantity.raw)
        if not record.hint or record.hint_kind != "meter" or figure is None or tou(record):
            return False
        for other in kept:
            seen = parse_number(other.quantity.raw)
            if (other.hint_kind == "meter" and _norm(other.hint or "") == _norm(record.hint) and seen is not None
                    and not tou(other) and _norm(other.quantity_header or "") == _norm(record.quantity_header or "")
                    and abs(seen[0] - figure[0]) <= TOU_TOLERANCE * max(abs(figure[0]), 1e-9)):
                return True
        return False

    @staticmethod
    def _tou_heading(row: Row) -> str | None:
        """"On-peak": a row of one text cell that only names a time-of-use part."""

        texts = [_norm(cell.text) for cell in row.cells if cell.text.strip()]
        if len(texts) != 1 or re.search(r"\d", texts[0]) or len(texts[0]) > 30 or not _COMPONENT_RE.search(texts[0]):
            return None
        return texts[0]

    @staticmethod
    def _lists_sites(records: Sequence[UsageRecord], names: set[str]) -> bool:
        """A summary of the whole bill: a row names a site, or is a combined or overall total."""

        for record in records:
            for label in _labels(record):
                if _name_key(label) in names or re.search(r"\b(?:combined|all sites|grand total)\b", label):
                    return True
        return False

    def _site_records(self, rows: Sequence[Row], start: int, end: int, names: set[str]) -> list[UsageRecord]:
        """One site's usage lines; empty (the bill is held) when the site has no table or its tables are not clear.

        Several tables are read only when they are clearly one usage in parts (one line each, each labelled on-peak,
        off-peak, shoulder or peak, in one unit: their sum is the site's usage, flagged as summed) or the tables of
        different meters (each with its own id). A total line of a table is not a record of its own: it must equal the
        sum of the lines it totals."""

        tables = self._site_tables(rows, start, end, names)
        if not tables:
            return []
        return self._combined_tables(tables)

    def _combined_tables(self, tables: list[list[UsageRecord]]) -> list[UsageRecord]:
        """The records of several usage tables of one site: different meters each a record, time-of-use parts summed;
        [] (held) for anything else."""

        if len(tables) == 1:
            records = tables[0]
        else:
            flat = [r for table in tables for r in table]
            hints = [_norm(r.hint) for r in flat if r.hint and r.hint_kind == "meter"]
            if len(hints) == len(flat) and len(set(hints)) == len(hints):
                records = flat
            else:
                summed = self._sum_parts(tables)
                if summed is None:
                    return []
                records = [summed]
        return self._without_total_rows(records)

    def _sum_parts(self, tables: list[list[UsageRecord]]) -> UsageRecord | None:
        flat = [table[0] for table in tables if len(table) == 1]
        if len(flat) != len(tables):
            return None
        for record in flat:
            tag = " ".join([*_labels(record), _norm(record.quantity_header or ""), self._tou_headings.get(id(record), "")])
            if not _COMPONENT_RE.search(tag) or _join_spaced(record.quantity.raw) is None:
                return None
        units = {self._record_unit(r, None) for r in flat}
        figures = [parse_number(r.quantity.raw) for r in flat]
        if len(units) != 1 or None in units or None in figures or len({THOUSANDS_KEY in r.extra for r in flat}) != 1:
            return None
        total = sum(n[0] for n in figures if n is not None)
        raw = f"{total:.6f}".rstrip("0").rstrip(".")
        first = flat[0]
        quantity = Located(raw, [c for r in flat for c in r.quantity.cells], first.quantity.row,
                           first.quantity.confidence, context=first.quantity.context)
        hints = {_norm(r.hint) for r in flat if r.hint}
        return replace(first, quantity=quantity, summed_tou=True, hint=first.hint if len(hints) == 1 else None,
                       hint_kind=first.hint_kind if len(hints) == 1 else None)

    def _without_total_rows(self, records: list[UsageRecord]) -> list[UsageRecord]:
        """Records without the table's own "Total" lines (no double count). [] (held) when a total is not the sum of the
        lines read. Time-of-use parts keep their total: the time-of-use rule settles those."""

        totals = [r for r in records if not _is_part(r) and any(self._TOTAL_ROW.match(label) for label in _labels(r))]
        others = [r for r in records if r not in totals]
        if not totals or not others or all(_is_part(r) for r in others):
            return records
        wanted = [n[0] if (n := parse_number(r.quantity.raw)) is not None else None for r in others]
        if None in wanted:
            return []
        for total in totals:
            figure = parse_number(total.quantity.raw)
            if figure is None or abs(figure[0] - sum(w for w in wanted if w is not None)) > TOU_TOLERANCE * max(abs(figure[0]), 1e-9):
                return []
        return others

    def _site_period(self, rows: Sequence[Row], start: int, end: int,
                     block: list[UsageRecord]) -> tuple[bool, tuple[Located | None, Located | None] | None]:
        """(clear, period): the period printed inside a site's block (under its heading, or under its table, before its
        total line); None when the block prints none (the bill's period is used); not clear when it prints two
        different ones."""

        last = max((r.quantity.row.index for r in block if r.quantity.row is not None), default=start)
        stop = end
        for position in range(last + 1, end):
            if rows[position].cells and self._TOTAL_ROW.match(_norm(rows[position].cells[0].text)):
                stop = position  # the site's own total line closes its block
                break
        found = [period for position in range(start + 1, stop)
                 if (period := self._document_period([rows[position]])) != (None, None)]
        if not found:
            return True, None
        if len({self._iso_period(p) for p in found}) > 1 or self._iso_period(found[0]) is None:
            return False, None
        return True, found[0]

    def _hold(self, note: str) -> list[UsageRecord]:
        self._hold_note = note
        return []

    def _address_rows(self, rows: Sequence[Row]) -> list[tuple[int, str]]:
        """(row position, street address) of every row of the document that prints a service address or a meter
        line with one, on any page."""

        out: list[tuple[int, str]] = []
        for position, row in enumerate(rows):
            if row.hidden:
                continue
            site = self._site_in(rows, range(position, position + 1), row.page)
            if site is not None:
                out.append((position, site[2]))
        return out

    def _clean_layout(self, rows: Sequence[Row], found: list[tuple[int, UsageRecord]],
                      events: list[tuple[int, str]], key_of: dict[str, str]) -> bool:
        """Whether a bill of several sites is one of the layouts that are read (see ``_sites_of_usage_lines``)."""

        usage = [position for position, _ in found]
        first = events[0][0]
        last_usage = usage[-1]
        # the address and usage lines in order: A U+ A U+ ..., the last site's address may be repeated at the end
        marks = sorted([(position, "A", key_of[address]) for position, address in events]
                       + [(position, "U", "") for position in usage if position > first])
        while marks and marks[-1][1] == "A":
            repeat = next((m for m in reversed(marks[:-1]) if m[1] == "A"), None)
            if repeat is None or repeat[2] != marks[-1][2]:
                return False  # an address under the last usage line that is not the last site's own
            marks.pop()
        if not marks or marks[0][1] != "A":
            return False
        for (position, kind, _), (after, next_kind, _) in zip(marks, marks[1:]):
            if kind == "A" and (next_kind != "U" or rows[position].page != rows[after].page):
                return False  # a site with no usage line, or one split from it by a page
        sites = [m for m in marks if m[1] == "A"]
        period_rows = [position for position in range(sites[0][0], last_usage + 1)
                       if self._document_period([rows[position]]) != (None, None)]
        if not period_rows:
            return self._iso_period(self._document_period(rows[:sites[0][0]])) is not None
        # one period between each site's own address and its usage, and none anywhere else
        expected: list[int] = []
        for (position, kind, _), (after, _kind, _k) in zip(marks, marks[1:]):
            if kind == "A":
                inside = [p for p in period_rows if position < p < after]
                if len(inside) != 1 or self._iso_period(self._document_period([rows[inside[0]]])) is None:
                    return False
                expected.extend(inside)
        return sorted(expected) == period_rows and len(expected) == len(sites)

    def _block_period(self, rows: Sequence[Row], address_row: int,
                      usage: int) -> tuple[Located | None, Located | None] | None:
        """The period printed between a site's address line and its usage line, or None when none is."""

        for position in range(address_row + 1, usage):
            period = self._document_period([rows[position]])
            if period != (None, None):
                return period
        return None

    @staticmethod
    def _one_site(sited: list[tuple[UsageRecord, tuple[Row, Cell, str, str | None]]],
                  members: list[int]) -> list[int] | None:
        """The lines to keep for one site: the one line, or a repeat of one reading (the same figure again, under
        no meter id or the same one). Several meters with figures of their own are all kept. None when lines for
        one site cannot be told apart (different figures for one meter, equal figures for different meters)."""

        if len(members) == 1:
            return members
        figures = [parse_number(sited[i][0].quantity.raw) for i in members]
        if any(f is None for f in figures):
            return None
        values = [f[0] for f in figures if f is not None]
        meters = [sited[i][1][3] for i in members]
        ids = [_name_key(m) if m else None for m in meters]
        named = {i for i in ids if i}
        if len(named) > 1:
            if None not in ids and len(set(values)) == len(values):
                return members  # two meters at one site, each with its own reading
            return None
        return members[:1] if len(set(values)) == 1 else None

    _SITE_HEADING = re.compile(r"^(?:service|premises|site|supply)\s+(?:address|location|point)\s*:?$|^premises\s*:?$",
                               re.IGNORECASE)

    def _site_above(self, rows: Sequence[Row], position: int,
                    floor: int) -> tuple[Row, Cell, str, str | None] | None:
        """(row, cell, street address, meter id) from the lines above a usage line, back to the previous usage line:
        "Service address: 100 Main St" and "Meter A", or one line "Meter A - 100 Main St". Only a street the bill calls
        the service address or puts on a meter's line counts: a remit-to or mailing street is not a site."""

        return self._site_in(rows, range(position - 1, max(floor, position - 12), -1), rows[position].page)

    def _site_in(self, rows: Sequence[Row], indices: range, page: int | None) -> tuple[Row, Cell, str, str | None] | None:
        """The first service address (or meter line with one) among the rows at ``indices``, on ``page``."""

        address: tuple[Row, Cell, str] | None = None
        meter: str | None = None
        for above in indices:
            row = rows[above]
            if row.page != page:
                break
            heading_above = above > 0 and rows[above - 1].page == page and any(
                self._SITE_HEADING.match(" ".join(c.text.split())) for c in rows[above - 1].cells)
            for at, cell in enumerate(row.cells):
                text = " ".join(cell.text.split())
                metered = self._METER_LINE.match(text)
                labelled = False
                if metered is not None:
                    meter = meter or metered.group("id")
                    text = (metered.group("rest") or "").strip()
                    labelled = bool(text)
                stripped = self._SITE_LABEL.sub("", text).strip()
                labelled = labelled or stripped != text or heading_above or (
                    at > 0 and self._SITE_HEADING.match(" ".join(row.cells[at - 1].text.split())) is not None)
                if (address is None and labelled and stripped and _STREET_LINE_RE.match(stripped)
                        and not self._find_unit(stripped)):
                    address = (row, cell, stripped)
        return (address[0], address[1], address[2], meter) if address is not None else None

    def _canonical_unit(self, text: str | None) -> str | None:
        """"'000 kWh", "thousand kWh" and "kWh ('000)" are kWh; that the figure is in thousands is read apart
        (``_mark_thousands``)."""

        return super()._canonical_unit(_without_thousands(text))

    def _usage_header(self, row: Row, two_columns: bool = False, csv_two_columns: bool = False) -> dict[str, int] | None:
        # "'000 kWh" is a unit, not a figure: a header row is judged without it (a run of zeros reads as a value)
        plain = replace(row, cells=[replace(c, text=_without_thousands(c.text) or c.text) for c in row.cells])
        return super()._usage_header(plain, two_columns, csv_two_columns)

    def _record_unit(self, record: UsageRecord, unit_hint: Located | None) -> str | None:
        unit_text = record.unit_raw or (unit_hint.raw if unit_hint else None)
        if not unit_text:
            return None
        return fuel_units.canonical_unit(unit_text) or fuel_units.find_unit(unit_text)

    def confirms(self, parser_output: dict) -> bool:
        """Content check: the document names electricity and states a kWh/MWh quantity."""

        rows = self._rows(parser_output)
        if not any(detect_electricity(cell.text) for row in rows for cell in row.cells):
            return False
        unit_hint = self._document_unit(rows)
        return any(self._record_unit(r, unit_hint) in ELECTRIC_UNITS for r in self._quantity_records(rows))

    # ---------------------------------------------------------------------------------
    def _extract(self, rows: list[Row], parser_output: dict, targets: Sequence[dict], evidence_id: str,
                 document_id: str) -> ExtractionOutcome:
        if not any(cell.text.strip() for row in rows for cell in row.cells):
            return ExtractionOutcome(candidates=[], halt_reason={
                "code": HALT_UNREADABLE,
                "message": "No readable text was found in the document (for example a scan without a text "
                "layer while OCR is off, or an empty file). Upload a text-based PDF or enable OCR.",
            })

        unit_hint = self._document_unit(rows)
        doc_energy = self._document_fuel(rows)
        self._hold_note = None
        records, notes = self._part_records(rows, unit_hint)
        if not records and self._hold_note is None and any(
                re.search(r"(?<![\d,.])\d{1,3}(?: \d{3}){2,}\s*(?:kwh|mwh)\b", _norm(row.text)) for row in rows):
            self._hold_note = self.PLAIN_RUN  # nothing was read and the page has a plain-spaced run before a kWh unit
        if not records and doc_energy is not None and self._hold_note is not None:
            return ExtractionOutcome(candidates=[], halt_reason={
                "code": HALT_UNSUPPORTED,
                "message": f"This is an electricity bill, but it was held for a reviewer: {self._hold_note}.",
            })
        if not records or doc_energy is None:
            return ExtractionOutcome(candidates=[], halt_reason={
                "code": HALT_UNSUPPORTED,
                "message": "No electricity quantity in kWh or MWh was found, so this is not purchased-"
                "electricity evidence (for example a gas, fuel or water bill).",
            }, ai_may_read=self._hold_note is None)
        if (other := self._other_service_note(rows)) is not None:
            notes.append(other)
        outcome = self._statement_bundle(rows, parser_output, targets, evidence_id, document_id, unit_hint,
                                         doc_energy, notes)
        if outcome is None:
            outcome = self._records_to_candidates(rows, parser_output, targets, evidence_id, document_id, records,
                                                  doc_energy, unit_hint)
            outcome.notes.extend(notes)
        return outcome

    OTHER_SERVICE = "natural gas or fuel"

    def _table_fits(self, records: Sequence[UsageRecord]) -> bool:
        return any(self._record_unit(r, None) in ELECTRIC_UNITS for r in records)

    def _has_other_service(self, rows: Sequence[Row]) -> bool:
        gas = StationaryCombustionExtractor()
        return (gas._document_fuel(rows) is not None
                and any(gas._find_unit(r.unit_raw or "") not in ELECTRIC_UNITS for r in gas._quantity_records(rows)))

    # --- the readings of one statement (hooks the thermal extractor overrides) ---------------------------
    def _part_records(self, rows: Sequence[Row], unit_hint: Located | None) -> tuple[list[UsageRecord], list[str]]:
        """The metered usage lines of ``rows`` in kWh or MWh, with a note for anything the reviewer should
        check. A time-of-use table lists on-peak and off-peak lines beside the total.

        A meter detail table replaces the usual read only where that read is whole and clearly off: not held, not
        the meters or their total already (an empty read is a held one and stays), and every usage figure on the bill accounted for."""

        metered = self._meter_records(rows)
        records, notes = self._usual_part_records(rows, unit_hint)
        self._metered = (bool(metered) and bool(records)
                         and not self._already_read(records, metered) and self._accounts_for(metered, records, rows))
        if not self._metered:
            return records, notes
        return metered, []

    @staticmethod
    def _already_read(records: list[UsageRecord], meters: list[UsageRecord]) -> bool:
        """Whether the read is each meter's figure, or one record holding what they add up to. A read that does not
        say which of two sites a meter is at is not: its records would be added together."""

        if any("address" in r.extra for r in meters) and not all("address" in r.extra for r in records):
            return False

        read = sorted(n[0] for r in records if (n := parse_number(r.quantity.raw)) is not None)
        wanted = sorted(n[0] for r in meters if (n := parse_number(r.quantity.raw)) is not None)
        if len(records) == 1 and len(meters) > 1:
            wanted = [math.fsum(wanted)]
        return len(read) == len(wanted) and all(abs(a - b) <= 0.5 for a, b in zip(read, wanted))

    def _accounts_for(self, meters: list[UsageRecord], usual: list[UsageRecord], rows: Sequence[Row]) -> bool:
        """Whether the meter table leaves out nothing the usual read found: each of its records is a meter, a sum of
        them (one table's, or all), or earlier usage the document itself says is history."""

        figures = [(r.quantity.row, n[0]) for r in meters if (n := parse_number(r.quantity.raw)) is not None]
        by_account: dict[str, float] = {}
        for record in meters:
            site = record.extra.get("address")
            number = parse_number(record.quantity.raw)
            by_account[site.raw if site else ""] = by_account.get(site.raw if site else "", 0.0) + (number[0] if number else 0.0)
        known = [f for _, f in figures] + [*by_account.values(), math.fsum(f for _, f in figures)]
        period = self._iso_period(self._document_period(rows))
        first = min(r.index for r, _ in figures if r is not None)
        for record in usual:
            number, row = parse_number(record.quantity.raw), record.quantity.row
            if number is not None and any(abs(number[0] - value) <= 0.5 for value in known):
                continue
            if any(_MONEY_AMOUNT_RE.search(c.text) for c in record.quantity.cells):
                continue  # a charge in the column beside the figures is money, not usage
            if row is None or not self._earlier_usage(rows, row, first, period):
                return False
        return all(any(abs(float(m.group(1).replace(",", "")) - value) <= 0.5 for value in known)
                   or self._earlier_usage(rows, row, first, period)
                   for row in rows if not row.hidden for m in _FIGURE_WITH_UNIT.finditer(_norm(row.text)))

    def _earlier_usage(self, rows: Sequence[Row], row: Row, first: int,
                       period: tuple[str, str] | None) -> bool:
        """Whether the document itself says the line is history: under a history heading, or of other months."""

        if row.index <= first:
            return False
        if any("history" in _norm(r.text) for r in rows[first:row.index] if r.page == row.page):
            return True
        months = [m for c in row.cells for m in _MONTH_YEAR_RE.findall(c.text)]
        return bool(months and period) and all(
            not period[0][:7] <= f"{year}-{self._MONTH_NAMES_SHORT.index(month[:3].lower()) + 1:02d}" <= period[1][:7]  # type: ignore[index]
            for month, year in months)

    _MONTH_NAMES_SHORT = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")

    def _usual_part_records(self, rows: Sequence[Row], unit_hint: Located | None) -> tuple[list[UsageRecord], list[str]]:
        records = [r for r in self._quantity_records(rows) if self._record_unit(r, unit_hint) in ELECTRIC_UNITS]
        before = len(records)
        records = self._whole_figures(records)
        if len(records) < before:
            self._hold_note = self.PLAIN_RUN  # the only lines it drops are plain-spaced runs
        plain = [r for r in records if _PLAIN_RUN_RE.fullmatch(r.quantity.raw.strip())]
        if plain:
            self._hold_note = self.PLAIN_RUN
            records = [r for r in records if r not in plain]
        clear = [r for r in records if not self._priced_x1000(r)]
        if len(clear) < len(records):
            self._hold_note = "a quantity followed by x 1000 beside a price: whether it is in thousands is not clear"
        records = clear
        for record in records:
            self._mark_thousands(record, rows)
        records, notes = self._collapse_time_of_use(records, rows, unit_hint)
        return self._bill_total_of_meters(records, rows), notes

    @staticmethod
    def _whole_figures(records: list[UsageRecord]) -> list[UsageRecord]:
        """A figure printed with a space for its thousands ("186 420 kWh") was read by the shared reader as its first
        group ("186"): it is read as the whole number (written "186,420"). A run of three or more groups with plain
        spaces ("12 345 678") is not one number and is not another's first group either: that line is not read."""

        out: list[UsageRecord] = []
        for record in records:
            raw = record.quantity.raw
            first = re.fullmatch(r"\(?-?(\d{1,3})\)?", raw.strip())
            text = " ".join(" ".join(c.text.split()) for c in record.quantity.cells)
            hit = None
            if first is not None:
                hit = next((m for m in _SPACED_FIGURE.finditer(text)
                            if re.split(f"[{_SPACES}]", m.group("int"))[0] == first.group(1)), None)
                if hit is None:
                    chain = re.search(rf"(?<![\w.,]){first.group(1)}(?:[ ]\d{{3}}){{2,}}(?!\d)", text)
                    if chain is not None:
                        continue  # "12 345 678": separate figures, or one the page does not make clear: held
            joined = _joined_figure(hit) if hit is not None else None
            if joined is _AMBIGUOUS:
                continue
            if joined is not None:
                record.quantity = replace(record.quantity, raw=raw.replace(first.group(1), str(joined), 1))  # type: ignore[union-attr]
            out.append(record)
        return out

    def _mark_thousands(self, record: UsageRecord, rows: Sequence[Row]) -> None:
        """Say on the record (``extra``) where its unit is given in thousands ("'000 kWh", "thousand kWh", "kWh ('000)"):
        in its own unit cell or header, in its label, or in a note of the sheet above it ("All usage in thousands of
        kWh"). One mark however many places say it: the figure is multiplied by 1,000 once."""

        cells = record.quantity.cells
        sources: list[tuple[str | None, Cell | None]] = [
            (record.unit_raw, record.unit_located.cells[0] if record.unit_located and record.unit_located.cells else None),
            (record.quantity_header, cells[0] if cells else None),
            (record.quantity.label_cell.text if record.quantity.label_cell else None, record.quantity.label_cell),
            *((c.text, c) for c in cells),
        ]
        hit = next(((text, cell) for text, cell in sources if _says_thousands(text)), None)
        row = record.quantity.row
        if hit is None and row is not None and row.index < len(rows) and rows[row.index] is row:
            note = self._thousands_note_above(record, rows, row)
            if note is not None:
                hit = (note.text, note)
        if hit is None:
            # the column's heading says a scale no rule above reads: "(000s)" beside a unit column, "million kWh"
            own = [record.unit_raw, record.quantity_header,
                   record.quantity.label_cell.text if record.quantity.label_cell else None]
            unit = self._record_unit(record, None)
            texts = [_norm(t) for t in own if t and not _PRICING.search(_norm(t))]  # "blocks of kWh x 1000": a price
            said = scale_said(texts, unit, self._canonical_unit_or_find) if unit else None
            if said == "times":
                hit = (record.quantity_header or record.unit_raw, cells[0] if cells else None)
            elif said == "unclear":
                record.holds = (*record.holds, bill_notes.UNIT_AMBIGUOUS_FLAG)
        # a table read that had already multiplied the figure: back to the printed one, which is multiplied once below
        printed = parse_number(cells[0].text, quantity=True) if cells else None
        number = record_number(record)
        if printed is not None and number is not None and any(
                abs(number[0] - k * printed[0]) < 1e-6 * max(1.0, abs(number[0])) for k in (1_000, 1_000_000)):
            record.quantity, record.quantity_cell = replace(record.quantity, raw=f"{printed[0]:.10g}"), True
        if hit is not None and row is not None:
            where = hit[1] or record.quantity.label_cell or (cells[0] if cells else None)
            if where is not None:
                record.extra[THOUSANDS_KEY] = Located(" ".join((hit[0] or "").split()), [where], row,
                                                      record.quantity.confidence)

    def _canonical_unit_or_find(self, text: str | None) -> str | None:
        return (self._canonical_unit(text) or self._find_unit(text)) if text else None

    @staticmethod
    def _priced_x1000(record: UsageRecord) -> bool:
        """A figure and its unit followed by "x 1000" in a line that also prices it ("12 kWh x 1000 at $0.11"): the
        "x 1000" may be the figure's scale or the price's, so the line is not read."""

        texts = [c.text for c in record.quantity.cells]
        if record.quantity.label_cell is not None:
            texts.append(record.quantity.label_cell.text)
        return any(_X1000_AFTER_FIGURE.search(_norm(t)) and _PRICING.search(_norm(t)) for t in texts)

    def _thousands_note_above(self, record: UsageRecord, rows: Sequence[Row], row: Row) -> Cell | None:
        """The note of the sheet that says the record's figures are in thousands, or None. A note speaks for the
        table directly under it only: the scan goes up from the record's row, through the rows of its own table to its
        header, and stops at any other table (a header or a row of figures) before it reaches a note. The unit the
        note names has to be the record's own (a kWh note is never read for kVArh or MWh), and a note about meter
        readings is never read for a usage column."""

        unit = self._record_unit(record, None)
        tabled = record.quantity_header is not None or _HEADER_SEPARATOR in (record.quantity.context or "")
        if record.quantity_header is not None and _READING_WORDS.search(_norm(record.quantity_header)):
            return None
        own_header_passed = False
        for above in range(row.index - 1, max(row.index - 13, -1), -1):
            candidate = rows[above]
            if candidate.page != row.page:
                return None
            if tabled and not own_header_passed:
                own_header_passed = self._usage_header(candidate) is not None
                continue  # the rows of its own table, its header among them, are not a note
            note = next((c for c in candidate.cells if _is_thousands_note(c.text)), None)
            if note is not None:
                return note if self._note_fits(note.text, unit) else None
            if self._usage_header(candidate) is not None or self._table_like(candidate):
                return None  # another table sits between the note and this one
        return None

    @staticmethod
    def _table_like(row: Row) -> bool:
        """A header row (two or more cells with no digit) or a row of figures (a cell that is a bare number or a unit
        figure): a line of some table, not a note or a title."""

        if _ENERGY_FIGURE_RE.search(_norm(row.text)):
            return True
        if len(row.cells) < 2:
            return False
        if any(re.fullmatch(r"[\s(\-$]*\d[\d,. ]*\)?%?", c.text) for c in row.cells):
            return True
        return not any(re.search(r"\d", c.text) for c in row.cells)

    @staticmethod
    def _note_fits(note: str, unit: str | None) -> bool:
        """A note names the unit its figures are in: that is the record's unit, or the note names none."""

        low = _norm(note)
        if re.search(r"\breadings?\b", low):
            return False  # "Meter readings in thousands of kWh": the readings, not the usage between them
        named = {("kwh" if u.startswith("kilowatt") else u) for u in _NOTE_UNITS.findall(low)}
        return not named or (unit is not None and named == {unit.lower()})

    def _part_energy(self, rows: Sequence[Row]) -> Located | None:
        return self._document_fuel(rows)

    def _mwh(self, record: UsageRecord, unit_hint: Located | None) -> float | None:
        number = self._figure(record)
        normalized = self._to_mwh(number, self._record_unit(record, unit_hint))
        return normalized.value if normalized is not None else None

    @staticmethod
    def _figure(record: UsageRecord) -> tuple[float, str] | None:
        """The record's figure, times 1,000 when its unit is given in thousands (once)."""

        if _join_spaced(record.quantity.raw) is None:
            return None  # "12 345 678" in one cell: not one figure (the shared read would take it), so none is read
        number = record_number(record)
        if number is not None and THOUSANDS_KEY in record.extra:
            return number[0] * 1000, number[1]
        return number

    def _collapse_time_of_use(self, records: list[UsageRecord], rows: Sequence[Row],
                              unit_hint: Located | None) -> tuple[list[UsageRecord], list[str]]:
        """Per meter or table block: when the on-peak, off-peak and similar lines add up to the block's own
        total (a line labelled total, or the Total row right under the table) within half a percent, the total
        is the record and the parts are not. Parts that do not add up, or have no total, are all kept and
        the reviewer is told: dropping a meter's real usage would be silent, keeping it is visible."""

        out: list[UsageRecord] = []
        notes: list[str] = []
        for block in _blocks(records):
            parts = [r for r in block if _is_part(r)]
            if not parts:
                out.extend(block)
                continue
            values = [self._mwh(r, unit_hint) for r in parts]
            total_record = next((r for r in block if _is_total(r)), None)
            if total_record is None:
                total_record = self._total_row_under(parts, rows, unit_hint)
            total = self._mwh(total_record, unit_hint) if total_record is not None else None
            if (total_record is None or total is None or None in values
                    or abs(sum(v for v in values if v is not None) - total) > TOU_TOLERANCE * abs(total)):
                out.extend(block)
                if TOU_NOTE not in notes:
                    notes.append(TOU_NOTE)
                continue
            out.extend(r for r in block if r not in parts)
            if total_record not in block:  # the Total row under the table, read as a record of its own
                out.append(total_record)
        return out, notes

    def _total_row_under(self, parts: list[UsageRecord], rows: Sequence[Row],
                         unit_hint: Located | None) -> UsageRecord | None:
        """A "Total" row right under the time-of-use lines, as a record of its own (the table reader stops at
        it): its figure is the cell nearest the parts' sum."""

        last = parts[-1].quantity.row
        if last is None or last.index + 1 >= len(rows):
            return None
        under = rows[last.index + 1]
        if not under.cells or _TOTAL_RE.match(_norm(under.cells[0].text)) is None:
            return None
        wanted = sum(v for v in (self._mwh(r, unit_hint) for r in parts) if v is not None)
        best: tuple[float, Any, Any] | None = None
        for cell in under.cells[1:]:
            number = parse_number(cell.text, quantity=True)
            if number is None:
                continue
            probe = UsageRecord(quantity=Located(number[1], [cell], under, parts[-1].quantity.confidence),
                                unit_raw=parts[-1].unit_raw, unit_located=parts[-1].unit_located, hint=None,
                                quantity_cell=True,
                                extra={k: v for k, v in parts[-1].extra.items() if k == THOUSANDS_KEY})
            value = self._mwh(probe, unit_hint)
            if value is not None and (best is None or abs(value - wanted) < best[0]):
                best = (abs(value - wanted), cell, number)
        if best is None:
            return None
        _, cell, number = best
        header = (parts[-1].quantity.context or "").split(_HEADER_SEPARATOR, 1)[0]
        quantity = Located(number[1], [cell], under, parts[-1].quantity.confidence,
                           context=f"{header}{_HEADER_SEPARATOR}{under.text}")
        # The total belongs to the meter its parts were read under, so it keeps that id and what the id is (a meter or not).
        owner = next((r for r in parts if r.hint and not _COMPONENT_RE.search(_norm(r.hint))
                      and _TOTAL_RE.match(_norm(r.hint)) is None), None)
        return UsageRecord(quantity=quantity, unit_raw=parts[-1].unit_raw, unit_located=parts[-1].unit_located,
                           hint=owner.hint if owner else None, hint_kind=owner.hint_kind if owner else None,
                           quantity_cell=True,
                           extra={k: v for k, v in parts[-1].extra.items() if k == THOUSANDS_KEY})

    def _statement_bundle(self, rows: list[Row], parser_output: dict, targets: Sequence[dict], evidence_id: str,
                          document_id: str, unit_hint: Located | None, doc_energy: Located,
                          notes: list[str]) -> ExtractionOutcome | None:
        """One record per statement for a file holding several (EXT-015), numbered in file order and
        read from each statement's own pages; None when the file is read whole (see ``_statement_parts``)."""

        parts, split_note = self._statement_parts(rows, unit_hint)
        if parts is None:
            if split_note:
                notes.append(split_note)
            return None
        bundle_notes = [split_note] if split_note else []
        candidates: list[dict] = []
        part_notes: list[str] = []
        first_index = 1
        inherited = self._inherited_values(rows, [part for part, *_ in parts])
        for part, part_hint, records, more in parts:
            energy = self._part_energy(part) or doc_energy
            outcome = self._records_to_candidates(part, parser_output, targets, evidence_id, document_id, records,
                                                  energy, part_hint, first_index=first_index, multi=True,
                                                  inherited=inherited)
            candidates.extend(outcome.candidates)
            part_notes.extend(n for n in more if n not in part_notes)
            first_index += len(with_blank_rows(records))
        return ExtractionOutcome(candidates=candidates, records=first_index - 1,
                                 notes=[*bundle_notes, *(n for n in part_notes if n not in bundle_notes)])

    def _records_to_candidates(self, rows: list[Row], parser_output: dict, targets: Sequence[dict],
                               evidence_id: str, document_id: str, records: list[UsageRecord],
                               doc_energy: Located, unit_hint: Located | None, *, first_index: int = 1,
                               multi: bool | None = None,
                               inherited: dict[str, Located | None] | None = None) -> ExtractionOutcome:
        """One candidate per target for each usage record; the bill's own fields (facility,
        address, supplier, account) are shared by its records. A statement of a bundle is numbered
        on from the statements before it (``first_index``, ``multi``)."""

        facility, address_from_facility = self._facility(rows)
        document_values: dict[str, Located | None] = {
            "facility_name": facility,
            "service_address": self._address(rows) or address_from_facility,
            "supplier_name": self._supplier(rows),
            "account_number": self._account(rows),
            "meter_number": self._bill_meter(rows),
            "statement_date": self._statement_date(rows),
        }
        self._apply_inherited(document_values, rows, inherited)
        if self._metered:
            self._names_off_money_lines(rows, document_values)
        period = self._document_period(rows)
        # Records at different addresses are different sites: the bill's one facility name is none of theirs.
        several_sites = len(set(_site_keys([r.extra["address"].raw for r in records
                                            if r.extra.get("address") is not None]).values())) > 1

        candidates: list[dict] = []
        reasons: dict[str, str | None] = {}
        records = with_blank_rows(records)
        multi = len(records) > 1 if multi is None else multi
        for index, record in enumerate(records, start=first_index):
            values = self._record_values(record, self._record_period(rows, record, period), doc_energy, unit_hint,
                                         rows)
            record_index = index if multi else None
            record_key = self._record_key(index, record, values) if multi else None
            record_candidates: list[dict] = []
            for target in targets:
                field_id = str(target.get("field_id") or "")
                if field_id in DOCUMENT_FIELDS:
                    header = document_values.get(field_id)
                    own = self._record_own_value(field_id, record)
                    if field_id == "facility_name" and header is not None and record.extra.get("address") is not None \
                            and (header.last_resort or several_sites):
                        header = None  # the customer is not a site: a meter with its own address is placed by it
                    if field_id == "facility_name":
                        # an electricity table has no site column of its own; a table read by its layout names the place
                        # (a place from a column of the row wins; one from a title or a tab never replaces a header that matched)
                        own = record.extra.get("site") or (
                            record.extra.get("layout_site") if header is None or header.last_resort else None)
                    candidate = self._candidate_for_text(
                        target, own or header, document_id, evidence_id, record_key, record_index, parser_output,
                        field_id)
                    self._annotate_document_value(candidate, field_id, header, own, record, multi, rows, reasons,
                                                  parser_output)
                    record_candidates.append(candidate)
                elif field_id == "energy_type" or field_id in RECORD_FIELDS:
                    record_candidates.append(self._record_candidate(
                        target, values, document_id, evidence_id, record_key, record_index, parser_output))
                else:
                    record_candidates.append(self._missing(target, document_id, evidence_id, record_key,
                                                           record_index, ["unsupported_extraction_method"]))
            if record.double_count:
                for candidate in record_candidates:
                    if POSSIBLE_DOUBLE_COUNT not in candidate["validation_flags"]:
                        candidate["validation_flags"] = [*candidate["validation_flags"], POSSIBLE_DOUBLE_COUNT]
            if record.total_check:
                record_candidates.append(self._total_check_candidate(
                    record, document_id, evidence_id, record_key, record_index, parser_output))
            if multi:
                label = self._record_display(index, record, values)
                for candidate in record_candidates:
                    candidate["display_label"] = f"{candidate['display_label']} ({label})"
                    candidate["source_reference"]["record_key"] = record_key
                    if record.hint_kind:  # what the id in the key is: a meter, or not
                        candidate["source_reference"]["record_id_kind"] = record.hint_kind
            candidates.extend(record_candidates)
        return ExtractionOutcome(candidates=candidates, records=len(records))

    # ---------------------------------------------------------------------------------
    def _record_values(self, record: UsageRecord | None, period: tuple[Located | None, Located | None],
                       doc_fuel: Located, unit_hint: Located | None,
                       rows: Sequence[Row] | None = None) -> dict[str, Any]:
        values = super()._record_values(record, period, doc_fuel, unit_hint, rows)
        quantity = values.get("activity_quantity")
        if record is None or quantity is None:
            return values
        located, number, _ = quantity
        if _PLAIN_RUN_RE.fullmatch(record.quantity.raw.strip()):
            number = None  # "12 345 678": three groups with plain spaces are not one figure on any path: held, not read
        if number is not None and THOUSANDS_KEY in record.extra:
            number = (number[0] * 1000, number[1])  # "'000 kWh": the printed figure is in thousands, once
        normalized = self._to_mwh(number, self._record_unit(record, values.get("unit_hint")))
        values["activity_quantity"] = (located, number, normalized)
        unit = values.get("activity_unit")
        if unit is not None:
            values["activity_unit"] = (unit[0], unit[1], normalized)
        return values

    @staticmethod
    def _to_mwh(number: tuple[float, str] | None, unit: str | None) -> fuel_units.NormalizedQuantity | None:
        """kWh/MWh -> MWh. The shared fuel normalizer would turn kWh into MMBtu."""

        if number is None or unit not in ELECTRIC_UNITS:
            return None
        value = float(number[0]) if unit == TARGET_UNIT else fuel_units.convert(number[0], unit, TARGET_UNIT)
        return fuel_units.NormalizedQuantity(
            value=value,
            unit=TARGET_UNIT,
            dimension=fuel_units.ENERGY,
            original_value=float(number[0]),
            original_unit=unit,
            converted=unit != TARGET_UNIT,
        )

    def _record_candidate(self, target: dict, values: dict[str, Any], document_id: str, evidence_id: str,
                          record_key: str | None, record_index: int | None, parser_output: dict) -> dict:
        if str(target.get("field_id")) != "energy_type":
            return super()._record_candidate(target, values, document_id, evidence_id, record_key, record_index,
                                             parser_output)
        located, energy = values["fuel_type"]
        if energy is None:
            return self._missing(target, document_id, evidence_id, record_key, record_index)
        return self._candidate(target, located, located.raw, energy, None, document_id, evidence_id, record_key,
                               record_index, parser_output, [])
