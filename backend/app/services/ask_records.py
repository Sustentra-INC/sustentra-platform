"""The engagement's records as Ask Sustentra's answers are checked against them, and the lists the server counts. No I/O.

``Records`` is read from the engagement itself (``ask_tools.records``), not from what a lookup happened to return. A
count, "all", "none" or "the only one" comes from ``listing``: the server goes through the complete list and says how many
match, out of how many, and which.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from backend.app.services import ask_fuels
from backend.app.services.ask_claims import Tags, year_month

CLOSED = frozenset({"closed", "resolved", "withdrawn"})
WHAT = ("documents", "requests", "missing_months", "facilities", "exclusions")
STATES: dict[str, tuple[str, ...]] = {
    "documents": ("accepted", "not_accepted", "in_totals", "not_in_totals", "set_aside", "not_read",
                  "possible_duplicate", "out_of_period"),
    "requests": ("open", "draft", "awaiting_client", "awaiting_review", "closed", "replied", "not_replied"),
    "exclusions": ("accepted", "not_accepted"),
}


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
    days: int = 0  # how many days its service period covers; 0: not known


@dataclass(frozen=True)
class DocState:
    name: str
    values: tuple[Value, ...] = ()
    fields: tuple[bool, ...] = ()  # every value read from it, quantities or not: accepted
    withdrawn: bool = False
    aside: bool = False  # left out by the reviewers' decisions, withdrawn included
    flagged: bool = False  # an unresolved possible duplicate or overlap on one of its records
    read: str = ""  # "", "halted", "partly_read" or "not_read"
    tags: Tags = frozenset()  # category and fuel of the lines it is filed on
    sites: frozenset[str] = frozenset()
    by_client: bool | None = None  # uploaded by the client; None: not known, so never said

    @property
    def accepted(self) -> bool | None:
        """All its values, none of them, or None: some, or there are none."""

        return None if not self.fields or len(set(self.fields)) > 1 else self.fields[0]

    @property
    def review(self) -> str:
        if not self.fields:
            return "no values read"
        return {True: "accepted", False: "not accepted", None: "partly accepted"}[self.accepted]

    @property
    def months(self) -> frozenset[str]:
        return frozenset(m for v in self.values for m in v.months)


@dataclass(frozen=True)
class Gap:
    """One quality check about missing months."""

    ref: str
    site: str
    tags: Tags
    months: frozenset[str]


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
    sites: tuple[str, ...] = ()
    months: frozenset[str] = frozenset()  # of the reporting period
    about: dict[str, Any] = field(default_factory=dict)  # client, contacts, approach, GWP set, period, status
    # when things happened to a record, as "2025-03-04": {"req:ID": {"sent": …}, "doc:ID": {"received": …}}
    dates: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Listed:
    """A complete list the server went through: how many match, out of how many, and which. Of missing months, the months
    are counted; of facilities, each one, though they share one source."""

    what: str
    count: int
    out_of: int
    members: tuple[str, ...] = ()
    of: Mapping[str, Any] = field(default_factory=dict)  # what it was narrowed to: status, facility, fuel, months


def months_between(start: str, end: str) -> frozenset[str]:
    """The months "2025-01" to "2025-03" names, ends included."""

    a, b = year_month(start.strip()), year_month(end.strip())
    if a is None or b is None or b < a:
        return frozenset()
    count = min((b[0] - a[0]) * 12 + b[1] - a[1], 35)
    return frozenset(f"{a[0] + (a[1] - 1 + n) // 12}-{(a[1] - 1 + n) % 12 + 1:02d}" for n in range(count + 1))


# --- the lists ------------------------------------------------------------------------------------------------

def _is_of(tags: Tags, fuel: str) -> bool:
    """Whether the lines a document is filed on are of this fuel or energy type."""

    word = ask_fuels.key_of(fuel)
    return any((kind == "category" and value == word) or (kind == "fuel" and ask_fuels.fit(word, value) >= 2)
               or (kind == "refrigerant" and word.removeprefix("r").strip() == value) for kind, value in tags)


def _document_is(doc: DocState, state: str, period: frozenset[str]) -> bool:
    return {"accepted": doc.accepted is True, "not_accepted": bool(doc.fields) and doc.accepted is not True,
            "in_totals": any(v.counted for v in doc.values), "not_in_totals": not any(v.counted for v in doc.values),
            "set_aside": doc.aside, "not_read": bool(doc.read), "possible_duplicate": doc.flagged,
            "out_of_period": bool(period and doc.months - period)}[state]


def _request_is(asked: Asked, state: str) -> bool:
    return {"open": asked.open, "closed": not asked.open, "replied": asked.replies > 0,
            "not_replied": asked.replies == 0}.get(state, state in asked.states)


def _sums(values: Iterable[Value], months: frozenset[str]) -> list[dict[str, Any]]:
    """Each unit's total, accepted and waiting apart. A value that also covers other months is not in a month's total."""

    out: dict[tuple[str, bool], tuple[Decimal, int]] = {}
    for v in values:
        if v.number is not None and v.unit and not v.covers and (not months or v.months <= months):
            total, n = out.get((v.unit, v.accepted), (Decimal(0), 0))
            out[v.unit, v.accepted] = (total + v.number, n + 1)
    return [{"quantity": total, "unit": unit, "review": "accepted" if accepted else "not accepted", "values": n}
            for (unit, accepted), (total, n) in out.items()]


def listing(records: Records, what: str, *, state: str = "", facility: str = "", fuel: str = "",
            month: str = "") -> tuple[dict[str, Any], Listed] | str:
    """(the list as the model reads it, the same for the check), or why there is none."""

    if what not in WHAT:
        return f"what must be one of: {', '.join(WHAT)}."
    if state and state not in STATES.get(what, ()):
        return f"status for {what} must be empty or one of: {', '.join(STATES.get(what, ())) or 'nothing'}."
    site = next((s for s in records.sites if s.casefold() == facility.casefold()), "")
    if facility and not site:
        return f"No such facility on this engagement. Its facilities are: {'; '.join(records.sites) or 'none listed'}."
    months: frozenset[str] = frozenset()
    if month:
        start, _, end = month.partition("..")
        months = months_between(start, end or start)
        if not months:
            return "start must be a month such as 2025-07, or months such as 2025-01..2025-03."
    rows: list[dict[str, Any]] = []
    more: dict[str, Any] = {}
    if what == "documents":
        unknown, among, values = 0, 0, []
        for ref, doc in records.documents.items():
            if (facility and not doc.sites) or (fuel and not doc.tags) or (months and not doc.months):
                unknown += 1  # nothing says whether it belongs: said, never guessed
                continue
            held = [v for v in doc.values if (not facility or v.site == site) and (not months or v.months & months)]
            if ((facility or months) and not held) or (fuel and not _is_of(doc.tags, fuel)):
                continue
            among += 1
            if state and not _document_is(doc, state, records.months):
                continue
            rows.append({"ref": ref, **_document_row(doc)})
            values += [v for v in held if not doc.aside and not doc.flagged]
        more = {"quantities": _sums(values, months)} if fuel or facility else {}
        left = [why for why, out in (
            ("documents set aside or flagged as a possible duplicate", any(records.documents[r["ref"]].flagged or records.documents[r["ref"]].aside for r in rows)),
            ("values that also cover other months", any(months and not v.months <= months for v in values))) if out]
        if more and left:
            more["quantities_leave_out"] = left
        if unknown:
            more["facility_fuel_or_month_not_known_for"] = unknown
    elif what == "requests":
        among = len(records.requests)
        rows = [{"ref": ref, **request_row(r, records.dates.get(ref, {}))} for ref, r in records.requests.items()
                if not state or _request_is(r, state)]
    elif what == "missing_months":
        gaps = [g for g in records.gaps if (not facility or g.site == site) and (not fuel or _is_of(g.tags, fuel))
                and (not months or g.months & months)]
        among = sum(len(g.months) for g in records.gaps)
        rows = [{"ref": g.ref, "facility": g.site, "of": sorted({v.replace("_", " ") for _, v in g.tags}), "missing_months": sorted(g.months)} for g in gaps]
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
             "members": rows}, Listed(what, count, among, tuple(dict.fromkeys(r["ref"] for r in rows)), asked))


def members(records: Records, listed: Listed) -> list[Any]:
    """A list's members as the second reading gets them: what each is called, and its state or its months."""

    if listed.what == "facilities":
        return [listed.of["facility"]] if listed.of.get("facility") else list(records.sites)
    gaps = {g.ref: {"facility": g.site, "of": sorted(v.replace("_", " ") for _, v in g.tags), "missing_months": sorted(g.months)}
            for g in records.gaps}
    out: list[Any] = []
    for ref in listed.members:
        if doc := records.documents.get(ref):
            out.append([doc.name, doc.review, *sorted(doc.months), *sorted(doc.sites), *(["set aside"] if doc.aside else []),
                        *(["possible duplicate"] if doc.flagged else []), *([doc.read.replace("_", " ")] if doc.read else [])])
        elif asked := records.requests.get(ref):
            out.append([asked.title, *sorted(asked.states), f"{asked.replies} replies from the client"])
        elif ref in records.exclusions:
            state, text = records.exclusions[ref]
            out.append([text, "accepted" if state == "accepted" else "waiting for Accept"])
        elif ref in gaps:
            out.append(gaps[ref])
    return out


def _document_row(doc: DocState) -> dict[str, Any]:
    return {"file_name": doc.name, "review": doc.review, "in_totals": any(v.counted for v in doc.values),
            **({"months": sorted(doc.months)} if doc.months else {}), **({"facilities": sorted(doc.sites)} if doc.sites else {}),
            **({"set_aside": True} if doc.aside else {}), **({"read": doc.read} if doc.read else {}),
            **({"possible_duplicate_or_overlap": True} if doc.flagged else {})}


def request_row(asked: Asked, dates: Mapping[str, str]) -> dict[str, Any]:
    return {"number": asked.number, "title": asked.title, "status": sorted(asked.states), "open": asked.open,
            "replies_from_the_client": asked.replies, "files_from_the_client": asked.files,
            **({"dates": dict(dates)} if dates else {})}


def record_row(records: Records, ref: str) -> dict[str, Any] | None:
    """What the engagement itself holds of a cited source, for the check and the second reading."""

    if doc := records.documents.get(ref.split("#", 1)[0]):
        return {**_document_row(doc), **({"uploaded_by_the_client": doc.by_client} if doc.by_client is not None else {}),
                "quantities": [{"quantity": v.number, "unit": v.unit, "accepted": v.accepted, "in_totals": v.counted,
                                "months": sorted(v.months), **({"site": v.site} if v.site else {}),
                                **({"company_stated_total_of": v.covers} if v.covers else {})}
                               for v in doc.values[:40] if v.number is not None],
                **({"dates": records.dates[ref]} if ref in records.dates else {})}
    if asked := records.requests.get(ref):
        return {**request_row(asked, records.dates.get(ref, {})), "what_is_asked": asked.text}
    if ref in records.exclusions:
        state, text = records.exclusions[ref]
        return {"excluded_from_the_inventory": text, "review": "accepted" if state == "accepted" else "waiting for Accept"}
    if ref.startswith("eng:"):
        return {**records.about, "facilities": list(records.sites)}
    return None
