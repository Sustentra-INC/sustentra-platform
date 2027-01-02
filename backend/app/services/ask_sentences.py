"""The sentences of an Ask Sustentra answer. No I/O.

The model names records and which fact of them it wants (``write``); every word of the answer is written here, from the
records as the server holds them (``ask_records.Records``) and from what this question's lookups returned
(``Evidence.rows``, ``figures``, ``worked``). A pick that is unknown, empty or does not fit its record is no sentence but the
reason why (``Unfit``). Each sentence form is new wording on a screen: change one only with the owner's agreement.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from backend.app.services import ask_records
from backend.app.services.ask_records import Asked, DocState, Gap, Listed, Records, Value
from backend.app.services.ask_words import amount, counted, joined, listed, percent, period, quoted, stretch

if TYPE_CHECKING:
    from backend.app.services.ask_sustentra import Evidence, Worked

MAX_MEMBERS = 15  # a longer list gives its count
MAX_OPEN = 8  # open items written out; the rest is counted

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
        "accepted": ("is accepted", "are accepted", "is not accepted in full"),
        "not_accepted": ("has values that are not accepted yet", "have values that are not accepted yet", "has no values that are not accepted yet"),
        "in_totals": ("has a quantity that counts toward the totals", "have a quantity that counts toward the totals",
                      "has no quantity that counts toward the totals"),
        "not_in_totals": ("has no quantity that counts toward the totals", "have no quantity that counts toward the totals",
                          "has a quantity that counts toward the totals"),
        "set_aside": ("is set aside", "are set aside", "is not set aside"),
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
        "replied": ("has a reply from the client", "have a reply from the client", "has no reply from the client"),
        "not_replied": ("has no reply from the client", "have no reply from the client", "has a reply from the client")},
    "exclusions": {
        "accepted": ("is accepted", "are accepted", "is not accepted yet"),
        "not_accepted": ("is waiting for Accept", "are waiting for Accept", "is accepted")}}
_ALL = {"not_in_totals": "have a quantity that counts toward the totals", "not_replied": "have a reply from the client", "not_read": "are read in full"}  # none of a "no": said as all of its opposite


@dataclass
class Said:
    """One fact as it is shown, its sources and what its figures still lack."""

    text: str  # a sentence or a few; a list is a heading and "- " lines, each with its source written in
    refs: list[str]
    missing: tuple[str, ...] = ()
    also: list[str] = field(default_factory=list)  # the sources written into its list lines


class Unfit(Exception):
    """Why a pick gives no sentence, for the model."""


def base(ref: str) -> str:
    return ref.split("#", 1)[0]


def plain(text: str) -> str:
    """A record's text inside a sentence: never a source token, a mark or a line break of its own."""

    shown = "".join(c for c in str(text) if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cn"))
    return " ".join(shown.replace("[", "(").replace("]", ")").replace("*", "").split())


def write(show: str, refs: Sequence[str], name: str, evidence: Evidence, records: Records) -> list[Said]:
    """The sentences of one pick; raises ``Unfit``."""

    show, refs, name = show.strip().lower() or "record", list(dict.fromkeys(r.strip("[] ") for r in refs)), name.strip()
    refs = [r if r in evidence.refs else base(r) for r in refs]  # a page no lookup gave: its document
    if missing := [r for r in refs if r not in evidence.refs]:
        raise Unfit("No lookup of this question returned these ids: " + ", ".join(missing[:5]))
    if not refs:
        raise Unfit("Name at least one record in refs.")
    if show == "compare":
        return [_compare(refs, name, evidence, records)]
    out: list[Said] = []
    for ref in refs:
        kind = _kind(ref, evidence, records)
        how = _WRITERS[kind].get(show)
        if how is None:
            raise Unfit(f"show \"{show}\" does not fit {ref}. Use one of: {', '.join(_WRITERS[kind])}"
                        + (", compare." if kind in ("document", "total") else "."))
        said = how(ref, name, evidence, records)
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

def _of(v: Value) -> str:
    """"310 MMBtu of natural gas for Kent, January 2025"."""

    flow = f" {v.flow}" if v.flow else ""
    when = period(v.start, v.end)
    together = " together" if len(v.months) > 1 and when[:1].isalpha() else ""
    return (f"{v.shown}{f' of {plain(v.what)}' if v.what else ''}{flow}{f' for {plain(v.site)}' if v.site else ''}"
            + (f", {when}{together}" if when else ", with no dates given"))


def _document(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    doc = records.documents[base(ref)]
    file, held = plain(doc.name), [v for v in doc.values if v.number is not None]
    lines: list[str] = []
    if doc.summary:
        stated = [f"{v.shown} for {ask_records.stated_of(v.covers)}" for v in held if v.covers]
        text = (f"{file} is a document the company prepared. "
                + (f"It states {joined(stated)}. " if stated else "No total was read from it. ")
                + "Its figures are for comparison only and do not count toward the totals.")
    elif not held and doc.rejected:
        text = f"{file} has no quantity in use."
    elif not held:
        text = f"No quantity was read from {file}."
    elif len(held) == 1:
        text = f"{file} shows {_of(held[0])}."
    elif len(held) <= MAX_MEMBERS:
        text, lines = f"{file} shows {len(held)} quantities", [_of(v) for v in held]
    else:
        text = f"{file} holds {len(held)} quantities, too many to list here."
    said = f"{text}:" if lines else text
    rest = " ".join(_state(doc, records))
    return Said(f"{listed(said, lines)}\n\n{rest}" if lines and rest else f"{said} {rest}".strip(), [ref])


def _state(doc: DocState, records: Records) -> list[str]:
    """What is so of a document: its review, its place in the totals, and anything that stands against it."""

    out = []
    if doc.fields:
        review = {True: "It is accepted", False: "It is not accepted yet",
                  None: "Some of its values are accepted and some are not"}[doc.accepted]
        placed = [v.counted for v in doc.values if v.number is not None]
        out.append(f"{review}." if doc.summary or not placed else f"{review}, and it counts toward the totals." if all(placed) else
                   f"{review}, and only some of its quantities count toward the totals." if any(placed) else
                   f"{review}, and it does not count toward the totals.")
    if doc.rejected:
        out.append(f"{counted(doc.rejected, 'of its values was', 'of its values were')} rejected.")
    if doc.aside:
        out.append("It is set aside.")
    if doc.flagged:
        out.append("A quality check flags it as a possible duplicate or overlap.")
    if records.months and (outside := doc.months - records.months):
        out.append(f"It has dates outside the reporting period: {stretch(outside)}.")
    if doc.read:
        out.append({"halted": "It can't be read.", "partly_read": "It was only partly read.", "not_read": "It has not been read yet.",
                    "split": "It was split into separate documents.", "stopped": "The latest read stopped. The values shown are from an earlier read.",
                    "again": "The latest read has not finished. The values shown are from an earlier read."}[doc.read])
    return out


def _field(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    file, wanted = plain(records.documents[base(ref)].name), name.casefold()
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
    if len(found) == 1:
        return Said(f"{label} in {file}: {lines[0]}.", sources)
    more = f" The first {MAX_MEMBERS} are listed." if len(found) > MAX_MEMBERS else ""
    return Said(listed(f"{label} in {file}, {len(found)} values.{more}", lines), sources)


def _frozen(row: dict[str, Any]) -> tuple[tuple[str, Any], ...]:
    return tuple((k, row[k]) for k in ("field", "value", "unit", "review_state", "record", "as_read", "ai_check", "ai_read", "ai_read_unit")
                 if isinstance(row.get(k), (str, int, float)))


def _read(value: Any, unit: Any) -> str:
    if unit and isinstance(value, (int, float)):
        return amount(value, plain(unit))
    return f"{plain(str(value).replace('_', ' '))}{f' {plain(unit)}' if unit else ''}"


def _value(row: dict[str, Any]) -> str:
    out = f"{_read(row.get('value', 'empty'), row.get('unit'))} ({_REVIEW.get(str(row['review_state']), 'not accepted yet')}"
    out += f"; read as {plain(row['as_read'])}" if row.get("as_read") else ""
    if row.get("ai_check") == "disagree" and "ai_read" in row:
        out += f"; a second reading by Sustentra's AI read {_read(row['ai_read'], row.get('ai_read_unit'))}"
    elif row.get("ai_check") == "agree":
        out += "; a second reading by Sustentra's AI read the same"
    return out + ")"


def _accepted_by(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    doc = records.documents[base(ref)]
    file = plain(doc.name)
    if not doc.fields or not any(doc.fields):
        return Said(f"{file} is not accepted yet." if doc.fields else f"The values read from {file} were rejected." if doc.rejected else f"No values were read from {file}, so there is nothing to accept.", [ref])
    part = "" if doc.accepted else "Some of its values are not accepted yet."
    who = (f"The accepted values of {file} were accepted or corrected by {plain(joined(doc.reviewers))}." if doc.reviewers else
           f"{file} has accepted values, and its record does not name who accepted them.")
    return Said(f"{who} {part}".strip(), [ref])


def _uploaded_by(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    doc = records.documents[base(ref)]
    return Said(f"{plain(doc.name)} is {'' if doc.by_client else 'not '}marked as uploaded by the client.", [ref])


# --- lists --------------------------------------------------------------------------------------------------------

def _noun(of: Listed, n: int) -> str:
    """What the list is of, narrowed as it was: "natural gas documents for Kent, January 2025"."""

    what = {"documents": "document", "requests": "request", "exclusions": "exclusion"}[of.what]
    fuel, site, when = of.of.get("fuel"), of.of.get("facility"), of.of.get("months")
    return (f"{f'{fuel} ' if fuel else ''}{what}{'' if n == 1 else 's'}{f' for {plain(site)}' if site else ''}"
            + (f", {stretch(when)}" if when else ""))


def _count_text(of: Listed) -> str:
    n, every, state = of.count, of.out_of, of.of.get("status")
    if of.what == "facilities":
        return f"The engagement has {counted(every, 'facility', 'facilities')}"
    if not every or not state:
        text = f"There {'is' if n == 1 else 'are'} {n or 'no'} {_noun(of, n)}"
    else:
        one, several, denied = _STATES[of.what][state]
        comma = "," if of.of.get("months") else ""
        text = (f"The one {_noun(of, 1)}{comma} {one if n else denied}" if every == 1 else
                f"All {n} {_noun(of, n)}{comma} {several}" if n == every else
                f"All {every} {_noun(of, every)}{comma} {_ALL[state]}" if not n and state in _ALL else
                f"{n or 'None'} of the {every} {_noun(of, every)}{comma} {several if n > 1 else one}")
    return text


def _unknown(of: Listed) -> str:
    return (f" Not counted here: {counted(of.unknown, 'document')} whose facility, fuel or month is not known." if of.unknown else "")


def _count(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what == "missing_months":
        return _gaps(ref, name, evidence, records)
    return Said(f"{_count_text(of)}.{_unknown(of)}", [ref])


def _list(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what == "missing_months":
        return _gaps(ref, name, evidence, records)
    if of.what == "facilities":
        site = of.of.get("facility")
        return Said(f"{plain(site)} is one of the engagement's {counted(of.out_of, 'facility', 'facilities')}." if site else
                    f"{_count_text(of)}{f': {plain(joined(records.sites))}' if records.sites else ''}.", [ref])
    if not of.count or of.count > MAX_MEMBERS:
        only = " That is too many to list here." if of.count else ""
        return Said(f"{_count_text(of)}.{only}{_unknown(of)}", [ref])
    items = []
    for member in _in_order(of):
        items.append((_member(member, of, records), member))
    said = Said(listed(f"{_count_text(of)}.{_unknown(of)}" if of.unknown else f"{_count_text(of)}:", [f"{text} [{member}]" for text, member in items]),
                [ref], also=[m for _, m in items])
    return said


def _in_order(of: Listed) -> list[str]:
    first: dict[str, tuple[str, str, str]] = {}
    for ref, v in of.values:
        first.setdefault(ref, (v.site, v.what, v.start))
    return sorted(of.members, key=lambda m: first.get(m, ("~", "", "")))


def _member(ref: str, of: Listed, records: Records) -> str:
    if doc := records.documents.get(ref):
        held = [v for r, v in of.values if r == ref]
        shows = "; ".join(_of(v) for v in held) if 0 < len(held) <= 3 and not doc.summary else f"{len(held)} quantities" if len(held) > 3 else ""
        state = ["a document the company prepared"] if doc.summary else []
        if doc.fields and not doc.accepted:
            state.append("not accepted yet" if doc.accepted is False else "partly accepted")
        state += ["set aside"] if doc.aside else []
        return f"{plain(doc.name)}{f': {shows}' if shows else ''}{f' ({joined(state)})' if state else ''}"
    if asked := records.requests.get(ref):
        return f"{_request_name(asked)}: {_status(asked)}"
    state_, text = records.exclusions[ref]
    return f"{quoted(plain(text))} ({'accepted' if state_ == 'accepted' else 'waiting for Accept'})"


def _gap(gap: Gap, records: Records) -> str:
    """The months without a bill of one facility and fuel, and the months with one."""

    as_worded = f"Quality check: {plain(gap.message)}"
    fuels = sorted(v for k, v in gap.tags if k == "fuel") or sorted(v for k, v in gap.tags if k == "category")
    if not gap.whole or len(fuels) != 1 or not gap.site:  # of one account or meter: as the quality check words it
        return as_worded
    shown = {m for doc in records.documents.values() if not doc.summary for v in doc.values
             if ask_records.fits(v, doc, gap.site, fuels[0], frozenset()) for m in v.months}
    have = records.months - gap.months
    there = ask_records.listing(records, "documents", facility=gap.site, fuel=fuels[0])
    if gap.months & shown or not have <= shown:  # a document the check does not count, or counts otherwise
        return as_worded
    return (f"No {fuels[0]} bill covers {stretch(gap.months, 'or')} at {plain(gap.site)}: {len(gap.months)} of the "
            f"{len(records.months)} months of the reporting period." + (f" Months with a bill: {stretch(have)}." if have else "")
            + _unknown(there[1] if not isinstance(there, str) else Listed("documents", 0, 0)))


def _gaps(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    gaps = [g for g in records.gaps if g.ref in of.members]
    return _gaps_said(ref, gaps, of, records)


def _gaps_said(ref: str, gaps: list[Gap], of: Listed, records: Records) -> Said:
    fuel, site, when = of.of.get("fuel"), of.of.get("facility"), of.of.get("months")
    if gaps:
        if len(gaps) > MAX_MEMBERS:
            return Said(f"{len(gaps)} quality checks name months without a bill. That is too many to list here.", [ref])
        if len(gaps) == 1:
            return Said(_gap(gaps[0], records), [ref, gaps[0].ref])
        return Said(listed("Months without a bill:", [f"{_gap(g, records)} [{g.ref}]" for g in gaps]), [ref], also=[g.ref for g in gaps])
    about = f"{f' of {fuel}' if fuel else ''}{f' at {plain(site)}' if site else ''}"
    text = f"The quality checks name no missing months{about}{f' in {stretch(when)}' if when else ''}."
    there = ask_records.listing(records, "documents", facility=str(site or ""), fuel=str(fuel or ""))
    if not isinstance(there, str) and not there[1].count:  # nothing is missing because nothing is there
        text += f" {_count_text(there[1])}.{_unknown(there[1])}"
    return Said(text, [ref])


def _energy(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what != "facilities":
        raise Unfit("energy is shown of a list of facilities.")
    sites = [s for s in records.sites if of.of.get("facility") in (None, s)]
    lines = []
    for site in sites:
        kinds: dict[str, int] = {}
        for doc in records.documents.values():
            for what in {v.what or "fuel not known" for v in doc.values if v.site == site and not doc.summary}:
                kinds[what] = kinds.get(what, 0) + 1
        lines.append(f"{plain(site)}: " + (", ".join(f"{plain(what)} ({counted(n, 'document')})" for what, n in sorted(kinds.items()))
                                           or "no document with a quantity"))
    loose = sum(1 for doc in records.documents.values() if not doc.summary and doc.values and any(not v.site for v in doc.values))
    return Said(listed("What the documents of each facility are of:", lines)
                + (f"\n\nNot counted here: {counted(loose, 'document')} whose facility is not known." if loose else ""), [ref])


def _names(refs: Iterable[str], records: Records) -> str:
    held = [plain(records.documents[r].name) for r in dict.fromkeys(refs)]
    return joined(held) if len(held) <= MAX_MEMBERS else counted(len(held), "document")


def _those(of: Listed, n: int) -> str:
    """What a sum or a comparison is of: a list narrowed to a state says so, as it is of those alone."""

    state = of.of.get("status")
    comma = "," if of.of.get("months") else ""
    return f"{_noun(of, n)}{f'{comma} that {_STATES['documents'][state][0 if n == 1 else 1]}' if state else ''}{comma}"


def _sum(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what != "documents" or not of.of.get("fuel"):
        raise Unfit("sum is shown of a list of documents of one fuel: call list_records with a fuel.")
    wanted = frozenset(of.of.get("months") or ())
    out = [r for r, _ in of.values if records.documents[r].aside or records.documents[r].flagged]
    counts = [(r, v) for r, v in of.values if r not in out]
    wide = [r for r, v in counts if wanted and not v.months <= wanted]
    inside = [(r, v) for r, v in counts if not wanted or v.months <= wanted]
    rows = ask_records.sums((v for _, v in inside), wanted)
    if not rows:
        raise Unfit("None of these documents has a quantity that can be added up for this. Show the list instead.")
    parts = [f"{Value(row['quantity'], row['unit']).shown}{' ' + row['flow'] if row.get('flow') else ''} {row['review']}{'' if row['review'] == 'accepted' else ' yet'}"
             for row in rows]
    text = f"The {_those(of, 2)} add up to {joined(parts)}." if len(of.members) > 1 else \
        f"The one {_those(of, 1)} gives {joined(parts)}."
    if out:
        text += f" Not added, as set aside or flagged as a possible duplicate or overlap: {_names(out, records)}."
    if wide:
        text += f" Not added, as they also cover other months: {_names(wide, records)}."
    if empty := [m for m in of.members if m not in {r for r, _ in of.values}]:
        text += f" No quantity was read from {_names(empty, records)}."
    if records.months and (early := [r for r, v in inside if v.months - records.months]):
        text += f" This includes dates outside the reporting period: {_names(early, records)}."
    if gone := wanted - {m for _, v in of.values for m in v.months}:
        text += f" {'None of them' if len(of.members) > 1 else 'It'} gives {'a' if len(of.members) > 1 else 'no'} quantity for {stretch(gone, 'or')}."
    return Said(text + _unknown(of), [ref])


def _extreme(high: bool) -> Callable[[str, str, Evidence, Records], Said]:
    def one(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
        of = evidence.lists[ref]
        word = "highest" if high else "lowest"
        if of.what == "missing_months" and high and of.members:
            gaps = [g for g in records.gaps if g.ref in of.members and g.whole and g.site]
            most = max((len(g.months) for g in gaps), default=0)
            top = [g for g in gaps if len(g.months) == most]
            if not top or len(top) > MAX_MEMBERS:
                raise Unfit("There is no one longest gap. Show the list instead.")
            return Said(listed("The most months without a bill:", [f"{_gap(g, records)} [{g.ref}]" for g in top]), [ref], also=[g.ref for g in top])
        fit = [(r, v) for r, v in of.values if len(v.months) == 1 and not v.covers and not records.documents[r].aside and not records.documents[r].flagged]
        if of.what != "documents" or not of.of.get("fuel") or len(fit) < 2 or len({(v.unit, v.flow) for _, v in fit}) > 1:
            raise Unfit(f"{word} is shown of a list of documents of one fuel and one unit with at least two monthly figures.")
        best = (max if high else min)(v.number or 0 for _, v in fit)
        top_ = [(r, v) for r, v in fit if v.number == best]
        text = f"Of the {len(fit)} figures dated within one month, in the {_those(of, 2).rstrip(',')}, the {word} is {joined(f'{_of(v)}, in {plain(records.documents[r].name)}' for r, v in top_)}."
        text += "".join(f" {plain(records.documents[r].name)} is not accepted yet." for r, v in top_ if not v.accepted)
        rest = [r for r, _ in of.values if r not in {x for x, _ in fit}]
        text += f" Not compared: {_names(rest, records)}." if rest else ""
        return Said(text + _unknown(of), [ref, *(r for r, _ in top_)])
    return one


# --- requests, exclusions, suggestions, setup ---------------------------------------------------------------------

def _request_name(asked: Asked) -> str:
    return f"Request{f' {asked.number}' if asked.number else ''}, {quoted(plain(asked.title))}"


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
    return Said(text + (f" It asks: {quoted(plain(asked.text))}" if asked.text else ""), [ref])


def _reply(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    said = _request(ref, name, evidence, records)
    if records.requests[ref].replies:
        said.text += " What the client wrote is not among the records read here."
    return said


def _exclusion(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    state, text = records.exclusions[ref]
    return Said(f"Exclusion on Methodology review: {quoted(plain(text), 1000)} It is {'accepted' if state == 'accepted' else 'waiting for Accept'}.", [ref])


def _suggestion(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    row = next((r for r in evidence.rows.get(ref, []) if r.get("suggested_value")), None)
    if row is None:
        raise Unfit(f"Sustentra's AI has no suggestion stored for {ref}.")
    state = {"accepted": "It is accepted", "edited": "A reviewer changed it", "rejected": "It is rejected"}.get(str(row.get("review_status")), "It is waiting for Accept")
    return Said(f"{plain(str(row['field']))}: Sustentra's AI suggested {quoted(plain(str(row['suggested_value'])))}. {state}.", [ref])


def _setup(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    key = name.casefold().replace(" ", "_")
    if key not in SETTINGS:
        raise Unfit(f"field must be one of: {', '.join(SETTINGS)}.")
    return Said(f"{SETTINGS[key]}: {plain(records.setup.get(key) or '') or 'not set'}.", [ref])


# --- totals, comparisons and what they wait on ---------------------------------------------------------------------

def _total(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    rows = evidence.rows.get(ref, [])
    row = next((r for r in rows if "data_point" in r), next((r for r in rows if "line_key" in r or "total_co2e_t" in r), None))
    figures = evidence.figures
    ours = figures.get(f"{ref}|recalculated") or figures.get(f"{ref}|total_co2e_t")
    theirs = figures.get(f"{ref}|reported") or figures.get(f"{ref}|reported_total_co2e_t")
    label = plain(str((row or {}).get("data_point") or evidence.refs[ref].label))
    if row is None and ours is None:
        raise Unfit(f"There is no total for {ref}.")
    row = row or {}
    status = row.get("status")
    if status == "not_in_scope":
        return Said(f"{label}: not in scope for this engagement.", [ref])
    if ours:
        text = f"{plain(ours.told)}: {ours.shown}."
    elif status == "no_evidence":
        text = f"{label}: no reviewed evidence, so there is no recalculated figure."
    else:
        text = f"{label}: not recalculated yet." + (f" {plain(str(row['message']))}" if row.get("message") else "")
    if used := figures.get(f"{ref}|activity_total"):
        text += f" Quantity: {used.shown}."
    if row.get("excluded_from_boundary"):
        text += " It is left out of the boundary, so it does not count toward the totals."
    if theirs:
        text += f" {plain(theirs.told)}: {theirs.shown}."
    elif "data_point" in row:
        text += " Reported by the company: not entered."
    if ours and theirs and "data_point" in row:
        gap = f", a difference of {amount(abs(percent(row['difference_pct'])), '%')}" if isinstance(row.get("difference_pct"), (int, float)) else ""
        text += f" {_higher(ours.value - theirs.value, 'The recalculated figure', 'The two figures')}{gap}."
        text += {"within_tolerance": " That is within the tolerance.", "exceeds_tolerance": " That exceeds the tolerance."}.get(str(status), "")
    return Said(text, [ref], ours.missing if ours else ())


def _higher(difference: Any, which: str, both: str) -> str:
    return f"{which} is {'higher' if difference > 0 else 'lower'}" if difference else f"{both} are the same"


def _worked_text(worked: Worked) -> str:
    parts = [f"{plain(told)}: {shown}." for told, shown in worked.parts]
    if worked.operation == "convert":
        told, shown = worked.parts[0]
        return f"{f'{plain(told)}: ' if told else ''}{shown} is {worked.result}."
    if worked.operation == "sum":
        return f"{' '.join(parts)} Together: {worked.result}."
    if worked.operation == "share":
        return f"{' '.join(parts)} The first is {worked.result} of the second."
    return " ".join(parts) + (f" The first is {'higher' if worked.sign > 0 else 'lower'} by {worked.result}." if worked.sign else " The two are the same.")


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
             if a != b and (len(refs) == 2 or g.side == "recalculated" != f.side) and ask_tools.refusal("difference", [f, g]) is None}
    same = [(a, b) for a, b in pairs.values() if evidence.figures[a].covers == evidence.figures[b].covers]
    found = same or list(pairs.values())
    if len(found) != 1:
        raise Unfit("These records have no one pair of figures to compare. Use calculate with operation difference, and show its result.")
    worked = ask_tools.worked("difference", [evidence.figures[n] for n in found[0]])
    text = _worked_text(worked)
    docs = [records.documents[base(r)] for r in refs if base(r) in records.documents and not records.documents[base(r)].summary]
    if len(docs) == 2 and len(docs[0].months) != len(docs[1].months):
        text += " They do not cover the same number of months."
    return Said(text + _reasons(worked, name), refs, worked.missing)


def _tolerance(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    row = next((r for r in evidence.rows.get(ref, []) if isinstance(r.get("tolerance_pct"), (int, float))), None)
    if row is None:
        raise Unfit("Read the totals with get_recalculation first.")
    return Said(f"The tolerance is ±{amount(percent(row['tolerance_pct']), '%')}.", [ref])


def _open(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    """What the totals wait on: values to review, months without a bill, and what Verification still needs."""

    row = next((r for r in evidence.rows.get(ref, []) if "needs_input_total" in r), None)
    if row is None:
        raise Unfit("Read the totals with get_recalculation (no query) first.")
    waiting = ask_records.listing(records, "documents", state="not_accepted")
    lines, also = [], []
    if not isinstance(waiting, str) and waiting[1].count:
        few = waiting[1].count <= MAX_MEMBERS
        lines.append(f"{_count_text(waiting[1])}{f': {_names(waiting[1].members, records)}' if few else ''}")
    if row.get("blocked"):
        lines.append(plain(str(row["blocked"])))
    items = [(r, found) for r in evidence.refs if r.startswith("calc:input:") for x in evidence.rows.get(r, [])[:1] if (found := x.get("message"))]
    for r, message in items[:MAX_OPEN]:
        lines.append(f"{plain(str(message))} [{r}]")
        also.append(r)
    if (rest := int(row["needs_input_total"]) - len(items[:MAX_OPEN])) > 0:
        lines.append(f"{counted(rest, 'more open item')} on Verification")
    if 0 < len(records.gaps) <= MAX_OPEN:
        for gap in records.gaps:
            lines.append(f"{_gap(gap, records)} [{gap.ref}]")
            also.append(gap.ref)
    elif records.gaps:
        lines.append(f"{len(records.gaps)} quality checks name months without a bill")
    if not lines:
        return Said("No document has values that are not accepted yet, the quality checks name no missing months and Verification needs no input.", [ref])
    return Said(listed("Still open:", lines), [ref], also=[r for r in also if r in evidence.refs])


def _item(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    if gap := next((g for g in records.gaps if g.ref == ref), None):
        return Said(_gap(gap, records), [ref])
    row = next(iter(evidence.rows.get(ref, [])), {})
    words = plain(str(row.get("message") or row.get("reason") or ""))
    if ref.startswith("calc:excluded:"):
        of = ", ".join(plain(str(row[k])) for k in ("file_name", "record") if row.get(k))
        text = f"Left out of the totals: {of}. {words}" if of else ""
    elif ref.startswith("calc:review:"):
        text = f"Waiting for review: {plain(str(row['record']))}." if row.get("record") else ""
    else:
        text = f"{'Needs input' if ref.startswith('calc:input:') else 'Quality check'}: {words}" if words else ""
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


def draft(ask: str, ref: str, facility: str, fuel: str, start: str, name: str, records: Records) -> Draft:
    """A request to the client, every word of it written here; raises ``Unfit``. It states no state and gives no deadline."""

    doc = records.documents.get(base(ref))
    if ask == "missing_bill":
        return _missing_bill(facility, fuel, start, records)
    if ask == "missing_document":
        kind = next((k for k in DOCUMENTS if k.casefold() == name.strip().casefold()), "")
        site = next((s for s in records.sites if s.casefold() == facility.strip().casefold()), "")
        if not kind or (facility.strip() and not site):
            raise Unfit(f"field must be one of: {', '.join(DOCUMENTS)}; and facility one of the engagement's, or empty.")
        if any(d.kind and d.kind == DOCUMENTS[kind] and (not site or not d.sites or site in d.sites) for d in records.documents.values()):
            raise Unfit("A document of that type is already here. Do not ask for it.")
        return Draft(kind, f"Please send the {kind[0].lower()}{kind[1:]}{f' for {plain(site)}' if site else ''}.", "missing_document")
    if doc is None:
        raise Unfit("Name the document the request is about in ref.")
    file = plain(doc.name)
    if ask == "better_copy":
        if doc.read not in ("halted", "stopped", "partly_read"):
            raise Unfit(f"{file} was read, so there is no better copy to ask for.")
        return Draft(f"A readable copy of {file}", f"We could not read {'all of ' if doc.read == 'partly_read' else ''}{file}. Please send a readable copy.", "replace_document")
    if ask == "confirm_figure":
        held = [v for v in doc.values if v.number is not None]
        if len(held) != 1 and not doc.summary or not held or len(held) > MAX_MEMBERS:
            raise Unfit(f"{file} has no one figure to confirm.")
        figures = [f"{v.shown} for {ask_records.stated_of(v.covers)}" if v.covers else _of(v) for v in held]
        return Draft(f"Figures in {file}" if len(held) > 1 else f"Figure in {file}", f"Please confirm what {file} gives: {joined(figures)}.", "confirm_or_restate")
    raise Unfit(f"ask must be one of: {', '.join(ASKS)}.")


ASKS = ("missing_bill", "missing_document", "better_copy", "confirm_figure")
DOCUMENTS = {"Refrigerant service log": "CT-S1-REFRSVC", "List of company vehicles": "", "Facility list": "CT-GHG-FACSRCLIST",
             "Organizational boundary statement": "CT-GHG-ORGBOUND", "Inventory methodology statement": "CT-S1-METHODDOC",
             "Emission factor source list": "CT-S1-EFREF", "Prior-year inventory or report": "CT-GHG-BASEYEAR",
             "Inventory workbook": "CT-GHG-WORKBOOK"}  # what may be asked for, and its document type


def _missing_bill(facility: str, fuel: str, start: str, records: Records) -> Draft:
    there = ask_records.listing(records, "documents", facility=facility.strip(), fuel=fuel.strip())
    if not facility.strip() or not fuel.strip() or isinstance(there, str):
        raise Unfit(there if isinstance(there, str) else "Give the facility and the fuel of the bill.")
    of = there[1].of
    first, _, last = start.strip().partition("..")
    wanted = ask_records.months_between(first, last or first) if start.strip() else frozenset(
        m for g in records.gaps if g.whole and g.site == of["facility"] and ask_records.is_of(g.tags, str(of["fuel"])) for m in g.months)
    if not wanted or not wanted <= records.months:
        raise Unfit("Ask for months of the reporting period that have no bill.")
    if any(ask_records.fits(v, doc, str(of["facility"]), str(of["fuel"]), wanted) is not False
           for doc in records.documents.values() if not doc.summary for v in doc.values):
        raise Unfit("A bill for that is already here, or one whose facility, fuel or month is not known may be it. Do not ask for it.")
    bills = "bill" if len(wanted) == 1 else "bills"
    when = stretch(wanted)
    return Draft(f"{str(of['fuel'])[0].upper()}{str(of['fuel'])[1:]} {bills} for {plain(str(of['facility']))}, {when}",
                 f"Please send the {of['fuel']} {bills} for {plain(str(of['facility']))} for {when}.", "missing_document")

