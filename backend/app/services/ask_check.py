"""One statement of an answer, compared with the records it names. No I/O.

The model answers in short statements, each with the ids of the records it used. Here the parts of a statement that are
fields of a record are compared with those records' fields: each number (with its unit), date, month, file name, facility
and count, and what a figure is of (reported or recalculated, its basis, scope, fuel, facility and month). Nothing here
tries to understand the sentence: what is left is prose, and the second reading judges it.

``states_differ`` and ``amount_differs`` are the two rules that look at words. They only ever refuse what the records
contradict; they never ask the words to prove anything.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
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
_WORDS = {w: n for n, w in enumerate("two three four five six seven eight nine ten eleven twelve".split(), 2)}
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
_BASES = (("location", re.compile(r"\blocation[-\s]based\b", re.IGNORECASE)), ("market", re.compile(r"\bmarket[-\s]based\b", re.IGNORECASE)))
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


# --- the two rules about words ------------------------------------------------------------------------------------

_NOT = re.compile(r"(?:\bnot|n['’]t|\bnever|\bno|\bnone|\bneither|\bnor|\bwithout|\byet to|\bnobody|\bzero|\b0)\b(?:[^\w:;.,]+[\w'’]+){0,4}[^\w:;.,]*$", re.IGNORECASE)
_UNLESS = re.compile(r"\b(?:if|once|until|till|when|whether|unless|before|only|after|should|could|would|can|(?-i:may)|might|must|needs?|to be)\b|\?", re.IGNORECASE)
_MANY = r"(?:\s+(?!of\b|is\b|are\b|that\b|and\b|but\b)[\w'’-]+){0,4}?\s+" + _THINGS + r"\b"
_ALL = re.compile(rf"(?<!not )\b(?:all|every|each)\b(?:(?:\s+of)?(?:\s+(?:the|these|those|them))?{_MANY}|\s+of\s+(?:them|these|those)\b|\s+(?:\d+|are)\b)"
                  r"|(?<!not )\b(?:everything|all of it)\b", re.IGNORECASE)
_ONLY = re.compile(rf"^\W*only\s+(?!\d|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|some|part|scope|the|a|an|its|this|that|on|in|by|as|from)\b)\S+|\bthe\s+only\b(?:{_MANY}|\s+one\b)|\b(?:only|just)\s+(?:one|1)\b", re.IGNORECASE)
_NONE = re.compile(rf"\bnone\s+of\s+(?:the|these|those|them)\b|\bno\s+{_THINGS}\b", re.IGNORECASE)


def _states(sources: Sources) -> tuple[tuple[re.Pattern[str], Callable[[str], bool | None]], ...]:
    """Words for a state a record has, and whether a record has it (None: it has no such state, or only in part)."""

    docs, asked, r = sources.records.documents, sources.records.requests, sources.records

    def accepted(ref: str) -> bool | None:
        if ref in r.exclusions:
            return r.exclusions[ref][0] == "accepted"
        return docs[ref].accepted if ref in docs else None

    def status(wanted: str) -> Callable[[str], bool | None]:
        return lambda ref: None if not (said := compared(ref)) else said == {wanted}

    def compared(ref: str) -> set[str]:
        return {str(row["status"]) for row in sources.rows.get(ref, ()) if row.get("status")} \
            if ref.startswith(("calc:", "line:")) else set()

    def counted(ref: str) -> bool | None:
        return any(v.counted for v in docs[ref].values) if ref in docs and docs[ref].values else None

    def request(test: Callable[[Any], bool]) -> Callable[[str], bool | None]:
        return lambda ref: test(asked[ref]) if ref in asked else None

    def waiting(ref: str) -> bool | None:
        known = accepted(ref)
        return None if known is None else not known

    flags = re.IGNORECASE
    return ((re.compile(rf"\b(?:accepted|reviewed)\b(?!\s+(?:{_THINGS}|evidence|figures?|data|quantit))", flags), accepted),
            (re.compile(r"\b(?:waiting|awaiting|pending)\b(?![^.;]*\b(?:client|them|reply)\b)|\bunreviewed\b|\bunaccepted\b", flags), waiting),
            (re.compile(r"\b(?:set aside|withdrawn)\b", flags), lambda ref: docs[ref].aside if ref in docs else None),
            (re.compile(r"\bduplicates?\b", flags), lambda ref: docs[ref].flagged if ref in docs else None),
            (re.compile(r"\bwithin\b[^.;]{0,24}\b(?:tolerance|threshold|materiality)\b", flags), status("within_tolerance")),
            (re.compile(r"\b(?:outside|exceeds?|above|over|beyond)\b[^.;]{0,24}\b(?:tolerance|threshold|materiality)\b", flags), status("exceeds_tolerance")),
            (re.compile(r"(?:\b(?:counted|included|is|are|goes|go)\b[^.;,]{0,24}\b(?:in|into|towards?)|\bpart of)\b[^.;,]{0,24}\b(?:totals?|calculation|scope\s?[12])\b|\bcounted\b", flags), counted),
            (re.compile(r"\b(?:included|counted|covered|in scope)\b", flags), lambda ref: False if ref in r.exclusions else None),
            (re.compile(r"\b(?:left out|excluded|kept out|missing)\b[^.;,]{0,12}\b(?:of|from)\b[^.;,]{0,24}\b(?:totals?|calculation)\b", flags),
             lambda ref: None if (known := counted(ref)) is None else not known),
            (re.compile(r"\bthe client\b[^.;,]{0,12}\b(?:uploaded|provided|supplied)\b|\b(?:uploaded|provided|supplied) by the client\b", flags),
             lambda ref: docs[ref].by_client if ref in docs else None),
            (re.compile(r"\bsent\b(?!\s+(?:us|back|in)\b)", flags), request(lambda a: "draft" not in a.states)),
            (re.compile(r"\b(?:closed|resolved)\b", flags), request(lambda a: not a.open)),
            (re.compile(r"\b(?:is|are|still|remains?|both|all)\s+open\b|\boutstanding\b|\bunresolved\b", flags), request(lambda a: a.open)),
            (re.compile(r"\b(?:replied|responded|answered)\b", flags), request(lambda a: a.replies > 0)))


def states_differ(text: str, refs: Sequence[str], sources: Sources) -> str:
    """A state the statement gives its records that every one of them contradicts (with "all": any one of them)."""

    if _UNLESS.search(text):
        return ""
    for words, state in _states(sources):
        said = [not (_NOT.search(text[:m.start()]) or re.search(r"\bnot\b|n['’]t\b", m[0])) for m in words.finditer(text)]
        has = [h for ref in refs if (h := state(ref)) is not None]
        if not said or not has or len(set(said)) > 1:
            continue
        if all(h is not said[0] for h in has) or (said[0] and (_ALL.search(text) or re.search(r"\bboth\b", text, re.IGNORECASE)) and not all(has)):
            return words.search(text)[0]  # type: ignore[index]
    return ""


_LISTED = ((re.compile(r"\b(?:document|bill|invoice|file|record)s?\b", re.IGNORECASE), "documents"),
           (re.compile(r"\brequests?\b", re.IGNORECASE), "requests"), (re.compile(r"\b(?:months?|gaps?)\b", re.IGNORECASE), "missing_months"),
           (re.compile(r"\b(?:facilit(?:y|ies)|sites?)\b", re.IGNORECASE), "facilities"), (re.compile(r"\bexclusions?\b", re.IGNORECASE), "exclusions"))


def _lists_near(cited: Sequence[str], sources: Sources) -> dict[str, Listed]:
    """The lists whose members are the records a statement names, when it names no list itself."""

    named = {base(r) for r in cited}
    return {r: x for r, x in sources.lists.items() if named and not named & set(sources.lists) and named <= {base(m) for m in x.members}}


def amount_differs(text: str, cited: Sequence[str], sources: Sources) -> tuple[str, str]:
    """(the words at fault, the list the server adds). "all" and "the only one" need a complete list that says so; "none"
    may not stand against one. A list the statement does not name is added when its members are the records it does name."""

    lists = [sources.lists[r] for r in cited if r in sources.lists]
    named, near = {base(r) for r in cited}, _lists_near(cited, sources)

    def backed(test: Callable[[Listed], bool]) -> tuple[bool, str]:
        found = next((r for r, x in near.items() if test(x)), "")
        return bool(found) or any(test(x) for x in lists), found

    docs = [d for r in named if (d := sources.records.documents.get(r))]
    if found := _ONLY.search(text):
        ok, added = backed(lambda x: x.count == 1)
        return ("" if ok else found[0], added)
    if (found := _ALL.search(text)) and not _UNLESS.search(text):
        ok, added = backed(lambda x: x.count == x.out_of > 0)
        of_one = len(docs) == len(named) == 1 and bool(docs[0].fields) and re.search(r"\bvalues?\b|\bit\b", text) is not None
        return ("" if ok or of_one else found[0], added)
    if found := _NONE.search(text):
        what = {kind for pattern, kind in _LISTED if pattern.search(found[0])}
        if what and any(x.what in what and x.what != "missing_months" for x in lists) and all(x.count for x in lists if x.what in what):
            return found[0], ""
    return "", ""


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


def check(text: str, cited: Sequence[str], sources: Sources, *, drafted: bool = False, question: str = "",
          vocabulary: str = "") -> tuple[list[Problem], list[str]]:
    """(what is wrong with this statement, the sources the server adds to it because a figure in it is theirs). A draft's
    text cites nothing: its figures, files and dates may be of any record."""

    everywhere = [*sources.rows, *sources.records.documents, *sources.records.requests] if drafted else []
    refs = [*cited, *everywhere]
    here = held(refs, sources, text)
    problems: list[Problem] = []
    added: list[str] = []
    asks = not cited and text.rstrip().endswith("?")
    plain = _BULLET.sub(lambda m: " " * len(m[0]), text)

    spans, files = [], False
    for name, docs, at in _known_names(plain, sources):
        spans.append(at)
        files = True
        if not docs & {base(r) for r in here.refs} and name not in here.text:
            problems.append(Problem("file_not_cited", f"{plain[slice(*at)]} is not one of the records this statement names."))
    plain = _blank(plain, spans)
    for m in ask_claims.FILE_NAME.finditer(plain):
        if m[0].casefold() not in here.text:
            problems.append(Problem("unknown_file", f"No record named here mentions a file called {m[0]}."))
    plain = ask_claims.FILE_NAME.sub(lambda m: " " * len(m[0]), plain)
    words = plain  # the months, facilities and labels are read from here
    spans = []
    for name, pattern in ask_claims.site_patterns(sources.records.sites):
        found = [m.span() for m in pattern.finditer(plain)]
        spans += found
        if found and name not in here.text and not (drafted or asks):
            problems.append(Problem("facility_not_in_source", f"The records named here say nothing of {name}. Name a record of that facility."))
    bare = _blank(plain, spans)

    spans = []
    for year, month, day, at in dates_in(bare):
        spans.append(at)
        if (drafted or asks) and not day:
            continue  # a request, or a question back, may be about any month
        if not day and re.search(r"\b(?:after|before|since|until|till)\s+$", bare[:at[0]]) and any((m[1] - month) % 12 in (1, 11) for m in here.months):
            continue  # "nothing after September": October is what is missing
        known = {d for d in here.days if d[1:] == (month, day) and year in (0, d[0])} if day else \
            {m for m in here.months if m[1] == month and year in (0, m[0])}
        if not known:
            problems.append(Problem("date_not_in_source", f"The records named here do not have the date {bare[slice(*at)].strip()}."))
    bare = _NAMES.sub(lambda m: " " * len(m[0]), _blank(bare, spans))

    years = {m[0] for m in here.months} | {int(m[:4]) for m in sources.records.months}
    near = _lists_near(cited, sources)
    labels = _labels(words, sources.records.sites)

    def _told(f: Fact) -> bool:  # the statement itself says what the figure is of, so the record it is from is plain
        kinds = [kind for kind in labels if labels[kind] and _values(f, kind)]
        return bool(kinds) and all(_agrees(f, kind, labels[kind], words) for kind in kinds)

    figures: list[tuple[Number, list[Fact]]] = []
    for n in numbers_in(bare):
        facts = [f for f in here.facts if _fits(n, f)]
        if facts:
            figures.append((n, facts))
            continue
        of = re.search(r"\bof\s+(?:\S+\s+){0,4}$", bare[:n.at]) is not None  # "3 of the 11": only then is it the whole's
        if n.counts and not n.unit and (theirs := [r for r, x in near.items() if {base(m) for m in x.members} == {base(c) for c in cited}
                                               and (n.value == x.count or (of and n.value == x.out_of))]):
            added.append(theirs[0])
            continue
        if (not n.unit and 1900 <= n.value <= 2100 and not n.places
                                                                and (str(int(n.value)) in here.text or int(n.value) in years)):
            continue
        elsewhere = [f for f in sources.facts if f.ref and _fits(n, f) and _told(f)] if not files and (n.unit or n.value >= 100) else []
        theirs = list(dict.fromkeys(f.ref for f in elsewhere))
        if 0 < len(theirs) <= 3:  # the right figure with its source left out: the source is added and compared like the rest
            added += theirs
            figures.append((n, elsewhere))
            continue
        why = ("Take a count from the list that gives it (list_records) and name that list." if n.counts else
               "State a figure exactly as its record gives it, with its unit, and name that record.")
        problems.append(Problem("count_not_in_source" if n.counts else "figure_not_in_source",
                                f"{n.written}{' ' + n.unit if n.unit else ''} is not in the records named here. {why}"))
    if not drafted and (names := unknown_names(bare, sources, f"{vocabulary} {'' if figures else question}")):
        problems.append(Problem("unknown_name", f"The records do not name {names[0]}."))
    if figures and (differs := _of_something_else(words, figures, sources.records.sites)):
        problems.append(Problem("figure_of_something_else", f"By its record, {differs}."))
    if not drafted:
        if state := states_differ(words, [base(r) if r.startswith("doc:") else r for r in here.refs], sources):
            problems.append(Problem("state_differs", f"The records named here are not so: '{state}'."))
        amount, listed = amount_differs(words, cited, sources)
        added += [listed] if listed else []
        if amount:
            problems.append(Problem("amount_not_listed", f"'{amount.strip()}' needs a complete list that says so: use list_records and name it."))
    return problems, added


def figure_fact(name: str, figure: Any) -> Fact:
    return ask_claims.facts_of_figures({name: figure})[0]


def lacking(text: str, refs: Collection[str], figures: Mapping[str, tuple[Fact, tuple[str, ...]]]) -> list[str]:
    """What the figures this statement states still lack, as the calculation says it."""

    numbers, bases = numbers_in(text), {base(r) for r in refs}
    return [gap for fact, missing in figures.values() if base(fact.ref) in bases and any(_fits(n, fact) for n in numbers)
            for gap in missing]
