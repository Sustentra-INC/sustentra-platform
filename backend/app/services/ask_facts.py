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
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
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
    covers: str = ""  # what a company's stated total is of: "scope1"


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
    by_client: bool | None = None  # uploaded by the client; None: not known, so never said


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
    setup: frozenset[str] = frozenset()  # casefolded: the accepted approach and GWP set, the client and its contacts
    about: dict[str, Any] = field(default_factory=dict)  # the same, as the second reading gets it
    excluded: dict[str, str] = field(default_factory=dict)  # "meth:KEY" -> what is left out, as written
    # "req:ID" -> the client's own replies and files (never our team's), and what the request asks for
    asked: dict[str, tuple[int, int, str]] = field(default_factory=dict)
    # when things happened to a record, as "2025-03-04": {"req:ID": {"sent": …}, "doc:ID": {"received": …}}
    dates: dict[str, dict[str, str]] = field(default_factory=dict)
    names: list[tuple[str, frozenset[str], re.Pattern[str]]] | None = field(default=None, repr=False, compare=False)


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
_STILL_TO = r"|\b(?:(?:has|have|needs?|yet|still)\s+)+to\s+be\s+{}\b"
STATE_WORDS: tuple[tuple[str, str], ...] = (
    ("no_evidence", r"\bno\s+evidence\b|\bno\s+(?:steam|heating|cooling)\b[^.;:]{0,20}?\bfound\b"),
    ("duplicate_not", r"\b(?:no|not)\b(?:\s+(?:been\s+|flagged\s+|marked\s+)?(?:as\s+)?(?:an?\s+)?)duplicates?\b"),
    ("duplicate", r"\bduplicat\w*|\bcount\w*\s+twice\b|\btwice\b|\boverlap\w*|\bdouble[\s-]count\w*"
                  r"|\bsame\s+(?:\d+\s+)?(?:\w+\s+){0,3}(?:bill|record|document)\b|(?<!clear )(?<!clearer )(?<!better )(?<!legible )(?<!readable )\bcop(?:y|ies)\s+of\b|\bsame\s+dates?(?:\s+and\s+amounts?)?\b"),
    ("not_all_accepted", r"\bnot\s+(?:all|every)\b[^.,;:]{0,40}?\b(?:accepted|reviewed)\b"
                         r"|\bnot\s+(?:yet\s+)?(?:fully|entirely)\s+(?:accepted|reviewed)\b"),
    # only the word before: a percentage between it and "tolerance" is still a number to check
    ("within_tolerance", r"\bwithin\b(?=\s+(?:the\s+|its\s+)?(?:[\d.]+\s*%\s+|\w+\s+)?(?:tolerance|threshold|materiality|limit)\b)"),
    ("exceeds_tolerance", r"\b(?:is|are|been)\s+exceeded\b(?!\s+by\b)|\btoo\s+far\b|\bto\s+pass\b|\bfails?\b(?=[^.;:]{0,20}?\b(?:tolerance|threshold|materiality)\b)|\b(?:exceed\w*|outside|above|over|beyond|breach\w*)"
                          r"(?=\s+(?:the\s+|its\s+)?(?:[\d.]+\s*%\s+|\w+\s+)?(?:tolerance|threshold|materiality|limit)\b)"),
    ("not_accepted", r"\bnone\s+of\s+(?:it|them|those|these)\s+(?:is\s+|are\s+|has\s+been\s+|have\s+been\s+)?(?:accepted|reviewed)\b|\b(?:nobody|no\s+one)\s+has\s+(?:yet\s+)?(?:accepted|reviewed)\b|" + _NOT + r"(?:accepted|reviewed)\b|\bunaccepted\b|\byet\s+to\s+be\s+(?:accepted|reviewed)\b"),
    ("not_sent", _NOT + r"(?:sent|requested)(?:\s+(?:to\s+the\s+client|yet))?\b|\bunsent\b" + _STILL_TO.format("sent")),
    ("not_counted", _NOT + r"(?:count(?:ed|s)?|included|in\s+the\s+totals?|part\s+of\s+the\s+totals?)\b"
                    r"|\b(?:left\s+out|excluded)(?:\s+(?:of|from)\s+(?:the\s+)?(?:totals?|boundary|inventory))?\b"
                    ),
    ("not_entered", _NOT + r"(?:been\s+)?entered\b" + _STILL_TO.format("entered")),
    ("not_examined", _NOT + r"(?:been\s+)?examined\b" + _STILL_TO.format("examined")),
    ("not_set", _NOT + r"(?:been\s+)?set\b(?!\s+aside)"),
    ("incomplete", _NOT + r"(?:complete|final)\b|\bincomplete\b|\bprovisional\b"),
    ("could_read", r"\bcould\s+(?:all\s+)?be\s+read\b|\b(?:was|were|been)\s+read\b"),
    ("not_read", _NOT + r"(?:be\s+)?read\b|\bunread(?:able)?\b|\bhalted\b|\bfailed\b|\brejected\b"),
    ("partly_read", r"\bpartly\s+read\b"),
    ("partly_accepted", r"\b(?:partly|partially)[\s-]+(?:accepted|reviewed)\b"),
    ("waiting", r"\b(?:waiting|pending|awaiting)(?:\s+(?:for\s+|on\s+)?(?:review|acceptance|accept))?\b(?!\s+(?:(?:on|for)\s+)?the\s+client)"
                r"|\b(?:needs?|requires?)\s+(?:to\s+be\s+)?(?:review\w*|accept\w*)\b|\bto\s+(?:be\s+)?(?:review|accept)(?:ed)?\b"),
    ("requested", r"\b(?:waiting|pending)\s+(?:on|for)\s+the\s+client\b|\bawaiting\s+the\s+client\b|\bwith\s+the\s+client\b"
                  r"|\brequested\b"),
    ("sent", r"\bsent\b|\b(?:went|gone)\s+(?:out\s+)?to\s+(?:the\s+)?client\b"),
    ("replied", r"\b(?:replied|responded)\b|\b(?:got|gotten|come|came)\s+back\s+to\s+us\b"
                r"|\b(?:client|they)\s+(?:(?:has|have|had|already|now)\s+)*answered\b|\bresponse\s+received\b"),  # the status
    ("resolved", r"\bresolved\b|\bclosed\b|\banswered\b"),
    ("open", r"\bopen\b|\boutstanding\b|\bunresolved\b"),
    ("covered", r"\bfull\s+set\b|\bno\s+gaps\b|\bfully\s+(?:backed|supported|evidenced)\b|\b(?:fully|completely|entirely)\s+covered\b|\bcovers?\s+(?:every|all)\b"),
    ("missing", r"\bnothing\b[^.;:]{0,30}?\breceived\b|\b(?:not|never)\s+(?:yet\s+)?(?:been\s+)?(?:received|supplied|provided|arrived)\b"
                r"|\b(?:not|never)\s+reached\b|\bmissing\b|\black(?:s|ed|ing)?\b|\bskipp?ed\b|\bno\s+(?:\w+\s+)?bills?\s+covers?\b|\bnot\s+covered\b|\buncovered\b|\bgaps\b|\bgap\s+in\b"),
    ("passed", r"\b(?:passed|cleared)\s+(?:the\s+)?review\b"),
    ("received", r"\b(?:received|arrived|supplied)\b|\b(?:come|came)\s+in\b"),
    ("signed_off", r"\bvalidated\b|\bsigned\b|\bcleared\b|\bchecked\b|\bvetted\b|\bagreed\b|\breplaced\b|\bsuperseded\b"
                   r"|\bready\s+(?:for|to)\s+(?:issue|sign\w*|submi\w+)\b|\bapproved\b|\bconfirmed\b|\bverified\b|\bsigned[\s-]+off\b|(?<!before )\bsign[\s-]?off\b|\bcertified\b|\bassured\b"),
    ("complete", r"\bfinal\b|\bcomplete\b|\ball\s+clear\b|\bfinished\b|\bdone\b"),
    ("withdrawn", r"\bwithdrawn\b"),
    ("set_aside", r"\bset[\s-]+aside\b"),
    ("counted", r"\bfeeds?\b|\b(?:goes|flows?|rolls?)\s+into\b|\bpart\s+of\b(?=\s+the\s+\d)|\bcounted\b|\bincluded\b|\bin\s+the\s+totals?\b|\bpart\s+of\s+the\s+totals?\b"),
    ("accepted", r"\baccepted\b|\breviewed\b"),
)
# what the client sent has come in; our request that went out is "sent" and says nothing of that
_GAVE = r"(?:sent|send|provided?|uploaded?|shared?|submitted|submit|forwarded|delivered|attached|given|gave|returned)"
_CLIENT_NOT = re.compile(
    rf"\b(?:client|they)\s+(?:(?:(?:has|have|had|did|is|are)\s*(?:not|n['’]t)|never)\s+|(?:has|have)\s+yet\s+to\s+)(?:(?:yet|been|also|even)\s+)*"
    rf"(?:(?P<reply>repl(?:ied|y)|respond(?:ed)?|answer(?:ed)?|(?:got|gotten|come|get)\s+back)|{_GAVE})\b", re.IGNORECASE)
_CLIENT_SENT = re.compile(
    rf"\b(?:client|they|supplier|utility)\s+(?:(?:has|have|had|did|already|now|since|just|also)\s+)*{_GAVE}\b"
    rf"|\b{_GAVE}\s+(?:in\s+|over\s+|back\s+)?by\s+(?:the\s+)?(?:client|supplier|utility)\b"
    rf"|\b(?P<thing>bills?|invoices?|files?|documents?|statements?)\s+(?:(?:has|have|had|was|were|is|are|already|now|been)\s+)+{_GAVE}\b",
    re.IGNORECASE)
_CONDITION = re.compile(r"\b(?:once|if|until|unless)\s+(?:it|they|you|that)\s+(?:is|are|has\s+been|have\s+been|gets?)\s+"
                        r"(?:accepted|reviewed)\b", re.IGNORECASE)
_SETUP_WORDS = re.compile(r"\b(?:in\s+scope|in\s+setup|reporting|period|engagement|facilit\w+|boundary)\b", re.IGNORECASE)
_STATES = tuple((key, re.compile(pattern, re.IGNORECASE)) for key, pattern in STATE_WORDS)
STATES = tuple(key for key, _ in STATE_WORDS)
_SAME_STATE = {"excluded": "not_counted", "not_yet_sent": "not_sent", "asked": "requested", "answered": "resolved"}

_COMPARE = re.compile(
    r"(?P<higher>\b(?:beats?|outstrips?|higher|greater|larger|bigger|more|above|exceed\w*|largest|most)\b)"
    r"|(?P<lower>\b(?:lower|smaller|less|fewer|below|smallest|least)\b|\bshort\s+of\b)"
    r"|(?P<equal>\b(?:ties?\s+(?:out\s+)?to|reconciles?|same|equals?|identical|match(?:es)?|agrees?)\b)"
    r"|(?P<different>\bdiffer\w*)", re.IGNORECASE)
_SUM = re.compile(r"\b(?:in\s+total|totals?|totall\w+|together|combined|in\s+all|altogether|sum|adds?\s+(?:up\s+)?to)\b"
                  r"(?<!the totals)(?!\s+of\s+the\s+totals)", re.IGNORECASE)
_QUANTIFIER = re.compile(r"\b(all|every|everything|each|both|none|nothing|neither|no|only|entire|whole|except|apart\s+from|other\s+than)\b",
                         re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:not|never|nor|without|cannot)\b|n['’]t\b", re.IGNORECASE)
_NEVER_TRUE = re.compile(  # nothing returns a change over time, a multiple, a ranking, an average or a yearly rate
    r"\baverag\w+|\bannuali[sz]\w+|\b(?:a|per|each)\s+(?:month|year|annum)\b|\b(?:summer|winter|spring|autumn|latest|earliest)\b"
    r"|\bmost\s+recent\b|\bpeak\w*|\bclimb\w*|\b(?:highest|lowest|largest|smallest|biggest)\b|\b(?:over|under)[\s-]?(?:stat|report)\w+"
    r"|\b(?:went|gone|go(?:es|ing)?)\s+(?:up|down)\b|\bincreas\w+|\bdecreas\w+|\brose\b|\brisen\b|\bfell\b|\bfallen\b"
    r"|\bdropped\b|\bgrew\b|\bdeclined\b|\b(?:last|previous|prior)\s+year\b|\byear[\s-](?:on|over)[\s-]year\b"
    r"|\b(?:thrice|doubled?(?![\s-]+count)|tripled?|halved|half|dozen|hundred|thousand|million|billion)\b"
    r"|\b\d+(?:\.\d+)?\s*(?:times\b|-?fold\b)", re.IGNORECASE)
_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
          "seventeen eighteen nineteen twenty").split()
_SPELLED = re.compile(r"\b(" + "|".join(_WORDS) + r")\b(?=\s+(?:(?!as\b|of\b|possible\b)\w+\s+){0,2}"
                      r"(?:documents?|bills?|values?|records?|requests?|months?|files?|sites?|facilit\w+|results?|totals?|lines?"
                      r"|items?|invoices?|sources?|findings?|checks?)\b)", re.IGNORECASE)
_SPELLED_GAPS = re.compile(r"\b(" + "|".join(_WORDS) + r")\b(?=\s+(?:\w+\s+){0,2}?gaps?\b)", re.IGNORECASE)
_EXEMPT = re.compile(r"\bat\s+all\b|\bonly\b(?=\s+(?:show|tell)\s+you)|\bfor\s+reference\s+only\b|\bits\s+totals?\b"
                     r"|\btotals\s*:|(?<=Scope 1 )total\b|(?<=Scope 2 )total\b|\bscopes?[\s-]*[123](?:\s*(?:and|&|\+)\s*[123]\b)?|\bISO\s*14064(?:-\d)?\b|\bSB\s*(?:253|219)\b"
                     r"|\bonly\s+(?:a\s+)?part\s+of\b|\bonly\b(?=\s+[\d.]+\s*%)|\bGWP[-\s]?100\b|\b(?:CO2e?|CH4|N2O|SF6|NF3)\b|\bpages?\s+\d+\b|\bp\.\s*\d+|\bno\.\s*\d+", re.IGNORECASE)
_GAS = re.compile(r"(?<!greenhouse )\bgas\b(?![\s-]+oil)", re.IGNORECASE)
_BOTH_SCOPES = re.compile(r"\bscopes?[\s-]*1\s*(?:and|&|\+)\s*2\b", re.IGNORECASE)
_MOST_OF = re.compile(r"\bmost\s+of\b", re.IGNORECASE)
# "by accepted bills …" says which bills a total is made of, not that every bill is accepted
_BY_ACCEPTED = re.compile(r"\b(?:by|from|using|counting|on)\s+(?:the\s+)?accepted\s+(?:bills|invoices|documents)\b",
                          re.IGNORECASE)
_SUGGESTED = re.compile(r"\b(?:suggest|propos|recommend)\w*", re.IGNORECASE)  # a suggestion is not what is accepted
_EVERYTHING = re.compile(r"\b(?:everything|nothing|anything|it\s+all)\b", re.IGNORECASE)
_APPROACH = re.compile(r"\b(operational\s+control|financial\s+control|equity[\s-]+share|AR[4-6])\b", re.IGNORECASE)
_NOT_A_COMPARISON = re.compile(r"\bif\s+you\s+agree\b|\b(?:listed|shown|set\s+out|given)\s+(?:above|below)\b"
                               r"|\bequals?\b(?=\s+[\d,.]+\s*(?:kWh|MWh|GJ|therms?|MMBtu|lb|kg)\b)", re.IGNORECASE)
_MONTH_COUNT = re.compile(r"\b(?:over\s+|across\s+|in\s+|for\s+)?(?:the\s+|(?P<all>all\s+))?(?P<count>\d{1,2}|[a-z]+)\s+months\b",
                          re.IGNORECASE)
_LIST_ITEM = re.compile(r"^[ \t]*(?:\d{1,2}[.)]|[-*•])[ \t]+", re.MULTILINE)
_NUMBER = re.compile(r"(?<![\w.])(?:\d[\d,]*(?:\.\d+)?|\.\d+)|(?<=[^\W\d])(?:\d[\d,]*\.\d+|\d{3,})")
_MONTH = (r"(?:(?-i:January|February|March|April|May|June|July|August|September|October|November|December)|"
          r"(?-i:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\b\.?)")
_A_UNIT = rf"(?i:{ask_claims.A_UNIT})"  # "2000 therms" is an amount, never a year
_YEAR = rf"(?:,?\s*\b((?:19|20)\d\d)\b(?!{_A_UNIT}))"
_DATE = re.compile(r"\b(\d{4}-\d\d(?:-\d\d)?|\d\d/\d\d/(?:\d{4}|\d\d)|\d\d/\d{4})\b")
_MONTHS = re.compile(rf"\b({_MONTH})(?![A-Za-z]){_YEAR}?(?:\s*(?:-|–|\bto\b|\bthrough\b|\buntil\b)\s*({_MONTH})(?![A-Za-z]){_YEAR}?)?")
_QUARTER = re.compile(r"\b(?:Q([1-4])|H([12]))\b|\b(first|second|third|fourth)\s+(quarter|half)\b", re.IGNORECASE)
_WHOLE_YEAR = re.compile(r"\b(?:whole|full|entire)[\s-]+(?:reporting\s+)?period\b|\bhalf[\s-]year\b|\b(?:annual(?:ly)?|yearly|(?:full|whole|entire|this|the|reporting|calendar|fiscal)[\s-]+year"
                         r"|reporting\s+period|(?:12|twelve)[\s-]months?)\b", re.IGNORECASE)
_BARE_YEAR = re.compile(r"\b(?:FY\s*)?((?:19|20)\d\d)\b(?![.,]\d)" + rf"(?!{_A_UNIT})")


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


def _file_names(records: Records) -> list[tuple[str, frozenset[str], re.Pattern[str]]]:
    """Each file name (and a distinctive stem), longest first, with the documents that have it."""

    if records.names is None:
        held: dict[str, set[str]] = {}
        for ref, doc in records.documents.items():
            stem = doc.name.rsplit(".", 1)[0]
            for name in [doc.name, *([stem] if len(stem) >= 6 and re.search(r"[-_]", stem) else [])]:
                held.setdefault(name.casefold(), set()).add(ref)
        records.names = [(name, frozenset(refs), re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", re.IGNORECASE))
                         for name, refs in sorted(held.items(), key=lambda item: -len(item[0]))]
    return records.names


def tokens(text: str, records: Records) -> tuple[list[Token], str]:
    """What the text says that must be backed, and the text with all of it blanked (to split into sentences)."""

    found: list[Token] = []
    # "Yes," / "No." before the answer proper says nothing the rest does not
    text = re.sub(r"^\s*(?:yes|no|not\s+yet)[.,:;](?=\s+\S)", lambda m: " " * len(m.group(0)), text, flags=re.IGNORECASE)
    low = text.casefold()
    for name, twins, pattern in _file_names(records):
        if name in low:  # only a name the text holds is searched for, so the cost grows with the documents, no faster
            text = _take(found, text, pattern, lambda m, twins=twins: Token("doc", m.start(), m.end(), twins))
    text = _take(found, text, re.compile(r"(?<![\w/.-])[\w-]+(?:\.[\w-]+)*\.(?:pdf|xlsx?|csv|docx?|png|jpe?g|tiff?)\b",
                                         re.IGNORECASE),
                 lambda m: Token("never", m.start(), m.end(), m.group(0)))
    for ref, (_, _, title) in records.requests.items():
        if len(title.split()) > 1:
            pattern = re.compile(r"(?<!\w)" + re.escape(title) + r"(?!\w)", re.IGNORECASE)
            found.extend(Token("req", m.start(), m.end(), ref, "title") for m in pattern.finditer(text))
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
    found.extend(Token("label", m.start(), m.end(), ("fuel", "natural gas")) for m in _GAS.finditer(text)
                 if not any(a <= m.start() < b for a, b, _ in fuels))
    found.extend(Token("label", m.start(), m.end(), ("scope", "2")) for m in _BOTH_SCOPES.finditer(text))
    text = ask_claims.REFRIGERANT.sub(lambda m: " " * len(m.group(0)), text)
    text = _EXEMPT.sub(lambda m: " " * len(m.group(0)), text)
    text = _NOT_A_COMPARISON.sub(lambda m: " " * len(m.group(0)), text)
    text = _take(found, text, _APPROACH, lambda m: Token("setup", m.start(), m.end(),
                                                         " ".join(m[1].casefold().replace("-", " ").split())))
    for name in records.setup:  # the client and its contacts, where the text names them
        if name in text.casefold():
            found.extend(Token("setup", m.start(), m.end(), name)
                         for m in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE))

    def all_months(m: re.Match[str]) -> Token | None:
        word = m["count"].lower()
        count = int(word) if word.isdigit() else _WORDS.index(word) if word in _WORDS else -1
        return (Token("period", m.start("all" if m["all"] else "count"), m.end(), ("whole", frozenset()))
                if count == len(records.months) and count > 1 else None)

    text = _take(found, text, _MONTH_COUNT, all_months)
    text = _LIST_ITEM.sub(lambda m: " " * len(m.group(0)), text)
    text = _take(found, text, _DATE, _date_token)
    text = _take(found, text, _MONTHS, _month_token)
    text = _take(found, text, _QUARTER, _quarter_token)
    text = _take(found, text, _WHOLE_YEAR, lambda m: Token("period", m.start(), m.end(), ("whole", frozenset())))
    text = _take(found, text, _BARE_YEAR, lambda m: Token("period", m.start(), m.end(), ("year", frozenset({m[1]}))))
    text = _CONDITION.sub(lambda m: " " * len(m.group(0)), text)  # "once it is accepted" states nothing
    text = _take(found, text, _CLIENT_NOT, lambda m: Token("state", m.start(), m.end(),
                                                           "not_replied" if m["reply"] else "not_from_client"))
    text = _take(found, text, _CLIENT_SENT, lambda m: None if m["thing"] and re.search(
        r"\b(?:requests?|asks?|asked)\b[^.;:\n]*$", m.string[:m.start()], re.IGNORECASE)
        else Token("state", m.start(), m.end(), "received" if m["thing"] else "from_client"))
    text = _take(found, text, _SPELLED_GAPS, lambda m: _number_token(m, str(_WORDS.index(m[1].lower()))))  # "gaps" is a state
    for key, pattern in _STATES:
        text = _take(found, text, pattern, lambda m, key=key: Token("state", m.start(), m.end(), key))
    text = _take(found, text, _NEVER_TRUE, lambda m: Token("never", m.start(), m.end(), m.group(0)))
    text = _take(found, text, _MOST_OF, lambda m: Token("compare", m.start(), m.end(), "most_of"))
    text = _take(found, text, _COMPARE, lambda m: Token("compare", m.start(), m.end(), m.lastgroup))
    text = _take(found, text, _SUM, lambda m: Token("sum", m.start(), m.end()))
    text = _take(found, text, _QUANTIFIER,
                 lambda m: Token("quantifier", m.start(), m.end(), m.group(0).casefold()))
    text = _take(found, text, _NEGATION, lambda m: Token("negation", m.start(), m.end()))
    text = _take(found, text, _NUMBER, lambda m: _number_token(m, m.group(0)))
    text = _take(found, text, _SPELLED, lambda m: _number_token(m, str(_WORDS.index(m[1].lower()))))
    return sorted(found, key=lambda t: t.start), text


def _number_token(m: re.Match[str], written: str) -> Token:
    number = _decimal(written)
    before = m.string[max(0, m.start() - 2):m.start()]
    if number is not None and re.search(r"(?:^|[\s(])[-−]$", before):  # "-7", never the dash of a range
        number = -number
    return Token("number", m.start(), m.end(), number, ask_claims.unit_after(m.string, m.end()))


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


def _titles(found: Sequence[Token], claimed: Collection[str]) -> list[Token]:
    """A request's title names that request only where a fact beside it is about the request; elsewhere its words are
    about what they say ("the June gas bill for Boise")."""

    titles = [t for t in found if t.unit == "title" and t.kind == "req" and t.value in claimed]
    return [t for t in found if not (t.kind == "req" and t.unit == "title" and t.value not in claimed)
            and (t.kind == "req" or not any(a.start <= t.start < a.end for a in titles))]


def _decimal(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value).replace(",", "").replace("_", "").strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() and abs(number.adjusted()) <= 30 else None


# --- checking one fact ----------------------------------------------------------------------------------------

class Problem(str):
    """Why an answer may not go out: what the model is told, and the fixed short name of the rule. Only the name is
    ever recorded: the text can hold words and figures of the answer."""

    rule: str

    def __new__(cls, rule: str, text: str) -> Problem:
        made = super().__new__(cls, text)
        made.rule = rule
        return made


class Wrong(Exception):
    """A fact that is not so; the message is what the model is told."""

    def __init__(self, rule: str, message: str) -> None:
        super().__init__(message)
        self.rule = rule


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
    total: bool = False  # a total a company's document states
    sides: list[str] = field(default_factory=list)  # of each figure checked, in order
    about: dict[Decimal, list[About]] = field(default_factory=dict)  # what each number is of
    held: list[dict[str, Any]] = field(default_factory=list)  # the records the fact was checked against
    proven: set[Decimal] = field(default_factory=set)  # differences this check worked out itself
    over: str = ""  # the set a set fact is over
    spans: list[tuple[int, int]] = field(default_factory=list)
    gaps: set[str] = field(default_factory=set)  # the checks a fact about missing months rests on
    settled: set[int] = field(default_factory=set)  # where the words start that the check worked out itself
    drafted: bool = False  # the words are the draft's, so are those places
    quoted: bool = False  # words a lookup gave as that document's own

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


def _named(item: tuple[str, str], tags: Collection[tuple[str, str]]) -> bool:
    """A label of the figure itself, or of the whole a share was worked from."""

    return _labelled(item, tags) or (("share", "yes") in tags and ("whole:" + item[0], item[1]) in tags)


def _labelled(item: tuple[str, str], tags: Collection[tuple[str, str]]) -> bool:
    """Whether a word of the text ("diesel", "Scope 1", "market-based") fits what a figure or record is about."""

    kind, value = item
    if kind == "fuel":
        return any(k == "fuel" and ask_fuels.fit(value, held) for k, held in tags)
    return item in tags


@dataclass(frozen=True)
class Place:
    """Where a fact's words stand: what the text says before and around them says what "all", "both" and "one" are of."""

    text: str = ""  # with its source markers blanked
    found: tuple[Token, ...] = ()
    marks: tuple[tuple[int, str], ...] = ()  # where each source marker starts, and its id
    start: int = 0
    end: int = 0
    sentences: tuple[tuple[int, int], ...] = ()

    @property
    def sentence(self) -> tuple[int, int]:
        held = [(a, b) for a, b in self.sentences if a < self.end and b > self.start]
        return (held[0][0], held[-1][1]) if held else (self.start, self.end)

    @property
    def words(self) -> str:
        return self.text[self.start:self.end]

    def spoken_of(self) -> list[str]:
        """The documents the sentence cites or names; where it has none, those of all the text before it."""

        start, end = self.sentence
        for a, b in ((start, end), (0, start)):
            at = [(m, ref) for m, ref in self.marks if a <= m < b + 1 and ref.startswith("doc:")]
            at += [(t.start, ref) for t in self.found if t.kind == "doc" and a <= t.start < b and len(t.value) == 1
                   for ref in t.value]
            if at:
                return list(dict.fromkeys(ref for _, ref in sorted(at)))
        return []

    def narrowed_to(self) -> tuple[set[str], set[tuple[str, str]]]:
        """(the facilities, the fuels and categories) the sentence speaks of, or else the nearest one before it."""

        for a, b in reversed([x for x in self.sentences if x[0] < self.end]):
            inside = [t for t in self.found if a <= t.start < b]
            sites = {t.value for t in inside if t.kind == "site"}
            labels = {t.value for t in inside if t.kind == "label" and t.value[0] in _NAMING}
            if sites or labels:
                return sites, labels
        return set(), set()


@dataclass(frozen=True)
class Side:
    """One of the two figures of a difference."""

    value: Decimal
    months: frozenset[str]
    tags: frozenset[tuple[str, str]]

    def of(self, kind: str) -> set[str]:
        return {v for k, v in self.tags if k == kind}


_THAN = re.compile(r"\b(?:than|against|versus|vs\.?|(?:compared|relative|next)\s+(?:with|to))(?!\w)", re.IGNORECASE)
_FIRST_THE_OTHER = re.compile(r"^\W*(?:(?:when\s+)?(?:compared|relative|next)\s+(?:with|to)|against|versus)\b[^,]*,", re.IGNORECASE)
_TAKES_THE_OTHER = re.compile(r"(?:above|below|exceed\w*|beats?|outstrips?|short\s+of)$", re.IGNORECASE)


def _zones(place: Place, word: Token) -> Callable[[int], bool]:
    """For a comparison, whether a position in the text belongs to what is said to be higher or lower (the subject), not
    to what it is compared with: "than B", "above B", "compared with B, …"."""

    text = place.text
    end = place.end or len(text)
    front = _FIRST_THE_OTHER.match(text[place.start:word.start])
    opening = place.start + front.end() if front else place.start
    if than := _THAN.search(text, word.end, end):
        after = than.start()
    elif not front and _TAKES_THE_OTHER.match(text[word.start:word.end]):
        after = word.start
    else:
        after = end
    return lambda at: opening <= at < after


@dataclass(frozen=True)
class About:
    """What one stated number is of, as the record says: what a name beside it in the text has to agree with."""

    owners: frozenset[str] = frozenset()  # files ("doc:ID") and facilities
    tags: frozenset[tuple[str, str]] = frozenset()
    months: frozenset[str] = frozenset()  # "2025-01"; empty: not said
    bill: bool = False  # a bill's own figure, not a summary's or a total


def own_site(records: Records, named: str) -> str:
    """The engagement's facility of that name; a name only a document gives is never listed as one."""

    return next((s for s in records.sites if s.casefold() == named.casefold()), "not one of the engagement's")


def gap_sites(records: Records) -> list[str]:
    named = {g.site.casefold() for g in records.gaps}
    return sorted(s for s in records.sites if s.casefold() in named)


def _member(records: Records, ref: str, number: str = "", labels: Mapping[str, str] | None = None) -> str:
    """One member of a group with its own state, whatever the group was asked about."""

    if doc := records.documents.get(ref):
        state = ("accepted" if doc.fields and all(doc.fields) else
                 "partly accepted" if any(doc.fields) else "not accepted")
        if number:
            held = [v.accepted for v in doc.values if str(v.number) == number]
            state = "accepted" if held and all(held) else "not accepted"
        flags = [word for word, true in (("withdrawn", doc.withdrawn), ("set aside", doc.aside),
                                         ("flagged as a possible duplicate", doc.flagged),
                                         (doc.read, bool(doc.read))) if true]
        about = [f"{doc.name}{': ' + number if number else ''}: {', '.join([state, *flags])}",
                 ", ".join(sorted(doc.sites)), _filed(doc.tags),
                 ", ".join(sorted({m for v in doc.values for m in v.months}))]
        return "; ".join(a for a in about if a)
    if ref in records.requests:
        return f"{records.requests[ref][2]}: {', '.join(sorted(records.requests[ref][1]))}"
    if ref in records.exclusions:
        return f"{records.excluded.get(ref) or (labels or {}).get(ref) or ref}: {records.exclusions[ref]}"
    return ref.removeprefix("site:")


def _gap_lines(gaps: Iterable[Gap], records: Records) -> list[str]:
    return [f"{own_site(records, g.site)}; {_filed(g.tags)}: no bill for {', '.join(sorted(g.months))}" for g in gaps]


class Checker:
    def __init__(self, records: Records, facts: Iterable[ask_claims.Fact],
                 labels: Mapping[str, str] | None = None, quotes: Collection[tuple[str, str]] = ()) -> None:
        self.records = records
        self.quotes = {(_base(ref), " ".join(said.split()).casefold()) for ref, said in quotes}
        self.labels = labels or {}  # each ref's source label, as the panel shows it
        self._read: dict[str, list[Token]] = {}  # each request's and exclusion's own text
        self.held: dict[str, list[ask_claims.Fact]] = {}
        for fact in facts:
            self.held.setdefault(_base(fact.ref), []).append(fact)

    # -- figures

    def figure(self, ref: str, written: str, unit: str, period: frozenset[str], sites: Collection[str],
               labels: Collection[tuple[str, str]], into: Checked, *,
               sum_said: bool = False, of_bills: bool = False, without: frozenset[str] = frozenset(),
               beside: Collection[str] = (), directed: bool = False) -> tuple[Decimal, Decimal, str]:
        """(the value as written, unrounded, its unit) of the figure ``written`` of the source ``ref``. ``without``: the
        months the sentence says have no bill; ``beside``: every facility the sentence names."""

        stated = _decimal(written)
        if stated is None:
            raise Wrong("figure_not_a_number", f"'{written}' is not a number.")
        ref = "" if ref in ("", "-") else _base(ref)
        doc = self.records.documents.get(ref)
        wanted = ask_claims.unit_name(unit) if unit.strip() else None
        found = []
        held = self.held.get(ref, [])
        if doc:  # the record's own values, accepted or not, whether or not a lookup offered them for sums
            held = [*held, *(ask_claims.Fact(v.number, ask_claims.unit_name(v.unit), ref, frozenset(
                {("month", _MONTH_NAMES[int(m[5:]) - 1]) for m in v.months} | {("year", m[:4]) for m in v.months}),
                v.number) for v in doc.values if v.number is not None)]
        screened = {f.raw for f in held if f.raw is not None and f.raw != f.value}
        for fact in held:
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
                if ("sum", "yes") in fact.tags and fact.get("month") and not period and fact.get("month") != {
                        _MONTH_NAMES[int(m[5:]) - 1] for m in self.records.months} and not (
                        ("bills", "yes") in fact.tags and of_bills) and not (without and fact.get("month") == {
                        _MONTH_NAMES[int(m[5:]) - 1] for m in self.records.months - without}):  # some months: says which
                    continue
                named = {k for k, _ in labels if k in ("scope", "category", "fuel")}
                spread = [{v for k, v in tags if k == kind} for kind in named]
                with_both = sum_said and {v for k, v in labels if k == "scope"} == {"2"} and any(k == "basis" for k, _ in labels)
                if not with_both and any(len(held) > 1 and not held <= {v for k, v in labels if k == kind}
                       for kind, held in zip(named, spread, strict=True) if kind != "fuel"):
                    continue
                if len(fact.get("site")) > 1 and sites and not fact.get("site") <= (
                        {*sites, *beside} if ("difference", "yes") in fact.tags else set(sites)):
                    continue
            if ":attention:" not in ref and not all(_named(item, tags) for item in labels
                                                    if not (item[0] == "side" and (fact.unit == "%" or (
                                                        directed and ("difference", "yes") in tags)))):
                continue
            found.append((fact, tags, here))
        if not found:
            there = [f for f in held if _grounds(stated, written, f)]
            rule = ("figure_not_at_source" if not there else
                    "figure_other_unit" if wanted is not None and all(f.unit != wanted for f in there) else "figure_wording")
            raise Wrong(rule, f"No lookup gives {written} {unit} for {ref or 'that'} with that site, period and wording.")
        units = {fact.unit for fact, _, _ in found}
        for fact, tags, here in found:
            into.number(stated, fact.unit)
            if stated < 0:
                into.number(-stated, fact.unit)
            into.owners.setdefault(stated, set()).update(here, {ref} if doc else set())
            into.tags |= tags
            into.sites |= here
            of_month = {m for m in (self.records.months | period)
                        if _MONTH_NAMES[int(m[5:]) - 1] in fact.get("month")
                        and (not fact.get("year") or m[:4] in fact.get("year"))}
            if doc:
                of_month = {m for v in doc.values if v.number == stated for m in v.months} or of_month
            if ("difference", "yes") in fact.tags and ref.startswith("calc:worked"):
                into.held.append(self._sides_record(fact))
            about = About(frozenset(here) | ({ref} if doc else frozenset()), frozenset(tags), frozenset(of_month),
                          bool(doc and doc.tags))
            for one in {stated, abs(stated)}:
                into.about.setdefault(one, []).append(about)
            into.held.append(self._figure_record(ref, fact, tags, here, of_month))
            if fact.unit == "%" or (directed and ("difference", "yes") in tags):  # "4.1% above what the company reported" names the other side
                into.tags |= {("side", "reported"), ("side", "recalculated")}
            names, years = fact.get("month"), fact.get("year")
            into.months |= {m for m in (self.records.months | period) if _MONTH_NAMES[int(m[5:]) - 1] in names
                            and (not years or m[:4] in years)}
        if doc:
            into.docs.add(ref)
            into.total |= any(v.number == stated and v.covers for v in doc.values)
            into.aggregate |= all(v.number != stated for v in doc.values)  # several of its records together
        if ref.startswith("req:"):
            into.reqs.add(ref)
        into.aggregate |= not doc or "sum" in {k for fact, _, _ in found for k, _ in fact.tags}
        into.months |= period
        fact = found[0][0]
        sides = {side for one, _, _ in found for side in one.get("side")}
        into.sides.append(next(iter(sides)) if len(sides) == 1 else "")
        return stated, fact.raw if fact.raw is not None else fact.value, next(iter(units))

    def _figure_record(self, ref: str, fact: ask_claims.Fact, tags: Collection[tuple[str, str]],
                       sites: Collection[str], months: Collection[str]) -> dict[str, Any]:
        if ref in self.records.documents:
            return self.record(ref)
        out: dict[str, Any] = {"of": self.labels.get(ref) or ref, "value": str(fact.value), "unit": fact.unit,
                               "facility": sorted(sites) or "the whole company"}
        for name, kind in (("scope", "scope"), ("kind", "side"), ("basis", "basis"), ("fuel", "fuel"), ("gas", "gas")):
            if said := sorted({v for k, v in tags if k == kind}):
                out[name] = said
        if whole := sorted(f"{k.removeprefix('whole:')} {v}" for k, v in tags if k.startswith("whole:")):
            out["a share of"] = whole
        if months:
            out["months"] = sorted(months)
        if ("setting", "tolerance") in tags:
            out["of"] = "the tolerance a reported and a recalculated figure may differ by"
        if ("pending", "yes") in tags:
            out["holds values not accepted yet"] = True
        return out

    def record(self, ref: str) -> dict[str, Any]:
        """One record as it stands now, for the second reading."""

        records = self.records
        if doc := records.documents.get(ref):
            state = ("accepted" if doc.fields and all(doc.fields) else
                     "partly accepted" if any(doc.fields) else "not accepted")
            out: dict[str, Any] = {"file": doc.name, "state": state, "facility": sorted(doc.sites),
                                   **{kind: value for kind, value in sorted(doc.tags)},
                                   "values": [{"value": str(v.number), "unit": v.unit, "months": sorted(v.months),
                                               "facility": v.site, "accepted": v.accepted,
                                               "in the totals": v.counted and not doc.aside,
                                               **({"company's stated total of": v.covers} if v.covers else {})}
                                              for v in doc.values[:12]]}
            if len(doc.values) > 12:
                out["values not listed"] = len(doc.values) - 12
            for word, true in (("withdrawn", doc.withdrawn), ("set aside", doc.aside),
                               ("flagged as a possible duplicate", doc.flagged), ("reading", doc.read)):
                if true:
                    out[word] = doc.read if word == "reading" else True
            if doc.by_client is not None:
                out["uploaded by"] = "the client" if doc.by_client else "our own team, not the client"
            return {**out, **self._when(ref)}
        if ref in records.requests:
            number, states, title = records.requests[ref]
            replies, files, text = records.asked.get(ref, (0, 0, ""))
            return {"request": title, "number": number, "state": sorted(states), "asks for": text,
                    "replies from the client": replies, "files from the client": files, **self._when(ref)}
        if ref in records.exclusions:
            return {"exclusion": self.labels.get(ref) or ref, "left out": records.excluded.get(ref, ""),
                    "review": records.exclusions[ref], **self._when(ref)}
        for gap in records.gaps:
            if gap.ref == ref:
                return {**dict(sorted(gap.tags)), "facility": own_site(records, gap.site),
                        "months with no bill": sorted(gap.months)}
        if ref in records.duplicate_checks:
            return {"possible duplicates": [records.documents[f"doc:{d}"].name for d in records.duplicate_checks[ref]
                                            if f"doc:{d}" in records.documents]}
        if ref in ("eng:setup", "meth:gwp", "meth:consolidation_approach"):
            return {"engagement": records.about}
        out = {"of": self.labels.get(ref) or ref}
        if ref.startswith("line:"):
            out["left out of the totals"] = ref in records.lines_left_out
        if values := [{"value": str(f.value), "unit": f.unit, **{
                k: f.get(k).pop() if len(f.get(k)) == 1 else sorted(f.get(k)) for k in sorted({k for k, _ in f.tags if ":" not in k})}}
                for f in self.held.get(ref, [])[:8]]:
            out["figures"] = values
        return out

    def _when(self, ref: str) -> dict[str, Any]:
        """What happened to a record and on which date; a date in its own text is not one of these."""

        return {"dates of what happened to it": self.records.dates.get(ref) or "not known"}

    def _same_period(self, period: frozenset[str], fact: ask_claims.Fact) -> bool:
        names = fact.get("month")
        if not names:  # a total: only of the whole reporting period
            return period == self.records.months
        years = fact.get("year")
        return {_MONTH_NAMES[int(m[5:]) - 1] for m in period} == names and (not years or {m[:4] for m in period} <= years)

    # -- states

    def holds(self, state: str, ref: str, written: str, months: frozenset[str] = frozenset()) -> bool:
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
            part = bool(written)
            if months and not part:  # the words give some months of a file that holds more of them
                held = [v for v in values if v.months & months]
                part = bool(held) and len(held) < len(values)
                values = held if part else values
            accepted = [v.accepted for v in values] if part else [*doc.fields] or [v.accepted for v in values]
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
                "received": not doc.withdrawn,
                "from_client": doc.by_client is True and not doc.withdrawn,
                "passed": bool(accepted) and all(accepted),
                "could_read": doc.read not in ("halted", "not_read"),
                "not_all_accepted": not all(accepted),
            }.get(state, False)
        if ref in records.requests:
            replies, files, _ = records.asked.get(ref, (0, 0, ""))
            if state in ("received", "from_client", "replied"):  # from the client, never that our request went out
                return (replies if state == "replied" else files) > 0
            if state in ("not_replied", "not_from_client"):  # only of a request that was sent
                return self.holds("sent", ref, "") and (replies if state == "not_replied" else files) == 0
            return bool(records.requests[ref][1] & set({
                "not_sent": ("not_yet_sent", "draft"), "requested": ("requested",), "sent": ("requested", "resolved"),
                "resolved": ("resolved",), "open": ("not_yet_sent", "draft", "requested"), "withdrawn": ("withdrawn",),
                "waiting": ("requested",)}.get(state, ())))
        if ref in records.exclusions:
            status = records.exclusions[ref]
            return (state == "not_counted" or (state == "accepted" and status == "accepted")
                    or (state in ("not_accepted", "waiting") and status != "accepted"))
        if ref.startswith("line:attention:") or ref.startswith("calc:attention:") or ref.startswith("req:attention:"):
            return state in _ATTENTION_STATES.get(ref.rsplit(":", 1)[-1], ())
        if state == "incomplete" and any(("inputs open", "yes") in f.tags for f in self.held.get(ref, [])):
            return True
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

    def check(self, claim: Any, span_tokens: Sequence[Token], said: Sequence[Token] = (), sentence: str = "",
              place: Place | None = None) -> Checked:
        """``span_tokens``: what the fact's own words hold; ``said`` and ``sentence``: the whole sentence around them."""

        out = self._check(claim, span_tokens, said, sentence, place or Place())
        self._settle(out, span_tokens, place or Place())
        return out

    def _check(self, claim: Any, span_tokens: Sequence[Token], said: Sequence[Token], sentence: str, place: Place) -> Checked:
        kind, state = claim.kind.strip().lower(), _SAME_STATE.get(claim.state.strip().lower(), claim.state.strip().lower())
        if kind not in KINDS:
            raise Wrong("fact_kind", f"'{claim.kind}' is not a kind of fact.")
        out = Checked(kind, claim.words, excepting=any(
            t.kind == "quantifier" and t.value in ("except", "apart from", "other than") for t in span_tokens))
        period = period_of(claim.period)
        subjects = [(s.id.strip().strip("[]"), s.value.strip(), s.unit.strip()) for s in claim.subjects]
        sites = {ref[5:].casefold() for ref, _, _ in subjects if ref.startswith("site:")}
        unknown = sites - {s.casefold() for s in self.records.sites}
        if unknown:
            raise Wrong("unknown_facility", f"There is no facility {', '.join(unknown)}.")
        words_sites = {t.value for t in span_tokens if t.kind == "site"} or {t.value for t in said if t.kind == "site"}
        narrows = kind in ("count", "none", "all", "only", "state") and state != "missing"
        if narrows and sites - {t.value for t in said if t.kind == "site"}:
            raise Wrong("narrowed_facility", "The fact is narrowed to a facility the sentence does not name: name it.")
        if narrows and period and not any(t.kind == "period" for t in said):
            raise Wrong("narrowed_months", "The fact is narrowed to months the sentence does not give: give them.")
        sites |= {t.value for t in span_tokens if t.kind == "site"}
        labels = {t.value for t in span_tokens if t.kind == "label"}
        sources = [(_base(ref), value, unit) for ref, value, unit in subjects
                   if not ref.startswith("site:") and ref not in SETS]
        sets = [ref for ref, _, _ in subjects if ref in SETS]
        if kind == "state" and not state:  # what is said is still read from the words, and the second reading judges it
            kind = out.kind = "figure"
        if len(sources) == 1 and ":attention:" in sources[0][0] and kind in ("figure", "state", "count"):
            return self._attention(out, state, claim, sources[0], span_tokens, said)
        if kind == "all" and state and (named := self._of_those_named(out, state, claim, sources, span_tokens, said, place)):
            return named
        if kind in ("state", "all") and len(sources) == 1 and sources[0][0] in self.records.documents and not any(
                t.kind == "site" for t in span_tokens) and (rest := _OTHER_MONTHS.search(place.words)):
            return self._other_months(out, state, sources[0][0], rest, span_tokens)
        if kind in ("state", "all") and state and _THE_OTHERS.search(place.words) and all(
                ref in self.records.documents for ref, _, _ in sources):
            return self._the_others(out, state, sources, sites, labels, span_tokens, place)
        if kind == "count" and (found := self._of_checks(out, claim, sources, span_tokens, place)):
            return found
        if state == "covered" and self._bills_held(out, period, sources, span_tokens):
            return out
        held = {v.covers for ref, _, _ in sources if ref in self.records.documents for v in self.records.documents[ref].values if v.covers}
        scope, basis = ({v for k, v in labels if k == one} for one in ("scope", "basis"))
        if kind == "missing" and held and any(
                covered.startswith(f"scope{n}") and (not basis or not covered[6:].strip() or covered[6:].strip() in basis)
                for covered in held for n in scope):
            raise Wrong("missing_not_so", "That document does state that total.")
        if kind == "missing" and re.search(r"\b(?:bills?|invoices?)\b", claim.words, re.IGNORECASE) and not any(
                t.kind == "negation" or (t.kind == "state" and t.value == "missing") or (t.kind == "quantifier") for t in said) \
                and not _ABSENT.search(sentence):
            raise Wrong("missing_not_in_words", "The words do not say that the bill is missing.")
        if kind == "missing" or (state == "missing" and kind in ("none", "all", "only", "count")) or state == "covered":
            only = any(t.kind == "quantifier" and t.value == "only" for t in span_tokens)
            present = not any(t.kind == "negation" or (t.kind == "state" and t.value == "missing")
                              or (t.kind == "quantifier" and t.value in ("no", "none", "nothing", "neither"))
                              for t in span_tokens)
            return self._missing(
                out, kind, state, claim, period, sites, labels, sources, only, present,
                {t.value for t in span_tokens if t.kind == "site"},
                frozenset().union(*(t.value[1] for t in span_tokens if t.kind == "period" and t.value[0] == "months")),
                {t.value for t in said if t.kind in ("site", "label")}, of_sites="facilities" in sets)
        if kind in ("count", "none", "all", "only"):
            given = [t for t in span_tokens if t.kind == "period"]
            months = frozenset(m for t in given if t.value[0] == "months" for m in self.records.months
                               if m in t.value[1] or "????" + m[4:] in t.value[1])
            nouns = {name for name, pattern in _NOUNS if pattern.search(sentence)}
            bills = bool(re.search(r"\b(?:bills?|invoices?)\b", sentence, re.IGNORECASE))
            if nouns == {"documents", "values"} and _HOLDS_VALUES.search(claim.words):  # "five bills have values waiting"
                nouns = {"documents"}
            if len(nouns) == 1 and len(sets) <= 1:  # the words themselves name the set
                sets = [*nouns]
            one_file = sets[0] if len(sets) == 1 else ""
            if one_file == "values" and len(sources) == 1 and not any(t.kind == "doc" for t in said):
                raise Wrong("narrowed_file", "The fact is narrowed to one file the sentence does not name: name it.")
            return self._set(out, kind, state, claim, period or months, sites | words_sites, labels, sets, sources,
                             nouns=nouns, bills=bills,
                             everything=bool(_EVERYTHING.search(sentence)) or not sources)
        narrow = [(k, v) for k, v in labels if k != "side" or kind != "comparison"]
        if kind == "sum" and len(sources) == 1 and sources[0][0].startswith("calc:worked"):
            kind = out.kind = "figure"  # the lookup's own sum, named by its id
        figures = [(ref, value or claim.value.strip()) for ref, value, _ in sources if value or claim.value.strip()]
        if kind == "figure" and len(figures) > 1 and len({ref for ref, _ in figures}) > 1 and not (
                len({_decimal(value) for _, value in figures}) == 1 and all(ref in self.records.documents for ref, _ in figures)
                and any(t.kind == "quantifier" and t.value in ("each", "both") for t in span_tokens)):
            raise Wrong("several_figures_in_one_fact", "Give one figure fact for each source and its figure.")
        if kind in ("figure", "sum", "comparison"):
            each: list[tuple[Any, ...]] = []
            ranked = kind == "comparison" and len(sources) > 2
            bills_said = bool(re.search(r"\bbills\b", sentence, re.IGNORECASE))
            absent = frozenset(m for t in said if t.kind == "period" and t.value[0] == "months" for m in self.records.months
                               if _says(t.value[1], m)) if _ABSENT.search(sentence) else frozenset()
            for ref, value, unit in sources:
                stated = value or (claim.value.strip() if kind == "figure" else "")
                if not stated:  # a source named without a figure backs no number
                    continue
                if kind == "figure" and ref.endswith("_total"):
                    stated = self._signed(ref, stated, unit or claim.unit, said)
                own_labels = narrow if kind == "figure" and len(sources) == 1 else []
                each.append((ref, *self.figure(ref, stated, unit or (claim.unit if kind == "figure" else ""),
                                               period if not ranked and (kind != "sum" or len(sources) == 1) else frozenset(),
                                               sites if len(sources) == 1 else (), own_labels, out,
                                               sum_said=any(t.kind == "sum" for t in span_tokens),
                                               of_bills=bills_said, without=absent,
                                               directed=kind == "figure" and ref.endswith("_total") and any(
                                                   t.kind == "compare" and t.value in ("higher", "lower") for t in span_tokens),
                                               beside={t.value for t in said if t.kind == "site"})))
            if not sources:
                raise Wrong("figure_without_source", "A figure fact names no source.")
            if kind == "sum":
                self._sum(out, claim, each, span_tokens)
            if ranked:
                self._ranked(out, claim, each, span_tokens)
            elif kind == "comparison":
                self._comparison(out, claim, each, span_tokens)
                self._like_for_like(out, each, span_tokens, said, place)
                if out.direction in ("higher", "lower") and not ranked:
                    self._in_order(each, span_tokens, out.sides)
        if kind in ("figure", "sum") and any(t.kind == "number" and t.value in out.numbers for t in span_tokens):
            self._of_its_months(claim.kind, sources, span_tokens, out)
        if kind == "figure" and len(sources) == 1 and sources[0][0].startswith("line:") and ":attention:" not in sources[0][0]:
            named_ = {t.value[0] for t in said if t.kind == "label"}
            scope = {t for t in ask_claims.tags_of_ref(sources[0][0]) if t[0] == "scope"}
            others = any(ref.startswith("line:") and ref != sources[0][0] and ":attention:" not in ref
                         and scope <= set(ask_claims.tags_of_ref(ref)) for ref in self.held)
            if others and "scope" in named_ and not named_ & {"fuel", "category", "refrigerant", "flow"}:
                raise Wrong("line_figure_as_scope", "That is one line's figure, not the scope's: name its fuel or category.")
        # the engagement's own set-up speaks of its period and facilities, never of what bills there are
        if "eng:setup" in {ref for ref, _, _ in sources} and _SETUP_WORDS.search(claim.words):
            out.months |= self.records.months
            out.sites |= {s.casefold() for s in self.records.sites}
        word = next((t for t in span_tokens if t.kind == "compare" and t.value in ("higher", "lower")), None)
        if kind == "figure" and word and len(sources) == 1 and sources[0][0].endswith("_total"):
            own = {side: f for f in self.held.get(sources[0][0], []) for side in f.get("side")
                   if side in ("reported", "recalculated") and len(f.get("side")) == 1 and ("difference", "yes") not in f.tags}
            signed = [f.value for f in self.held.get(sources[0][0], []) if f.value and (
                f.unit == "%" or ("difference", "yes") in f.tags) and any(
                f.unit in units and n and abs(round(f.value, 1)) == abs(round(n, 1)) for n, units in out.numbers.items())]
            if signed:  # recalculated minus reported
                whose = self._company_side(place, word)
                if not whose:
                    raise Wrong("comparison_sides_unknown", "Say which is higher, the recalculated figure or the reported one.")
                out.direction = "higher" if (signed[0] > 0) == (whose == "recalculated") else "lower"
                out.held.append({**{f"{side} total": str(f.value) for side, f in sorted(own.items())},
                                 "the higher of the two": "recalculated" if signed[0] > 0 else "reported (the client's own)"})
        if kind == "figure" and len(sources) == 1 and sources[0][0].startswith("calc:worked"):
            self._which_side(out, sources[0][0], span_tokens, said, word, place)
        out.subjects = len(sources)
        out.refs = {ref for ref, _, _ in sources}
        for ref, _, _ in sources:
            out.tags |= ask_claims.tags_of_ref(ref)
            if ref.endswith(":attention:reported") or (state == "not_entered" and ref.endswith("_total")):
                out.tags.add(("side", "reported"))
        if state and kind != "comparison":
            if not sources:
                raise Wrong("state_without_record", f"Which record is {state}?")
            written = {t.value for t in said if t.kind == "number"}
            months = frozenset(m for t in ([t for t in span_tokens if t.kind == "period"] or said)
                               if t.kind == "period" and t.value[0] == "months" for m in self.records.months if _says(t.value[1], m))
            accepted_setup = state == "accepted" and any(t.kind == "setup" for t in said)
            for ref, value, _ in sources:  # a file's state is the whole file's unless the words give the part
                if not (accepted_setup and ref in ("eng:setup", "meth:gwp")) and not self.holds(
                        state, ref, value if _decimal(value) in written else "", months):
                    raise Wrong("state_not_so", f"The record of {ref} does not say it is {state.replace('_', ' ')}.")
            told = labels or {t.value for t in said if t.kind == "label"}
            if any(ref in self.records.documents or ref in self.records.requests for ref, _, _ in sources):
                self._every_one(state, sources, sites | words_sites, {x for x in told if x[0] != "side"}, months, said,
                                sentence)
            out.states.add(state)
            if state == "incomplete":
                self._open_inputs(out, [ref for ref, _, _ in sources], span_tokens, place.words)
        if state or not claim.value.strip():
            out.held += [self.record(ref) for ref, _, _ in sources]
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
                pair = [f"doc:{d}" for d in self.records.duplicate_checks[ref] if f"doc:{d}" in self.records.documents]
                out.docs |= set(pair)
                shown = [self.records.documents[d].values for d in pair]
                if shown:  # what every one of them shows: the same month, the same amount
                    out.months |= frozenset.intersection(*(frozenset(m for v in values for m in v.months) for values in shown))
                    for number, measure in set.intersection(*({(v.number, ask_claims.unit_name(v.unit)) for v in values if v.number is not None}
                                                              for values in shown)):
                        out.number(number, measure)
        self._own_words(out, [ref for ref, _, _ in sources], span_tokens, sentence, place)
        if period and not out.months >= period and not (period == self.records.months and any(
                t.kind == "period" and t.start in out.settled for t in span_tokens)):
            raise Wrong("period_not_of_records", f"The period {claim.period} is not that of the records named.")
        return out

    # -- what the sentence and the records say, whatever form the fact was given in

    def _signed(self, ref: str, written: str, unit: str, said: Sequence[Token]) -> str:
        """"149 lower" of a difference held as -149: its size, where the sentence gives a direction. Which way it goes is
        checked against the sign; a figure the source holds as written is left alone."""

        value, wanted = _decimal(written), ask_claims.unit_name(unit) if unit.strip() else None
        held = [f for f in self.held.get(ref, []) if wanted is None or f.unit == wanted]
        if value is None or value <= 0 or any(_grounds(value, written, f) for f in held) or not any(
                t.kind == "compare" and t.value in ("higher", "lower") for t in said):
            return written
        return f"-{written}" if any(_grounds(-value, f"-{written}", f) and (f.unit == "%" or ("difference", "yes") in f.tags)
                                    for f in held) else written

    def _attention(self, out: Checked, state: str, claim: Any, source: tuple[str, str, str],
                   span_tokens: Sequence[Token], said: Sequence[Token]) -> Checked:
        """An item of the list of what needs attention: its own count, of its own kind of thing, in its own state."""

        ref, value, unit = source
        key = ref.rsplit(":", 1)[-1]
        noun, counted = _ATTENTION_COUNTS.get(key, ("", ""))
        if state and not self.holds(state, ref, ""):
            raise Wrong("state_not_so", f"The record of {ref} does not say it is {state.replace('_', ' ')}.")
        if noun and {name for name, pattern in _NOUNS if pattern.search(claim.words)} - {noun}:
            raise Wrong("set_not_of_words", f"That counts {counted}: say so.")
        own = set(_ATTENTION_STATES.get(key, ()))
        words = {t.value for t in said if t.kind == "state"}
        if own and not own & words:
            raise Wrong("state_not_in_words", f"That counts {counted}: say so.")
        narrow = _ATTENTION_OWN.get(key)
        if narrow and narrow not in words:  # "2 requests are open": only where no other request is
            for wider in words & own:
                there = [r for r in self.records.requests if self.holds(wider, r, "")]
                if {str(f.value) for f in self.held.get(ref, []) if not f.unit} != {str(len(there))}:
                    raise Wrong("state_not_in_words", f"That counts {counted}: say so.")
                out.held.append({f"requests that are {wider.replace('_', ' ')}, in the whole engagement":
                                 [_member(self.records, r) for r in there]})
        counts = [str(t.value) for t in span_tokens if t.kind == "number"]
        if value := value or claim.value.strip() or (counts[0] if len(counts) == 1 else ""):
            self.figure(ref, value, unit, frozenset(), (), [], out)
        out.states |= {*own, *([state] if state else [])}
        out.refs, out.subjects, out.aggregate = {ref}, 1, True
        if key == "reported":
            out.tags.add(("side", "reported"))
        out.held.append({"of the whole engagement": counted or ref,
                         "count": [str(f.value) for f in self.held.get(ref, [])][:2]} if counted else self.record(ref))
        return out

    def _of_those_named(self, out: Checked, state: str, claim: Any, sources: Sequence[tuple[str, str, str]],
                        span_tokens: Sequence[Token], said: Sequence[Token], place: Place) -> Checked | None:
        """"All three values are accepted" under three bills is of those bills: each is checked. None when the words
        speak of a whole set."""

        phrase = _OF_THOSE.search(place.words)
        listed = {ref for ref, _, _ in sources}
        if not phrase or not listed or not all(ref in self.records.documents for ref in listed):
            return None
        noun, word = phrase["noun"] or "", (phrase["count"] or "").lower()
        count = 2 if phrase["both"] else int(word) if word.isdigit() else _WORDS.index(word) if word else 0
        if (noun and not count and not phrase["them"]) or any(
                t.kind in ("site", "period", "doc") or (t.kind == "label" and t.value[0] in _NAMING) for t in span_tokens):
            return None  # "all values are", "all three gas bills are": every one there is
        if set(place.spoken_of()) != listed:
            return None
        docs = {ref: self.records.documents[ref] for ref in listed}
        values = [v for doc in docs.values() for v in doc.values if v.number is not None]
        sizes = {len(listed)} if not noun or _DOCUMENT_NOUN.match(noun) else {len(values)} if _HELD_NOUN.match(noun) else set()
        if not sizes:
            return None
        given = _decimal(claim.value.strip()) if claim.value.strip() else None
        if (count and count not in sizes) or (given is not None and given not in sizes):
            raise Wrong("count_wrong", f"There are {len(listed)} documents there with {len(values)} values.")
        if not count:  # "bills are held for … and all are accepted": no other bill of those months is left unsaid
            months = {m for v in values for m in v.months}
            told = {m for t in said if t.kind == "period" and t.value[0] == "months" for m in self.records.months
                    if _says(t.value[1], m)}
            about = {(doc.tags, doc.sites) for doc in docs.values()}
            others = [ref for ref, doc in self.records.documents.items() if ref not in docs and (doc.tags, doc.sites) in about
                      and (told or months) & {m for v in doc.values for m in v.months}]
            if not told <= months or any(not self.holds(state, ref, "") for ref in others):
                raise Wrong("state_not_of_all", f"Not every one of those is {state.replace('_', ' ')}: name the ones that are.")
        for ref in sorted(listed):
            if not self.holds(state, ref, ""):
                raise Wrong("all_not_so", f"Not every one of those is {state.replace('_', ' ')}.")
            out.held.append(self.record(ref))
        for number in {count, int(given or 0)} - {0}:
            out.number(Decimal(number), "")
        out.docs |= listed
        out.sites |= {s.casefold() for doc in docs.values() for s in doc.sites}
        out.tags |= {t for doc in docs.values() for t in doc.tags}
        out.months |= {m for v in values for m in v.months}
        out.states.add(state)
        out.subjects, out.every = len(listed), True
        return out

    def _the_others(self, out: Checked, state: str, sources: Sequence[tuple[str, str, str]], sites: set[str],
                    labels: set[tuple[str, str]], span_tokens: Sequence[Token], place: Place) -> Checked:
        """"The other gas bills are accepted": every one there is, less those the text has just spoken of."""

        noun = _COUNTED_NOUN.search(place.words)
        named = place.spoken_of()
        if not named or not noun or any(t.kind == "period" for t in span_tokens):
            raise Wrong("others_not_known", "Say which documents those are.")
        group = {ref for ref, _ in self.universe("documents", sites, labels, frozenset())
                 if not noun["bills"] or self.records.documents[ref].tags}
        others = group - set(named)
        if not set(named) <= group or not others or not {ref for ref, _, _ in sources} <= others:
            raise Wrong("others_not_known", "Those named before are not all of the same kind: say which documents those are.")
        if any(not self.holds(state, ref, "") for ref in others):
            raise Wrong("all_not_so", f"Not every one of the others is {state.replace('_', ' ')}.")
        if (many := _OTHERS_COUNTED.search(place.words)) and _count(many[1]) != len(others):
            raise Wrong("count_wrong", f"There are {len(others)} others, not {many[1]}.")
        if many:
            out.number(Decimal(len(others)), "")
        out.held += [self.record(ref) for ref in sorted(others)]
        for doc in (self.records.documents[ref] for ref in others):
            out.sites |= {s.casefold() for s in doc.sites}
            out.tags |= doc.tags
            out.months |= {m for v in doc.values for m in v.months}
        out.docs |= others
        out.tags |= labels
        out.states.add(state)
        out.every = out.aggregate = True
        out.refs, out.subjects = set(others), len(others)
        return out

    def _other_months(self, out: Checked, state: str, ref: str, rest: re.Match[str], span_tokens: Sequence[Token]) -> Checked:
        """"In that file, January is accepted and the other three months are not": each month of the file is looked at."""

        doc = self.records.documents[ref]
        held = {m: [v.accepted for v in doc.values if m in v.months] for v in doc.values for m in v.months}
        given = {m for t in span_tokens if t.kind == "period" and t.value[0] == "months"
                 for m in held if _says(t.value[1], m)}
        others = set(held) - given
        if state not in ("partly_accepted", "accepted") or not given or not others or any(
                not all(held[m]) for m in given) or any(any(held[m]) for m in others):
            raise Wrong("others_not_known", "Give the months that are accepted and the months that are not.")
        if rest[1]:
            if _count(rest[1]) != len(others):
                raise Wrong("count_wrong", f"There are {len(others)} other months, not {rest[1]}.")
            out.number(Decimal(len(others)), "")
        out.docs, out.refs, out.subjects, out.kind = {ref}, {ref}, 1, "state"
        out.sites |= {s.casefold() for s in doc.sites}
        out.tags |= doc.tags
        out.months |= given
        out.states |= {"accepted", "partly_accepted"}
        out.held.append(self.record(ref))
        return out

    def _of_checks(self, out: Checked, claim: Any, sources: Sequence[tuple[str, str, str]], span_tokens: Sequence[Token],
                   place: Place) -> Checked | None:
        """"Yes, one" beside a quality check: how many there are. Duplicates are counted over all there are; "one thing"
        over everything still open on that facility's records of that fuel. None when the words count something else."""

        checks = {ref for ref, _, _ in sources}
        records = self.records
        pairs = checks <= set(records.duplicate_checks)
        gaps = [g for g in records.gaps if g.ref in checks]
        thing = bool(_A_THING.search(place.words))
        if not checks or any(pattern.search(place.words) for _, pattern in _NOUNS) or not (pairs or len(gaps) == len(checks) == 1):
            return None
        if any(t.kind in ("site", "label", "period", "state") and t.value != "duplicate" for t in span_tokens):
            return None
        if pairs and not thing:
            there = len(records.duplicate_checks)
            out.held.append({"possible duplicates found in the whole engagement": there})
        elif thing and gaps:
            about = {t for t in gaps[0].tags if t[0] in ("category", "fuel")}
            site = gaps[0].site.casefold()
            docs = [ref for ref, _ in self.universe("documents", {site}, about, frozenset())]
            unsettled = [ref for ref in docs if not self.holds("accepted", ref, "")
                         or records.documents[ref].read in ("halted", "partly_read")]
            flagged = [ref for ref, held in records.duplicate_checks.items() if held & {d.removeprefix("doc:") for d in docs}]
            there = len(self.gaps({site}, about)) + len(unsettled) + len(flagged)
            out.held.append({"records of that facility and fuel": [_member(records, ref) for ref in docs],
                             "months with no bill": _gap_lines(self.gaps({site}, about), records)})
        else:
            return None
        stated = _decimal(claim.value.strip())
        given = {int(w) if w.isdigit() else _WORDS.index(w) for w in re.findall(rf"\b(?:{_COUNT_WORD})\b", place.words.lower())}
        if stated is None or given != {int(stated)} or stated != there or there != len(checks):
            raise Wrong("count_wrong", f"There are {there}, not {claim.value or 'that'}.")
        out.number(stated, "")
        out.held += [self.record(ref) for ref in sorted(checks)]
        out.refs = checks
        if pairs:
            out.states.add("duplicate")
            out.docs |= {f"doc:{d}" for ref in checks for d in records.duplicate_checks[ref]}
        out.aggregate = True
        return out

    def _bills_held(self, out: Checked, period: frozenset[str], sources: Sequence[tuple[str, str, str]],
                    span_tokens: Sequence[Token]) -> bool:
        """"Bills are held for January and March": each month has one of the bills listed. Nothing is said of the rest."""

        docs = {ref for ref, _, _ in sources}
        if not docs or not period or not all(ref in self.records.documents for ref in docs) or any(
                t.kind in ("state", "quantifier", "negation", "never") or (t.kind == "period" and t.value[0] == "whole")
                for t in span_tokens):
            return False
        named = {t.value for t in span_tokens if t.kind == "site"}
        labels = {t.value for t in span_tokens if t.kind == "label" and t.value[0] in _NAMING}
        held = {m for ref in docs for v in self.records.documents[ref].values for m in v.months}
        # of each facility and each fuel the words name, a bill of its own for every month
        for site in named or {""}:
            for kind in {k for k, _ in labels} or {""}:
                for item in [x for x in labels if x[0] == kind] or [None]:
                    there = {m for ref in docs for doc in [self.records.documents[ref]] if item is None or _labelled(item, doc.tags)
                             for v in doc.values if not site or site == v.site.casefold()
                             or (not v.site and {site} == {s.casefold() for s in doc.sites}) for m in v.months}
                    if not period <= there:
                        raise Wrong("none_missing_not_so", "Not every one of those months has a bill of that facility and fuel.")
        if any(self.records.documents[ref].withdrawn for ref in docs):
            raise Wrong("none_missing_not_so", "Months are missing there.")
        out.kind, out.docs, out.subjects = "state", docs, len(docs)
        out.months |= held
        for ref in docs:
            out.sites |= {s.casefold() for s in self.records.documents[ref].sites}
            out.tags |= self.records.documents[ref].tags
            out.held.append(self.record(ref))
        out.states.add("received")
        return True

    def _ranked(self, out: Checked, claim: Any, each: Sequence[tuple[Any, ...]], span_tokens: Sequence[Token]) -> None:
        """"A uses the most electricity": A's figure against every bill of every other facility, not only those given."""

        direction = claim.state.strip().lower()
        labels = {t.value for t in span_tokens if t.kind == "label" and t.value[0] in _NAMING}
        sites = [{s for f in self.held.get(ref, []) for s in f.get("site") if _grounds(shown, str(shown), f)}
                 for ref, shown, *_ in each]
        named = {t.value for t in span_tokens if t.kind == "site"}
        units = {unit for *_, unit in each}
        if direction not in ("higher", "lower") or not labels or len(units) != 1 or any(len(s) != 1 for s in sites) \
                or named != sites[0]:
            raise Wrong("comparison_shape", "Name the facility whose figure comes first, and what is compared.")
        given = {next(iter(s)): raw for s, (_, _, raw, _) in zip(sites, each, strict=True)}
        every: dict[str, Decimal] = {}
        once: dict[str, Decimal] = {}  # the same, with only one of each possible duplicate
        over: dict[str, set[str]] = {}
        again = {f"doc:{d}" for pair in self.records.duplicate_checks.values()
                 for d in sorted(d for d in pair if f"doc:{d}" in self.records.documents
                                 and not self.records.documents[f"doc:{d}"].aside)[1:]}
        for ref, _ in self.universe("documents", (), labels, frozenset()):
            doc = self.records.documents[ref]
            for v in doc.values if not (doc.aside or doc.withdrawn) else ():
                if ask_claims.unit_name(v.unit) not in units or not v.site or v.number is None:
                    raise Wrong("ranking_not_known", "Not every bill there can be compared: give the figures alone.")
                at = v.site.casefold()
                every[at] = every.get(at, Decimal(0)) + v.number
                once[at] = once.get(at, Decimal(0)) + (Decimal(0) if ref in again else v.number)
                over.setdefault(at, set()).update(v.months)
        first = next(iter(sites[0]))
        others = (every if direction == "higher" else given).items()
        right = len(given) == len(each) and set(every) == set(given) and all(
            (given[first] > most if direction == "higher" else every[first] < most) for site, most in others if site != first)
        if right and any(not (once[first] > every[at] if direction == "higher" else every[first] < once[at])
                         for at in every if at != first):
            raise Wrong("ranking_not_known", "It turns on bills that may be duplicates: say so and give the figures alone.")
        if not right:
            raise Wrong("comparison_wrong", f"The bills do not show that the first facility's is the {direction[:-2]}est.")
        out.direction = direction
        out.held.append({"total of every bill of each facility": {
            own_site(self.records, s): {"total": str(n), "months with a bill": sorted(over[s]),
                                        **({"total with each possible duplicate once": str(once[s])} if once[s] != n else {})}
            for s, n in every.items()}, "unit": next(iter(units))})

    def _of_its_months(self, kind: str, sources: Sequence[tuple[str, str, str]], span_tokens: Sequence[Token],
                       out: Checked) -> None:
        """A sum said to be of some months is of all its months and no others."""

        worked = all(ref.startswith("calc:worked") for ref, _, _ in sources)
        written = [t.value[1] for t in span_tokens if t.kind == "period" and t.value[0] == "months"]
        own = {m for about in out.about.values() for one in about for m in one.months
               if not worked or ("sum", "yes") in one.tags}
        if not written or not own or not (worked or kind.strip().lower() == "sum"):
            return
        said = {m for m in self.records.months | own if any(_says(given, m) for given in written)}
        if said != own:
            raise Wrong("sum_of_other_months", "That sum is of other months: give the months it is of.")

    def _sides(self, fact: ask_claims.Fact) -> tuple[Side, Side] | None:
        """The two figures a worked difference is between, the higher one first: as ``calculate`` kept them, or else the
        only two figures held that give it. None when they cannot be told."""

        def months(one: ask_claims.Fact | ask_claims.Tags) -> frozenset[str]:
            tags = one.tags if isinstance(one, ask_claims.Fact) else one
            names, years = ({v for k, v in tags if k == kind} for kind in ("month", "year"))
            return frozenset(m for m in self.records.months if _MONTH_NAMES[int(m[5:]) - 1] in names and (
                not years or m[:4] in years)) if names else self.records.months

        kept = []
        for which in ("first:", "second:"):
            tags = frozenset((k.removeprefix(which), v) for k, v in fact.tags if k.startswith(which))
            if value := next((v for k, v in tags if k == "value"), None):
                kept.append(Side(Decimal(value), months(tags), tags - {("value", value)}))
        if len(kept) != 2:
            held = [(f.value, Side(f.value, months(f), f.tags)) for facts in self.held.values() for f in facts
                    if f.unit == fact.unit and len(f.get("site")) == 1 and ("difference", "yes") not in f.tags]
            pairs = {(a, b) for x, a in held for y, b in held if a.of("site") | b.of("site") == fact.get("site")
                     and x - y == abs(fact.value) and (a.of("site") != b.of("site") or len(fact.get("site")) == 1)}
            if len({(frozenset(a.of("site")), a.months, frozenset(b.of("site")), b.months) for a, b in pairs}) != 1:
                return None
            kept = list(next(iter(pairs)))
        return (kept[0], kept[1]) if kept[0].value >= kept[1].value else (kept[1], kept[0])

    def _sides_record(self, fact: ask_claims.Fact) -> dict[str, Any]:
        sides = self._sides(fact)
        if sides is None:
            return {"difference between": "two figures that are not known, so which is higher is not known"}
        return {"difference between": [
            {"amount": str(one.value), "unit": fact.unit, "facility": [own_site(self.records, s) for s in sorted(one.of("site"))],
             "months": sorted(one.months), **{k: sorted(one.of(k)) for k in ("scope", "category", "fuel", "side", "basis") if one.of(k)}}
            for one in sides], "the higher one": "the first"}

    def _which_side(self, out: Checked, ref: str, span_tokens: Sequence[Token], said: Sequence[Token], word: Token | None,
                    place: Place) -> None:
        """Which of the two figures of a worked difference is the higher: the words must name each on its own side, and
        two facilities are compared over the same months, which are named when they are not the whole period. "The gap
        between A and B" says no direction, and the months are held to all the same."""

        facts = [f for f in self.held.get(ref, []) if ("difference", "yes") in f.tags and abs(f.value) in {abs(n) for n in out.numbers}]
        if not facts:
            return
        sides = self._sides(facts[0])
        if sides is None:
            raise Wrong("comparison_sides_unknown", "Which of the two is higher is not known: give the two figures instead.")
        first, second = sides
        if first.months != second.months:
            self._not_alike(place)
        zone = _zones(place, word) if word else lambda at: True

        def told(kind: str, one: Side, subject: bool) -> bool | None:
            """Whether what the words name there is that figure's; None when they name nothing that tells the two apart."""

            named: set[str] = set()
            for t in span_tokens:
                if zone(t.start) != subject:
                    continue
                if kind == "month" and t.kind == "period" and t.value[0] == "months":
                    named |= {m for m in self.records.months if _says(t.value[1], m)}
                elif kind == "site" and t.kind == "site":
                    named.add(t.value)
                elif t.kind == "label" and t.value[0] == kind:
                    named.add(t.value[1])
            return None if not named else named == set(one.months if kind == "month" else one.of(kind))

        apart = [k for k in ("site", "scope", "category", "fuel", "refrigerant", "flow", "basis") if first.of(k) != second.of(k)]
        if self._of_all_held(place, [(one.of("site"), one.months, one.tags) for one in sides]):
            pass  # "on the bills held": of every bill each has, whatever its months; the second reading gets them
        elif first.months != second.months and self._gaps_told(place, sides):
            pass  # both totals stand in the sentence, and the answer says which months the one or the other lacks
        elif first.months != second.months:
            if not word:
                if not self._each_its_months(span_tokens, first, second, place):
                    raise Wrong("comparison_other_months", "The two figures are of different months: give each with its own months.")
            elif None in (told("month", first, True), told("month", first, False)):
                raise Wrong("comparison_other_months", "The two figures are of different months: give each with its own months.")
            apart.append("month")
        else:
            own = [t for t in span_tokens if t.kind == "period"] or [t for t in said if t.kind == "period"]
            whole = any(t.value[0] == "whole" for t in own)
            given = {m for t in own if t.value[0] == "months" for m in self.records.months if _says(t.value[1], m)}
            if (given and given != first.months) or (first.months != self.records.months and (not given or whole)):
                raise Wrong("comparison_months_not_said", "Say which months the two figures are of: " + ", ".join(sorted(first.months)) + ".")
        if not word:
            return
        ways = []
        for higher in (True, False):
            subject, other = (first, second) if higher else (second, first)
            seen = [x for k in apart for x in (told(k, subject, True), told(k, other, False))]
            if any(x is not None for x in seen) and not any(x is False for x in seen):
                ways.append("higher" if higher else "lower")
        if len(ways) != 1:
            raise Wrong("comparison_sides_unknown", "The words do not name the two figures each on its own side of the comparison.")
        if ways[0] != word.value:
            raise Wrong("comparison_wrong", f"It is the other way round: {first.value} is the higher, {second.value} the lower.")
        out.direction = word.value

    def _not_alike(self, place: Place) -> None:
        """The answer calls two figures of different months like for like."""

        for m in _LIKE_FOR_LIKE.finditer(place.text):
            if not re.search(r"(?:\b(?:not|never|no|cannot|neither|without)|n['’]t)\b[^.;:\n]*$", place.text[:m.start()], re.IGNORECASE):
                raise Wrong("comparison_other_months", "The two figures are of different months, so they are not compared like for like.")

    def _each_its_months(self, tokens_: Sequence[Token], first: Side, second: Side, place: Place) -> bool:
        """"The gap between A in March and B in April", "in March A …, B in April": each facility beside its own figure's
        months. Of one facility, the months of both are given."""

        dated = [t for t in tokens_ if t.kind == "period" and t.value[0] == "months"]

        def given(some: Iterable[Token]) -> set[str]:
            return {m for t in some for m in self.records.months if _says(t.value[1], m)}

        if first.of("site") == second.of("site"):
            return given(dated) == set(first.months | second.months)
        named: dict[str, int] = {}
        for t in tokens_:
            if t.kind == "site":
                named.setdefault(t.value, t.start)
        if len(named) != 2:
            return False
        (one, at), (other, then) = sorted(named.items(), key=lambda x: x[1])
        before, between, after = (given(t for t in dated if a <= t.start < b) for a, b in ((0, at), (at, then), (then, len(place.text) + 1)))
        if before and between:
            return False
        own = {one: before or between, other: after}
        return all(side.months == own.get(next(iter(side.of("site")), "")) for side in (first, second))

    def _gaps_told(self, place: Place, sides: Sequence[Side]) -> bool:
        """Whether the answer itself gives both figures beside the difference, and says for each facility every month of
        the reporting period its figure has no bill for."""

        start, end = place.sentence
        if any(t.kind == "period" and start <= t.start < end for t in place.found):
            return False  # the totals are of all the months each has, not of one that is named
        if not {abs(one.value) for one in sides} <= {abs(t.value) for t in place.found if t.kind == "number" and t.value is not None and start <= t.start < end}:
            return False
        for one in sides:
            lacks = self.records.months - one.months
            told = {m for a, b in place.sentences if _ABSENT.search(place.text[a:b])
                    and {t.value for t in place.found if t.kind == "site" and a <= t.start < b} == one.of("site")
                    and all(t.value in one.tags for t in place.found  # no bill of another fuel
                            if t.kind == "label" and t.value[0] in ("fuel", "category") and a <= t.start < b)
                    for t in place.found if t.kind == "period" and t.value[0] == "months" and a <= t.start < b
                    for m in self.records.months if _says(t.value[1], m)}
            if not lacks <= told:
                return False
        return True

    def _of_all_held(self, place: Place, sides: Sequence[tuple[Collection[str], frozenset[str], Collection[tuple[str, str]]]]) -> bool:
        """"On the bills held": each figure is of every month its facility has a bill of that kind for."""

        start, end = place.sentence
        if not _BILLS_HELD.search(place.text[start:end]) or any(
                t.kind == "period" and t.value[0] == "months" and start <= t.start < end for t in place.found):
            return False  # with a month named it is of that month, not of every bill held
        for sites, months, tags in sides:
            kinds = [t for t in tags if t[0] in _NAMING and t[0] != "scope"]
            have = {m for ref, _ in self.universe("values", sites, kinds, frozenset()) for doc in [self.records.documents[ref]]
                    if not (doc.aside or doc.withdrawn) for v in doc.values if v.site.casefold() in sites for m in v.months}
            if not sites or not have or months != have:
                return False
        return True

    def _company_side(self, place: Place, word: Token) -> str:
        """Whose figure the words say is higher or lower: "reported" (the client's own) or "recalculated"; "" when they
        do not say, or name one side twice."""

        words = _WHOSE_RECORDS.sub(lambda m: " " * len(m.group(0)), place.words)
        zone = _zones(place, word)
        client = str(self.records.about.get("client") or "")
        theirs = [*_THEIRS.finditer(words), *(re.finditer(rf"(?<!\w){re.escape(client)}(?!\w)", words, re.IGNORECASE) if client else ())]
        found: dict[bool, set[str]] = {True: set(), False: set()}
        for side, matches in (("reported", theirs), ("recalculated", _OURS.finditer(words))):
            for m in matches:
                found[zone(place.start + m.start())].add(side)
        subject, other = found[True], found[False]
        if len(subject) == 1 and not subject & other:
            return next(iter(subject))
        if not subject and len(other) == 1:
            return "recalculated" if other == {"reported"} else "reported"
        if other or not (which := _WHICH_IS.search(place.text[place.sentence[0]:word.start])):
            return ""
        # "it was reported as A and recalculates to B, which is lower": of the one named last, in its own part of the sentence
        last = re.split(r"[,;:]|\b(?:and|but|while)\b", which[1].rstrip(" ,"))[-1]
        named = {side for side, pattern in (("reported", _THEIRS), ("recalculated", _OURS)) if pattern.search(last)}
        return next(iter(named)) if len(named) == 1 and not _THAN.search(last) else ""

    def _open_inputs(self, out: Checked, refs: Sequence[str], span_tokens: Sequence[Token], words: str) -> None:
        """A total with inputs open is the recalculated one; the categories named must be ones with values waiting."""

        if not all(ref.startswith(("calc:", "line:")) for ref in refs):
            return
        out.tags.add(("side", "recalculated"))
        scopes = {v for ref in refs for k, v in (*ask_claims.tags_of_ref(ref), *(
            t for f in self.held.get(ref, []) for t in f.tags)) if k == "scope"}
        for item in {t.value for t in span_tokens if t.kind == "label" and t.value[0] == "category"}:
            waiting = [ref for ref, doc in self.records.documents.items() if item in doc.tags and not all(doc.fields)
                       and {v for k, v in doc.tags if k == "scope"} & scopes]
            if waiting:
                out.tags.add(item)
                out.held += [self.record(ref) for ref in waiting[:12]]
        if _WHY_OPEN.search(words) and (waiting := [
                ref for ref, doc in self.records.documents.items() if not all(doc.fields)
                and {v for k, v in doc.tags if k == "scope"} & scopes]):
            out.states |= {"waiting", "not_accepted"}
            out.held += [self.record(ref) for ref in waiting[:12]]
        if re.search(r"\binputs?\b[^.;:]{0,20}\bopen\b", words, re.IGNORECASE):
            out.states.add("open")

    def _own_words(self, out: Checked, refs: Sequence[str], span_tokens: Sequence[Token], sentence: str, place: Place) -> None:
        """What an exclusion, a request or the set-up says itself: its dates, facility and fuel are so as written."""

        records = self.records
        self._its_dates(out, refs, span_tokens, place)
        written: list[Token] = []
        if any(ref in records.requests for ref in refs) and not (_ASKED.search(sentence) or any(
                t.kind == "state" and all(self.holds(t.value, ref, "") for ref in refs) for t in span_tokens)):
            return  # what was asked for is said of the request, never of a bill that is here
        for ref in refs:
            if said := (records.excluded.get(ref) if ref in records.exclusions else
                        self._asks_for(ref) if ref in records.requests else ""):
                written += self._tokens_of(ref, said)
        months = {m for t in written if t.kind == "period" and t.value[0] == "months" for m in t.value[1]}
        dated = {m for m in months if m[:4] != "????"}
        whole = {m for m in records.months if _says(months, m)}
        if len(refs) == 1 or all(ref in records.exclusions for ref in refs):
            out.months |= dated | whole
            out.sites |= {t.value for t in written if t.kind == "site"}
            out.tags |= {t.value for t in written if t.kind == "label" and t.value[0] in _NAMING}
        if dated and records.months and refs and all(ref in records.exclusions for ref in refs) and (
                side := re.search(r"\b(before|after)\s+(?:the\s+)?(?:reporting\s+)?period\b", place.words, re.IGNORECASE)) and not (
                max(dated) < min(records.months) if side[1].lower() == "before" else min(dated) > max(records.months)):
            raise Wrong("period_not_of_records", f"The record's own date is not {side[1].lower()} the reporting period.")
        for t in span_tokens:
            if t.kind != "period" or t.value[0] != "whole" or not dated or not all(ref in records.exclusions for ref in refs):
                continue
            side = re.search(r"\b(before|after)\s+(?:the\s+)?$", place.text[:t.start], re.IGNORECASE)
            if side and records.months:
                out.settled.add(t.start)
        if refs and all(ref in records.exclusions for ref in refs):  # "it closed in October": the exclusion's own word, no state
            own_words = " ".join(records.excluded.get(ref, "") for ref in refs).casefold()
            out.settled |= {t.start for t in span_tokens if t.kind == "state" and t.value in ("resolved", "complete")
                            and re.search(rf"\b{re.escape(place.text[t.start:t.end].casefold())}\b", own_words)}
        if "eng:setup" in refs and records.months and not any(pattern.search(sentence) for name, pattern in _NOUNS
                                                              if name in ("documents", "values", "requests")):
            given = {m for t in span_tokens if t.kind == "period" and t.value[0] == "months" for m in t.value[1]}
            dates = set(re.findall(r"\b\d\d/\d\d/\d{2,4}\b", place.words)) - set(records.about.get("reporting period") or ())
            ends = [_year_month(str(day)) for day in records.about.get("reporting period") or ()]
            if _PERIOD_IS.search(place.words) and given and (dates or given not in (
                    {min(records.months), max(records.months)}, set(records.months))) and ends:
                raise Wrong("setup_period", "That is not the reporting period.")
            for t in span_tokens:  # "three facilities": all the engagement has
                if t.kind == "number" and t.value == len(records.sites) and re.match(
                        r"\s+(?:sites?|facilit(?:y|ies))\b(?!\s+(?:with|that|have|has|are|is|lack))", place.text[t.end:], re.IGNORECASE):
                    out.number(t.value, "")
            if not dates and given in ({min(records.months), max(records.months)}, set(records.months)):
                out.months |= records.months
        known = (records.requests, records.exclusions, records.documents)
        if out.kind == "state" and refs and all(any(ref in held for held in known) for ref in refs):  # a state word all are in
            if "duplicate" in out.states:  # "a second upload of X": X is the other of the pair
                out.docs |= {f"doc:{d}" for pair in records.duplicate_checks.values()
                             if {ref.removeprefix("doc:") for ref in refs} <= pair for d in pair}
            out.states |= {t.value for t in span_tokens if t.kind == "state" and all(self.holds(t.value, ref, "") for ref in refs)}

    def _asks_for(self, ref: str) -> str:
        return f"{self.records.requests[ref][2]}. {self.records.asked.get(ref, (0, 0, ''))[2]}"

    def _tokens_of(self, ref: str, said: str) -> list[Token]:
        """What a record's own text says, read once for all the facts about it."""

        if ref not in self._read:
            self._read[ref] = tokens(said, replace(self.records, requests={}, names=_file_names(self.records)))[0]
        return self._read[ref]

    def _its_dates(self, out: Checked, refs: Sequence[str], span_tokens: Sequence[Token], place: Place) -> None:
        """A date in a record's own text or on a bill ("receipts for August") is not when the record was sent, answered,
        accepted or left out: a date said of such an event has to be that event's own."""

        records = self.records
        if not refs or not all(any(ref in held for held in (records.requests, records.exclusions, records.documents)) for ref in refs):
            return
        for t in span_tokens:
            if t.kind != "period" or t.value[0] != "months":
                continue
            before = place.text[place.sentence[0]:t.start]
            event = _EVENT_DATE.search(before)
            if not event:
                continue
            if all(ref in records.documents for ref in refs) and not (_A_DAY.fullmatch(place.text[t.start:t.end]) or _ARRIVED.search(event[0])):
                continue  # "accepted in March": the bills of March
            if all(ref in records.exclusions and event[1].casefold() in records.excluded.get(ref, "").casefold() for ref in refs):
                continue  # "closed in October": what the exclusion itself says
            kind = next((name for name, pattern in _EVENTS if pattern.search(event[0])), "")
            for ref in refs:
                real = records.dates.get(ref, {}).get(kind, "")
                day = _A_DAY.fullmatch(place.text[t.start:t.end])
                if not real or not _says(t.value[1], real[:7]) or (day and _iso(day[0]) != real):
                    raise Wrong("date_not_of_event", f"No record gives that as the date of '{kind}': leave the date out.")
            out.settled.add(t.start)
        if any(ref in records.exclusions for ref in refs):
            for t in span_tokens:
                if t.kind == "period" and t.value[0] == "months" and re.search(r"\bnot\s+(?:in|on|during)\s+$|\b(?:until|from|since)\s+$", place.text[:t.start], re.IGNORECASE):
                    raise Wrong("date_not_of_event", "The record does not say that of the date: give its own words.")

    def _settle(self, out: Checked, span_tokens: Sequence[Token], place: Place) -> None:
        """The small words of a fact that holds: "both", "the one bill", "no reply", and a document's own quoted words."""

        records = self.records
        docs = [records.documents[ref] for ref in out.docs if ref in records.documents]
        for t in span_tokens:
            after = place.text[t.end:t.end + 60]
            if t.kind == "quantifier" and t.value in ("every", "each", "all") and "covered" in out.states and re.match(
                    r"\s+(?:the\s+)?months?\b", after) and out.months >= records.months:
                out.settled.add(t.start)
            elif t.kind == "quantifier" and t.value == "both" and len(docs) == 1 and out.kind in ("figure", "state"):
                held = [v for v in docs[0].values if v.number is not None]
                named = {x.value for x in span_tokens if x.kind == "site"}
                noun = re.match(r"\s+(?:the\s+)?([\w-]+)", after)
                if len(held) == 2 and noun and _HELD_NOUN.match(noun[1]) and all({v.site.casefold()} == named for v in held if named):
                    out.settled.add(t.start)
            elif t.kind == "number" and out.docs and t.value == len(out.docs) and _THE_ONLY.search(place.text[:t.start]) and (
                    noun := _COUNTED_NOUN.match(after)):
                sites, labels = place.narrowed_to()
                there = {ref for ref, _ in self.universe("documents", sites, labels, frozenset())
                         if not noun["bills"] or records.documents[ref].tags}
                if (sites or labels) and there == out.docs:
                    out.settled.add(t.start)
                    out.held.append({"every document of": sorted(sites | {v for _, v in labels}),
                                     "documents": [_member(records, ref) for ref in sorted(there)]})
            elif t.kind == "quantifier" and t.value == "no" and len(out.reqs) == 1 and (asked := records.asked.get(next(iter(out.reqs)))) \
                    and (what := _NO_REPLY.match(place.text, t.start)):
                if asked[0 if what["reply"] else 1] == 0:
                    out.settled.add(t.start)
                    out.held.append({"replies to the request": asked[0], "files sent in reply": asked[1]})
        for ref in out.reqs:
            replies, files, _ = records.asked.get(ref, (0, 0, ""))
            for came in _A_REPLY.finditer(place.words):
                if (replies if came["reply"] else files) == 0:
                    raise Wrong("state_not_so", "Nothing of that kind came from the client on that request.")
            for none in _NO_REPLY.finditer(place.words):
                if (replies if none["reply"] else files) or (none["reply"] and not self.holds("sent", ref, "") and not
                                                             self.holds("resolved", ref, "")):
                    raise Wrong("state_not_so", "That request has a reply, or it was never sent.")
        if quote := _QUOTE.search(place.words):
            said = " ".join(quote[1].split()).casefold()
            for ref in sorted(out.docs & {held for held, _ in self.quotes}):
                if (ref, said) in self.quotes:
                    out.quoted = True
                    out.settled |= {t.start for t in span_tokens if place.start + quote.start() <= t.start < place.start + quote.end()}
                    out.held.append({"file": records.documents[ref].name, "its own words": quote[1]})

    def _sum(self, out: Checked, claim: Any, each: Sequence[tuple[Any, ...]], span_tokens: Sequence[Token] = ()) -> None:
        total = claim.value.strip()
        stated = _decimal(total)
        if len(each) < 2 or stated is None or len({unit for *_, unit in each}) != 1:
            raise Wrong("sum_shape", "A sum needs two or more figures in one unit and their total.")
        exact = sum((raw for _, _, raw, _ in each), Decimal(0))
        if not _grounds(stated, total, ask_claims.Fact(exact, raw=exact)):
            raise Wrong("sum_wrong", f"Those figures add up to {exact}, not {total}.")
        said, own = ({v for k, v in found if k == "scope"} for found in (
            {t.value for t in span_tokens if t.kind == "label"}, {t for ref, *_ in each for t in ask_claims.tags_of_ref(ref)}))
        if said and own and said != own:
            raise Wrong("sum_of_other_scopes", f"Those are figures of Scope {' and '.join(sorted(own))}: say so.")
        out.number(stated, each[0][3])
        out.about[stated] = [self._both(out)]
        out.proven.add(stated)
        out.aggregate = True

    def _comparison(self, out: Checked, claim: Any, each: Sequence[tuple[Any, ...]],
                    span_tokens: Sequence[Token] = ()) -> None:
        direction = claim.state.strip().lower()
        if len(each) != 2 or direction not in ("higher", "lower", "equal", "different") or each[0][3] != each[1][3]:
            raise Wrong("comparison_shape", "A comparison needs two figures in one unit and higher, lower, equal or different.")
        (first, shown_a, a, unit), (second, shown_b, b, _) = each
        right = {"higher": a > b, "lower": a < b, "equal": shown_a == shown_b, "different": shown_a != shown_b}
        if not right[direction]:
            raise Wrong("comparison_wrong", f"The first figure ({a}) is not {direction} than the second ({b}).")
        told = [t.value[1] for t in span_tokens if t.kind == "label" and t.value[0] == "side"]
        if len(told) > 1 and len(set(told)) == 1 and len(set(out.sides)) == 2 and all(out.sides):
            raise Wrong("comparison_sides", "One of the two is the reported figure and the other the recalculated one: say which.")
        out.direction = direction
        if claim.value.strip():
            stated = _decimal(claim.value)
            gap = abs(a - b)
            percent = claim.unit.strip() in ("%", "percent")
            exact = gap / abs(b) * 100 if percent and b else gap
            if stated is None or not _grounds(abs(stated), claim.value.strip(), ask_claims.Fact(exact, raw=exact)):
                raise Wrong("difference_wrong", f"The two differ by {exact}, not {claim.value}.")
            out.number(stated, "%" if percent else unit)
            out.about[stated] = [self._both(out)]
            out.proven |= {stated, abs(stated)}
        def called(side: tuple[Any, ...]) -> str:
            ref = _base(side[0])
            doc = self.records.documents.get(ref)
            return doc.name if doc else self.labels.get(ref) or ref

        out.held.append({"compared": f"{a} {unit} ({called(each[0])}) is {direction} than {b} {unit} ({called(each[1])})",
                         "difference": str(abs(a - b)),
                         **({"percent of the second": str(round(abs(a - b) / abs(b) * 100, 2))} if b else {})})

    def _like_for_like(self, out: Checked, each: Sequence[tuple[Any, ...]], span_tokens: Sequence[Token],
                       said: Sequence[Token], place: Place) -> None:
        """Two facilities' figures of different months are compared only where the words give the months or the files of
        both; and the company's own total is never called ours, whatever the words for it."""

        if out.direction not in ("higher", "lower"):
            return
        a, b = (next(iter(out.about.get(shown, [])), About()) for _, shown, *_ in each)
        word = next((t for t in span_tokens if t.kind == "compare" and t.value in ("higher", "lower")), None)
        sites = [{o for o in one.owners if not o.startswith("doc:")} for one in (a, b)]
        if a.months and b.months and a.months != b.months and sites[0] != sites[1]:
            self._not_alike(place)
            if self._of_all_held(place, [(owners, one.months, one.tags) for owners, one in zip(sites, (a, b), strict=True)]) or self._gaps_told(
                    place, [Side(shown, one.months, one.tags | {("site", o) for o in owners}) for owners, one, (_, shown, *_) in zip(
                        sites, (a, b), each, strict=True)]):
                return
            files = {ref for t in said if t.kind == "doc" for ref in t.value}
            own = [Side(shown, one.months, frozenset(("site", o) for o in owners)) for owners, one, (_, shown, *_) in zip(
                sites, (a, b), each, strict=True)]
            if not {_base(ref) for ref, *_ in each} <= files and not self._each_its_months(said, own[0], own[1], place):
                raise Wrong("comparison_other_months", "The two figures are of different months: give each with its own months.")
        if word and set(out.sides) == {"reported", "recalculated"} and self._company_side(place, word) not in ("", out.sides[0]):
            raise Wrong("comparison_order", "Say it the way round the fact does: the first figure's side first, then the second's.")
        for (ref, *_), one in zip(each, (a, b), strict=True):
            if one.months:
                out.held.append({"of": self.labels.get(_base(ref)) or _base(ref), "months": sorted(one.months),
                                 "facility": [own_site(self.records, o) for o in sorted(one.owners) if not o.startswith("doc:")]})

    def _both(self, out: Checked) -> About:
        """What a sum or a difference of the figures checked so far is of: both sides' files and facilities."""

        held = [one for found in out.about.values() for one in found]
        return About(frozenset().union(*(a.owners for a in held)), frozenset().union(*(a.tags for a in held)),
                     frozenset().union(*(a.months for a in held)))

    def _in_order(self, each: Sequence[tuple[Any, ...]], span_tokens: Sequence[Token], sides: Sequence[str]) -> None:
        """The words must say it the way round the fact does: "A is higher than B", never B's side first."""

        def held(ref: str) -> tuple[set[str], set[tuple[str, str]]]:
            doc = self.records.documents.get(ref)
            sites = {s.casefold() for s in doc.sites} if doc else set()
            sites |= {s for f in self.held.get(ref, []) for s in f.get("site")}
            if ref in self.records.line_sites:
                sites.add(self.records.line_sites[ref])
            tags = set(ask_claims.tags_of_ref(ref)) | set(doc.tags if doc else ())
            return sites, tags | {t for f in self.held.get(ref, []) for t in f.tags}

        def dated(ref: str, months: Collection[str]) -> bool:
            doc = self.records.documents.get(ref)
            return any(m == had or (m[:4] == "????" and m[5:] == had[5:])
                       for v in (doc.values if doc else ()) for had in v.months for m in months)

        first, second = ((ref, shown, *held(ref), side) for (ref, shown, *_), side in zip(each, sides, strict=True))
        word = next((t.start for t in span_tokens if t.kind == "compare"), None)

        def place(side: tuple[Any, ...], other: tuple[Any, ...]) -> int | None:
            ref, shown, sites, tags, own = side

            def names(t: Token) -> bool:
                if t.kind == "number":
                    return t.value == shown != other[1]
                if t.kind == "doc":
                    return ref in t.value and other[0] not in t.value
                if t.kind == "site":
                    return t.value in sites and t.value not in other[2]
                if t.kind == "period" and t.value[0] == "months":
                    return dated(ref, t.value[1]) and not dated(other[0], t.value[1])
                if t.kind == "label" and t.value[0] == "side" and own and other[4] and own != other[4]:
                    return t.value[1] == own
                return t.kind == "label" and _labelled(t.value, tags) and not _labelled(t.value, other[3])

            return next((t.start for t in span_tokens if names(t)), None)

        a, b = place(first, second), place(second, first)
        if (a is not None and b is not None and a > b) or (word is not None and (
                (a is None and b is None) or (a is None and b is not None and b < word)
                or (b is None and a is not None and a > word))):
            raise Wrong("comparison_order", "Say it the way round the fact does: the first figure's side first, then the second's.")

    def _every_one(self, state: str, sources: Sequence[tuple[str, str, str]], sites: set[str],
                   labels: set[tuple[str, str]], months: frozenset[str], said: Sequence[Token], sentence: str) -> None:
        """"The bills are accepted" speaks of every bill the words could mean, not of the ones the fact lists."""

        if any(t.kind in ("doc", "req") for t in said):
            return
        plural = re.search(r"\b(bills|invoices|documents|files|requests)\b", sentence, re.IGNORECASE)
        if not plural or _SOME.search(sentence[:plural.end()]) or _BY_ACCEPTED.search(sentence) or any(t.kind == "number" and t.value == len(sources) for t in said):
            return
        noun = plural[1].lower()
        if noun == "requests":
            members = list(self.records.requests)
        else:
            members = [ref for ref, _ in self.universe("documents", sites, labels, months)
                       if noun not in ("bills", "invoices") or self.records.documents[ref].tags]
        if any(not self.holds(state, ref, "", months) for ref in members):
            raise Wrong("state_not_of_all", f"Not every one of those {noun} is {state.replace('_', ' ')}: name the ones that are.")

    def _set(self, out: Checked, kind: str, state: str, claim: Any, period: frozenset[str], sites: set[str],
             labels: set[tuple[str, str]], sets: Sequence[str], sources: Sequence[tuple[str, str, str]], *,
             nouns: Collection[str] = (), bills: bool = False, everything: bool = False) -> Checked:
        if len(sets) != 1:
            raise Wrong("set_not_named", f"Name the whole set the words speak of: one of {', '.join(SETS)}.")
        name = sets[0]
        if name == "months" and not state and _decimal(claim.value.strip()) == len(self.records.months):
            out.number(Decimal(len(self.records.months)), "")  # "over the six months" of the reporting period
            out.held.append({"months of the reporting period": sorted(self.records.months)})
            out.months |= self.records.months
            out.aggregate = True
            return out
        if nouns and name not in nouns:
            raise Wrong("set_not_of_words", f"The words speak of {' and '.join(sorted(nouns))}, not of {name}.")
        members = self.universe(name, sites, labels, period)
        if bills and name == "documents":
            members = [m for m in members if self.records.documents[m[0]].tags]
        if not nouns and kind != "count" and everything:  # "everything", "nothing": every kind of record there is
            members = [m for one in ("documents", "requests", "exclusions") for m in self.universe(one, sites, labels, period)]
        matching = [m for m in members if not state or self.holds(state, *m)]
        if name == "values" and len(sources) == 1 and (doc := self.records.documents.get(_base(sources[0][0]))):
            ref = _base(sources[0][0])  # "its 6 values": every value read from that one file
            test = {"accepted": lambda ok: ok, "not_accepted": lambda ok: not ok, "waiting": lambda ok: not ok}
            members = [(ref, "")] * len(doc.fields)
            matching = [(ref, "") for ok in doc.fields if not state or (state in test and test[state](ok))]
        listed = {ref for ref, _, _ in sources if not ref.startswith(("eng:", "site:", "calc:check"))}
        out.over = name
        of = name.removesuffix("s")
        if listed - {ref for ref, _ in matching}:
            raise Wrong("set_member_not_so", f"Not every {of} listed is one of those.")
        if kind == "all" and (not members or len(matching) != len(members) or not state):
            raise Wrong("all_not_so", f"Not every {of} is {state.replace('_', ' ') or 'so'}: {len(matching)} of {len(members)}.")
        if kind == "none" and matching:
            raise Wrong("none_not_so", f"{len(matching)} of the {name} are {state.replace('_', ' ') or 'there'}.")
        if kind == "only" and (not listed or listed != {ref for ref, _ in matching}):
            raise Wrong("only_not_so", f"The {name} that are {state.replace('_', ' ')} are not just those listed.")
        out.every = bool(members) and len(matching) == len(members)

        whole = self.universe(name, (), (), frozenset())
        named = [] if name in ("requests", "exclusions", "facilities") else [
            f"{k} {v}" for k, v in sorted(labels) if k in ("category", "fuel", "refrigerant")]
        if name in ("documents", "values"):
            named = [*(f"facility {s}" for s in sorted(sites)), *named,
                     *([f"months {', '.join(sorted(period))}"] if period else []),
                     *(["bills only"] if bills and name == "documents" else [])]
        asked = state.replace("_", " ")
        out.held.append({
            "set": name, "filters used": named,
            f"in the whole engagement ({name})": len(whole),
            **({f"of the whole engagement, {asked}": sum(1 for m in whole if self.holds(state, *m))} if state else {}),
            "after the filters" if named else "counted here": len(members),
            **({f"of those, {asked}": len(matching)} if state else {}),
            "every one of those, each with its own state": [_member(self.records, ref, number, self.labels)
                                                            for ref, number in members],
            **({"months with no bill": _gap_lines(self.gaps(sites, labels), self.records)}
               if name in ("documents", "values") else {})})
        if re.search(rf"\bof\s+(?:the\s+|these\s+|its\s+)?{len(members)}\b", claim.words):  # "6 of the 15"
            out.number(Decimal(len(members)), "")
        value = claim.value.strip()
        if kind == "count" and _decimal(value) is None:
            raise Wrong("count_without_number", "A count fact gives no number.")
        if value:
            stated = _decimal(value)
            if stated is None or stated != len(matching):
                raise Wrong("count_wrong", f"There are {len(matching)} such {name}, not {value}.")
            out.number(stated, "")
            if state and (rest := _THE_REST_NOT.search(claim.words)):  # "13 of the 16 are accepted and the other 3 are not"
                if _count(rest[1]) != len(members) - len(matching):
                    raise Wrong("count_wrong", f"The others are {len(members) - len(matching)}, not {rest[1]}.")
                out.number(Decimal(_count(rest[1])), "")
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
                 claim_says_present: bool, named: set[str], written: frozenset[str], told: set[Any], *, of_sites: bool = False) -> Checked:
        narrowed = (kind in ("only", "all", "none") or only or state == "covered")
        told_sites = {x for x in told if isinstance(x, str)}  # a site is its name, a label a pair
        worded = set(labels)
        for ref, _, _ in sources:  # a check or a line narrows what is spoken of
            if gap := next((g for g in self.records.gaps if g.ref == ref), None):
                if not narrowed or gap.site.casefold() in told:  # "June is the only month" is of what the words name
                    sites = sites | {gap.site.casefold()}
                    labels = labels | {t for t in gap.tags if t[0] == "fuel"}
            elif ref.startswith("line:"):
                own = {t for t in ask_claims.tags_of_ref(ref) if t[0] in ("category", "fuel")}
                if narrowed and not own & told:
                    raise Wrong("narrowed_line", "The fact is narrowed to one line the sentence does not name: name it.")
                labels = labels | own
            elif ref in self.records.requests and _ASKED.search(claim.words):  # "…is missing, and ASK-4 asks for it"
                asks = {m for t in self._tokens_of(ref, self._asks_for(ref)) if t.kind == "period" and t.value[0] == "months"
                        for m in self.records.months if _says(t.value[1], m)}
                if not period or not period <= asks or not self.holds("sent", ref, ""):
                    raise Wrong("request_not_of_that", "That request does not ask for those months, or it was not sent.")
                out.reqs.add(ref)
                out.held.append(self.record(ref))
        if kind == "only" or only:  # "the only month missing at Kent": of every fuel there, unless the words name one
            fuels = {x for x in told if isinstance(x, tuple) and x[0] in ("fuel", "category")}
            if not fuels and {g.ref for g in self.gaps(sites, ())} != {g.ref for g in self.gaps(sites, labels)}:
                raise Wrong("missing_elsewhere_too", "Bills of another kind are missing there too: name the fuel.")
        if narrowed and sites - told_sites:
            raise Wrong("narrowed_facility", "The fact is narrowed to a facility the sentence does not name: name it.")
        if (kind == "only" or only) and not written and {g.site.casefold() for g in self.gaps((), worded)} - told_sites:
            raise Wrong("missing_elsewhere_too", "Other facilities have missing months too.")
        if named:  # the facilities the words name, each of them: a month is missing at "both" only if at each
            sites = set(named)
        gaps = self.gaps(sites, labels)
        out.gaps = {g.ref for g in gaps}
        out.held += [self.record(g.ref) for g in gaps] or [{"months with no bill": [], "facility": sorted(sites)}]
        out.held.append({"facilities with a month with no bill": gap_sites(self.records),
                         "facilities": list(self.records.sites)})
        if kind == "count" and of_sites:
            have = {g.site.casefold() for g in self.gaps(sites, ())  # "gas at one, electricity at another"
                    if not labels or any(_labelled(item, g.tags) for item in labels)}
            stated = _decimal(claim.value.strip())
            if stated is None or stated != len(have):
                raise Wrong("count_wrong", f"{len(have)} facilities have missing months, not {claim.value or 'that'}.")
            out.number(stated, "")
            out.sites |= have
            out.tags |= labels | {t for g in gaps for t in g.tags}
            out.states.add("missing")
            out.aggregate = True
            return out
        absent = frozenset().union(*(g.months for g in gaps))
        for site in named:
            absent &= frozenset().union(*(g.months for g in self.gaps({site}, labels)))
        here = {m for m in self.records.months if _says(written, m)}
        if only and claim_says_present and here and not here & period and here | period >= self.records.months:
            period = frozenset(here)  # the fact gives the months that lack one, the words the only ones that have
        if written and not all(any(month == had or (had[:4] == "????" and month[5:] == had[5:]) for had in written)
                               for month in period):  # the months the words give, no more and no fewer
            raise Wrong("missing_months_not_in_words", "The words do not give those months.")
        out.sites |= sites | {g.site.casefold() for g in gaps}
        out.tags |= labels | {t for g in gaps for t in g.tags}
        if kind == "none" or state == "covered":
            members = self.universe("values", sites, labels, frozenset())
            covered = frozenset().union(*(v.months for ref, _ in members for v in self.records.documents[ref].values
                                          if not sites or v.site.casefold() in sites))
            if gaps or not self.records.months <= covered:
                raise Wrong("none_missing_not_so", "Months are missing there.")
            out.states |= {"missing", "covered"}
            out.months |= self.records.months
            return out
        if kind == "all" and not all(self.gaps({s.casefold()}, labels) for s in (sites or self.records.sites)):
            raise Wrong("all_missing_not_so", "Not every facility has missing months.")
        if only and claim_says_present and period and gaps and not period & absent and period | absent >= self.records.months:
            out.states |= {"missing", "covered"}  # "bills for January only": every other month is missing
            out.months |= period
            out.kind = kind
            return out
        if not gaps:
            raise Wrong("missing_not_so", "No quality check says months are missing there.")
        out.kind = kind
        if not period <= absent:
            raise Wrong("missing_months_wrong", "Not all of those months are missing.")
        if (kind == "only" or only) and period != absent:
            raise Wrong("missing_more_months", "Other months are missing too.")
        if value := claim.value.strip():
            stated = _decimal(value)
            if stated is None or stated != len(absent):
                raise Wrong("count_wrong", f"{len(absent)} months are missing, not {value}.")
            out.number(stated, "")
        elif kind == "count":
            raise Wrong("count_without_number", "A count fact gives no number.")
        out.states.add("missing")
        out.months |= period
        out.aggregate = True
        return out


# what each item of the list of what needs attention counts, and the state those things are in
_ATTENTION_STATES: dict[str, tuple[str, ...]] = {
    "review": ("waiting", "not_accepted"), "unsent": ("not_sent", "open"), "reported": ("not_entered",),
    "examine": ("not_examined",), "blocked": ("not_read",), "awaiting": ("requested", "waiting", "sent", "open")}
_ATTENTION_OWN = {"unsent": "not_sent", "awaiting": "requested"}  # the word for just those: "open" and "sent" are of more
_ATTENTION_COUNTS = {"review": ("values", "values waiting for review"), "unsent": ("requests", "requests not sent yet"),
                     "blocked": ("documents", "documents that cannot be read"),
                     "unresolved": ("documents", "documents that need a type or facility"),
                     "reported": ("totals", "reported totals not entered"),
                     "examine": ("results", "results not examined yet"),
                     "awaiting": ("requests", "requests waiting on the client")}
_SOME = re.compile(r"\b(?:some|several|a\s+few)\s+(?:of\s+(?:the|these|those)\s+)?(?:\w+\s+){0,3}$|"
                   r"\b(?:some|several|a\s+few)\s+(?:of\s+(?:the|these|those)\s+)?(?:\w+\s+){0,3}?"
                   r"(?:bills|invoices|documents|files|requests)$", re.IGNORECASE)
_COUNT_WORD = r"\d{1,2}|" + "|".join(_WORDS[1:])
_THE_OTHERS = re.compile(r"\b(?:the|all)\s+(?:the\s+)?(?:others?|rest|remaining)\b", re.IGNORECASE)
_OTHERS_COUNTED = re.compile(rf"\bother\s+({_COUNT_WORD})\b", re.IGNORECASE)
_OTHER_MONTHS = re.compile(rf"\baccepted\s*,?\s+(?:and|but)\s+the\s+(?:others?|rest|other\s+(?:({_COUNT_WORD})\s+)?months)\s+(?:are|is)\s+not\W*$",
                          re.IGNORECASE)
_THE_REST_NOT = re.compile(rf"\bthe\s+other\s+({_COUNT_WORD})\s+(?:are|have|is|has)\s+not(?:\s+yet)?\W*$", re.IGNORECASE)


def _count(word: str) -> int:
    return int(word) if word.isdigit() else _WORDS.index(word.lower())


_WHY_OPEN = re.compile(r"\b(?:because|as|since)\s+(?:some|several|a\s+few)\s+(?:\w+\s+){0,3}?(?:bills|invoices|documents|values|inputs)\b",
                       re.IGNORECASE)
_HOLDS_VALUES = re.compile(r"\b(?:bills?|invoices?|documents?|files?)\s+(?:still\s+)?(?:have|has|holds?|with)\s+(?:\w+\s+)?values?\b",
                           re.IGNORECASE)
_ABSENT = re.compile(r"\b(?:no|without|missing|lacks?)\b", re.IGNORECASE)
# "all three values are", "both are", "all of them are": of what was just listed, never of every one there is
_OF_THOSE = re.compile(rf"\b(?:(?P<both>both)|all)\b(?:\s+(?:of\s+)?(?P<them>them|these|those))?(?:\s+(?P<count>{_COUNT_WORD})\b)?"
                       r"(?:\s+(?P<noun>(?!are\b|were\b|is\b|have\b)[a-z]+))?\s+(?:are|were|have)\b", re.IGNORECASE)
_DOCUMENT_NOUN = re.compile(r"(?:bill|invoice|document|file|log|statement)s?$", re.IGNORECASE)
_HELD_NOUN = re.compile(r"(?:value|entr(?:y|ie)|reading|quantit(?:y|ie)|amount|top-up|deliver(?:y|ie)|figure)s?$", re.IGNORECASE)
_A_THING = re.compile(r"\b(?:thing|issue|problem|point)s?\b", re.IGNORECASE)
_THE_ONLY = re.compile(r"\bthe\s+(?:only\s+|single\s+)?$", re.IGNORECASE)
_COUNTED_NOUN = re.compile(r"\s+(?:\w+\s+){0,2}?(?:(?P<bills>bills?|invoices?)|documents?|files?)\b", re.IGNORECASE)
_NO_REPLY = re.compile(r"\b(?:no|without\s+(?:a|an|any))\s+(?:\w+\s+)?(?:(?P<reply>repl(?:y|ies)|responses?)|(?P<file>files?|attachments?))\b", re.IGNORECASE)
_ASKED = re.compile(r"\b(?:requests?|requested|ask(?:ed|ing)?)\b|\bASK-\d", re.IGNORECASE)
_A_REPLY = re.compile(r"\b(?:with|has|have|had|is|was|got|and|sent|gave)\s+(?!no\b|not\b|any\b)(?:(?:a|an|one|two|some|their|its|the)\s+)?"
                      r"(?:(?!no\b|not\b|to\b)\w+\s+)?(?:(?P<reply>repl(?:y|ies)|responses?)|(?P<file>files?|attachments?|attached))\b",
                      re.IGNORECASE)
# a date straight after what happened to a record: "sent in August", "replied to ASK-5 on 08/02/25"
_EVENTS = tuple((name, re.compile(pattern, re.IGNORECASE)) for name, pattern in (
    ("the client's last reply", r"\b(?:repl(?:ied|y)|respond\w*|answered|back)\b"), ("resolved", r"\b(?:resolved|closed)\b"),
    ("received", r"\b(?:received|arrived|came|come|uploaded|provided|supplied|delivered|client\b.*\bsent|sent\s+(?:in|over)?\s*by)\b"),
    ("raised", r"\b(?:raised|created|opened)\b"), ("sent", r"\b(?:sent|went|asked|requested)\b"), ("withdrawn", r"\bwithdrawn\b"),
    ("accepted", r"\b(?:accepted|reviewed|approved|excluded|left\s+out|not\s+counted|counted|set\s+aside|decided)\b")))
_EVENT_DATE = re.compile(
    r"\b(client\s+(?:(?:has|had|already)\s+)*sent|replied|respond\w*|answered|got\s+back|came\s+back|resolved|closed|received|arrived|came|uploaded|"
    r"provided|supplied|delivered|raised|created|opened|sent|went|asked|requested|withdrawn|accepted|reviewed|approved|excluded|"
    r"left\s+out|not\s+counted|set\s+aside|decided)\b(?:(?!\b(?:for|covering|cover\w*|sold|because|asks?(?!-\d)|asking|of)\b)(?:[^.;:,(\n]|\.(?=\w)))*?"
    r"\b(?:in|on|during|since|by|before|after)\s+$", re.IGNORECASE)
_BILLS_HELD = re.compile(r"\b(?:bills|invoices)\s+(?:(?:that\s+)?(?:are|were)\s+)?(?:held|on\s+file|we\s+(?:have|hold)|received)\b", re.IGNORECASE)
_LIKE_FOR_LIKE = re.compile(r"\blike[\s-]+(?:for|with|to)[\s-]+like\b|\bmonth[\s-]+(?:for|by|to)[\s-]+month\b|\bsame\s+(?:\w+\s+)?(?:months?|period)\b"
                            r"|\b(?:equal|level)\s+(?:terms|footing|basis)\b|\bapples\s+(?:to|with|and)\s+apples\b", re.IGNORECASE)
_ARRIVED = re.compile(r"\b(?:received|arrived|came|uploaded|provided|supplied|delivered|sent)\b", re.IGNORECASE)
_A_DAY = re.compile(r"\d{4}-\d\d-\d\d|\d\d/\d\d/(?:\d{4}|\d\d)")
_PERIOD_IS = re.compile(r"\b(?:reporting\s+)?(?:period|engagement)\s+(?:is|runs?|covers?|goes|spans?|lasts?)\b", re.IGNORECASE)
# whose total it is, in the words people use for it; "our recalculation of the client's Scope 1" is ours
_WHOSE_RECORDS = re.compile(r"\b(?:of|for)\s+(?:the\s+)?(?:client|company)(?:['’]s)?(?:\s+scope\s*[123])?|"
                            r"\bwe\s+(?:find|found|see|saw|note)\b", re.IGNORECASE)
_THEIRS = re.compile(r"(?<![\w-])(?:reported|declared|stated|submitted|disclosed|claimed|published|filed|theirs?|they|them|"
                     r"client(?:['’]s)?|company(?:['’]s)?|workbook|book|spreadsheet|statement|assertion|inventory(?:['’]s)?)(?!\w)",
                     re.IGNORECASE)
_WHICH_IS = re.compile(r"^(.*)\b(?:which|that|this)\s+is\s+[^A-Za-z]*(?:t\s*CO2e|tCO2e|tonnes)?[^A-Za-z]*(?:much\s+|well\s+)?$", re.IGNORECASE | re.DOTALL)
_OURS = re.compile(r"(?<![\w-])(?:ours?|we|us|sustentra(?:['’]s)?|re-?calculat\w*|re-?comput\w*|bills)(?!\w)", re.IGNORECASE)


def _iso(day: str) -> str:
    if day[4:5] == "-":
        return day
    month, date, year = day.split("/")
    return f"20{year[-2:]}-{month}-{date}"


_QUOTE = re.compile(r"[\"“]([^\"“”]{12,})[\"”]")


def _says(written: Collection[str], month: str) -> bool:
    """Whether "2025-03" is among the months written, a year or not."""

    return month in written or "????" + month[4:] in written


_MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                "november", "december")


# --- the text against the facts -------------------------------------------------------------------------------

_NOUNS = tuple((name, re.compile(pattern, re.IGNORECASE)) for name, pattern in (
    ("documents", r"\b(?:documents?|bills?|files?|invoices?|logs?|workbooks?)\b"), ("values", r"\bvalues?\b"),
    ("requests", r"\brequests?\b"), ("exclusions", r"\bexclusions?\b"),
    ("facilities", r"\b(?:sites?|facilit(?:y|ies))\b"), ("months", r"\bmonths?\b")))
# a sentence about what the assistant itself cannot do says nothing of the engagement
_ABOUT_ITSELF = re.compile(r"^\s*(?:sustentra['’]s\s+ai|i)\s+(?:cannot|can['’]t|can\s+only)\b(?![^.]*\b(?:but|because|although|since)\b)",
                           re.IGNORECASE)


# whose decision it is, and what to do with the draft shown: nothing of the records
_ABOUT_THE_READER = re.compile(
    r"^\s*(?:accepting|correcting|sending|signing[\s-]+off|sign[\s-]?off|the\s+decision|that\s+decision)\b[^.,;:]{0,30}?\s"
    r"(?:is|are|stays?|remains?)\s+(?:yours?|the\s+auditor['’]s|the\s+reviewer['’]s)(?:\s+(?:call|decision))?\s*\.?\s*$", re.IGNORECASE)
_ABOUT_THE_DRAFT = re.compile(
    r"^\s*(?:please\s+)?(?:choose|pick|check|edit|review)\s+(?:the\s+|a\s+)?(?:recipients?|wording|text|draft|request)\b"
    r"(?:\s+and\s+(?:choose|pick|check|edit|review)\s+(?:the\s+|a\s+)?(?:recipients?|wording|text))?"
    r"(?:\s+before\s+(?:you\s+send|sending)(?:\s+it)?)?\s*\.?\s*$", re.IGNORECASE)
# that the data gives no reason: nothing to look up, so the second reading judges it on what stands before
_NO_REASON = re.compile(r"^\s*(?:the|this)\s+(?:data|records?|documents?|evidence)(?:\s+(?:held|here|on\s+file))?\s+(?:do|does)\s+not\s+"
                        r"(?:show|say|explain|give|tell\s+us)\s+(?:why|the\s+reason|a\s+reason)\s*\.?\s*$", re.IGNORECASE)
_UNSETTLED = {"open", "waiting", "not_accepted", "partly_accepted", "missing", "duplicate", "not_sent", "requested", "not_entered",
              "not_examined", "not_read", "partly_read", "incomplete"}  # what an item under "Open items:" can be
_YES_NO = re.compile(r"^\s*(?:yes|no|not\s+yet)[.,:;]\s+(?=\S)", re.IGNORECASE)


def _own(claim_words: str, marker: re.Pattern[str]) -> str:
    """A fact's words as they are looked for in the text: no markers, and no "No." before the sentence they cover."""

    return _YES_NO.sub("", " ".join(marker.sub(" ", claim_words).split())).strip(" .")


def _heads(at: tuple[int, int], plain: str, found: Sequence[Token], spans: Sequence[tuple[int, int, Checked]]) -> bool:
    """Whether a sentence only heads what follows: "Bills missing:" over items that are each missing, or an answer's
    first "Not yet, going by what is open" over the list of what needs attention."""

    a, b = at
    inside = [t for t in found if a <= t.start < b]
    said = plain[a:b].strip()
    if not inside or any(t.kind != "state" for t in inside) or any(x < b and y > a for x, y, _ in spans):
        return False
    if said.endswith(":"):
        lines, where = [], b
        for line in plain[b:].splitlines(keepends=True):
            if _LIST_ITEM.match(line):
                lines.append((where, where + len(line)))
            elif line.strip() or lines:
                break
            where += len(line)
        return bool(lines) and all(any(x < q and y > p and (t.value in c.states or (t.value == "open" and c.states & _UNSETTLED))
                                       for x, y, c in spans)
                                   for p, q in lines for t in inside)
    return not plain[:a].strip() and bool(re.match(r"(?:no|not\s+yet)\b", said, re.IGNORECASE)) and all(
        t.value == "open" for t in inside) and any(
        x >= b and any(":attention:" in ref for ref in c.refs) for x, _, c in spans)


def _cut(text: str, records: Records) -> tuple[list[Token], str, list[tuple[int, int]]]:
    """(the tokens, the text with file names' own dots hidden, where each sentence starts and ends)."""

    found, _ = tokens(text, records)
    named = text
    for t in found:  # a file name's own dots end no sentence
        if t.kind == "doc":
            named = named[:t.start] + "x" * (t.end - t.start) + named[t.end:]
    named = re.sub(r"\b(no|p|vs|approx)\.(?=\s*\d)", lambda m: m.group(1) + " ", named, flags=re.IGNORECASE)
    named = _LIST_ITEM.sub(lambda m: " " * len(m.group(0)), named)  # a list's own numbering ends no sentence
    return found, named, _sentences(named)


def sentences(text: str, records: Records) -> list[str]:
    """The sentences of an answer, as the second reading gets them."""

    _, _, cut = _cut(text, records)
    return [one for a, b in cut if (one := _LIST_ITEM.sub("", text[a:b]).strip())]


_COMPANY_WIDE = re.compile(r"\b(?:across\s+the\s+company|company[\s-]wide|whole\s+company|all\s+(?:sites|facilities)"
                           r"|the\s+company\s+(?:used|burned|burnt|consumed|bought|purchased))\b", re.IGNORECASE)
_ONE_RECORD = re.compile(r"\b(?:bill|invoice|statement|document|record|log|file|that|it)\b", re.IGNORECASE)
_OF = re.compile(r"\s*%\s+(?:is\s+)?of\s+((?:(?!\s+(?:is|comes|are|combined|,)\b)[^.;:\[\n])+)", re.IGNORECASE)


def _attributed(plain: str, found: Sequence[Token], cut: Sequence[tuple[int, int]],
                spans: Sequence[tuple[int, int, Checked]], records: Records) -> list[Problem]:
    """Whose each figure is: a company total is no facility's, a facility's figure is not the company's, one bill is not
    all the bills, a figure of one month is not another's and a share is of its own whole."""

    out = []
    for start, end in cut:
        inside = [t for t in found if start <= t.start < end]
        said = plain[start:end]
        months: set[str] = set().union(*(t.value[1] for t in inside if t.kind == "period" and t.value[0] == "months"))
        dated = any(t.kind == "period" for t in inside)
        files = any(t.kind == "doc" for t in inside)
        compared = []
        for token in (t for t in inside if t.kind == "number"):
            held = [c for a, b, c in spans if a <= token.start < b and token.value in c.numbers]
            for c in held:
                if c.kind not in ("figure", "comparison", "sum"):
                    continue
                owners = c.owners.get(token.value, set())
                docs = {o for o in owners if o.startswith("doc:")}
                sites = owners - docs
                if sites and _COMPANY_WIDE.search(said):
                    out.append(Problem("facility_figure_as_company", f"'{c.words}' is one facility's figure, not the company's."))
                for ref in docs:
                    doc = records.documents[ref]
                    mine = [v for v in doc.values if v.number == token.value]
                    have = frozenset().union(*(v.months for v in mine)) if mine else frozenset()
                    if len(have) != 1:
                        continue
                    compared.append((ref, next(iter(have))))
                    others = [d for r, d in records.documents.items() if r != ref and d.tags == doc.tags
                              and (d.sites & doc.sites)]
                    several = bool(others) or len({m for v in doc.values for m in v.months}) > 1
                    converted = not any(t.kind == "site" for t in inside) and any(
                        r.startswith("calc:worked") for a, b, other in spans if a < end and b > start for r in other.refs)
                    several = several and not any(t.kind == "label" and t.value[0] in ("refrigerant", "flow") for t in inside)
                    several = several and not _BY_ACCEPTED.search(said)
                    if several and not (dated or files or converted or _ONE_RECORD.search(said)) and c.kind == "figure":
                        out.append(Problem("one_bill_as_all", f"'{c.words}' is one bill's figure: give its month or its file name."))
        for a, b, c in spans:
            if c.kind == "comparison" and a < end and b > start:
                for ref in c.refs:
                    held_months = {m for v in records.documents[ref].values for m in v.months} if ref in records.documents else set()
                    if len(held_months) == 1:
                        compared.append((ref, next(iter(held_months))))
        if any(c.direction in ("higher", "lower") for a, b, c in spans if a < end and b > start):
            if len({month for _, month in compared}) > 1 and not (len(months) > 1 or files):
                out.append(Problem("months_compared_unnamed", "Two bills of different months are compared: name both months."))
        for token in (t for t in inside if t.kind == "number"):
            of = _OF.match(plain, token.end)
            wholes = [c for a, b, c in spans if a <= token.start < b and ("share", "yes") in c.tags
                      and token.value in c.numbers]
            if not of or not wholes:
                continue
            phrase = of[1]
            scopes = {v for k, v in wholes[0].tags if k == "whole:scope"}
            named = set(re.findall(r"\bscopes?[\s-]*([123])", phrase, re.IGNORECASE))
            named |= set(re.findall(r"\bscopes?[\s-]*1\s*(?:and|&|\+)\s*(2)\b", phrase, re.IGNORECASE))
            parts = [t for t in inside if t.kind == "label" and t.value[0] == "fuel" and of.start(1) <= t.start < of.end(1)]
            # what the share is of comes after "of"; a scope said before it is the part's own
            parts += [t for t in inside if t.kind == "label" and t.value[0] == "scope" and t.start < token.start
                      and t.value not in wholes[0].tags]
            if (named and named != scopes) or parts or (
                    not named and len(scopes) == 1 and re.search(r"\b(?:emissions|total|everything)\b", phrase, re.IGNORECASE)):
                out.append(Problem("share_of_other_whole", f"The share {token.value}% is not of '{phrase.strip()[:60]}': name the whole it was worked from."))
    return out


def _without_fact(plain: str, named: str, cut: Sequence[tuple[int, int]], found: Sequence[Token],
                  spans: Sequence[tuple[int, int, Checked]], drafted: bool = False) -> list[Problem]:
    """Every sentence that states something needs a fact that checks something of it."""

    whole = [(a, b) for a, b in cut if re.search(r"\w", named[a:b])]
    out = []
    for a, b in whole:
        one = plain[a:b].strip()
        inside = [t for t in found if a <= t.start < b]
        if len(whole) > 1 and re.fullmatch(r"(?:yes|no|not\s+yet)[\s.,:;!]*", one, re.IGNORECASE):
            continue
        if one.rstrip(" .").endswith("?"):  # a question back to the reader
            continue
        if _ABOUT_THE_READER.match(one) or _NO_REASON.match(one) or _heads((a, b), plain, found, spans) or (
                drafted and _ABOUT_THE_DRAFT.match(one)):
            continue
        if one.endswith(":") and not any(t.kind in ("number", "state", "quantifier", "compare") for t in inside):
            continue  # a heading
        if drafted and re.search(r"\bdraft\w*\b", one, re.IGNORECASE) and not any(
                t.kind in ("number", "state", "doc", "quantifier", "compare") for t in inside):
            continue  # the draft the answer is asked to mention
        if _ABOUT_ITSELF.match(one) and not any(t.kind in ("number", "doc", "period") for t in inside):
            continue
        held = [c for x, y, c in spans if x < b and y > a]
        rest = plain[a:b]
        for t in inside:
            if t.kind in ("doc", "req", "site", "period"):
                rest = rest[:t.start - a] + " " * (t.end - t.start) + rest[t.end - a:]
        says = any(not _mention(c) for c in held) or any(t.start in c.settled for c in held for t in inside) or any(
            t.kind == "setup" or (t.kind == "label" and t.value[0] in _NAMING) for t in inside) or any(
            "eng:setup" in c.refs and any(t.kind in ("site", "period") for t in inside) for c in held) or len(
            re.findall(r"[^\W\d_]+", rest)) <= 3  # nothing but names ("the file is …")
        if not held or not says:
            out.append(Problem("sentence_without_fact", f"No fact backs the sentence '{one[:120]}': give its fact, or leave the sentence out."))
    return out

def _spans(words: str, text: str) -> list[tuple[int, int]]:
    parts = words.split()
    if not parts:
        return []
    pattern = r"\s+".join(map(re.escape, parts))
    pattern = re.sub(r"(\\?[,;:)])", r"\\s*\1", pattern)  # a source marker may stand before the punctuation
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
        if token.value == "could_read":
            return "could_read" in fact.states or (fact.kind == "none" and "not_read" in fact.states)
        return token.value in fact.states
    if token.kind == "compare" and token.value == "most_of":  # more than half of the whole
        return ("share", "yes") in fact.tags and any("%" in units and n > 50 for n, units in fact.numbers.items())
    if token.kind == "compare":
        return token.value == fact.direction or (token.value == "different" and "difference" in dict(fact.tags))
    if token.kind == "sum":
        return fact.aggregate or fact.total or fact.kind in ("sum", "comparison", "count") or bool(fact.states & {"incomplete", "not_entered"})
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
        if word == "all" and fact.kind == "none" and "not_read" in fact.states:  # "all could be read"
            return True
        return fact.kind == "all" or fact.every or (word == "each" and len(fact.docs | fact.reqs) > 1)
    if token.kind == "negation":
        return fact.kind in ("none", "missing")
    if token.kind == "number":
        units = fact.numbers.get(token.value)
        return units is not None and (not token.unit or token.unit in units)
    if token.value[0] == "side" and token.value[1] in ("reported", "workbook") and fact.docs and all(
            not records.documents[ref].tags for ref in fact.docs):  # a workbook or statement, said to be one
        return True
    return _named(token.value, fact.tags)  # a label


_NAMING = ("fuel", "category", "refrigerant", "flow")  # what a record is, checked against its own filing


def _mention(fact: Checked) -> bool:
    """An id alone: no figure, no state, nothing worked. It backs a name or a link and nothing said of it."""

    return fact.kind == "figure" and not fact.numbers and not fact.states and not fact.direction and not fact.quoted


def _backed(token: Token, here: Sequence[Checked], records: Records) -> bool:
    """What names a thing must fit every fact whose words hold it. Anything said of it must too, unless those facts are
    about the very same records: a fact about other records never lends what this one does not have."""

    if token.kind not in ("doc", "req", "site", "period") and not (
            token.kind == "label" and token.value[0] in _NAMING):
        here = [c for c in here if not _mention(c)]
    elif token.kind == "label" and token.value[0] == "flow":
        here = [c for c in here if not _mention(c)] or list(here)
    if token.kind == "number":  # only a fact that gives this number's value backs it
        here = [c for c in here if c.numbers]
    if not here:
        return False

    if token.kind == "number":
        counted = [c for c in here if c.kind == "count" and token.value in c.numbers]
        if counted and len(min((c.words for c in counted), key=len)) == min(len(c.words) for c in here):
            here = counted  # "three bills", counted by its own narrower fact
    same = [c.docs | c.reqs or c.refs or ({c.over} if c.over else set()) for c in here]
    alike = bool(same[0]) and all(records_of == same[0] for records_of in same)
    fits = [_fits(token, c, records) for c in here]
    if token.kind in ("doc", "site", "period", "number") and all(c.kind == "figure" and c.numbers for c in here):
        return any(fits)  # "jan shows 310 and feb 290", one fact each over the sentence: _tied pairs them
    return any(fits) if alike and token.kind not in ("doc", "req", "site", "period") else all(fits)


_TIED_LABELS = ("scope", "fuel", "side", "basis", "gas", "refrigerant", "flow", "category")


def _agrees(name: Token, about: Sequence[About]) -> bool:
    """Whether one of the records a number was found in is what the name beside it says."""

    def fits(one: About) -> bool:
        if name.kind == "doc":
            return bool(name.value & one.owners)
        if name.kind == "site":
            return name.value in one.owners
        if name.kind == "period":
            return not one.months or any(m == had or (m[:4] == "????" and m[5:] == had[5:])
                                         for m in name.value[1] for had in one.months)
        kind, value = name.value
        if kind == "side" and one.bill:
            return value == "recalculated"  # a bill is no company total
        if kind == "side" and any(owner.startswith("doc:") for owner in one.owners):
            return value != "recalculated"
        return not any(k == kind or (k == "whole:" + kind) for k, _ in one.tags) or _named(name.value, one.tags)

    return any(fits(one) for one in about)


def _tied(found: Sequence[Token], spans: Sequence[tuple[int, int, Checked]], sentences: Sequence[tuple[int, int]],
          ) -> list[Problem]:
    """Every number must be of the things the sentence names beside it: the names before each number, the names after
    it, or the names in the same order as the numbers. One of the three readings has to hold throughout."""

    out = []
    for start, end in sentences:
        inside = [t for t in found if start <= t.start < end]
        numbers = []
        for token in (t for t in inside if t.kind == "number"):
            about = [one for a, b, c in spans if a <= token.start < b for one in c.about.get(token.value, [])]
            if about:
                numbers.append((token, about))
        def has_no_bill(t: Token) -> bool:
            own = min(((b - a, a, b, c) for a, b, c in spans if a <= t.start < b), key=lambda x: x[0], default=None)
            return own is not None and "missing" in own[3].states and bool(_ABSENT.search(own[3].words)) and not any(
                own[1] <= n.start < own[2] for n in inside if n.kind == "number")

        names = [t for t in inside if t.kind in ("doc", "site")
                 or (t.kind == "period" and t.value[0] == "months" and not has_no_bill(t))
                 or (t.kind == "label" and t.value[0] in _TIED_LABELS)]
        if not numbers or not names:
            continue
        last = len(numbers) - 1
        kinds: dict[str, list[Token]] = {}
        for n in names:
            kinds.setdefault(n.kind if n.kind != "label" else n.value[0], []).append(n)
        for same in kinds.values():
            readings = [
                [next((i for i, (t, _) in enumerate(numbers) if t.start > n.start), last) for n in same],  # "Kent 5"
                [max((i for i, (t, _) in enumerate(numbers) if t.start < n.start), default=0) for n in same],  # "5 at Kent"
                [min(range(len(numbers)), key=lambda i: max(numbers[i][0].start - n.end, n.start - numbers[i][0].end))
                 for n in same]]  # "61 recalculated against a reported 50"
            if len(same) == len(numbers):
                readings.append(list(range(len(same))))  # "Kent and Tacoma used 5 and 7"
            if not any(all(_agrees(n, numbers[i][1]) for n, i in zip(same, reading)) for reading in readings):
                out.append(Problem("figure_beside_other_name", "A figure is not of what the sentence names beside it: give each figure with its own file, "
                           "facility, month, fuel and scope."))
                break
    return out


_NAMES = {"doc": "the file name", "req": "the request", "site": "the facility", "period": "the period", "state": "the state",
          "compare": "the comparison", "sum": "the total", "quantifier": "the word", "negation": "the negation",
          "number": "the number", "label": "the wording", "never": "a claim nothing can back:"}


_STATED_IN_A_DRAFT = ("number", "state")  # a request asks: the files, months and sites it asks about are no claim


_MONEY = frozenset(("$", "usd", "eur", "gbp", "€", "£"))
_OF_EVERYTHING = re.compile(r"\s*(?:%|percent)\s+of\s+(?:the\s+|our\s+|its\s+|their\s+)?"
                            r"(?:(?:company(?:'s)?|whole|total|entire|overall|combined|gross)\s+)*"
                            r"(?:footprint|emissions|inventory)\b", re.IGNORECASE)


def uncovered(text: str, claims: Sequence[Checked], records: Records, marker: re.Pattern[str], *,
              draft: bool = False, drafted: bool = False, both_scopes: bool = False) -> list[Problem]:
    """What the text says that no checked fact stands behind."""

    marks = [(m.start(), m.end(), _base(m[1])) for m in marker.finditer(text)]
    plain = marker.sub(lambda m: " " * len(m.group(0)), text)
    found, named, sentences = _cut(plain, records)
    found = _titles(found, {r for c in claims for r in c.reqs | c.refs})

    def sentence(at: int) -> tuple[int, int]:
        return next((a, b) for a, b in sentences if a <= at < b)

    spans: list[tuple[int, int, Checked]] = []
    for claim in claims:
        words = _own(claim.words, marker)
        spans += [(a, b, claim) for a, b in _spans(words, plain) if sentence(a) == sentence(max(b - 1, a))]
    out = []
    own = [(a, b) for a, b in sentences if _ABOUT_ITSELF.match(plain[a:b].strip())
           and not any(a <= t.start < b and t.kind in ("number", "doc", "period") for t in found)]
    for at, token in enumerate(found):
        if any(a <= token.start < b for a, b in own):
            continue
        if draft and token.kind not in _STATED_IN_A_DRAFT:
            continue
        if token.kind == "setup":  # the accepted approach and GWP set, and the client's names: the server knows them
            if token.value not in records.setup and not _SUGGESTED.search(plain[slice(*sentence(token.start))]):
                out.append(Problem("setup_not_held", f"'{text[token.start:token.end]}' is not what the engagement holds."))
            continue
        if any(a <= token.start < b and token.start in c.settled and c.drafted == draft for a, b, c in spans):
            continue  # worked out with the fact itself
        if token.kind == "state" and _heads(sentence(token.start), plain, found, spans):
            continue
        if token.kind == "negation" and (_NO_REASON.match(plain[slice(*sentence(token.start))].strip()) or not any(t.kind in ("state", "number", "compare", "quantifier")
                                                and t.start - token.end < 25 for t in found[at + 1:])):
            continue  # a negation with nothing checkable after it is wording: the second reading judges it
        if token.kind == "state" and token.value == "missing" and text[token.start:token.end].lower() == "gaps" and any(
                c.states & {"missing"} for a, b, c in spans if sentence(a) == sentence(token.start)):
            continue  # "Two gaps: …" heads the facts that follow
        if token.kind == "number" and re.match(r"\s+gaps?\b(?!\s*%)", plain[token.end:], re.IGNORECASE) and token.value == len(
                records.gaps) and {g.ref for g in records.gaps} == {ref for a, b, c in spans if a >= sentence(token.start)[0]
                                                                   for ref in c.gaps}:
            continue  # "Three gaps: …": every check that found months missing, one fact each
        if token.kind == "quantifier" and token.value == "both" and len(
                {frozenset(c.refs | c.docs | c.reqs) for a, b, c in spans if sentence(a) == sentence(token.start)}) == 2:
            continue  # two records, one fact each
        quoted = text[token.start:token.end].strip()
        if token.kind == "never":
            out.append(Problem("claim_never_backed", f"Leave out '{quoted}': no lookup can back it."))
            continue
        here = [c for a, b, c in spans if a <= token.start < b]
        if not here and token.kind == "label":  # "Scope 1 is …": a label outside every fact goes with its sentence's
            here = [c for a, b, c in spans if sentence(a) == sentence(token.start)]
            if not here:  # a scope or a fuel named in a sentence that states nothing
                continue
        if not here:
            out.append(Problem(f"no_fact_for_{token.kind}", f"No fact covers {_NAMES[token.kind]} '{quoted}'."))
        elif token.kind == "number" and text[:token.start].rstrip().endswith(("$", "€", "£")) and not any(
                unit.casefold() in _MONEY for c in here for unit in c.numbers.get(token.value, ())):
            out.append(Problem("not_money", f"'{quoted}' is not an amount of money: leave the currency sign out."))
        elif token.kind == "number" and both_scopes and _OF_EVERYTHING.match(plain, token.end) and any(
                ("share", "yes") in c.tags and any(k == "whole:scope" for k, _ in c.tags) for c in here):
            out.append(Problem("share_of_one_scope", f"'{quoted}' is a share of one scope, not of the whole footprint: name the whole it is of."))
        elif not _backed(token, here, records):
            out.append(Problem(f"mismatch_{token.kind}", f"{_NAMES[token.kind].capitalize()} '{quoted}' does not match the fact given for those words."))
    out += _tied(found, spans, sentences)
    if not draft:
        out += _attributed(plain, found, sentences, spans, records)
        out += _without_fact(plain, named, sentences, found, spans, drafted)
    for a, b, claim in spans:  # a fact about a document, said of "it": the file named before must be the one meant
        inside = [t for t in found if a <= t.start < b]
        if claim.docs and not (claim.every and _THE_OTHERS.search(claim.words)) and not any(
                t.kind in ("doc", "site", "period") for t in inside):
            before = [t for t in found if t.kind == "doc" and t.start < a]
            if before and not before[-1].value & claim.docs:
                out.append(Problem("follows_other_file", f"'{claim.words}' follows the name of another file: name its own."))
    for start, _, ref in marks:
        if not ref.startswith("doc:"):
            continue
        near = [c for a, b, c in spans if sentence(a) == sentence(max(start - 1, 0)) and c.docs]
        if near and not any(ref in c.docs for c in near):
            out.append(Problem("source_not_of_words", f"The source [{ref}] is not the record the words beside it are about."))
    return out


@dataclass
class Reading:
    """What the second reading is given: each sentence with the records the server looked up for it."""

    sentences: list[tuple[str, list[dict[str, Any]], bool]] = field(default_factory=list)  # text, records, drafted
    draft: list[Problem] = field(default_factory=list)  # why the drafted request may not go out
    found: list[Problem] = field(default_factory=list)  # every problem of the facts, also those past the few sent back


def problems(texts: Sequence[str], claims: Sequence[Any], records: Records, facts: Iterable[ask_claims.Fact],
             marker: re.Pattern[str], *, drafts: Sequence[str] = (), reading: Reading | None = None,
             labels: Mapping[str, str] | None = None, quotes: Collection[tuple[str, str]] = ()) -> list[Problem]:
    """Why the answer (``texts``) may not go out with these facts; none when it may. Why the ``drafts`` may not is
    put in ``reading.draft``: a bad draft is dropped and the answer stays."""

    reading = reading if reading is not None else Reading()
    checker = Checker(records, facts, labels, quotes)
    checked: list[Checked] = []
    out: list[Problem] = []
    read = []
    for drafted, text in [(False, t) for t in texts] + [(True, t) for t in drafts]:
        plain = marker.sub(lambda m: " " * len(m.group(0)), text)
        found, _, cut = _cut(plain, records)
        asked = {_base(s.id.strip().strip("[]")) for c in claims for s in c.subjects}
        marks = tuple((m.start(), _base(m[1])) for m in marker.finditer(text))
        read.append((drafted, plain, _titles(found, asked), cut, marks))
    for claim in claims:
        words = _own(claim.words, marker)
        place = Place()
        held = None
        said: list[Token] = []
        around = ""
        wrong = out
        for drafted, plain, found, cut, marks in read:
            if spans := _spans(words, plain):
                a, b = spans[0]
                held = [t for t in found if a <= t.start < b]
                over = [(x, y) for x, y in cut if x < b and y > a]
                said = [t for t in found if over[0][0] <= t.start < over[-1][1]]
                around = plain[over[0][0]:over[-1][1]]
                wrong = reading.draft if drafted else out
                place = Place(plain, tuple(found), marks, a, b, tuple(cut))
                break
        if held is None:
            if not drafts:  # with a draft, words found nowhere cover nothing: the text is still checked below
                out.append(Problem("words_not_in_answer", f"The words of a fact are not in the answer: '{claim.words[:120]}'."))
            continue
        if _ABOUT_ITSELF.match(around.strip()) and not any(t.kind in ("number", "doc", "period") for t in said):
            continue  # of what the assistant cannot do there is no fact to check
        try:
            checked.append(checker.check(claim, held, said, around, place))
            checked[-1].drafted = drafted
        except Wrong as why:
            wrong.append(Problem(why.rule, f"'{claim.words[:120]}': {why}"))
    both = all(any(ref.startswith(f"calc:scope{n}") for ref in checker.held) for n in (1, 2))
    for text in drafts:
        reading.draft += draft_problems(marker.sub(" ", text), records)
    if not out:
        for text in texts:
            out += uncovered(text, checked, records, marker, drafted=bool(drafts), both_scopes=both)
    if not reading.draft:
        for text in drafts:
            reading.draft += uncovered(text, checked, records, marker, draft=True, both_scopes=both)
    reading.draft = list(dict.fromkeys(reading.draft))[:8]
    reading.found = list(dict.fromkeys(out))
    if not out:
        for drafted, text in [(False, t) for t in texts] + [(True, t) for t in ([] if reading.draft else drafts)]:
            reading.sentences += [(s, r, drafted) for s, r in _looked_up(text, checker, checked, marker, drafted)]
    return reading.found[:8]


def engagement_record(records: Records) -> dict[str, Any]:
    return {"facilities": list(records.sites), "reporting months": sorted(records.months),
            "facilities with a month with no bill": gap_sites(records), **records.about}


def _looked_up(text: str, checker: Checker, checked: Sequence[Checked], marker: re.Pattern[str],
               drafted: bool) -> list[tuple[str, list[dict[str, Any]]]]:
    """Each sentence of ``text`` with what the records say now about the facts on it and the things it names."""

    records = checker.records
    plain = marker.sub(lambda m: " " * len(m.group(0)), text)
    found, named, cut = _cut(plain, records)
    found = _titles(found, {r for c in checked for r in c.reqs | c.refs})
    spans = [(a, b, c) for c in checked
             for a, b in _spans(_own(c.words, marker), plain)]
    out: list[tuple[str, list[dict[str, Any]]]] = []
    for a, b in cut:
        if not re.search(r"\w", named[a:b]):
            continue
        held = [one for x, y, c in spans if x < b and y > a for one in c.held]
        if _NO_REASON.match(plain[a:b].strip()):  # of what was said so far
            held += [one for _, before in out for one in before]
        if _heads((a, b), plain, found, spans):
            held += [one for x, _, c in spans if x >= b for one in c.held]
        named_here = [t for t in found if a <= t.start < b]
        refs = {ref for t in named_here if t.kind == "doc" for ref in t.value}
        refs |= {t.value for t in named_here if t.kind == "req"}
        refs |= {_base(m[1]) for m in marker.finditer(text) if a <= m.start() < b + 1}
        held += [checker.record(ref) for ref in sorted(refs)
                 if ref in records.documents or ref in records.requests or ref in checker.held]
        if group := _group(checker, named_here):
            held.append(group)
        if drafted:
            held += _on_file(records, {t.value for t in named_here if t.kind == "site"})
        out.append((" ".join(text[a:b].split()), held))
    return out


def _group(checker: Checker, named: Sequence[Token]) -> dict[str, Any] | None:
    """For a sentence that speaks of a facility's or a fuel's records, or of records in some state, without naming
    one file: every member with its own state, and the months with no bill."""

    if any(t.kind in ("doc", "req") for t in named):
        return None
    records = checker.records
    sites = {t.value for t in named if t.kind == "site"}
    labels = {t.value for t in named if t.kind == "label" and t.value[0] in ("category", "fuel", "refrigerant")}
    if not (sites or labels or any(t.kind in ("state", "quantifier") for t in named)):
        return None
    of = [*(f"facility {s}" for s in sorted(sites)), *(f"{k} {v}" for k, v in sorted(labels))]
    return {"every document of": of or "the whole engagement",
            "documents": [_member(records, ref) for ref, _ in checker.universe("documents", sites, labels, frozenset())],
            "months with no bill": _gap_lines(checker.gaps(sites, labels), records)}


def _filed(tags: Collection[tuple[str, str]]) -> str:
    return ", ".join(f"scope {v}" if k == "scope" else v for k, v in sorted(tags) if k != "site")


def _on_file(records: Records, sites: set[str]) -> list[dict[str, Any]]:
    """For a request: the bills already here, and the months without one, of the facilities it names."""

    return [{"facility": site, "bills on file": [
        f"{d.name}: {_filed(d.tags)} {', '.join(sorted(m for x in d.values for m in x.months))}"
        for d in records.documents.values() if d.tags and not (d.withdrawn or d.aside)
        and site.casefold() in {s.casefold() for s in d.sites}],
        "months with no bill": [f"{_filed(g.tags)}: {', '.join(sorted(g.months))}"
                                for g in records.gaps if g.site.casefold() == site.casefold()]}
        for site in records.sites if not sites or site.casefold() in sites]


# a sentence about a request that is not there: "draft", or one that hands a request over or asks about sending it
_DRAFTED = re.compile(
    r"\bdraft\w*\b|\b(?:here(?:'s|\s+is)|below\s+is)\b[^.?!:]{0,30}\brequest\b|^\W*(?:a\s+|the\s+)?request\s+"
    r"(?:for|to)\s+the\s+client\b|\bthis\s+request\b[^.!]*\?|\bsend\b[^.!]*\brequest\b[^.!]*\?"
    r"|\bi(?:'ve|\s+have)?\s+(?:prepared|written|made)\b[^.?!]{0,30}\brequest\b", re.IGNORECASE)
_REF = re.compile(r"\[[^\[\]\s]*\]")


def without_draft_talk(answer: str, records: Records) -> str:
    """The answer without its sentences about a draft that is not shown. One about a request that exists stays, and one
    that also states a figure, a state or a file stays, to be checked."""

    def stays(part: str) -> bool:
        said = part.strip()
        if not _DRAFTED.search(said):
            return True
        if "[req:" in said:
            return True
        found = tokens(_REF.sub(" ", said), records)[0]
        if any(t.kind == "req" and t.value in records.requests for t in found):
            return True
        return not said.endswith(("?", ":")) and any(t.kind in ("number", "state", "doc") for t in found)

    kept = [part for part in re.split(r"((?<=[.!?:])[ \t]+(?!\[)|\n)", answer) if stays(part)]
    return re.sub(r"[ \t]+\n", "\n", "".join(kept)).strip()


# --- a drafted request ----------------------------------------------------------------------------------------

_OTHER_SITE = re.compile(r"\b(?!(?:The|This|That|Our|Your|Each|Every|A|An|For|At)\b)[A-Z][\w'’-]+\s+"
                         r"(?i:Depot|Plant|Mill|Bakery|Store|Warehouse|Facility|Site|Yard|Works|Cent(?:er|re))\b")
_ASKS_FOR_A_BILL = re.compile(r"\b(?:send|provide|upload|share|supply|forward|attach)\b[^.?!]{0,80}?\b(?:bills?|invoices?)\b",
                              re.IGNORECASE)


def draft_problems(text: str, records: Records) -> list[Problem]:
    """A request must be for a facility there is, a month of the period and a bill that has not come in."""

    found, _, cut = _cut(text, records)
    out = []
    left = text
    for t in found:
        if t.kind == "site":
            left = left[:t.start] + " " * (t.end - t.start) + left[t.end:]
    if other := _OTHER_SITE.search(left):
        out.append(Problem("draft_unknown_facility", f"The draft names a facility the engagement does not have: '{other[0]}'."))
    written = [t.value[1] for t in found if t.kind == "period" and t.value[0] == "months"]
    months: set[str] = set()
    for given in written:
        held = {m for m in records.months if m in given or "????" + m[4:] in given}
        if records.months and len(held) < len(given):
            out.append(Problem("draft_month_outside", "The draft asks about a month outside the reporting period."))
        months |= held
    missing = any(t.kind == "state" and t.value == "missing" for t in found)
    if not (missing or _ASKS_FOR_A_BILL.search(text)):
        return out
    if missing and any(t.kind == "doc" for t in found):
        out.append(Problem("draft_file_is_here", "The draft says a file that is here has not come in."))
    sites = {t.value for t in found if t.kind == "site"}
    labels = {t.value for t in found if t.kind == "label" and t.value[0] in ("category", "fuel")}
    if re.search(r"\bgas\b", text, re.IGNORECASE) and not any(kind == "fuel" for kind, _ in labels):
        labels.add(("fuel", "natural gas"))
    here = [d for d in records.documents.values()
            if d.tags and not (d.withdrawn or d.aside) and all(_labelled(item, d.tags) for item in labels)]

    def has(site: str, month: str) -> bool:
        return any((not month or v.months and month in v.months) and (v.site.casefold() == site or site in
                   {s.casefold() for s in d.sites} and not v.site) for d in here for v in d.values)

    asked = sites or {s.casefold() for s in records.sites}
    for month in sorted(months) or ([""] if missing and sites and labels else []):
        if asked and all(has(site, month) for site in asked):
            out.append(Problem("draft_bill_is_here", "The draft asks for a bill that is already here."))
            break
    return out
