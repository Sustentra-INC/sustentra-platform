"""The sentences of an Ask Sustentra answer. No I/O.

The model names records and which fact of them it wants (``write``); every word of the answer is written here, from the
records as the server holds them (``ask_records.Records``) and from what this question's lookups returned
(``Evidence.rows``, ``figures``, ``worked``). A pick that is unknown, empty or does not fit its record is no sentence but the
reason why (``Unfit``). Each sentence form is new wording on a screen: change one only with the owner's agreement.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from backend.app.services import ask_claims, ask_fuels, ask_records
from backend.app.services.ask_records import Asked, DocState, Gap, Listed, Records, Value
from backend.app.services.ask_words import amount, counted, in_unit, joined, listed, named, percent, period, plain, quoted, stretch

if TYPE_CHECKING:
    from backend.app.services.ask_sustentra import Evidence, Worked

MAX_MEMBERS = 15  # a longer list gives its count
MAX_NAMED = 5  # documents named inside a sentence; more are counted
MAX_ROOM = 600  # characters a line of "Still open" may take; a longer one gives counts

SETTINGS = {"client": "Client", "contacts": "Client contacts", "period": "Reporting period", "facilities": "Facilities",
            "addresses": "Facility addresses", "assurance_level": "Assurance level", "assurance_standard": "Assurance standard",
            "regulation": "Regulation", "materiality": "Materiality threshold", "approach": "Accepted consolidation approach",
            "gwp": "Accepted GWP set"}
NOT_READ = ("Cost",)  # asked for, and never a field that is read
_REVIEW = {"accepted": "accepted", "edited": "corrected and accepted", "rejected": "rejected",
           "needs_more_evidence": "more evidence asked for"}
# a list's state, said of one, of several, and denied of one
_STATES: dict[str, dict[str, tuple[str, str, str]]] = {
    "documents": {
        "accepted": ("is accepted", "are accepted", "is not fully accepted"),
        "not_accepted": ("is waiting for review", "are waiting for review", "is not waiting for review"),
        "in_totals": ("counts toward the totals", "count toward the totals", "does not count toward the totals"),
        "not_in_totals": ("does not count toward the totals", "do not count toward the totals", "counts toward the totals"),
        "set_aside": ("is set aside", "are set aside", "is not set aside"),
        "rejected": ("has rejected values", "have rejected values", "has no rejected values"),
        "not_read": ("is not read in full", "are not read in full", "is read in full"),
        "possible_duplicate": ("is flagged as a possible duplicate or overlap", "are flagged as a possible duplicate or overlap",
                               "is not flagged as a possible duplicate or overlap"),
        "out_of_period": ("has dates outside the reporting period", "have dates outside the reporting period",
                          "has no dates outside the reporting period"),
        "from_the_client": ("is marked as uploaded by the client", "are marked as uploaded by the client",
                            "is not marked as uploaded by the client")},
    "requests": {
        "open": ("is open", "are open", "is not open"),
        "draft": ("is a draft, not sent yet", "are drafts, not sent yet", "is not a draft"),
        "awaiting_client": ("is waiting on the client", "are waiting on the client", "is not waiting on the client"),
        "awaiting_review": ("has a response to review", "have a response to review", "has no response to review"),
        "closed": ("is closed", "are closed", "is not closed"),
        "withdrawn": ("is withdrawn", "are withdrawn", "is not withdrawn"),
        "replied": ("has a reply from the client", "have a reply from the client", "has no reply from the client"),
        "not_replied": ("was sent and has no reply from the client", "were sent and have no reply from the client", "")},
    "exclusions": {
        "accepted": ("is accepted", "are accepted", "is not accepted yet"),
        "not_accepted": ("is waiting for Accept", "are waiting for Accept", "is accepted")}}
_QUIET = ("not_read", "possible_duplicate", "set_aside", "rejected")  # a question about one of these: the others are not its matter
_NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_EARLIER = {"partly_read": "Only partly read", "stopped": "The latest read stopped", "again": "The latest read has not finished"}
_ALL = {"not_in_totals": "count toward the totals", "not_read": "are read in full"}  # none of a "no": said as all of its opposite


@dataclass(frozen=True)
class Note:
    """One line under a fact: what it leaves out or rests on. Documents are named when they are few, and counted by their
    reasons otherwise."""

    head: str  # the whole line when there are no items
    items: tuple[tuple[str, str, str], ...] = ()  # a document's name, what is said of it, and why it is here
    of: str = "document"

    def __str__(self) -> str:
        if not self.items:
            return self.head
        if len(self.items) > MAX_NAMED:
            whys: dict[str, int] = {}
            for *_, why in self.items:
                whys[why] = whys.get(why, 0) + 1
            by = ", ".join(f"{n} {why}" for why, n in whys.items() if why)
            return f"{self.head}: {counted(len(self.items), self.of, self.of[:-1] + 'ies' if self.of[-1] == 'y' else '')}{f' ({by})' if by else ''}."
        each = [(quoted(name, 120), "; ".join(x for x in (said, why) if x)) for name, said, why in self.items]
        return f"{self.head}: {joined(f'{name} ({about})' if about else name for name, about in each)}."


@dataclass
class Said:
    """One fact as it is shown, its sources and what its figures still lack."""

    text: str  # the answer itself: a line, or a heading and "- " lines, each with its source written in
    refs: list[str]
    missing: tuple[str, ...] = ()
    also: list[str] = field(default_factory=list)  # the sources written into its list lines
    notes: list[Note] = field(default_factory=list)  # a line each, under it
    apart: tuple[tuple[str, str], ...] = ()  # documents (name, why) that may belong in it and are not counted
    first: bool = False  # ``text`` opens with them: they are not said again at the end
    inside: frozenset[str] = frozenset()  # the names of the documents that are counted in it
    listed: frozenset[str] = frozenset()  # what its list lines name
    covers: tuple[dict[str, Any], ...] = ()  # what each list behind it was narrowed to
    known: dict[str, list[str]] = field(default_factory=dict)  # what stands against the documents behind it, for the second reading


class Unfit(Exception):
    """Why a pick gives no sentence, for the model."""


def base(ref: str) -> str:
    return ref.split("#", 1)[0]


def write(show: str, refs: Sequence[str], name: str, evidence: Evidence, records: Records) -> list[Said]:
    """The sentences of one pick; raises ``Unfit``."""

    show, refs, name = show.strip().lower() or "record", list(dict.fromkeys(r.strip("[] ") for r in refs)), name.strip()
    refs = [r if r in evidence.refs else base(r) for r in refs]  # a page no lookup gave: its document
    if missing := [r for r in refs if r not in evidence.refs]:
        raise Unfit("No lookup of this question returned these ids: " + ", ".join(missing[:5]))
    if not refs:
        raise Unfit("Name at least one record in refs.")
    if show == "compare":
        said = _compare(refs, name, evidence, records)
        said.known = _known([base(r) for r in refs if base(r) in records.documents], records)
        return [said]
    out: list[Said] = []
    for ref in refs:
        kind = _kind(ref, evidence, records)
        how = _WRITERS[kind].get(show)
        if how is None:
            raise Unfit(f"show \"{show}\" does not fit {ref}. Use one of: {', '.join(_WRITERS[kind])}"
                        + (", compare." if kind in ("document", "total") else "."))
        said = how(ref, name, evidence, records)
        behind, site = [base(ref)], ""
        if of := evidence.lists.get(ref):
            said.covers = ({**of.covers, **({"facility": quoted(of.of["facility"], 120)} if of.of.get("facility") else {})},)
            behind, site = [*of.members, *dict(of.others)], str(of.of.get("facility") or "")
        elif how is _open:
            behind = [r for r, d in records.documents.items() if not d.aside]
        said.known = _known([r for r in behind if r in records.documents], records, site)
        if said.text not in {s.text for s in out}:
            out.append(said)
    return out


def _kind(ref: str, evidence: Evidence, records: Records) -> str:
    if base(ref) in records.documents:
        return "document"
    if ref in evidence.lists:
        return "list"
    if ref in records.requests:
        return "request"
    if ":attention:" in ref:
        return "attention"
    if ref in evidence.worked:
        return "worked"
    if ref == "calc:summary":
        return "summary"
    if ref == "eng:setup":
        return "setup"
    if ref.startswith(("calc:input:", "calc:check:", "calc:review:", "calc:excluded:")):
        return "item"
    if ref in records.exclusions:
        return "exclusion"
    if ref.startswith("meth:"):
        return "suggestion"
    if ref.startswith(("calc:", "line:")):
        return "total"
    raise Unfit(f"There is nothing to show of {ref}.")


# --- documents --------------------------------------------------------------------------------------------------

def _file(doc: DocState) -> str:
    return quoted(doc.name, 120)


def _when(v: Value) -> str:
    when = period(v.start, v.end)
    return f"{when}{' together' if len(v.months) > 1 and when[:1].isalpha() else ''}" if when else "no dates given"


def _of(v: Value) -> str:
    """"310 MMBtu of natural gas for “Kent”, January 2025"; what is not known of it is said."""

    what = f" of {ask_fuels.in_words(plain(v.what))}" if v.what else ", fuel not known"
    where = f" for {quoted(v.site, 120)}" if v.site else ", not tied to one facility" if v.wide else ", facility not known"
    return f"{v.shown}{what}{f' {v.flow}' if v.flow else ''}{where}, {_when(v)}"


def _words(text: Any) -> str:
    """A whole message of the product's or of a record, quoted, with its own full stop or ours."""

    shown = quoted(text)
    return shown if shown[-2:-1] in ".?!…" else f"{shown}."


def _document(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    doc = records.documents[base(ref)]
    file, held = _file(doc), [v for v in doc.values if v.number is not None]
    gone = [v for v in doc.dropped if v.number is not None]
    notes = [Note(line) for line in _against(doc, records)]
    if doc.summary:
        stated = [f"{v.shown} for {ask_records.stated_of(v.covers)}" for v in held if v.covers]
        text = (f"{file} is a document the company prepared. "
                + (f"It states {joined(stated)}. " if stated else "No total was read from it. ")
                + f"Its figures are for comparison only and do not count toward the totals. {_standing_of(doc)}").strip()
    elif not held and gone:
        what = joined(_of(v) for v in gone) if len(gone) <= MAX_NAMED else counted(len(gone), "quantity", "quantities")
        text = f"{file} shows {what}. {'This quantity was' if len(gone) == 1 else 'These quantities were'} rejected, so the document does not count toward the totals."
    elif not held:
        text = f"No quantity was read from {file}. {_standing_of(doc)}".strip()
    elif len(held) == 1:
        text = f"{file} shows {_of(held[0])}. {_standing_of(doc)}"
    elif len(held) <= MAX_MEMBERS:
        text, notes = listed(f"{file} shows {len(held)} quantities:", [_of(v) for v in held]), [Note(_standing_of(doc)), *notes]
    else:
        text = f"{file} holds {len(held)} quantities, too many to list here. {_standing_of(doc)}"
    return Said(text, [ref], notes=notes)


def _standing_of(doc: DocState) -> str:
    """A document's review and its place in the totals, in one sentence; never "accepted" without what was rejected."""

    placed = [v.counted for v in doc.values if v.number is not None]
    gone = ""
    if doc.rejected and not doc.refused:
        which = f" ({joined(_of(v) for v in doc.dropped)})" if 0 < len(doc.dropped) <= MAX_NAMED else ""
        gone = f"{counted(doc.rejected, 'rejected value')}{which}"
    if not doc.fields or doc.refused:
        return f"It has {gone}." if gone else ""
    review = {True: "It is accepted", False: "It is not accepted yet", None: "It is partly accepted"}[doc.accepted]
    review += f", except {gone}" if gone and doc.accepted else f", with {gone}" if gone else ""
    if doc.summary or not placed:
        return f"{review}."
    if all(placed):
        return f"{review}, and it counts toward the totals."
    if any(placed):
        return f"{review}, and only some of its quantities count toward the totals."
    why = ", as it is set aside" if doc.aside else f": {joined(whys)}" if (whys := list(dict.fromkeys(v.left for v in doc.values if v.left))) and doc.accepted else ""
    return f"{review}, {'but' if doc.accepted else 'and'} it does not count toward the totals{why}."


def _filed(doc: DocState) -> list[tuple[str, str]]:
    """(where a reviewer filed it, the facility the bill itself names), for each that differ."""

    return list(dict.fromkeys((v.site, v.named) for v in (*doc.values, *doc.dropped) if v.named))


def _against(doc: DocState, records: Records) -> list[str]:
    """Anything else that stands against a document, a sentence each."""

    placed = [v for v in doc.values if v.number is not None]
    out = ["It is set aside."] if doc.aside and not (placed and doc.fields and not any(v.counted for v in placed)) else []
    out += [f"A reviewer filed it at {quoted(site, 120)}. The bill names {quoted(called, 120)}." for site, called in _filed(doc)]
    if doc.flagged:
        out.append("A quality check flags it as a possible duplicate or overlap.")
    if records.months and (outside := doc.months - records.months):
        out.append(f"It has dates outside the reporting period: {stretch(outside)}.")
    if doc.read:
        out.append({"halted": "It can't be read.", "partly_read": "It was only partly read.", "not_read": "It has not been read yet.",
                    "split": "It was split into separate documents.", "stopped": "The latest read stopped. The values shown are from an earlier read.",
                    "again": "The latest read has not finished. The values shown are from an earlier read."}[doc.read])
    return out


def _known(refs: Sequence[str], records: Records, site: str = "") -> dict[str, list[str]]:
    """What stands against the documents behind a fact, and against its figures, named as the text names them. ``site``: the
    facility the fact is of, which a bill filed elsewhere may name."""

    docs = [records.documents[r] for r in dict.fromkeys(refs)]
    filed = [*docs, *(d for d in records.documents.values() if d not in docs and site and any(called == site for _, called in _filed(d)))]
    here = {(v.site, v.what, m) for d in docs if not d.aside and not d.summary for v in d.values if len(v.months) == 1 for m in v.months}
    many: dict[tuple[str, str, str], int] = {}
    for doc in records.documents.values():  # the other bill of a month may be in no list of this question
        for v in () if doc.aside or doc.summary else doc.values:
            if v.number is not None and len(v.months) == 1 and (key := (v.site, v.what, next(iter(v.months)))) in here:
                many[key] = many.get(key, 0) + 1
    out = {"only_partly_read": [_file(d) for d in docs if d.read in _EARLIER],
           "rejected_values": [f"{_file(d)}: {_rejected(d) or 'all'}" for d in docs if d.rejected],
           "filed_elsewhere_than_named": [f"{_file(d)}: filed at {quoted(at, 120)}, the bill names {quoted(called, 120)}" for d in filed for at, called in _filed(d)],
           "several_figures_in_a_month": [f"{n} figures of {plain(what) or 'fuel not known'}, {quoted(at, 120) if at else 'facility not known'}, {stretch([month])}"
                                          for (at, what, month), n in many.items() if n > 1]}
    return {k: v[:20] for k, v in out.items() if v}


def _field(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    file, wanted = _file(records.documents[base(ref)]), name.casefold()
    rows = [(at, row) for at in evidence.refs if base(at) == base(ref) for row in evidence.rows.get(at, []) if "review_state" in row]
    if not rows:
        raise Unfit(f"Read the values of {base(ref)} with get_document_values first.")
    found = [(at, row) for at, row in dict.fromkeys((at, _frozen(row)) for at, row in rows if str(row["field"]).casefold() == wanted)]
    if not found:
        known = {str(row["field"]) for _, row in rows}
        absent = next((k for k in NOT_READ if k.casefold() == wanted), "")
        if absent and not any(re.search(r"cost|amount|charge|price|total", k, re.IGNORECASE) for k in known):
            return Said(f"No {absent.lower()} was read from {file}.", [ref])
        raise Unfit(f"field must be one of: {', '.join(sorted(known))}.")
    lines = [_value(dict(row)) for _, row in found[:MAX_MEMBERS]]
    label = plain(str(dict(found[0][1])["field"]))
    sources = list(dict.fromkeys(at for at, _ in found[:MAX_MEMBERS]))
    placed = [Note(line) for line in _against(records.documents[base(ref)], records) if wanted in ("facility name", "service address") and line.startswith("A reviewer")]
    if len(found) == 1:
        return Said(f"{label} in {file}: {lines[0]}.", sources, notes=placed)
    more = f" The first {MAX_MEMBERS} are listed." if len(found) > MAX_MEMBERS else ""
    return Said(listed(f"{label} in {file}, {len(found)} values.{more}", lines), sources, notes=placed)


def _frozen(row: dict[str, Any]) -> tuple[tuple[str, Any], ...]:
    return tuple((k, row[k]) for k in ("field", "value", "unit", "review_state", "record", "as_read", "ai_check", "ai_read", "ai_read_unit")
                 if isinstance(row.get(k), (str, int, float)))


def _read(value: Any, unit: Any) -> str:
    if unit and isinstance(value, (int, float)):
        return amount(value, plain(unit))
    words = plain(str(value).replace("_", " "))
    bare = not any(c.isalpha() for c in words) or ask_fuels.known(words) or words == "empty"
    return f"{words if bare else quoted(words)}{f' {plain(unit)}' if unit else ''}"


def _value(row: dict[str, Any]) -> str:
    out = f"{_read(row.get('value', 'empty'), row.get('unit'))} ({_REVIEW.get(str(row['review_state']), 'not accepted yet')}"
    out += f"; read as {_read(row['as_read'], '')}" if row.get("as_read") else ""
    if row.get("ai_check") == "disagree" and "ai_read" in row:
        out += f"; a second reading by Sustentra's AI read {_read(row['ai_read'], row.get('ai_read_unit'))}"
    elif row.get("ai_check") == "agree":
        out += "; a second reading by Sustentra's AI read the same"
    return out + ")"


def _accepted_by(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    doc = records.documents[base(ref)]
    file = _file(doc)
    if not doc.fields or not any(doc.fields):
        return Said(f"{file} is not accepted yet." if doc.fields else f"The values read from {file} were rejected." if doc.rejected else f"No values were read from {file}, so there is nothing to accept.", [ref])
    part = "" if doc.accepted else "Some of its values are not accepted yet."
    part += f" {counted(doc.rejected, 'of its values was', 'of its values were')} rejected." if doc.rejected else ""
    who = (f"The accepted values of {file} were accepted or corrected by {named(doc.reviewers)}." if doc.reviewers else
           f"{file} has accepted values, and its record does not name who accepted them.")
    return Said(f"{who} {part.strip()}".strip(), [ref])


def _uploaded_by(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    doc = records.documents[base(ref)]
    return Said(f"{_file(doc)} is {'' if doc.by_client else 'not '}marked as uploaded by the client.", [ref])


# --- lists --------------------------------------------------------------------------------------------------------

def _noun(of: Listed, n: int) -> str:
    """What the list is of, narrowed as it was: "natural gas documents for “Kent”, January 2025"."""

    what = {"documents": "document", "requests": "request", "exclusions": "exclusion"}[of.what]
    fuel, site, when = of.of.get("fuel"), of.of.get("facility"), of.of.get("months")
    return (f"{f'{fuel} ' if fuel else ''}{what}{'' if n == 1 else 's'}{f' for {quoted(site, 120)}' if site else ''}"
            + (f", {stretch(when)}" if when else ""))


def _count_text(of: Listed, beside: str = "") -> str:
    """``beside``: what an "accepted" may not be said without."""

    n, every, state = of.count, of.out_of, of.of.get("status")
    if of.what == "facilities":
        return f"The engagement has {counted(every, 'facility', 'facilities')}"
    if not every or not state:
        return f"There {'is' if n == 1 else 'are'} {n or 'no'} {_noun(of, n)}"
    if state == "not_replied" and not n:
        return "No request that was sent is still without a reply from the client"
    one, several, denied = _STATES[of.what][state]
    comma = "," if of.of.get("months") else ""
    which = "Both" if every == 2 else f"All {every}"
    return (f"The one {_noun(of, 1)}{comma} {one if n else denied}" if every == 1 else f"{which} {_noun(of, n)}{comma} {several}" if n == every else
            f"{which} {_noun(of, every)}{comma} {_ALL[state]}" if not n and state in _ALL else
            f"{n or 'None'} of the {every} {_noun(of, every)}{comma} {several if n > 1 else one}") + beside


def _rejected(doc: DocState) -> str:
    """The rejected values of a document that has others too."""

    if doc.refused or not doc.rejected:
        return ""
    return joined(f"{v.shown}, {_when(v)}" for v in doc.dropped) if 0 < len(doc.dropped) <= 2 else counted(doc.rejected, "value")


def _standing(refs: Iterable[str], of: Listed, records: Records, named_: bool = False, by_site: bool = False,
              told: Collection[str] = ()) -> list[Note]:
    """What stands against the documents a fact is of, a line for each kind. ``named_``: each is on a line of its own, which
    says it already. ``by_site``: the fact says which facility each is of. ``told``: those whose rejected values it names."""

    held = {r: records.documents[r] for r in refs if r in records.documents}
    docs, state = list(held.values()), str(of.of.get("status") or "")
    site, fuel, months = str(of.of.get("facility") or ""), str(of.of.get("fuel") or ""), frozenset(of.of.get("months") or ())
    lines: list[tuple[str, list[tuple[str, str, str]]]] = []
    if state not in _QUIET:
        lines += [("Set aside", [(d.name, "", "") for d in docs if d.aside]), ("Rejected", [(d.name, "", "") for d in docs if d.refused])]
        if not named_:
            lines.append(("With rejected values", [(d.name, _rejected(d), "") for r, d in held.items() if r not in told and _rejected(d)]))
        if not named_:
            lines += [(word, [(d.name, "", "") for d in docs if d.read == read]) for read, word in _EARLIER.items()]
    if not named_ and (site or by_site):
        lines.append(("Filed by a reviewer, though the bill names another facility", [(d.name, quoted(called, 120), "") for d in docs for _, called in _filed(d)]))
    if site:
        lines.append((f"The bill names {quoted(site, 120)}, but a reviewer filed it elsewhere", [
            (d.name, quoted(v.site, 120), "") for d in records.documents.values() for v in (*d.values, *d.dropped)
            if v.named.casefold() == site.casefold() and ask_records.fits(replace(v, site=site), d, site, fuel, months)]))
    return [Note(head, tuple(dict.fromkeys(items))) for head, items in lines if items]


def _but_rejected(of: Listed, records: Records) -> str:
    held = [(r, d) for r in of.members if (d := records.documents.get(r)) and _rejected(d)] if of.of.get("status") == "accepted" else []
    return f", except rejected values in {_names([r for r, _ in held], records)}" if held else ""


def _names(refs: Iterable[str], records: Records) -> str:
    held = [records.documents[r].name for r in dict.fromkeys(refs)]
    return named(held) if len(held) <= MAX_NAMED else counted(len(held), "document")


def _aside_from(of: Listed, records: Records) -> list[Note]:
    """Of requests: those a state says nothing of."""

    state = of.of.get("status")
    rest = [("withdrawn", "withdrawn"), *([("draft", "not sent yet")] if state == "not_replied" else [])] if state in ("closed", "not_replied") else []
    found = [f"{n} {word}" for key, word in rest if (n := sum(key in r.states for r in records.requests.values()))]
    return [Note(f"Apart from these: {joined(found)}.")] if of.what == "requests" and found else []


def _of_list(of: Listed, records: Records, text: str, refs: list[str], notes: Sequence[Note], **more: Any) -> Said:
    """A fact of a list, with the documents that are in it and those that may be."""

    return Said(text, refs, notes=list(notes), apart=tuple((records.documents[r].name, why) for r, why in of.unknown),
                inside=frozenset(records.documents[r].name for r in of.members if r in records.documents), **more)


_UNREAD = {"can't be read": "that can't be read", "not read yet": "not read yet"}


def could_change(apart: Sequence[tuple[str, str]]) -> str:
    """The documents that may belong in what was counted: named when it is their facility, fuel or month that is not known,
    counted when nothing was read from them."""

    held = dict(apart)
    files = False
    known = [f"{quoted(name, 120)} ({why})" for name, why in held.items() if why not in _UNREAD]
    parts = list(known) if len(known) <= MAX_NAMED else [f"{len(known)} documents whose facility, fuel or month is not certain"]
    for why, words in _UNREAD.items():
        if n := sum(w == why for w in held.values()):
            parts.append(f"{counted(n, 'file') if not files else n} {words}")
            files = True
    return f"Could change this answer: {joined(parts)}." if parts else ""


def _count(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what == "missing_months":
        return _gaps(ref, name, evidence, records)
    told = of.members if of.of.get("status") == "accepted" else ()
    notes = [*_standing((*of.members, *dict(of.others)), of, records, told=told), *_aside_from(of, records)]
    return _of_list(of, records, f"{_count_text(of, _but_rejected(of, records))}.", [ref], notes)


def _list(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what == "missing_months":
        return _gaps(ref, name, evidence, records)
    if of.what == "facilities":
        site = of.of.get("facility")
        return Said(f"{quoted(site, 120)} is one of the engagement's {counted(of.out_of, 'facility', 'facilities')}." if site else
                    f"{_count_text(of)}{f': {named(records.sites)}' if records.sites else ''}.", [ref])
    if not of.count or of.count > MAX_MEMBERS:
        said = _count(ref, name, evidence, records)
        said.text += " That is too many to list here." if of.count else ""
        return said
    members = _in_order(of)
    return _of_list(of, records, listed(f"{_count_text(of)}:", [f"{_member(m, of, records)} [{m}]" for m in members]), [ref],
                    [*_standing(dict(of.others), of, records, True), *_aside_from(of, records)], also=members, listed=frozenset(records.documents[m].name if m in records.documents else records.requests[m].title if m in records.requests else m for m in members))


def _in_order(of: Listed) -> list[str]:
    first: dict[str, tuple[str, str, str]] = {}
    for ref, v in of.values:
        first.setdefault(ref, (v.site, v.what, v.start))
    return sorted(of.members, key=lambda m: first.get(m, ("~", "", "")))


def _marks(doc: DocState) -> list[str]:
    """What stands against a document, in a word or two each."""

    out = ["a document the company prepared"] if doc.summary else []
    if doc.refused:
        out.append("rejected")
    elif doc.fields and not doc.accepted:
        out.append("not accepted yet" if doc.accepted is False else "partly accepted")
    out += ["set aside"] if doc.aside else []
    out += [f"the bill names {quoted(called, 120)}" for _, called in _filed(doc)]
    out += ["flagged as a possible duplicate or overlap"] if doc.flagged else []
    return out + {"halted": ["can't be read"], "not_read": ["not read yet"], "partly_read": ["only partly read"], "split": ["split into separate documents"],
                  "stopped": ["the latest read stopped"], "again": ["the latest read has not finished"]}.get(doc.read, [])


def _member(ref: str, of: Listed, records: Records) -> str:
    if doc := records.documents.get(ref):
        held = [v for r, v in of.values if r == ref]
        shows = ("" if doc.summary or not held else "; ".join(_of(v) + (" (rejected)" if v.rejected and not doc.refused else "") for v in held)
                 if len(held) <= 3 else f"{len(held)} quantities")
        marks = _marks(doc)
        if doc.rejected and not doc.refused and not any(v.rejected for v in held):
            marks.append(f"{counted(doc.rejected, 'value')} rejected")
        return f"{_file(doc)}{f': {shows}' if shows else ''}{f' ({joined(marks)})' if marks else ''}"
    if asked := records.requests.get(ref):
        return f"{_request_name(asked)}: {_status(asked)}"
    state_, text = records.exclusions[ref]
    return f"{quoted(text)} ({'accepted' if state_ == 'accepted' else 'waiting for Accept'})"


# --- months without a bill ------------------------------------------------------------------------------------------

UNPLACED = "Facility not known"  # a quality check's own name for the bills of no facility


def _gap(gap: Gap, records: Records, short: bool = False) -> tuple[str, tuple[tuple[str, str], ...]]:
    """The months without a bill of one facility and fuel, and any bill that is here for one of them but in no figure; and
    the documents that may be it."""

    as_worded = f"Quality check: {_words(gap.message)}"
    fuels = sorted(v for k, v in gap.tags if k == "fuel") or sorted(v for k, v in gap.tags if k == "category")
    if not gap.whole or len(fuels) != 1 or gap.site not in (*records.sites, UNPLACED):  # of one account or meter: as the check words it
        return as_worded, ()
    site = "" if gap.site == UNPLACED else gap.site
    shown: set[str] = set()
    kept: list[str] = []
    for doc in records.documents.values():
        for v in () if doc.summary else ask_records.held_by(doc):
            if site and v.named.casefold() == site.casefold() and v.months & gap.months and ask_records.fits(replace(v, site=site), doc, site, fuels[0], frozenset()):
                kept.append(f"{_file(doc)} ({stretch(v.months & gap.months)}, filed at {quoted(v.site, 120)})")
            if (site and not ask_records.fits(v, doc, site, fuels[0], frozenset())) or (
                    not site and (v.site or v.wide or not ask_records.fits(v, doc, "", fuels[0], frozenset()))):
                continue
            if v.rejected or doc.aside:
                if here := v.months & gap.months:
                    kept.append(f"{_file(doc)} ({stretch(here)}, {'rejected' if v.rejected else 'set aside'})")
            else:
                shown |= v.months
    have = records.months - gap.months
    if gap.months & shown or not have <= shown:  # a document the check does not count, or counts otherwise
        return as_worded, ()
    every = len(records.months)
    total = f"{f'all {every}' if len(gap.months) == every else f'{len(gap.months)} of the {every}'} months of the reporting period"
    text = (f"{fuels[0][0].upper()}{fuels[0][1:]} at {quoted(site, 120)}: {total}." if short else f"No {fuels[0]} bill covers {stretch(gap.months, 'or')} at {quoted(site, 120)}: {total}." if site else
            f"Of the {fuels[0]} bills whose facility is not known, none covers {stretch(gap.months, 'or')}: {total}.")
    text += f" Here but not counted: {joined(kept) if len(kept) <= MAX_NAMED else f'{len(kept)} bills that are rejected, set aside or filed elsewhere'}." if kept else ""
    apart = tuple((doc.name, why) for doc in records.documents.values() if (why := ask_records.unsure(doc, site, fuels[0], gap.months))) if site else ()
    return text, apart


def _looked_for(of: Listed) -> str:
    """How a list of missing months was narrowed, every filter named."""

    fuel, site, when = of.of.get("fuel"), of.of.get("facility"), of.of.get("months")
    months = f", only where {'' if len(when) == 1 else 'any of '}{stretch(when)} is missing" if when else ""
    return f"({fuel or 'all fuels'}, {quoted(site, 120) if site else 'all facilities'}{months})"


def _gaps(ref: str, name: str, evidence: Evidence, records: Records, most: bool = False) -> Said:
    of = evidence.lists[ref]
    gaps = [g for g in records.gaps if g.ref in of.members]
    notes: list[Note] = []
    if most:  # a check of one account or meter is not compared with one of a whole facility
        whole = [g for g in gaps if g.whole and g.site in records.sites]
        top = max((len(g.months) for g in whole), default=0)
        other = [g for g in gaps if g not in whole]
        gaps = [g for g in whole if len(g.months) == top]
        if other:
            notes = [Note(f"Not compared: {counted(len(other), 'quality check')} {'not tied to one facility' if all(g.site not in records.sites for g in other) else 'of one account or meter, or not tied to one facility'}.")]
        if not gaps:
            raise Unfit("There is no one longest gap. Show the list instead.")
    if len(gaps) > MAX_MEMBERS:
        return Said(f"{len(gaps)} quality checks name months without a bill {_looked_for(of)}. That is too many to list here.", [ref])
    if gaps:
        told = [_gap(g, records, most and len(gaps) > 1) for g in gaps]
        apart = tuple(dict.fromkeys(x for _, apart in told for x in apart))
        if len(gaps) == 1 and of.of.get("fuel") and of.of.get("facility") and not of.of.get("months"):  # the sentence says it all
            return Said(told[0][0], [ref, gaps[0].ref], apart=apart)
        return Said(listed(f"{'The most months' if most else 'Months'} without a bill {_looked_for(of)}:", [f"{text} [{g.ref}]" for (text, _), g in zip(told, gaps, strict=True)]),
                    [ref], also=[g.ref for g in gaps], notes=notes, apart=apart)
    fuel, site, when = (of.of.get(k) for k in ("fuel", "facility", "months"))
    there = ask_records.listing(records, "documents", facility=str(site or ""), fuel=str(fuel or ""))
    about = f"{f' of {fuel}' if fuel else ''}{f' at {quoted(site, 120)}' if site else ''}"
    if not isinstance(there, str) and (fuel or site) and not there[1].count:  # nothing is missing because nothing is there
        return Said(f"{_count_text(there[1])}, so missing months are not checked.", [ref],
                    apart=_of_list(there[1], records, "", [], []).apart)
    return Said(f"The quality checks name no missing months{about}{f' in {stretch(when)}' if when else ''}.", [ref])


def _energy(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what != "facilities":
        raise Unfit("energy is shown of a list of facilities.")
    lines, apart, inside = [], dict[str, str](), dict[str, None]()
    for site in (s for s in records.sites if of.of.get("facility") in (None, s)):
        there = ask_records.listing(records, "documents", facility=site)
        if isinstance(there, str):
            continue
        kinds: dict[str, set[str]] = {}
        for r in there[1].members:
            doc = records.documents[r]
            for what in {v.what for v in ask_records.held_by(doc) if v.site == site} or {""}:
                kinds.setdefault(ask_fuels.in_words(plain(what)) or "fuel not known", set()).add(r)
        lines.append(f"{quoted(site, 120)}: " + (", ".join(f"{what} ({counted(len(refs), 'document')})" for what, refs in sorted(kinds.items())) or "no documents"))
        apart |= dict(_of_list(there[1], records, "", [], []).apart)
        inside |= dict.fromkeys(there[1].members)
    return Said(listed("Documents by facility:", lines), [ref], notes=_standing(inside, of, records, by_site=True), apart=tuple(apart.items()),
                inside=frozenset(records.documents[r].name for r in inside))


# --- sums, the highest and the lowest --------------------------------------------------------------------------------

def _those(of: Listed, n: int) -> str:
    """What a sum or a comparison is of: a list narrowed to a state says so, as it is of those alone."""

    state = of.of.get("status")
    comma = "," if of.of.get("months") else ""
    return f"{_noun(of, n)}{f'{comma} that {_STATES['documents'][state][0 if n == 1 else 1]}' if state else ''}"


Left = tuple[str, Value | None, str]  # a quantity left out of a figure: its document, the quantity, and why
_DECIDED = ("rejected", "set aside", "no quantity read")  # with one of these alone a month has no bill that can be used


def _why_out(ref: str, v: Value | None, months: frozenset[str], records: Records) -> str:
    """Why a quantity is in no figure of its list; "" when it is in. What Verification counts is in, flagged or not."""

    return ("no quantity read" if v is None or v.number is None or not v.unit else "rejected" if v.rejected else "set aside" if records.documents[ref].aside else
            v.left or ("also covers other months" if months and not v.months <= months else ""))


def _sorted_out(of: Listed, records: Records) -> tuple[list[tuple[str, Value]], list[Left]]:
    """The quantities of a list that a figure may be made of, and every other one with the reason."""

    wanted = frozenset(of.of.get("months") or ())
    used, left = list[tuple[str, Value]](), list[Left]()
    for ref, v in of.values:
        if why := _why_out(ref, v, wanted, records):
            left.append((ref, v, why))
        else:
            used.append((ref, v))
    read = {r for r, _ in of.values}
    left += [(r, None, "no quantity read") for r in of.members if r not in read]
    state = str(of.of.get("status"))
    for ref, other in of.others:  # alike, but not in the state the list was narrowed to
        doc = records.documents[ref]
        review = {"accepted": "partly accepted" if doc.accepted is None else "not accepted yet", "not_accepted": "accepted",
                  "in_totals": "not accepted yet" if doc.accepted is False else "not in the totals", "not_in_totals": "in the totals"}
        left.append((ref, other, _why_out(ref, other, wanted, records) or review.get(state) or _STATES["documents"][state][2].removeprefix("is ").replace("has no", "with no")))
    return used, left


def _left_out(left: Sequence[Left], unit: str, records: Records) -> list[Note]:
    items = tuple((records.documents[r].name, ", ".join(x for x in (v.as_in(unit).shown if v and v.number is not None else "", _when(v) if v and v.months else "") if x), why)
                  for r, v, why in left)
    return [Note("Left out", items, "quantity")] if items else []


def _number(n: int) -> str:
    return _NUMBERS[n] if n < len(_NUMBERS) else str(n)


def _flags(used: Iterable[str], of: Listed, records: Records, only: frozenset[tuple[str, str]] | None = None) -> list[Note]:
    """The bills of the same days that are added although a quality check asks about them. ``only``: of these facilities and
    months."""

    docs, wanted = set(used), frozenset(of.of.get("months") or ())
    months: dict[tuple[str, str, str], set[str]] = {}
    twice: dict[str, None] = {}
    for o in records.overlaps:
        here = [m for m in o.months if (not wanted or m in wanted) and (only is None or (o.site, m) in only)]
        if not set(o.documents) <= docs or (o.months and not here):
            continue
        if not o.what:
            twice |= dict.fromkeys(o.documents)
        for m in here if o.what else ():
            months.setdefault((o.what, o.site, m), set()).update(o.ids)
    spans: dict[tuple[str, str, int], list[str]] = {}
    for (what, site, m), ids in months.items():
        spans.setdefault((what, site, len(ids)), []).append(m)
    out = [Note(f"{_number(n).capitalize()} {what}s cover {stretch(found)}{f' at {quoted(site, 120)}' if site and not of.of.get('facility') else ''}; check they are separate.")
           for (what, site, n), found in spans.items()]
    return out + ([Note(f"{_names(twice, records)} may count the same days twice; check {'it' if len(twice) == 1 else 'them'}.")] if twice else [])


def _without(of: Listed, used: Sequence[tuple[str, Value]], left: Sequence[Left], records: Records) -> list[Note]:
    """The months for which a list has no bill that can be used, facility by facility."""

    wanted = frozenset(of.of.get("months") or records.months)
    values = [v for _, v in used] + [v for _, v, why in left if v is not None and why not in _DECIDED]
    here = [v for v in (*values, *(v for _, v, _ in left if v is not None))]
    sites = [s for s in records.sites if s == of.of.get("facility") or (not of.of.get("facility") and any(v.site == s for v in here))]
    gone = [(s, months) for s in sites if (months := wanted - {m for v in values if v.site == s for m in v.months})]
    if len(gone) > MAX_NAMED:
        return [Note(f"{len(gone)} facilities have no usable bill for one or more of these months.")]
    at = not of.of.get("facility")
    return [Note(f"No usable bill for {joined(f'{stretch(months, 'or')}{f' at {quoted(s, 120)}' if at else ''}' for s, months in gone)}.")] if gone else []


def _added_with(used: Sequence[tuple[str, Value]], unit: str, of: Listed, records: Records) -> list[Note]:
    """What the quantities a figure is made of do not say, or say otherwise."""

    found = (("Converted", [r for r, v in used if v.as_in(unit).number != v.number]),
             ("Added with no dates given", [r for r, v in used if not v.months and not of.of.get("months")]),
             ("Added with no facility known", [r for r, v in used if not v.site and not v.wide and not of.of.get("facility")]),
             ("Added with dates outside the reporting period", [r for r, v in used if records.months and v.months - records.months]))
    return [Note(head, tuple((records.documents[r].name, "", "") for r in dict.fromkeys(refs))) for head, refs in found if refs]


def _against_used(used: Iterable[str], of: Listed, records: Records, by_site: bool = False) -> list[Note]:
    """What stands against the documents a figure is made of; what was left out of it has its own line."""

    return [n for n in _standing(used, of, records, by_site=by_site) if n.head not in ("Set aside", "Rejected")]


def _nothing(ref: str, of: Listed, records: Records) -> Said | None:
    """Of a list that is empty: its count."""

    if of.out_of and (of.count or not of.of.get("status")):
        return None
    return _of_list(of, records, f"{_count_text(of)}.", [ref], _standing(dict(of.others), of, records))


def _sum(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what != "documents" or not of.of.get("fuel"):
        raise Unfit("sum is shown of a list of documents of one fuel: call list_records with a fuel.")
    if empty := _nothing(ref, of, records):
        return empty
    used, left = _sorted_out(of, records)
    rows = ask_records.sums((v for _, v in used), frozenset(of.of.get("months") or ()))
    comma, state = "," if of.of.get("months") else "", of.of.get("status")
    refs = list(dict.fromkeys(r for r, _ in used))
    unit = str(rows[0]["unit"]) if rows else next((v.unit for _, v, _ in left if v and v.unit), "")
    lost = [(r, v, why) for r, v, why in left if not (why == "rejected" and r in refs)]
    if rows:
        parts = [f"{Value(row['quantity'], row['unit']).shown}{' ' + row['flow'] if row.get('flow') else ''} "
                 f"{'accepted' if row['review'] == 'accepted' else 'not accepted yet'}" for row in rows]
        sound = len(parts) == 1 and parts[0].endswith(" accepted") and not records.documents[refs[0]].rejected
        if of.count == 1:
            text = (f"The accepted {_noun(of, 1)}{comma} gives {parts[0].removesuffix(' accepted')}." if sound and state in (None, "accepted") else
                    f"The {_noun(of, 1) if state == 'accepted' else _those(of, 1)}{comma} gives {joined(parts)}.")
        else:
            share = ("both" if of.count == 2 else f"all {of.count}") if len(refs) == of.count else f"{len(refs)} of {of.count}"
            text = f"{joined(parts)}, from {share} {_those(of, 2)}."
    else:
        text = f"No total: none of the {of.count} {_those(of, 2)}{comma} can be added up." if of.count > 1 else f"No total: the {_those(of, 1)}{comma} cannot be added up."
        lost = left
    units = dict.fromkeys(str(row["unit"]) for row in rows)
    added = [n for u in units for n in _added_with([x for x in used if x[1].as_in(u).unit == u], u, of, records)]
    notes = [*_left_out(lost, unit, records), *_flags(refs, of, records), *added, *_against_used(refs, of, records), *_without(of, used, left, records)]
    return _of_list(of, records, text, [ref], notes)


Month = tuple[str, str]  # a facility ("" when it is not known) and a month


def _may_change(v: Value | None, why: str, unit: str, high: bool, totals: dict[Month, Decimal], best: Decimal, records: Records) -> bool:
    """Whether a quantity that is in no month's figure could make another month the highest or the lowest, or change its
    figure. What is set aside, or what Verification does not count, is decided. What was rejected has no known figure."""

    if why == "set aside" or (v is not None and v.left):
        return False
    size = None if v is None or v.number is None or v.rejected else in_unit(v.number, v.unit, unit)
    if v is None or size is None:
        return True
    at = [(site, month) for site in ([v.site] if v.site else [*records.sites, ""]) for month in (v.months or records.months)]
    if high:
        return any(totals.get(k, Decimal(0)) + size >= best for k in at)
    return any(totals[k] == best if k in totals else size <= best or len(v.months) != 1 for k in at)


def _extreme(high: bool) -> Callable[[str, str, Evidence, Records], Said]:
    """The month with the most or the least: the bills of one facility and one month are added up first. What could change it
    is said before it."""

    def one(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
        of = evidence.lists[ref]
        word = "highest" if high else "lowest"
        if of.what == "missing_months" and high and of.members:
            return _gaps(ref, name, evidence, records, most=True)
        if of.what != "documents" or not of.of.get("fuel"):
            raise Unfit(f"{word} is shown of a list of documents of one fuel.")
        if empty := _nothing(ref, of, records):
            return empty
        used, left = _sorted_out(of, records)
        fit = [(r, v) for r, v in used if len(v.months) == 1]
        left += [(r, v, "covers more than one month" if v.months else "no dates given") for r, v in used if len(v.months) != 1]
        units = ask_records.common_unit(v for _, v in used)
        if len({(units[v.unit], v.flow) for _, v in fit}) > 1:
            raise Unfit("These figures are in units that cannot be compared. Show the list instead.")
        unit = units[fit[0][1].unit] if fit else next((v.unit for _, v, _ in left if v and v.unit), "")
        refs = [r for r, _ in fit]
        if not fit:
            text = f"No {word} month: none of the {_those(of, 2)}{',' if of.of.get('months') else ''} has a figure of one month."
            return _of_list(of, records, text, [ref], [*_left_out(left, unit, records), *_against_used(of.members, of, records, True), *_without(of, used, left, records)])
        totals: dict[Month, Decimal] = {}
        held: dict[Month, list[tuple[str, Value]]] = {}
        for r, v in fit:
            key = (v.site, next(iter(v.months)))
            totals[key] = totals.get(key, Decimal(0)) + (v.as_in(unit).number or 0)
            held.setdefault(key, []).append((r, v))
        best = (max if high else min)(totals.values())
        top = [k for k, total in totals.items() if total == best]
        at = not of.of.get("facility")
        shown = joined(f"{stretch([month])}{(f' at {quoted(site, 120)}' if site else ', facility not known') if at else ''}, {Value(best, unit).shown} ({_names([r for r, _ in held[site, month]], records)})"
                       for site, month in top)
        text = f"{f'{word.capitalize()} month{"s" if len(top) > 1 else ""}' if len(totals) > 1 else 'Only one month can be compared'}: {shown}."
        # what could change it comes first, and is not said again below
        loose = [(r, v, "facility not known") for r, v in fit if at and not v.site and not v.wide and (v.site, next(iter(v.months))) not in top
                 and _may_change(v, "", unit, high, totals, best, records)]
        beside = set() if of.of.get("status") in (None, "accepted", "in_totals") else {r for r, _ in of.others}  # not what was asked about
        doubt = [(r, v, why) for r, v, why in left if r not in beside and _may_change(v, why, unit, high, totals, best, records)]
        part = [(records.documents[r].name, _EARLIER[read][0].lower() + _EARLIER[read][1:]) for r in dict.fromkeys(r for r, _ in used) if (read := records.documents[r].read) in _EARLIER]
        names: dict[str, str] = {}
        for r, lost, why in (*doubt, *loose):
            file, about = records.documents[r].name, ", ".join(x for x in (_when(lost) if lost is not None and lost.months else "", why) if x)
            names[file] = f"{names[file]}; {about}" if file in names else about
        apart = [(records.documents[r].name, why) for r, why in of.unknown]
        first = could_change([*(x for x in apart if x[0] not in names), *names.items(), *(x for x in part if x[0] not in names)])
        flags = _flags(refs, of, records)
        asked = flags if not high or _flags(refs, of, records, frozenset(top)) else []
        waits = [r for k in top for r, v in held[k] if not v.accepted]
        notes = [*([Note("Not accepted yet", tuple((records.documents[r].name, "", "") for r in dict.fromkeys(waits)))] if waits else []),
                 *_left_out([x for x in left if x not in doubt], unit, records), *(flags if not asked else []), *(n for n in _added_with(fit, unit, of, records) if n.head == "Converted"),
                 *(n for n in _against_used(refs, of, records, True) if n.head not in _EARLIER.values()), *_without(of, used, left, records)]
        lines = [x for x in (*(str(n) for n in asked), first) if x]
        return _of_list(of, records, "\n".join([*lines, text]), [ref, *dict.fromkeys(r for k in top for r, _ in held[k])], notes, first=True)
    return one


# --- requests, exclusions, suggestions, setup ---------------------------------------------------------------------

def _request_name(asked: Asked) -> str:
    return f"Request {asked.number}, {quoted(asked.title, 120)}" if asked.number else \
        f"{'Draft request' if 'draft' in asked.states else 'Request'} {quoted(asked.title, 120)}"


def _status(asked: Asked) -> str:
    states = asked.states
    return ("Withdrawn" if "withdrawn" in states else "Closed" if not asked.open else "Draft, not sent yet" if "draft" in states else
            "Response received" if "awaiting_review" in states else "Sent, waiting on the client")


def _request(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    asked = records.requests[ref]
    text = f"{_request_name(asked)}: {_status(asked)}."
    if asked.replies:
        files = f"with {counted(asked.files, 'file')}" if asked.files else "without a file"
        text += f" The client has replied {'once' if asked.replies == 1 else f'{asked.replies} times'}, {files}."
    elif "draft" not in asked.states:
        text += " There is no reply from the client."
    return Said(text + (f" It asks: {quoted(asked.text)}" if asked.text else ""), [ref])


def _reply(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    said = _request(ref, name, evidence, records)
    if records.requests[ref].replies:
        said.text += " What the client wrote is not among the records read here."
    return said


def _exclusion(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    state, text = records.exclusions[ref]
    return Said(f"Exclusion on Methodology review: {quoted(text, 1000)} It is {'accepted' if state == 'accepted' else 'waiting for Accept'}.", [ref])


def _suggestion(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    row = next((r for r in evidence.rows.get(ref, []) if r.get("suggested_value")), None)
    if row is None:
        raise Unfit(f"Sustentra's AI has no suggestion stored for {ref}.")
    state = {"accepted": "It is accepted", "edited": "A reviewer changed it", "rejected": "It is rejected"}.get(str(row.get("review_status")), "It is waiting for Accept")
    return Said(f"{plain(str(row['field']))}: Sustentra's AI suggested {quoted(row['suggested_value'])}. {state}.", [ref])


def _setup(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    key = name.casefold().replace(" ", "_")
    if key not in SETTINGS:
        raise Unfit(f"field must be one of: {', '.join(SETTINGS)}.")
    held = records.setup.get(key) or ()
    return Said(f"{SETTINGS[key]}: {(held[0] if key == 'period' else named(held)) if held else 'not set'}.", [ref])


# --- totals, comparisons and what they wait on ---------------------------------------------------------------------

def _in_the_file(key: str, entered: Any, records: Records) -> str:
    """What the company's own documents state for a total that is not entered, or that is entered otherwise."""

    wanted = key.removesuffix("_total").split("_")[0] if key.startswith("scope2") else key.removesuffix("_total")
    found = [f"{_file(doc)} states {v.shown} for {ask_records.stated_of(v.covers)}{'' if v.accepted else ' (not accepted yet)'}"
             for doc in records.documents.values() if doc.summary and not doc.aside for v in doc.values
             if v.covers and v.number is not None and (v.covers.removesuffix("_total") == wanted or (wanted == "scope2" and v.covers.startswith("scope2")))
             and (entered is None or v.shown != entered.shown and v.number != entered.value)]
    return "".join(f" {one}." for one in found[:MAX_NAMED])


def _total(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    rows = evidence.rows.get(ref, [])
    row = next((r for r in rows if "data_point" in r), next((r for r in rows if "line_key" in r or "total_co2e_t" in r), None))
    figures = evidence.figures
    ours = figures.get(f"{ref}|recalculated") or figures.get(f"{ref}|total_co2e_t")
    theirs = figures.get(f"{ref}|reported") or figures.get(f"{ref}|reported_total_co2e_t")
    if row is None and ours is None:
        raise Unfit(f"There is no total for {ref}.")
    row = row or {}
    label = plain(row["data_point"]) if row.get("data_point") else quoted(evidence.refs[ref].label, 120) if ref.startswith("line:") else plain(evidence.refs[ref].label)
    status = row.get("status")
    if status == "not_in_scope":
        return Said(f"{label}: not in scope for this engagement.", [ref])
    if ours:
        text = f"{plain(ours.told)}: {ours.shown}."
    elif status == "no_evidence":
        text = f"{label}: no reviewed evidence, so there is no recalculated figure."
    else:
        text = f"{label}: not recalculated yet." + (f" Verification says: {_words(row['message'])}" if row.get("message") else "")
    if used := figures.get(f"{ref}|activity_total"):
        text += f" Quantity: {used.shown}."
    if row.get("excluded_from_boundary"):
        text += " It is left out of the boundary, so it does not count toward the totals."
    if theirs:
        text += f" {plain(theirs.told)}: {theirs.shown}."
    elif "data_point" in row:
        text += " Reported by the company: not entered on Verification."
    if ref.startswith("calc:scope"):
        text += _in_the_file(ref.removeprefix("calc:"), theirs, records)
    if ours and theirs and "data_point" in row:
        gap = f", a difference of {amount(abs(percent(row['difference_pct'])), '%')}" if isinstance(row.get("difference_pct"), (int, float)) else ""
        difference = ours.value - theirs.value
        text += (" The two figures are the same when rounded." if difference and ours.shown == theirs.shown else
                 f" The recalculated figure is {'higher' if difference > 0 else 'lower'}{gap}." if difference else " The two figures are the same.")
        text += {"within_tolerance": " That is within the tolerance.", "exceeds_tolerance": " That exceeds the tolerance."}.get(str(status), "")
    return Said(text, [ref], ours.missing if ours else ())


def _worked_text(worked: Worked) -> str:
    parts = [f"{plain(told)}: {shown}." for told, shown in worked.parts]
    if worked.operation == "convert":
        told, shown = worked.parts[0]
        return f"{f'{plain(told)}: ' if told else ''}{shown} is {worked.result}."
    first, second = worked.names or ("The first", "the second")
    note = f" {worked.note}" if worked.note else ""
    if worked.operation == "refused":
        return f"{' '.join(parts)} These are not added up. {worked.result}"
    if worked.operation == "sum":
        return f"{' '.join(parts)} Together: {worked.result}.{note}"
    if worked.operation == "share":
        return f"{' '.join(parts)} {first} is {worked.result} of {second}."
    return f"{' '.join(parts)} " + (f"{first} is {'higher' if worked.sign > 0 else 'lower'} by {worked.result}." if worked.sign else
                                    note.strip() or "The two are the same.")


def _reasons(worked: Worked, name: str) -> str:
    return " The records give no reason for the difference." if name.casefold() == "reason" and worked.operation == "difference" and worked.sign else ""


def _result(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    worked = evidence.worked[ref]
    return Said(_worked_text(worked) + _reasons(worked, name), [ref], worked.missing)


def _compare(refs: list[str], name: str, evidence: Evidence, records: Records) -> Said:
    """Two figures against each other: the one pair, one of each record, that the server may compare."""

    from backend.app.services import ask_tools

    if len(refs) > 2:
        raise Unfit("compare takes two records, or one data point (reported against recalculated).")
    held = [[(key, f) for key, f in evidence.figures.items()
             if key.startswith(f"{base(ref)}|quantity|" if ref.startswith("doc:") else f"{ref}|") and not key.endswith("|activity_total")] for ref in refs]
    first, second = held[0], held[-1]
    pairs = {frozenset((a, b)): (a, b) for a, f in first for b, g in second
             if a != b and (len(refs) == 2 or g.side == "recalculated" != f.side) and ask_tools.refusal("difference", ask_tools.alike([f, g])) is None}
    figures = evidence.figures
    found = list(pairs.values())
    for better in (lambda a, b: a.covers == b.covers, lambda a, b: {a.side, b.side} == {"reported", "recalculated"}):
        found = [(a, b) for a, b in found if better(figures[a], figures[b])] or found
    if len(found) != 1:
        raise Unfit("These records have no one pair of figures to compare. Use calculate with operation difference, and show its result.")
    worked = ask_tools.worked("difference", ask_tools.alike([figures[n] for n in found[0]]))
    text = _worked_text(worked)
    docs = [records.documents[base(r)] for r in refs if base(r) in records.documents and not records.documents[base(r)].summary]
    if len(docs) == 2 and len(docs[0].months) != len(docs[1].months):
        text += " They do not cover the same number of months."
    notes = [Note(f"{_file(doc)}: {joined(marks)}.") for doc in docs
             if (marks := [m for m in _marks(doc) if m not in ("not accepted yet", "partly accepted")] + ([f"rejected values ({_rejected(doc)})"] if _rejected(doc) else []))]
    return Said(text + _reasons(worked, name), refs, worked.missing, notes=notes)


def _tolerance(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    row = next((r for r in evidence.rows.get(ref, []) if isinstance(r.get("tolerance_pct"), (int, float))), None)
    if row is None:
        raise Unfit("Read the totals with get_recalculation first.")
    threshold = records.setup.get("materiality") or ()
    return Said(f"Verification compares reported and recalculated totals with a tolerance of ±{amount(percent(row['tolerance_pct']), '%')}.", [ref],
                notes=[Note(f"The materiality threshold is separate: {named(threshold) if threshold else 'not set'} in Engagement setup.")])


_NEEDS = (  # how a kind of open item on Verification starts, and what it is about
    ("possible_double_count", "a possible double count"), ("quantity", "a quantity"), ("fuel", "a fuel"), ("calculation_line", "a calculation line"),
    ("not_on_a_line", "a calculation line"), ("record_placement", "a calculation line"), ("ef_source", "an emission factor source"),
    ("scope2_ef_source", "an emission factor source"), ("grid_region", "a grid region"), ("mobile", "vehicles"), ("vehicle", "vehicles"),
    ("refrigerant", "a refrigerant"), ("line_gwp_set", "the GWP set"), ("steam", "steam, heating or cooling"), ("thermal", "steam, heating or cooling"),
    ("company_activity", "the company's own figures"), ("statement_total_differs", "the company's own figures"), ("consolidated_share", "the company's share of a facility"),
    ("moved_across_share", "the company's share of a facility"), ("reporting_period", "the reporting period"), ("outside_reporting_period", "the reporting period"),
    ("negative", "a negative quantity"))


def _open(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    """Everything the totals and the engagement wait on, a line for each kind: named when few, counted otherwise."""

    row = next((r for r in evidence.rows.get(ref, []) if "needs_input_total" in r), None)
    if row is None:
        raise Unfit("Read the totals with get_recalculation (no query) first.")
    lines: list[str] = []
    names: set[str] = set()
    live = {r: d for r, d in records.documents.items() if not d.aside}  # what is set aside is decided
    for state, one, several in (("not_accepted", "is waiting for review", "are waiting for review"), ("rejected", "has rejected values", "have rejected values"),
                                ("not_read", "is not read in full", "are not read in full"),
                                ("possible_duplicate", "is flagged as a possible duplicate or overlap", "are flagged as a possible duplicate or overlap")):
        found = [r for r, d in live.items() if ask_records.document_is(d, state, records.months)]
        if found:
            lines.append(f"{counted(len(found), 'document')} {one if len(found) == 1 else several}{f': {_names(found, records)}' if len(found) <= MAX_NAMED else ''}.")
            names |= {live[r].name for r in found} if len(found) <= MAX_NAMED else set()
    if idle := [r for r, d in live.items() if d.accepted and any(v.left for v in d.values)]:
        lines.append(f"{counted(len(idle), 'document')} {'is' if len(idle) == 1 else 'are'} accepted, but not in the totals: "
                     f"{joined(f'{_file(live[r])} ({joined(dict.fromkeys(v.left for v in live[r].values if v.left))})' for r in idle) if len(idle) <= MAX_NAMED else 'too many to name here'}.")
    if row.get("blocked"):
        lines.append(f"Verification says: {_words(row['blocked'])}")
    if total := int(row["needs_input_total"]):
        kinds = {str(k.get("kind")): int(k.get("count") or 0) for k in row.get("needs_input") or [] if isinstance(k, dict)}
        words: dict[str, int] = {}
        for kind, n in kinds.items():
            word = next((w for start, w in _NEEDS if kind.startswith(start)), "something else")
            words[word] = words.get(word, 0) + n
        about = ("" if sum(words.values()) != total else f", about {next(iter(words))}" if len(words) == 1 else
                 f": {', '.join(f'{n} about {word}' for word, n in words.items())}")
        lines.append(f"Verification needs input on {counted(total, 'item')}{about}.")
    if records.gaps:
        each = [f"{joined(sorted(v for k, v in g.tags if k == 'fuel') or sorted(v for k, v in g.tags if k == 'category'))} at {quoted(g.site, 120)} ({counted(len(g.months), 'month')})"
                for g in records.gaps if g.whole and g.site in records.sites]
        each += [f"{len(records.gaps) - len(each)} more"] if each and len(each) < len(records.gaps) else []
        named_ = f": {', '.join(each)}" if each and len(", ".join(each)) < MAX_ROOM - 60 else ""
        lines.append(f"{counted(len(records.gaps), 'quality check names', 'quality checks name')} months without a bill{named_}.")
    for state in ("awaiting_client", "awaiting_review", "draft"):
        asked = [r for r in records.requests.values() if state in r.states and r.open]
        if asked:
            one, several, _ = _STATES["requests"][state]
            names |= {r.title for r in asked} if len(asked) <= 3 else set()
            lines.append(f"{counted(len(asked), 'request')} {one if len(asked) == 1 else several}{f': {joined(_request_name(r) for r in asked)}' if len(asked) <= 3 else ''}.")
    waiting = sum(state != "accepted" for state, _ in records.exclusions.values())
    if waiting:
        lines.append(f"{counted(waiting, 'exclusion')} on Methodology review {'is' if waiting == 1 else 'are'} waiting for Accept.")
    if not lines:
        return Said("Nothing is open. Checked: documents, Verification, missing months, requests and exclusions.", [ref])
    lines = [line if len(line) <= MAX_ROOM else f"{line.split(':', 1)[0]}." for line in lines]
    return Said(listed("Still open:", lines), [ref], listed=frozenset(names))


def _item(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    if gap := next((g for g in records.gaps if g.ref == ref), None):
        text, apart = _gap(gap, records)
        return Said(text, [ref], apart=apart)
    row = next(iter(evidence.rows.get(ref, [])), {})
    words = str(row.get("message") or row.get("reason") or "")
    if ref.startswith("calc:excluded:"):
        of = ", ".join(quoted(row[k], 120) for k in ("file_name", "record") if row.get(k))
        text = f"Left out of the totals: {of}. {f'Reason: {_words(words)}' if words else ''}".rstrip() if of else ""
    elif ref.startswith("calc:review:"):
        text = f"Waiting for review: {quoted(row['record'], 120)}." if row.get("record") else ""
    else:
        text = f"{'Verification needs input' if ref.startswith('calc:input:') else 'Quality check'}: {_words(words)}" if words else ""
    if not text:
        raise Unfit(f"{ref} has no words of its own.")
    return Said(text, [ref])


def _attention(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    rows = sorted(((r, row) for r in evidence.refs if ":attention:" in r for row in evidence.rows.get(r, [])[:1]), key=lambda x: int(x[1]["order"]))
    if not rows:
        raise Unfit("Nothing needs attention.")
    return Said(listed("What needs attention, in order:", [f"{f'{row['count']:,} ' if 'count' in row else ''}{plain(str(row['what']))} [{r}]" for r, row in rows]),
                [], also=[r for r, _ in rows])


Writer = Callable[[str, str, "Evidence", Records], Said]
_WRITERS: dict[str, dict[str, Writer]] = {
    "document": {"record": _document, "value": _field, "accepted_by": _accepted_by, "uploaded_by": _uploaded_by},
    "list": {"record": _list, "list": _list, "count": _count, "sum": _sum, "highest": _extreme(True), "lowest": _extreme(False), "energy": _energy},
    "request": {"record": _request, "reply": _reply},
    "attention": {"record": _attention},
    "worked": {"record": _result},
    "summary": {"record": _open, "open": _open, "tolerance": _tolerance},
    "setup": {"record": _setup},
    "item": {"record": _item},
    "exclusion": {"record": _exclusion},
    "suggestion": {"record": _suggestion},
    "total": {"record": _total},
}
SHOWS = tuple(dict.fromkeys([*(show for kind in _WRITERS.values() for show in kind), "compare"]))


# --- drafts -------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Draft:
    title: str
    body: str
    type: str
    check: str = ""  # what the auditor is told beside it, and the client is not


def draft(ask: str, ref: str, facility: str, fuel: str, start: str, name: str, records: Records) -> Draft:
    """A request to the client, every word of it written here; raises ``Unfit``. It states no state and gives no deadline."""

    if records.archived:
        raise Unfit("This engagement is archived.")
    doc = records.documents.get(base(ref))
    if ask == "missing_bill":
        return _missing_bill(facility, fuel, start, records)
    if ask == "missing_document":
        kind = next((k for k in DOCUMENTS if k.casefold() == name.strip().casefold()), "")
        site = next((s for s in records.sites if s.casefold() == facility.strip().casefold()), "")
        if not kind or (facility.strip() and not site):
            raise Unfit(f"A request can ask for one of these: {', '.join(DOCUMENTS)}; for one of the facilities, or for all.")
        kept = [d for d in records.documents.values() if d.kind and d.kind == DOCUMENTS[kind] and (not site or not d.sites or site in d.sites)]
        unread = [d for d in records.documents.values() if not d.kind and d.unread]
        words = [w for w in re.findall(r"[a-z]{5,}", kind.casefold()) if w not in ("company", "source", "report")]
        called = [d for d in unread if any(w in d.name.casefold() for w in words) or (site and _mentions(d.name, site, "", frozenset(), records))]
        if kept or called:
            raise Unfit(_already(dict.fromkeys(map(_file, kept), ""), {_file(d): _unread(d) for d in called}))
        return Draft(kind, f"Please send the {kind[0].lower()}{kind[1:]}{f' for {quoted(site, 120)}' if site else ''}.", "missing_document",
                     _to_check(unread, "document"))
    if doc is None:
        raise Unfit("The document it is about is not known.")
    file = _file(doc)
    if doc.aside:
        raise Unfit(f"{file} is set aside.")
    if ask == "better_copy":
        if doc.read not in ("halted", "stopped", "partly_read"):
            raise Unfit(f"{file} {'has not been read yet' if doc.read in ('not_read', 'again') else 'was read'}.")
        return Draft(f"A readable copy of {file}", f"We could not read {'all of ' if doc.read == 'partly_read' else ''}{file}. Please send a readable copy.", "replace_document")
    if ask == "confirm_figure":
        held = [v for v in doc.values if v.number is not None]
        if doc.refused:
            raise Unfit(f"The quantity in {file} was rejected.")
        if len(held) != 1 and not doc.summary or not held or len(held) > MAX_MEMBERS:
            raise Unfit(f"{file} has no one figure to confirm.")
        figures = [f"{v.shown} for {ask_records.stated_of(v.covers)}" if v.covers else _of(v) for v in held]
        return Draft(f"Figures in {file}" if len(held) > 1 else f"Figure in {file}", f"Please confirm what {file} gives: {joined(figures)}.", "confirm_or_restate")
    raise Unfit("Only a missing bill or document, a better copy or a figure to confirm can be asked for.")


ASKS = ("missing_bill", "missing_document", "better_copy", "confirm_figure")
DOCUMENTS = {"Refrigerant service log": "CT-S1-REFRSVC", "List of company vehicles": "", "Facility list": "CT-GHG-FACSRCLIST",
             "Organizational boundary statement": "CT-GHG-ORGBOUND", "Inventory methodology statement": "CT-S1-METHODDOC",
             "Emission factor source list": "CT-S1-EFREF", "Prior-year inventory or report": "CT-GHG-BASEYEAR",
             "Inventory workbook": "CT-GHG-WORKBOOK"}  # what may be asked for, and its document type


def _unread(doc: DocState) -> str:
    return ("can't be read" if doc.read == "halted" else "not read yet") if doc.unread else ""


def _mentions(name: str, site: str, fuel: str, months: frozenset[str], records: Records) -> bool:
    """Whether a file's name names this facility, this fuel or one of these months."""

    words = re.sub(r"[_\W]+", " ", name.rsplit(".", 1)[0]).casefold()
    if any(pattern.search(words) for called, pattern in ask_claims.site_patterns(records.sites) if called == site.casefold()):
        return True
    found = [ask_fuels.key_of(m[0]) for m in ask_fuels.pattern().finditer(words)]
    if fuel and (any(ask_fuels.fit(ask_fuels.key_of(fuel), word) for word in found) or re.search(
            {"electricity": r"\b(?:electric|power|kwh)", "natural gas": r"\bgas\b"}.get(fuel.casefold(), re.escape(fuel.casefold())), words)):
        return True
    return any(re.search(rf"(?<![a-z])(?:{calendar.month_name[int(m[5:])]}|{calendar.month_abbr[int(m[5:])]}{'|sept' if m[5:] == '09' else ''})(?![a-z])"
                         rf"|{m[:4]} ?{m[5:]}(?!\d)|(?<!\d){m[5:]} ?{m[:4]}", words, re.IGNORECASE) for m in months)


def _already(here: Mapping[str, str], maybe: Mapping[str, str]) -> str:
    """Why nothing is asked for: what is here already, whatever its state, and what may be it. Each: file -> what is said of it."""

    def told(found: Mapping[str, str]) -> str:
        return joined(f"{file}{f' ({marks})' if marks else ''}" for file, marks in found.items()) if len(found) <= MAX_NAMED else counted(len(found), "document")

    return " ".join(x for x in (f"Already here: {told(here)}." if here else "", f"This may already be here: {told(maybe)}." if maybe else "") if x)


def _to_check(docs: Sequence[DocState], what: str) -> str:
    """What the auditor is told beside a draft, a line for each state: files that may hold what it asks for."""

    out = []
    for state, one, several in (("not read yet", "is not read yet", "are not read yet"), ("can't be read", "can't be read", "can't be read"),
                                ("", "was only partly read", "were only partly read")):
        found = [d for d in docs if _unread(d) == state]
        if found:
            files = joined(map(_file, found)) if len(found) <= MAX_NAMED else f"{len(found)} files"
            out.append(f"{files} {one if len(found) == 1 else several} and may be this {what}. Check {'it' if len(found) == 1 else 'them'} before sending.")
    return "\n".join(out)


def _missing_bill(facility: str, fuel: str, start: str, records: Records) -> Draft:
    """It asks only for the months nothing that was read is, or may be, a bill for. A file nothing was read from stands in the
    way when it is filed there or its name says so; any other is for the auditor to check."""

    there = ask_records.listing(records, "documents", facility=facility.strip(), fuel=fuel.strip())
    if not facility.strip() or not fuel.strip() or isinstance(there, str):
        raise Unfit("The facility or the fuel of the bill is not known.")
    site, what = str(there[1].of["facility"]), str(there[1].of["fuel"])
    if not there[1].count:
        raise Unfit(f"No record shows {what} at {quoted(site, 120)}.")
    first, _, last = start.strip().partition("..")
    wanted = ask_records.months_between(first, last or first) if start.strip() else frozenset(
        m for g in records.gaps if g.whole and g.site == site and ask_records.is_of(g.tags, what) for m in g.months)
    if not wanted and not start.strip():
        raise Unfit(f"No quality check names a month without {what} at {quoted(site, 120)}.")
    if not wanted or not wanted <= records.months:
        raise Unfit("The months it is about are not in the reporting period.")
    here: dict[str, str] = {}
    maybe: dict[str, str] = {}
    check: list[DocState] = []
    free = set(wanted)
    bills = [d for d in records.documents.values() if not d.summary]
    for month in (frozenset([m]) for m in sorted(wanted)):
        kept = [d for d in bills if any(ask_records.fits(v, d, site, what, month) for v in ask_records.held_by(d))]
        doubt = {d.name: (d, why) for d in bills if d not in kept and (why := ask_records.unsure(d, site, what, month))}
        loose = [name for name, (d, why) in doubt.items() if why == ask_records.IN_PART or d.unread and not (
            site in d.sites or ask_records.is_of(d.tags, what) or _mentions(name, site, what, month, records))]
        check += [doubt[name][0] for name in loose if doubt[name][0] not in check]
        named_ = {_file(d): why for name, (d, why) in doubt.items() if name not in loose}
        here |= {_file(d): joined(_marks(d)) for d in kept}
        maybe |= {} if kept else named_
        free -= month if kept or named_ else frozenset()
    if not free:
        raise Unfit(_already(here, maybe))
    word = "bill" if len(free) == 1 else "bills"
    when = stretch(free)
    left = f"The draft leaves out {stretch(wanted - free)}. {_already(here, maybe)}" if wanted - free else ""
    return Draft(f"{what[0].upper()}{what[1:]} {word} for {quoted(site, 120)}, {when}",
                 f"Please send the {what} {word} for {quoted(site, 120)} for {when}.", "missing_document",
                 "\n".join(x for x in (left, _to_check(check, "bill")) if x))
