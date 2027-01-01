"""What an answer claims about a figure, checked against the source it cites. No I/O.

That a number appears somewhere in the lookups is not enough: its unit, the words around it (reported or recalculated,
location- or market-based, Scope 1 or 2, above or below) and the cited source must all fit the figure it came from.
Where that cannot be told, the answer is refused rather than guessed.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping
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
_UNIT_AFTER = re.compile(r"[\s-]{0,2}(?:" + _UNIT + ")", re.IGNORECASE)
_ANY_UNIT = "(?:" + "|".join(pattern for _, pattern in _UNITS) + ")"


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


# words that make a typed quantity sound like the engagement's own
_OUR_DATA = re.compile(r"\b(?:company|client|bills?|invoices?|documents?|meters?|records?|accepted|used|uses|usage|"
                       r"consum\w*|bought|purchased|emit\w*|emissions|sites?|facilit\w*|engagement|scope)\b",
                       re.IGNORECASE)


def conversion_problems(answer: str, cited: Collection[str], converted: Mapping[str, tuple[str, Decimal, Decimal, str, bool]],
                        marker: re.Pattern[str], sites: Collection[str]) -> list[str]:
    """A converted figure is said with what it was converted from; a quantity the auditor typed is never made to sound
    like the engagement's."""

    out: list[str] = []
    bare = _blank(marker, answer)
    stated = {_decimal(m.group(0).rstrip(",.")) for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", bare)}
    for ref, (shown, start, exact, unit, typed) in converted.items():
        if ref not in cited and _decimal(shown) not in stated:
            continue
        if not (stated_with_unit(bare, start, unit) or stated_with_unit(bare, exact, unit)):
            out.append(f"Say what was converted, with its unit: {start} {unit}.")
        if typed:
            for part in _SENTENCE.split(answer):
                plain = _blank(marker, part)
                about = ref in part or any(_decimal(m.group(0).rstrip(",.")) == _decimal(shown)
                                           for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", plain))
                if about and (_OUR_DATA.search(plain)
                              or any(p.search(plain) for _, p in site_patterns(sites))):
                    out.append("The quantity converted was typed in the question: say only the conversion, not whose "
                               "it is.")
    return out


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


_REFRIGERANT = re.compile(r"(?<![\w-])R-?(\d{2,3}[A-Za-z]{0,2})(?![\w-])", re.IGNORECASE)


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
            if code := _REFRIGERANT.fullmatch(parts[2]):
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


_NUMBER_TEXT = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?|(?<![\w.])\.\d+")


def _decimal(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


_VALUE_KEYS = ("quantity", "value", "as_read", "ai_read")


def _check_tags(row: Mapping[str, Any]) -> Tags:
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
            if flow := {"Refrigerant added": "added", "Refrigerant recovered": "recovered"}.get(str(node.get("field"))):
                tags = tags | {("flow", flow)}
            if isinstance(node.get("total_of"), str):  # a total a company's document states
                tags = tags | tags_of_ref(f"calc:{node['total_of']}")
            if "coverage_percent" in node:
                tags = tags | _check_tags(node)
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
                elif k not in ("result", "ref"):  # a worked result is held by evidence.figures, with its identity
                    walk(v, ref, unit, tags, str(k))
            return
        if isinstance(node, list):
            for item in node:
                walk(item, ref, unit, tags, key)
            return
        if isinstance(node, str) and not (key in _VALUE_KEYS and _decimal(node) is not None):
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
        out.append(Fact(figure.value, unit_name(figure.unit), ref, frozenset(tags)))
    return out


def combined(figures: Collection[Any], operation: str) -> Tags:
    """What a worked sum or share is about: every part's, and only where every part says (a basis: where any does). A
    difference is about neither."""

    if operation == "difference":  # about either of its two figures, and only ever stated as a difference
        return frozenset({("difference", "yes")} | {t for f in figures for t in f.about if t[0] != "side"}
                         | {("basis", f.basis) for f in figures if f.basis})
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


# --- what the answer says -------------------------------------------------------------------------------------

_SCALE = re.compile(
    r"\b(?:hundred|thousand|million|billion|trillion|dozen|lakh|crore)(?:s(?!\s+separator)|th)?\b"
    r"|\d\s?(?:(?-i:k|K|M|bn|mn|mm)|(?-i:m)(?=\s*(?:t\b|tonnes?|CO2))|grand)(?![A-Za-z0-9²³])"
    r"|\b\d+(?-i:[OI])+\d*\b", re.IGNORECASE)  # a letter written for a digit ("1OO")
_WORD_NUMBER = (r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
                r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|half|"
                r"third|quarter)")
_SPELLED = re.compile(
    r"\b" + _WORD_NUMBER + r"(?:[\s-]+(?:a|an|of\s+a|point\s+\w+))?[\s-]+" + _ANY_UNIT
    + r"|(?<!first )(?<!second )\b(?:half|a\s+third|two[\s-]thirds|a\s+quarter|three[\s-]quarters)\s+(?:of|as)\b"
    r"|\b(?:twice|thrice|doubled?(?![\s-]+count)|tripled?|halved|" + _WORD_NUMBER
    + r"[\s-]+times|\d+(?:\.\d+)?\s*(?:x(?![A-Za-z])|times\b|-?fold\b))", re.IGNORECASE)
# a change over time: no lookup returns one
_TREND = re.compile(
    r"\b(?:went|gone|go(?:es|ing)?)\s+(?:up|down)\b|\bincreas(?:e|es|ed|ing)\b|\bdecreas(?:e|es|ed|ing)\b|\brose\b|"
    r"\brisen\b|\bfell(?!\s+short)\b|\bfallen\b|\bdropped\b|\bgrew\b|\bdeclined\b|\b(?:is|was|are|were)\s+(?:up|down)\b(?!\s+to\s+date\b)|"
    r"(?<!make )(?<!makes )(?<!made )\b(?:up|down)\s+(?:by\s+)?\d|\b(?:last|previous|prior)\s+year\b|\byear[\s-](?:on|over)[\s-]year\b", re.IGNORECASE)
# "the company's Scope 1": whose it is, so the reported one, unless the clause says it was recalculated
_OWNED = r"\bcompany(?:'s)?\s+(?:own\s+)?(?=scope[\s-]*[12]\b)"
# "with Scope 2 on a location basis": how a total of both scopes was added up, not what it is a total of
_ON_BASIS = re.compile(r"\bwith\s+scope[\s-]*2\s+(?:on\s+(?:a|the)\s+)?(?:location|market)[\s-]+(?:basis|based)\b",
                       re.IGNORECASE)
# Scope 1 and 2 named together
_BOTH_SCOPES = (r"\bscopes?[\s-]*1\s*(?:and|&|\+|plus|,)\s*(?:scope[\s-]*)?2\b|"
                r"\b(?:both|two|all)\s+(?:the\s+)?scopes\b")
# "… emissions in Scope 1" are Scope 1's, not everything
_WITHIN = (r"(?!\s+(?:in|from|within|under)\s+(?:the\s+)?(?:company's\s+)?(?:scope[\s-]*[12]\b(?!\s*(?:and|&|\+|,))|"
           r"stationary|mobile|fugitive|process|electricity))")
# a share said to be of everything the company emits: only a share of both scopes is that
_EVERYTHING = re.compile(
    _BOTH_SCOPES + r"|\b(?:all|total|overall|entire|whole)\s+(?:of\s+)?(?:the\s+|its\s+|our\s+|their\s+)?"
    r"(?:company(?:'s)?\s+)?(?:ghg\s+|greenhouse\s+gas\s+|carbon\s+|CO2e?\s+)?(?:emissions?|inventory|footprint)\b" + _WITHIN
    + r"|\bof\s+(?:the\s+|its\s+|our\s+|their\s+)?(?:company(?:'s)?\s+)?(?:ghg\s+|greenhouse\s+gas\s+|carbon\s+|CO2e?\s+)?"
    r"(?:emissions?|inventory|footprint)\b" + _WITHIN
    + r"|\bof\s+(?:the\s+)?(?:company(?:'s)?\s+)?(?:total|everything|overall)\b(?!\s+(?:for\s+)?scope)", re.IGNORECASE)
# "… of Scope 1, not of all emissions"
_NOT_EVERYTHING = re.compile(r"\b(?:not|rather\s+than|instead\s+of)\s+(?:of\s+)?(?:(?:all|total|the|its|overall|company(?:'s)?)\s+)*"
                             r"(?:emissions?|inventory|footprint|total)\b", re.IGNORECASE)
# what leads to a share's whole: "of the company's …", "in …"
_LEADS = re.compile(r"\b(?:of|in|within)\s+(?:(?:the|all|its|that|[\w-]+'s)\s+)*(?:(?:total|recalculated|reported)\s+)?$",
                    re.IGNORECASE)
_MONTH = (r"(?:(?-i:January|February|March|April|May|June|July|August|September|October|November|December)|"
          r"(?-i:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\b\.?)")
_SPAN = re.compile(r"\b" + _MONTH + r"(?![A-Za-z])(?:\s*(?P<join>and|to|through|-|–)\s*" + _MONTH + r"(?![A-Za-z]))?",
                   re.IGNORECASE)
_AFTER_FIGURE = re.compile(r"\d[\d,.]*(?:\s*%)?(?:\s+(?!and\b)[A-Za-z][\w']*){0,4}?\s*(?:\b(?:in|for|during)\s+(?:the\s+)?|\()$",
                           re.IGNORECASE)
_LABELS: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    kind: tuple((value, re.compile(pattern, re.IGNORECASE)) for value, pattern in found)
    for kind, found in {
        "basis": (("location", r"\blocation(?:[\s-]+based|\s+basis)\b"), ("market", r"\bmarket(?:[\s-]+based|\s+basis)\b")),
        "side": (("reported", r"(?<![\w-])reported\b|\bworkbook\b|\bcompany(?:'s)?\s+(?:own\s+)?(?:figure|total|number)\b|"
                              r"\bcompany(?:'s)?\s+(?=\d)|\b(?:statement|assertion)\b|"
                              r"\bcompany\s+(?:put|puts|states?|stated|says?|said|gives?|gave|shows?|showed|lists?|listed|has|had)\b"),
                 ("reported", _OWNED),
                 ("recalculated", r"\bre-?calculat\w+|\bre-?comput\w+|\bours\b|\bour\s+(?:figure|total|number|calculation)\b|"
                                  r"\bwe\s+(?:get|got|calculated?|computed?|work(?:ed)?\s+(?:it\s+)?out|make\s+it)\b|"
                                  r"\bsustentra(?:'s)?\s+(?:figure|total|number|is|scope[\s-]*[12])\b")),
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
_ALL_SITES = re.compile(r"\b(?:all|every|both|each)\s+(?:of\s+)?(?:the\s+|its\s+)?(?:\w+\s+)?"
                        r"(?:sites?|facilit(?:y|ies)|plants|locations)\b|\bacross\s+the\s+company\b", re.IGNORECASE)
_ENTITIES = ("scope", "category", "fuel", "gas", "refrigerant", "site", "basis")
_BREAK = re.compile(r";|,\s|:\s(?=\d)|\b(?:and|but|while|whereas|versus|vs\.?|against|than|compared)\b", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\[\"'])|\n+")
_DATE = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b|\b(?:19|20)\d\d\b(?![.,]\d)")
_NOT_FIGURE = re.compile(r"\b(?:pages?|p\.|requests?|row|line|item|step)\s*#?\s*\d+\b|#\d+|\bQ[1-4]\b", re.IGNORECASE)
_COUNTED = re.compile(r"\s+(?:(?:more|other|open|accepted|uploaded)\s+)?(?:documents?|bills?|values?|files?|records?|lines?|"
                      r"requests?|findings?|items?|sites?|facilities|months?|checks?|inputs?|sources?|rows?|meters?|"
                      r"vehicles?|invoices?|gaps?|days?)\b", re.IGNORECASE)
_GENERIC_SITE = frozenset("company facility site depot plant office warehouse yard centre center building works "
                          "north south east west the main new old".split())

# "a is above b": word -> (up, the side it speaks of, or "" for the one the sentence names before it)
_UP = (r"above|higher|greater|more\s+than|exceed(?:s|ed|ing)?|over(?=\s+(?:the\s+)?(?:report|recalc|company))|"
       r"(?<=\d\s)more|(?<=\d\st\s)more|(?<=CO2e\s)more|too\s+high")
_DOWN = (r"below|lower|smaller|less\s+than|fewer\s+than|short\s+of|fell\s+short|falls\s+short|"
         r"under(?=\s+(?:the\s+)?(?:report|recalc|company))|(?<=\d\s)less|(?<=\d\st\s)less|(?<=CO2e\s)less|too\s+low")
_OVER = r"over[\s-]?report\w*|overstat\w+"
_UNDER = r"under[\s-]?report\w*|understat\w+"
_NOT_A_LIMIT = (r"(?![\s-]+(?:the\s+|our\s+|a\s+)?(?:\d+(?:\.\d+)?\s*%\s+)?(?:\w+\s+)?"
                r"(?:tolerance|threshold|materiality|limit))")
_DIRECTION = re.compile(r"\b(?:(?P<over>" + _OVER + r")|(?P<under>" + _UNDER + r")|(?P<up>" + _UP + r")|(?P<down>" + _DOWN
                        + r"))\b" + _NOT_A_LIMIT,
                        re.IGNORECASE)
_BETWEEN = re.compile(r"\b(?:differ\w*|gap|variance|minus|less|more|fewer|larger|bigger|apart|short)\b", re.IGNORECASE)
# a worked difference between two figures that are not reported and recalculated: every comparing word is checked
_COMPARED = re.compile(r"\b(?:(?P<up>more|higher|greater|larger|bigger|above|exceed(?:s|ed|ing)?|minus)|"
                       r"(?P<down>less|fewer|lower|smaller|below|short\s+of))\b"
                       + _NOT_A_LIMIT, re.IGNORECASE)
_COMPARATOR = re.compile(r"\b(?:versus|vs\.?|against|compared\s+(?:with|to)|relative\s+to)\s", re.IGNORECASE)
_COMPARATOR_END = re.compile(r"[,;(]|\.\s|\b(?:and|but|while)\b")
_AGAINST = re.compile(r"\b(?:than|compared\s+(?:with|to)|relative\s+to|above|below|exceed(?:s|ed|ing)?|short\s+of|minus)\b",
                      re.IGNORECASE)
_SAME = re.compile(r"\b(?:agrees?|match(?:es)?|the\s+same|equals?|identical|reconciles?)\b", re.IGNORECASE)
_LIMIT = re.compile(r"\b(?:(?P<inside>within)|(?P<outside>exceed\w*|outside|above|over|beyond|breach\w*))\s+"
                    r"(?:the\s+|its\s+|a\s+)?(?:\d+(?:\.\d+)?\s*%\s+)?(?:\w+\s+)?(?P<what>tolerance|threshold|materiality|limit)\b",
                    re.IGNORECASE)
_PAIR = re.compile(r"(\d[\d,.]*)(?:\s*(?:t|%|" + _ANY_UNIT + r"))?\s+(?:against|versus|vs\.?|compared\s+with)\s+"
                   r"(\d[\d,.]*)", re.IGNORECASE)


def _has_figure(text: str) -> bool:
    return re.search(r"\d", re.sub(r"(?i)scope\s*[123]|CO2|CH4|N2O|SF6|NF3", "", text)) is not None


def _blank(pattern: re.Pattern[str], text: str) -> str:
    return pattern.sub(lambda m: " " * len(m.group(0)), text)


def site_patterns(sites: Collection[str]) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """Each listed site by its whole name, or by a word of it that no other site has."""

    out = []
    words = [w for name in sites for w in set(re.findall(r"\w+", name.casefold()))]
    for name in sites:
        called = [re.escape(name)] + [re.escape(w) for w in re.findall(r"\w+", name)
                                      if len(w) >= 3 and w.casefold() not in _GENERIC_SITE and words.count(w.casefold()) == 1]
        out.append((name.casefold(), re.compile(r"(?<!\w)(?:" + "|".join(called) + r")(?!\w)", re.IGNORECASE)))
    return tuple(out)


# the periods a sum may be given besides months and years: a pattern, and the month sets it may stand for
_QUARTERS = [frozenset(_MONTHS[n:n + 3]) for n in (0, 3, 6, 9)]
_ORDINALS = {word: n % 4 for n, word in enumerate(("1", "2", "3", "4", "first", "second", "third", "fourth",
                                                   "1st", "2nd", "3rd", "4th"))}
_PERIODS: tuple[tuple[re.Pattern[str], list[frozenset[str]]], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), spans) for pattern, spans in (
        (r"\bQ([1-4])\b|\b(?:(first|second|third|fourth|1st|2nd|3rd|4th)[\s-]+)?quarter(?:ly|'s)?(?!\w)", _QUARTERS),
        (r"\bH([12])\b|\b(?:(first|second|1st|2nd)[\s-]+)half\b", [frozenset(_MONTHS[:6]), frozenset(_MONTHS[6:])]),
        (r"\b(?:annual(?:ly)?|yearly|year[\s-]to[\s-]date|(?:full|whole|entire|this|the|reporting|calendar|fiscal|last)"
         r"[\s-]+year(?:'s)?|(?:reporting|whole|full)\s+period|(?:12|twelve)[\s-]months?)(?!\w)", [frozenset(_MONTHS)]),
        (r"\b(?:this|the|that)\s+month\b|\bmonthly\b", [frozenset({m}) for m in _MONTHS]),
        (r"\b(?:week(?:ly)?|daily|today)\b", [])))
_PERIOD_OF = re.compile(r"(?:\b(?:in|for|during|across|over|from|between|of)\s+(?:the\s+)?(?:months?\s+(?:of\s+)?)?|\(\s*)$",
                        re.IGNORECASE)
_OTHER_FIGURE = re.compile(r"(?<![\w.])(?<![Ss]cope )\d[\d,]*(?:\.\d+)?(?![\w])")


class _Sentence:
    """The labels one sentence holds, and which of them go with a figure in it."""

    def __init__(self, text: str, sites: tuple[tuple[str, re.Pattern[str]], ...]) -> None:
        self.text = text
        self.sites = len(sites)
        patterns = {**_LABELS, "site": sites}
        self.found = {kind: sorted((m.start(), value) for value, pattern in held for m in pattern.finditer(text))
                      for kind, held in patterns.items()}
        unsited = text  # a site's name is not a fuel ("Coal Creek"), nor a fuel's name a category ("Power Sector")
        for _, named in sites:
            unsited = _blank(named, unsited)
        self.found["refrigerant"] = [(m.start(), m[1].casefold()) for m in _REFRIGERANT.finditer(unsited)]
        fuels = list(ask_fuels.pattern().finditer(unsited))
        self.found["fuel"] = [(m.start(), ask_fuels.key_of(m.group(0))) for m in fuels]
        self.found["category"] = [(where, v) for where, v in self.found["category"]
                                  if not any(m.start() <= where < m.end() for m in fuels)]
        owned = {m.start() for m in re.finditer(_OWNED, text, re.IGNORECASE)}
        self.owned = owned
        self.found["side"] = [(where, side) for where, side in self.found["side"]
                              if where not in owned or not self._recalculated(where)]
        self.months: list[tuple[int, int, frozenset[str], bool]] = []  # start, end, months, whether after a figure
        for m in _SPAN.finditer(text):
            months = [_month(w) for w in re.findall(_MONTH, m.group(0), re.IGNORECASE)]
            if (m.group("join") or "and") != "and":
                first, last = _MONTHS.index(months[0]), _MONTHS.index(months[-1])
                months = [_MONTHS[(first + n) % 12] for n in range((last - first) % 12 + 1)]
            self.months.append((m.start(), m.end(), frozenset(months), bool(_AFTER_FIGURE.search(text[:m.start()]))))
        edges = {m.end() for m in _BREAK.finditer(text)}
        # "Scope 1 is 61 t: natural gas 56 t …": figures on both sides of a colon, so what follows is a breakdown
        edges |= {m.end() for m in re.finditer(r":\s", text)
                  if _has_figure(text[max((e for e in edges if e <= m.start()), default=0):m.start()])
                  and _has_figure(text[m.end():])}
        self.edges = sorted({0, *edges, len(text) + 1})
        # "(reported: 50 t)": a figure in brackets has its own words, and they are no other figure's
        self.brackets = [m.span() for m in re.finditer(r"\([^()]*\)", text) if _has_figure(m.group(0))
                         and any(m.start() <= where < m.end() for held in self.found.values() for where, _ in held)]
        self.paired: dict[int, str] = {}  # "(100 t against 96 t)": the sides in the order the sentence named them
        sides = list(dict.fromkeys(value for _, value in self.found["side"]))
        if len(sides) == 2:
            for m in _PAIR.finditer(text):
                if not any(m.start() - 2 <= where < m.end() for where, _ in self.found["side"]):
                    self.paired[m.start(1)], self.paired[m.start(2)] = sides[0], sides[1]

    def _recalculated(self, at: int) -> bool:
        """Whether the words at ``at`` share their stretch of the sentence, with no figure between, with "recalculated"."""

        for where, side in self.found["side"]:
            between = self.text[min(at, where):max(at, where)]
            if side == "recalculated" and not re.search(r"\d", re.sub(r"(?i)scope\s*[12]", "", between)):
                return True
        return False

    def month_said(self, at: int) -> frozenset[str]:
        """The months that go with the figure at ``at``: "… 500 MMBtu in February", else the nearest before it that is
        not another figure's."""

        after = next((m for m in self.months if m[0] >= at and m[3]
                      and not re.search(r"\d", re.sub(r"^[\d,.]+", "", self.text[at:m[0]]))), None)
        if after:
            return after[2]
        before = [m for m in self.months if m[1] <= at and not m[3]]
        return before[-1][2] if before else frozenset()

    def every(self, kind: str) -> set[str]:
        return {value for _, value in self.found[kind]}

    def said(self, kind: str, at: int, total: bool = False) -> set[str]:
        """The labels of ``kind`` that go with the figure at ``at``: its clause's own, else the nearest one before it,
        unless the clause speaks of something else."""

        if kind == "side" and at in self.paired:
            return {self.paired[at]}
        inside = next(((a, b) for a, b in self.brackets if a <= at < b), None)
        apart = [(a, b) for a, b in self.brackets if (a, b) != inside]
        held = [(where, value) for where, value in self.found[kind] if not any(a <= where < b for a, b in apart)]
        if not held:
            return set()
        edges = sorted({e for e in self.edges if not any(a < e < b for a, b in apart)} | set(inside or ()))
        start, end = next((a, b) for a, b in zip(edges, edges[1:], strict=False) if a <= at < b)
        here = [(where, value) for where, value in held if start <= where < end]
        if total and kind != "side":  # a sum: a word that goes with one of its parts' figures does not name the sum
            here = [(where, value) for where, value in here if where > at or not re.search(
                r"\d", re.sub(r"(?i)scope\s*[12]|CO2|CH4|N2O", "", self.text[where:at]))]
        own = {value for _, value in here}
        if len(own) > 1 and re.search(r"\d", re.sub(r"(?i)scope\s*[12]|CO2|CH4|N2O", "", self.text[here[0][0]:here[-1][0]])):
            # each has a figure of its own ("the reported 96 t is below the recalculated 100 t"): the one before
            before = [value for where, value in here if where <= at]
            return {before[-1]} if before else own
        if own:
            return own
        if kind == "basis":  # "… 28 t for this line, market-based": a label after the figure, with none of its own
            after = [value for where, value in held if where >= end]
            later = next(((a, b) for a, b in zip(edges, edges[1:], strict=False) if a == end), None)
            if after and later and not re.search(r"\d", re.sub(r"(?i)scope\s*[12]", "", self.text[later[0]:later[1]])) \
                    and not any(where < start for where, _ in held):
                return {value for where, value in held if later[0] <= where < later[1]}
        if kind != "side" and any(start <= where < end for k in _ENTITIES for where, _ in self.found[k]):
            return set()
        before = [] if total and kind != "side" else [value for where, value in held if where < start]
        return {before[-1]} if before else set()

    def _share_fits(self, fact: Fact, at: int) -> bool:
        """The sentence names the share's own whole, unless that is both scopes. Words right after "of" name the
        whole; the others name the part, or the whole that holds it."""

        of = re.compile(r"[\d,.]+\s*%?(?:\s+share)?\s+of\s+").match(self.text, at)
        end = of and re.compile(r"\s+(?:is|are|comes?|came|was|were|from)\b|[.;(]|,\s|$").search(self.text, of.end())

        def after_of(where: int) -> bool:
            return of is not None and end is not None and of.end() <= where < end.start()

        def as_whole(where: int) -> bool:
            return after_of(where) or _LEADS.search(self.text[:where]) is not None

        both = fact.get("whole:scope") == {"1", "2"}
        if both:
            named = {word for where, word in self.found["scope"] if as_whole(where)}
            if len(named) == 1 and not re.search(_BOTH_SCOPES, self.text, re.IGNORECASE):
                return False  # one scope named as the whole of a share of both
        elif _EVERYTHING.search(_blank(_NOT_EVERYTHING, self.text)) \
                or re.search(r"\b(?:in\s+total|overall|altogether)\b", self.text, re.IGNORECASE):
            return False
        if not self._names_whole(fact, at, as_whole, after_of, both) or not self._subject_is_the_part(fact, at):
            return False
        for kind in ("side", *_ENTITIES):
            part, whole = fact.get(kind), fact.get("whole:" + kind)
            for where, word in self.found[kind]:
                if kind == "side" and where in self.owned:
                    continue  # "the company's Scope 1": whose it is, in a share
                inside = after_of(where) if of is not None and end is not None else (
                    # "as a share of natural gas": what an earlier "of" leads to is the whole
                    re.search(r"\bof\s+(?:the\s+)?$", self.text[:where], re.IGNORECASE) is not None)
                if not _named(kind, {word}, whole if inside else part | whole):
                    return False
        return True

    def _names_whole(self, fact: Fact, at: int, as_whole: Callable[[int], bool], after_of: Callable[[int], bool],
                     both: bool) -> bool:
        """Whether the whole is named: "the line" when it is one; else its fuel, gas or site, every one it carries being
        mentioned and its site among the words after "of"; else every category it is of; else its scope. "Scope 1 is
        92% natural gas" names it too."""

        if both:
            return True
        part_first = re.compile(r"[\d,.]+\s*%\s+(?!of\b)(?:from\s+)?").match(self.text, at)
        subject = part_first is not None and any(
            where == part_first.end() for kind in _ENTITIES for where, _ in self.found[kind])

        def named(kind: str) -> list[str]:
            whole = fact.get("whole:" + kind)
            return [word for where, word in self.found[kind]
                    if (as_whole(where) or subject and where < at) and _named(kind, {word}, whole)]

        narrow = [kind for kind in ("gas", "fuel", "site") if fact.get("whole:" + kind)]
        if narrow:
            if re.search(r"\b(?:of|in)\s+(?:(?:the|that|its|this)\s+)?line\b", self.text, re.IGNORECASE):
                return True
            if not all(any(_named(kind, {word}, {value}) for _, word in self.found[kind])
                       for kind in narrow for value in fact.get("whole:" + kind)):
                return False
            site = fact.get("whole:site")
            if not site:
                return any(named(kind) for kind in narrow)
            if any(word in site and (after_of(where) or re.match(r"\s*(?:of|within)\s", self.text, re.IGNORECASE)
                                     and as_whole(where)) for where, word in self.found["site"]):
                return True
            subjects = {word for where, word in self.found["site"] if where < at}  # "… of its natural gas"
            return bool(subjects) and subjects <= site and bool(
                re.search(r"\b(?:of|in)\s+(?:all\s+)?its\b", self.text[at:], re.IGNORECASE))
        kind = "category" if fact.get("whole:category") else "scope"
        if not fact.get("whole:" + kind):  # a figure that says nothing of itself is named by its label, after "of"
            return any(re.search(r"\bof\s+(?:the\s+)?" + re.escape(label) + r"(?!\w)", self.text, re.IGNORECASE) is not None
                       for label in fact.get("whole:label"))
        return fact.get("whole:" + kind) <= set(named(kind))

    def _subject_is_the_part(self, fact: Fact, at: int) -> bool:
        """"Tacoma's bill is …": a site or fuel the sentence opens with, before its verb, is the part's."""

        verb = re.search(r"\b(?:is|was|are|were|makes?\s+up|made\s+up|accounts?\s+for|comes?\s+to|used)\b", self.text[:at])
        if verb is None or re.match(r"\s*(?:of|in|within|across|for|from)\b", self.text, re.IGNORECASE):
            return True
        start = max(self.text.rfind(c, 0, verb.start()) for c in ":;,") + 1
        return all(_named(kind, {word}, fact.get(kind)) for kind in ("site", "fuel") if fact.get(kind)
                   for where, word in self.found[kind] if start <= where < verb.start())

    def _period_fits(self, fact: Fact, at: int) -> bool:
        """A sum of bills: a period named for it is the one their dates cover; none named is not checked. The words
        looked at are those between the figures on either side."""

        others = [m for m in _OTHER_FIGURE.finditer(_blank(_NOT_FIGURE, _blank(_DATE, self.text))) if m.start() != at]
        lo = max((m.end() for m in others if m.start() < at), default=0)
        hi = min((m.start() for m in others if m.start() > at), default=len(self.text))
        stretch, last = self.text[lo:hi], -1
        named: set[str] = set()
        for start, end, found, after_figure in self.months:
            if start < lo or end > hi:
                continue
            joined = last >= 0 and re.fullmatch(r"[\s,&]*(?:and\s+)?", self.text[last:start])
            if joined or (not after_figure if start < at else _PERIOD_OF.search(self.text[at:start])):
                named |= found
                last = end
        dates = {d for text in _DATE.findall(stretch) if (d := _year_month(text))}
        if len(dates) > 1:
            first, final = min(dates)[1], max(dates)[1]
            named |= {_MONTHS[(first - 1 + n) % 12] for n in range((final - first) % 12 + 1)}
        months, years = fact.get("month"), set(re.findall(r"(?<![\d/-])(?:19|20)\d\d(?![\d/-]|[.,]\d)", stretch))
        coarse = [(match, spans) for pattern, spans in _PERIODS for match in pattern.finditer(stretch)]
        if named and named != months or years and years != fact.get("year"):
            return False
        if years and not named and not coarse and len(months) != 12:  # "in 2025" alone is the whole year
            return False
        for match, spans in coarse:
            which = next((g for g in match.groups() if g), "")
            if frozenset(months) not in ([spans[_ORDINALS[which.lower()]]] if which and spans else spans):
                return False
        return True

    def _better_line(self, fact: Fact, at: int, lines: Collection[tuple[str, str, str]]) -> bool:
        """Whether another fuel's line fits a fuel word of this figure as well as or better than its source does. Only
        lines at a site and in a category the sentence could mean are compared."""

        held, sites, categories = fact.get("fuel"), self.every("site"), self.every("category")
        for word in self.said("fuel", at, total=bool(fact.get("sum"))) if held else ():
            best = max(ask_fuels.fit(word, fuel) for fuel in held)
            for fuel, site, category in lines:
                if (fuel not in held and ask_fuels.fit(word, fuel) >= best and not (sites and site and site not in sites)
                        and not (categories and category not in categories)):
                    return True
        return False

    def fits(self, fact: Fact, at: int, lines: Collection[tuple[str, str, str]] = ()) -> bool:
        if fact.get("setting") and (re.match(r"[\d.]+\s*%\s+(?:\w+\s+)?tolerance", self.text[at:], re.IGNORECASE)
                                    or re.search(r"tolerance\s+(?:of|is|at)\s+$", self.text[:at], re.IGNORECASE)):
            return True  # the tolerance itself, called that
        if not fact.get("difference") and self._better_line(fact, at, lines):
            return False
        months = fact.get("month")
        if months and not self.month_said(at) <= months:
            return False
        if fact.get("bills") and fact.get("sum") and not fact.get("share") and not self._period_fits(fact, at):
            return False
        flows, flow = self.said("flow", at), fact.get("flow")
        if flows and (not flows <= flow if flow else "recovered" in flows):
            return False
        coverage = fact.unit == "%" and not fact.get("share")  # "each site" has its own check, each 34.4% covered
        if not coverage and len(fact.get("site")) == 1 and self.sites > 1 and _ALL_SITES.search(self.text):
            return False  # one site's figure is not every site's
        if fact.get("share"):
            return self._share_fits(fact, at)
        for kind in ("side", *_ENTITIES):
            words, held = self.said(kind, at, total=bool(fact.get("sum"))), fact.get(kind)
            if kind == "scope" and held == {"1", "2"} and fact.get("sum") and _ON_BASIS.search(self.text):
                continue
            if fact.get("difference") and len(held) > 1 and kind != "side":
                if _named(kind, words, held):  # a difference is between its two figures: either may be named
                    continue
                return False
            if not words and not (kind != "side" and len(held) > 1 and self.every(kind)):
                continue
            if not held:
                if kind == "side":
                    continue
                return False
            if len(held) > 1:
                if not (_named(kind, held, self.every(kind)) and _named(kind, words, held)):
                    return False
            elif not (words and _named(kind, words, held)):
                return False
        return True


def _named(kind: str, words: Collection[str], held: Collection[str]) -> bool:
    """Whether each word is among what is held. A fuel word is, when it can mean one of the held fuels."""

    if kind != "fuel":
        return set(words) <= set(held)
    return all(any(ask_fuels.fit(word, other) for other in held) for word in words)


def _month(word: str) -> str:
    return next(m for m in _MONTHS if m.startswith(word[:3].lower()))


def _in_refs(fact: Fact, refs: Collection[str]) -> bool:
    return not fact.ref or any(fact.ref == r or fact.ref.startswith(f"{r}#") for r in refs)


class _Index:
    """The facts by the text of the number that would state them, so a long answer is checked quickly."""

    def __init__(self, facts: Collection[Fact], grounded: Callable[..., bool]) -> None:
        self.facts = [f for f in dict.fromkeys(facts) if f.unit != "status"]
        self.grounded = grounded
        self.by_token: dict[str, list[Fact]] = {}

    def same(self, token: str) -> list[Fact]:
        held = self.by_token.get(token)
        if held is None:
            held = self.by_token[token] = [f for f in self.facts if self._same(token, f)]
        return held

    def _same(self, token: str, fact: Fact) -> bool:
        value = abs(fact.value)
        if _decimal(token) == 0 and (value or fact.raw):  # what is not nothing is never stated as 0
            return False
        if fact.raw is None:
            return self.grounded(token, {value})
        places = len(format(value, "f").partition(".")[2])
        return self.grounded(token, {abs(fact.raw)}, {(value, places)})


def _pairs(facts: Collection[Fact]) -> dict[str, tuple[Decimal, Decimal]]:
    """ref -> (reported, recalculated), for the sources that hold both."""

    held: dict[str, dict[str, Decimal]] = {}
    for f in facts:
        side = f.get("side")
        if f.ref and f.unit and len(side) == 1:
            held.setdefault(f.ref, {})[next(iter(side))] = f.raw if f.raw is not None else f.value
    return {ref: (s["reported"], s["recalculated"]) for ref, s in held.items() if len(s) == 2}


@dataclass(frozen=True)
class Difference:
    """A difference ``calculate`` worked out: what its two figures are about, and their values, first minus second."""

    first: Tags
    second: Tags
    values: tuple[Decimal, Decimal]

    @property
    def sided(self) -> tuple[Decimal, Decimal] | None:
        """(reported, recalculated), when the two figures are one of each."""

        sides = {value: number for tags, number in ((self.first, self.values[0]), (self.second, self.values[1]))
                 for kind, value in tags if kind == "side"}
        return (sides["reported"], sides["recalculated"]) if len(sides) == 2 else None


def _orientation(sentence: _Sentence, match: re.Match[str], worked: Difference) -> int | None:
    """+1 when the words before the direction name the first figure of the difference, -1 the second; None if unclear."""

    found = [(where, kind, value) for kind in _ENTITIES for where, value in sentence.found[kind]]
    found += [(start, "month", month) for start, _, months, _ in sentence.months for month in months]
    # what follows "than" and its like is compared against; without one, everything named is the subject
    split = _AGAINST.search(sentence.text)
    start, end = (split.end(), len(sentence.text)) if split else (0, 0)
    if split and (stop := re.compile(r"[,;]").search(sentence.text, start)):
        end = stop.start()
    subject = {(kind, value) for where, kind, value in found if not start <= where < end}
    other = {(kind, value) for where, kind, value in found if start <= where < end}
    if not subject and not other:
        return None

    def agrees(words: set[tuple[str, str]], tags: Tags) -> bool:
        return all(_named(kind, {value}, {v for k, v in tags if k == kind}) for kind, value in words)

    forward = agrees(subject, worked.first) and agrees(other, worked.second)
    backward = agrees(subject, worked.second) and agrees(other, worked.first)
    return 1 if forward and not backward else -1 if backward and not forward else None


def _direction(sentence: _Sentence, refs: Collection[str], pairs: Mapping[str, tuple[Decimal, Decimal]],
               worked: Mapping[str, Difference]) -> str | None:
    """Above, below or the same, against the cited source."""

    text, sides = sentence.text, sentence.found["side"]
    held = [p for r, p in pairs.items() if r in refs] or [
        d.sided for r, d in worked.items() if r in refs and d.sided is not None]
    unsided = not sides and any(r in refs and d.sided is None for r, d in worked.items())
    for match in (_COMPARED if unsided else _DIRECTION).finditer(text):
        word = " ".join(match.group(0).lower().split())
        negated = re.search(r"\bnot\b|n't\b", text[:match.start()][-20:], re.IGNORECASE)
        cannot = f"'{word}' cannot be checked here; give each figure instead"
        up = bool(match.group("up") or match.groupdict().get("over"))
        if negated:
            return cannot
        if match.groupdict().get("over") or match.groupdict().get("under"):
            subject = "reported"
            if any(v == "recalculated" for where, v in sides if where < match.start()) \
                    and not re.search(r"report|company", text, re.IGNORECASE):
                return cannot
        elif not sides:
            if re.match(r"\s*(?:than\s+)?\d", text[match.end():]) and (word.endswith("than") or unsided):
                continue  # "more than 5 …": a bound on a figure
            found = [(d, o) for r, d in worked.items() if r in refs and (o := _orientation(sentence, match, d))]
            if len(found) != 1:
                return f"'{word}' compares two things that cannot be checked; give each figure instead"
            difference, way = found[0]
            sign = ((difference.values[0] > difference.values[1]) - (difference.values[0] < difference.values[1])) * way
            if sign != (1 if up else -1):
                return f"'{word}' is the wrong way round"
            continue
        else:
            before = [v for where, v in sides if where < match.start()]
            after = [v for where, v in sides if where >= match.end()]
            other = {"reported": "recalculated", "recalculated": "reported"}
            subject = before[-1] if before else other[after[0]]
            if before and after and before[-1] == after[0]:
                return cannot
            # "A versus B, 6 t lower": with no side in its own clause, the word is about what was compared, not B
            start = max(e for e in sentence.edges if e <= match.start())
            against = _COMPARATOR.search(text)
            if against and not any(start <= where < match.start() for where, _ in sides):
                stretch = _COMPARATOR_END.search(text, against.end())
                named = [v for where, v in sides if against.end() <= where < (stretch.start() if stretch else len(text))]
                subject = other[named[0]] if named else subject
        signs = {(recalculated > reported) - (recalculated < reported) for reported, recalculated in held}
        if len(signs) != 1:
            return f"'{word}' cannot be checked against the cited source; cite the comparison it comes from"
        if signs.pop() * (1 if subject == "recalculated" else -1) != (1 if up else -1):
            return f"'{word}' is the wrong way round: check which of reported and recalculated is larger"
    if (same := _SAME.search(text)) and len(sentence.every("side")) == 2:
        if re.search(r"\bnot\b|n't\b", text[:same.start()][-20:], re.IGNORECASE) or not held \
                or any(abs(a - b) >= Decimal("0.5") for a, b in held):
            return f"'{same.group(0)}' is not what the cited comparison shows"
    return None


def _limit(sentence: str, refs: Collection[str], facts: Collection[Fact]) -> str | None:
    """"Within" or "exceeds" tolerance, against the cited comparisons' own status."""

    for match in _LIMIT.finditer(sentence):
        if match.group("what").lower() != "tolerance" or re.search(
                r"\bnot\b|n't\b", sentence[:match.start()][-20:], re.IGNORECASE):
            return f"'{match.group(0)}' cannot be checked; give the figures instead"
        neither = re.search(r"\b(?:neither|none\s+of|no\s+scope)\b", sentence[:match.start()], re.IGNORECASE)
        inside = bool(match.group("inside")) != bool(neither)  # "neither is within": each one exceeds
        wanted = "within_tolerance" if inside else "exceeds_tolerance"
        held = [f for f in facts if f.unit == "status" and f.ref in refs]
        statuses = {value for f in held for value in f.get("status")}
        if statuses != {wanted} or (neither and len({f.ref for f in held}) < 2):
            return f"'{match.group(0)}' is not the status of every comparison cited for it"
    return None


def _total_of_cited(same: Collection[Fact], refs: Collection[str]) -> list[Fact]:
    """A scope total that was looked up but not cited, where every ref cited is a line of that scope: its breakdown.
    The words around it are still checked."""

    return [f for f in same if f.ref.startswith(("calc:scope1", "calc:scope2")) and "_" not in f.ref.replace(
        "scope2_location", "").replace("scope2_market", "") and refs and all(
        r.startswith(f"line:s{next(iter(f.get('scope')), '')}:") for r in refs)]


def problems(answer: str, cited: Collection[str], facts: Collection[Fact], *, marker: re.Pattern[str],
             number: re.Pattern[str], exempt: re.Pattern[str], grounded: Callable[..., bool], sources: bool = True,
             worked: Mapping[str, Difference] | None = None, sites: Collection[str] = (),
             file_name: re.Pattern[str] | None = None,
             lines: Collection[tuple[str, str, str]] = ()) -> list[str]:
    """Why the answer's figures do not fit what it cites. ``sources`` is False for a draft, which cites nothing."""

    out: list[str] = []
    text = re.sub(r"([.!?])((?:\s*" + marker.pattern + r")+)", r"\2\1", answer)  # a ref after the full stop
    bare = _blank(marker, text)
    if file_name is not None:
        bare = _blank(file_name, bare)
    if _SCALE.search(_blank(_DATE, bare)) or _SPELLED.search(bare):
        out.append("Write every quantity in digits exactly as a lookup returned it: no words for numbers, no "
                   "thousand or million, no k or M, no 'half' or 'twice'.")
    if sources and (trend := _TREND.search(bare)):
        out.append(f"'{trend.group(0)}' says something changed over time, which no lookup gives. Leave it out.")
    index = _Index(facts, grounded)
    lines = lines or {(fuel, site, category) for f in facts if len(f.get("fuel")) == 1
                      for fuel in f.get("fuel") for site in f.get("site") or {""}
                      for category in f.get("category") or {""}}
    pairs = _pairs(index.facts)
    patterns = site_patterns(sites)
    for part in _SENTENCE.split(text):
        refs = set(marker.findall(part)) or set(cited)
        plain = _blank(marker, part)
        if file_name is not None:
            plain = _blank(file_name, plain)
        sentence = _Sentence(plain, patterns)
        masked = _blank(_NOT_FIGURE, _blank(_DATE, _blank(exempt, _blank(ask_fuels.pattern(), plain))))
        if sources and _has_figure(plain):
            for ref, held in (worked or {}).items():
                bases = {v for tags in (held.first, held.second) for k, v in tags if k == "basis"}
                if ref in refs and len(bases) > 1 and len(sentence.every("basis")) < 2:
                    out.append("This difference is between location-based and market-based: name both.")
        if sources:
            out += [f"{why}." for why in (_direction(sentence, refs, pairs, worked or {}), _limit(plain, refs, facts))
                    if why]
        for found in number.finditer(masked):
            token = found.group(0).rstrip(",.")
            unit = unit_after(plain, found.start() + len(token))
            same = index.same(token)
            if unit:
                same = [f for f in same if f.unit == unit]
                if not same:
                    out.append(f"No lookup returned {token} in that unit; state the unit the lookup gave.")
                    continue
            elif not same and sources and _decimal(token) == 0 and not _COUNTED.match(plain, found.end()):
                out.append(f"No lookup returned {token} for that; give the figure the lookup gave.")
                continue
            elif not any(f.unit for f in same) or _COUNTED.match(plain, found.end()):
                continue  # a count, or a number that is no measured figure
            if re.search(r"(?:\bminus|\bnegative|(?<![\w])-)\s*$", plain[:found.start()], re.IGNORECASE) \
                    and all(f.value >= 0 for f in same):
                out.append(f"{token} is not a negative figure.")
            if not sources:
                continue
            here = [f for f in same if _in_refs(f, refs)] or _total_of_cited(same, refs)
            if not here:
                out.append(f"{token} does not come from the source cited for it; cite the ref that gave it.")
                continue
            if re.search(r"\b(?:difference|gap|variance)\s+(?:is|of|was)\s*(?:about\s+)?$", plain[:found.start()],
                         re.IGNORECASE):
                here = [f for f in here if f.get("difference")]
            if not (_DIRECTION.search(plain) or _BETWEEN.search(plain)
                    or _LIMIT.search(plain) and re.search(r"\bby\s+$", plain[:found.start()])):
                here = [f for f in here if not f.get("difference")]
            fitting = [f for f in here if sentence.fits(f, found.start(), lines)]
            if not fitting:
                out.append(f"{token} is not what the words around it name (site, gas, category, scope, basis, reported "
                           "or recalculated). Name it as its source does, one figure to a clause.")
            elif all(f.get("side") == {"reported"} for f in fitting) and "reported" not in sentence.said(
                    "side", found.start()):
                out.append(f"{token} is the company's reported figure; say reported.")
    return list(dict.fromkeys(out))
