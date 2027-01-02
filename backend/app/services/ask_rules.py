"""What a statement of an Ask Sustentra answer says of its records, compared with the records' fields. No I/O.

``check`` puts a statement through ``ask_check`` (its figures, dates, files and names are of the records it names) and then
through the rules here: states, counts, missing months, which of two is the larger, a long bill, who did something, the
cause given for something, and whether the work is finished. Each rule finds in the statement what it is about (the file,
request, facility, fuel, month or side it names) and looks up the field of that record. Where the fields do not settle it,
the rule says nothing and the second reading decides.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Sequence
from decimal import Decimal
from typing import Any

from backend.app.services import ask_claims, ask_fuels
from backend.app.services.ask_check import (
    _BULLET, _COUNTED, _MONTH, _NAMES, _THINGS, Held, Number, Problem, Sources, _agrees, _blank, _fits, _known_names, _labels,
    _of_something_else, _values, base, dates_in, held, numbers_in, unknown_names,
)
from backend.app.services.ask_claims import Fact
from backend.app.services.ask_records import DocState, Gap, Listed

_I = re.IGNORECASE

# --- what is denied, and what is only possible ----------------------------------------------------------------------

_NOT = re.compile(r"\b(?:none|neither|nobody|no one)\b[^.;,:]*$|(?:\bnot|n['’]t|\bnever|\bno|\bnone|\bneither|\bnor|\bwithout|\byet to|\bnobody|\bzero|\b0)\b(?:[^\w:;.,]+[\w'’]+){0,4}[^\w:;.,]*$", _I)
_PERHAPS = re.compile(r"\b(?:if|once|until|till|when|whether|unless|should|could|would|can|cannot|(?-i:may)|might|must|needs?|to be|will|let)\b(?:[^\w:;.,]+[\w'’]+){0,6}[^\w:;.,]*$", _I)


def _said(text: str, at: re.Match[str], own: bool = True) -> bool | None:
    """True: the statement says this; False: it denies it; None: it only speaks of it as possible, needed or asked. Without
    ``own``, a "not" within the words themselves is part of what is said ("no gaps")."""

    if text.rstrip().endswith("?") or _PERHAPS.search(text[:at.start()]):
        return None
    if re.search(r"\b(?:who|whoever)\s+(?:has\s+)?$", text[:at.start()], _I):
        return True  # "the person who accepted it": that it was accepted is taken as known
    return not (_NOT.search(text[:at.start()]) or (own and re.search(r"\b(?:not|no|cannot|without)\b|n['’]t\b", at[0], _I)))


_MANY = r"(?:\s+(?!of\b|is\b|are\b|that\b|and\b|but\b)[\w'’-]+){0,4}?\s+(?:" + _THINGS + r"|evidence)\b"
_ALL = re.compile(rf"(?<!not )\b(?:all|every|each)\b(?:(?:\s+of)?(?:\s+(?:the|these|those|them))?{_MANY}|\s+of\s+(?:them|these|those)\b|\s+(?:\d+|are)\b)"
                  r"|(?<!not )\b(?:everything|all of it)\b", _I)
_ALL_SO = re.compile(r"(?<!not )\b(?:all|both|every|each|any)\b", _I)
_ONLY = re.compile(rf"^\W*(?:\w+,\s+)?only\s+(?!\d|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|some|part|scope|the|a|an|its|this|that|on|in|by|as|from)\b)\S+|\bthe\s+only\b(?:{_MANY}|\s+one\b)|\b(?:only|just)\s+(?:one|1)\b", _I)
_NONE = re.compile(rf"\bnone\s+of\s+(?:the|these|those|them)\b(?:\s+[\w'’-]+){{0,2}}?\s+{_THINGS}\b|\bnone\s+of\s+(?:these|those|them)\b|\bno\s+(?:[\w'’-]+\s+){{0,2}}?{_THINGS}\b", _I)
_KIND = ((re.compile(r"\b(?:document|bill|invoice|file|record|statement)s?\b|\bevidence\b", _I), "documents"),
         (re.compile(r"\brequests?\b", _I), "requests"), (re.compile(r"\b(?:months?|gaps?|checks?)\b", _I), "missing_months"),
         (re.compile(r"\b(?:facilit(?:y|ies)|sites?)\b", _I), "facilities"), (re.compile(r"\bexclusions?\b", _I), "exclusions"))


def _kinds(text: str) -> set[str]:
    return {kind for pattern, kind in _KIND if pattern.search(text)}


# --- what a statement is about ----------------------------------------------------------------------------------------

_GAS = re.compile(r"(?<!greenhouse )(?<!-)\bgas\b(?!\s+(?:emissions?|inventory|accounting))", _I)


class About:
    """The facility, fuel and months a statement names, or else those its question and earlier statements do."""

    def __init__(self, text: str, sources: Sources, before: str = "") -> None:
        here, there = (_labels(t, sources.records.sites) for t in (text, before))
        self.sites, self.fuels = here["site"], here["fuel"]
        self.sites_before, self.fuels_before = there["site"], there["fuel"]
        self.months = months_named(text)
        self.labels = here
        for fuels, said in ((self.fuels, text), (self.fuels_before, before)):  # bills of "gas" are of natural gas
            if not fuels and _GAS.search(said):
                fuels.append("natural gas")

    def one(self, kind: str) -> str:
        """The one facility or fuel meant, or ""."""

        here, before = (self.sites, self.sites_before) if kind == "site" else (self.fuels, self.fuels_before)
        found = list(dict.fromkeys(here)) or list(dict.fromkeys(before))
        return found[0] if len(found) == 1 else ""


def _of_fuel(tags: Collection[tuple[str, str]], fuel: str) -> bool:
    return any((kind == "category" and value == fuel) or (kind == "fuel" and ask_fuels.fit(fuel, value) >= 1) for kind, value in tags)


_RANGE = re.compile(rf"{_MONTH}(?:\s+\d{{4}})?\s*(?:to|through|until|till|-|–)\s*{_MONTH}")
_ORDER = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def months_named(text: str) -> set[int]:
    """The months a text names, those within "January to April" included."""

    out = {month for _, month, _, _ in dates_in(text)}
    for m in _RANGE.finditer(text):
        first, last = (_ORDER.index(m[i][:3].lower()) + 1 for i in (1, 2))
        out |= set(range(first, last + 1)) if first <= last else set()
    return out


def _documents(sources: Sources, site: str, fuel: str, months: Collection[int] = ()) -> dict[str, DocState]:
    """The engagement's documents of a facility, fuel and month of the period, each only when it is given."""

    period = {int(m[:4]) for m in sources.records.months}
    return {ref: doc for ref, doc in sources.records.documents.items()
            if (not site or site in {s.casefold() for s in doc.sites}) and (not fuel or _of_fuel(doc.tags, fuel))
            and (not months or any(int(m[5:]) in months and (not period or int(m[:4]) in period) for m in doc.months))}


# --- states -----------------------------------------------------------------------------------------------------------

State = Callable[[str], "bool | None"]


def _states(sources: Sources) -> tuple[tuple[re.Pattern[str], State], ...]:
    """Words for a state a record has, and whether a record has it (None: it has no such state, or only in part)."""

    docs, asked, r = sources.records.documents, sources.records.requests, sources.records

    def accepted(ref: str) -> bool | None:
        if ref in r.exclusions:
            return r.exclusions[ref][0] == "accepted"
        return docs[ref].accepted if ref in docs else None

    def status(wanted: str) -> State:
        return lambda ref: None if not (said := compared(ref)) else said == {wanted}

    def compared(ref: str) -> set[str]:
        return {str(row["status"]) for row in sources.rows.get(ref, ()) if row.get("status")} \
            if ref.startswith(("calc:", "line:")) else set()

    def counted(ref: str) -> bool | None:
        return any(v.counted for v in docs[ref].values) if ref in docs and docs[ref].values else None

    def request(test: Callable[[Any], bool]) -> State:
        return lambda ref: test(asked[ref]) if ref in asked else None

    def document(test: Callable[[DocState], bool | None]) -> State:
        return lambda ref: test(docs[ref]) if ref in docs else None

    def other(state: State) -> State:
        return lambda ref: None if (known := state(ref)) is None else not known

    def inside(doc: DocState) -> bool | None:
        return bool(doc.months & r.months) if doc.months and r.months else None

    return ((re.compile(rf"\b(?:accepted|reviewed|approved|signed[ -]off|through review)\b(?!\s+(?:{_THINGS}|evidence|figures?|data|quantit|approach|GWP))", _I), accepted),
            (re.compile(r"\b(?:waits?|waiting|awaiting|pending)\b(?![^.;]*\b(?:client|them|reply|answer|response)\b)|\bunreviewed\b|\bunaccepted\b", _I), other(accepted)),
            (re.compile(r"\b(?:waits?|waiting|awaiting)\b[^.;]*\b(?:client|them|reply|answer|response)\b|\bwith the client\b", _I), request(lambda a: "awaiting_client" in a.states)),
            (re.compile(r"\b(?:set aside|withdrawn|rejected)\b", _I), document(lambda d: d.aside)),
            (re.compile(r"\b(?:duplicates?|repeats)\b", _I), document(lambda d: d.flagged)),
            (re.compile(r"\b(?:corrupt\w*|unreadable)\b", _I), document(lambda d: bool(d.read))),
            (re.compile(r"\b(?:could|can|was|were)\s*(?:not|n['’]t)?\s+(?:be\s+)?(?:read|opened)\b(?!\s+from\b)", _I), document(lambda d: not d.read)),
            (re.compile(r"\b(?:inside|within|falls? in|is in)\b[^.;,]{0,24}\bperiod\b", _I), document(inside)),
            (re.compile(r"\b(?:outside|out of)\b[^.;,]{0,24}\bperiod\b", _I), other(document(inside))),
            (re.compile(r"\bwithin\b[^.;]{0,24}\b(?:tolerance|threshold|materiality)\b", _I), status("within_tolerance")),
            (re.compile(r"\b(?:outside|exceeds?|above|over|beyond)\b[^.;]{0,24}\b(?:tolerance|threshold|materiality)\b", _I), status("exceeds_tolerance")),
            (re.compile(r"(?:\b(?:counted|included|is|are|goes|go)\b[^.;,]{0,24}\b(?:in|into|towards?)|\bpart of)\b[^.;,]{0,24}\b(?:totals?|calculation|scope\s?[12])\b|\bcounted\b", _I), counted),
            (re.compile(r"\b(?:included|counted|covered|in scope)\b", _I), lambda ref: False if ref in r.exclusions else None),
            (re.compile(r"\b(?:left out|excluded|kept out|missing)\b[^.;,]{0,12}\b(?:of|from)\b[^.;,]{0,24}\b(?:totals?|calculation)\b", _I), other(counted)),
            (re.compile(r"\bthe client\b[^.;,]{0,12}\b(?:uploaded|provided|supplied|sent)\b|\b(?:uploaded|provided|supplied) by the client\b|\b(?:bills?|files?|documents?|invoices?) from the client\b", _I),
             document(lambda d: d.by_client)),
            (re.compile(r"\b(?:sent|emailed|submitted|went out|gone (?:out|to the client))\b(?!\s+(?:us|back|in|by)\b)", _I), request(lambda a: "draft" not in a.states)),
            (re.compile(r"\b(?:still|is|are|as)\s+(?:(?:a|an|only|just|in|still)\s+){0,2}drafts?\b", _I), request(lambda a: "draft" in a.states)),
            (re.compile(r"\b(?:closed|resolved)\b", _I), request(lambda a: not a.open)),
            (re.compile(r"\b(?:is|are|still|remains?|both|all)\s+open\b|\boutstanding\b|\bunresolved\b", _I), request(lambda a: a.open)),
            (re.compile(r"\bunanswered\b", _I), request(lambda a: a.replies == 0)),
            (re.compile(r"\b(?:replied|responded|answered)\b|\b(?:has|have|had|with|without)\s+(?:\w+\s+)?repl(?:y|ies)\b", _I), request(lambda a: a.replies > 0)))


def named_records(text: str, sources: Sources, cited: Collection[str]) -> list[tuple[int, frozenset[str]]]:
    """Each file, request and cited exclusion the text calls by name: (where, the records of that name)."""

    out = [(at[0], frozenset(docs)) for _, docs, at in _known_names(text, sources)]
    low = text.casefold()
    for ref, asked in sources.records.requests.items():
        title = asked.title.casefold().strip()
        out += [(m.start(), frozenset({ref})) for m in re.finditer(rf"(?<!\w){re.escape(title)}(?!\w)", low)] if len(title) > 4 else []
    left_out = {ref: set(re.findall(r"[a-z]{5,}", text_.partition(":")[0].casefold())) - {"excluded", "exclusion", "because", "since"}
                for ref, (_, text_) in sources.records.exclusions.items()}
    for ref in (r for r in left_out if r in cited):
        own = left_out[ref] - set().union(*(w for r, w in left_out.items() if r != ref))
        out += [(m.start(), frozenset({ref})) for m in re.finditer(r"[a-z]{5,}", low) if m[0] in own]
    return sorted(out, key=lambda x: x[0])


_OTHERS = re.compile(rf"\b(?:others?|rest|both|they|these|those|none|all|every)\b|\b{_THINGS}\b|\bthe total\b", _I)


def states_differ(text: str, refs: Sequence[str], sources: Sources, named: Sequence[tuple[int, frozenset[str]]], about: About | None) -> str:
    """A state the statement gives a record that its field contradicts. The record is the one named before the word (since
    the last state), or the one that a facility, fuel and month name; when none is, it is the records cited, and then only
    what every one of them contradicts is wrong (with "all" or "none": what any one of them does)."""

    states = _states(sources)
    words = sorted({m.span() for pattern, _ in states for m in pattern.finditer(text)})
    of_kind = list(_documents(sources, next(iter(about.sites), ""), next(iter(about.fuels), ""))) if about and about.fuels else []
    for pattern, state in states:
        for m in pattern.finditer(text):
            said = _said(text, m)
            if said is None:
                continue
            own = About(text[slice(*_clause(text, m.start()))], sources)  # "Pine Hollow's July gas bill is accepted"
            meant = [frozenset(_documents(sources, own.sites[0], own.fuels[0], own.months))] if about and not named and (
                len(set(own.sites)), len(set(own.fuels)), len(own.months)) == (1, 1, 1) else []
            start = max((end for at, end in words if end <= m.start()), default=0)
            group = [docs for at, docs in named if start <= at < m.start()]
            if not group and not _OTHERS.search(text[start:m.start()]):
                before = [docs for at, docs in named if at < start]
                group = before[-1:] or ([docs for at, docs in named if at >= m.end()][:1] if re.search(r":\s*$|^\W*$", text[m.end():m.end() + 2]) else [])
            known = [[h for r in docs if (h := state(r)) is not None] for docs in group or meant]
            if group and any(known):
                if any(has and all(h is not said for h in has) for has in known):
                    return m[0]
                continue
            if not group and any(known) and all(has and all(h is not said for h in has) for has in known):
                return m[0]
            if meant and not meant[0] and said and re.search(r"accepted|uploaded|approved", m[0], _I) and not sources.records.exclusions.keys() & set(refs):
                return f"{m[0]} (no such document is on the engagement)"
            has = [h for ref in refs if (h := state(ref)) is not None]
            if not has and not named and not any(r in sources.lists for r in refs):  # the records cited have no such state: those of the fuel named do
                has = [h for ref in of_kind if (h := state(ref)) is not None]
            part = text[slice(*_clause(text, m.start()))]
            whole = _ALL_SO.search(part) if said else re.search(r"\b(?:none|neither|no one|nobody)\b", part, _I)
            if has and (all(h is not said for h in has) or (whole and any(h is not said for h in has))) and not (named and group):
                return m[0]
    return ""


# words for a state that no record of an engagement has: an assistant never says a thing was verified
_NO_STATE = re.compile(r"\b(?:verified|approved|signed[ -]off|all clear|cross-?checked|confirmed|validated|audited)\b(?!\s+(?:emissions?|statement|figures?|totals?|data)\b)", _I)
_ACTS = re.compile(r"\b(?:accepted|approved|signed|reviewed|verified|confirmed|uploaded|rejected|prepared|checked|closed|sent|submitted|decided|declined|refused)\b", _I)


def unheld_act(text: str, cited: Sequence[str], sources: Sources, here: Held) -> str:
    """Something said to be verified or approved that no cited record says was; or a person said to have acted whom no cited
    record but the engagement's setup names."""

    for m in _NO_STATE.finditer(text):
        if _said(text, m) and m[0].casefold() not in here.text:
            return f"no record says that anything was {m[0].lower()}"
    acts = [m for m in _ACTS.finditer(text)]
    others = [r for r in here.refs if not r.startswith("eng:")]
    if not acts and (not others or re.search(r"\bcontacts?\b", text, _I)):
        return ""
    contacts = [str(c) for c in sources.records.about.get("client contacts") or ()]
    people = {c for c in contacts for w in [c, *re.findall(r"[\w'’-]{4,}", c)] if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text)}
    own = {s.casefold() for s in (*sources.records.sites, str(sources.records.about.get("client") or ""))}
    for m in re.finditer(r"\bby\s+((?:[A-Z][\w'’-]+\s+)+[A-Z][\w'’-]+)|((?:[A-Z][\w'’-]+\s+)+[A-Z][\w'’-]+)\s+(?=(?:has\s+|had\s+)?" + _ACTS.pattern + ")", text):
        name = (m[1] or m[2]).strip()
        if not any(name.casefold().startswith(o) or o in name.casefold() for o in own if o):
            people.add(name)
    said = " ".join(str(sources.rows.get(r)) for r in others).casefold() + " ".join(
        f"{a.title} {a.text}" for r in others if (a := sources.records.requests.get(r))).casefold()
    for name in people:
        acted = not re.search(r"\b(?:not|nor|no record|nothing)\b[^.;]*\b(?:says?|names?|shows?|gives?|records?|mentions?|states?)\b", text, _I)
        if acted and name.casefold() not in said:
            return f"no record named here but the engagement's setup names {name}"
    return ""


_MINE = re.compile(r"\b(?:i|we)(?:['’]ve|['’]ll|\s+have|\s+will)?\s+(?:\w+\s+)?(?:send|sent|email(?:ed)?|submit(?:ted)?|forward(?:ed)?|message[d]?|notif(?:y|ied))\b"
                   r"|\b(?:draft|request|message|email|reminder)\b[^.;]{0,40}\b(?:sent|emailed|submitted|forwarded|went out|gone out|delivered|on its way)\b", _I)


def said_sent(text: str, cited: Sequence[str], sources: Sources, named: Sequence[tuple[int, frozenset[str]]]) -> bool:
    """The assistant saying that it sent something, or that a request went out that no record shows as sent. A draft is a
    suggestion: only a person sends it."""

    for m in _MINE.finditer(text):
        if re.match(r"i\b", m[0], _I) and not re.search(r"\b(?:not|never)\b|n['’]t\b", text[:m.end()], _I):
            return True
        if _said(text, m):
            requests = sources.records.requests
            meant = {r for _, refs in named for r in refs if r in requests} or {r for r in cited if r in requests} \
                or {x for r in cited if r in sources.lists for x in sources.lists[r].members if x in requests}
            if not any("draft" not in requests[r].states for r in meant) and not any(r.startswith("req:") and r not in requests for r in cited):
                return True
    return False


# --- months ------------------------------------------------------------------------------------------------------------

_COVERED = re.compile(r"\b(?:every|each|all(?:\s+(?:the|of\s+the|twelve|12))?)\s+months?\b|\b(?:whole|entire|full|all)\s+year\b|\byear[- ]round\b"
                      r"|\bno\s+(?:missing\s+months?|months?|gaps?)\b(?!\s+(?:of|with)\b)|\bwithout\s+(?:a\s+|any\s+)?(?:break|gaps?|interruption)\b|\bcontinuous\w*\b"
                      r"|\buninterrupted\b|\bfully\s+covered\b", _I)
_LACKS = re.compile(r"\b(?:missing|lacks?|lacking|uncovered|absent|gaps?)\b|\bno\b[^.,;]{0,40}\b(?:bills?|invoices?|documents?|records?)\b|\bwithout\b|\bnot\s+(?:covered|billed)\b"
                    r"|\b(?:apart\s+from|except(?:\s+for)?)\b|\brest\s+of\s+the\s+year\s+is\b", _I)
_HAS = re.compile(r"\b(?:covered|covers?|have|has|billed|on\s+file|there\s+(?:is|are)|bills?\s+for)\b", _I)
_ONLY_THESE = re.compile(r"\bonly\b|\bsole\b|\bapart\s+from\b|\bexcept\b|\brest\s+of\s+the\s+year\b|\bjust\b", _I)
_CLAUSE = re.compile(rf"[.;:](?=\s|$)|,?\s+(?:but|while|whereas|although|so)\b|,\s*and\b(?!\s+{_MONTH})|,\s*(?=no\b)", 0)


def _gaps(cited: Sequence[str], about: About, sources: Sources, anyway: bool) -> list[Gap]:
    """The missing-month checks a statement is about: those it cites, narrowed to its facility and fuel; with ``anyway``
    those of its facility and fuel even when it cites none."""

    named = {m for r in cited for m in (r, *(sources.lists[r].members if r in sources.lists else ()))}
    found = [g for g in sources.records.gaps if g.ref in named]
    site, fuel = about.one("site"), about.one("fuel")
    if not found:
        if not anyway or not site:
            return []
        found = [g for g in sources.records.gaps if g.site.casefold() == site]
    for kind, test in ((site, lambda g: g.site.casefold() == site), (fuel, lambda g: _of_fuel(g.tags, fuel))):
        if kind and (narrower := [g for g in found if test(g)]):
            found = narrower
    return found


def months_differ(text: str, cited: Sequence[str], sources: Sources, about: About) -> str:
    claims = [m for m in _COVERED.finditer(text) if _said(text, m, own=False)]
    gaps = _gaps(cited, about, sources, bool(claims))
    if not gaps:
        return ""
    checks = any(r.startswith("calc:check:") or (r in sources.lists and sources.lists[r].what == "missing_months") for r in cited)
    if checks and (m := re.search(r"\bcomplete\b", text, _I)) and _said(text, m) and not _ONLY_THESE.search(text):
        claims.append(m)
    if claims and any(g.months for g in gaps):
        return f"{claims[0][0].strip()}, but months are missing: {', '.join(sorted(gaps[0].months))}"
    if not checks or len({g.months for g in gaps}) > 1:
        return ""
    gone = {int(m[5:]) for m in gaps[0].months}
    there = {int(m[5:]) for m in sources.records.months} - gone
    only = bool(_ONLY_THESE.search(text))
    if len(gone) != 1 and (m := re.search(r"\b(?:the\s+)?only\s+(?:missing\s+)?month\b", text, _I)) and _LACKS.search(text) and _said(text, m):
        return f"{len(gone)} months are missing"
    for part in _CLAUSE.split(text):
        named = months_named(part or "")
        if not named or _PERHAPS.search(f"{part} x"):
            continue
        lacks = _LACKS.search(part)
        if not lacks and not _HAS.search(part):
            continue
        right, wrong = (gone, there) if lacks else (there, gone)
        if named & wrong and not (named & right and not only):
            return f"{'missing' if lacks else 'covered'} {', '.join(_ORDER[m - 1] for m in sorted(named & wrong))}"
        if only and (_ONLY_THESE.search(part) or len(gone) > len(named)) and named < right:
            return f"only these are {'missing' if lacks else 'covered'}"
    return ""


# --- counts -------------------------------------------------------------------------------------------------------------

_AT_LEAST = re.compile(r"\bat\s+least\s*$", _I)
_KEYS = {"documents": re.compile(r"doc|count|total|file|bill"), "requests": re.compile(r"request|count|total"),
         "missing_months": re.compile(r"month|count"), "facilities": re.compile(r"facilit|site|count"), "exclusions": re.compile(r"exclu|count")}


def _unsaid(listed: Listed, text: str, before: str, sources: Sources) -> str:
    """What a list was narrowed to that neither the statement nor what it follows says: its count is not the whole's."""

    said = f"{before} {text}"
    labels = About(said, sources).labels
    if (fuel := str(listed.of.get("fuel") or "")) and not any(ask_fuels.fit(f, ask_fuels.key_of(fuel)) or f == fuel.casefold() for f in labels["fuel"]):
        return fuel
    if (site := str(listed.of.get("facility") or "")) and site.casefold() not in labels["site"] and len(sources.records.sites) > 1 \
            and not re.search(r"\b(?:first|second|third|this|that|the)\s+(?:site|facility|one)\b", said, _I):
        return site
    if (words := str(listed.of.get("words") or "")) and not any(w in said.casefold() for w in words.casefold().split()):
        return words
    return ""


def counts(n: Number, noun: str, text: str, cited: Sequence[str], sources: Sources, about: About, before: str, here: Held) -> set[int] | None:
    """What "3 bills" may say, from the fields of the records it names; None when they do not settle it."""

    kinds = _kinds(noun)
    kind = next(iter(kinds)) if len(kinds) == 1 else ""
    lists = [sources.lists[r] for r in cited if r in sources.lists]
    docs = {r: sources.records.documents[base(r)] for r in cited if base(r) in sources.records.documents}
    phrase = text[n.at:n.at + len(n.written) + 60]
    end = re.search(rf"{_THINGS}\b", phrase, _I)
    near = phrase[:end.end()] if end else phrase
    of = re.search(r"\bof\s+(?:\S+\s+){0,5}$", text[:n.at], _I) is not None
    if kind == "missing_months":
        gaps = _gaps(cited, about, sources, False)
        out: set[int] = set()
        if gaps:
            if re.search(r"\b(?:gaps?|checks?)\b", noun, _I):
                return {len(gaps)}
            missing = {sum(len(g.months) for g in gaps)} | ({len(gaps[0].months)} if len({g.months for g in gaps}) == 1 else set())
            out = missing if _LACKS.search(text) else missing | {len(sources.records.months) - m for m in missing}
        for doc in docs.values():
            out.add(len(doc.months))
        if len(docs) > 1:
            out.add(len({m for d in docs.values() for m in d.months}))
        if any(r.startswith("eng:") for r in cited):
            out.add(len(sources.records.months))
        return out or None
    if kind == "facilities":
        named = len(set(about.sites))
        listed = {len({s for m in x.members if m in sources.records.documents for s in sources.records.documents[m].sites}) for x in lists if x.what == "documents"}
        return {len(sources.records.sites)} | ({named} if named > 1 else set()) | listed
    ours = [x for x in lists if x.what == kind]
    if kind and ours:
        out = set()
        for x in ours:
            if _unsaid(x, text, before, sources) and not of:
                continue
            fuel = next(iter(_labels(near, ())["fuel"]), "")
            site = about.sites[0] if len(set(about.sites)) == 1 else ""
            if kind == "documents" and ((fuel and not x.of.get("fuel")) or (site and not x.of.get("facility") and not x.of.get("words"))):
                inside = _documents(sources, site if not x.of.get("facility") else "", fuel if not x.of.get("fuel") else "")
                out.add(sum(m in inside for m in x.members))
                if of:
                    out.add(len(_documents(sources, site or str(x.of.get("facility") or "").casefold(), fuel or str(x.of.get("fuel") or "").casefold())))
            else:
                out |= {x.count} | ({x.out_of} if of else set())
                for pattern, state in _states(sources):
                    if kind == "documents" and not x.of.get("status") and pattern.search(text):
                        has = [state(m) for m in x.members]
                        out |= {has.count(True), has.count(False)}
        return out
    if kind == "exclusions":
        return {sum(r in sources.records.exclusions for r in cited)}
    if n.value == 1:
        return None
    if kind:
        facts = {int(f.value) for f in here.facts if any(_KEYS[kind].search(k.casefold()) for k in f.get("count")) and base(f.ref) not in sources.lists}
        return facts or None
    return None





def _lists_near(cited: Sequence[str], sources: Sources) -> dict[str, Listed]:
    """The lists whose members are the records a statement names, when it names no list itself."""

    named = {base(r) for r in cited}
    return {r: x for r, x in sources.lists.items() if named and x.what != "facilities" and not named & set(sources.lists) and named <= {base(m) for m in x.members}}


def _every_site(text: str, about: About, sources: Sources) -> bool | None:
    """"All facilities have gas bills", gone through facility by facility; None when it says nothing of bills."""

    if not about.fuels and not re.search(r"\b(?:bills?|invoices?|documents?)\b", text, _I):
        return None
    enough = any if re.search(r"\bor\b", text, _I) else all
    return all(enough(bool(_documents(sources, site.casefold(), fuel)) for fuel in about.fuels or [""]) for site in sources.records.sites)


def amount_differs(text: str, cited: Sequence[str], sources: Sources, about: About, before: str) -> tuple[str, str]:
    """(the words at fault, the list the server adds). "all" and "the only one" need a complete list, of that kind of
    thing, that says so; "none" may not stand against one, or against the documents of the month or facility it names. A
    list the statement does not name is added when its members are the records it does name."""

    lists = [sources.lists[r] for r in cited if r in sources.lists]
    named, near = {base(r) for r in cited}, _lists_near(cited, sources)

    def backed(test: Callable[[Listed], bool], found: str) -> tuple[bool, str]:
        kinds = _kinds(found)
        fits = [x for x in lists if (not kinds or x.what in kinds) and not _unsaid(x, text, before, sources)]
        added = next((r for r, x in near.items() if (not kinds or x.what in kinds) and not _unsaid(x, text, before, sources) and test(x)), "")
        return bool(added) or any(test(x) for x in fits), added

    docs = [d for r in named if (d := sources.records.documents.get(r))]
    checks = any(r.startswith("calc:check:") for r in cited) or any(x.what == "missing_months" for x in lists)
    if (found := _ONLY.search(text)) and not (checks and (about.months or _kinds(found[0]) == {"missing_months"})):
        ok, added = backed(lambda x: x.count == 1, found[0])
        return ("" if ok else found[0], added)
    if (found := _ALL.search(text)) and _kinds(found[0]) != {"missing_months"} and not _PERHAPS.search(text[:found.start()]) and not text.rstrip().endswith("?"):
        if _kinds(found[0]) == {"facilities"}:
            whole = _every_site(text, about, sources)
            ok = any(x.what == "facilities" and x.count == x.out_of for x in lists) or any(r.startswith("eng:") for r in cited) or whole is True
            return ("" if ok and whole is not False else found[0], "")
        ok, added = backed(lambda x: x.count == x.out_of > 0, found[0])
        of_one = len(docs) == len(named) == 1 and bool(docs[0].fields) and re.search(r"\bvalues?\b|\bit\b", text) is not None
        return ("" if ok or of_one else found[0], added)
    if found := _NONE.search(text):
        kinds = _kinds(found[0])
        if kinds == {"facilities"} and about.fuels and not _COVERED.search(text):
            some = any(_documents(sources, site.casefold(), fuel, about.months) for site in sources.records.sites for fuel in about.fuels)
            return (found[0] if some else "", "")
        what = re.sub(rf"(?i)^(?:no|none\s+of)\b|\b(?:the|these|those|other|such)\b|\b{_THINGS}\b", " ", found[0])
        what = _blank(what, [m.span() for m in [*ask_fuels.pattern().finditer(what), *_GAS.finditer(what), *re.finditer(r"(?i)\belectricity\b", what)]])
        if re.search(r"\w", what) and not any(p.search(what) for p, _ in _states(sources)):
            return "", ""  # "no refrigerant records": the list does not say which are
        after = re.split(r"[;,]\s", text[found.end():])[0] if "documents" in kinds else ""
        months = months_named(text) if "documents" in kinds else set()
        if "documents" in kinds and not months and re.search(r"\bmonths?\b", text, _I):
            return "", ""  # "four months have no bill": a count of months
        if months or (kinds == {"documents"} and _labels(f"{found[0]} {after}", sources.records.sites)["site"]):
            fuel = next(iter(_labels(f"{found[0]} {after}", ())["fuel"]), "") or about.one("fuel")
            return (found[0], "") if about.one("site") and fuel and _documents(sources, about.one("site"), fuel, months) else ("", "")
        if any(p.search(text[found.start():]) for p, state in _states(sources) if any(state(m) is not None for x in lists for m in x.members)):
            return "", ""  # none of them has a state: the states say whether that is so
        ours = [x for x in lists if x.what in kinds]
        if ours and all(x.count for x in ours):
            return found[0], ""
    return "", ""


# --- which of two is larger ---------------------------------------------------------------------------------------------

_UP = r"more|higher|larger|greater|bigger|exceeds?|exceeded|above|outweighs?|ahead\s+of|tops?|overstate[sd]?"
_DOWN = r"less|lower|smaller|below|trails?|behind|understate[sd]?"
_THAN = re.compile(rf"\b(?:(?P<up>{_UP})|(?P<down>{_DOWN}))\b(?!\s+than\s+(?:about\s+)?[\d$]|\s+(?:complete|recent|likely|urgent|detail|information|work)\b|\s+of\s+(?!the\s+two\b))", _I)
_MOVED = re.compile(r"\b(?:(?P<up>rose|risen|rises?|climb(?:s|ed)|went\s+up|goes\s+up|gone\s+up|increased?|increases|grew|grown|jumped|doubled|tripled)"
                    r"|(?P<down>fell|fallen|falls|dropp?(?:s|ed)|went\s+down|goes\s+down|gone\s+down|decreased?|decreases|declined|shrank|halved))\b"
                    r"(?!\s+(?:from\s+the\s+(?:inventory|totals?|boundary)|inside|outside|within|due|in\s+scope|under)\b)", _I)
_ALIKE = re.compile(r"\b(?:is|was|are|were|stayed|remained|be)\s+(?:\w+\s+)?(?:the\s+same(?:\s+(?:size|in|as|for))?|identical|equal|unchanged|flat)\b(?!\s+(?:bill|month|site|facility|unit|period|document))", _I)
_MOST = re.compile(r"(?<!at )\b(?:(?P<up>highest|largest|biggest|greatest|peak|most(?!\s+of\b)|worst)|(?P<down>lowest|smallest|least|fewest))\b(?!\s+(?:recent|urgent|likely|important)\b)", _I)
_OURS = (("reported", re.compile(r"\b(?:company|client)(?:['’]s)?(?:\s+own)?(?:\s+(?:scope\s*[12]|figure|total|number|statement|states?|stated))?\b", _I)),
         ("recalculated", re.compile(r"\b(?:re-?calculat\w*|our|we)\b", _I)))


def _amounts(here: Held, sources: Sources, labels: dict[str, list[str]]) -> list[Fact]:
    """The amounts the cited records hold, each with what it is of: no counts, differences or parts by gas."""

    out = []
    for f in here.facts:
        if f.unit in ("", "%", "status") or f.ref.startswith(("calc:worked", "req:", "eng:", "calc:list")) or f.get("count") or f.get("difference") \
                or (f.get("gas") and not labels["gas"]):
            continue
        if f.ref.startswith("doc:") and f.get("scope") and not f.get("side"):
            doc = sources.records.documents.get(base(f.ref))
            if doc and any(v.covers for v in doc.values):
                f = Fact(f.value, f.unit, f.ref, f.tags | {("side", "reported")}, f.raw)
        out.append(f)
    return out


def _places(text: str, kind: str, about: About, sources: Sources) -> list[tuple[int, str]]:
    """Where the text names each facility, month, fuel or side."""

    if kind == "site":
        return sorted((m.start(), name) for name, pattern in ask_claims.site_patterns(sources.records.sites) for m in pattern.finditer(text))
    if kind == "month":
        return sorted((at[0], _LONG[month - 1]) for _, month, _, at in dates_in(text))
    if kind == "fuel":
        return sorted((m.start(), ask_fuels.key_of(m[0])) for m in ask_fuels.pattern().finditer(text))
    found = sorted((m.start(), m.end(), side) for side, pattern in _OURS for m in pattern.finditer(text))
    return [(at, side) for at, _, side in found]


_LONG = "january february march april may june july august september october november december".split()


def _of(facts: Iterable[Fact], kind: str, name: str) -> dict[str, set[Decimal]]:
    """By unit, the amounts that are of this facility, month, fuel or side."""

    out: dict[str, set[Decimal]] = {}
    for f in facts:
        of = _values(f, kind)
        if (any(name == v or (kind == "fuel" and ask_fuels.fit(name, v)) for v in of)) and (kind != "month" or len(of) == 1):
            out.setdefault(f.unit, set()).add(abs(f.raw if f.raw is not None else f.value))
    return out


def _clause(text: str, at: int) -> tuple[int, int]:
    """The part of the sentence around ``at``: not past a full stop, semicolon or ", so" and ", and"."""

    breaks = [m.start() for m in re.finditer(r"[.;:](?=\s|$)|,\s+(?:so|and|but|while|whereas)\b", text)]
    return max((b for b in breaks if b < at), default=0), min((b for b in breaks if b > at), default=len(text))


def order_differs(text: str, cited: Sequence[str], sources: Sources, about: About, here: Held) -> str:
    """"more", "fell", "the same" and "the highest" where the records' own amounts say otherwise."""

    facts = _amounts(here, sources, about.labels)
    moved = _MOVED.search(text)
    found = moved or _THAN.search(text) or _ALIKE.search(text)
    if found and (said := _said(text, found)) is not None:
        for kind in ("side", "site", "month", "fuel"):
            if moved and kind != "month":
                continue
            others = [k for k in ("site", "month", "fuel", "scope") if k != kind and len(set(about.labels[k])) == 1]
            mine = [f for f in facts if all(_agrees(f, k, about.labels[k], text) for k in others)]
            at = _places(text, kind, about, sources)
            named = list(dict.fromkeys(name for _, name in at))
            there = {v for f in mine for v in _values(f, kind) if kind != "month" or len(_values(f, kind)) == 1} & ({"reported", "recalculated"} if kind == "side" else {*_LONG} if kind == "month" else
                {v for f in mine for v in _values(f, kind)})
            if len(named) < 2:
                if len(there) != 2 or (not named and not moved and found.re is not _ALIKE) or (named and not any(name == v or (kind == "fuel" and ask_fuels.fit(name, v)) for v in there for name in named)):
                    continue
                named += [v for v in there if not any(name == v or (kind == "fuel" and ask_fuels.fit(name, v)) for name in named)]
            if len(named) != 2:
                continue
            if moved:
                later, first = sorted(named, key=_LONG.index, reverse=True)
            elif found.re is _ALIKE:
                later, first = named
            else:
                start, end = _clause(text, found.start())
                before = [name for where, name in at if start <= where < found.start()]
                after = [name for where, name in at if found.end() <= where < end]
                if not before and not after:
                    continue
                later = before[-1] if before else after[0]
                first = next(name for name in named if name != later)
            a, b = _of(mine, kind, later), _of(mine, kind, first)
            units = ["t"] if "t" in a and "t" in b else [u for u in a if u in b]
            for unit in units[:1]:
                high = found.groupdict().get("up") is not None
                if found.re is _ALIKE:
                    wrong = (not a[unit] & b[unit]) is said
                elif high:
                    wrong = max(a[unit]) <= min(b[unit]) if said else min(a[unit]) > max(b[unit])
                else:
                    wrong = min(a[unit]) >= max(b[unit]) if said else max(a[unit]) < min(b[unit])
                if wrong:
                    return f"'{found[0]}': by the records it is not so"
                return ""
    if moved and _said(text, moved) and not any(r in sources.records.exclusions for r in cited):
        months = {v for f in facts for v in _values(f, "month") if len(_values(f, "month")) == 1}
        if len(months) < 2:
            return f"'{moved[0]}' needs the amounts of two periods, from their records"
    return _extreme(text, cited, sources, about, here, facts)


def _extreme(text: str, cited: Sequence[str], sources: Sources, about: About, here: Held, facts: Sequence[Fact]) -> str:
    """"the highest month", "the smallest bill": the one named against every member of the list cited."""

    found = _MOST.search(text)
    if not found or not _said(text, found):
        return ""
    high = found["up"] is not None
    records = sources.records
    if re.search(r"\b(?:missing|gaps?|coverage|without)\b", text, _I):
        own = [g for g in records.gaps if g.ref in cited]
        every = [g for r in cited if r in sources.lists for g in records.gaps if g.ref in sources.lists[r].members]
        if len(own) == 1 and every:
            most = max(len(g.months) for g in every) if high else min(len(g.months) for g in every)
            return "" if len(own[0].months) == most else f"'{found[0]}': the list gives another"
        return ""
    lists = [sources.lists[r] for r in cited if r in sources.lists and sources.lists[r].what == "documents"] or list(_lists_near(cited, sources).values())
    members = {m for x in lists[:1] for m in x.members if m in records.documents}
    if members:
        named = {r for _, docs, _ in _known_names(text, sources) for r in docs} or {
            m for m in members if about.months and {int(x[5:]) for x in records.documents[m].months} == about.months} or {base(r) for r in cited if base(r) in members}
        units: dict[str, dict[str, Decimal]] = {}
        for m in members:
            for v in records.documents[m].values:
                if v.number is not None and not v.covers:
                    row = units.setdefault(ask_claims.unit_name(v.unit), {})
                    row[m] = row.get(m, Decimal(0)) + v.number
        for amounts in units.values():
            own_ = [amounts[m] for m in named if m in amounts]
            if len(named) == 1 and own_ and len(amounts) > 1:
                best = max(amounts.values()) if high else min(amounts.values())
                return "" if own_[0] == best else f"'{found[0]}': the list gives another"
        return ""
    fuels = list(dict.fromkeys(about.fuels))
    if len(fuels) == 1:  # the largest part of a scope: against every line looked up
        lines: dict[str, Decimal] = {}
        for f in sources.facts:
            if f.ref.startswith("line:") and f.unit == "t" and f.get("fuel") and "reported" not in f.get("side") and not f.get("gas") and not f.get("difference"):
                lines[f.ref] = max(lines.get(f.ref, Decimal(0)), f.raw if f.raw is not None else f.value)
        mine = [v for ref, v in lines.items() if _of_fuel(ask_claims.tags_of_ref(ref), fuels[0])]
        if mine and len(lines) > len(mine):
            best = max(lines.values()) if high else min(lines.values())
            return "" if best in mine else f"'{found[0]}': by the lines it is another"
    return ""


# --- figures: a long bill, and a scope ------------------------------------------------------------------------------------

LONG = 45  # days: a bill of more is not one month's


def long_bill(numbers: Sequence[Number], text: str, cited: Sequence[str], sources: Sources, before: str) -> str:
    """A bill that covers more than about a month, given as one month's use."""

    docs = [sources.records.documents[base(r)] for r in cited if base(r) in sources.records.documents]
    named = months_named(text)
    for n in numbers:
        values = [v for d in docs for v in d.values if v.number is not None and not v.covers and n.unit and _fits(n, Fact(v.number, ask_claims.unit_name(v.unit)))]
        if not values or any(v.days <= LONG for v in values):
            continue
        covers = {int(m[5:]) for m in values[0].months}
        if re.search(r"\b(?:a|per|each|every)\s+month\b|\bmonthly\b", text, _I):
            return "it covers more than one month"
        meant = named or (set() if re.search(r"\b(?:cover\w*|months|period|together)\b", text, _I) else months_named(before.split("\n")[0]))
        if meant & covers and not {min(covers), max(covers)} <= meant:
            return f"it covers {', '.join(_LONG[m - 1].capitalize() for m in sorted(covers))} together"
    return ""


def scope_differs(numbers: Sequence[Number], text: str, here: Held, about: About, before: str) -> str:
    """t CO2e said to be a scope's, from a record that is not of that scope; or a figure that only a request's text says."""

    scopes = {s for s in about.labels["scope"] if s != "both"}
    told = re.search(r"\b(?:requests?|asks?|asked|says?|said|told|wrote|writes|repl(?:y|ied|ies))\b", text, _I)
    bases = set(about.labels["basis"])
    year = re.search(r"\b(?:in|over|for)\s+the\s+(?:whole\s+|full\s+|entire\s+)?year\b(?!\s+\d)|\ball\s+year\b|\bannual\w*\b|\ba\s+year\b", text, _I)
    for n in numbers:
        if not n.unit:
            continue
        facts = [f for f in here.facts if _fits(n, f)]
        if year and not about.months and facts and all(0 < len(f.get("month")) < 12 for f in facts):
            return f"{n.written} is not of a whole year by its record"
        if facts and len(about.labels["site"]) == 1 and all(f.get("sum") and len(f.get("site")) > 1 for f in facts):
            return f"{n.written} is of more than one facility"
        if facts and all(f.ref.startswith("req:") for f in facts) and not told:
            return f"{n.written} is only in the text of a request"
        if n.unit != "t" or not scopes or not facts:
            continue
        right = [f for f in facts if f.get("scope") & scopes and not f.ref.startswith("req:")]
        if len(bases) == 1 and right and not any(f.get("basis") & bases for f in right):
            return f"{n.written} is not said to be {next(iter(bases))}-based by its record"
        if not about.fuels and len(set(about.fuels_before)) == 1 and right and all(f.get("fuel") and not _of_fuel(f.tags, about.fuels_before[0]) for f in right):
            return f"{n.written} is of another fuel by its record"
        if not right:
            return f"{n.written} is not a figure of Scope {' or '.join(sorted(scopes))} by its record"
        part = re.search(r"\b(?:stationary|mobile|fugitive|process|purchased|category|line)\b", f"{text} {before}", _I)
        if not part and not about.fuels and not about.fuels_before and not about.labels["refrigerant"] and all(
                f.get("fuel") or f.get("refrigerant") or (f.ref.startswith("line:") and f.get("category")) for f in right):
            return f"{n.written} is of one line, not of the whole scope"
    return ""


# --- causes, and what is finished -----------------------------------------------------------------------------------------

_CAUSE = re.compile(r"\b(?:because(?:\s+of)?|since(?!\s+(?:last|then|\d|" + _MONTH + r"))|due\s+to|owing\s+to|as\s+a\s+result\s+of|caused\s+by|explained\s+by|comes?\s+from|came\s+from"
                    r"|stems?\s+from|thanks\s+to|on\s+account\s+of|waits?\s+on|depends\s+on|(?:reason|cause)\s+(?:is|was|being)(?:\s+that)?)\b(?P<why>.*?)(?=[.;]|,\s+(?:and|so|but)\b|;|$)", _I | re.DOTALL)
_PLAIN = frozenset("""that this they them their there these those with from have been were will would which what when then than also only still just about into some such other
  both each company company's client's bill bills document documents file files record records value values figure figures total totals recalculated recalculation reported scope
  waiting waits wait waited review reviewed accepted accept pending missing month months period because reason calculation engagement counted included covered covers cover
  more very does doing done being over under before after according needs need yet it's not entered given recorded""".split())
_GAP = re.compile(r"\b(?:differ\w*|discrepanc\w*|varianc\w*|gap\s+(?:is|comes|between)|mismatch)\b", _I)


def _backed_words(words: Collection[str], text: str) -> int:
    return sum(re.search(rf"(?<![a-z]){re.escape(w[:max(4, len(w) - 3)])}", text) is not None for w in words)


def cause_differs(text: str, cited: Sequence[str], sources: Sources, here: Held) -> str:
    """A cause the records named do not give: of the words that say it, most are in none of them."""

    for m in _CAUSE.finditer(text):
        ahead = text[:m.start()]
        if _PERHAPS.search(ahead) or re.search(r"(?:\bnot|n['’]t|\bno)(?:\s+\w+)?\s*$", ahead, _I) or (
                re.match(r"reason|cause", m[0], _I) and _NOT.search(ahead)):
            continue
        names = {w for name in sources.records.sites for w in re.findall(r"[a-z]{4,}", name.casefold())}
        words = {w for w in re.findall(r"[a-z]{4,}", m["why"].casefold())} - _PLAIN - names - set(_LONG) \
            - set(re.findall(r"[a-z]{4,}", text[:m.start()].casefold()))
        said = here.text
        if any(r in sources.records.exclusions for r in cited):
            said = " ".join(sources.records.exclusions[r][1] for r in cited if r in sources.records.exclusions).casefold()
        if words and _backed_words(words, said) * 2 < len(words):
            return m[0].strip()
        if _GAP.search(text[:m.start()]) and not any("reason" in str(row) for r in cited for row in sources.rows.get(r, ())):
            return m[0].strip()  # why two figures differ: only a record that gives a reason can say
    return ""


_FINISHED = re.compile(r"\b(?:final|finali[sz]ed|complete|completed|settled|locked|sufficient|adequate|ready\s+(?:to|for)|good\s+to|can\s+be\s+(?:issued|signed)|(?:well|fully)\s+supported"
                       r"|no\s+further\s+work|supports?\s+an?\b[^.;]*\bopinion|has\s+everything)\b", _I)
_NOTHING_LEFT = re.compile(r"\b(?:nothing|no\s+\w+)\s+(?:\w+\s+){0,2}?(?:outstanding|missing|left|open|pending|remaining|remains|needs?)\b|\bno\s+(?:outstanding|open|pending|remaining)\b", _I)


_LEVELS = re.compile(r"\b(limited|reasonable)(?:[-\s]assurance)?\b", _I)
_APPROACHES = re.compile(r"\b(operational control|financial control|equity share)\b", _I)


def setup_differs(text: str, cited: Sequence[str], sources: Sources) -> str:
    """The assurance level and the consolidation approach, against Engagement setup's own fields."""

    rows = [row for row in sources.rows.get("eng:setup", ()) if isinstance(row.get("assurance"), dict)]
    if "eng:setup" not in cited or not rows:
        return ""
    held_ = {k: str(rows[-1]["assurance"].get(k) or "not set").casefold() for k in ("assuranceLevel", "boundaryApproach")}
    held_["boundaryApproach"] = f"{held_['boundaryApproach']} {sources.records.about.get('accepted approach') or ''}".casefold().replace("_", " ")
    for pattern, key in ((_LEVELS, "assuranceLevel"), (_APPROACHES, "boundaryApproach")):
        if key == "assuranceLevel" and not re.search(r"\bassurance\b", text, _I):
            continue
        said = [(m[1].casefold(), _said(text, m)) for m in pattern.finditer(text)]
        if any(yes and word not in held_[key] for word, yes in said):
            return f"Engagement setup has {held_[key].strip()}"
        if re.search(r"\bnot\s+(?:been\s+)?(?:set|chosen|given|recorded)\b", text, _I) and not said and key == "assuranceLevel" and "not set" not in held_[key]:
            return f"Engagement setup has {held_[key]}"
    return ""


def unfinished(text: str, cited: Sequence[str], sources: Sources, about: About) -> str:
    """"final", "sufficient" or "nothing outstanding" while the records show what is still open."""

    r = sources.records
    site, fuel = (next(iter(x), "") if len(set(x)) == 1 else "" for x in (about.sites, about.fuels))
    waiting = any(d.accepted is not True and d.fields and not d.aside for d in _documents(sources, site, fuel).values())
    absent = any(g.months for g in r.gaps if (not site or g.site.casefold() == site) and (not fuel or _of_fuel(g.tags, fuel)))
    flagged = any("inputs_incomplete': True" in str(row) for ref in cited for row in sources.rows.get(ref, ()))
    whole = any(ref.startswith(("calc:", "line:")) and not ref.startswith("calc:list") for ref in cited) or about.labels["scope"] \
        or re.search(r"\b(?:evidence|totals?|inventory|calculation|facilit(?:y|ies))\b", text, _I)
    if (m := _FINISHED.search(text)) and whole and _said(re.sub(r"(?i)\bcan\b(?!\s+be\s+final)", "may", text), m) and (waiting or absent or flagged) and not re.search(r"\b(?:apart\s+from|except)\b", text, _I):
        return m[0]
    asked = any(a.open for a in r.requests.values()) and not site and not fuel
    if (m := _NOTHING_LEFT.search(text)) and not text.rstrip().endswith("?") and not _PERHAPS.search(text[:m.start()]) and not _kinds(m[0]) \
            and (waiting or asked or flagged):
        return m[0]
    return ""


# --- a draft to the client ------------------------------------------------------------------------------------------------

_BILL = r"(?:bills?|invoices?|statements?)"
_ASKS_FOR = re.compile(rf"\b(?:send|provide|share|upload|supply|forward|need|attach|give|submit|missing)\b[^.;?]*?\b{_BILL}\b|\b{_BILL}\b[^.;?]*\b(?:needed|missing|required)\b", _I)
_AGAIN = re.compile(r"\b(?:again|clear(?:er)?|legible|copy|copies|corrected|correct|revised|replacement|complete|missing\s+pages?|confirm|explain|why|original|scan|resend)\b", _I)
_PLACE = re.compile(r"(?i:\b(?:for|at|from))\s+(?i:the\s+|your\s+)?((?:[A-Z][a-z][\w'’&-]*)(?:\s+[A-Z][\w'’&-]*)*)(?=\s*(?:[,.;:?)]|$|[a-z(]))")


def draft_problems(text: str, sources: Sources, vocabulary: str) -> list[Problem]:
    """What a draft to the client may not ask for: a bill that is here, a place that is no facility, another period."""

    out: list[Problem] = []
    r = sources.records
    names = [(at, docs) for _, docs, at in _known_names(text, sources)]
    plain = ask_claims.FILE_NAME.sub(lambda m: " " * len(m[0]), _blank(text, [at for at, _ in names]))
    if r.months:
        years = {int(m[:4]) for m in r.months}
        outside = [f"{y}-{m:02d}" for y, m, _, _ in dates_in(plain) if y and f"{y}-{m:02d}" not in r.months]
        outside += [y for y in re.findall(r"(?<![\w.,])((?:19|20)\d\d)(?![\w,]|\.\d)", plain) if int(y) not in years]
        if outside:
            out.append(Problem("outside_the_period", f"{outside[0]} is outside the reporting period."))
    for m in _ASKS_FOR.finditer(plain):
        about = About(m[0] + plain[m.end():].partition(".")[0], sources, text)
        site, fuel = about.one("site"), about.one("fuel")
        if about.months and fuel and not _AGAIN.search(plain):
            here = [d for d in _documents(sources, site, fuel, about.months).values() if not d.withdrawn and not d.read]
            if here and (site or len(r.sites) < 2):
                out.append(Problem("bill_is_here", f"{here[0].name} is already on the engagement."))
        break
    people = " ".join(str(c) for c in r.about.get("client contacts") or ())
    own = f"{' '.join(r.sites)} {r.about.get('client') or ''} {people} {vocabulary}".casefold()
    for m in _PLACE.finditer(plain):
        words = [w for w in re.findall(r"[A-Z][\w'’-]+", m[1]) if w[:3].lower() not in _ORDER]
        if words and not all(re.search(rf"(?<!\w){re.escape(w.casefold())}(?!\w)", own) for w in words):
            out.append(Problem("not_a_facility", f"{m[1]} is not a facility of this engagement."))
            break
    if state := states_differ(_blank(text, []), [], sources, named_records(text, sources, ()), None):
        out.append(Problem("state_differs", f"The record is not so: '{state}'."))
    return out


# --- the check --------------------------------------------------------------------------------------------------

def check(text: str, cited: Sequence[str], sources: Sources, *, drafted: bool = False, question: str = "",
          vocabulary: str = "", before: str = "") -> tuple[list[Problem], list[str]]:
    """(what is wrong with this statement, the sources the server adds to it because a figure in it is theirs). A draft's
    text cites nothing: its figures, files and dates may be of any record. ``before`` is what the answer said before this statement."""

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
    context = f"{question}\n{before}"
    about = About(words, sources, context)
    labels = about.labels

    def _told(f: Fact) -> bool:  # the statement itself says what the figure is of, so the record it is from is plain
        kinds = [kind for kind in labels if labels[kind] and _values(f, kind)]
        return bool(kinds) and all(_agrees(f, kind, labels[kind], words) for kind in kinds)

    figures: list[tuple[Number, list[Fact]]] = []
    for n in numbers_in(bare):
        if n.counts and not n.unit and not drafted:
            noun = _COUNTED.match(bare, n.at + len(n.written))
            may = counts(n, noun[0].split()[-1], words, cited, sources, about, context, here) if noun else None
            if may is None and n.value == 1:
                continue  # "one reply": what it is of is for the second reading
            if may is not None:
                if n.value not in may and not (_AT_LEAST.search(bare[:n.at]) and may and max(may) >= n.value):
                    problems.append(Problem("count_not_in_source", f"{n.written} {noun[0].strip() if noun else ''} is not what the records named here "
                                            "count. Take a count from the list that gives it (list_records), narrowed to what you say of it, and name that list."))
                continue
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
    if drafted:
        return [*problems, *draft_problems(text, sources, vocabulary)], added
    everything = [base(r) if r.startswith("doc:") else r for r in here.refs]
    named = named_records(_BULLET.sub(lambda m: " " * len(m[0]), text), sources, cited)
    refs = [*cited, *added]
    whole = held(refs, sources, text) if added else here
    numbers = numbers_in(bare)

    def add(rule: str, found: str, why: str) -> None:
        if found:
            problems.append(Problem(rule, why.format(found.strip())))

    add("state_differs", states_differ(words, everything, sources, named, about), "The records named here are not so: '{}'.")
    add("act_not_in_source", unheld_act(words, cited, sources, here), "{}.")
    add("not_sent", "sent" if said_sent(words, cited, sources, named) else "", "Nothing was {} by this answer. A draft is only a suggestion that the auditor edits and sends.")
    add("months_differ", months_differ(words, cited, sources, about), "The missing-months check says otherwise: {}.")
    amount, listed = amount_differs(words, cited, sources, about, context)
    added += [listed] if listed else []
    add("amount_not_listed", amount, "'{}' needs a complete list that says so: use list_records and name it.")
    add("order_differs", order_differs(words, refs, sources, about, whole), "{}.")
    add("long_bill", long_bill(numbers, words, refs, sources, context), "That bill is not one month's use: {}. Say what it covers.")
    add("not_of_that_scope", scope_differs(numbers, words, whole, about, context), "{}.")
    add("cause_not_in_source", cause_differs(words, cited, sources, here), "No record named here gives this cause: '{}'. Leave it out, or say that no reason is recorded.")
    add("setup_differs", setup_differs(words, cited, sources), "{}.")
    add("not_finished", unfinished(words, cited, sources, about), "The records still show open work, so '{}' is not so.")
    return problems, added
