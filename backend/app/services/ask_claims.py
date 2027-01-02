"""What each figure a lookup returned is: its value, unit, source and what it is about. No I/O.

A file's name is never a figure: what is written in it is not read. What an answer says is compared with these in
``ask_check``.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services import ask_fuels

Tags = frozenset[tuple[str, str]]  # what a figure is about: (kind, value)
_NONE: Tags = frozenset()


@dataclass(frozen=True)
class Fact:
    """One figure a lookup returned. ``ref`` is the source it belongs to ("" when none is named); ``raw`` is set when
    ``value`` was rounded for a screen. ``tags`` say what it is about: scope, basis, side, category, fuel, gas, site,
    whether it is a difference, and a comparison's tolerance status."""

    value: Decimal
    unit: str = ""  # normalised ("t", "%", "mmbtu"); "" for a plain number
    ref: str = ""
    tags: Tags = _NONE
    raw: Decimal | None = None

    def get(self, kind: str) -> set[str]:
        return {value for k, value in self.tags if k == kind}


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
A_UNIT = r"[\s-]{0,2}(?:" + "|".join(pattern for _, pattern in _UNITS) + ")"
_UNIT_AFTER = re.compile(r"[\s-]{0,2}(?:" + _UNIT + ")", re.IGNORECASE)


def unit_after(text: str, at: int) -> str:
    found = _UNIT_AFTER.match(text, at)
    return next((_UNITS[int(k[1:])][0] for k, v in found.groupdict().items() if v), "") if found else ""


def unit_name(unit: Any) -> str:
    """A unit as the data names it, in the same words as ``unit_after``."""

    text = str(unit or "").strip().replace("₂", "2")
    return unit_after(text, 0) or re.sub(r"\s+", "", text).casefold()


# --- the refusals the lookups give the model: their wording is not approved for the screen ------------------------

SUMMARY_REFUSAL = "A value from a summary document or company workbook is reference only and is never added to others."
UNCOUNTED_REFUSAL = "Only values that are in the totals can be added together."
FLAGGED_REFUSAL = "The quality check flags two of these records as duplicates or overlapping, so they are not added."
MEASURE_REFUSAL = "These measure different things and cannot be combined."
SIDE_REFUSAL = "A reported figure and a recalculated one can only be compared (difference)."
BASIS_REFUSAL = "Location-based and market-based figures can only be compared (difference)."
ZERO_REFUSAL = "A share of zero or of a negative figure cannot be worked out."
PART_REFUSAL = "The first figure is not a part of the second, so it has no share of it."
OVERLAP_REFUSAL = "These overlap (the same figure, or a total and one of its parts), so adding them counts twice."
WHOLE_REFUSAL = "A share is only of one looked-up line, category or scope total, or of both scopes together."
BOTH_REFUSAL = ("Reported against recalculated is compared on one basis: location with location, market with market.")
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
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")


REFRIGERANT = re.compile(r"(?<![\w-])R-?(\d{2,3}[A-Za-z]{0,2})(?![\w-])", re.IGNORECASE)


def tags_of_ref(ref: str) -> Tags:
    """What a recalculation ref, or a line's key, names."""

    kind, _, key = ref.partition(":")
    key, out = key.lower(), set()
    if kind == "line":
        parts = key.split(":")
        if len(parts) >= 3 and parts[0] in ("s1", "s2"):
            out.add(("scope", parts[0][1]))
            category = parts[2] if parts[1] == "purchased_energy" else parts[1]
            out |= {("category", name) for start, name in _CATEGORY_KEYS if category.startswith(start)}
            if parts[1] != "purchased_energy" and (fuel := ask_fuels.in_key(parts[2])):
                out.add(("fuel", fuel))
            if code := REFRIGERANT.fullmatch(parts[2]):
                out.add(("refrigerant", code[1]))
            if parts[1] == "fugitive":
                out.add(("flow", "added"))  # a fugitive line holds what was lost or added, never what was recovered
        return frozenset(out)
    if kind != "calc" or key.startswith(("worked", "attention")):
        return _NONE
    scope = ("1" if key.startswith(("scope1", "stationary", "mobile", "fugitive", "process", "biogenic")) else
             "2" if key.startswith(("scope2", "purchased")) else "3" if key.startswith("scope3") else "")
    if scope:
        out.add(("scope", scope))
    if scope == "2":
        out.add(("basis", "market" if "market" in key else "location"))
    out |= {("category", name) for start, name in _CATEGORY_KEYS if start in key}
    out |= {("gas", gas) for gas in ("co2", "ch4", "n2o", "hfcs", "pfcs", "sf6", "nf3") if key.endswith("_" + gas)}
    if "biogenic" in key:
        out.add(("gas", "biogenic"))
    return frozenset(out)


def row_tags(row: Mapping[str, Any]) -> Tags:
    """What a lookup's row says it is about: the line(s) it is filed on and its site."""

    out: set[tuple[str, str]] = set()
    lines = row.get("on_line") or ([row["line_key"]] if isinstance(row.get("line_key"), str) else [])
    for key in lines:
        out |= tags_of_ref(f"line:{key}")
    if isinstance(row.get("site"), str):
        out.add(("site", row["site"].casefold()))
    return frozenset(out) | _months_of(row)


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


def _months_of(row: Mapping[str, Any]) -> Tags:
    """The months a row is about: its service period's, or its coverage month."""

    ends = [row.get("service_period_start"), row.get("service_period_end")]
    if isinstance(row.get("month"), str):
        ends = [row["month"]]
    elif isinstance(row.get("months"), list):
        ends = row["months"]
    found = [month for value in ends if isinstance(value, str) if (month := year_month(value))]
    if not found:
        return _NONE
    first, last = min(found), max(found)
    count = min((last[0] - first[0]) * 12 + last[1] - first[1], 11)
    return frozenset({("month", _MONTHS[(first[1] - 1 + n) % 12]) for n in range(count + 1)}
                     | {("year", str(year)) for year in (first[0], last[0])})


FILE_NAME = re.compile(r"(?<![\w/.-])[\w-]+(?:\.[\w-]+)*\.(?:pdf|xlsx?|csv|docx?|png|jpe?g|tiff?|heic|txt|eml|msg|zip|xlsm)\b",
                       re.IGNORECASE)


def without_file_names(text: str, names: Collection[str] = ()) -> str:
    """The text with every file name blanked: those given (they may hold spaces), and anything ending like one."""

    for name in sorted(names, key=len, reverse=True):
        text = text.replace(name, " ")
    return FILE_NAME.sub(" ", text)


_DATE = re.compile(r"(?<![\d/-])(?:\d{4}-\d\d(?:-\d\d)?|\d\d/\d\d/\d\d(?:\d\d)?)(?![\d/-])")
_NUMBER_TEXT = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?|(?<![\w.])\.\d+")


def _decimal(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


_NO_FIGURE = frozenset({"result", "ref", "file_name", "order", "document_id", "document_ids", "line_key", "on_line",
                        "figure", "rest", "id", "candidate_id", "field_key"})
_NOT_COUNTS = frozenset({"page", "record", "number", "requestNumber", "start", "next_start"})
_VALUE_KEYS = ("quantity", "value", "as_read", "ai_read")


def check_tags(row: Mapping[str, Any]) -> Tags:
    """What a quality check's coverage is about: its facility, its category and the fuel its message names."""

    site = str(row.get("facility") or "")
    message = str(row.get("message") or "").replace(site, " ") if site else str(row.get("message") or "")
    out = {t for t in tags_of_ref(f"calc:{row.get('category')}") if t[0] != "basis"}
    out |= {("fuel", ask_fuels.key_of(m.group(0))) for m in ask_fuels.pattern().finditer(message)}
    return frozenset(out | ({("site", site.casefold())} if site else set()))


def facts_of(result: Any, rounded: Iterable[tuple[Any, Any]] = ()) -> list[Fact]:
    """Every figure of one lookup's result, with the unit and labels its place gives it."""

    raws: dict[Decimal, list[Decimal]] = {}
    for value, out in rounded:
        raw, shown = _decimal(value), _decimal(out)
        if raw is not None and shown is not None:
            raws.setdefault(shown, []).append(raw)
    out_facts: list[Fact] = []

    def add(value: Any, **at: Any) -> None:
        number = _decimal(value)
        if number is None:
            return
        shown_from: list[Decimal | None] = [*raws.get(number, [])] or [None]
        for raw in shown_from:
            out_facts.append(Fact(number, raw=raw, **at))

    def walk(node: Any, ref: str, unit: str, tags: Tags, key: str) -> None:
        if isinstance(node, dict):
            named = node.get("ref")
            if isinstance(named, str) and ":" in named:
                ref, unit, tags = named, "", tags_of_ref(named)
            tags = tags | row_tags(node)
            if node.get("company_source") == "workbook":
                tags = tags | {("source", "workbook")}
            if flow := {"Refrigerant added": "added", "Refrigerant recovered": "recovered"}.get(str(node.get("field"))):
                tags = tags | {("flow", flow)}
            for total in (node.get("total_of"), node.get("company_stated_total_of")):  # a total a company's document states
                if isinstance(total, str):
                    of = tags_of_ref(f"calc:{total.replace(' ', '_')}")
                    tags = tags | (of if "based" in total or "market" in total or "location" in total else {t for t in of if t[0] != "basis"}) | {("side", "reported")}
            if "coverage_percent" in node:
                tags = tags | check_tags(node)
            if node.get("side") in ("reported", "recalculated"):  # one part of a worked figure
                tags = tags | {("side", node["side"])}
            if node.get("scope") in ("s1", "s2"):
                tags = tags | {("scope", node["scope"][1])}
            if node.get("status") in ("within_tolerance", "exceeds_tolerance"):
                add(0, unit="status", ref=ref, tags=frozenset({("status", node["status"])}))
            unit = unit_name(node["unit"]) if isinstance(node.get("unit"), str) else unit
            for k, v in node.items():
                if k in ("categories", "co2e_t_by_gas"):
                    for gas, number in _leaves(v, ""):
                        about = tags | {("side", "recalculated")}
                        if k == "co2e_t_by_gas" and gas:
                            about = about | {("gas", gas.lower())}
                        add(number, unit="t", ref=ref, tags=about)
                # a worked result is held by evidence.figures, with its identity; an item's place in a list is no figure
                elif k not in _NO_FIGURE:
                    walk(v, ref, unit, tags, str(k))
            return
        if isinstance(node, list):
            if key != "members":  # a list's own count is its "count"
                add(len(node), ref=ref, tags=tags | {("count", key)})
            for item in node:
                walk(item, ref, unit, tags, key)
            return
        if isinstance(node, str) and not (key in _VALUE_KEYS and _decimal(node) is not None):
            node = _DATE.sub(lambda m: " " * len(m[0]), without_file_names(node))
            for m in _NUMBER_TEXT.finditer(node):
                add(m.group(0), unit=unit_after(node, m.end()), ref=ref, tags=tags)
            return
        if isinstance(node, bool) or not isinstance(node, (int, float, str, Decimal)):
            return
        own = ""
        if key.endswith(("_pct", "_percent")):
            own = "%"
        elif key.endswith("_t") or key.startswith("total_co2e"):
            own = "t"
        elif key in ("reported", "recalculated", "difference", *_VALUE_KEYS):
            own = unit
        if key.startswith("reported") and ("source", "workbook") in tags:
            tags = tags | {("side", "workbook")}
        if key.startswith("reported"):
            tags = frozenset(t for t in tags if not (t[0] == "basis" and ref.startswith("line:"))) | {("side", "reported")}
            if ref.startswith("line:") and ("scope", "2") in tags:
                tags = tags | {("basis", "unknown")}  # which basis the company reported is not said
        elif key == "recalculated" or key in ("total_co2e_t", "total_co2e"):
            tags = tags | {("side", "recalculated")}
            if ref.startswith("line:") and ("scope", "2") in tags:
                tags = tags | {("basis", "location")}
        elif key.startswith("difference"):
            tags = tags | {("difference", "yes")}
        elif isinstance(node, int) and not own and key not in _NOT_COUNTS:
            tags = tags | {("count", key)}
        add(node, unit=own, ref=ref, tags=tags)

    walk(result, "", "", _NONE, "")
    return out_facts


def _leaves(node: Any, name: str) -> Iterable[tuple[str, Any]]:
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _leaves(v, str(k))
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        yield name, node


def facts_of_figures(figures: Mapping[str, Any]) -> list[Fact]:
    """The figures ``calculate`` may use, unrounded and with what they are about."""

    out = []
    for name, figure in figures.items():
        ref = name.rsplit("|", 1)[0]
        if not ref.startswith(("doc:", "line:", "calc:")):
            ref = name.split("|", 1)[0]
        tags = set(figure.about)
        for kind, held in (("side", figure.side), ("basis", figure.basis)):
            if held:
                tags = {t for t in tags if t[0] != kind} | {(kind, held)}
        if figure.pending:
            tags.add(("pending", "yes"))
        if figure.missing:
            tags.add(("inputs open", "yes"))
        out.append(Fact(figure.value, unit_name(figure.unit), ref, frozenset(tags)))
    return out


def combined(figures: Collection[Any], operation: str) -> Tags:
    """What a worked figure is about: what all its parts are about together. A share or a difference is of no one side."""

    out: set[tuple[str, str]] = {(operation, "yes")}
    for kind in ("scope", "category", "fuel", "gas", "refrigerant", "flow", "site", "month", "year", "basis"):
        held = [{v for k, v in f.about if k == kind} | ({f.basis} - {""} if kind == "basis" else set()) for f in figures]
        if all(held) or (kind == "basis" and any(held)):
            out |= {(kind, v) for values in held for v in values}
    return frozenset(out)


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


