"""Inquiry coverage: what has arrived for a line and what is still missing, worked out when read and never stored.

Pure functions, no database. The documents are the Evidence tree's own ``Loaded`` (so a withdrawn, duplicate or replaced
document is already left out); the month logic is ``calculation_lines.month_coverage``, used as it is.

Coverage uses the dates as READ, accepted or not (sheet B14, rule 8): it says whether a document is here. It feeds no
total: emissions still count accepted values only, and nothing here writes anything.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from backend.app.services import calculation_lines as cl
from backend.app.services.reviewed_evidence import DATED_TYPES

PERIOD = "period"  # a document is needed for every day of the period
SINGLE_DATE = "single_date"  # single-date records (a refrigerant service log): only Mark complete finishes the line
NONE = "none"  # no period (a vehicle list): Done when one arrives
MEASURES = (PERIOD, SINGLE_DATE, NONE)

COMPANY_WIDE = cl.COMPANY_LABEL
MAX_PERIOD_MONTHS = 60  # a longer "period" is a typing slip: read as no dates

_MONTHS = {name.lower(): n for n in range(1, 13) for name in (calendar.month_name[n], calendar.month_abbr[n])}
_MONTHS["sept"] = 9
_RANGE = re.compile(r"\s+(?:to|through|until)\s+|\s*[–—]\s*|\s+-\s+", re.IGNORECASE)


def _end_of(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _part(text: str, year: int | None) -> tuple[date, date] | None:
    """One end of a range: "2025-03-31", "Mar 2025", "March", "Q1 2025", "2025". ``year`` is borrowed when none is
    written ("Jan to Dec 2025")."""

    words = text.replace(",", " ").split()
    if len(words) == 1 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", words[0]):
        try:
            day = date.fromisoformat(words[0])
        except ValueError:
            return None
        return day, day
    if words and re.fullmatch(r"(19|20)\d{2}", words[-1]):
        year = int(words[-1])
        words = words[:-1]
        if not words:
            return date(year, 1, 1), date(year, 12, 31)
    if len(words) != 1 or year is None:
        return None
    word = words[0].lower().rstrip(".")
    if quarter := re.fullmatch(r"q([1-4])", word):
        first = int(quarter.group(1)) * 3 - 2
        return date(year, first, 1), _end_of(year, first + 2)
    month = _MONTHS.get(word)
    return (date(year, month, 1), _end_of(year, month)) if month else None


def parse_period(text: str, reporting: tuple[date | None, date | None] = (None, None)) -> tuple[date | None, date | None]:
    """The first and last day a period's words name, or ``(None, None)`` when they cannot be read for certain.
    "FY 2025" is the engagement's reporting period when that ends in 2025, else not readable. Quarters are calendar
    quarters. A range with no year on its first part takes the second part's ("Jan to Dec 2025")."""

    none: tuple[date | None, date | None] = (None, None)
    words = " ".join(str(text or "").split())
    if not words:
        return none
    if fiscal := re.fullmatch(r"FY\s*((?:19|20)\d{2})", words, re.IGNORECASE):
        start, end = reporting
        return (start, end) if start and end and end.year == int(fiscal.group(1)) else none
    parts = _RANGE.split(words)
    if len(parts) > 2:
        return none
    last = _part(parts[-1], None)
    if last is None:
        return none
    first = _part(parts[0], last[0].year) if len(parts) == 2 else last
    if first is None:
        return none
    start, end = first[0], last[1]
    if start > end or (end.year - start.year) * 12 + end.month - start.month >= MAX_PERIOD_MONTHS:
        return none
    return start, end


def period_words(start: date | None, end: date | None) -> str:
    """A period as a suggestion writes it, in a form ``parse_period`` reads back."""

    if start is None or end is None or start > end:
        return ""
    if start.day != 1 or end != _end_of(end.year, end.month):
        return f"{start.isoformat()} to {end.isoformat()}"
    first, last = calendar.month_abbr[start.month], calendar.month_abbr[end.month]
    if (start.year, start.month) == (end.year, end.month):
        return f"{first} {start.year}"
    if start.year == end.year:
        return f"{first} to {last} {end.year}"
    return f"{first} {start.year} to {last} {end.year}"


def measure_of(category_key: str, period_text: str) -> str:
    if not str(period_text or "").strip():
        return NONE
    return SINGLE_DATE if category_key.partition(":")[0] == "fugitive" else PERIOD


def _name(text: Any) -> str:
    return " ".join(str(text or "").split()).casefold()


@dataclass(frozen=True)
class Arrival:
    """One record of a live document, as far as Inquiry needs it."""

    document_id: str
    file_name: str
    arrived_at: str | None
    category: str
    level2: str | None  # None: the fuel is not known (a category's Unassigned folder)
    facility_names: frozenset[str]  # casefolded; empty: no facility could be told
    start: date | None
    end: date | None
    dated_type: bool  # the document type carries dates, so a missing date means they could not be read
    facility: str | None = None  # the facility's name as written, None when none could be told
    lines: frozenset[str] = frozenset()  # ids of the Inquiry lines the client uploaded this file for
    facility_id: str | None = None  # the Setup facility it is placed on
    elsewhere: bool = False  # it names a site that is none of Setup's
    held: bool = False  # a value of the record's site or dates, or its quantity, was rejected or waits for evidence
    shared_name: bool = False  # two Setup facilities have the name of the one it is placed on


# the fields that say where and when, beside the values that count
_PLACE_AND_DATE = ("facility_name", "service_address", "service_period_start", "service_period_end",
                   "transaction_date", "service_date")


def _held(record: Any) -> bool:
    return record is not None and any(
        item.status in ("rejected", "needs_more_evidence") and (item.counts_as_value or item.name in _PLACE_AND_DATE)
        for field_ in record.fields.values() for item in field_.each())


def _names_a_site(record: Any) -> bool:
    """Whether the record says where, also in a reading nobody has decided."""

    if record is None:
        return False
    for name in ("facility_name", "service_address"):
        found = record.fields.get(name)
        if str(record.best(name) or "").strip() or (found is not None and found.ai_reads):
            return True
    return False


def arrivals(loaded: Any, ties: Mapping[str, frozenset[str]] | None = None) -> list[Arrival]:
    """The records of every live document with the category, fuel and facility they sit under. A client upload still
    waiting in "Uploaded by client" counts where the system would file it; a record a person moved off its line does not
    count for that line."""

    lines = {line.key: line for line in loaded.lines}
    written = {cl.facility_anchor_id(f): str(f.get("name")) for f in loaded.facilities}
    setup = {key: _name(name) for key, name in written.items()}
    names_of_all = [_name(f.get("name")) for f in loaded.facilities]
    twins = {name for name in names_of_all if names_of_all.count(name) > 1}
    out: list[Arrival] = []
    for doc in loaded.docs:
        dated_type = doc.canonical_type_id in DATED_TYPES
        file_name = str(doc.document.get("file_name") or "")
        arrived_at = doc.document.get("uploaded_at")
        # a document with no records (a list) still sits where it is filed
        records: list[tuple[int | None, Any]] = [*enumerate(doc.records)] or [(None, None)]
        for index, record in records:
            slot = _slot(doc.slots, index)
            if slot is not None and slot.target == cl.CLIENT_UPLOADS:
                slot = _slot(doc.default_slots, index)
            if slot is None:
                continue
            line = lines.get(slot.target)
            if line is not None:
                category, level2 = line.category, line.level2
            elif slot.target in cl.GENERAL_TARGETS:
                category, level2 = slot.target.removesuffix(cl.GENERAL_SUFFIX), None
            else:
                continue
            facility_id = doc.facility_ids[index] if index is not None and index < len(doc.facility_ids) else None
            names: set[str] = set()
            if line is not None and line.anchor_kind not in ("company", "vehicle_group"):
                names.add(_name(line.label))
                facility_id = line.facility_id or facility_id  # where a person filed it wins over what was read
            if facility_id in setup:
                names.add(setup[facility_id])
            start, end = (None, None) if record is None else cl.record_period(record)
            placed = facility_id if facility_id in setup else None
            out.append(Arrival(doc.document_id, file_name, str(arrived_at) if arrived_at else None, category, level2,
                               frozenset(names), start, end, dated_type,
                               written.get(str(facility_id)) or (line.label if line is not None and names else None),
                               facility_id=placed, elsewhere=placed is None and _names_a_site(record),
                               held=_held(record), shared_name=bool(names & twins)))
    return _tied(out, loaded, ties or {})


def _tied(found: list[Arrival], loaded: Any, ties: Mapping[str, frozenset[str]]) -> list[Arrival]:
    """``found`` with each file's Inquiry lines on it. A tied file that sits under no category (not read yet, a list, a
    Boundary document) is added, so its line still receives it."""

    if not ties:
        return found
    out = [replace(a, lines=ties.get(a.document_id, frozenset())) for a in found]
    placed = {a.document_id for a in out}
    for doc in loaded.docs:
        if doc.document_id in ties and doc.document_id not in placed:
            arrived = doc.document.get("uploaded_at")
            out.append(Arrival(doc.document_id, str(doc.document.get("file_name") or ""),
                               str(arrived) if arrived else None, "", None, frozenset(), None, None,
                               doc.canonical_type_id in DATED_TYPES, lines=ties[doc.document_id]))
    return out


def _mine(line: Mapping[str, Any], arrival: Arrival) -> Arrival | None:
    """The arrival as this line sees it, or None when it is not the line's. A file uploaded for the line is always its
    own; its dates do not count when it was read as another category, or another facility, than the line's."""

    key, facility = str(line.get("category_key") or ""), str(line.get("facility") or "")
    if matches(key, facility, arrival):
        return arrival
    if str(line.get("id") or "") not in arrival.lines:
        return None
    category, _, level2 = key.partition(":")
    other_category = bool(category in cl.CATEGORY_LABEL and arrival.category and (
        category != arrival.category or (level2 and level2 != "general" and arrival.level2 and level2 != arrival.level2)))
    wanted = _name(facility)
    other_site = bool(wanted and wanted != _name(COMPANY_WIDE) and arrival.facility_names
                      and wanted not in arrival.facility_names)
    if other_category or other_site:
        return replace(arrival, start=None, end=None, dated_type=False)
    return arrival


def _slot(slots: Iterable[Any], index: int | None) -> Any:
    for slot in slots:
        if index is None or index in slot.records:
            return slot
    return None


def matches(category_key: str, facility: str, arrival: Arrival) -> bool:
    """Facility and category. A line with no category key, no facility, or on a category no record sits under (the
    Boundary documents) matches nothing: only Mark complete finishes it."""

    category, _, level2 = category_key.partition(":")
    if category != arrival.category or (level2 and level2 != "general" and level2 != arrival.level2):
        return False
    wanted = _name(facility)
    return bool(wanted) and (wanted == _name(COMPANY_WIDE) or wanted in arrival.facility_names)


def _month_label(year: int, month: int) -> str:
    return f"{calendar.month_abbr[month]} {year}"


def _runs(months: Sequence[str]) -> str:
    """"Aug 2025", "Sep to Dec 2025", "Dec 2024 to Jan 2025, Mar 2025"."""

    numbered = [int(m[:4]) * 12 + int(m[5:]) - 1 for m in months]
    runs: list[list[int]] = []
    for n in numbered:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    words = []
    for first, last in runs:
        (a, b), (c, d) = divmod(first, 12), divmod(last, 12)
        start = date(a, b + 1, 1)
        words.append(period_words(start, _end_of(c, d + 1)))
    return ", ".join(words)


def _missing_months(start: date, end: date, mine: Sequence[Arrival]) -> list[str]:
    dated = [cl.Covered(a.start, a.end, None, None, True, a.document_id) for a in mine]  # True: "it is here"
    return [m["month"] for m in cl.month_coverage((start, end), dated) if m["status"] != "counted"]


def coverage(line: Mapping[str, Any], found: Sequence[Arrival], sites: int = 0) -> dict[str, Any]:
    """``line`` (``category_key``, ``facility``, ``measure``, ``period_text``, ``period_start``, ``period_end``) against
    the arrivals: the documents received, whether they cover the period, what is missing and whether a date could not be
    read. Month by month: a month covered only in part is still missing.

    ``sites``: how many facilities the engagement has (0: not known). Unless it is exactly one, a Company-wide line is
    never covered by itself: one site's bills say nothing of the others'. Its months are worked out for each facility
    that has sent something, and only Mark complete finishes it."""

    line_id = str(line.get("id") or "")
    mine = [seen for seen in (_mine(line, a) for a in found) if seen is not None]
    measure = line.get("measure")
    if measure == NONE:
        # a fuel bill is not a vehicle list, unless the client uploaded it for this line
        mine = [a for a in mine if not a.dated_type or line_id in a.lines]
    start, end = line.get("period_start"), line.get("period_end")
    period_text = str(line.get("period_text") or "")

    received: dict[str, dict[str, Any]] = {}
    for a in mine:
        entry = received.setdefault(a.document_id, {
            "documentId": a.document_id, "fileName": a.file_name, "arrivedAt": a.arrived_at, "start": None,
            "end": None, "noDates": False})
        if a.start is not None and a.end is not None:
            entry["start"] = min(filter(None, (entry["start"], a.start.isoformat())))
            entry["end"] = max(filter(None, (entry["end"], a.end.isoformat())))
    for entry in received.values():
        entry["noDates"] = measure != NONE and entry["start"] is None and any(
            a.dated_type for a in mine if a.document_id == entry["documentId"])

    covers, missing = False, None
    months: list[str] = []
    by_facility: list[dict[str, Any]] = []
    company_wide = _name(line.get("facility")) == _name(COMPANY_WIDE)
    # what may count a month: not a record that is rejected or waits for evidence, nor one of a site not in Setup
    counting = [a for a in mine if not a.held and not a.elsewhere]
    twin = not company_wide and any(a.shared_name for a in mine)  # which of the two the line means is not known
    grouped = twin or (company_wide and sites != 1)
    if measure == NONE:
        covers = bool(received)
    elif measure == PERIOD and start is not None and end is not None:
        if grouped:
            sent: dict[str, list[Arrival]] = {}
            for a in counting:
                if a.facility:
                    sent.setdefault(a.facility_id or a.facility, []).append(a)
            for group in sorted(sent.values(), key=lambda g: (str(g[0].facility).casefold(), str(g[0].facility_id))):
                gaps = _missing_months(start, end, group)
                if gaps:
                    by_facility.append({"facility": group[0].facility, "missing": _runs(gaps), "missingMonths": gaps})
            # no facility could be told of any file: the files without one are a group of their own, so the months
            # they cover are not asked for again (with none at all, every month is missing)
            months = (sorted({m for entry in by_facility for m in entry["missingMonths"]}) if sent
                      else _missing_months(start, end, counting))
        else:
            months = _missing_months(start, end, counting)
        # Done by itself only on bills placed at a facility: one naming no site counts its months and no more
        placed = [a for a in counting if a.facility_id] if company_wide else counting
        covers = not grouped and not _missing_months(start, end, placed)
        if months:
            every = (end.year - start.year) * 12 + end.month - start.month + 1
            missing = period_text if len(months) == every else _runs(months)
    elif not received:
        missing = period_text or None
    if grouped and not (measure == NONE and any(line_id in a.lines for a in mine)):
        covers = False
    return {"missingByFacility": by_facility, "received": sorted(received.values(), key=lambda e: (e["arrivedAt"] or "", e["fileName"])),
            "coversPeriod": covers, "missing": missing, "missingMonths": months,
            "noDates": any(e["noDates"] for e in received.values())}
