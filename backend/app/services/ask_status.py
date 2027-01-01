"""A statement that a document or a value is accepted, waiting, withdrawn, set aside or flagged as a duplicate is held
to the record's real state, read from the engagement itself and not from what the model looked up.

The answer is read clause by clause. A clause speaks of the files it names, else of those named just before it in the
sentence, else of the documents the sentence or the answer cites, else of every document ("all bills", "nothing":
always every document). A number in the clause that
is one of those documents' values narrows it to that value."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class DocState:
    name: str
    values: tuple[tuple[Decimal | None, bool], ...] = ()  # (the number, if it is one; accepted)
    withdrawn: bool = False
    aside: bool = False  # left out by the reviewers' decisions, withdrawn included
    flagged: bool = False  # an unresolved possible duplicate or overlap on one of its records

    @property
    def some(self) -> bool:
        return any(ok for _, ok in self.values)

    @property
    def every(self) -> bool:
        return bool(self.values) and all(ok for _, ok in self.values)


_NEGATOR = r"(?:not|never|isn['’]t|aren['’]t|wasn['’]t|weren['’]t|hasn['’]t|haven['’]t|nor)"
_WAIT = r"(?:waiting|pending|awaiting)\b(?!\s+(?:on|for)\s+(?:the\s+)?client)"
_NOTHING_WAITS = re.compile(r"\b(?:no|none|nothing)\b[^,]*?(?:\b" + _WAIT + r"|\bunaccepted\b|\bnot\s+(?:yet\s+)?accepted)"
                            r"|\b(?:is|are)\s+(?:not|no\s+longer)\s+" + _WAIT, re.IGNORECASE)
_NONE_ACCEPTED = re.compile(r"\b(?:no|none|nothing|neither)\b(?:\s+(?!and\b)\w+){0,4}?\s+accepted\b", re.IGNORECASE)
# said of everything, whatever is cited
_SWEEPING = re.compile(r"\b(?:all|every)\s+(?:of\s+)?(?:the\s+)?(?:documents?|bills?|files?|invoices?)\b|\bnothing\b",
                       re.IGNORECASE)
_PARTLY = re.compile(r"\b(?:partly|partially)[\s-]+accepted\b", re.IGNORECASE)
_NOT_ACCEPTED = re.compile(
    r"\b" + _NEGATOR + r"\b(?:\s+\w+){0,3}?\s+accepted\b|\bunaccepted\b|\byet\s+to\s+be\s+(?:accepted|reviewed)\b"
    r"|\b(?:needs?|requires?)\s+(?:to\s+be\s+)?(?:accept\w*|review\w*)|\bnot\s+(?:yet\s+)?(?:been\s+)?reviewed\b|\b" + _WAIT,
    re.IGNORECASE)
_IS_ACCEPTED = re.compile(
    r"(?:\b(?:is|are|was|were|been|being|all|both|already|now|fully|each|everything|marked(?:\s+as)?|shows?\s+as"
    r"|status(?:\s+is)?)\s+|\b(?:has|have)\s+(?:all\s+)?(?:been\s+)?|[,(:]\s*(?:and\s+)?)accepted\b"
    r"|\baccepted\s+by\b|^\s*accepted\b", re.IGNORECASE)
_ACCEPTED = re.compile(r"\baccepted\b", re.IGNORECASE)
_CONDITION = re.compile(r"\b(?:once|when|until|after|if|unless|before|only|whether)\b", re.IGNORECASE)
_NO = re.compile(r"\b(?:no|none|nothing|neither|" + _NEGATOR[3:-1] + r")\b", re.IGNORECASE)
_WITHDRAWN = re.compile(r"\bwithdrawn\b", re.IGNORECASE)
_ASIDE = re.compile(r"\bset[\s-]+aside\b", re.IGNORECASE)
_DUPLICATE = re.compile(r"\bduplicat\w*|\boverlap\w*", re.IGNORECASE)
_SAYS_ONE = re.compile(r"\b(?:is|are|there|possible|looks?|appears?|flagged|has|have)\b", re.IGNORECASE)
_EVERY = re.compile(r"\b(?:all|every|both|each|everything)\b", re.IGNORECASE)
# a state of something that is no document: a request, the approach, an exclusion, a result
_OTHER = re.compile(r"\b(?:requests?|approach|boundary|exclusions?|methodology|suggestions?|sign[\s-]?offs?|signed"
                    r"|results?|factors?|gwp|setup|findings?|examin\w*)\b", re.IGNORECASE)
_ANY = re.compile(r"\b(?:accept\w*|unaccepted|waiting|pending|awaiting|withdrawn|set[\s-]+aside|duplicat\w*|overlap\w*"
                  r"|reviewed|needs?\s+review)\b", re.IGNORECASE)
_DATE = re.compile(r"\b\d{1,4}[/-]\d{1,2}[/-]\d{1,4}\b|\b(?:19|20)\d\d\b")
_NUMBER = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?![\w])")
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
_CLAUSE = re.compile(r",?\s+\b(?:but|while|whereas)\b\s+|,?\s+\band\b\s+(?=\x00)|,\s+(?=\x00)", re.IGNORECASE)
_NAME = re.compile("\x00(\\d+)\x00")


def says_a_state(text: str) -> bool:
    return _ANY.search(text) is not None


def _holds(state: str, docs: list[DocState], numbers: list[Decimal], specific: bool, every: bool) -> bool:
    """Whether the documents spoken of are in ``state``."""

    matched = [[ok for d in docs for n, ok in d.values if n is not None and abs(n - x) < Decimal("0.005")]
               for x in numbers]
    matched = [m for m in matched if m]
    if state == "yes":
        if matched:
            return all(any(m) for m in matched)
        if specific or every:
            return bool(docs) and all(d.every for d in docs)
        return any(d.some for d in docs)
    if state == "not":
        return any(not all(m) for m in matched) if matched else any(not d.every for d in docs)
    if state == "none":
        return not any(d.some for d in docs)
    if state == "partly":
        return any(d.some and not d.every for d in docs)
    # "the accepted 11 therms": words that describe, refused only when what they describe is not accepted
    if matched:
        return all(any(m) for m in matched)
    return not specific or any(d.some for d in docs)


def problems(answer: str, cited: Collection[str], states: Mapping[str, DocState], marker: re.Pattern[str]) -> list[str]:
    """Why a state the answer gives is not the record's."""

    text = re.sub(r"([.!?])((?:\s*" + marker.pattern + r")+)", r"\2\1", answer)
    names = sorted({d.name.casefold() for d in states.values() if d.name}, key=len, reverse=True)
    if names:
        found = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, names)) + r")(?![\w-])", re.IGNORECASE)
        text = found.sub(lambda m: f"\x00{names.index(m[0].casefold())}\x00" if m[0].casefold() in names else m[0], text)

    def cited_in(refs: Collection[str]) -> list[str]:
        return [i for r in refs if r.startswith("doc:") and (i := r[4:].split("#")[0]) in states]

    out: list[str] = []
    for sentence in _SENTENCE.split(text):
        refs = marker.findall(sentence)
        here = cited_in(refs) or cited_in(cited)
        before: list[str] = []
        for clause in _CLAUSE.split(marker.sub(" ", sentence)):
            named = [i for n in _NAME.findall(clause) for i, d in states.items() if d.name.casefold() == names[int(n)]]
            before = named or before
            words = _NAME.sub(" that file ", clause)
            if not says_a_state(words) or (not before and (_OTHER.search(words) or any(
                    r.startswith(("req:", "meth:")) for r in refs))):
                continue
            ids = before or ([] if _SWEEPING.search(words) else here)
            specific = bool(ids)
            docs = [states[i] for i in ids] if specific else list(states.values())
            numbers = []
            for token in _NUMBER.findall(_DATE.sub(" ", words)):
                try:
                    numbers.append(Decimal(token.replace(",", "")))
                except InvalidOperation:
                    continue
            every = _EVERY.search(words) is not None or _SWEEPING.search(words) is not None
            wrong = any(not _holds(state, docs, numbers, specific, every) for state in _accept_claims(words))
            negated = _NO.search(words) is not None
            for pattern, held in ((_WITHDRAWN, [d.withdrawn for d in docs]), (_ASIDE, [d.aside for d in docs]),
                                  (_DUPLICATE, [d.flagged for d in docs])):
                said = pattern.search(words)
                if not said or _CONDITION.search(words[:said.start()]):
                    continue
                if pattern is _DUPLICATE and ("reporting period" in words.casefold()
                                              or not specific and not _SAYS_ONE.search(words)):
                    continue
                wrong = wrong or (any(held) if negated else not any(held))
            if wrong:
                which = ", ".join(d.name for d in docs[:3]) if specific else "The documents"
                out.append(f"{which}: the records do not show the state you give. Say only what the lookups show about "
                           "accepted, waiting, withdrawn, set aside or duplicate, or leave it out.")
    return list(dict.fromkeys(out))


def _accept_claims(words: str) -> list[str]:
    if _NOTHING_WAITS.search(words):
        return ["yes"]
    if _PARTLY.search(words):
        return ["partly"]
    if _NONE_ACCEPTED.search(words):
        return ["none"]
    if _NOT_ACCEPTED.search(words):
        return ["not"]
    said = _ACCEPTED.search(words)
    if not said or _CONDITION.search(words[:said.start()]):
        return []
    return ["yes" if _IS_ACCEPTED.search(words) else "describing"]
