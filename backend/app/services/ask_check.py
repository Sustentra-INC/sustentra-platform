"""One statement of an answer, compared with the records it names. No I/O.

The model answers in short statements, each with the ids of the records it used. Here the parts of a statement that are
fields of a record are compared with those records' fields: each number (with its unit), date, month, file name, facility
and count, and what a figure is of (reported or recalculated, its basis, scope, fuel, facility and month). Nothing here
tries to understand the sentence: what is left is prose, and the second reading judges it.

``ask_rules`` puts this together with the rules about states, counts, months, comparisons and causes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from backend.app.services import ask_claims, ask_fuels
from backend.app.services.ask_claims import Fact
from backend.app.services.ask_records import Listed, Records, record_row


class Problem(str):
    """Why a statement may not be shown, as the model is told it; ``rule`` is its fixed short name, for the audit."""

    rule: str

    def __new__(cls, rule: str, why: str) -> Problem:
        out = super().__new__(cls, why)
        out.rule = rule
        return out


@dataclass
class Sources:
    """All a statement can be compared with: what this question's lookups returned, and the engagement's own records."""

    records: Records
    facts: Sequence[Fact] = ()
    rows: Mapping[str, Sequence[Mapping[str, Any]]] = field(default_factory=dict)  # by ref, as the lookups gave them
    lists: Mapping[str, Listed] = field(default_factory=dict)


def base(ref: str) -> str:
    return ref.split("#", 1)[0]


# --- what the cited records hold --------------------------------------------------------------------------------

@dataclass
class Held:
    """The cited records, read once: their figures, text, dates and months."""

    refs: list[str]
    facts: list[Fact]
    text: str  # everything they say, casefolded
    days: set[tuple[int, int, int]]
    months: set[tuple[int, int]]


_ISO_DAY = re.compile(r"(?<!\d)((?:19|20)\d\d)-(\d\d)-(\d\d)(?!\d)")
_US_DAY = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d\d)(?![\d/])")
_MONTH = (r"(January|February|March|April|June|July|August|September|October|November|December"
          r"|(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\b\.?|May(?!\s+(?:I|we|you|it|be|the)\b))")
_YEAR = r"((?:19|20)\d\d)(?!\d)"
_WRITTEN = re.compile(rf"(?<!\w)(?:(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?)?{_MONTH}(?!\w)"
                      rf"(?:\s+(\d{{1,2}})(?:st|nd|rd|th)?(?![\d,.]*\d|\s*(?!(?:to|through|until|and|is|was)\b)[%A-Za-z]))?(?:,?\s+{_YEAR})?")
_ISO_MONTH = re.compile(r"(?<![\d-])((?:19|20)\d\d)-(\d\d)(?![\d-])")
_NUMBERS = {m: n for n, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}


def dates_in(text: str) -> Iterator[tuple[int, int, int, tuple[int, int]]]:
    """(year or 0, month, day or 0, where) of every date or month written in ``text``."""

    for m in _ISO_DAY.finditer(text):
        yield int(m[1]), int(m[2]), int(m[3]), m.span()
    for m in _US_DAY.finditer(text):
        yield int(m[3]) % 100 + 2000, int(m[1]), int(m[2]), m.span()
    for m in _ISO_MONTH.finditer(text):
        yield int(m[1]), int(m[2]), 0, m.span()
    for m in _WRITTEN.finditer(text):
        yield int(m[4] or 0), _NUMBERS[m[2][:3].lower()], int(m[1] or m[3] or 0), m.span()


_HOLDS = re.compile(r"\b(?:has|have|holds?|held|only|except|without)\b(?!\s+no\b)", re.IGNORECASE)


def held(refs: Collection[str], sources: Sources, said: str = "") -> Held:
    wanted = list(dict.fromkeys(refs))
    for ref in refs:  # a list stands for its members too
        if ref in sources.lists:
            wanted += [m for m in sources.lists[ref].members[:200] if m not in wanted]
    bases = {base(r) for r in wanted}
    named = {base(r) for r in refs}  # how many values or pages a member has is no count of the list's
    facts = [f for f in sources.facts if base(f.ref) in bases and (base(f.ref) in named or not f.get("count"))]
    parts: list[Any] = [row for ref, rows in sources.rows.items() if base(ref) in bases for row in rows]
    for ref in bases:
        if row := record_row(sources.records, ref):
            parts.append(row)
            doc = sources.records.documents.get(ref)
            own = ask_claims.facts_of({"ref": ref, **row})
            facts += [Fact(f.value, f.unit, f.ref, f.tags | (doc.tags if doc else frozenset()), f.raw) for f in own
                      if ref in named or not f.get("count")]
    text = json.dumps(parts, ensure_ascii=False, default=str).casefold()
    days, months = set(), set()
    for year, month, day, _ in dates_in(json.dumps(parts, ensure_ascii=False, default=str)):
        months.add((year, month))
        if day:
            days.add((year, month, day))
    for gap in sources.records.gaps:
        if gap.ref in bases:  # the months it misses, and those of the bills it did find
            found = [f"doc:{d}" for row in sources.rows.get(gap.ref, ()) for d in row.get("documents") or ()]
            bills = set() if not _HOLDS.search(said) else {m for d in found if d in sources.records.documents for m in sources.records.documents[d].months}
            months |= {(int(m[:4]), int(m[5:])) for m in gap.months | bills}
    for start, end in _periods(parts):  # a bill of June to August is a July bill too
        months |= {(y, m) for y in range(start[0], end[0] + 1) for m in range(1, 13) if start <= (y, m) <= end}
    return Held(wanted, facts, text, days, months)


def _periods(node: Any) -> Iterator[tuple[tuple[int, int], tuple[int, int]]]:
    if isinstance(node, dict):
        ends = [ask_claims.year_month(str(node.get(f"service_period_{e}") or "")) for e in ("start", "end")]
        if ends[0] and ends[1] and ends[0] <= ends[1]:
            yield ends[0], ends[1]
        for v in node.values():
            yield from _periods(v)
    elif isinstance(node, list):
        for v in node:
            yield from _periods(v)


# --- the numbers a statement states -----------------------------------------------------------------------------

_THINGS = (r"(?:documents?|bills?|invoices?|files?|records?|values?|requests?|months?|facilit(?:y|ies)|sites?|statements?|"
           r"exclusions?|items?|lines?|issues?|checks?|gaps?|duplicates?|repl(?:y|ies)|contacts?)")
_WORDS = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
# a figure: digits that no letter or dot stands before (Q3 and CO2 are names), or a long run of digits after one
_FIGURE = re.compile(r"(?<![\w.])[-−]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?|(?<=[^\W\d])\d[\d,]*\.\d+|(?<=[^\W\d])\d{3,}[\d,]*|(?<=[^\W\d]\.)\d{3,}[\d,]*"
                     r"|\b(?:" + "|".join(_WORDS) + r")\b", re.IGNORECASE)
_SCALE = re.compile(r"\s?(thousand|million|billion|k|m|bn)\b(?!\s*(?:btu|3)\b)", re.IGNORECASE)
_SCALES = {"thousand": 3, "k": 3, "million": 6, "m": 6, "billion": 9, "bn": 9}
_ABOUT = re.compile(r"(?:\b(?:about|around|approximately|approx\.?|roughly|nearly|almost|just (?:over|under)|circa|some)|~|≈)\s*$", re.IGNORECASE)
_COUNTED = re.compile(r"(?:\s+(?!and\b|or\b|of\b|in\b|for\b|is\b|are\b)[\w/'’-]+){0,3}?\s+" + _THINGS + r"\b", re.IGNORECASE)
_NAMES = re.compile(r"\bscopes?\s*[123](?:\s*(?:,|and|&|\+|or)\s*(?:scope\s*)?[123](?![\d.,%]))*|\bISO\s*\d{4,5}(?:-\d)?\b|\bSB\s*\d{3}\b"
                    r"|\bAR[4-6]\b|\bGWP[-\s]?(?:100|20)?(?![\d.,]*\d)|\b(?:HFC|HCFC|CFC|R)-?\d{2,3}[a-z]{0,2}\b|\bCO2e?\b", re.IGNORECASE)
_BULLET = re.compile(r"(?m)^\s*(?:\d{1,2}[.)]|[-*•–])\s+")


@dataclass(frozen=True)
class Number:
    value: Decimal
    places: int
    scale: int  # the power of ten of "thousand" or "million" after it
    unit: str
    about: bool
    counts: bool  # "3 documents": a count, not an amount
    at: int
    written: str


def _blank(text: str, spans: Collection[tuple[int, int]]) -> str:
    for a, b in spans:
        text = text[:a] + " " * (b - a) + text[b:]
    return text


def numbers_in(text: str) -> list[Number]:
    out = []
    for m in _FIGURE.finditer(text):
        token = m[0].replace("−", "-")
        word = _WORDS.get(token.lower())
        digits = token.replace(",", "").lstrip("-")
        scaled = _SCALE.match(text, m.end())
        end = scaled.end() if scaled else m.end()
        counts = _COUNTED.match(text, end) is not None
        if word is not None and not counts:
            continue  # "two" of nothing that is counted
        try:
            value = Decimal(word if word is not None else digits)
        except InvalidOperation:
            continue
        out.append(Number(value, len(digits.partition(".")[2]) if word is None else 0, _SCALES[scaled[1].lower()] if scaled else 0,
                          ask_claims.unit_after(text, end), bool(_ABOUT.search(text[:m.start()])), counts, m.start(), m[0]))
    return out


def _same(n: Number, fact: Fact) -> bool:
    """The record's very figure, or one rounding (half up) of it at the decimals written. Zeros at the end are a rounding
    only of a number said to be "about" so much, and within one percent of it."""

    if abs(n.value.adjusted()) > 30:
        return False
    exact = fact.raw if fact.raw is not None else fact.value
    exact, stated = abs(exact), n.value.scaleb(n.scale)
    if stated == exact or (stated == abs(fact.value) and n.places <= max(-_exponent(fact.value), 0)):
        return True
    if not stated or not exact or abs(exact.adjusted()) > 30:  # nothing is rounded to 0
        return False
    if fact.raw is not None and -_exponent(fact.value) <= n.places and not n.scale:
        return False  # shown rounded already: never with more decimals than that
    quantum = Decimal(1).scaleb(n.scale - n.places)
    try:
        if exact.quantize(quantum, ROUND_HALF_UP) == stated:
            return not n.scale or abs(stated - exact) * 100 <= exact
        zeros = len(str(int(stated))) - len(str(int(stated)).rstrip("0")) if stated == int(stated) else 0
        return (n.about and zeros > 0 and abs(stated - exact) * 100 <= exact
                and any(exact.quantize(Decimal(1).scaleb(z), ROUND_HALF_UP) == stated for z in range(1, zeros + 1)))
    except InvalidOperation:
        return False


def _exponent(value: Decimal) -> int:
    exponent = value.as_tuple().exponent
    return exponent if isinstance(exponent, int) else 0


def _fits(n: Number, fact: Fact) -> bool:
    if n.counts and not n.unit:
        return bool(fact.get("count")) and n.value == fact.value
    return (not n.unit or n.unit == fact.unit) and _same(n, fact)


# --- what a figure is of ----------------------------------------------------------------------------------------

_SIDES = (("reported", re.compile(r"(?<!not )\b(?:company|client|statement)\s+(?:reports?|says|gives|puts|shows)\b|(?<!not )\b(?:reported|stated|declared|disclosed|claimed)\b|\bcompany(?:['’]s)?\s+(?:own\s+)?(?:figure|total|number)\b"
                                  r"|\bcompany['’]s\s+(?=\d)", re.IGNORECASE)),
          ("recalculated", re.compile(r"\bre-?calculat\w*|\bcalculated\b|\bre-?comput\w*|\bcomputed\b|\bour\s+(?:own\s+)?(?:figure|total|number)\b"
                                      r"|\bwe\s+(?:get|got)\b", re.IGNORECASE)))
_BASES = (("location", re.compile(r"\blocation[-\s]bas(?:ed|is)\b", re.IGNORECASE)), ("market", re.compile(r"\bmarket[-\s]bas(?:ed|is)\b", re.IGNORECASE)))
_SCOPES = re.compile(r"\bscopes?\s*([123])(?:\s*(?:,|and|&|\+|or)\s*(?:scope\s*)?([123])(?![\d.,%]))*", re.IGNORECASE)
_BOTH = re.compile(r"\b(?:both|all|across)\s+(?:the\s+)?(?:two\s+)?scopes\b|\b(?:whole|entire|total|overall|full|combined)\s+(?:carbon\s+|emissions?\s+)?"
                   r"(?:footprint|inventory|emissions)\b", re.IGNORECASE)
_KINDS = ("site", "month", "scope", "fuel", "gas", "refrigerant")
_ENERGY = re.compile(r"\b(electricity|steam|heating|cooling)\b(?!\s+(?:oil|fuel))", re.IGNORECASE)
_GASES = (("co2", r"CO2(?!e)|carbon dioxide"), ("ch4", r"CH4|methane"), ("n2o", r"N2O|nitrous oxide"), ("sf6", r"SF6"))
_MONTH_NAMES = ("january february march april may june july august september october november december").split()
_WHOLE = re.compile(r"\b(?:year|annual\w*|period|total|overall|altogether|whole|full|all)\b", re.IGNORECASE)


def _in_order(found: Collection[tuple[int, str]]) -> list[str]:
    out: list[str] = []
    for _, value in sorted(found):
        if not out or out[-1] != value:
            out.append(value)
    return out


def _labels(text: str, sites: Collection[str]) -> dict[str, list[str]]:
    """What the statement names of each kind, in order."""

    scopes = [(m.start() + i, digit) for m in _SCOPES.finditer(text) for i, digit in enumerate(re.findall(r"[123]", m[0]))]
    fuels = [(m.start(), ask_fuels.key_of(m[0])) for m in ask_fuels.pattern().finditer(text)]
    if not scopes and not fuels and (both := _BOTH.search(text)):
        scopes = [(both.start(), "both")]
    return {"site": _in_order([(m.start(), name) for name, pattern in ask_claims.site_patterns(sites) for m in pattern.finditer(text)]),
            "month": _in_order([(at[0], _MONTH_NAMES[month - 1]) for _, month, _, at in dates_in(text)]),
            "side": _in_order([(m.start(), side) for side, pattern in _SIDES for m in pattern.finditer(text)]),
            "basis": _in_order([(m.start(), name) for name, pattern in _BASES for m in pattern.finditer(text)]),
            "gas": _in_order([(m.start(), gas) for gas, words in _GASES for m in re.finditer(rf"\b(?:{words})\b", text, re.IGNORECASE)]),
            "refrigerant": _in_order([(m.start(), m[1].casefold()) for m in ask_claims.REFRIGERANT.finditer(text)]),
            "scope": _in_order(scopes), "fuel": _in_order([*fuels, *((m.start(), m[1].lower()) for m in _ENERGY.finditer(text))])}


def _values(fact: Fact, kind: str) -> set[str]:
    if kind == "fuel":
        return fact.get("fuel") | (fact.get("category") & {"electricity", "steam", "heating", "cooling"})
    return fact.get(kind) - {"unknown", "workbook"}


def _agrees(fact: Fact, kind: str, named: Collection[str], text: str) -> bool:
    of = _values(fact, kind)
    if not of or not named:
        return True
    if kind == "fuel":
        return any(a == b or ask_fuels.fit(a, b) for a in named for b in of)
    if kind == "month" and len(of) > 2 and len(named) == 1 and not _WHOLE.search(text):
        return False  # a figure of many months is not one month's
    return bool(of & set(named))


def _of_something_else(text: str, numbers: Sequence[tuple[Number, list[Fact]]], sites: Collection[str]) -> str:
    """What the statement says a figure is of that its record does not; "" when nothing differs."""

    named = _labels(text, sites)
    for n, facts in numbers:
        if not any(all(_agrees(f, kind, named[kind], text) for kind in _KINDS) for f in facts):
            about = sorted({v for f in facts for kind in _KINDS if not _agrees(f, kind, named[kind], text)
                            for v in _values(f, kind)})
            return f"{n.written} is of {', '.join(about[:6]) or 'something else'}"
    for kind in named:
        sided = [(n, set().union(*(_values(f, kind) for f in facts))) for n, facts in numbers
                 if any(_values(f, kind) for f in facts)]
        if kind in ("side", "basis"):  # each one named is there
            for name in named[kind]:
                if sided and not any(name in of for _, of in sided):
                    return f"{sided[0][0].written} is {', '.join(sorted(sided[0][1]))}"
        if len(named[kind]) > 1 and len(named[kind]) == len(sided) and kind != "fuel":  # told in the same order
            for name, (n, of) in zip(named[kind], sided, strict=True):
                if name not in of:
                    return f"{n.written} is {', '.join(sorted(of))}, not {name}"
    return ""


# --- names --------------------------------------------------------------------------------------------------------

_NAME = re.compile(r"(?<![\w/.-])[A-Z][\w'’&-]*(?:\s+(?:(?:of|the|and|&)\s+)?[A-Z][\w'’&-]*)+")


def unknown_names(text: str, sources: Sources, vocabulary: str) -> list[str]:
    """Names of two or more words that neither a record nor the product's own words hold."""

    everywhere = json.dumps([list(sources.rows.values()), sources.records.about, sources.records.sites, [
        (r.title, r.text) for r in sources.records.requests.values()], list(sources.records.exclusions.values())],
        ensure_ascii=False, default=str).casefold()
    own = vocabulary.casefold()

    def holds(within: str, word: str) -> bool:
        return re.search(rf"(?<!\w){re.escape(word.casefold())}(?!\w)", within) is not None

    out = []
    for m in _NAME.finditer(text):
        known = [holds(everywhere, w) or holds(own, w) for w in re.findall(r"[A-Z][\w'’-]{2,}", m[0])]
        opens = not text[:m.start()].strip() or text[:m.start()].rstrip()[-1] in ".:!?-\""  # its first word may be any word
        if len(known) > 1 and (not any(known) if opens else not all(known)):
            out.append(m[0])
    return out



# --- the check --------------------------------------------------------------------------------------------------

def _known_names(text: str, sources: Sources) -> Iterator[tuple[str, set[str], tuple[int, int]]]:
    """Each file of the engagement the text names: (name, the documents of that name, where)."""

    low, names = text.casefold(), dict[str, set[str]]()
    for ref, doc in sources.records.documents.items():
        for name in {doc.name, doc.name.rsplit(".", 1)[0]}:
            if len(name) > 5:
                names.setdefault(name.casefold(), set()).add(ref)
    for name in sorted(names, key=len, reverse=True):
        at = low.find(name)
        while at >= 0:
            yield name, names[name], (at, at + len(name))
            low = low[:at] + " " * len(name) + low[at + len(name):]
            at = low.find(name)


def figure_fact(name: str, figure: Any) -> Fact:
    return ask_claims.facts_of_figures({name: figure})[0]


def lacking(text: str, refs: Collection[str], figures: Mapping[str, tuple[Fact, tuple[str, ...]]]) -> list[str]:
    """What the figures this statement states still lack, as the calculation says it."""

    numbers, bases = numbers_in(text), {base(r) for r in refs}
    return [gap for fact, missing in figures.values() if base(fact.ref) in bases and any(_fits(n, fact) for n in numbers)
            for gap in missing]
