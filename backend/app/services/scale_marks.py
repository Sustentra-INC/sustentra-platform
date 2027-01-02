"""Figures stated in thousands, millions or hundreds: one vocabulary and one rule for every reader.

A bill or a log may print "1,250" under "Usage ('000 therms)". Every word, sign or letter that may say so is a *mark*
(``marks_in``). ``reading_rows`` finds the marks of a document and gives the readers its rows without them, so that
"410 '000 lbs" is read as any "410 lbs" is. ``Scales.of`` then gathers every mark that could apply to one figure: its
own cell, its unit cell and label, the headings over its column, and the notes of its sheet or document. ``settle``
gives one of three outcomes:

* no mark: the figure is as printed (1);
* one clearly understood mark, on this figure's own unit or column: its multiplier, applied once;
* anything else: None. The printed figure is kept and waits for a person. A mark that was not applied is never silent.

A mark is set aside only when it is plainly about something else: money or people, another column, another line's own
figure, a price per thousand, or a unit's own name ("CCF = hundred cubic feet"). Pure: no I/O.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from copy import copy
from dataclasses import dataclass, field, replace
from typing import Any

from backend.app.domain import fuel_units

# Same length in and out, so a place in the plain text is the same place in the printed one.
_PLAIN = str.maketrans({**dict.fromkeys("\u2018\u2019\u201b\u0060\u00b4\u2032\u02bc\u02b9\uff07", "'"),
                        **dict.fromkeys("\u00a0\u2007\u2009\u200a\u202f\u2002\u2003\t", " "),
                        **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212", "-"), "\u00d7": "x"})

# --- words --------------------------------------------------------------------------------------------------------
_UNIT = (r"(?:therms?|thms?|[hc]cfs?|mcfs?|mmcfs?|mscf|mmscf|scf|cf|cu\.? ?ft|ft3|ft\u00b3|cubic (?:feet|foot|met(?:er|re)s?)|"
         r"m3|m\u00b3|mm ?btus?|k?btus?|british thermal units|dths?|de[kc]atherms?|gj|gigajoules?|(?:us |u\.s\. )?(?:gal(?:lon)?s?)|"
         r"lit(?:er|re)s?|ltrs?|bbls?|barrels?|[mk]?lbs?|pounds?|kgs?|kilograms?|oz|ounces?|grams?|(?:short |metric )?tons?|"
         r"tonnes?|[kmg]wh|(?:kilo|mega)watt[- ]?hours?|ton[- ]h(?:ou)?rs?|gge|dge)(?![a-z0-9])")
_BETWEEN = r"(?:(?:standard|std\.?|net|gross|metered|billed|delivered|total|us|u\.s\.|imperial|uk|dry) )*"
_A_UNIT = re.compile(rf"(?<![a-z0-9]){_UNIT}", re.I)
_UNIT_AFTER = re.compile(rf"[\s.\-]*[)\]]?\s*(?:of\s+)?(?:the\s+)?{_BETWEEN}({_UNIT})", re.I)
_LETTER_UNIT_AFTER = re.compile(r"\s?([lL])\s*(?=[)\]]|$)")  # "(k L)", "000 L": a bare letter only where it ends the cell
_UNIT_BEFORE = re.compile(rf"(?<![a-z0-9])({_UNIT})(?:\s+(?:used|delivered|added|billed|burned|consumed|recovered))?"
                          r"[\s,;:)(\[\-/]*(?:(?:in|as|x|by|\*|times)\s*)?[(\[]?\s*$", re.I)
_USED = (r"(?:usages?|used?|uses|consumptions?|consumed|quantit(?:y|ies)|qty|volumes?|delivered|deliver(?:y|ies)|dispensed|billed|"
         r"burned|purchased|added|recovered|charged|readings?|reads?|activity|throughput)")
_FUEL = (r"(?:gas|gasoline|diesel|propane|oil|fuels?|coal|coke|petcoke|biomass|wood|kerosene|steam|heat|heating|hot water|"
         r"chilled water|cooling|electric(?:ity|al)?|power|energy|refrigerants?|lpg|lng|cng|petrol|ethanol|biodiesel|r-?\d{2,3}[a-z]*)")
_RELEVANT = re.compile(rf"(?<![a-z0-9])(?:{_UNIT}|(?:{_USED}|{_FUEL})(?![a-z0-9]))", re.I)
_USED_RE = re.compile(rf"(?<![a-z0-9])(?:{_USED}|{_FUEL})(?![a-z0-9])", re.I)
_USED_ONLY = re.compile(rf"(?<![a-z0-9])(?:{_USED}|{_UNIT})(?![a-z0-9])", re.I)
_MONEY = r"(?:[$\u20ac\u00a3]|\b(?:us\$|usd|dollars?|eur|euros?|gbp|cad|aud|cents)(?![a-z]))"
_MONEY_BEFORE = re.compile(rf"{_MONEY}[\s,(\[]*(?:in\s+)?$", re.I)
_MONEY_AFTER = re.compile(rf"'?\s*(?:of\s+)?(?:u\.?s\.?\s+)?{_MONEY}", re.I)
_OTHER_SUBJECT = re.compile(
    r"[$\u20ac\u00a3]|\b(?:costs?|prices?|charges?|dollars?|usd|spend|payments?|revenues?|sales|budget|currency|eur|gbp|"
    r"customers?|population|residents?|households?|homes?|families|employees?|staff|headcount|people|persons?|"
    r"students?|visitors?|patients?|members?|passengers?|expenses?|expenditures?|income|profits?|earnings|fees?|tax(?:es)?|guests?|"
    r"users?|subscribers?|workers?|citizens?|inhabitants?|attendance|footfall|tenants?|number of|counts? of|turnover|payroll|fte|meals|tickets|"
    r"reactive|demand|k?w|kvarh?|kvah?)\b", re.I)
# the words of a note that speaks of a whole table, wherever it stands
_REACHES = re.compile(r"\b(?:all|figures?|amounts?|quantities|values?|numbers|volumes|everything|data|stated|shown|reported|"
                      r"expressed|presented|multipl(?:y|ied)|rounded|scale|note)\b", re.I)
_JOINING = frozenset(("unless", "except", "and", "or", "for", "as", "on", "to", "see", "in", "is", "are", "was", "were", "by", "with", "at",
                      "from", "below", "above", "only", "otherwise", "where", "units", "unit", "per", "x", "not", "but", "shown", "used", "omitted",
                      "usage", "each", "this", "that", "which"))
_IDENTIFIES = re.compile(r"\b(?:site|building|bldg|plant|unit|meter|tank|boiler|zone|block|area|line|rate|schedule|class|type|"
                         r"service|suite|bay|wing|hall|dock|pump|lot|phase|section|grade|level|room|gate|route|driver|grid)\s*[#:.]?\s*$", re.I)
# the heading or label of a number, a name or a place ("Meter No.", "Service address"), never of an amount
_IDENTIFIER = (r"(?:accounts?|accts?|a/c|meters?|premises?|pod|sdp|esi|service points?|sites?|facilit(?:y|ies)|buildings?|bldg|locations?|"
               r"(?:service |mailing |billing |site )?address(?:es)?|plants?|customers?|clients?|suppliers?|vendors?|provider|utility|compan(?:y|ies)|"
               r"merchants?|stations?|stores?|depots?|vehicles?|trucks?|units? (?:no\.?|number|id|#)|equipment|assets?|tags?|serial|machines?|"
               r"drivers?|cards?|invoices?|inv|bills?|statement|receipts?|tickets?|orders?|po|ref(?:erence)?|contracts?|routes?|tanks?|boilers?|"
               r"generators?|chillers?|systems?|technicians?|names?|ids?|codes?|departments?|dept|cost cent(?:er|re)s?|streets?|cit(?:y|ies)|attn|"
               r"prepared (?:for|by)|sold to|bill to|ship to|mail to|owner|tenants?|models?|makes?|licen[cs]e|plates?|vin)")
_IDENTIFIER_RE = re.compile(rf"(?<![a-z0-9]){_IDENTIFIER}(?![a-z0-9])", re.I)
_AFTER_IDENTIFIER = re.compile(rf"(?<![a-z0-9]){_IDENTIFIER}(?:\s*(?:numbers?|no\.?|nos\.?|ids?|names?|codes?|#))*\s*[:#]\s*(?P<said>[^:]*)$", re.I)
_LONE_LABEL = re.compile(rf"\s*(?:(?:{_IDENTIFIER}|service|mailing|billing|numbers?|no\.?|#|of|and|&|/)[\s/]*){{1,5}}:?\s*", re.I)
_BARE_IDENTIFIER = re.compile(rf"(?<![a-z0-9])(?:{_IDENTIFIER}|units?|suite|ste|apt|room|floor|lot|bay|zone|no\.?|number|#)\s*[#:.]?\s*$", re.I)
_AMOUNT = (r"(?:totals?|sub-?totals?|amounts?|values?|figures?|actuals?|estimated|net|gross|balance|sum|was|is|of|q[1-4]|week|month|year|"
           r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|"
           r"(?:19|20)\d{2})")
_AMOUNT_RE = re.compile(rf"(?<![a-z0-9]){_AMOUNT}(?![a-z0-9])", re.I)
_LED_BY_AMOUNT = re.compile(rf"(?:^|[(=+]|(?<![a-z0-9])(?:{_UNIT}|(?:{_USED}|{_FUEL}|{_AMOUNT})(?![a-z0-9])))[\s:=(\-+~]*$", re.I)
_A_SIZE = re.compile(r"\b(?:tanks?|capacity|size|cylinders?|drums?|totes?|bags?|containers?|sacks?|trailers?)\b", re.I)
_PER_BEFORE = re.compile(r"(?:\bper|\bevery|\beach|(?P<slash>/))\s*[(\[]?\s*(?:one\s+|a\s+)?$", re.I)
_COUNTED_BEFORE = re.compile(r"\b(?:one|a|an|two|three|four|five|six|seven|eight|nine|ten|several|few|many|half|over|about)\s*-?\s*$", re.I)
_DEFINES = re.compile(rf"(?<![a-z0-9])({_UNIT})[\s)]*(?:=|:|-|,|\(|\bis\b|\bare\b|\bequals?\b(?: to)?|\bmeans\b|\bstands for\b|\brepresents\b)"
                      r"[\s(]*(?:equal to\s+)?(?:one\s+|a\s+|an\s+|1\s+)?$", re.I)

# --- marks --------------------------------------------------------------------------------------------------------
_THOUSAND, _MILLION = 1_000, 1_000_000
_TOKEN = re.compile(
    r"(?P<word>(?<![a-z0-9])(?:thousands?|thous\.?|thou\.?|thsd\.?|tsd\.?|(?:three |six )?zeros? (?:are )?omitted|millions?|mln|mio|mn|mil|hundreds?)(?![a-z0-9]))"
    r"|(?P<tick>(?<!\d)'\s?000(?P<tick2>[, ]?000)?(?:'?s)?(?![a-z]*\d)(?![.,]\d))"
    r"|(?P<power>(?<![\w.,])(?:10\s?(?:\^|\*\*)\s?(?P<exp>[36])|10(?P<sup>[\u00b3\u2076])|1e\+?0?(?P<exp2>[36]))(?!\d))"
    r"|(?P<many>(?<![\d.,])1(?:[, ]?000|(?P<many2>,000,000|[ ]000[ ]000|000000))'?s(?![a-z0-9]))"
    r"|(?P<one>(?<![\d.,])1(?:[, ]?000(?![, ]?000)|(?P<one2>,000,000|[ ]000[ ]000|000000))(?![\d%])(?![.,]\d)"
    r"|(?<![\d.,])(?P<round>100?[, ]?000)(?![\d%])(?![.,]\d)"
    r"|(?<![\w.,/\-])(?P<hundred>100)(?![\w%/\-])(?![.,]\d))"
    r"|(?P<zeros>(?<![\w.,'#\-])(?:(?<!\d )|(?<=,\d{3} )|(?<=\.\d )|(?<=\.\d\d )|(?<=\d{4} )|(?=000'?s))000(?P<zeros2>[, ]?000)?(?P<zerosmany>'?s)?(?![\w\-])(?![.,]\d)(?! \d{3}))"
    rf"|(?P<letter>(?<![\w.,'/&\-])(?:k|mm|m)(?=[ \-](?:{_UNIT})|\s?[)\]]|[ ]?[l](?:[)\]]|$)|\.?\s*$))"
    r"|(?P<glued>(?<![\w'/&\-])(?:k|mm|m)(?=(?:gal(?:lon)?s?|therms?|thms?|lit(?:er|re)s?|ccf|dths?|bbls?|l)(?![a-z0-9])))"
    rf"|(?P<suffix>(?<=\d)\s?(?:k|mm|mn|mln|m)(?![\w/'.]))", re.I)
QUICK = re.compile(r"000|zeros? |\b100\b|th?sd|10\s?(?:\^|\*\*)|10[\u00b3\u2076]|1e|thou|million|hundred|mln|mio|\bmn\b|\bmil\b|(?:^|[^a-z])(?:k|mm?)(?:[^a-z]|$)"
                    r"|(?:^|[^a-z])(?:k|mm?)(?:gal|therm|thm|lit|ccf|dth|bbl|l\b)", re.I)
_FIGURE = r"(?:\d{1,3}(?:[, ]\d{3})+|\d+)(?:\.\d+)?"
_FIGURE_BEFORE = re.compile(rf"(?<![\w.,/\-])(?P<n>{_FIGURE})\)?\s*(?:{_UNIT}\s*)?[,(\[\s]*(?:in\s+|x\s*)?$", re.I)
_FIGURE_AFTER = re.compile(rf"\s*(?:of\s+)?(?:{_BETWEEN}{_UNIT})?\s*[)\]]*\s*(?:[:=\-]|\bis\b|\bwas\b|\bwere\b)?\s*(?P<n>{_FIGURE})(?![\w/\-]|[.,]\d)", re.I)
_YEAR = re.compile(r"(?:19|20)\d{2}")
_THIS_YEAR = re.compile(r"20[1-3]\d")
_TITLE = re.compile(r"\b(?:statements?|reports?|summar(?:y|ies)|logs?|schedules?|tables?|history|registers?|records?|data|overview|annual|monthly)\b", re.I)
_PURE = re.compile(r"\(?[-+]?\s*[$\u20ac\u00a3]?\s*\d[\d.,' ]*\)?\s*(?:cr)?", re.I)
_WITH_UNIT = re.compile(rf"\(?[-+]?\s*\d[\d.,' ]*\)?\s*{_UNIT}\.?", re.I)
_DATE = re.compile(r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}-\d{1,2}(?:-\d{1,2})?|\b\d{1,2}[ \-](?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", re.I)
_UNIT_HEADS = frozenset(("unit", "units", "uom", "unit of measure", "units of measure", "measure"))


@dataclass(frozen=True)
class Mark:
    """One thing printed that may say a figure is in thousands, millions or hundreds of its unit."""

    factor: int | None  # None: what it multiplies by is not certain ("M" is a thousand or a million)
    start: int
    end: int
    of: str | None = None  # the unit it is printed beside, canonical
    beside: str | None = None  # the figure it is printed beside ("410 '000 lbs"), as written
    name: bool = False  # with the unit it is a unit's own printed name ("thousand cubic feet"): left in the text
    heading_only: bool = False  # a plain "1,000": a multiplier only in a heading or a unit cell, else a quantity
    weak: bool = False  # counts only in the quantity's own cell ("1,250k")
    defines: bool = False  # says what a unit is ("CCF = hundred cubic feet")
    natural: bool = False  # cubic feet or Btu by the hundred, thousand or million, which is how those units are named

    def restates(self, unit: str | None) -> bool:
        """Whether it only says again what ``unit`` already is ("MMBtu (million Btu)", "thousand kWh" beside MWh)."""

        if unit is None or self.of is None or self.factor is None:
            return False
        try:
            return abs(fuel_units.convert_exact(self.factor, self.of, unit) - 1) < 1e-9
        except fuel_units.UnitError:
            return False


def _unit_of(word: str | None) -> str | None:
    return fuel_units.canonical_unit(word, thermal=True) if word else None


def _of_figure(text: str) -> str:
    return re.sub(r"[, ]", "", text)


def _factor(token: re.Match[str]) -> int | None:
    if token.group("word"):
        word = token.group("word").lower()
        # "hundred" is rare and stands in "hundred thousand" too; "mil" is a thousandth to some
        return _THOUSAND if word.startswith(("tho", "ths", "tsd")) else None if word.startswith("hundred") or word == "mil" or "zero" in word else _MILLION
    if token.group("power"):
        return _MILLION if "6" in (token.group("exp"), token.group("exp2")) or token.group("sup") == "\u2076" else _THOUSAND
    for kind in ("letter", "glued", "suffix"):
        if token.group(kind):
            letter = token.group(kind).strip().lower()
            return _THOUSAND if letter == "k" else _MILLION if letter in ("mn", "mln") else None
    if token.group("round"):
        return None  # "(10,000 therms)"
    if token.group("hundred"):
        return 100
    return _MILLION if any(token.group(k) for k in ("tick2", "many2", "one2", "zeros2")) else _THOUSAND


def marks_in(printed: str, thermal: bool = False) -> list[Mark]:
    """The marks of one text, in order. ``thermal``: "Mlb" and "thousand pounds" are units of their own there."""

    if not QUICK.search(printed):
        return []
    text = printed.translate(_PLAIN)
    found: list[Mark] = []
    for token in _TOKEN.finditer(text):
        mark = _judged(text, token, thermal)
        if mark is None:
            continue
        if found and not found[-1].name and not text[found[-1].end:mark.start].strip(" -,"):
            # "hundred thousand", "000 000s": two beside each other are one, and what it comes to is not certain
            found[-1] = replace(mark, factor=None, start=found[-1].start, beside=found[-1].beside or mark.beside,
                                name=False, natural=False)
        else:
            found.append(mark)
    return found


def _judged(text: str, token: re.Match[str], thermal: bool) -> Mark | None:
    """The mark a word, sign or letter is where it stands, or None when it is none."""

    start, end = token.span()
    before, after = text[:start], text[end:]
    kind = str(token.lastgroup if token.lastgroup in ("word", "tick", "power", "many", "one", "zeros", "letter", "glued", "suffix")
               else next(k for k in ("word", "tick", "power", "many", "one", "zeros", "letter", "glued", "suffix") if token.group(k)))
    factor = _factor(token)
    ahead = re.match(r"([lL])(?![a-zA-Z0-9])", after) if kind == "glued" else None
    ahead = ahead or _UNIT_AFTER.match(after) or _LETTER_UNIT_AFTER.match(after)
    behind = None if ahead else _UNIT_BEFORE.search(before)
    beside_unit = ahead or behind
    of = _unit_of(beside_unit.group(1)) if beside_unit else None
    bracketed = re.search(r"[(\[]\s*(?:in\s+|x\s*)?$", before) is not None and re.match(r"\s*[)\]]", after) is not None

    if (labelled := _AFTER_IDENTIFIER.search(before)) is not None and not _RELEVANT.search(labelled.group("said")) \
            and not (ahead and bracketed):
        return None  # "Account number: 44521K", "Service address: 12 Mill Rd Unit 1000s"
    if _MONEY_BEFORE.search(before) or (not ahead and _MONEY_AFTER.match(after)):
        return None  # "$000", "thousands of dollars"
    if (per := _PER_BEFORE.search(before)) is not None:
        if not per.group("slash") or not _UNIT_BEFORE.search(before):
            return None  # a price or a factor per thousand
        return None if ahead else Mark(None, start, end, of)  # "therms / 1,000"
    if behind is not None and re.search(r"(?:/|\bper|\bprice of|\bblocks? of)\s*$", before[:behind.start()], re.I):
        return None if not re.search(r"\bblocks? of\s*$", before[:behind.start()], re.I) else Mark(None, start, end, of)
    near = _FIGURE_BEFORE.search(before)
    alone = not text[:start].strip(" (") and not text[end:].strip(" ).")  # the cell says nothing else
    stated = re.search(r"\bin\s*[(\[]?\s*$", before, re.I) is not None and _REACHES.search(before) is not None  # "Figures in M"
    beside = near.group("n") if near and not _YEAR.fullmatch(near.group("n")) else None

    if (alone or stated) and not ahead and factor != 100 and kind in ("letter", "zeros", "one") and not token.groupdict().get("zerosmany"):
        return Mark(factor, start, end, heading_only=alone)
    if token.group("round") and _UNIT_BEFORE.search(before) is not None and ahead:
        return None  # "Therms (100,000 Btu)" says what a therm is
    if kind == "one":
        return _plain_thousand(text, start, end, factor, of, ahead, beside, before, after)
    if kind == "many" and not ahead and re.search(r"[a-z]", before[:-1], re.I) and (led := _BARE_IDENTIFIER.search(before)) \
            and before[:led.start()].strip():
        return None  # "12 Mill Rd Unit 1000s"
    if kind in ("letter", "glued", "suffix"):
        return _letter(text, token, kind, factor, of, ahead, beside, bracketed, before, after, thermal)
    if kind == "word":
        word = token.group("word")
        if word.lower() in ("mn", "mio", "mln", "mil") and not ahead and (
                word == "MN" or not (bracketed or alone or re.search(r"\bin\s+$", before, re.I))):
            return None  # Minnesota, a name
        if beside is None and (counted := _COUNTED_BEFORE.search(before)) is not None and not _DEFINES.search(before):
            lead = before[:counted.start()]
            if not ahead and re.search(r"[(\[]\s*$", lead) and re.match(r"\s*[)\]]", after) and _RELEVANT.search(lead):
                return Mark(None, counted.start(), end, of)  # "Usage (ten thousand)"
            first = _FIGURE_BEFORE.search(lead)
            if not ahead and not after.strip(" .)") and (not lead.strip(" (") or (re.search(r"\bin\s*$", lead, re.I) and _REACHES.search(lead))):
                return Mark(None, counted.start(), end, of)  # "Figures in ten thousand"
            if ahead and first is not None and not _YEAR.fullmatch(first.group("n")):
                return Mark(None, counted.start(), end, of, beside=first.group("n"))  # "1,250 ten thousand therms"
            if ahead and not after[ahead.end(1):].strip(" .)") and re.search(rf"(?<![a-z]){_USED}\s*$", lead, re.I):
                return Mark(None, counted.start(), end, of)  # a heading: "Usage ten thousand therms"
            if ahead and not lead.strip() and not after[ahead.end(1):].strip(" ."):
                return Mark(None, counted.start(), end, of, heading_only=True)  # "ten thousand lb" as a unit
            if not re.search(r"(?:[(\[]|\bin|\bof|\bby)\s*$", before[:counted.start()], re.I) \
                    or re.search(r"\b(?:over|about|several|few|many)\s*-?\s*$", before, re.I):
                return None  # "one hundred gallons", "over a million"
            start, factor = counted.start(), factor if re.match(r"(?:one|a)\b", counted.group(0), re.I) else None
        if beside_unit is None and beside is None and not _speaks_of_figures(text, before, after, word):
            return None
    elif kind == "zeros":
        if re.match(r"\s+(?:are\s+)?omitted\b", after, re.I):
            return Mark(factor, start, end)
        if not token.group("zerosmany") and beside_unit is None and not bracketed:
            return None  # a reading or a number of zeros
        if bracketed and not token.group("zerosmany") and beside_unit is None and not _RELEVANT.search(before) \
                and re.search(r"[a-z]", before, re.I) and not _REACHES.search(text):
            return None  # "Dept (000)"
        if re.match(r"\s*[)\]]?\s*\d", after) and not (bracketed and (_RELEVANT.search(before) or of)):
            return None  # "(000) 555-0100"
    if kind != "word" and beside_unit is None and _about_another_noun(text, after):
        return None
    if beside is None:
        following = _FIGURE_AFTER.match(after)
        if following is not None and not _YEAR.fullmatch(following.group("n")) and not _DATE.match(after.lstrip(" :)=-")):
            beside = following.group("n")

    unit_end = end + ahead.end(1) if ahead else end
    phrase = text[start:unit_end].lower()
    named = fuel_units.canonical_unit(phrase, thermal=thermal) if ahead is not None else None
    defined = _DEFINES.search(before)
    if named is not None:
        factor = _of_named(named, of)
    natural = kind == "word" and of in ("scf", "Btu")
    if natural and phrase.startswith("hundred"):
        factor = 100
    made = Mark(factor, start, end, of, beside=beside, name=named is not None)
    other = [u for m in _A_UNIT.finditer(text) if not start <= m.start() < unit_end and (u := _unit_of(m.group(0))) and u != of]
    if ahead is not None and any(_same_kind(of, u) for u in other):
        # "Mcf (in thousands of cubic feet)" says what the unit is; "MMBtu (in thousands of Btu)" cannot be both
        says = any(made.restates(u) for u in other)
        return replace(made, factor=factor if says else None, of=of if says else None, name=True, defines=says)
    return replace(made, defines=defined is not None and ahead is not None and made.restates(_unit_of(defined.group(1))),
                   natural=natural)


def _same_kind(a: str | None, b: str | None) -> bool:
    return a is not None and b is not None and fuel_units.dimension_of(a) == fuel_units.dimension_of(b)


def _of_named(named: str, of: str | None) -> int | None:
    """How many of ``of`` one of a unit's own is: "M lb" is 1,000 lb."""

    try:
        return round(fuel_units.convert_exact(1, named, of)) if of is not None else None
    except fuel_units.UnitError:
        return None


def _speaks_of_figures(text: str, before: str, after: str, word: str) -> bool:
    """Whether "thousands" with no unit beside it is about figures ("in thousands", "(thousands)"), not "thousands of
    homes" or "save thousands"."""

    if _about_another_noun(text, after):
        return False
    if re.search(r"(?:[(\[,:\-]|\b(?:in|as|by|to|nearest|of|are|is))\s*(?:the\s+)?(?:nearest\s+)?$", before, re.I) or not before.strip():
        return True
    return re.search(rf"(?:{_USED}|{_FUEL}|\b(?:figures?|amounts?|values?|numbers|quantities))\s*$", before, re.I) is not None


def _about_another_noun(text: str, after: str) -> bool:
    """"'000 customers", "thousands of homes", "Thousand Oaks": of a thing that is no unit, fuel or use."""

    following = None if _EXCEPT.match(after.lstrip()) or re.match(r"\s*(?:thousand|million|hundred)", after, re.I) else re.match(r"\s*(?P<of>of\s+)?(?:the\s+)?(?P<noun>[a-z][\w&'.\-]*(?:\s+[a-z][\w&'.\-]*)?)", after, re.I)
    if following is None:
        return False
    noun = following.group("noun")
    if noun.split()[0].lower().strip(".") in _JOINING or _RELEVANT.match(noun) or _MONEY_AFTER.match(after):
        return False
    # an unknown word in a text that names a unit or a fuel is no proof of another subject
    return _OTHER_SUBJECT.match(noun) is not None or _RELEVANT.search(text) is None or following.group("of") is not None


def _plain_thousand(text: str, start: int, end: int, factor: int | None, of: str | None, ahead: re.Match[str] | None,
                    beside: str | None, before: str, after: str) -> Mark | None:
    """A plain "1,000" is a quantity unless what stands around it says it multiplies."""

    hundred = factor == 100
    if re.match(r" '?000(?:'?s)?(?![\w.,])", after):
        return None  # "1,000 000 therms": the figure of the mark after it
    if re.search(r"\bscale(?: factor)?\s*[:=(]?\s*$", before, re.I) and not ahead:
        return Mark(None, start, end, of)  # "Scale: 1,000"
    used = re.search(rf"(?:{_USED}|\btotal|\bsteam|(?P<fuel>{_FUEL}))[\s,\-]*(?P<open>[(\[]\s*(?:in\s+|x\s*)?)?$", before, re.I)
    if used is not None and not hundred and _A_SIZE.search(before) is None:
        rest = after[ahead.end(1):] if ahead else after
        closed = re.match(r"\s*[)\]]\s*[:=\-]?\s*", rest) if used.group("open") else re.match(r"\s*[:=]\s*", rest) if ahead else None
        figure = re.match(rf"({_FIGURE})(?![\w/\-]|[.,]\d)", rest[closed.end():]) if closed else None
        if closed is not None and figure is not None and not _DATE.match(rest[closed.end():]):
            # "Steam used (1,000 lbs): 410"; "Usage, 1,000 therms: 1,250" is less plain
            plain = used.group("open") is not None and used.group("fuel") is None
            return Mark(factor if plain else None, start, end, of, beside=figure.group(1))
    times = re.search(r"(?:(?<![a-z])x|\*|\btimes|\bby)\s*$", before, re.I)
    mark = Mark(None if hundred and times else factor, start, end, of)
    if times is not None:
        led = before[:times.start()]
        factor = mark.factor
        if re.search(r"\b(?:mult(?:iplier)?|constant|ratio|factor)(?![a-z])", led, re.I):
            return None  # a meter's own multiplier, already in the usage a bill prints
        number = re.search(rf"(?<![\w.,/\-])({_FIGURE})\s*$", led)
        if not ahead and not after.strip(" .)") and (_TITLE.search(led) or (number is not None and _YEAR.fullmatch(number.group(1)))):
            return replace(mark, factor=None)  # "Gas statement 2025 x 1,000"
        if number is not None:  # "12 x 1000 therms"; "5 x 1,000 lb bags" is five bags
            if ahead is None:
                return replace(mark, factor=None, beside=number.group(1), weak=True)
            return replace(mark, factor=None, beside=number.group(1)) if of is not None and fuel_units.dimension_of(
                of) == fuel_units.ENERGY else None
        if of is None and not _RELEVANT.search(led) and not _REACHES.search(led) and not re.search(r"multipl|[(\[]\s*$|^\s*$", led, re.I):
            return None
        if re.search(rf"{_MONEY}|\b(?:at|rate|price)\b", after, re.I):
            factor = None  # "12 kWh x 1000 at $0.11": the figure's, or the price's
        return replace(mark, factor=factor, beside=beside)
    if hundred and ahead is None:
        return None
    if re.search(r"(?:\bin|\b(?:units?|multiples|lots) of)\s*[(\[]?$", before.rstrip(), re.I):
        return mark if re.match(r"\s*(?:$|[)\].,;])", after) or (ahead and re.match(r"\s*(?:$|[)\].,;])", after[ahead.end():])) else None
    labelled = re.search(rf"(?:{_USED}|steam|total)\b[^\d]{{0,12}}(?<![\w.,/\-])({_FIGURE})\s*$", before, re.I)
    labelled = labelled or re.match(rf"\s*({_FIGURE})\s*$", before)
    if labelled is not None and factor is None and "." not in labelled.group(1) and len(_of_figure(labelled.group(1)).split(".")[0]) < 3:
        labelled = None  # "Gas used Jan 31 10,000 therms" is a reading of 10,000
    if labelled is not None and ahead is not None and (not _THIS_YEAR.fullmatch(labelled.group(1)) or not before[:labelled.start(1)].strip()):
        return replace(mark, factor=None, beside=labelled.group(1))  # "Steam used 410 1,000 lbs"
    rest = after[ahead.end(1):] if ahead else after
    opened = re.search(r"[(\[]\s*$", before) is not None
    if (opened and re.match(r"\s*[)\]]", rest)) or (not before.strip() and ahead is not None and not rest.strip(" .")):
        return replace(mark, heading_only=True)
    return None


def _letter(text: str, token: re.Match[str], kind: str, factor: int | None, of: str | None, ahead: re.Match[str] | None,
            beside: str | None, bracketed: bool, before: str, after: str, thermal: bool) -> Mark | None:
    """"k therms", "MM gal", "(k)", "kgal", "1,250k": a letter that stands for thousands or millions."""

    start, end = token.span()
    letter = token.group(kind).strip()
    if kind == "suffix":
        number = re.search(rf"(?<![\w.,/\-])({_FIGURE})$", before)
        if number is None or letter == "m":
            return None
        start += len(token.group(kind)) - len(token.group(kind).lstrip())
        if ahead is None:
            led, follows = before[:number.start()], re.match(r"\s*([a-z][\w&'.\-]*)", after, re.I)
            if re.match(r"0\d", number.group(1)) or not _LED_BY_AMOUNT.search(led) or (
                    follows is not None and follows.group(1).lower() not in _JOINING and not _RELEVANT.match(follows.group(1))):
                return None  # "0044521M", "Plant 12K", "12K Mill Road": a number or a name of its own
            return Mark(factor, start, end, beside=number.group(1), weak=True)
        beside = number.group(1)
    if ahead is not None:
        phrase = text[start:end + ahead.end(1)].lower()
        named = fuel_units.canonical_unit(phrase, thermal=thermal)
        if named is not None:  # "MM Btu", and "M lb" of steam: a unit of its own
            return Mark(_of_named(named, of), start, end, of, beside=beside, name=True, natural=of in ("scf", "Btu"))
        if kind == "suffix":
            return Mark(factor, start, end, of, beside=beside)
        if letter.lower() in ("k", "m") and len(letter) == 1 and kind == "letter" and _IDENTIFIES.search(before):
            return None  # "Building K gallons"
        if ahead.group(1) in ("l", "L") and not (beside or bracketed or re.search(r"[(\[]\s*$", before) or not before.strip()):
            return None
        return Mark(factor, start, end, of, beside=beside,
                    heading_only=ahead.group(1) in ("l", "L") and not beside and not before.strip())
    who = _IDENTIFIES.search(before.rstrip(" ([,"))  # "Gas rate (M)", "Meter (K)"; not "Unit (k)"
    if bracketed and _RELEVANT.search(before) and not _a_name(before) and (who is None or who.group(0).lower().startswith("unit")):
        return Mark(factor, start, end, of, beside=beside)
    return None


def _a_name(before: str) -> bool:
    """Whether the words before a bracketed letter are a name that only holds a fuel word ("Electric Shop (MM)")."""

    words = re.findall(r"[A-Za-z][\w&'.\-]*", before)
    return len(words) > 1 and _USED_ONLY.search(before) is None and not _RELEVANT.search(words[-1]) \
        and all(w[0].isupper() and w.lower() not in _JOINING for w in words) and not _AMOUNT_RE.search(words[-1])


def without(printed: str, marks: Sequence[Mark]) -> str:
    """``printed`` without these marks: "Usage ('000 therms)" is "Usage (therms)"."""

    text = printed
    for mark in sorted(marks, key=lambda m: -m.start):
        if mark.name:
            continue
        head, tail = text[:mark.start], text[mark.end:]
        head = re.sub(r"(?:\b(?:in|as|by|times)|(?<![A-Za-z])[x\u00d7]|\*|/)\s*$", "", head, flags=re.I)
        tail = re.sub(r"^[\s\-]*of\b", "", tail, flags=re.I)
        text = f"{head} {tail}"
    text = re.sub(r"[(\[][\s,;:/\-]*[)\]]", " ", text)
    text = re.sub(r"([(\[])[\s,;:]+", r"\1", text)
    text = re.sub(r"[\s,;:\-]+([)\]])", r"\1", text)
    return " ".join(re.sub(r"[\s,;\-]+$", "", text).split())


# Units that carry a multiplier of their own: a mark beside one that may just be saying it again ("Mcf (000s)", "MMBtu
# (millions)") never multiplies. "Usage (000)" over CCF or MMBtu can only be thousands of them.
SAID_BY_THE_UNIT = {"ccf": 100, "Mcf": 1000, "MMcf": 10**6, "MMBtu": 10**6, "kBtu": 1000, "klb": 1000}


def settle(own: Iterable[Mark], loose: Iterable[Mark], unit: str | None) -> int | None:
    """What a figure is multiplied by: 1 with no mark, a mark's multiplier when it is the only one and plainly this
    figure's, else None (the printed figure waits for a person). ``own``: the marks on its cell, unit, label or column;
    ``loose``: every other one that may be meant for it."""

    mine = [m for m in own if not m.restates(unit)]
    named = {m.factor for m in own if m.restates(unit) and not m.natural and not m.defines}  # "k lbs" under "All in 000s"
    others = [m for m in loose if not m.restates(unit) and (mine or m.weak or m.factor not in named)]
    if not mine and not others:
        return 1
    if len(mine) != 1 or unit is None or any(m.factor != mine[0].factor or m.weak for m in others):
        return None  # a note that only says the same again ("All values in thousands" over "Usage (000 therms)") is no doubt
    mark = mine[0]
    if mark.factor is None or mark.of not in (None, unit) or mark.factor == SAID_BY_THE_UNIT.get(unit):
        return None
    return mark.factor


_EXCEPT = re.compile(r"\b(?:except(?:ing|ion)?(?: (?:for|of))?|exclud(?:es|ing)|excl\.?|other than|apart from|but not|not including)\b", re.I)
_CLAUSE = re.compile(r"[.;!?](?=\s)|\n|\s[|/]\s")
_GENERIC = re.compile(r"figures?|amounts?|quantities|values?|numbers|volumes|everything|data|else|rest|others?", re.I)
_FILLER = re.compile(r"\b(?:in|as|by|to|are|is|were|was|all|the|a|of|shown|stated|reported|expressed|presented|given|rounded|nearest|listed|x)\b", re.I)


def about_other(text: str, start: int, end: int) -> bool:
    """Whether the scale printed at ``start`` to ``end`` is plainly of money, people or another count. Judged on the
    words the scale itself belongs to, those right before it in its own clause or right after it: "Revenue in
    thousands" is, "Amounts in thousands, except customers" and "For our customers. All numbers in thousands" are not."""

    low = text.translate(_PLAIN)
    tail = re.match(r"\W*(?:of\s+)?(?:the\s+|u\.?s\.?\s+)?(?P<first>[a-z][\w'\-]*)?(?:\s+(?P<next>[a-z][\w'\-]*))?", low[end:], re.I)
    if _MONEY_AFTER.match(low[end:]) or re.match(rf"\s*[,(\[]+\s*(?:in\s+)?{_MONEY}", low[end:], re.I):
        return True
    if tail is not None and tail.group("first") and tail.group("first").lower() not in _JOINING and not re.match(r"\s*[),;.]", low[end:]) \
            and not _EXCEPT.match(tail.group("first")):
        words = [w for w in (tail.group("first"), tail.group("next")) if w]
        if _OTHER_SUBJECT.search(" ".join(words)) and not _RELEVANT.search(" ".join(words)):
            return True
        if _RELEVANT.match(words[0]) and words[0].lower() != "pounds":  # "Turnover in thousands of pounds" is money
            return False
    head = _CLAUSE.split(low[:start])[-1]
    head = re.sub(r"[,(]\s*(?:incl(?:uding|\.)?|such as|like|e\.g\.)\b[^,)]*(?:[,)]|$)", " ", head, flags=re.I)
    head = re.sub(rf"(?:{_EXCEPT.pattern})[^,)]*(?:[,)]|$)", " ", head, flags=re.I)  # "Figures, except prices, are in thousands"
    subject = ""
    for part in reversed(re.split(r",|:| - ", head)):
        subject = f"{part} {subject}"
        if re.search(r"[a-z]{2}", _FILLER.sub(" ", part), re.I):
            break
    if _OTHER_SUBJECT.search(subject) is None:
        return False
    words = re.findall(r"[a-z$\u20ac\u00a3][\w'\-]*", _FILLER.sub(" ", subject), re.I)
    if len(words) > 1 and _GENERIC.fullmatch(words[-1]) and not _OTHER_SUBJECT.search(words[-2]):
        return False  # "Customers should note that values are in thousands"; "Revenue figures" are revenue
    fuel_only = _RELEVANT.search(subject) is not None and _USED_ONLY.search(subject) is None
    return _RELEVANT.search(subject) is None or (fuel_only and bool(words) and _OTHER_SUBJECT.search(words[-1]) is not None)


def of_figures(text: str, marks: Sequence[Mark]) -> list[Mark]:
    """The marks that may be meant for an amount of fuel or energy: all but those plainly about something else."""

    return [m for m in marks if not about_other(text, m.start, m.end)]


def grid_marks(texts: Iterable[str]) -> list[Mark]:
    """The marks of a heading or unit cell of a workbook, where a plain "1,000" is a multiplier."""

    return [m for text in texts for m in marks_in(text) if not m.weak and not m.defines]


def beside_units(text: str) -> str:
    """What a heading says beside its marks, its units and the words of use ("(000 gal)" says nothing more)."""

    return _RELEVANT.sub(" ", without(text, [replace(m, name=False) for m in marks_in(text)]))


def without_zeros(text: str) -> str:
    """A heading without the "000" of a mark that is not about its figures ("Cost ($000)", "Rate per kWh x 1000"): no figure."""

    return re.sub(r"(?<![\w.,\-])'?000'?s?(?![\w\-]|[.,]\d)|(?<![a-z0-9])[x*]\s?1[, ]?000(?:[, ]?000)?(?![\w\-]|[.,]\d)", " ",
                  text.translate(_PLAIN), flags=re.I) if "000" in text else text


def reaches(text: str) -> bool:
    """Whether a text speaks of a whole table ("All figures ...")."""

    return _REACHES.search(text) is not None


def note_reaches(text: str, thermal: bool = False) -> list[Mark]:
    """The marks of a line of text that may speak of figures printed elsewhere."""

    return of_figures(text, [m for m in marks_in(text, thermal) if not m.weak and not m.heading_only and not m.defines and m.beside is None])


def sheet_marks(name: str, thermal: bool = False) -> list[Mark]:
    """The marks of a sheet's name ("Gas (000s)", "Usage in thousands"), which speak of all its figures."""

    if not QUICK.search(name):
        return []
    lead = len("Usage ")
    return [m for m in marks_in(f"Usage {name}", thermal)
            if not m.weak and not m.defines and not about_other(name, max(m.start - lead, 0), m.end - lead)]


# --- a document's rows ---------------------------------------------------------------------------------------------
@dataclass
class _Line:
    """A row as printed, kept beside the row the readers get."""

    row: Any
    cells: list[Any]  # copies with the printed text
    marks: list[list[Mark]]
    plain: list[str]
    label: bool = False
    head: int | None = None  # the nearest row of headings above
    kept: dict[int, list[Mark]] = field(default_factory=dict)  # a cell that is no amount: it keeps its text, and its
    #                                                            marks count only when a figure is read from that cell


@dataclass
class Scales:
    """The marks of one document, and which of them could be meant for a figure."""

    thermal: bool
    assign: Callable[[Any, Sequence[Any]], dict[int, Any]]
    lines: list[_Line] = field(default_factory=list)
    notes: list[tuple[str | None, Mark]] = field(default_factory=list)  # (sheet, or None: every sheet; mark)
    figure_columns: set[tuple[int, int]] = field(default_factory=set)  # (head, column) of figures printed with a mark
    unit_columns: dict[int, set[int]] = field(default_factory=dict)  # head -> columns of units printed with a mark
    at: dict[tuple[Any, ...], tuple[int, int]] = field(default_factory=dict)  # a cell's place -> its line and number
    own_figures: dict[str, set[int]] = field(default_factory=dict)  # a figure printed with a mark -> the lines it is on
    _stacks: dict[int, list[int]] = field(default_factory=dict)

    def stack(self, head: int) -> list[int]:
        """The rows of headings from ``head`` up, nearest first."""

        if head not in self._stacks:
            found = [head]
            while len(found) < 4 and found[-1] > 0:
                up = self.lines[found[-1] - 1]
                if not up.label or up.row.sheet != self.lines[head].row.sheet or up.row.page != self.lines[head].row.page:
                    break
                found.append(found[-1] - 1)
            self._stacks[head] = found
        return self._stacks[head]

    def _place(self, line: _Line, cell: Any) -> int | None:
        found = self.at.get(_where(cell))
        return found[1] if found is not None and self.lines[found[0]] is line else None

    def _column(self, line: _Line, cell: Any, cells: Sequence[Any]) -> int | None:
        return next((n for n, c in self.assign(_Cells(line.cells), cells).items() if _same_place(c, cell)), None)

    def unit_beside(self, at: int, cell: Any, is_unit: Callable[[str], bool]) -> Any:
        """The one cell of a figure's line that is a unit under a heading "Unit", where the figure's own heading is
        scaled: a fleet reader takes "Unit" for the vehicle's number and leaves the figure without its unit."""

        line = self.lines[at]
        if line.head is None:
            return None
        head = self.lines[line.head]
        column = self._column(line, cell, head.cells)
        if column is None or not head.marks[column]:
            return None
        found = [c for c in line.cells if not _same_place(c, cell) and is_unit(c.text)]
        over = self._column(line, found[0], head.cells) if len(found) == 1 else None
        return found[0] if over is not None and re.fullmatch(r"units?|uom|units? of measure", _key(head.plain[over])) else None

    def of(self, at: int, cell: Any, others: Sequence[Any], heading: str | None, figure: str | None,
           unit: str | None) -> tuple[list[Mark], list[Mark]]:
        """(the marks on a figure, every other mark that may be meant for it). ``at``: its line; ``others``: its unit and label cells; ``heading``: the heading it was read under."""

        line = self.lines[at]
        own: list[Mark] = []
        loose: list[Mark] = []
        taken: set[int] = set()

        def take(marks: Sequence[Mark], into: list[Mark]) -> None:
            for mark in marks:
                if id(mark) not in taken and not mark.defines:
                    taken.add(id(mark))
                    into.append(mark)

        mine = self._place(line, cell) if cell is not None else None
        if mine is not None:
            figures = [f for f in re.findall(_FIGURE, line.plain[mine])]
            for mark in [*line.marks[mine], *line.kept.get(mine, ())]:
                if mark.beside is not None and figure is not None and _of_figure(mark.beside) != figure:
                    continue  # another figure of the same line
                clear = mark.beside is not None or len(figures) <= 1
                take([mark if clear else replace(mark, factor=None)], own)
                taken.add(id(mark))
        for other in others:
            if other is not None and (found := self.at.get(_where(other))) is not None:
                one = self.lines[found[0]]
                take([m for m in one.marks[found[1]] if not m.weak and (m.beside is None or _of_figure(m.beside) == figure)], own)
        for n, marks in enumerate(line.marks):
            if n == mine or not marks:
                continue
            strong = [m for m in marks if not m.weak and (m.beside is None or _of_figure(m.beside) == figure)]
            bare = not _RELEVANT.sub(" ", line.plain[n]).strip(" ().")
            named = any(m.of == unit for m in strong)
            if bare or (named and mine is not None and n < mine):
                take(strong, own)  # its unit cell, or the words at the start of its line
            else:
                take(strong if named else of_figures(line.cells[n].text, strong), loose)
        self._from_headings(line, cell, mine, heading, take, own, loose)
        for sheet, mark in self.notes:
            if sheet is not None and sheet != line.row.sheet:
                continue
            if mark.natural and mark.of != unit:
                continue  # "measured in hundred cubic feet and billed in therms"
            take([mark], loose)
        if not own and not loose and figure is not None:
            if self.own_figures.get(figure, set()) - {at}:
                loose.append(Mark(None, 0, 0))  # the same figure is said in thousands on another line
        return own, loose

    def factor_by_note(self, at: int, own: Sequence[Mark], loose: Sequence[Mark], unit: str) -> int | None:
        """What a figure would be multiplied by if the note above its table is meant for it: its own mark says the same,
        or it has none."""

        mine = [m for m in own if not m.restates(unit)]
        others = {m.factor for m in loose if not m.restates(unit)}
        if mine:
            factor = settle(mine, (), unit)
            return factor if factor is not None and others <= {factor} else None
        note = self.note_above(at, unit)
        return None if note is None or note.restates(unit) else note.factor

    def note_above(self, at: int, figure_unit: str | None) -> Mark | None:
        """The one mark of the nearest note above the table of line ``at``, with no other table between them."""

        line = self.lines[at]
        alone = len(line.cells) == 1 and _speaks_for_itself(line.plain[0])
        top = min(self.stack(line.head)) if line.head is not None and not alone else at
        for n in range(top - 1, max(top - 13, -1), -1):
            above = self.lines[n]
            says = any(marks and _REACHES.search(c.text) for c, marks in zip(above.cells, above.marks, strict=True))
            if above.row.sheet != line.row.sheet or above.row.page != line.row.page or (above.label and not says) or any(
                    _PURE.fullmatch(t) for t in above.plain if len(above.plain) > 1):
                return None
            found = [m for c, marks in zip(above.cells, above.marks, strict=True)
                     for m in of_figures(c.text, [m for m in marks if not m.weak and not m.defines and not m.heading_only])]
            if found:
                text = " ".join(c.text for c in above.cells)
                fits = len(found) == 1 and found[0].of in (None, figure_unit) and (found[0].of or _USED_RE.search(text)) \
                    and re.search(r"\breadings?\b|\brates?\b|\bper\b", text, re.I) is None
                return found[0] if fits else None
        return None

    def printed(self, at: int) -> tuple[str, ...]:
        """The words of line ``at`` as printed, when it holds a mark."""

        line = self.lines[at]
        return tuple(" ".join(c.text.split()).lower() for c in line.cells) if any(line.marks) else ()

    def as_printed(self, at: int, text: str) -> str:
        """``text``, taken from line ``at`` and its headings without their marks, in the document's own words."""

        line = self.lines[at]
        for one in [line, *(self.lines[n] for n in (self.stack(line.head) if line.head is not None else ()))]:
            if not any(one.marks):
                continue
            plain, printed = ("  ".join(t for t in texts if t) for texts in (one.plain, [c.text for c in one.cells]))
            if plain and plain in text:
                text = text.replace(plain, printed, 1)
                continue
            for n, marks in enumerate(one.marks):
                if marks and one.plain[n] and one.cells[n].text not in text:
                    text = re.sub(rf"(?<!\w){re.escape(one.plain[n])}(?!\w)", lambda _, t=one.cells[n].text: t, text, count=1)  # type: ignore[misc]
        return text

    def _from_headings(self, line: _Line, cell: Any, mine: int | None, heading: str | None, take: Any,
                       own: list[Mark], loose: list[Mark]) -> None:
        if line.head is None:
            return
        stack = self.stack(line.head)
        low = self.lines[stack[0]]
        named = [n for n, text in enumerate(low.plain) if heading and _key(text) == _key(heading)]
        column = named[0] if len(named) == 1 else self._column(line, cell, low.cells) if cell is not None and mine is not None else None
        labelled = len(line.cells) == 1 and mine is not None and len(low.cells) > 1 and _speaks_for_itself(line.plain[mine])
        for depth, n in enumerate(stack):
            one = self.lines[n]
            places = {c: p for p, cell_ in enumerate(one.cells) for c in [p if depth == 0 else self._under(one, cell_, low)]
                      if c is not None}
            for c, p in places.items():
                marks = of_figures(one.cells[p].text, [m for m in one.marks[p] if not m.weak])
                if not marks:
                    continue
                if column is None or labelled:
                    take(marks, loose)
                elif c == column or (depth == 0 and _key(one.plain[p]) in _UNIT_HEADS):
                    take(marks, own)
                elif not depth and not one.plain[p]:
                    take(marks, loose)  # "x 1,000" in a heading cell of its own beside this one's
                elif depth and c < column and not any(c < other <= column for other in places):
                    take(marks, loose)  # a heading that may run over several columns
                elif _REACHES.search(one.plain[p]):
                    take(marks, loose)
            for p in range(len(one.cells)):
                if depth and p not in places.values():
                    take(of_figures(one.cells[p].text, [m for m in one.marks[p] if not m.weak]), loose)
        if column is None:
            return
        if (line.head, column) in self.figure_columns and mine is not None and not line.marks[mine] and not re.search(_UNIT, line.plain[mine], re.I):
            loose.append(Mark(None, 0, 0))  # "1,250 (000s)" on another row of this column, and nothing on this one
        if (units := self.unit_columns.get(line.head)) and units - self.assign(_Cells(line.cells), low.cells).keys():
            loose.append(Mark(None, 0, 0))  # a unit cell left blank under one that says thousands

    def _under(self, one: _Line, cell: Any, low: _Line) -> int | None:
        return next((n for n, c in self.assign(_Cells(one.cells), low.cells).items() if c is cell), None)

    def speaks(self) -> bool:
        """Whether any mark of the document may be meant for a figure it prints."""

        return bool(self.notes) or any(not m.defines and not m.weak for line in self.lines for marks in line.marks for m in marks)


@dataclass
class _Cells:
    cells: list[Any]


def _speaks_for_itself(text: str) -> bool:
    """Whether a line says what its figure is ("Steam consumption (lb): 2,310"): no column above it is its heading."""

    return _PURE.fullmatch(text) is None and _WITH_UNIT.fullmatch(text) is None and re.search(rf"[a-z]{{3}}.*{_FIGURE}", text, re.I) is not None


def _key(text: str) -> str:
    return " ".join(text.split()).strip(" :#.").lower()


def _where(cell: Any) -> tuple[Any, ...]:
    return cell.order, cell.column, cell.part, cell.page, cell.left


def _same_place(a: Any, b: Any) -> bool:
    return a is b or _where(a) == _where(b)


def _is_note(cells: Sequence[Any]) -> bool:
    """"Note | Usage is in thousands": a note, whatever cells it is in, never a row of headings."""

    filled = [c.text for c in cells if c.text.strip()]
    return len(filled) == 2 and len(filled[1].split()) > 2 and re.fullmatch(
        r"(?:foot)?notes?|n\.?b\.?|remarks?|comments?|important", _key(filled[0])) is not None


def _is_label(plain: Sequence[str]) -> bool:
    """A row of headings: two or more texts, none of them a figure, a figure with its unit or a date."""

    filled = [t for t in plain if t.strip()]
    return len(filled) > 1 and not any(
        (_PURE.fullmatch(t) and not _YEAR.fullmatch(t)) or _WITH_UNIT.fullmatch(t) or _DATE.search(t) for t in filled)


def reading_rows(rows: list[Any], assign: Callable[[Any, Sequence[Any]], dict[int, Any]], thermal: bool = False) -> list[Any]:
    """The rows a reader reads: the same ones when the document has no mark, else without its marks, each row knowing the
    marks of its document (``row.scales``)."""

    if not any(QUICK.search(c.text) for r in rows for c in r.cells) and not any(r.sheet and QUICK.search(r.sheet) for r in rows[:1]):
        sheets = {r.sheet for r in rows if r.sheet}
        if not any(QUICK.search(s) for s in sheets):
            return rows
    seen: dict[str, list[Mark]] = {}

    def of(text: str) -> list[Mark]:
        if text not in seen:
            seen[text] = marks_in(text, thermal)
        return [copy(m) for m in seen[text]]  # each place its own, told apart by identity

    scales = Scales(thermal, assign)
    for row in rows:
        scales.lines.append(_Line(row, [copy(c) for c in row.cells], [of(c.text) for c in row.cells], []))
    sheets = {str(r.sheet) for r in rows if r.sheet}
    named = [(s, m) for s in sorted(sheets) for m in sheet_marks(s, thermal)]
    if not named and not any(marks for line in scales.lines for marks in line.marks):
        return rows
    scales.at = {_where(c): (at, n) for at, line in enumerate(scales.lines) for n, c in enumerate(line.cells)}
    _find_headings(scales)
    with_figures = {line.row.sheet for line in scales.lines if not line.label and len(line.cells) > 1 and any(
        _PURE.fullmatch(t) for t in line.plain)}
    scales.notes += named
    headed = {line.head for line in scales.lines if line.head is not None}
    stacked = {n for head in headed for n in scales.stack(head or 0)} if headed else set()
    for at, line in enumerate(scales.lines):
        if any(line.marks):
            _place_marks(scales, at, line, at in stacked, with_figures)
    return _stripped(rows, scales, stacked)


def _find_headings(scales: Scales) -> None:
    """Which rows are headings, and the nearest one above each other row. A plain "1,000 therms" counts only in one, or
    under a heading that says its column is the unit."""

    head: int | None = None
    lines = scales.lines
    for at, line in enumerate(lines):
        plain = [without(c.text, m) for c, m in zip(line.cells, line.marks, strict=True)]
        if head is not None and lines[head].row.sheet != line.row.sheet:
            head = None
        note = _is_note(line.cells)
        line.label = not note and _is_label(plain)
        for n in [n for n, marks in enumerate(line.marks) if marks and _is_no_amount(scales, at, n, head)]:
            line.kept[n], line.marks[n], plain[n] = line.marks[n], [], line.cells[n].text
        sizes = [n for n, marks in enumerate(line.marks) if any(m.heading_only for m in marks)]
        for n in sizes:
            whole = not re.search(r"[(\[]", line.cells[n].text)
            if line.label and whole:  # "1,000 gal" alone: a heading only at the top of a table, over a figure
                below = lines[at + 1] if at + 1 < len(lines) else None
                # a number with no unit beside it is never one: "M-2 | On-Peak | 1,000" is a reading of 1,000
                fits = bool(plain[n].strip()) and len(plain) >= 3 and (at == 0 or not lines[at - 1].label) and below is not None and below.row.sheet == line.row.sheet \
                    and any(c is not None and _PURE.fullmatch(c.text) for k, c in scales.assign(_Cells(below.cells), line.cells).items() if k == n)
            elif line.label:
                fits = True
            elif whole:
                fits = _under_a_unit_heading(scales, line, n, head) or (
                    any(m.factor is not None for m in line.marks[n]) and _after_a_labelled_figure(plain, n, head))
            else:
                fits = re.search(rf"{_USED}\W*$", line.cells[n].text.split("(")[0], re.I) is not None and not _A_SIZE.search(
                    line.cells[n].text) and any(_PURE.fullmatch(t) for k, t in enumerate(plain) if k != n)
            if len(line.cells) == 1 and not line.label:  # "(1,000 gal)" or "000" in a row of its own, over or under headings
                near = [lines[k] for k in (at - 1, at + 1) if 0 <= k < len(lines)]
                fits = fits or any(k.row.sheet == line.row.sheet and _is_label(
                    [without(c.text, m) for c, m in zip(k.cells, k.marks, strict=True)]) for k in near)
            if len(line.cells) == 2 and re.fullmatch(r"scale(?: factor)?|units?|figures|amounts", _key(line.cells[1 - n].text)):
                fits = True  # "Scale | 1,000"
            # "Usage | 410 | 1,000 therms" may be two figures; "1,000 lbs" is how the steam trade prints its own unit
            trade = scales.thermal and all(m.of == "lb" and m.factor == 1000 for m in line.marks[n])
            unclear = fits and whole and not trade and not line.label and not _under_a_unit_heading(scales, line, n, head)
            line.marks[n] = [replace(m, heading_only=False, factor=None if unclear else m.factor) if m.heading_only else m
                             for m in line.marks[n] if fits or not m.heading_only]
        line.plain = [without(c.text, m) for c, m in zip(line.cells, line.marks, strict=True)]
        line.label = not note and _is_label(line.plain)
        if line.label:
            head = at
        else:
            line.head = head


def _is_no_amount(scales: Scales, at: int, n: int, head: int | None) -> bool:
    """Whether a cell holds a number, a name or a place ("44521K", "Plant 12K", "Boiler 10^6 Btu"), by the heading over
    it or the label beside or above it. Under a heading that says neither, only a figure with a letter is left as it is."""

    line = scales.lines[at]
    text = line.cells[n].text
    alone = not re.sub(r"[\W\d]+", "", _RELEVANT.sub(" ", without(text, line.marks[n]))) and not re.search(_FIGURE, without(text, line.marks[n]))
    if alone:
        return False  # "(000 therms)"
    says_use = _USED_ONLY.search(text.split("(")[0].split(":")[0]) is not None and not line.marks[n][0].weak and not _named_by(text)
    if head is not None and not line.label and len(line.cells) > 1:
        column = scales._column(line, line.cells[n], scales.lines[head].cells)
        if column is not None:
            over = scales.lines[head].plain[column]
            if _named_by(over):
                return True  # "Boiler 10^6 Btu" under "Site"
            return not says_use and all(m.weak for m in line.marks[n]) and bool(over.strip()) and not _RELEVANT.search(over) and not _AMOUNT_RE.search(over)
        elif all(m.weak for m in line.marks[n]):
            return True  # under no heading
    if says_use:
        return False  # "Usage ('000)"
    before = line.cells[n - 1].text if n else ""
    if n and _named_by(before) and (len(line.cells) == 2 or before.rstrip().endswith(":")) and not re.search(r"\d", before):
        return True
    if len(line.cells) == 1 and at:
        up = scales.lines[at - 1]
        return len(up.cells) == 1 and up.row.sheet == line.row.sheet and _LONE_LABEL.fullmatch(up.cells[0].text) is not None
    return False


def _named_by(label: str) -> bool:
    """Whether a heading or label is of a number, a name or a place, and of no amount ("Meter reading", "Site usage")."""

    return _IDENTIFIER_RE.search(label) is not None and _USED_ONLY.search(label) is None


def _under_a_unit_heading(scales: Scales, line: _Line, n: int, head: int | None) -> bool:
    if head is None:
        return False
    low = scales.lines[head]
    column = scales._column(line, line.cells[n], low.cells)
    return column is not None and _key(low.plain[column]) in _UNIT_HEADS


def _after_a_labelled_figure(plain: Sequence[str], n: int, head: int | None) -> bool:
    """"Steam used | 410 | 1,000 lbs" with no headings."""

    return head is None and n >= 2 and _PURE.fullmatch(plain[n - 1]) is not None and re.search(
        rf"\b(?:{_USED}|steam|total)\W*$", plain[n - 2], re.I) is not None


def _place_marks(scales: Scales, at: int, line: _Line, stacked: bool, with_figures: set[str | None]) -> None:
    """Where the marks of one row belong: to its own figures, to a column, or to no one place (a note)."""

    if stacked:
        return  # a heading's are its columns' (``_from_headings``)
    figures = [n for n, t in enumerate(line.plain) if _PURE.fullmatch(t)]
    for n, marks in enumerate(line.marks):
        strong = [m for m in marks if not m.weak and not m.defines]
        text = line.cells[n].text
        for mark in marks:
            if mark.beside is not None:
                scales.own_figures.setdefault(_of_figure(mark.beside), set()).add(at)
        whole = _PURE.fullmatch(line.plain[n]) is not None or _WITH_UNIT.fullmatch(line.plain[n]) is not None
        if line.head is not None and marks and len(line.cells) > 1:
            column = scales._column(line, line.cells[n], scales.lines[line.head].cells)
            bare = not _RELEVANT.sub(" ", line.plain[n]).strip(" ().")
            if column is not None and (whole or bare):
                if whole:
                    scales.figure_columns.add((line.head, column))
                else:
                    scales.unit_columns.setdefault(line.head, set()).add(column)
                continue
        loose = [m for m in strong if m.beside is None]
        if not loose:
            continue
        if figures and not _REACHES.search(text):
            for k in figures:
                scales.own_figures.setdefault(_of_figure(line.plain[k].strip("()$ ")), set()).add(at)
            continue  # the label or the unit of the figures on its own row
        loose = of_figures(text, loose)  # not those plainly of money or people
        sheet = line.row.sheet if line.row.sheet in with_figures else None
        scales.notes += [(sheet, m) for m in loose]


def _stripped(rows: list[Any], scales: Scales, stacked: set[int]) -> list[Any]:
    out: list[Any] = []
    for at, (row, line) in enumerate(zip(rows, scales.lines, strict=True)):
        row.scales = (scales, at)
        if any(line.marks):
            kept = []
            for cell, plain, marks in zip(row.cells, line.plain, line.marks, strict=True):
                if marks and not (len(line.cells) == 1 and (_REACHES.search(cell.text) or (  # a note stays as it is
                        at not in stacked and not re.search(r"\d", cell.text) and all(m.of is None for m in marks)))):
                    cell.text = plain
                if plain or not marks:
                    kept.append(cell)
            row.cells = kept
            if not kept:
                # a row of nothing but "(000s)": the row above is then right over the figures, as without it
                if out and out[-1].sheet == row.sheet and out[-1].sheet_row is not None and row.sheet_row == out[-1].sheet_row + 1:
                    out[-1].sheet_row = row.sheet_row
                continue
        out.append(row)
    for index, row in enumerate(out):
        row.index = index
    return out


def speaks(rows: Sequence[Any]) -> bool:
    """Whether any mark of the document may be meant for a figure it prints."""

    scales = next((row.scales[0] for row in rows if row.scales), None)
    return scales is not None and scales.speaks()
