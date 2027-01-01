"""The facts an answer states, checked one by one against the engagement's records. No I/O.

Beside its answer the model lists every fact the answer states: its kind, the ids it is about, the value, unit, period
and state, and the words of the answer it covers. Two checks, and an answer goes out only when both pass:

1. Each fact is true of the records and of the figures the lookups returned, found by id.
2. Every file name, request number, number, month, site and state word of the answer lies inside the words of a fact
   that is about the same thing.

What the text says is read from one short list of words (``STATE_WORDS`` and the few below it). Nothing here tries to
work out a sentence's grammar: what cannot be tied to a checked fact is not sent.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from backend.app.services import ask_claims, ask_fuels

KINDS = ("figure", "state", "count", "comparison", "sum", "missing", "none", "all", "only")
SETS = ("documents", "values", "requests", "exclusions", "facilities", "months")


# --- the records ----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Value:
    """One quantity a document holds."""

    number: Decimal | None
    unit: str = ""
    accepted: bool = False
    counted: bool = False
    months: frozenset[str] = frozenset()  # "2025-01"
    site: str = ""


@dataclass(frozen=True)
class DocState:
    name: str
    values: tuple[Value, ...] = ()
    fields: tuple[bool, ...] = ()  # every value read from it, quantities or not: accepted
    withdrawn: bool = False
    aside: bool = False  # left out by the reviewers' decisions, withdrawn included
    flagged: bool = False  # an unresolved possible duplicate or overlap on one of its records
    read: str = ""  # "", "halted", "partly_read" or "not_read"
    tags: frozenset[tuple[str, str]] = frozenset()  # category and fuel of the lines it is filed on
    sites: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Gap:
    """One quality check about missing months."""

    ref: str
    site: str
    tags: frozenset[tuple[str, str]]
    months: frozenset[str]


@dataclass
class Records:
    documents: dict[str, DocState] = field(default_factory=dict)  # "doc:ID"
    requests: dict[str, tuple[int | None, frozenset[str], str]] = field(default_factory=dict)  # "req:ID" -> number, states, title
    exclusions: dict[str, str] = field(default_factory=dict)  # "meth:KEY" -> "accepted" | "waiting"
    gaps: tuple[Gap, ...] = ()
    duplicate_checks: dict[str, frozenset[str]] = field(default_factory=dict)  # check ref -> its documents
    sites: tuple[str, ...] = ()
    months: frozenset[str] = frozenset()  # of the reporting period
    lines_left_out: frozenset[str] = frozenset()  # "line:KEY"
    approach_set: bool = True
    line_sites: dict[str, str] = field(default_factory=dict)  # "line:KEY" -> the one facility all its bills are of


def months_between(start: str, end: str) -> frozenset[str]:
    """The months "2025-01" to "2025-03" names, ends included."""

    a, b = _year_month(start), _year_month(end)
    if a is None or b is None or b < a:
        return frozenset()
    count = min((b[0] - a[0]) * 12 + b[1] - a[1], 35)
    return frozenset(f"{a[0] + (a[1] - 1 + n) // 12}-{(a[1] - 1 + n) % 12 + 1:02d}" for n in range(count + 1))


def _year_month(date: str) -> tuple[int, int] | None:
    date = date.strip()
    if iso := re.match(r"(\d{4})-(\d\d)", date):
        year, month = int(iso[1]), int(iso[2])
    elif us := re.match(r"(\d\d)/(?:\d\d/)?(\d{4}|\d\d)$", date):
        year, month = int(us[2]) % 100 + 2000, int(us[1])
    else:
        names = re.match(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{4})", date)
        if not names or names[1].lower() not in _MONTH_NUMBER:
            return None
        year, month = int(names[2]), _MONTH_NUMBER[names[1].lower()]
    return (year, month) if 1 <= month <= 12 else None


_MONTH_NUMBER = {m: n for n, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}


def period_of(text: str) -> frozenset[str]:
    """A fact's period: "2025-01", "2025-01..2025-03", "2025", or several of these with commas."""

    out: set[str] = set()
    for part in str(text or "").split(","):
        start, _, end = part.strip().partition("..")
        if re.fullmatch(r"(19|20)\d\d", start):
            out |= months_between(f"{start}-01", f"{end or start}-12")
        elif start:
            out |= months_between(start, end or start)
    return frozenset(out)


# --- the one list of state words ------------------------------------------------------------------------------
# Longest and negated forms come first: what one entry matches is not read again by a later one.

_NOT = r"(?:\bnot|\bnever|\bno\s+longer|n['’]t)\b(?:\s+(?:yet|been|being|currently|also|fully))*\s+"
STATE_WORDS: tuple[tuple[str, str], ...] = (
    ("no_evidence", r"\bno\s+evidence\b|\bno\s+(?:steam|heating|cooling)\b[^.;:]{0,20}?\bfound\b"),
    ("duplicate_not", r"\b(?:no|not)\b(?:\s+(?:been\s+|flagged\s+|marked\s+)?(?:as\s+)?(?:an?\s+)?)duplicates?\b"),
    ("duplicate", r"\bduplicat\w*|\bcount\w*\s+twice\b|\btwice\b|\boverlap\w*|\bdouble[\s-]count\w*"
                  r"|\bsame\s+(?:\d+\s+)?(?:\w+\s+){0,3}(?:bill|record|document)\b|\bcop(?:y|ies)\s+of\b|\bsame\s+dates?(?:\s+and\s+amounts?)?\b"),
    ("not_all_accepted", r"\bnot\s+(?:all|every)\b[^.,;:]{0,40}?\b(?:accepted|reviewed)\b"
                         r"|\bnot\s+(?:yet\s+)?(?:fully|entirely)\s+(?:accepted|reviewed)\b"),
    # only the word before: a percentage between it and "tolerance" is still a number to check
    ("within_tolerance", r"\bwithin\b(?=\s+(?:the\s+|its\s+)?(?:[\d.]+\s*%\s+|\w+\s+)?(?:tolerance|threshold|materiality|limit)\b)"),
    ("exceeds_tolerance", r"\b(?:exceed\w*|outside|above|over|beyond|breach\w*)"
                          r"(?=\s+(?:the\s+|its\s+)?(?:[\d.]+\s*%\s+|\w+\s+)?(?:tolerance|threshold|materiality|limit)\b)"),
    ("not_accepted", _NOT + r"(?:accepted|reviewed)\b|\bunaccepted\b|\byet\s+to\s+be\s+(?:accepted|reviewed)\b"),
    ("not_sent", _NOT + r"(?:sent|requested)(?:\s+(?:to\s+the\s+client|yet))?\b|\bunsent\b"),
    ("not_counted", _NOT + r"(?:count(?:ed|s)?|included|in\s+the\s+totals?|part\s+of\s+the\s+totals?)\b"
                    r"|\b(?:left\s+out|excluded)(?:\s+(?:of|from)\s+(?:the\s+)?(?:totals?|boundary|inventory))?\b"
                    ),
    ("not_entered", _NOT + r"(?:been\s+)?entered\b"),
    ("not_examined", _NOT + r"(?:been\s+)?examined\b"),
    ("not_set", _NOT + r"(?:been\s+)?set\b(?!\s+aside)"),
    ("incomplete", _NOT + r"(?:complete|final)\b|\bincomplete\b|\bprovisional\b"),
    ("not_read", _NOT + r"(?:be\s+)?read\b|\bunread(?:able)?\b|\bhalted\b|\bfailed\b|\brejected\b"),
    ("partly_read", r"\bpartly\s+read\b"),
    ("partly_accepted", r"\b(?:partly|partially)[\s-]+(?:accepted|reviewed)\b"),
    ("waiting", r"\b(?:waiting|pending|awaiting)(?:\s+(?:for\s+|on\s+)?(?:review|acceptance|accept))?\b(?!\s+(?:on|for)\s+the\s+client)"
                r"|\b(?:needs?|requires?)\s+(?:to\s+be\s+)?(?:review\w*|accept\w*)\b|\bto\s+(?:be\s+)?(?:review|accept)(?:ed)?\b"),
    ("requested", r"\b(?:waiting|pending)\s+(?:on|for)\s+the\s+client\b|\bawaiting\s+the\s+client\b|\bwith\s+the\s+client\b"
                  r"|\brequested\b"),
    ("sent", r"\bsent\b"),
    ("resolved", r"\bresolved\b|\bclosed\b|\banswered\b"),
    ("open", r"\bopen\b|\boutstanding\b|\bunresolved\b"),
    ("covered", r"\b(?:fully|completely|entirely)\s+covered\b|\bcovers?\s+(?:every|all)\b"),
    ("missing", r"\bmissing\b|\black(?:s|ed|ing)?\b|\bskipp?ed\b|\bno\s+(?:\w+\s+)?bills?\s+covers?\b|\bnot\s+covered\b|\buncovered\b|\bgaps\b|\bgap\s+in\b"),
    ("signed_off", r"\bapproved\b|\bconfirmed\b|\bverified\b|\bsigned[\s-]+off\b|(?<!before )\bsign[\s-]?off\b|\bcertified\b|\bassured\b"),
    ("complete", r"\bcomplete\b|\ball\s+clear\b|\bfinished\b|\bdone\b"),
    ("withdrawn", r"\bwithdrawn\b"),
    ("set_aside", r"\bset[\s-]+aside\b"),
    ("counted", r"\bcounted\b|\bincluded\b|\bin\s+the\s+totals?\b|\bpart\s+of\s+the\s+totals?\b"),
    ("accepted", r"\baccepted\b|\breviewed\b"),
)
_CONDITION = re.compile(r"\b(?:once|if|until|unless)\s+(?:it|they|you|that)\s+(?:is|are|has\s+been|have\s+been|gets?)\s+"
                        r"(?:accepted|reviewed)\b", re.IGNORECASE)
_SETUP_WORDS = re.compile(r"\b(?:reporting|period|engagement|facilit\w+|boundary)\b", re.IGNORECASE)
_STATES = tuple((key, re.compile(pattern, re.IGNORECASE)) for key, pattern in STATE_WORDS)
STATES = tuple(key for key, _ in STATE_WORDS)
_SAME_STATE = {"excluded": "not_counted", "not_yet_sent": "not_sent"}

_COMPARE = re.compile(
    r"(?P<higher>\b(?:higher|greater|larger|bigger|more|above|exceed\w*|largest|most)\b)"
    r"|(?P<lower>\b(?:lower|smaller|less|fewer|below|smallest|least)\b|\bshort\s+of\b)"
    r"|(?P<equal>\b(?:same|equals?|identical|match(?:es)?|agrees?)\b)"
    r"|(?P<different>\bdiffer\w*)", re.IGNORECASE)
_SUM = re.compile(r"\b(?:in\s+total|totals?|totall\w+|together|combined|in\s+all|altogether|sum|adds?\s+(?:up\s+)?to)\b"
                  r"(?<!the totals)(?!\s+of\s+the\s+totals)", re.IGNORECASE)
_QUANTIFIER = re.compile(r"\b(all|every|everything|each|both|none|nothing|neither|no|only|entire|whole|except|apart\s+from|other\s+than)\b",
                         re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:not|never|nor|without|cannot)\b|n['’]t\b", re.IGNORECASE)
_NEVER_TRUE = re.compile(  # nothing returns a change over time or a multiple
    r"\b(?:went|gone|go(?:es|ing)?)\s+(?:up|down)\b|\bincreas\w+|\bdecreas\w+|\brose\b|\brisen\b|\bfell\b|\bfallen\b"
    r"|\bdropped\b|\bgrew\b|\bdeclined\b|\b(?:last|previous|prior)\s+year\b|\byear[\s-](?:on|over)[\s-]year\b"
    r"|\b(?:thrice|doubled?(?![\s-]+count)|tripled?|halved|half|dozen|hundred|thousand|million|billion)\b"
    r"|\b\d+(?:\.\d+)?\s*(?:times\b|-?fold\b)", re.IGNORECASE)
_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
          "seventeen eighteen nineteen twenty").split()
_SPELLED = re.compile(r"\b(" + "|".join(_WORDS) + r")\b(?=\s+(?:(?!as\b|of\b|possible\b)\w+\s+){0,2}"
                      r"(?:documents?|bills?|values?|records?|requests?|months?|files?|sites?|facilit\w+|results?|totals?|lines?"
                      r"|items?|invoices?|sources?|findings?|checks?)\b)", re.IGNORECASE)
_EXEMPT = re.compile(r"\bscopes?[\s-]*[123](?:\s*(?:and|&|\+)\s*[123]\b)?|\bISO\s*14064(?:-\d)?\b|\bSB\s*(?:253|219)\b"
                     r"|\bonly\s+(?:a\s+)?part\s+of\b|\bonly\b(?=\s+[\d.]+\s*%)|\bAR[4-6]\b|\bGWP[-\s]?100\b|\b(?:CO2e?|CH4|N2O|SF6|NF3)\b|\bpages?\s+\d+\b|\bp\.\s*\d+|\bno\.\s*\d+", re.IGNORECASE)
_LIST_ITEM = re.compile(r"^[ \t]*(?:\d{1,2}[.)]|[-*•])[ \t]+", re.MULTILINE)
_NUMBER = re.compile(r"(?<![\w.])(?:\d[\d,]*(?:\.\d+)?|\.\d+)|(?<=[^\W\d])(?:\d[\d,]*\.\d+|\d{3,})")
_MONTH = (r"(?:(?-i:January|February|March|April|May|June|July|August|September|October|November|December)|"
          r"(?-i:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\b\.?)")
_YEAR = r"(?:,?\s*\b((?:19|20)\d\d)\b)"
_DATE = re.compile(r"\b(\d{4}-\d\d(?:-\d\d)?|\d\d/\d\d/(?:\d{4}|\d\d)|\d\d/\d{4})\b")
_MONTHS = re.compile(rf"\b({_MONTH})(?![A-Za-z]){_YEAR}?(?:\s*(?:-|–|\bto\b|\bthrough\b|\buntil\b)\s*({_MONTH})(?![A-Za-z]){_YEAR}?)?")
_QUARTER = re.compile(r"\b(?:Q([1-4])|H([12]))\b|\b(first|second|third|fourth)\s+(quarter|half)\b", re.IGNORECASE)
_WHOLE_YEAR = re.compile(r"\b(?:annual(?:ly)?|yearly|(?:full|whole|entire|this|the|reporting|calendar|fiscal)[\s-]+year"
                         r"|reporting\s+period|(?:12|twelve)[\s-]months?)\b", re.IGNORECASE)
_BARE_YEAR = re.compile(r"\b(?:FY\s*)?((?:19|20)\d\d)\b(?![.,]\d)")


# --- what the text holds --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Token:
    kind: str  # doc | req | site | period | state | compare | sum | quantifier | negation | number | label | never
    start: int
    end: int
    value: Any = None
    unit: str = ""

    @property
    def text_kind(self) -> str:
        return "label" if self.kind == "label" else self.kind


def _take(found: list[Token], text: str, pattern: re.Pattern[str], make: Any) -> str:
    """Add a token for each match and blank it, so nothing reads it again."""

    def blank(m: re.Match[str]) -> str:
        token = make(m)
        if token is None:
            return m.group(0)
        found.extend(token if isinstance(token, list) else [token])
        return " " * len(m.group(0))

    return pattern.sub(blank, text)


def tokens(text: str, records: Records) -> tuple[list[Token], str]:
    """What the text says that must be backed, and the text with all of it blanked (to split into sentences)."""

    found: list[Token] = []
    # "Yes," / "No." before the answer proper says nothing the rest does not
    text = re.sub(r"^\s*(?:yes|no|not\s+yet)[.,:;](?=\s+\S)", lambda m: " " * len(m.group(0)), text, flags=re.IGNORECASE)
    for ref, doc in sorted(records.documents.items(), key=lambda item: -len(item[1].name)):
        stem = doc.name.rsplit(".", 1)[0]
        names = [doc.name, *([stem] if len(stem) >= 6 and re.search(r"[-_]", stem) else [])]
        for name in names:
            pattern = re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", re.IGNORECASE)
            twins = frozenset(r for r, d in records.documents.items() if d.name.casefold() == doc.name.casefold())
            text = _take(found, text, pattern, lambda m, twins=twins: Token("doc", m.start(), m.end(), twins))
    text = _take(found, text, re.compile(r"(?<![\w/.-])[\w-]+(?:\.[\w-]+)*\.(?:pdf|xlsx?|csv|docx?|png|jpe?g|tiff?)\b",
                                         re.IGNORECASE),
                 lambda m: Token("never", m.start(), m.end(), m.group(0)))
    for ref, (_, _, title) in records.requests.items():
        if len(title.split()) > 1:
            pattern = re.compile(r"(?<!\w)" + re.escape(title) + r"(?!\w)", re.IGNORECASE)
            text = _take(found, text, pattern, lambda m, ref=ref: Token("req", m.start(), m.end(), ref))
    numbers = {number: ref for ref, (number, _, _) in records.requests.items() if number is not None}
    text = _take(found, text, re.compile(r"(?:\bASK-|\brequest\s+#?|#)(\d+)\b", re.IGNORECASE),
                 lambda m: Token("req", m.start(), m.end(), numbers.get(int(m[1]), "?")))
    for name, pattern in ask_claims.site_patterns(records.sites):
        text = _take(found, text, pattern, lambda m, name=name: Token("site", m.start(), m.end(), name))
    for kind, held in ask_claims.LABELS.items():  # scope, basis, side, category, flow, gas
        for value, pattern in held:
            found.extend(Token("label", m.start(), m.end(), (kind, value)) for m in pattern.finditer(text))
    found.extend(Token("label", m.start(), m.end(), ("refrigerant", m[1].casefold()))
                 for m in ask_claims.REFRIGERANT.finditer(text))
    fuels = [(m.start(), m.end(), ask_fuels.key_of(m.group(0))) for m in ask_fuels.pattern().finditer(text)]
    found = [t for t in found if not (t.kind == "label" and t.value[0] == "category"
                                      and any(a <= t.start < b for a, b, _ in fuels))]
    found.extend(Token("label", a, b, ("fuel", fuel)) for a, b, fuel in fuels)
    text = ask_claims.REFRIGERANT.sub(lambda m: " " * len(m.group(0)), text)
    text = _EXEMPT.sub(lambda m: " " * len(m.group(0)), text)
    text = _LIST_ITEM.sub(lambda m: " " * len(m.group(0)), text)
    text = _take(found, text, _DATE, _date_token)
    text = _take(found, text, _MONTHS, _month_token)
    text = _take(found, text, _QUARTER, _quarter_token)
    text = _take(found, text, _WHOLE_YEAR, lambda m: Token("period", m.start(), m.end(), ("whole", frozenset())))
    text = _take(found, text, _BARE_YEAR, lambda m: Token("period", m.start(), m.end(), ("year", frozenset({m[1]}))))
    text = _CONDITION.sub(lambda m: " " * len(m.group(0)), text)  # "once it is accepted" states nothing
    for key, pattern in _STATES:
        text = _take(found, text, pattern, lambda m, key=key: Token("state", m.start(), m.end(), key))
    text = _take(found, text, _NEVER_TRUE, lambda m: Token("never", m.start(), m.end(), m.group(0)))
    text = _take(found, text, _COMPARE, lambda m: Token("compare", m.start(), m.end(), m.lastgroup))
    text = _take(found, text, _SUM, lambda m: Token("sum", m.start(), m.end()))
    text = _take(found, text, _QUANTIFIER,
                 lambda m: Token("quantifier", m.start(), m.end(), m.group(0).casefold()))
    text = _take(found, text, _NEGATION, lambda m: Token("negation", m.start(), m.end()))
    text = _take(found, text, _NUMBER, lambda m: _number_token(m, m.group(0)))
    text = _take(found, text, _SPELLED, lambda m: _number_token(m, str(_WORDS.index(m[1].lower()))))
    return sorted(found, key=lambda t: t.start), text


def _number_token(m: re.Match[str], written: str) -> Token:
    return Token("number", m.start(), m.end(), _decimal(written), ask_claims.unit_after(m.string, m.end()))


def _date_token(m: re.Match[str]) -> Token | None:
    found = _year_month(m[1])
    return None if found is None else Token("period", m.start(), m.end(),
                                            ("months", frozenset({f"{found[0]}-{found[1]:02d}"})))


def _month_token(m: re.Match[str]) -> Token:
    first = _MONTH_NUMBER[m[1][:3].lower()]
    last = _MONTH_NUMBER[m[3][:3].lower()] if m[3] else first
    year = m[2] or m[4] or "????"
    held = frozenset(f"{year}-{(first - 1 + n) % 12 + 1:02d}" for n in range((last - first) % 12 + 1))
    return Token("period", m.start(), m.end(), ("months", held))


def _quarter_token(m: re.Match[str]) -> Token:
    order = {"first": 1, "second": 2, "third": 3, "fourth": 4}
    half = bool(m[2]) or (m[4] or "").lower() == "half"
    number = int(m[1] or m[2] or order[m[3].lower()])
    size = 6 if half else 3
    return Token("period", m.start(), m.end(),
                 ("months", frozenset(f"????-{(number - 1) * size + n:02d}" for n in range(1, size + 1))))


def _decimal(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value).replace(",", "").replace("_", "").strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() and abs(number.adjusted()) <= 30 else None


# --- checking one fact ----------------------------------------------------------------------------------------

class Wrong(Exception):
    """A fact that is not so; the message is what the model is told."""


@dataclass
class Checked:
    """A fact that holds, and what of the text it may stand behind."""

    kind: str
    words: str
    docs: set[str] = field(default_factory=set)
    refs: set[str] = field(default_factory=set)  # the ids of a figure fact
    reqs: set[str] = field(default_factory=set)
    sites: set[str] = field(default_factory=set)
    months: set[str] = field(default_factory=set)
    states: set[str] = field(default_factory=set)
    owners: dict[Decimal, set[str]] = field(default_factory=dict)  # a figure -> the files and facilities it is of
    subjects: int = 0
    excepting: bool = False  # "nothing … except this"
    every: bool = False  # a count that takes in the whole set
    numbers: dict[Decimal, set[str]] = field(default_factory=dict)  # value -> the units it may be written with
    tags: set[tuple[str, str]] = field(default_factory=set)
    direction: str = ""
    aggregate: bool = False
    spans: list[tuple[int, int]] = field(default_factory=list)

    def number(self, value: Decimal, unit: str) -> None:
        self.numbers.setdefault(value, set()).add(unit)


def _base(ref: str) -> str:
    return ref.strip().strip("[]").split("#", 1)[0]


def _grounds(stated: Decimal, written: str, fact: ask_claims.Fact) -> bool:
    """The value a lookup returned, or one rounding (half up) of it at the decimals written; never to zero."""

    if stated == fact.value:
        return True
    raw = fact.raw if fact.raw is not None else fact.value
    if stated == raw:
        return True
    if fact.raw is not None and fact.raw != fact.value:  # shown rounded on a screen: never rounded a second way
        return False
    places = len(written.partition(".")[2])
    if stated == 0:
        return False
    try:
        return stated == raw.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return False


def _labelled(item: tuple[str, str], tags: Collection[tuple[str, str]]) -> bool:
    """Whether a word of the text ("diesel", "Scope 1", "market-based") fits what a figure or record is about."""

    kind, value = item
    if kind == "fuel":
        return any(k == "fuel" and ask_fuels.fit(value, held) for k, held in tags)
    return item in tags


class Checker:
    def __init__(self, records: Records, facts: Iterable[ask_claims.Fact]) -> None:
        self.records = records
        self.held: dict[str, list[ask_claims.Fact]] = {}
        for fact in facts:
            self.held.setdefault(_base(fact.ref), []).append(fact)

    # -- figures

    def figure(self, ref: str, written: str, unit: str, period: frozenset[str], sites: Collection[str],
               labels: Collection[tuple[str, str]], into: Checked, *,
               sum_said: bool = False, of_bills: bool = False) -> tuple[Decimal, Decimal, str]:
        """(the value as written, unrounded, its unit) of the figure ``written`` of the source ``ref``."""

        stated = _decimal(written)
        if stated is None:
            raise Wrong(f"'{written}' is not a number.")
        ref = "" if ref in ("", "-") else _base(ref)
        doc = self.records.documents.get(ref)
        wanted = ask_claims.unit_name(unit) if unit.strip() else None
        found = []
        screened = {f.raw for f in self.held.get(ref, []) if f.raw is not None and f.raw != f.value}
        for fact in self.held.get(ref, []):
            if fact.value in screened and stated != fact.value:  # the unrounded figure of one a screen shows rounded
                continue
            if not _grounds(stated, written, fact) or (wanted is not None and fact.unit != wanted):
                continue
            own = {k for k, _ in fact.tags}
            tags = set(fact.tags) | {t for t in (doc.tags if doc else ()) if t[0] not in own}
            if not fact.unit and doc:  # a count or a page in a document's row is no figure of the engagement
                continue
            if period and not self._same_period(period, fact):
                continue
            here = fact.get("site") or ({s.casefold() for s in doc.sites} if doc else set())
            if not here and ref in self.records.line_sites:
                here = {self.records.line_sites[ref]}
            if any(site not in here for site in sites):
                continue
            if ref.startswith("calc:worked"):
                if ("sum", "yes") in fact.tags and fact.get("month") and not period and not (
                        ("bills", "yes") in fact.tags and of_bills):  # a sum of some months says which
                    continue
                named = {k for k, _ in labels if k in ("scope", "category", "fuel")}
                spread = [{v for k, v in tags if k == kind} for kind in named]
                with_both = sum_said and {v for k, v in labels if k == "scope"} == {"2"} and any(k == "basis" for k, _ in labels)
                if not with_both and any(len(held) > 1 and not held <= {v for k, v in labels if k == kind}
                       for kind, held in zip(named, spread, strict=True) if kind != "fuel"):
                    continue
                if len(fact.get("site")) > 1 and sites and not fact.get("site") <= set(sites):
                    continue
            if ":attention:" not in ref and not all(_labelled(item, tags) for item in labels):
                continue
            found.append((fact, tags, here))
        if not found:
            raise Wrong(f"No lookup gives {written} {unit} for {ref or 'that'} with that site, period and wording.")
        units = {fact.unit for fact, _, _ in found}
        for fact, tags, here in found:
            into.number(stated, fact.unit)
            into.owners.setdefault(stated, set()).update(here, {ref} if doc else set())
            into.tags |= tags
            into.sites |= here
            names, years = fact.get("month"), fact.get("year")
            into.months |= {m for m in (self.records.months | period) if _MONTH_NAMES[int(m[5:]) - 1] in names
                            and (not years or m[:4] in years)}
        if doc:
            into.docs.add(ref)
            into.aggregate |= all(v.number != stated for v in doc.values)  # several of its records together
        if ref.startswith("req:"):
            into.reqs.add(ref)
        into.aggregate |= not doc or "sum" in {k for fact, _, _ in found for k, _ in fact.tags}
        into.months |= period
        fact = found[0][0]
        return stated, fact.raw if fact.raw is not None else fact.value, next(iter(units))

    def _same_period(self, period: frozenset[str], fact: ask_claims.Fact) -> bool:
        names = fact.get("month")
        if not names:  # a total: only of the whole reporting period
            return period == self.records.months
        years = fact.get("year")
        return {_MONTH_NAMES[int(m[5:]) - 1] for m in period} == names and (not years or {m[:4] for m in period} <= years)

    # -- states

    def holds(self, state: str, ref: str, written: str) -> bool:
        """Whether the record ``ref`` is in ``state``; ``written`` narrows a document to the values of that number."""

        ref = _base(ref)
        records = self.records
        if doc := records.documents.get(ref):
            value = _decimal(written) if written else None
            values = [v for v in doc.values if value is None or v.number == value]
            if written and not values:  # the sum of the values that are so ("215 MMBtu left out")
                so = {"accepted": lambda v: v.accepted, "not_accepted": lambda v: not v.accepted,
                      "waiting": lambda v: not v.accepted, "counted": lambda v: v.counted and not doc.aside,
                      "not_counted": lambda v: doc.aside or not v.counted}.get(state)
                values = [v for v in doc.values if so and so(v)]
                if value is None or sum((v.number or Decimal(0) for v in values), Decimal(0)) != value:
                    return False
            accepted = [v.accepted for v in values] if written else [*doc.fields] or [v.accepted for v in values]
            counted = [v.counted and not doc.aside for v in values]
            return {
                "accepted": bool(accepted) and all(accepted),
                "not_accepted": bool(accepted) and not any(accepted),
                "waiting": not all(accepted),
                "partly_accepted": any(accepted) and not all(accepted),
                "withdrawn": doc.withdrawn,
                "set_aside": doc.aside,
                "duplicate": doc.flagged,
                "counted": bool(counted) and all(counted),
                "not_counted": doc.aside or doc.withdrawn or (bool(counted) and not any(counted)),
                "not_read": doc.read in ("halted", "not_read"),
                "partly_read": doc.read == "partly_read",
                "incomplete": not all(accepted),
                "duplicate_not": not doc.flagged,
                "not_all_accepted": not all(accepted),
            }.get(state, False)
        if ref in records.requests:
            return bool(records.requests[ref][1] & set({
                "not_sent": ("not_yet_sent", "draft"), "requested": ("requested",), "sent": ("requested", "resolved"),
                "resolved": ("resolved",), "open": ("not_yet_sent", "draft", "requested"), "withdrawn": ("withdrawn",),
                "waiting": ("requested",)}.get(state, ())))
        if ref in records.exclusions:
            status = records.exclusions[ref]
            return (state == "not_counted" or (state == "accepted" and status == "accepted")
                    or (state in ("not_accepted", "waiting") and status != "accepted"))
        if ref.startswith("line:attention:") or ref.startswith("calc:attention:") or ref.startswith("req:attention:"):
            kind = ref.rsplit(":", 1)[-1]
            return state in {"review": ("waiting", "not_accepted"), "unsent": ("not_sent",),
                             "reported": ("not_entered",), "examine": ("not_examined",)}.get(kind, ())
        if ref.startswith("line:"):
            return (state == "not_counted") == (ref in records.lines_left_out) and state in ("counted", "not_counted")
        if ref.startswith("calc:review:"):
            return state in ("waiting", "not_accepted")
        if ref in records.duplicate_checks:
            return state == "duplicate"
        if any(gap.ref == ref for gap in records.gaps):
            return state == "missing"
        if state.endswith("_tolerance"):
            return any(state in f.get("status") for f in self.held.get(ref, []))
        if ref == "eng:setup":
            return state == "not_set" and not records.approach_set
        if state in ("accepted", "counted") and ref.startswith("calc:worked"):
            return ref in self.held and not any(("pending", "yes") in f.tags for f in self.held[ref])
        if state == "no_evidence" and ref.startswith("calc:") and ref.endswith("_total"):
            category = {t for t in ask_claims.tags_of_ref(ref) if t[0] == "category"}
            return bool(category) and not any(category & d.tags for d in records.documents.values())
        if ref == "calc:scope1_total" or ref.startswith("calc:scope"):
            if state == "not_entered":
                return ref.endswith("_total") and not any(
                    f.get("side") == {"reported"} for f in self.held.get(ref.removesuffix("_total"), []))
            return state == "incomplete" and any(not all(d.fields) for d in records.documents.values())
        return False

    def universe(self, name: str, sites: Collection[str], labels: Collection[tuple[str, str]],
                 period: frozenset[str]) -> list[tuple[str, str]]:
        """Every member of a set named in the text, as (ref, number narrowing it)."""

        records = self.records
        if name == "requests":
            return [(ref, "") for ref in records.requests]
        if name == "exclusions":
            return [(ref, "") for ref in records.exclusions]
        if name == "facilities":
            return [(f"site:{s}", "") for s in records.sites]
        named = [(k, v) for k, v in labels if k in ("category", "fuel", "refrigerant")]
        out = []
        for ref, doc in records.documents.items():
            if sites and not {s.casefold() for s in doc.sites} & set(sites):
                continue
            if not all(_labelled(item, doc.tags) for item in named):
                continue
            if period and not any(v.months & period for v in doc.values):
                continue
            if name == "values":
                out += [(ref, str(v.number)) for v in doc.values if v.number is not None
                        and (not sites or v.site.casefold() in sites) and (not period or v.months & period)]
            else:
                out.append((ref, ""))
        return out

    def gaps(self, sites: Collection[str], labels: Collection[tuple[str, str]]) -> list[Gap]:
        named = [(k, v) for k, v in labels if k in ("category", "fuel")]
        return [g for g in self.records.gaps
                if (not sites or g.site.casefold() in sites) and all(_labelled(item, g.tags) for item in named)]

    # -- a whole fact

    def check(self, claim: Any, span_tokens: Sequence[Token]) -> Checked:
        kind, state = claim.kind.strip().lower(), _SAME_STATE.get(claim.state.strip().lower(), claim.state.strip().lower())
        if kind not in KINDS:
            raise Wrong(f"'{claim.kind}' is not a kind of fact.")
        out = Checked(kind, claim.words, excepting=any(
            t.kind == "quantifier" and t.value in ("except", "apart from", "other than") for t in span_tokens))
        period = period_of(claim.period)
        subjects = [(s.id.strip().strip("[]"), s.value.strip(), s.unit.strip()) for s in claim.subjects]
        sites = {ref[5:].casefold() for ref, _, _ in subjects if ref.startswith("site:")}
        unknown = sites - {s.casefold() for s in self.records.sites}
        if unknown:
            raise Wrong(f"There is no facility {', '.join(unknown)}.")
        sites |= {t.value for t in span_tokens if t.kind == "site"}
        labels = {t.value for t in span_tokens if t.kind == "label"}
        sources = [(_base(ref), value, unit) for ref, value, unit in subjects
                   if not ref.startswith("site:") and ref not in SETS]
        sets = [ref for ref, _, _ in subjects if ref in SETS]
        if kind == "missing" or (state == "missing" and kind in ("none", "all", "only", "count")) or state == "covered":
            only = any(t.kind == "quantifier" and t.value == "only" for t in span_tokens)
            present = not any(t.kind == "negation" or (t.kind == "state" and t.value == "missing")
                              or (t.kind == "quantifier" and t.value in ("no", "none", "nothing", "neither"))
                              for t in span_tokens)
            return self._missing(
                out, kind, state, claim, period, sites, labels, sources, only, present,
                {t.value for t in span_tokens if t.kind == "site"},
                frozenset().union(*(t.value[1] for t in span_tokens if t.kind == "period" and t.value[0] == "months")))
        if kind in ("count", "none", "all", "only"):
            return self._set(out, kind, state, claim, period, sites, labels, sets, sources)
        narrow = [(k, v) for k, v in labels if k != "side" or kind != "comparison"]
        if kind in ("figure", "sum", "comparison"):
            each = []
            for ref, value, unit in sources:
                stated = value or (claim.value.strip() if kind == "figure" else "")
                if not stated:  # a source named without a figure backs no number
                    continue
                own_labels = narrow if kind == "figure" and len(sources) == 1 else []
                each.append((ref, *self.figure(ref, stated, unit or (claim.unit if kind == "figure" else ""),
                                               period if kind != "sum" or len(sources) == 1 else frozenset(),
                                               sites if len(sources) == 1 else (), own_labels, out,
                                               sum_said=any(t.kind == "sum" for t in span_tokens),
                                               of_bills=bool(re.search(r"\bbills\b", claim.words, re.IGNORECASE)))))
            if not sources:
                raise Wrong("A figure fact names no source.")
            if kind == "sum":
                self._sum(out, claim, each)
            if kind == "comparison":
                self._comparison(out, claim, each)
                if out.direction in ("higher", "lower"):
                    self._in_order(each, span_tokens)
        # the engagement's own set-up speaks of its period and facilities, never of what bills there are
        if "eng:setup" in {ref for ref, _, _ in sources} and _SETUP_WORDS.search(claim.words):
            out.months |= self.records.months
            out.sites |= {s.casefold() for s in self.records.sites}
        out.subjects = len(sources)
        out.refs = {ref for ref, _, _ in sources}
        for ref, _, _ in sources:
            out.tags |= ask_claims.tags_of_ref(ref)
            if ref.endswith(":attention:reported") or (state == "not_entered" and ref.endswith("_total")):
                out.tags.add(("side", "reported"))
        if state and kind != "comparison":
            if not sources:
                raise Wrong(f"Which record is {state}?")
            for ref, value, _ in sources:
                if not self.holds(state, ref, value):
                    raise Wrong(f"The record of {ref} does not say it is {state.replace('_', ' ')}.")
            out.states.add(state)
        if kind == "state" and not state:
            raise Wrong("A state fact gives no state.")
        for ref, value, unit in sources:
            if doc := self.records.documents.get(ref):
                out.docs.add(ref)
                out.sites |= {s.casefold() for s in doc.sites}
                out.tags |= {t for t in doc.tags if t[0] not in {k for k, _ in out.tags}}
                out.months |= {m for v in doc.values if not value or v.number == _decimal(value) for m in v.months}
                if value and kind == "state":
                    out.number(_decimal(value), ask_claims.unit_name(unit) if unit else next(  # type: ignore[arg-type]
                        (ask_claims.unit_name(v.unit) for v in doc.values if v.number == _decimal(value)), ""))
            elif ref in self.records.requests:
                out.reqs.add(ref)
            elif ref in self.records.duplicate_checks:
                out.docs |= {f"doc:{d}" for d in self.records.duplicate_checks[ref]}
        if period and not out.months >= period:
            raise Wrong(f"The period {claim.period} is not that of the records named.")
        return out

    def _sum(self, out: Checked, claim: Any, each: Sequence[tuple[Any, ...]]) -> None:
        total = claim.value.strip()
        stated = _decimal(total)
        if len(each) < 2 or stated is None or len({unit for *_, unit in each}) != 1:
            raise Wrong("A sum needs two or more figures in one unit and their total.")
        exact = sum((raw for _, _, raw, _ in each), Decimal(0))
        if not _grounds(stated, total, ask_claims.Fact(exact, raw=exact)):
            raise Wrong(f"Those figures add up to {exact}, not {total}.")
        out.number(stated, each[0][3])
        out.aggregate = True

    def _comparison(self, out: Checked, claim: Any, each: Sequence[tuple[Any, ...]]) -> None:
        direction = claim.state.strip().lower()
        if len(each) != 2 or direction not in ("higher", "lower", "equal", "different") or each[0][3] != each[1][3]:
            raise Wrong("A comparison needs two figures in one unit and higher, lower, equal or different.")
        (first, shown_a, a, unit), (second, shown_b, b, _) = each
        right = {"higher": a > b, "lower": a < b, "equal": shown_a == shown_b, "different": shown_a != shown_b}
        if not right[direction]:
            raise Wrong(f"The first figure ({a}) is not {direction} than the second ({b}).")
        out.direction = direction
        if claim.value.strip():
            stated = _decimal(claim.value)
            gap = abs(a - b)
            percent = claim.unit.strip() in ("%", "percent")
            exact = gap / abs(b) * 100 if percent and b else gap
            if stated is None or not _grounds(abs(stated), claim.value.strip(), ask_claims.Fact(exact, raw=exact)):
                raise Wrong(f"The two differ by {exact}, not {claim.value}.")
            out.number(stated, "%" if percent else unit)

    def _in_order(self, each: Sequence[tuple[Any, ...]], span_tokens: Sequence[Token]) -> None:
        """The words must say it the way round the fact does: "A is higher than B", never B's side first."""

        def held(ref: str) -> tuple[set[str], set[tuple[str, str]]]:
            doc = self.records.documents.get(ref)
            sites = {s.casefold() for s in doc.sites} if doc else set()
            sites |= {s for f in self.held.get(ref, []) for s in f.get("site")}
            if ref in self.records.line_sites:
                sites.add(self.records.line_sites[ref])
            tags = set(ask_claims.tags_of_ref(ref)) | set(doc.tags if doc else ())
            return sites, tags | {t for f in self.held.get(ref, []) for t in f.tags}

        first, second = ((ref, shown, *held(ref)) for ref, shown, *_ in each)
        word = next((t.start for t in span_tokens if t.kind == "compare"), None)

        def place(side: tuple[Any, ...], other: tuple[Any, ...]) -> int | None:
            ref, shown, sites, tags = side

            def names(t: Token) -> bool:
                if t.kind == "number":
                    return t.value == shown != other[1]
                if t.kind == "doc":
                    return ref in t.value and other[0] not in t.value
                if t.kind == "site":
                    return t.value in sites and t.value not in other[2]
                return t.kind == "label" and _labelled(t.value, tags) and not _labelled(t.value, other[3])

            return next((t.start for t in span_tokens if names(t)), None)

        a, b = place(first, second), place(second, first)
        if word is None or (a is None and b is None) or (a is not None and b is not None and a > b) or (
                a is None and b is not None and b < word) or (b is None and a is not None and a > word):
            raise Wrong("Say it the way round the fact does: the first figure's side first, then the second's.")

    def _set(self, out: Checked, kind: str, state: str, claim: Any, period: frozenset[str], sites: set[str],
             labels: set[tuple[str, str]], sets: Sequence[str], sources: Sequence[tuple[str, str, str]]) -> Checked:
        if len(sets) != 1:
            raise Wrong(f"Name the whole set the words speak of: one of {', '.join(SETS)}.")
        name = sets[0]
        members = self.universe(name, sites, labels, period)
        matching = [m for m in members if not state or self.holds(state, *m)]
        if name == "values" and len(sources) == 1 and (doc := self.records.documents.get(_base(sources[0][0]))):
            ref = _base(sources[0][0])  # "its 6 values": every value read from that one file
            test = {"accepted": lambda ok: ok, "not_accepted": lambda ok: not ok, "waiting": lambda ok: not ok}
            members = [(ref, "")] * len(doc.fields)
            matching = [(ref, "") for ok in doc.fields if not state or (state in test and test[state](ok))]
        listed = {ref for ref, _, _ in sources}
        of = name.removesuffix("s")
        if listed - {ref for ref, _ in matching}:
            raise Wrong(f"Not every {of} listed is one of those.")
        if kind == "all" and (not members or len(matching) != len(members) or not state):
            raise Wrong(f"Not every {of} is {state.replace('_', ' ') or 'so'}: {len(matching)} of {len(members)}.")
        if kind == "none" and matching:
            raise Wrong(f"{len(matching)} of the {name} are {state.replace('_', ' ') or 'there'}.")
        if kind == "only" and (not listed or listed != {ref for ref, _ in matching}):
            raise Wrong(f"The {name} that are {state.replace('_', ' ')} are not just those listed.")
        out.every = bool(members) and len(matching) == len(members)
        if re.search(rf"\bof\s+(?:the\s+|these\s+|its\s+)?{len(members)}\b", claim.words):  # "6 of the 15"
            out.number(Decimal(len(members)), "")
        value = claim.value.strip()
        if kind == "count" and _decimal(value) is None:
            raise Wrong("A count fact gives no number.")
        if value:
            stated = _decimal(value)
            if stated is None or stated != len(matching):
                raise Wrong(f"There are {len(matching)} such {name}, not {value}.")
            out.number(stated, "")
        elif kind == "none":
            out.number(Decimal(0), "")
        if state:
            out.states.add(state)
        for ref, _ in matching if kind != "none" else []:
            if doc := self.records.documents.get(ref):
                out.docs.add(ref)
                out.sites |= {s.casefold() for s in doc.sites}
                out.tags |= doc.tags
            elif ref in self.records.requests:
                out.reqs.add(ref)
        out.sites |= sites
        out.tags |= labels
        out.months |= period
        out.aggregate = True
        return out

    def _missing(self, out: Checked, kind: str, state: str, claim: Any, period: frozenset[str], sites: set[str],
                 labels: set[tuple[str, str]], sources: Sequence[tuple[str, str, str]], only: bool,
                 claim_says_present: bool, named: set[str], written: frozenset[str]) -> Checked:
        for ref, _, _ in sources:  # a check or a line narrows what is spoken of
            if gap := next((g for g in self.records.gaps if g.ref == ref), None):
                sites = sites | {gap.site.casefold()}
                labels = labels | {t for t in gap.tags if t[0] == "fuel"}
            elif ref.startswith("line:"):
                labels = labels | {t for t in ask_claims.tags_of_ref(ref) if t[0] in ("category", "fuel")}
        if named:  # the facilities the words name, each of them: a month is missing at "both" only if at each
            sites = set(named)
        gaps = self.gaps(sites, labels)
        absent = frozenset().union(*(g.months for g in gaps))
        for site in named:
            absent &= frozenset().union(*(g.months for g in self.gaps({site}, labels)))
        if written and not all(any(month == had or (had[:4] == "????" and month[5:] == had[5:]) for had in written)
                               for month in period):  # the months the words give, no more and no fewer
            raise Wrong("The words do not give those months.")
        out.sites |= sites | {g.site.casefold() for g in gaps}
        out.tags |= labels | {t for g in gaps for t in g.tags}
        if kind == "none" or state == "covered":
            members = self.universe("values", sites, labels, frozenset())
            covered = frozenset().union(*(v.months for ref, _ in members for v in self.records.documents[ref].values
                                          if not sites or v.site.casefold() in sites))
            if gaps or not self.records.months <= covered:
                raise Wrong("Months are missing there.")
            out.states |= {"missing", "covered"}
            return out
        if kind == "all" and not all(self.gaps({s.casefold()}, labels) for s in (sites or self.records.sites)):
            raise Wrong("Not every facility has missing months.")
        if only and claim_says_present and period and gaps and not period & absent and period | absent >= self.records.months:
            out.states |= {"missing", "covered"}  # "bills for January only": every other month is missing
            out.months |= period
            out.kind = kind
            return out
        if not gaps:
            raise Wrong("No quality check says months are missing there.")
        out.kind = kind
        if not period <= absent:
            raise Wrong("Not all of those months are missing.")
        if (kind == "only" or only) and period != absent:
            raise Wrong("Other months are missing too.")
        if value := claim.value.strip():
            stated = _decimal(value)
            if stated is None or stated != len(absent):
                raise Wrong(f"{len(absent)} months are missing, not {value}.")
            out.number(stated, "")
        elif kind == "count":
            raise Wrong("A count fact gives no number.")
        out.states.add("missing")
        out.months |= period
        out.aggregate = True
        return out


_MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                "november", "december")


# --- the text against the facts -------------------------------------------------------------------------------

def _spans(words: str, text: str) -> list[tuple[int, int]]:
    parts = words.split()
    if not parts:
        return []
    pattern = r"\s+".join(map(re.escape, parts))
    return [m.span() for m in re.finditer(pattern, text, re.IGNORECASE)]


def _sentences(blanked: str) -> list[tuple[int, int]]:
    edges = [0, *(m.end() for m in re.finditer(r"(?<=[.!?])[ \t]+(?=\S)|\n+", blanked)), len(blanked) + 1]
    return list(zip(edges, edges[1:], strict=False))


def _fits(token: Token, fact: Checked, records: Records) -> bool:
    if token.kind == "doc":
        return bool(token.value & fact.docs)
    if token.kind == "req":
        return token.value in fact.reqs
    if token.kind == "site":
        return token.value in fact.sites
    if token.kind == "period":
        form, held = token.value
        if form == "year":
            return held <= {m[:4] for m in fact.months | records.months}
        if form == "whole":
            return fact.months >= records.months or (fact.aggregate and not fact.months)
        return all(any(m == have or (m[:4] == "????" and m[5:] == have[5:]) for have in fact.months) for m in held)
    if token.kind == "state":
        if token.value == "duplicate_not":
            return "duplicate_not" in fact.states or (fact.kind == "none" and "duplicate" in fact.states)
        if token.value == "not_all_accepted":
            return bool(fact.states & {"not_all_accepted", "waiting", "not_accepted", "partly_accepted"})
        return token.value in fact.states
    if token.kind == "compare":
        return token.value == fact.direction or (token.value == "different" and "difference" in dict(fact.tags))
    if token.kind == "sum":
        return fact.aggregate or fact.kind in ("sum", "comparison", "count") or bool(fact.states & {"incomplete", "not_entered"})
    negated = any(state.startswith(("not_", "no_")) or state.endswith("_not") for state in fact.states)
    if token.kind == "quantifier":
        word = token.value
        if word in ("except", "apart from", "other than"):
            return fact.kind == "only"
        if word in ("none", "no", "nothing", "neither"):
            return fact.kind in ("none", "missing") or (fact.kind == "count" and Decimal(0) in fact.numbers) or (
                word in ("nothing", "no") and negated) or (fact.kind == "only" and fact.excepting)
        if word == "only":
            return fact.kind in ("only", "count", "missing")
        if word == "both":
            return fact.kind == "all" or len(fact.docs | fact.reqs) == 2 or len(fact.numbers) == 2 or fact.subjects == 2
        if word in ("entire", "whole"):
            return fact.aggregate
        return fact.kind == "all" or fact.every or (word == "each" and len(fact.docs | fact.reqs) > 1)
    if token.kind == "negation":
        return fact.kind in ("none", "missing")
    if token.kind == "number":
        units = fact.numbers.get(token.value)
        return units is not None and (not token.unit or token.unit in units)
    return _labelled(token.value, fact.tags)  # a label


def _backed(token: Token, here: Sequence[Checked], records: Records) -> bool:
    """What names a thing must fit every fact whose words hold it. Anything said of it must too, unless those facts are
    about the very same records: a fact about other records never lends what this one does not have."""

    if token.kind == "number":  # a fact that gives no number has no say on one
        here = [c for c in here if c.numbers] or here
    same = [c.docs | c.reqs or c.refs for c in here]
    alike = bool(same[0]) and all(records_of == same[0] for records_of in same)
    fits = [_fits(token, c, records) for c in here]
    return any(fits) if alike and token.kind not in ("doc", "req", "site", "period") else all(fits)


def _paired(found: Sequence[Token], spans: Sequence[tuple[int, int, Checked]], sentences: Sequence[tuple[int, int]],
            ) -> list[str]:
    """A figure is credited to the file or facility named nearest before it (or in the same order as the names)."""

    out = []
    for start, end in sentences:
        inside = [t for t in found if start <= t.start < end]
        numbers = [t for t in inside if t.kind == "number"]
        for kind in ("doc", "site"):
            names = [t for t in inside if t.kind == kind]
            if not names:
                continue
            owned = []
            for token in numbers:
                owners = set().union(*(c.owners.get(token.value, set()) for a, b, c in spans if a <= token.start < b))
                mine = {o for o in owners if o.startswith("doc:") == (kind == "doc")}
                if mine:
                    owned.append((token, mine))

            def fits(name: Token, mine: set[str]) -> bool:
                return bool((name.value if kind == "doc" else {name.value}) & mine)

            if len(owned) == len(names) and all(fits(n, mine) for n, (_, mine) in zip(names, owned, strict=True)):
                continue
            for token, mine in owned:
                before = [n for n in names if n.start < token.start]
                if not fits(before[-1] if before else names[0], mine):
                    out.append("A figure stands beside another file or facility than its own: say whose each one is.")
    return out


_NAMES = {"doc": "the file name", "req": "the request", "site": "the facility", "period": "the period", "state": "the state",
          "compare": "the comparison", "sum": "the total", "quantifier": "the word", "negation": "the negation",
          "number": "the number", "label": "the wording", "never": "a claim nothing can back:"}


_STATED_IN_A_DRAFT = ("number", "state")  # a request asks: the files, months and sites it asks about are no claim


def uncovered(text: str, claims: Sequence[Checked], records: Records, marker: re.Pattern[str], *,
              draft: bool = False) -> list[str]:
    """What the text says that no checked fact stands behind."""

    marks = [(m.start(), m.end(), _base(m[1])) for m in marker.finditer(text)]
    plain = marker.sub(lambda m: " " * len(m.group(0)), text)
    found, _ = tokens(plain, records)
    named = plain
    for t in found:  # a file name's own dots end no sentence
        if t.kind == "doc":
            named = named[:t.start] + "x" * (t.end - t.start) + named[t.end:]
    named = re.sub(r"\b(no|p|vs|approx)\.(?=\s*\d)", lambda m: m.group(1) + " ", named, flags=re.IGNORECASE)
    sentences = _sentences(named)

    def sentence(at: int) -> tuple[int, int]:
        return next((a, b) for a, b in sentences if a <= at < b)

    spans: list[tuple[int, int, Checked]] = []
    for claim in claims:
        words = " ".join(marker.sub(" ", claim.words).split()).strip(" .")
        spans += [(a, b, claim) for a, b in _spans(words, plain) if sentence(a) == sentence(max(b - 1, a))]
    out = []
    for token in found:
        if draft and token.kind not in _STATED_IN_A_DRAFT:
            continue
        quoted = text[token.start:token.end].strip()
        if token.kind == "never":
            out.append(f"Leave out '{quoted}': no lookup can back it.")
            continue
        here = [c for a, b, c in spans if a <= token.start < b]
        if not here and token.kind == "label":  # "Scope 1 is …": a label outside every fact goes with its sentence's
            here = [c for a, b, c in spans if sentence(a) == sentence(token.start)]
            if not here:  # a scope or a fuel named in a sentence that states nothing
                continue
        if not here:
            out.append(f"No fact covers {_NAMES[token.kind]} '{quoted}'.")
        elif not _backed(token, here, records):
            out.append(f"{_NAMES[token.kind].capitalize()} '{quoted}' does not match the fact given for those words.")
    out += _paired(found, spans, sentences)
    for a, b, claim in spans:  # a fact about a document, said of "it": the file named before must be the one meant
        inside = [t for t in found if a <= t.start < b]
        if claim.docs and not any(t.kind in ("doc", "site", "period") for t in inside):
            before = [t for t in found if t.kind == "doc" and t.start < a]
            if before and not before[-1].value & claim.docs:
                out.append(f"'{claim.words}' follows the name of another file: name its own.")
    for start, _, ref in marks:
        if not ref.startswith("doc:"):
            continue
        near = [c for a, b, c in spans if sentence(a) == sentence(max(start - 1, 0)) and c.docs]
        if near and not any(ref in c.docs for c in near):
            out.append(f"The source [{ref}] is not the record the words beside it are about.")
    return out


def problems(texts: Sequence[str], claims: Sequence[Any], records: Records, facts: Iterable[ask_claims.Fact],
             marker: re.Pattern[str], *, drafts: Sequence[str] = ()) -> list[str]:
    """Why the answer (``texts``) and the ``drafts`` may not go out with these facts; none when they may."""

    checker = Checker(records, facts)
    checked: list[Checked] = []
    out: list[str] = []
    for claim in claims:
        words = " ".join(marker.sub(" ", claim.words).split()).strip(" .")
        held = None
        for text in (*texts, *drafts):
            plain = marker.sub(lambda m: " " * len(m.group(0)), text)
            if spans := _spans(words, plain):
                found, _ = tokens(plain, records)
                held = [t for t in found if spans[0][0] <= t.start < spans[0][1]]
                break
        if held is None:
            out.append(f"The words of a fact are not in the answer: '{claim.words[:120]}'.")
            continue
        try:
            checked.append(checker.check(claim, held))
        except Wrong as why:
            out.append(f"'{claim.words[:120]}': {why}")
    if not out:
        for text in texts:
            out += uncovered(text, checked, records, marker)
        for text in drafts:
            out += uncovered(text, checked, records, marker, draft=True)
    return list(dict.fromkeys(out))[:8]
