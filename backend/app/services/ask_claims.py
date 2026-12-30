"""What an answer claims about a figure, checked against the source it cites. No I/O.

That a number appears somewhere in the lookups is not enough: its unit, the words around it (reported or recalculated,
location- or market-based, Scope 1 or 2, above or below) and the cited source must all fit the figure it came from.
Where that cannot be told, the answer is refused rather than guessed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any


@dataclass(frozen=True)
class Fact:
    """One figure a lookup returned. ``ref`` is the source it belongs to ("" when none is named); ``shown`` is set when
    ``value`` was rounded for a screen and ``raw`` is what it was rounded from."""

    value: Decimal
    unit: str = ""  # normalised ("t", "%", "mmbtu"); "" for a plain number
    ref: str = ""
    side: str = ""  # "recalculated" | "reported"
    basis: str = ""  # "location" | "market" | "unknown"
    scope: str = ""  # "1" | "2"
    raw: Decimal | None = None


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


# --- what the lookups hold ------------------------------------------------------------------------------------

def _labels_of_ref(ref: str) -> tuple[str, str]:
    """(scope, basis) a recalculation ref names."""

    key = ref.partition(":")[2].lower()
    if ref.startswith("line:"):
        return {"s1": "1", "s2": "2"}.get(key.partition(":")[0], ""), ""
    if not ref.startswith("calc:") or key.startswith(("worked", "attention")):
        return "", ""
    scope = ("1" if key.startswith(("scope1", "stationary", "mobile", "fugitive", "process", "biogenic")) else
             "2" if key.startswith(("scope2", "purchased")) else "")
    basis = "" if scope != "2" else "market" if "market" in key else "location"
    return scope, basis


_NUMBER_TEXT = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?|(?<![\w.])\.\d+")


def _decimal(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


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

    def walk(node: Any, ref: str, unit: str, scope: str, basis: str, side: str, key: str) -> None:
        if isinstance(node, dict):
            named = node.get("ref")
            if isinstance(named, str) and ":" in named:
                ref = named
                scope, basis = _labels_of_ref(named)
                unit, side = "", ""
            scope = {"s1": "1", "s2": "2"}.get(str(node.get("scope") or ""), scope)
            unit = unit_name(node["unit"]) if isinstance(node.get("unit"), str) else unit
            for k, v in node.items():
                if k not in ("result", "ref"):  # a worked result is held by evidence.figures, with its identity
                    walk(v, ref, unit, scope, basis, side, str(k))
            return
        if isinstance(node, list):
            for item in node:
                walk(item, ref, unit, scope, basis, side, key)
            return
        is_number = isinstance(node, (int, float)) and not isinstance(node, bool)
        if isinstance(node, str) and not (key in ("value", "quantity", "as_read", "ai_read") and _decimal(node) is not None):
            for m in _NUMBER_TEXT.finditer(node):
                add(m.group(0), unit=unit_after(node, m.end()), ref=ref)
            return
        if not is_number and not isinstance(node, str):
            return
        own, of_side, of_basis = "", side, basis
        if key.endswith("_pct"):
            own = "%"
        elif key.endswith("_t") or key.startswith("total_co2e"):
            own = "t"
        elif key in ("reported", "recalculated", "difference", "quantity", "value", "as_read", "ai_read"):
            own = unit
        if key.startswith("reported"):
            of_side, of_basis = "reported", "unknown" if scope == "2" and ref.startswith("line:") else basis
        elif key == "recalculated" or key in ("total_co2e_t", "total_co2e"):
            of_side = "recalculated"
        add(node, unit=own, ref=ref, side=of_side, basis=of_basis, scope=scope)

    walk(result, "", "", "", "", "", "")
    # the tonnes of each category and gas, whose keys are names
    def tonnes_maps(node: Any, ref: str) -> None:
        if isinstance(node, dict):
            ref = node["ref"] if isinstance(node.get("ref"), str) else ref
            scope, basis = _labels_of_ref(ref)
            for k, v in node.items():
                if k in ("categories", "co2e_t_by_gas"):
                    for number in _leaves(v):
                        add(number, unit="t", ref=ref, side="recalculated", basis=basis, scope=scope)
                else:
                    tonnes_maps(v, ref)
        elif isinstance(node, list):
            for item in node:
                tonnes_maps(item, ref)

    tonnes_maps(result, "")
    return out_facts


def _leaves(node: Any) -> Iterable[Any]:
    if isinstance(node, dict):
        for v in node.values():
            yield from _leaves(v)
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        yield node


def facts_of_figures(figures: Mapping[str, Any]) -> list[Fact]:
    """The figures ``calculate`` may use, unrounded and with their identity."""

    out = []
    for name, figure in figures.items():
        ref = name.rsplit("|", 1)[0]
        if not ref.startswith(("doc:", "line:", "calc:")):
            ref = name.split("|", 1)[0]
        scopes = {c[1] for c in figure.covers if c[0] == "em"}
        scope = scopes.pop() if len(scopes) == 1 else _labels_of_ref(ref)[0]
        out.append(Fact(figure.value, unit_name(figure.unit), ref, figure.side, figure.basis, scope))
    return out


# --- what the answer says -------------------------------------------------------------------------------------

_SCALE = re.compile(
    r"\b(?:hundred|thousand|million|billion|trillion|dozen|lakh|crore)(?:s(?!\s+separator)|th)?\b"
    r"|\d\s?(?:(?-i:k|K|M|bn|mn|mm)|(?-i:m)(?=\s*(?:t\b|tonnes?|CO2))|grand)(?![A-Za-z0-9²³])", re.IGNORECASE)
_WORD_NUMBER = (r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
                r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|half|"
                r"third|quarter)")
_SPELLED = re.compile(
    r"\b" + _WORD_NUMBER + r"(?:[\s-]+(?:a|an|of\s+a|point\s+\w+))?[\s-]+" + _ANY_UNIT
    + r"|(?<!first )(?<!second )\b(?:half|a\s+third|two[\s-]thirds|a\s+quarter|three[\s-]quarters)\s+(?:of|as)\b"
    r"|\b(?:twice|thrice|doubled?(?![\s-]+count)|tripled?|halved|" + _WORD_NUMBER + r"[\s-]+times|\d+(?:\.\d+)?\s*(?:x(?![A-Za-z])|times\b|-?fold\b))",
    re.IGNORECASE)
_LABELS: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    "basis": (("location", re.compile(r"\blocation[\s-]+based\b", re.IGNORECASE)),
              ("market", re.compile(r"\bmarket[\s-]+based\b", re.IGNORECASE))),
    "side": (("reported", re.compile(r"\breported\b|\bworkbook\b|\bcompany(?:'s)?\s+(?:figure|total|number)\b",
                                     re.IGNORECASE)),
             ("recalculated", re.compile(r"\bre-?calculat\w+|\bre-?comput\w+|\bours\b|\bsustentra(?:'s)?\s+(?:figure|total|number)\b", re.IGNORECASE))),
    "scope": (("1", re.compile(r"\bscope[\s-]*1\b", re.IGNORECASE)), ("2", re.compile(r"\bscope[\s-]*2\b", re.IGNORECASE))),
}
_BREAK = re.compile(r";|,\s|\b(?:and|but|while|whereas|versus|vs\.?|against|than|compared)\b", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\[\"'])|\n+")
_DATE = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b|\b(?:19|20)\d\d\b(?![.,]\d)")
_NOT_FIGURE = re.compile(r"\b(?:pages?|p\.|requests?|row|line|item|step)\s*#?\s*\d+\b|#\d+|\bQ[1-4]\b", re.IGNORECASE)
_COUNTED = re.compile(r"\s+(?:(?:more|other|open|accepted|uploaded)\s+)?(?:documents?|bills?|values?|files?|records?|lines?|"
                      r"requests?|findings?|items?|sites?|facilities|months?|checks?|inputs?|sources?|rows?|meters?|"
                      r"vehicles?|invoices?|gaps?|days?)\b", re.IGNORECASE)
_UP = r"(?:above|higher|greater|more\s+than|exceed(?:s|ed|ing)?|over(?=\s+(?:the\s+)?(?:report|recalc|company))|overstat\w+)"
_DOWN = r"(?:below|lower|smaller|less\s+than|fewer\s+than|short\s+of|under(?=\s+(?:the\s+)?(?:report|recalc|company))|understat\w+)"
_DIRECTION = re.compile(r"\b(?:(?P<up>" + _UP + r")|(?P<down>" + _DOWN + r"))(?![\s-]+(?:the\s+|our\s+|a\s+)?"
                        r"(?:\w+\s+)?(?:tolerance|threshold|materiality|limit))", re.IGNORECASE)


def _blank(pattern: re.Pattern[str], text: str) -> str:
    return pattern.sub(lambda m: " " * len(m.group(0)), text)


def _found(kind: str, text: str) -> list[tuple[int, str]]:
    return sorted((m.start(), value) for value, pattern in _LABELS[kind] for m in pattern.finditer(text))


def _said(kind: str, sentence: str, at: int) -> set[str]:
    """The label of ``kind`` that goes with the figure at ``at``: its own clause's, else the nearest one before it."""

    everywhere = _found(kind, sentence)
    if not everywhere:
        return set()
    edges = [0, *(m.end() for m in _BREAK.finditer(sentence)), len(sentence) + 1]
    start, end = next((a, b) for a, b in zip(edges, edges[1:], strict=False) if a <= at < b)
    here = [(where, value) for where, value in everywhere if start <= where < end]
    own = {value for _, value in here}
    if len(own) > 1 and re.search(r"\d", sentence[here[0][0]:here[-1][0]].replace("Scope 1", "").replace("Scope 2", "")):
        # each label has a figure of its own ("the reported 96 t is below the recalculated 100 t"): the one before
        own = {value for where, value in here if where <= at} and {[v for w, v in here if w <= at][-1]} or own
    if own:
        return own
    before = [value for where, value in everywhere if where < start]
    return {before[-1]} if before else set()


def _in_refs(fact: Fact, refs: Collection[str]) -> bool:
    return not fact.ref or any(fact.ref == r or fact.ref.startswith(f"{r}#") for r in refs)


def _same(token: str, fact: Fact, grounded: Callable[..., bool]) -> bool:
    value = abs(fact.value)
    if fact.raw is None:
        return grounded(token, {value})
    places = len(format(value, "f").partition(".")[2])
    return grounded(token, {abs(fact.raw)}, {(value, places)})


def _direction(sentence: str, refs: Collection[str], facts: Collection[Fact],
               pairs: Mapping[str, tuple[Decimal, Decimal]]) -> str | None:
    """Above or below between the reported and the recalculated figure, against the cited source."""

    for match in _DIRECTION.finditer(sentence):
        sides = _found("side", sentence)
        before = [v for where, v in sides if where < match.start()]
        after = [v for where, v in sides if where >= match.end()]
        if not sides:  # "more than 5 …" is a bound on a figure; anything else compares two things
            if re.match(r"\s*(?:than\s+)?\d", sentence[match.end():]):
                continue
            return f"'{match.group(0)}' compares two things, which cannot be checked; give each figure instead"
        other = {"reported": "recalculated", "recalculated": "reported"}
        word = match.group(0).lower()
        subject = before[-1] if before else other[after[0]] if after else ""
        if word.startswith(("overstat", "understat")) and not before:
            subject = ""
        if not subject or (before and after and before[-1] == after[0]) \
                or re.search(r"\bnot\b|n't\b", sentence[:match.start()][-20:], re.IGNORECASE):
            return f"'{word}' cannot be checked here; give each figure instead"
        held = [p for r, p in pairs.items() if r in refs]
        signs = {(recalculated > reported) - (recalculated < reported) for reported, recalculated in held}
        if len(signs) != 1:
            return f"'{word}' cannot be checked against the cited source; cite the comparison it comes from"
        sign = signs.pop() * (1 if subject == "recalculated" else -1)
        if sign != (1 if match.group("up") else -1):
            return f"'{word}' is the wrong way round: check which of reported and recalculated is larger"
    return None


def _pairs(facts: Collection[Fact]) -> dict[str, tuple[Decimal, Decimal]]:
    """ref -> (reported, recalculated), for the sources that hold both."""

    held: dict[str, dict[str, Decimal]] = {}
    for f in facts:
        if f.ref and f.side and f.unit:
            sides = held.setdefault(f.ref, {})
            sides[f.side] = f.raw if f.raw is not None else f.value
    return {ref: (s["reported"], s["recalculated"]) for ref, s in held.items() if len(s) == 2}


def problems(answer: str, cited: Collection[str], facts: Collection[Fact], *, marker: re.Pattern[str],
             number: re.Pattern[str], exempt: re.Pattern[str], grounded: Callable[..., bool],
             sources: bool = True, worked: Mapping[str, tuple[Decimal, Decimal]] | None = None) -> list[str]:
    """Why the answer's figures do not fit what it cites. ``sources`` is False for a draft, which cites nothing."""

    out: list[str] = []
    text = re.sub(r"([.!?])((?:\s*" + marker.pattern + r")+)", r"\2\1", answer)  # a ref after the full stop
    bare = _blank(marker, text)
    if _SCALE.search(_blank(_DATE, bare)) or _SPELLED.search(bare):
        out.append("Write every quantity in digits exactly as a lookup returned it: no words for numbers, no "
                   "thousand or million, no k or M, no 'half' or 'twice'.")
    pairs = {**_pairs(facts), **(worked or {})}
    for sentence in _SENTENCE.split(text):
        refs = set(marker.findall(sentence)) or set(cited)
        plain = _blank(marker, sentence)
        masked = _blank(_NOT_FIGURE, _blank(_DATE, _blank(exempt, plain)))
        if sources and (wrong := _direction(plain, refs, facts, pairs)):
            out.append(wrong + ".")
        for found in number.finditer(masked):
            token, unit = found.group(0).rstrip(",."), unit_after(plain, found.start() + len(found.group(0).rstrip(",.")))
            same = [f for f in facts if _same(token, f, grounded)]
            if unit:
                same = [f for f in same if f.unit == unit]
                if not same:
                    out.append(f"No lookup returned {token} in that unit; state the unit the lookup gave.")
                    continue
            elif not any(f.unit for f in same) or _COUNTED.match(plain, found.end()):
                continue  # a count, or a number that is no measured figure
            if not sources:
                continue
            here = [f for f in same if _in_refs(f, refs)]
            if not here:
                out.append(f"{token} does not come from the source cited for it; cite the ref that gave it.")
                continue
            said = {kind: _said(kind, plain, found.start()) for kind in _LABELS}
            if not any(all(not getattr(f, kind) or not words or words == {getattr(f, kind)}
                           for kind, words in said.items()) for f in here):
                out.append(f"{token} is not what the words around it say (reported or recalculated, location- or "
                           "market-based, Scope 1 or 2). Name it as the source does, one figure to a clause.")
    return list(dict.fromkeys(out))
