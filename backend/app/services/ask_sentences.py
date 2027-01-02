"""The sentences of an Ask Sustentra answer. No I/O.

The model names records and which fact of them it wants (``write``); every word of the answer is written here, from the
records as the server holds them (``ask_records.Records``) and from what this question's lookups returned
(``Evidence.rows``, ``figures``, ``worked``). A pick that is unknown, empty or does not fit its record is no sentence but the
reason why (``Unfit``). Each sentence form is new wording on a screen: change one only with the owner's agreement.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from backend.app.services import ask_fuels, ask_records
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
        "accepted": ("is accepted", "are accepted", "is not accepted in full"),
        "not_accepted": ("has values still to be accepted", "have values still to be accepted", "has no values still to be accepted"),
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
_ALL = {"not_in_totals": "count toward the totals", "not_read": "are read in full"}  # none of a "no": said as all of its opposite


@dataclass
class Said:
    """One fact as it is shown, its sources and what its figures still lack."""

    text: str  # a sentence or a few; a list is a heading and "- " lines, each with its source written in
    refs: list[str]
    missing: tuple[str, ...] = ()
    also: list[str] = field(default_factory=list)  # the sources written into its list lines
    apart: tuple[tuple[str, str], ...] = ()  # documents (name, why) that may belong in it and are not counted
    inside: frozenset[str] = frozenset()  # the names of the documents that are counted in it
    covers: tuple[dict[str, Any], ...] = ()  # what each list behind it was narrowed to


class Unfit(Exception):
    """Why a pick gives no sentence, for the model."""


class NoDraft(Unfit):
    """Why no request is drafted, in a sentence the auditor sees."""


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
        return [_compare(refs, name, evidence, records)]
    out: list[Said] = []
    for ref in refs:
        kind = _kind(ref, evidence, records)
        how = _WRITERS[kind].get(show)
        if how is None:
            raise Unfit(f"show \"{show}\" does not fit {ref}. Use one of: {', '.join(_WRITERS[kind])}"
                        + (", compare." if kind in ("document", "total") else "."))
        said = how(ref, name, evidence, records)
        if ref in evidence.lists:
            said.covers = (evidence.lists[ref].covers,)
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
    where = f" for {quoted(v.site, 120)}" if v.site else ", company-wide" if v.wide else ", facility not known"
    return f"{v.shown}{what}{f' {v.flow}' if v.flow else ''}{where}, {_when(v)}"


def _words(text: Any) -> str:
    """A whole message of the product's or of a record, quoted, with its own full stop or ours."""

    shown = quoted(text)
    return shown if shown[-2:-1] in ".?!…" else f"{shown}."


def _document(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    doc = records.documents[base(ref)]
    file, held = _file(doc), [v for v in doc.values if v.number is not None]
    gone = [v for v in doc.dropped if v.number is not None]
    lines: list[str] = []
    if doc.summary:
        stated = [f"{v.shown} for {ask_records.stated_of(v.covers)}" for v in held if v.covers]
        text = (f"{file} is a document the company prepared. "
                + (f"It states {joined(stated)}. " if stated else "No total was read from it. ")
                + "Its figures are for comparison only and do not count toward the totals.")
    elif not held and gone:
        what = joined(_of(v) for v in gone) if len(gone) <= MAX_NAMED else counted(len(gone), "quantity", "quantities")
        text = f"{file} shows {what}. {'This quantity was' if len(gone) == 1 else 'These quantities were'} rejected, so the document does not count toward the totals."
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
    if doc.fields and not doc.refused:
        review = {True: "It is accepted", False: "It is not accepted yet",
                  None: "Some of its values are accepted and some are not"}[doc.accepted]
        placed = [v.counted for v in doc.values if v.number is not None]
        so = "and it" if doc.accepted or not any(placed) else "but it"
        out.append(f"{review}." if doc.summary or not placed else f"{review}, {so} counts toward the totals." if all(placed) else
                   f"{review}, and only some of its quantities count toward the totals." if any(placed) else
                   f"{review}, {'but' if doc.accepted else 'and'} it does not count toward the totals.")
    if doc.rejected and not doc.refused:
        which = f": {joined(_of(v) for v in doc.dropped)}" if 0 < len(doc.dropped) <= MAX_NAMED else ""
        out.append(f"{counted(doc.rejected, 'of its values was', 'of its values were')} rejected{which}.")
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
    who = (f"The accepted values of {file} were accepted or corrected by {named(doc.reviewers)}." if doc.reviewers else
           f"{file} has accepted values, and its record does not name who accepted them.")
    return Said(f"{who} {part}".strip(), [ref])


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


def _count_text(of: Listed) -> str:
    n, every, state = of.count, of.out_of, of.of.get("status")
    if of.what == "facilities":
        return f"The engagement has {counted(every, 'facility', 'facilities')}"
    if not every or not state:
        return f"There {'is' if n == 1 else 'are'} {n or 'no'} {_noun(of, n)}"
    if state == "not_replied" and not n:
        return "No request that was sent is still without a reply from the client"
    one, several, denied = _STATES[of.what][state]
    comma = "," if of.of.get("months") else ""
    return (f"The one {_noun(of, 1)}{comma} {one if n else denied}" if every == 1 else
            f"All {n} {_noun(of, n)}{comma} {several}" if n == every else
            f"All {every} {_noun(of, every)}{comma} {_ALL[state]}" if not n and state in _ALL else
            f"{n or 'None'} of the {every} {_noun(of, every)}{comma} {several if n > 1 else one}")


def _names(refs: Iterable[str], records: Records) -> str:
    held = [records.documents[r].name for r in dict.fromkeys(refs)]
    return named(held) if len(held) <= MAX_NAMED else counted(len(held), "document")


def _kept_out(of: Listed, records: Records, every: bool = True) -> str:
    """What of a count is here but in no figure: documents set aside, and documents whose quantities were rejected. Not
    ``every``: only those that are not in the state the list was narrowed to."""

    held = {r: records.documents[r] for r in (*(of.members if of.what == "documents" and every else ()), *dict(of.others))}
    state, out = of.of.get("status"), ""
    if (aside := [r for r, doc in held.items() if doc.aside]) and state != "set_aside":
        out += f" Set aside: {_names(aside, records)}."
    if (gone := [r for r, doc in held.items() if doc.refused]) and state != "rejected":
        out += f" Rejected: {_names(gone, records)}."
    if of.what == "requests" and state in ("closed", "not_replied"):
        rest = [("withdrawn", "withdrawn"), *([("draft", "not sent yet")] if state == "not_replied" else [])]
        found = [f"{n} {word}" for key, word in rest if (n := sum(key in r.states for r in records.requests.values()))]
        out += f" Apart from these, {joined(found)}." if found else ""
    return out


def _apart(of: Listed, records: Records) -> tuple[tuple[str, str], ...]:
    return tuple((records.documents[r].name, why) for r, why in of.unknown)


def _inside(of: Listed, records: Records) -> frozenset[str]:
    return frozenset(records.documents[r].name for r in of.members if r in records.documents)


def not_counted(apart: Sequence[tuple[str, str]], where: str = "here") -> str:
    """The documents that may belong in what was counted, and why they are not: named when they are few."""

    held = dict(apart)
    if not held:
        return ""
    if len(held) > MAX_NAMED:
        whys: dict[str, int] = {}
        for why in held.values():
            whys[why] = whys.get(why, 0) + 1
        return f"Not counted {where}: {len(held)} documents that may belong there ({', '.join(f'{n} {why}' for why, n in whys.items())})."
    return (f"Not counted {where}, though {'it' if len(held) == 1 else 'they'} may belong there: "
            f"{joined(f'{quoted(name, 120)} ({why})' for name, why in held.items())}.")


def _count(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what == "missing_months":
        return _gaps(ref, name, evidence, records)
    return Said(f"{_count_text(of)}.{_kept_out(of, records)}", [ref], apart=_apart(of, records), inside=_inside(of, records))


def _list(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what == "missing_months":
        return _gaps(ref, name, evidence, records)
    if of.what == "facilities":
        site = of.of.get("facility")
        return Said(f"{quoted(site, 120)} is one of the engagement's {counted(of.out_of, 'facility', 'facilities')}." if site else
                    f"{_count_text(of)}{f': {named(records.sites)}' if records.sites else ''}.", [ref])
    apart, inside = _apart(of, records), _inside(of, records)
    if not of.count or of.count > MAX_MEMBERS:
        only = " That is too many to list here." if of.count else ""
        return Said(f"{_count_text(of)}.{only}{_kept_out(of, records)}", [ref], apart=apart, inside=inside)
    members = _in_order(of)
    rest = _kept_out(of, records, every=False)  # of a document that is listed, its own line says it
    return Said(listed(f"{_count_text(of)}{f'.{rest}' if rest else ':'}", [f"{_member(m, of, records)} [{m}]" for m in members]),
                [ref], also=members, apart=apart, inside=inside)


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
    out += ["flagged as a possible duplicate or overlap"] if doc.flagged else []
    return out + {"halted": ["can't be read"], "not_read": ["not read yet"], "partly_read": ["only partly read"], "split": ["split into separate documents"],
                  "stopped": ["the latest read stopped"], "again": ["the latest read has not finished"]}.get(doc.read, [])


def _member(ref: str, of: Listed, records: Records) -> str:
    if doc := records.documents.get(ref):
        held = [v for r, v in of.values if r == ref]
        shows = ("" if doc.summary or not held else "; ".join(_of(v) + (" (rejected)" if v.rejected and not doc.refused else "") for v in held)
                 if len(held) <= 3 else f"{len(held)} quantities")
        marks = _marks(doc)
        return f"{_file(doc)}{f': {shows}' if shows else ''}{f' ({joined(marks)})' if marks else ''}"
    if asked := records.requests.get(ref):
        return f"{_request_name(asked)}: {_status(asked)}"
    state_, text = records.exclusions[ref]
    return f"{quoted(text)} ({'accepted' if state_ == 'accepted' else 'waiting for Accept'})"


# --- months without a bill ------------------------------------------------------------------------------------------

UNPLACED = "Facility not known"  # a quality check's own name for the bills of no facility


def _gap(gap: Gap, records: Records) -> tuple[str, tuple[tuple[str, str], ...]]:
    """The months without a bill of one facility and fuel, the months with one, and any bill that is here for one of them
    but in no figure; and the documents that may be it."""

    as_worded = f"Quality check: {_words(gap.message)}"
    fuels = sorted(v for k, v in gap.tags if k == "fuel") or sorted(v for k, v in gap.tags if k == "category")
    if not gap.whole or len(fuels) != 1 or gap.site not in (*records.sites, UNPLACED):  # of one account or meter: as the check words it
        return as_worded, ()
    site = "" if gap.site == UNPLACED else gap.site
    shown: set[str] = set()
    kept: list[str] = []
    for doc in records.documents.values():
        for v in () if doc.summary else ask_records.held_by(doc):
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
    total = f"{len(gap.months)} of the {len(records.months)} months of the reporting period"
    text = (f"No {fuels[0]} bill covers {stretch(gap.months, 'or')} at {quoted(site, 120)}: {total}." if site else
            f"Of the {fuels[0]} bills whose facility is not known, none covers {stretch(gap.months, 'or')}: {total}.")
    text += f" Months with a bill: {stretch(have)}." if have else ""
    text += f" Here but not counted: {joined(kept) if len(kept) <= MAX_NAMED else f'{len(kept)} bills that are rejected or set aside'}." if kept else ""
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
    other = 0
    if most:  # a check of one account or meter is not compared with one of a whole facility
        whole = [g for g in gaps if g.whole and g.site in records.sites]
        top = max((len(g.months) for g in whole), default=0)
        other, gaps = len(gaps) - len(whole), [g for g in whole if len(g.months) == top]
        if not gaps:
            raise Unfit("There is no one longest gap. Show the list instead.")
    if len(gaps) > MAX_MEMBERS:
        return Said(f"{len(gaps)} quality checks name months without a bill {_looked_for(of)}. That is too many to list here.", [ref])
    if gaps:
        told = [_gap(g, records) for g in gaps]
        heading = f"{'The most months' if most else 'Months'} without a bill {_looked_for(of)}:"
        out = Said(listed(heading, [f"{text} [{g.ref}]" for (text, _), g in zip(told, gaps, strict=True)]), [ref], also=[g.ref for g in gaps],
                   apart=tuple(dict.fromkeys(x for _, apart in told for x in apart)))
        out.text += f"\n\nNot compared: {counted(other, 'quality check')} of a single account, meter or unknown facility." if other else ""
        return out
    fuel, site, when = (of.of.get(k) for k in ("fuel", "facility", "months"))
    there = ask_records.listing(records, "documents", facility=str(site or ""), fuel=str(fuel or ""))
    about = f"{f' of {fuel}' if fuel else ''}{f' at {quoted(site, 120)}' if site else ''}"
    if not isinstance(there, str) and (fuel or site) and not there[1].count:  # nothing is missing because nothing is there
        return Said(f"{_count_text(there[1])}, so no quality check looks for missing months{about}.", [ref], apart=_apart(there[1], records))
    return Said(f"The quality checks name no missing months{about}{f' in {stretch(when)}' if when else ''}.", [ref])


def _energy(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what != "facilities":
        raise Unfit("energy is shown of a list of facilities.")
    lines, apart, inside = [], dict[str, str](), set[str]()
    for site in (s for s in records.sites if of.of.get("facility") in (None, s)):
        there = ask_records.listing(records, "documents", facility=site)
        if isinstance(there, str):
            continue
        kinds: dict[str, set[str]] = {}
        for r in there[1].members:
            doc = records.documents[r]
            for what in {v.what for v in ask_records.held_by(doc) if v.site == site} or {""}:
                kinds.setdefault(ask_fuels.in_words(plain(what)) or "fuel not known", set()).add(r)
        lines.append(f"{quoted(site, 120)}: " + (", ".join(f"{what} ({counted(len(refs), 'document')})" for what, refs in sorted(kinds.items()))
                                                 or "no documents") + (f".{kept}" if (kept := _kept_out(there[1], records)) else ""))
        apart |= dict(_apart(there[1], records))
        inside |= _inside(there[1], records)
    return Said(listed("What the documents of each facility are of:", lines), [ref], apart=tuple(apart.items()), inside=frozenset(inside))


# --- sums, the highest and the lowest --------------------------------------------------------------------------------

def _those(of: Listed, n: int) -> str:
    """What a sum or a comparison is of: a list narrowed to a state says so, as it is of those alone."""

    state = of.of.get("status")
    comma = "," if of.of.get("months") else ""
    return f"{_noun(of, n)}{f'{comma} that {_STATES['documents'][state][0 if n == 1 else 1]}' if state else ''}"


Left = tuple[str, Value | None, str]  # a quantity left out of a figure: its document, the quantity, and why


def _why_out(ref: str, v: Value | None, months: frozenset[str], records: Records) -> str:
    """Why a quantity is in no figure of its list; "" when it is in."""

    doc = records.documents[ref]
    return ("no quantity read" if v is None or v.number is None or not v.unit else "rejected" if v.rejected else "set aside" if doc.aside else
            "flagged as a possible duplicate or overlap" if doc.flagged else "covering other months too" if months and not v.months <= months else "")


def _sorted_out(of: Listed, records: Records) -> tuple[list[tuple[str, Value]], list[Left]]:
    """The quantities of a list that a figure may be made of, and every other one with the reason."""

    wanted = frozenset(of.of.get("months") or ())
    used, left = list[tuple[str, Value]](), list[Left]()
    for ref, v in of.values:
        why = _why_out(ref, v, wanted, records)
        if why:
            left.append((ref, v, why))
        else:
            used.append((ref, v))
    read = {r for r, _ in of.values}
    left += [(r, None, "no quantity read") for r in of.members if r not in read]
    state = of.of.get("status")
    for ref, other in of.others:  # alike, but not in the state the list was narrowed to
        doc = records.documents[ref]
        review = {"accepted": "partly accepted" if doc.accepted is None else "not accepted yet", "not_accepted": "accepted",
                  "in_totals": "not accepted yet" if doc.accepted is False else "not in the totals", "not_in_totals": "in the totals"}
        left.append((ref, other, _why_out(ref, other, wanted, records) or review.get(str(state)) or _STATES["documents"][str(state)][2].removeprefix("is ").replace("has no", "with no")))
    return used, left


def _left_out(left: Sequence[Left], word: str, records: Records) -> str:
    if not left:
        return ""
    if len(left) > MAX_NAMED:
        whys: dict[str, int] = {}
        for _, _, why in left:
            whys[why] = whys.get(why, 0) + 1
        return f" Not {word}: {len(left)} quantities ({', '.join(f'{n} {why}' for why, n in whys.items())})."
    return " Not " + word + ": " + joined(
        f"{_file(records.documents[r])} ({f'{v.shown}, ' if v is not None and v.number is not None else ''}{f'{_when(v)}; ' if v is not None and v.months else ''}{why})" for r, v, why in left) + "."


def _without(of: Listed, records: Records) -> str:
    """The months for which a list has no dated quantity, facility by facility."""

    wanted = frozenset(of.of.get("months") or records.months)
    values = [v for _, v in (*of.values, *of.others) if v is not None]
    sites = [s for s in records.sites if s == of.of.get("facility") or (not of.of.get("facility") and any(v.site == s for v in values))]
    gone = [(s, wanted - {m for v in values if v.site == s for m in v.months}) for s in sites]
    gone = [(s, months) for s, months in gone if months]
    if len(gone) > MAX_NAMED:
        return f" {len(gone)} facilities have no dated quantity for one or more of these months."
    at = not of.of.get("facility")
    return f" No dated quantity for {joined(f'{stretch(months, 'or')}{f' at {quoted(s, 120)}' if at else ''}' for s, months in gone)}." if gone else ""


def _converted(used: Sequence[tuple[str, Value]], unit: str, records: Records) -> str:
    """Each quantity that was read in another unit, as it was added."""

    other = [(r, v, number) for r, v in used if v.unit and (number := in_unit(v.number or Decimal(0), v.unit, unit)) is not None
             and number != v.number]
    if len(other) > MAX_NAMED:
        return f" Converted to {unit}: {len(other)} quantities."
    return "".join(f" {_file(records.documents[r])} gives {v.shown}, which is {Value(number, unit).shown}." for r, v, number in other)


def _sum(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    of = evidence.lists[ref]
    if of.what != "documents" or not of.of.get("fuel"):
        raise Unfit("sum is shown of a list of documents of one fuel: call list_records with a fuel.")
    apart, inside = _apart(of, records), _inside(of, records)
    if not of.out_of:
        return Said(f"{_count_text(of)}.", [ref], apart=apart)
    if of.of.get("status") and not of.count:
        return Said(f"{_count_text(of)}.{_kept_out(of, records)}", [ref], apart=apart, inside=inside)
    wanted = frozenset(of.of.get("months") or ())
    used, left = _sorted_out(of, records)
    rows = ask_records.sums((v for _, v in used), wanted)
    comma = "," if of.of.get("months") else ""
    if rows:
        parts = [f"{Value(row['quantity'], row['unit']).shown}{' ' + row['flow'] if row.get('flow') else ''} "
                 f"{'accepted' if row['review'] == 'accepted' else 'not accepted yet'}" for row in rows]
        docs = len({r for r, _ in used})  # what the rest are is said below, each with its reason
        which = f"{docs} of the {of.count} {_those(of, 2)}" if docs < of.count else f"The {_those(of, of.count)}"
        text = f"{which}{comma} {'add up to' if docs > 1 else 'gives'} {joined(parts)}."
        text += "".join(_converted([x for x in used if x[1].unit != unit], unit, records) for unit in dict.fromkeys(str(row["unit"]) for row in rows))
    else:
        text = f"None of the {of.count} {_those(of, 2)}{comma} can be added up." if of.count > 1 else f"The {_those(of, 1)}{comma} cannot be added up."
    text += _left_out(left, "added", records)
    if not wanted and (undated := [r for r, v in used if not v.months]):
        text += f" Added with no dates given: {_names(undated, records)}."
    if not of.of.get("facility") and (loose := [r for r, v in used if not v.site and not v.wide]):
        text += f" Added with no facility known: {_names(loose, records)}."
    if records.months and (early := [r for r, v in used if v.months - records.months]):
        text += f" Added with dates outside the reporting period: {_names(early, records)}."
    return Said(text + _without(of, records), [ref], apart=apart, inside=inside)


def _extreme(high: bool) -> Callable[[str, str, Evidence, Records], Said]:
    def one(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
        of = evidence.lists[ref]
        word = "highest" if high else "lowest"
        if of.what == "missing_months" and high and of.members:
            return _gaps(ref, name, evidence, records, most=True)
        if of.what != "documents" or not of.of.get("fuel"):
            raise Unfit(f"{word} is shown of a list of documents of one fuel.")
        apart, inside = _apart(of, records), _inside(of, records)
        if not of.out_of:
            return Said(f"{_count_text(of)}.", [ref], apart=apart)
        if of.of.get("status") and not of.count:
            return Said(f"{_count_text(of)}.{_kept_out(of, records)}", [ref], apart=apart, inside=inside)
        used, left = _sorted_out(of, records)
        comma = "," if of.of.get("months") else ""
        units = ask_records.common_unit(v for _, v in used)
        fit = [(r, v) for r, v in used if len(v.months) == 1]
        left += [(r, v, "of more than one month" if v.months else "no dates given") for r, v in used if len(v.months) != 1]
        if len({(units[v.unit], v.flow) for _, v in fit}) > 1:
            raise Unfit("These figures are in units that cannot be compared. Show the list instead.")
        rest = _left_out(left, "compared", records) + _without(of, records)
        if not fit:
            return Said(f"None of the {_those(of, 2)}{comma} has a figure of one month that can be compared.{rest}", [ref], apart=apart, inside=inside)
        size = {id(v): in_unit(v.number or Decimal(0), v.unit, units[v.unit]) or Decimal(0) for _, v in fit}
        best = (max if high else min)(size.values())
        top = [(r, v) for r, v in fit if size[id(v)] == best]
        shown = joined(f"{_of(v)}, in {_file(records.documents[r])}" for r, v in top)
        text = (f"The {word} of the {len(fit)} figures dated within one month, in the {_those(of, 2)}, is {shown}." if len(fit) > 1 else
                f"Only one figure of the {_those(of, 2)}{comma} can be compared: {shown}.")
        text += "".join(f" {_file(records.documents[r])} is not accepted yet." for r, v in top if not v.accepted)
        return Said(text + rest, [ref, *(r for r, _ in top)], apart=apart, inside=inside)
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
    for doc in docs:
        marks = [m for m in _marks(doc) if m not in ("not accepted yet", "partly accepted")]
        text += f" {_file(doc)}: {joined(marks)}." if marks else ""
    return Said(text + _reasons(worked, name), refs, worked.missing)


def _tolerance(ref: str, name: str, evidence: Evidence, records: Records) -> Said:
    row = next((r for r in evidence.rows.get(ref, []) if isinstance(r.get("tolerance_pct"), (int, float))), None)
    if row is None:
        raise Unfit("Read the totals with get_recalculation first.")
    threshold = records.setup.get("materiality") or ()
    return Said(f"Verification compares reported and recalculated totals with a tolerance of ±{amount(percent(row['tolerance_pct']), '%')}. This is not the materiality "
                f"threshold, which is {named(threshold) if threshold else 'not set'} in Engagement setup.", [ref])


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
    for state in ("not_accepted", "not_read", "possible_duplicate"):
        found = ask_records.listing(records, "documents", state=state)
        if not isinstance(found, str) and found[1].count:
            lines.append(f"{_count_text(found[1])}{f': {_names(found[1].members, records)}' if found[1].count <= MAX_NAMED else ''}.")
    if row.get("blocked"):
        lines.append(f"Verification says: {_words(row['blocked'])}")
    if total := int(row["needs_input_total"]):
        kinds = {str(k.get("kind")): int(k.get("count") or 0) for k in row.get("needs_input") or [] if isinstance(k, dict)}
        words: dict[str, int] = {}
        for kind, n in kinds.items():
            word = next((w for start, w in _NEEDS if kind.startswith(start)), "something else")
            words[word] = words.get(word, 0) + n
        about = f": {', '.join(f'{n} about {word}' for word, n in words.items())}" if sum(words.values()) == total else ""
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
            lines.append(f"{counted(len(asked), 'request')} {one if len(asked) == 1 else several}{f': {joined(_request_name(r) for r in asked)}' if len(asked) <= 3 else ''}.")
    waiting = sum(state != "accepted" for state, _ in records.exclusions.values())
    if waiting:
        lines.append(f"{counted(waiting, 'exclusion')} on Methodology review {'is' if waiting == 1 else 'are'} waiting for Accept.")
    if not lines:
        return Said("Nothing is open: every document is read and accepted, no quality check names missing months or possible duplicates, Verification needs no "
                    "input, no request is waiting and no exclusion is waiting for Accept.", [ref])
    lines = [line if len(line) <= MAX_ROOM else f"{line.split(':', 1)[0]}." for line in lines]
    return Said(listed("Still open:", lines), [ref])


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


def draft(ask: str, ref: str, facility: str, fuel: str, start: str, name: str, records: Records) -> Draft:
    """A request to the client, every word of it written here; raises ``Unfit``. It states no state and gives no deadline."""

    if records.archived:
        raise NoDraft("This engagement is archived.")
    doc = records.documents.get(base(ref))
    if ask == "missing_bill":
        return _missing_bill(facility, fuel, start, records)
    if ask == "missing_document":
        kind = next((k for k in DOCUMENTS if k.casefold() == name.strip().casefold()), "")
        site = next((s for s in records.sites if s.casefold() == facility.strip().casefold()), "")
        if not kind or (facility.strip() and not site):
            raise Unfit(f"field must be one of: {', '.join(DOCUMENTS)}; and facility one of the engagement's, or empty.")
        _not_here([(d, "") for d in records.documents.values()
                   if (d.kind and d.kind == DOCUMENTS[kind] and (not site or not d.sites or site in d.sites))],
                  [(d, _unread(d)) for d in records.documents.values() if not d.kind and _unread(d)])
        return Draft(kind, f"Please send the {kind[0].lower()}{kind[1:]}{f' for {quoted(site, 120)}' if site else ''}.", "missing_document")
    if doc is None:
        raise Unfit("Name the document the request is about in ref.")
    file = _file(doc)
    if doc.aside:
        raise NoDraft(f"{file} is set aside.")
    if ask == "better_copy":
        if doc.read not in ("halted", "stopped", "partly_read"):
            raise NoDraft(f"{file} {'has not been read yet' if doc.read in ('not_read', 'again') else 'was read'}.")
        return Draft(f"A readable copy of {file}", f"We could not read {'all of ' if doc.read == 'partly_read' else ''}{file}. Please send a readable copy.", "replace_document")
    if ask == "confirm_figure":
        held = [v for v in doc.values if v.number is not None]
        if doc.refused:
            raise NoDraft(f"The quantity in {file} was rejected.")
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


def _unread(doc: DocState) -> str:
    return ("can't be read" if doc.read == "halted" else "not read yet") if doc.unread else ""


def _not_here(here: Sequence[tuple[DocState, str]], maybe: Sequence[tuple[DocState, str]]) -> None:
    """Never ask for what is already here, whatever its state, nor for what a document that is here may be."""

    def told(found: Sequence[tuple[DocState, str]]) -> str:
        if len(found) > MAX_NAMED:
            return counted(len(found), "document")
        return joined(f"{_file(d)}{f' ({marks})' if (marks := why or joined(_marks(d))) else ''}" for d, why in found)

    if here:
        raise NoDraft(f"Already here: {told(here)}.")
    if maybe:
        raise NoDraft(f"This may already be here: {told(maybe)}.")


def _missing_bill(facility: str, fuel: str, start: str, records: Records) -> Draft:
    there = ask_records.listing(records, "documents", facility=facility.strip(), fuel=fuel.strip())
    if not facility.strip() or not fuel.strip() or isinstance(there, str):
        raise Unfit(there if isinstance(there, str) else "Give the facility and the fuel of the bill.")
    site, what = str(there[1].of["facility"]), str(there[1].of["fuel"])
    if not there[1].count:
        raise NoDraft(f"No record shows {what} at {quoted(site, 120)}.")
    first, _, last = start.strip().partition("..")
    wanted = ask_records.months_between(first, last or first) if start.strip() else frozenset(
        m for g in records.gaps if g.whole and g.site == site and ask_records.is_of(g.tags, what) for m in g.months)
    if not wanted or not wanted <= records.months:
        raise Unfit("Ask for months of the reporting period that have no bill.")
    documents = [d for d in records.documents.values() if not d.summary]
    _not_here([(d, "") for d in documents if any(ask_records.fits(v, d, site, what, wanted) for v in ask_records.held_by(d))],
              [(d, why) for d in documents if (why := ask_records.unsure(d, site, what, wanted))])
    bills = "bill" if len(wanted) == 1 else "bills"
    when = stretch(wanted)
    return Draft(f"{what[0].upper()}{what[1:]} {bills} for {quoted(site, 120)}, {when}",
                 f"Please send the {what} {bills} for {quoted(site, 120)} for {when}.", "missing_document")
