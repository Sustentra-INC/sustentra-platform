"""What each figure a lookup returned is: its value, unit, source and what it is about. No I/O.

A file's name is never a figure: what is written in it is not read. What an answer says is checked against these in
``ask_facts``.
"""

from __future__ import annotations

import re
import unicodedata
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
REFUSALS = (BOTH_REFUSAL, WHOLE_REFUSAL, SUMMARY_REFUSAL, UNCOUNTED_REFUSAL, FLAGGED_REFUSAL, MEASURE_REFUSAL, SIDE_REFUSAL, BASIS_REFUSAL,
            ZERO_REFUSAL, PART_REFUSAL, OVERLAP_REFUSAL)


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


def _plain_words(text: str) -> str:
    """The words alone: no case, punctuation, quotes, markup or invisible characters."""

    text = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    text = re.sub(r"<[^<>]{0,80}>", " ", text).replace("&", " and ").casefold()
    return " " + " ".join(re.findall(r"[^\W_]+", text)) + " "


def repeats_refusal(text: str, marker: re.Pattern[str]) -> bool:
    """Whether the text holds one of the refusal sentences, however it is dressed or whatever sentence it is in."""

    held = _plain_words(marker.sub(" ", text))
    return any(_plain_words(refusal) in held for refusal in REFUSALS)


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


def _year_month(date: str) -> tuple[int, int] | None:
    """(year, month) of a date as stored ("2025-01-31", "2025-01") or as shown ("01/31/25", "01/2025")."""

    if iso := re.match(r"(\d{4})-(\d\d)", date):
        year, month = int(iso[1]), int(iso[2])
    elif us := re.match(r"(\d\d)/(?:\d\d/)?(\d{4}|\d\d)$", date):
        year, month = int(us[2]) % 100 + 2000, int(us[1])
    else:
        return None
    return (year, month) if 1 <= month <= 12 else None


def _months_of(row: Mapping[str, Any]) -> Tags:
    """The months a row is about: its service period's, or its coverage month."""

    ends = [row.get("service_period_start"), row.get("service_period_end")]
    if isinstance(row.get("month"), str):
        ends = [row["month"]]
    found = [month for value in ends if isinstance(value, str) if (month := _year_month(value))]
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


_NUMBER_TEXT = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?|(?<![\w.])\.\d+")


def _decimal(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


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
            if isinstance(node.get("total_of"), str):  # a total a company's document states
                tags = tags | tags_of_ref(f"calc:{node['total_of']}")
            if "coverage_percent" in node:
                tags = tags | check_tags(node)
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
                elif k not in ("result", "ref", "file_name", "order"):
                    walk(v, ref, unit, tags, str(k))
            return
        if isinstance(node, list):
            for item in node:
                walk(item, ref, unit, tags, key)
            return
        if isinstance(node, str) and not (key in _VALUE_KEYS and _decimal(node) is not None):
            node = without_file_names(node)
            for m in _NUMBER_TEXT.finditer(node):
                add(m.group(0), unit=unit_after(node, m.end()), ref=ref, tags=tags)
            return
        if isinstance(node, bool) or not isinstance(node, (int, float, str)):
            return
        own = ""
        if key.endswith("_pct"):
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
        elif key == "tolerance_pct":
            tags = tags | {("setting", "tolerance")}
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
    """What a worked sum or share is about: every part's, and only where every part says (a basis: where any does). A
    difference is about neither."""

    if operation == "difference":  # about either of its two figures, and only ever stated as a difference
        apart = {(f"{which}:{k}", v) for which, f in zip(("first", "second"), figures, strict=True)  # each side as it is
                 for k, v in (*f.about, ("value", str(f.value)), ("side", f.side), ("basis", f.basis)) if v}
        return frozenset({("difference", "yes")} | {t for f in figures for t in f.about if t[0] != "side"}
                         | {("basis", f.basis) for f in figures if f.basis} | apart)
    if operation == "share":  # the part's figure, in the whole: the words after "of" name the whole
        part, whole = list(figures)
        kept = {(k, v) for k, v in part.about if k != "side"} | {("basis", f.basis) for f in (part, whole) if f.basis}
        named = [*whole.about, ("basis", whole.basis), ("side", whole.side), ("label", whole.label.casefold())]
        return frozenset({("share", "yes")} | kept | {("whole:" + k, v) for k, v in named if v})
    out: set[tuple[str, str]] = {("sum", "yes")} if operation == "sum" else set()
    for kind in ("scope", "category", "fuel", "gas", "refrigerant", "flow", "site", "month", "year", "basis"):
        held = [{v for k, v in f.about if k == kind} | ({f.basis} - {""} if kind == "basis" else set()) for f in figures]
        if all(held) or (kind == "basis" and any(held)):
            out |= {(kind, v) for values in held for v in values}
    return frozenset(out)


# --- the words that say what a figure is about -----------------------------------------------------------------

# "the company's Scope 1": whose it is, so the reported one, unless the clause says it was recalculated
_OWNED = r"\bcompany(?:'s)?\s+(?:own\s+)?(?=scope[\s-]*[12]\b)"
LABELS: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    kind: tuple((value, re.compile(pattern, re.IGNORECASE)) for value, pattern in found)
    for kind, found in {
        "basis": (("location", r"\blocation(?:[\s-]+based|\s+basis)\b"), ("market", r"\bmarket(?:[\s-]+based|\s+basis)\b")),
        "side": (("workbook", r"\bworkbook\b"), ("reported", r"(?<![\w-])reported\b|\btheirs\b|\bcompany(?:'s)?\s+(?:own\s+)?(?:figure|total|number)\b|"
                              r"\bcompany(?:'s)?\s+(?=\d)|\b(?:statement|assertion)\b|"
                              r"\bcompany\s+(?:put|puts|states?|stated|says?|said|gives?|gave|shows?|showed|lists?|listed|has|had)\b"),
                 ("reported", _OWNED),
                 ("recalculated", r"\bre-?calculat\w+|\bre-?comput\w+|\bours\b|\bour\s+(?:figure|total|number|calculation)\b|"
                                  r"\bwe\s+(?:get|got|calculated?|computed?|work(?:ed)?\s+(?:it\s+)?out|make\s+it)\b|"
                                  r"\bsustentra(?:'s)?\s+(?:figure|total|number|is|works|scope[\s-]*[12])\b|"
                              r"\bfrom\s+the\s+bills\b|\bthe\s+bills\s+(?:give|gives|show|shows|add)\b")),
        "scope": (("1", r"\bscope[\s-]*1\b"), ("2", r"\bscope[\s-]*2\b"), ("3", r"\bscope[\s-]*3\b")),
        "flow": (("recovered", r"\brecover(?:ed|y|ies)?\b"), ("added", r"\badded\b|\btopped[\s-]up\b|\brecharged\b")),
        "category": (("stationary", r"\bstationary\b"), ("mobile", r"\bmobile\b"),
                     ("fugitive", r"\bfugitive\b|\brefrigerants?\b"), ("process", r"\bprocess\s+emissions?\b"),
                     ("electricity", r"\belectricity\b|\bpower\b"), ("steam", r"\bsteam\b"),
                     ("heating", r"\bpurchased\s+heating\b"), ("cooling", r"\bcooling\b")),
        "gas": (("co2", r"\bCO2\b(?!\s*-?\s*e)|\bcarbon\s+dioxide\b(?!\s+equivalent)"), ("ch4", r"\bCH4\b|\bmethane\b"),
                ("n2o", r"\bN2O\b|\bnitrous\s+oxide\b"), ("hfcs", r"\bHFCs?\b"), ("pfcs", r"\bPFCs?\b"), ("sf6", r"\bSF6\b"),
                ("nf3", r"\bNF3\b"), ("biogenic", r"\bbiogenic\b")),
    }.items()}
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


