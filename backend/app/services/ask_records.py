"""The engagement's records as Ask Sustentra's sentences are written from, and the lists the server counts. No I/O.

``Records`` is read from the engagement itself (``ask_tools.records``), not from what a lookup happened to return. A
count, "all", "none" or "the only one" comes from ``listing``: the server goes through the complete list and says how many
match, out of how many, and which.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from backend.app.services import ask_fuels, ask_words
from backend.app.services.ask_claims import Tags, year_month

CLOSED = frozenset({"closed", "resolved", "withdrawn"})
WHAT = ("documents", "requests", "missing_months", "facilities", "exclusions")
STATES: dict[str, tuple[str, ...]] = {
    "documents": ("accepted", "not_accepted", "in_totals", "not_in_totals", "set_aside", "rejected", "not_read",
                  "possible_duplicate", "out_of_period", "from_the_client"),
    "requests": ("open", "draft", "awaiting_client", "awaiting_review", "closed", "withdrawn", "replied", "not_replied"),
    "exclusions": ("accepted", "not_accepted"),
}


@dataclass(frozen=True)
class Value:
    """One quantity a document holds."""

    number: Decimal | None
    unit: str = ""
    accepted: bool = False
    counted: bool = False  # in the totals
    start: str = ""  # its service period, "2025-01-01"; "" when it gives none
    end: str = ""
    site: str = ""
    what: str = ""  # the fuel, energy or refrigerant: "natural gas"
    flow: str = ""  # of a refrigerant: "added" | "recovered"
    covers: str = ""  # of a total a company's document states: its key, "scope1_total"
    tags: Tags = frozenset()  # what its record is filed as, or is of by its own fuel or energy type
    rejected: bool = False  # a reviewer rejected it: it is in no figure, but the document is here
    wide: bool = False  # filed for the company as a whole, so of no one facility
    left: str = ""  # why Verification counts it in no total although nobody rejected it or set it aside
    named: str = ""  # the facility the bill itself names, when a reviewer filed it at another

    @property
    def months(self) -> frozenset[str]:
        return months_between(self.start or self.end, self.end or self.start)

    @property
    def shown(self) -> str:
        return ask_words.amount(ask_words.quantity(float(self.number or 0)), self.unit)

    def as_in(self, unit: str) -> Value:
        """The same in another unit of its kind; as it is when it has none."""

        number = None if self.number is None or not self.unit else ask_words.in_unit(self.number, self.unit, unit)
        return self if number is None else replace(self, number=number, unit=unit)


@dataclass(frozen=True)
class DocState:
    name: str
    values: tuple[Value, ...] = ()
    fields: tuple[bool, ...] = ()  # every value read from it, quantities or not: accepted
    aside: bool = False  # left out by the reviewers' decisions, withdrawn included
    flagged: bool = False  # an unresolved possible duplicate or overlap on one of its records
    read: str = ""  # "", "halted", "partly_read", "not_read" or "split"
    summary: bool = False  # a statement or workbook the company prepared: reference only
    tags: Tags = frozenset()  # category and fuel of the lines it is filed on
    sites: frozenset[str] = frozenset()
    by_client: bool = False  # marked as uploaded by the client
    reviewers: tuple[str, ...] = ()  # who accepted its values
    kind: str = ""  # its document type
    rejected: int = 0  # values read from it that a reviewer rejected: not among ``values`` or ``fields``
    dropped: tuple[Value, ...] = ()  # the rejected quantities

    @property
    def refused(self) -> bool:
        """Every quantity it holds was rejected."""

        return bool(self.dropped) and not self.values

    @property
    def unread(self) -> bool:
        return not self.values and not self.dropped and self.read in ("halted", "not_read")

    @property
    def accepted(self) -> bool | None:
        """All its values, none of them, or None: some, or there are none."""

        return None if not self.fields or self.refused or len(set(self.fields)) > 1 else self.fields[0]

    @property
    def review(self) -> str:
        if self.refused:
            return "rejected"
        if not self.fields:
            return "no values read"
        return {True: "accepted", False: "not accepted", None: "partly accepted"}[self.accepted]

    @property
    def months(self) -> frozenset[str]:
        return frozenset(m for v in (*self.values, *self.dropped) for m in v.months)


@dataclass(frozen=True)
class Gap:
    """One quality check about missing months. ``whole``: of everything the facility has of that fuel; otherwise of one
    account or meter alone, whose months another may cover."""

    ref: str
    site: str
    tags: Tags
    months: frozenset[str]
    message: str = ""
    whole: bool = True


@dataclass(frozen=True)
class Overlap:
    """Two bills of the same days that a quality check asks about and nobody has decided. Verification counts both."""

    documents: tuple[str, ...]  # their refs; one, when both are in one file
    site: str
    months: frozenset[str]
    what: str = ""  # "account" or "meter" when they name different ones; "" when one may repeat the other
    ids: frozenset[str] = frozenset()  # those accounts or meters


@dataclass(frozen=True)
class Asked:
    """One request to the client; ``replies`` and ``files`` are the client's own, never our team's."""

    number: int | None
    states: frozenset[str]
    title: str
    text: str = ""
    replies: int = 0
    files: int = 0

    @property
    def open(self) -> bool:
        return not self.states & CLOSED


@dataclass
class Records:
    documents: dict[str, DocState] = field(default_factory=dict)  # "doc:ID"
    requests: dict[str, Asked] = field(default_factory=dict)  # "req:ID"
    exclusions: dict[str, tuple[str, str]] = field(default_factory=dict)  # "meth:KEY" -> ("accepted" | "waiting", its text)
    gaps: tuple[Gap, ...] = ()
    overlaps: tuple[Overlap, ...] = ()
    sites: tuple[str, ...] = ()
    months: frozenset[str] = frozenset()  # of the reporting period
    setup: dict[str, tuple[str, ...]] = field(default_factory=dict)  # a setting -> its values in words; empty when not set
    archived: bool = False


@dataclass(frozen=True)
class Listed:
    """A complete list the server went through: how many match, out of how many, and which. Of missing months, the months
    are counted; of facilities, each one, though they share one source."""

    what: str
    count: int
    out_of: int
    members: tuple[str, ...] = ()
    of: Mapping[str, Any] = field(default_factory=dict)  # what it was narrowed to: status, facility, fuel, months
    values: tuple[tuple[str, Value], ...] = ()  # of documents: their quantities inside what it was narrowed to
    unknown: tuple[tuple[str, str], ...] = ()  # documents in neither number, and why: their facility, fuel or month is not known
    others: tuple[tuple[str, Value | None], ...] = ()  # narrowed alike but not in that state: each document and its quantities

    @property
    def covers(self) -> dict[str, Any]:
        """What the list was narrowed to, every filter named: for the second reading."""

        return {"list_of": self.what, **{k: self.of.get(k) or "any" for k in ("status", "facility", "fuel", "months")},
                "count": self.count, "out_of": self.out_of}


def stated_of(key: str) -> str:
    """What a total in a company's document is of: a Scope 2 total says its basis, or that the document does not."""

    name = key.removesuffix("_total")
    if name.startswith("scope2"):
        basis = "market-based" if "market" in name else "location-based" if "location" in name else "basis not stated"
        return f"Scope 2 ({basis})"
    return re.sub(r"^Scope(\d)", r"Scope \1", name.replace("_", " ").capitalize())


def months_between(start: str, end: str) -> frozenset[str]:
    """The months "2025-01" to "2025-03" names, ends included."""

    a, b = year_month(start.strip()), year_month(end.strip())
    if a is None or b is None or b < a:
        return frozenset()
    count = min((b[0] - a[0]) * 12 + b[1] - a[1], 35)
    return frozenset(f"{a[0] + (a[1] - 1 + n) // 12}-{(a[1] - 1 + n) % 12 + 1:02d}" for n in range(count + 1))


# --- the lists ------------------------------------------------------------------------------------------------

def is_of(tags: Tags, fuel: str) -> bool:
    """Whether the lines a document is filed on are of this fuel or energy type."""

    word = ask_fuels.key_of(fuel)
    return any((kind == "category" and value == word) or (kind == "fuel" and ask_fuels.fit(word, value) >= 2)
               or (kind == "refrigerant" and word.removeprefix("r").strip() == value) for kind, value in tags)


def document_is(doc: DocState, state: str, period: frozenset[str]) -> bool:
    return {"accepted": doc.accepted is True, "not_accepted": not all(doc.fields), "rejected": doc.rejected > 0,
            "in_totals": any(v.counted for v in doc.values), "not_in_totals": not any(v.counted for v in doc.values),
            "set_aside": doc.aside, "from_the_client": doc.by_client, "not_read": doc.read not in ("", "split"),
            "possible_duplicate": doc.flagged,
            "out_of_period": bool(period and doc.months - period)}[state]


def _request_is(asked: Asked, state: str) -> bool:
    withdrawn = "withdrawn" in asked.states
    return {"open": asked.open, "closed": not asked.open and not withdrawn, "withdrawn": withdrawn, "replied": asked.replies > 0,
            "not_replied": asked.replies == 0 and not withdrawn and "draft" not in asked.states}.get(state, state in asked.states)


def _fitting(value: Value, doc: DocState, site: str, fuel: str, months: frozenset[str]) -> dict[str, bool | None]:
    tags = value.tags or doc.tags
    return {"facility": (value.site == site if value.site else None) if site else True,
            "fuel": (is_of(tags, fuel) if tags else None) if fuel else True,
            "month": (bool(value.months & months) if value.months else None) if months else True}


def fits(value: Value, doc: DocState, site: str, fuel: str, months: frozenset[str]) -> bool | None:
    """Whether a quantity is of this facility, fuel and these months; None when nothing says so, which is said and never
    guessed."""

    asked = _fitting(value, doc, site, fuel, months).values()
    return False if False in asked else None if None in asked else True


def held_by(doc: DocState) -> tuple[Value, ...]:
    """Every quantity of a document, rejected ones too; of one that gave none, what is known of it without a quantity."""

    return (*doc.values, *doc.dropped) or tuple(Value(None, site=one, tags=doc.tags) for one in sorted(doc.sites) or [""])


IN_PART = "only partly read"


def unsure(doc: DocState, site: str, fuel: str, months: frozenset[str]) -> str:
    """Why it cannot be said whether a document, or some of what it holds, is of this facility, fuel and these months; ""
    when it can. A file read in part that is of this facility and fuel may hold these months too."""

    if doc.summary or doc.read == "split":
        return ""
    found = [_fitting(v, doc, site, fuel, months) for v in held_by(doc)]
    open_ = [f for f in found if None in f.values() and False not in f.values()]
    if not open_:
        beside = doc.read == "partly_read" and any(f["facility"] is not False and f["fuel"] is not False for f in found)
        return IN_PART if beside and not any(all(f.values()) for f in found) else ""
    if doc.unread:
        return "can't be read" if doc.read == "halted" else "not read yet"
    if all(f["facility"] is None for f in open_) and all(v.wide for v in held_by(doc)):
        return "not tied to one facility"
    part = f"{ask_words.counted(len(open_), 'of its quantities', 'of its quantities')}: " if len(open_) < len(found) else ""
    return f"{part}{ask_words.joined(k for k in ('facility', 'fuel', 'month') if any(f[k] is None for f in open_))} not known"


def common_unit(values: Iterable[Value]) -> dict[str, str]:
    """Each unit -> the one its kind is added up in: the one most of the quantities are in, or the first."""

    units = [v.unit for v in values if v.number is not None and v.unit]
    order = sorted(dict.fromkeys(units), key=lambda u: -units.count(u))
    return {u: next(g for g in order if ask_words.in_unit(Decimal(1), u, g) is not None) for u in order}


def sums(values: Iterable[Value], months: frozenset[str]) -> list[dict[str, Any]]:
    """The total of each kind of unit, accepted and waiting apart. A value that also covers other months is not in a
    month's total, and one that is rejected or that Verification does not count is in none."""

    added = [v for v in values if v.number is not None and v.unit and not v.covers and not v.rejected and not v.left and (not months or v.months <= months)]
    units = common_unit(added)
    out: dict[tuple[str, str, bool], tuple[Decimal, int]] = {}
    for v in added:
        unit = units[v.unit]
        total, n = out.get((unit, v.flow, v.accepted), (Decimal(0), 0))
        out[unit, v.flow, v.accepted] = (total + (ask_words.in_unit(v.number or Decimal(0), v.unit, unit) or 0), n + 1)
    return [{"quantity": total, "unit": unit, **({"flow": flow} if flow else {}), "review": "accepted" if accepted else "not accepted",
             "values": n} for (unit, flow, accepted), (total, n) in sorted(out.items(), key=lambda x: (x[0][0], x[0][1], not x[0][2]))]


def listing(records: Records, what: str, *, state: str = "", facility: str = "", fuel: str = "",
            month: str = "") -> tuple[dict[str, Any], Listed] | str:
    """(the list as the model reads it, the same for the check), or why there is none."""

    if what not in WHAT:
        return f"what must be one of: {', '.join(WHAT)}."
    if state and state not in STATES.get(what, ()):
        return f"status for {what} must be empty or one of: {', '.join(STATES.get(what, ())) or 'nothing'}."
    if state == "not_read" and (facility or fuel or month):
        return ("A file that is not read has no known facility, fuel or month, so not_read is never narrowed by them: leave "
                "facility, fuel and start empty.")
    site = next((s for s in records.sites if s.casefold() == facility.casefold()), "")
    if facility and not site:
        return f"No such facility on this engagement. Its facilities are: {'; '.join(records.sites) or 'none listed'}."
    if fuel and not ask_fuels.known(fuel):
        return "fuel must be a fuel, an energy type (electricity, steam, heating, cooling) or a refrigerant such as R-410A."
    fuel = fuel.upper() if ask_fuels.is_refrigerant(fuel) else ask_fuels.key_of(fuel)
    months: frozenset[str] = frozenset()
    if month:
        start, _, end = month.partition("..")
        months = months_between(start, end or start)
        if not months:
            return "start must be a month such as 2025-07, or months such as 2025-01..2025-03."
    rows: list[dict[str, Any]] = []
    more: dict[str, Any] = {}
    unknown, values = list[tuple[str, str]](), list[tuple[str, Value]]()
    others = list[tuple[str, Value | None]]()
    if what == "documents":
        among = 0
        narrowed = bool(facility or fuel or months)
        for ref, doc in records.documents.items():
            if narrowed and doc.summary:
                continue  # a statement of the whole company is no facility's, month's or fuel's
            held = [v for v in held_by(doc) if fits(v, doc, site, fuel, months)]
            if why := unsure(doc, site, fuel, months):
                unknown.append((ref, why))
            if not held:
                continue
            among += 1
            if state and not document_is(doc, state, records.months):
                others += [(ref, v) for v in held if v.number is not None] or [(ref, None)]
                continue
            rows.append({"ref": ref, **_document_row(doc)})
            values += [(ref, v) for v in held if v.number is not None]
        if fuel:
            more = {"quantities": sums((v for ref, v in values if not records.documents[ref].aside), months)}
        if unknown:
            more["not_counted"] = [{"ref": ref, "file_name": records.documents[ref].name, "why": why} for ref, why in unknown[:20]]
    elif what == "requests":
        among = len(records.requests)
        rows = [{"ref": ref, **_request_row(r)} for ref, r in records.requests.items()
                if not state or _request_is(r, state)]
    elif what == "missing_months":
        gaps = [g for g in records.gaps if (not facility or g.site == site) and (not fuel or is_of(g.tags, fuel))
                and (not months or g.months & months)]
        among = sum(len(g.months) for g in records.gaps)
        rows = [{"ref": g.ref, "facility": g.site, "of": sorted({v.replace("_", " ") for k, v in g.tags if k != "site"}), "missing_months": sorted(g.months)} for g in gaps]
    elif what == "facilities":
        among = len(records.sites)
        rows = [{"ref": "eng:setup", "name": s} for s in records.sites if not facility or s == site]
    else:
        among = len(records.exclusions)
        rows = [{"ref": ref, "excluded": text, "review": "accepted" if s == "accepted" else "waiting for Accept"}
                for ref, (s, text) in records.exclusions.items() if not state or (s == "accepted") == (state == "accepted")]
    asked = {k: v for k, v in (("status", state), ("facility", site), ("fuel", fuel), ("months", sorted(months))) if v}
    count = sum(len(r["missing_months"]) for r in rows) if what == "missing_months" else len(rows)
    answer = "none" if not count else "all" if count == among else "the only one" if count == 1 else "some"
    return ({"list_of": what, "that_are": asked or "any", "count": count, "out_of": among, "so": answer, **more,
             "members": rows}, Listed(what, count, among, tuple(dict.fromkeys(r["ref"] for r in rows)), asked, tuple(values),
                                tuple(unknown), tuple(others)))


def _document_row(doc: DocState) -> dict[str, Any]:
    return {"file_name": doc.name, "review": doc.review, "in_totals": any(v.counted for v in doc.values),
            **({"months": sorted(doc.months)} if doc.months else {}), **({"facilities": sorted(doc.sites)} if doc.sites else {}),
            **({"set_aside": True} if doc.aside else {}), **({"rejected_values": doc.rejected} if doc.rejected else {}), **({"read": doc.read} if doc.read else {}),
            **({"possible_duplicate_or_overlap": True} if doc.flagged else {})}


def _request_row(asked: Asked) -> dict[str, Any]:
    return {"number": asked.number, "title": asked.title, "status": sorted(asked.states), "open": asked.open,
            "replies_from_the_client": asked.replies, "files_from_the_client": asked.files}
