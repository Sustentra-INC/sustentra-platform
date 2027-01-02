"""Data quality checks on the evidence (formula library Q-001, Q-003, Q-004, Q-005, N-003).

An auditor looks for the same problems in every set of bills: a month nobody billed, the
same bill counted twice, two bills covering the same days, and bills that run across the
reporting year. Each check here is a signal for the reviewer, never a conclusion: it names
the documents and says what to look at. The numbers are unchanged by it.

- Q-001 Calendar-year completeness: per facility and source, the reporting-period months
  no bill covers (``missing_month``), or days not covered (``incomplete_year``). Where a facility has two supplies
  billing side by side (by account, else supplier), each is also checked for a month missing between its own first
  and last bill.
- Q-003 Duplicate evidence: records in different documents with the same facility,
  source, dates and amounts (``duplicate_counting_risk``); a whole document repeated
  under another name (``same_document_reuploaded_with_different_file_name``); one statement
  printed twice in a file (``duplicate_statement_in_same_file``).
- Q-004 Overlapping periods: two bills for the same facility and source covering the same
  days (``overlap_same_source_different_document_id`` / ``overlapping_period``).
- Q-005 Bills across or outside the reporting period (information only: every record counts its full accepted
  quantity): a bill running across the period's start or end (``cross_year_counted_in_full``), and a bill wholly
  outside it (``outside_period``; ``detail.counted`` says what the totals do with it). A dated record (delivery,
  fuel-card transaction, service event) outside the period gets the same ``outside_period``. One finding per document
  and counted state, however many bills or records of it lie outside, with their count and date range. (Before 4 Dec
  2026 the id was ``outside_period_counted``.)
- Q-003 Revised bill: a bill that says it replaces an earlier one (its reference is on the record),
  while that earlier bill is also in the evidence (``revised_bill_replaces_earlier``). The finding
  suggests marking the earlier bill as superseded; the reviewer decides, nothing is marked here.
- Q-003 Undated duplicates (BE-15c): two bills in different documents with no service period at all, for the same
  facility and source, with the same quantity and unit and no account, meter or invoice number that tells them
  apart (``duplicate_counting_risk`` with ``detail.undated``). Since 4 Dec 2026 the undated rows of a vehicle fuel
  log and of a refrigerant register (with an equipment id) are compared as whole documents: two documents are a
  repeat only when at least 3 different rows match one to one, in the same order, and the matches cover 80% of the smaller one's undated rows (or, for equal-length logs of 30 rows or more, every row matches in any order);
  then each matched row pair is a finding. A single receipt, or a row repeated inside one document, is not flagged.
- N-003 Period normalization: a bill with no service period, counted in full
  (``date_missing``).

Pure: the recalculation builds the records (after the reviewer's withdrawn / duplicate /
superseded decisions) and passes them in.
"""

from __future__ import annotations

import hashlib
import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from backend.app.services.facility_identifiers import normalise, same_number
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import cache
from typing import Any

# Bills are read on meter-read days, so consecutive bills share a day or leave a short gap.
OVERLAP_MIN_DAYS = 2  # a single shared day is the meter read, not an overlap
GAP_TOLERANCE_DAYS = 3  # gaps this short between bills are read-date drift, not missing days
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
CATEGORY_LABEL = {
    "stationary_combustion": "fuel",
    "mobile_combustion": "vehicle fuel",
    "fugitive_refrigerants": "refrigerant",
    "purchased_electricity": "electricity",
}


@dataclass(frozen=True)
class EvidenceRecord:
    """One record of reviewed or extracted evidence, as the checks need it."""

    category: str  # roll-up source key, e.g. "purchased_electricity"
    document_id: str
    file_name: str
    label: str  # "bill.pdf" or "log.xlsx (record 3)"
    facility: str  # the Setup facility, else the name or address on the document
    item: str | None  # what is measured: the fuel, or refrigerant and equipment
    account: str | None  # account / meter / card number when the document gives one
    start: date | None
    end: date | None
    amounts: tuple[float | None, ...]  # quantity (and for refrigerants: added, recovered, capacity)
    unit: str | None
    periodic: bool  # a bill for a service period, rather than a dated purchase or service
    revises: str | None = None  # the earlier bill this one says it replaces (its number or date), if it says so
    revises_key: str | None = None  # that reference as a key: a date as ISO, a number upper-cased; None if not given
    bill_ids: tuple[str, ...] = ()  # this bill's own statement date (ISO) and invoice or statement number
    meter: str | None = None  # the meter or line id the record was read under, when it has one
    page: int | None = None  # the page the quantity was read from, when known
    total_check: str | None = None  # a statement of account whose total differs from its invoices' (kept, flagged)
    record_key: str = ""  # "<document id>:<record index>", as the Evidence schedule keys the record; "" = by label
    rejected: bool = False  # the reviewer rejected this record's quantity: it counts nowhere
    date_missing: bool = False  # ``ReviewedRecord.date_missing``: no accepted service period (the one definition)
    meter_kind: str | None = None  # "meter": ``meter`` was read from a meter column; "other": an invoice, ticket or tank id
    meter_number: str | None = None  # the record's meter number, when a reviewer set it or it was read clearly
    # What the totals do with this record: "in_full" (it contributed to one), "not_counted" (accepted, but not on a
    # line / held / its line has no figure: ``not_counted_reason``), "not_accepted", "rejected", "needs_evidence".
    count_state: str = "in_full"
    site: str = ""  # the facility's id when it is in the list: a resolution holds whatever the facility is called later
    not_counted_reason: str | None = None  # "off_line" | "held" | "no_figure" | "other"
    # The record is counted in its document's accepted total and the reviewer corrected the total's dates: the dates this
    # record then has. What the period checks (missing months, outside or across the period, no period) read; the
    # duplicate and overlap checks compare what the documents say.
    corrected: tuple[date | None, date | None] | None = None
    supplier: str | None = None  # the supplier the document names


def _as_corrected(record: EvidenceRecord) -> EvidenceRecord:
    if record.corrected is None:
        return record
    return replace(record, start=record.corrected[0], end=record.corrected[1], date_missing=False)


def _key(record: EvidenceRecord) -> str:
    return record.record_key or f"{record.document_id}:{record.label}"


def _span(record: EvidenceRecord) -> tuple[date, date] | None:
    first = record.start or record.end
    last = record.end or record.start
    if first is None or last is None or last < first:
        return None
    return first, last


def _overlap_days(a: tuple[date, date], b: tuple[date, date]) -> int:
    return max(0, (min(a[1], b[1]) - max(a[0], b[0])).days + 1)


def _month(day: date) -> str:
    return f"{MONTHS[day.month - 1]} {day.year}"


def _source_name(record: EvidenceRecord) -> str:
    what = CATEGORY_LABEL.get(record.category, record.category.replace("_", " "))
    item = f" ({record.item.replace('_', ' ')})" if record.item and record.category != "purchased_electricity" else ""
    return f"{record.facility} {what}{item}"


# The short label of each trigger (2 to 5 words), so a screen can show one line per finding and keep ``message`` as
# the detail. Triggers about a kind of record say it in that kind's words (a bill, a fill-up, a service entry).
_UNIT_WORD = {"mobile_combustion": "fill-up", "fugitive_refrigerants": "service entry"}
_UNIT_WORDS = {"mobile_combustion": "fill-ups", "fugitive_refrigerants": "service entries"}
_TITLES = {
    "missing_month": "Missing months",
    "incomplete_year": "Period gap",
    "duplicate_statement_in_same_file": "Statement printed twice",
    "same_document_reuploaded_with_different_file_name": "Same document twice",
    "revised_bill_replaces_earlier": "Bill revised",
    "overlapping_period": "Overlapping days",
    "overlap_same_source_different_document_id": "Overlapping bills",
    "cross_year_counted_in_full": "Bill crosses period edge",
    "outside_period": "Outside reporting period",
    "date_missing": "No service period",
}


def _title(trigger: str, category: str) -> str:
    """The short label for a finding. ``trigger`` and the source decide it; the wording of ``message`` never does."""

    word = _UNIT_WORD.get(category, "bill")
    if trigger == "duplicate_period_amount_with_different_invoice_id":
        return f"Same {word} on two documents"
    if trigger == "duplicate_counting_risk":
        return "Possible duplicate" if word == "bill" else f"Same {word} twice"
    return _TITLES.get(trigger, "Check this")


def _short_day(day: date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]}"


def _short_range(first: date, last: date) -> str:
    """"15 Jan - 2 Feb" (the year only when the range does not sit in one year)."""

    year = "" if first.year == last.year else f" {first.year}"
    tail = f" {last.year}" if first.year != last.year else ""
    if first == last:
        return f"{_short_day(first)}{tail}"
    return f"{_short_day(first)}{year} – {_short_day(last)}{tail}"


def _finding(check: str, trigger: str, severity: str, records: list[EvidenceRecord], message: str,
             pairs: list[tuple[EvidenceRecord, EvidenceRecord]] | None = None, title: str | None = None,
             summary: str | None = None, name_documents: bool = True, **detail: Any) -> dict[str, Any]:
    """``summary``: the key fact in a few words, shown after the title ("Mar, Apr"). ``name_documents=False``: the
    finding is about bills that are missing or short, so no document is the problem and ``document_refs`` is empty.
    ``pairs``: for a duplicate or overlap, the two records each pair of it is about (BE-15c); they flag the
    records, and ``id`` (a stable hash of the check, trigger and the sorted record keys) names the finding."""

    first = records[0]
    keys = sorted({_key(r) for r in records})
    out: dict[str, Any] = {
        "id": hashlib.sha256("|".join([check, trigger, *keys]).encode()).hexdigest()[:20],
        "check": check, "trigger": trigger, "severity": severity, "category": first.category,
        "facility": first.facility,
        "documents": list(dict.fromkeys(r.document_id for r in records)),
        "records": list(dict.fromkeys(r.label for r in records)),
        "record_refs": [{"document_id": r.document_id, "record_key": _key(r), "label": r.label}
                        for r in {_key(r): r for r in records}.values()],
        "title": title or _title(trigger, first.category),
        "document_refs": [{"document_id": d, "file_name": n}
                          for d, n in {r.document_id: r.file_name for r in records}.items()] if name_documents else [],
        "message": message, "detail": detail,
    }
    if summary:
        out["summary"] = summary
    if pairs is not None:
        out["record_pairs"] = [[_key(a), _key(b)] for a, b in pairs]
    return out


# =========================================================================================
# Q-001 calendar-year completeness
# =========================================================================================
# The sources a supplier bills for period after period. A vehicle fuel card or a refrigerant service has no bill for
# every month, so its accounts are not checked one by one.
_BILLED_BY_ACCOUNT = ("stationary_combustion", "purchased_electricity", "purchased_steam", "purchased_heating",
                      "purchased_cooling")
_COMPANY_WORDS = frozenset({"co", "company", "corp", "corporation", "inc", "incorporated", "llc", "llp", "lp", "ltd",
                            "limited", "the"})
PARALLEL_BILLS = 2  # each of two supplies needs this many bills beside the other's
ORDINARY_BILL_DAYS = 45  # a longer one is a quarter's or a year's statement: it covers, and proves no second supply
LONGEST_HIDDEN_GAP = 2  # months in a row; a longer silence is a season, or a supply that stopped
MAX_SUPPLIES = 50  # more numbers than this at one site are not supplies to check one by one


def _supplier_name(record: EvidenceRecord) -> str:
    words = re.findall(r"[a-z0-9]+", (record.supplier or "").casefold().replace(".", ""))
    return " ".join(w for w in words if w not in _COMPANY_WORDS)


def _supplies(records: list[EvidenceRecord]) -> tuple[list[list[EvidenceRecord]], list[EvidenceRecord]]:
    """(the records of one facility and source by account, or by supplier where no bill of that supplier gives one;
    the records that belong to none)."""

    accounts: dict[str, list[EvidenceRecord]] = defaultdict(list)
    accounts_of: dict[str, set[str]] = defaultdict(set)
    for record in records:
        if record.account:
            number = normalise(record.account)
            accounts[number].append(record)
            accounts_of[_supplier_name(record)].add(number)
    names: dict[str, list[EvidenceRecord]] = defaultdict(list)
    loose: list[EvidenceRecord] = []
    for record in records:
        name = _supplier_name(record)
        if record.account:
            continue
        own = accounts_of.get(name, set()) if name else set()
        if len(own) == 1:  # its supplier has one account here: a bill of it whose account was not read
            accounts[next(iter(own))].append(record)
        elif name and not own:
            names[name].append(record)
        else:
            loose.append(record)
    return [*accounts.values(), *names.values()], loose


def _counted_spans(records: list[EvidenceRecord]) -> list[tuple[tuple[date, date], EvidenceRecord]]:
    """(span, record) of the records with a quantity that counts."""

    return [(s, r) for r in records if not r.rejected and any(a is not None for a in r.amounts)
            and (s := _span(_as_corrected(r))) is not None]


def _merged_days(spans: list[tuple[date, date]], period: tuple[date, date]) -> list[tuple[date, date]]:
    """The days of the period these spans cover, short gaps between them included."""

    merged: list[tuple[date, date]] = []
    for a, b in sorted(spans):
        if b < period[0] or a > period[1]:
            continue
        a, b = max(a, period[0]), min(b, period[1])
        if merged and (a - merged[-1][1]).days <= GAP_TOLERANCE_DAYS + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


Bill = tuple[tuple[date, date], str, tuple[float | None, ...]]  # span, supplier name, amounts


def _mostly_beside(own: dict[Bill, int], other: list[Bill], starts: list[date]) -> bool:
    """Whether at least ``PARALLEL_BILLS`` of ``own``, and more than half of them, each share half their days or more
    with a bill of ``other`` (in order of start). The same bill again under the same supplier is no second supply."""

    beside, total = 0, sum(own.values())
    enough = max(PARALLEL_BILLS, total // 2 + 1)
    for (span, name, amounts), count in own.items():
        first = bisect_left(starts, span[0] - timedelta(days=ORDINARY_BILL_DAYS))
        for theirs, their_name, their_amounts in other[first:bisect_right(starts, span[1])]:
            shorter = min((span[1] - span[0]).days, (theirs[1] - theirs[0]).days) + 1
            if (_overlap_days(span, theirs) >= max(OVERLAP_MIN_DAYS, (shorter + 1) // 2)
                    and not (name and (span, name, amounts) == (theirs, their_name, their_amounts))):
                beside += count
                break
        if beside >= enough:
            return True
    return False


def _hidden_gaps(records: list[EvidenceRecord], period: tuple[date, date],
                 reported: list[str]) -> list[dict[str, Any]]:
    """Q-001 for one supply of several at a facility: a month between its first and last bill that it has no bill
    for, while another supply billing beside it does. Bills of a supply that does not run beside it (the supplier
    before or after, the same one spelled another way) and bills that name none cover the month. Where it is not
    plain that a bill is missing, nothing is said."""

    if records[0].category not in _BILLED_BY_ACCOUNT or records[0].facility == "Facility not known":
        return []
    supplies, loose = _supplies(records)
    if not 2 <= len(supplies) <= MAX_SUPPLIES:
        return []
    counted = [_counted_spans(found) for found in supplies]
    days = [_merged_days([s for s, _ in found], period) for found in counted]
    loose_days = [s for s, _ in _counted_spans(loose)]
    ordinary: list[dict[Bill, int]] = []
    for found in counted:
        bills: dict[Bill, int] = defaultdict(int)
        for span, record in found:
            if (span[1] - span[0]).days < ORDINARY_BILL_DAYS:
                bills[(span, _supplier_name(record), record.amounts)] += 1
        ordinary.append(bills)
    ordered = [sorted(bills, key=lambda bill: bill[0]) for bills in ordinary]
    starts = [[bill[0][0] for bill in bills] for bills in ordered]
    @cache
    def leans_on(n: int, m: int) -> bool:
        return _mostly_beside(ordinary[n], ordered[m], starts[m])

    out: list[dict[str, Any]] = []
    for n, own in enumerate(supplies):
        if not days[n]:
            continue
        first, last = days[n][0][0], days[n][-1][1]
        candidates: list[date] = []
        month_start = date(first.year, first.month, 1)
        while month_start <= last:
            next_month = date(month_start.year + month_start.month // 12, month_start.month % 12 + 1, 1)
            span = (month_start, next_month - timedelta(days=1))
            if first < span[0] and span[1] < last and not any(_overlap_days(span, c) for c in days[n]):
                candidates.append(month_start)
            month_start = next_month
        if not candidates:
            continue
        beside = {m for m in range(len(supplies)) if m != n
                  and leans_on(n, m) and leans_on(m, n)}
        if not beside:
            continue
        covered = _merged_days(loose_days + [s for m in range(len(supplies)) if m not in beside for s in days[m]], period)
        runs: list[list[date]] = []
        for month_start in candidates:
            if runs and (month_start - runs[-1][-1]).days <= 31:
                runs[-1].append(month_start)
            else:
                runs.append([month_start])
        missing = [_month(m) for run in runs if len(run) <= LONGEST_HIDDEN_GAP for m in run
                   if _month(m) not in reported
                   and not any(_overlap_days((m, m + timedelta(days=27)), c) for c in covered)]
        if missing:
            out.append(_missing_months(own, missing))
    return out


def _missing_months(records: list[EvidenceRecord], missing: list[str], coverage: float | None = None) -> dict[str, Any]:
    """``coverage``: the share of the reporting period the site's bills cover. One supply's own gap gives none, and
    links that supply's bills."""

    share = "" if coverage is None else f" ({coverage}% of the reporting period is covered)"
    message = (f"{_source_name(records[0])}: no bill covers {', '.join(missing)}{share}. "
               "Request the missing bills, or record why there was no use.")
    years = {m[-4:] for m in missing}
    shown = [m[:-5] for m in missing] if len(years) == 1 else missing
    detail: dict[str, Any] = {"missing_months": missing}
    if coverage is not None:
        detail["coverage_percent"] = coverage
    return _finding("Q-001", "missing_month", "warning", records, message, name_documents=coverage is None,
                    summary=", ".join(shown[:4]) + (f" +{len(shown) - 4}" if len(shown) > 4 else ""), **detail)


def _completeness(groups: dict[tuple[str, str, str | None], list[EvidenceRecord]],
                  period: tuple[date, date]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    total_days = (period[1] - period[0]).days + 1
    for records in groups.values():
        spans = sorted(s for s in (_span(_as_corrected(r)) for r in records) if s is not None)
        if not any(b >= period[0] and a <= period[1] for a, b in spans):
            continue  # nothing inside the period: listed as outside the reporting period instead
        # Only a record with a quantity that counts covers its days: not one left empty, rejected or sent back.
        counted = [_span(_as_corrected(r)) for r in records if not r.rejected and any(a is not None for a in r.amounts)]
        clipped = [(max(a, period[0]), min(b, period[1])) for a, b in sorted(s for s in counted if s is not None)
                   if b >= period[0] and a <= period[1]]
        # Merge, treating short gaps between bills as covered.
        merged: list[list[date]] = []
        for a, b in clipped:
            if merged and (a - merged[-1][1]).days <= GAP_TOLERANCE_DAYS + 1:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        # Gaps at the period's edges within the tolerance are covered too.
        if merged and (merged[0][0] - period[0]).days <= GAP_TOLERANCE_DAYS:
            merged[0][0] = period[0]
        if merged and (period[1] - merged[-1][1]).days <= GAP_TOLERANCE_DAYS:
            merged[-1][1] = period[1]
        covered = sum((b - a).days + 1 for a, b in merged)
        if covered >= total_days:
            out += _hidden_gaps(records, period, [])
            continue
        missing_months: list[str] = []
        month_start = date(period[0].year, period[0].month, 1)
        while month_start <= period[1]:
            next_month = date(month_start.year + month_start.month // 12, month_start.month % 12 + 1, 1)
            span = (max(month_start, period[0]), min(next_month - timedelta(days=1), period[1]))
            if not any(_overlap_days(span, (a, b)) for a, b in merged):
                missing_months.append(_month(month_start))
            month_start = next_month
        coverage = round(100 * covered / total_days, 1)
        name = _source_name(records[0])
        out += _hidden_gaps(records, period, missing_months)
        if missing_months:
            out.append(_missing_months(records, missing_months, coverage))
        else:
            uncovered = [(period[0], merged[0][0] - timedelta(days=1))] if merged[0][0] > period[0] else []
            uncovered += [(prev[1] + timedelta(days=1), nxt[0] - timedelta(days=1))
                          for prev, nxt in zip(merged, merged[1:])]
            if merged[-1][1] < period[1]:
                uncovered.append((merged[-1][1] + timedelta(days=1), period[1]))
            gaps = [f"{a.isoformat()} to {b.isoformat()}" if a != b else a.isoformat() for a, b in uncovered]
            message = (f"{name}: the bills cover {coverage}% of the reporting period"
                       + (f"; days not covered: {', '.join(gaps)}." if gaps else ".")
                       + " Check for a missing or short bill.")
            shown_gaps = [_short_range(a, b) for a, b in uncovered[:2]]
            out.append(_finding("Q-001", "incomplete_year", "review", records, message, name_documents=False,
                                summary=", ".join(shown_gaps) + (f" +{len(uncovered) - 2}" if len(uncovered) > 2 else ""),
                                coverage_percent=coverage, gaps=gaps))
    return out


# =========================================================================================
# Q-003 duplicates and Q-004 overlaps
# =========================================================================================
def _repeat_in_file(first: EvidenceRecord, other: EvidenceRecord) -> bool:
    """Two records of one file that read as the same statement printed twice: the same account, and the same
    meter, or (when a meter is missing from either) on different pages: a statement of account that repeats an
    invoice's period and usage has no meter of its own, and is still a repeat. Two meters of one bill share its account, period and
    maybe a reading; that is not a repeat."""

    if not first.account or not same_number(first.account, other.account):
        return False
    if first.meter and other.meter:
        return same_number(first.meter, other.meter) or first.meter.strip().lower() == other.meter.strip().lower()
    return first.page is not None and other.page is not None and first.page != other.page


def _duplicate_key(record: EvidenceRecord) -> tuple[Any, ...] | None:
    if record.start is None and record.end is None:
        return None
    if all(a is None for a in record.amounts):
        return None
    amounts = tuple(None if a is None else round(a, 6) for a in record.amounts)
    return (record.category, record.facility.lower(), (record.item or "").lower(), record.start, record.end,
            amounts, (record.unit or "").lower())


def _duplicates(records: list[EvidenceRecord]) -> tuple[list[dict[str, Any]], set[frozenset[str]]]:
    """Same facility, source, dates and amounts in different documents."""

    by_key: dict[tuple[Any, ...], list[EvidenceRecord]] = defaultdict(list)
    for record in records:
        key = _duplicate_key(record)
        if key is not None:
            by_key[key].append(record)
    out: list[dict[str, Any]] = []
    for group in by_key.values():  # one statement printed twice in one file (a bundle repeating a month)
        in_file: dict[str, list[EvidenceRecord]] = defaultdict(list)
        for found in group:
            in_file[found.document_id].append(found)
        for same in in_file.values():
            for n, one in enumerate(same):
                other = next((r for r in same[n + 1:] if _repeat_in_file(one, r)), None)
                if other is not None:
                    out.append(_finding(
                        "Q-003", "duplicate_statement_in_same_file", "warning", [one, other],
                        f"{one.label} and {other.label} are the same statement printed twice in one file (same "
                        f"{_source_name(one)} dates, amounts and account): it may be counted twice. "
                        "Check the file.", pairs=[(one, other)], matching_records=2))
    # Pairs of documents sharing records, with the records they share.
    shared: dict[tuple[str, str], list[tuple[EvidenceRecord, EvidenceRecord]]] = defaultdict(list)
    for group in by_key.values():
        documents = sorted({r.document_id for r in group})
        for i, first in enumerate(documents):
            for second in documents[i + 1:]:
                a = next(r for r in group if r.document_id == first)
                b = next(r for r in group if r.document_id == second)
                shared[(first, second)].append((a, b))
    per_document: dict[str, int] = defaultdict(int)
    for record in records:
        per_document[record.document_id] += 1
    pairs: set[frozenset[str]] = set()
    for (first, second), matches in shared.items():
        a, b = matches[0]
        pairs.add(frozenset((first, second)))
        whole = len(matches) == per_document[first] == per_document[second]
        shown: list[str] = []  # one entry per account: two are one only when same_number says so, as in the pairing
        for pair in matches:
            for r in pair:
                if r.account and not any(same_number(r.account, seen) for seen in shown):
                    shown.append(r.account)
        accounts = set(shown)
        if whole and a.file_name != b.file_name:
            trigger = "same_document_reuploaded_with_different_file_name"
            message = (f"{a.file_name} and {b.file_name} hold the same {len(matches)} "
                       f"record{'s' if len(matches) > 1 else ''} (same dates and amounts): the same document "
                       "seems to be uploaded twice. Mark one as a duplicate in Supporting documents.")
        elif len(accounts) > 1:
            trigger = "duplicate_period_amount_with_different_invoice_id"
            message = (f"{a.label} and {b.label} have the same dates and amounts but different accounts "
                       f"({', '.join(sorted(accounts))}). Confirm they are separate "
                       f"{_UNIT_WORDS.get(a.category, 'meters')}, not one {_UNIT_WORD.get(a.category, 'bill')} "
                       "counted twice.")
        else:
            trigger = "duplicate_counting_risk"
            message = (f"{a.label} and {b.label} have the same {_source_name(a)} dates and amounts: "
                       "it may be counted twice. Mark one as a duplicate in Supporting documents if so.")
        severity = "review" if trigger == "duplicate_period_amount_with_different_invoice_id" else "warning"
        out.append(_finding("Q-003", trigger, severity, [r for pair in matches for r in pair], message,
                            pairs=matches, matching_records=len(matches)))
    return out, pairs


def _revisions(records: list[EvidenceRecord]) -> tuple[list[dict[str, Any]], set[frozenset[str]]]:
    """A revised bill and the earlier bill it replaces: same source, same account (or facility) and the same
    days, in another document. A bill that itself says it replaces another is never "the earlier one". When the
    revised bill prints a date or number, only the bill with that statement date or invoice number counts; if
    several bills could be the one, none is named and the reviewer is asked which. A suggestion, never a
    decision: nothing is marked superseded here."""

    out: list[dict[str, Any]] = []
    pairs: set[frozenset[str]] = set()
    for revised in records:
        if not revised.revises or (span := _span(revised)) is None:
            continue
        pool: dict[str, EvidenceRecord] = {}
        for earlier in records:
            if (earlier.document_id == revised.document_id or earlier.revises or earlier.category != revised.category
                    or (earlier.item or "").lower() != (revised.item or "").lower()):
                continue
            same_account = bool(earlier.account and revised.account and same_number(earlier.account, revised.account))
            same_site = earlier.facility.lower() == revised.facility.lower()
            other = _span(earlier)
            if not (same_account or (same_site and not (earlier.account and revised.account))) or other is None:
                continue
            if _overlap_days(span, other) >= OVERLAP_MIN_DAYS:
                pool.setdefault(earlier.document_id, earlier)
        if revised.revises_key:
            pool = {d: e for d, e in pool.items() if revised.revises_key in e.bill_ids}
        if not pool:
            continue
        what = _printed(revised)
        if len(pool) == 1:
            earlier = next(iter(pool.values()))
            message = (f"{revised.label} says it replaces {what}. {earlier.label} covers the same days for "
                       f"{_source_name(revised)}: if it is the earlier bill, mark it as superseded in Supporting "
                       "documents, so that only the revised bill is counted.")
            out.append(_finding("Q-003", "revised_bill_replaces_earlier", "review", [revised, earlier], message,
                                suggestion="mark_superseded", original_document_id=earlier.document_id,
                                reference=revised.revises))
            if revised.revises_key:  # the printed reference matched: it is this pair, not also an overlap
                pairs.add(frozenset((earlier.document_id, revised.document_id)))
        else:
            candidates = list(pool.values())
            names = ", ".join(e.label for e in candidates)
            message = (f"{revised.label} says it replaces {what}, and more than one bill covers the same days for "
                       f"{_source_name(revised)} ({names}). Mark which one it replaces as superseded in "
                       "Supporting documents, so that only the revised bill is counted.")
            out.append(_finding("Q-003", "revised_bill_replaces_earlier", "review", [revised, *candidates], message,
                                suggestion="mark_which", candidates=[e.document_id for e in candidates],
                                reference=revised.revises))
    return out, pairs


def _printed(revised: EvidenceRecord) -> str:
    """How the revised bill names the bill it replaces, in the reviewer's words."""

    if revised.revises_key is None:
        return "an earlier bill"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", revised.revises_key):
        return f"the earlier statement dated {revised.revises}"
    return f"the earlier bill number {revised.revises}"


def _later_candidates(spans: list[tuple[EvidenceRecord, tuple[date, date]]]
                      ) -> Iterator[tuple[int, tuple[EvidenceRecord, tuple[date, date]],
                                          list[tuple[EvidenceRecord, tuple[date, date]]]]]:
    """For each span in order, the spans after it (in order) that could overlap it: those that start no later than
    it ends and no earlier than its start less the longest span. Every pair the plain all-pairs loop would find an
    overlap in is here, in the same order; only pairs that cannot overlap are left out, so a group of hundreds of
    records of different periods costs near-linear time, not a comparison of every pair."""

    if not spans:
        return
    order = sorted(range(len(spans)), key=lambda k: spans[k][1][0])
    starts = [spans[k][1][0] for k in order]
    longest = max((end - start for _, (start, end) in spans), default=timedelta(0))
    for i, entry in enumerate(spans):
        first, last = entry[1]
        low = bisect_left(starts, first - longest)
        high = bisect_right(starts, last)
        yield i, entry, [spans[j] for j in sorted(k for k in order[low:high] if k > i)]


def _twice(a: EvidenceRecord, b: EvidenceRecord, counted: str) -> str:
    """``counted`` as is when both records are counted; otherwise what would happen once they are."""

    if a.count_state == "in_full" and b.count_state == "in_full":
        return counted
    return ("would be counted twice once both are counted" if counted.startswith("are")
            else "may be counted twice once both are counted")


_SPREADSHEETS = (".xlsx", ".xlsm", ".xls", ".csv")


def _different_meters(a: EvidenceRecord, b: EvidenceRecord) -> bool:
    """Both ids were read from a meter column and name different meters (compared like account numbers: ``PR-A1173``
    and ``PRA1173`` are one meter): separate usage on one bill, never a repeat. An invoice, ticket or tank id, or a
    line with no id, does not tell two lines apart this way, so those are still flagged. A meter number read clearly
    on both records tells them apart too, however the lines were read."""

    one, other = a.meter_number, b.meter_number
    if one and other and not same_number(one, other) and one.strip().lower() != other.strip().lower():
        return True
    return bool(a.meter and b.meter and a.meter_kind == "meter" and b.meter_kind == "meter"
                and not same_number(a.meter, b.meter))


def _overlaps(groups: dict[tuple[str, str, str | None], list[EvidenceRecord]],
              duplicate_pairs: set[frozenset[str]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for records in groups.values():
        spans = [(r, s) for r in records if (s := _span(r)) is not None]
        for i, (a, span_a), later in _later_candidates(spans):
            for b, span_b in later:
                days = _overlap_days(span_a, span_b)
                if days < OVERLAP_MIN_DAYS:
                    continue
                if a.document_id != b.document_id and frozenset((a.document_id, b.document_id)) in duplicate_pairs:
                    continue  # already reported as a duplicate
                if a.document_id == b.document_id and _duplicate_key(a) == _duplicate_key(b) and _repeat_in_file(a, b):
                    continue  # the same statement twice in one file: reported as a duplicate
                if (a.document_id == b.document_id and a.file_name.lower().endswith(_SPREADSHEETS)
                        and _duplicate_key(a) != _duplicate_key(b)):
                    continue  # a workbook's own rows (a row per boiler, fuel or tab) are not one bill counted twice; a
                    # row that repeats another in every figure is asked about
                if a.document_id == b.document_id and _different_meters(a, b):
                    continue  # two meters on one bill: separate usage, not the same days counted twice
                start = max(span_a[0], span_b[0]).isoformat()
                end = min(span_a[1], span_b[1]).isoformat()
                if a.document_id == b.document_id:
                    trigger, severity = "overlapping_period", "warning"
                    message = (f"{a.label} and {b.label} both cover {start} to {end} ({days} days) for "
                               f"{_source_name(a)}: those days {_twice(a, b, 'may be counted twice')}.")
                elif a.account and b.account and not same_number(a.account, b.account):
                    trigger, severity = "overlapping_period", "review"
                    message = (f"{a.label} and {b.label} both cover {start} to {end} ({days} days) for "
                               f"{_source_name(a)} on different accounts ({a.account}, {b.account}). Confirm they "
                               f"are separate {_UNIT_WORDS.get(a.category, 'meters')}; if one repeats the other, mark it "
                               "as a duplicate.")
                else:
                    trigger, severity = "overlap_same_source_different_document_id", "warning"
                    message = (f"{a.label} and {b.label} both cover {start} to {end} ({days} days) for "
                               f"{_source_name(a)}: those days {_twice(a, b, 'are counted twice')}. If one bill replaces or repeats "
                               "the other, mark it as superseded or a duplicate.")
                out.append(_finding("Q-004", trigger, severity, [a, b], message, pairs=[(a, b)], overlap_days=days,
                                    overlap_start=start, overlap_end=end))
    return out


def _told_apart(a: EvidenceRecord, b: EvidenceRecord) -> bool:
    """Two records are indistinguishable only when neither side has an account, meter or invoice identifier the other
    does not match: an identifier on one side only (or two that differ) tells the bills apart."""

    if a.account or b.account:
        if not (a.account and b.account and same_number(a.account, b.account)):
            return True
    if a.meter or b.meter:
        if not (a.meter and b.meter and (same_number(a.meter, b.meter)
                                         or a.meter.strip().lower() == b.meter.strip().lower())):
            return True
    if a.bill_ids or b.bill_ids:
        return not (set(a.bill_ids) & set(b.bill_ids))
    return False


# Rows of a vehicle fuel log or a refrigerant service register: not bills. With no date they cannot be compared by
# their days, and one equal row is ordinary (the same fill-up size twice), so they are compared as whole documents.
UNDATED_ROW_CATEGORIES = frozenset({"mobile_combustion", "fugitive_refrigerants"})
LOG_MIN_MATCHED_ROWS = 2  # two documents are a repeat of each other only when at least this many rows match ...
LOG_MIN_MATCHED_SHARE = 0.8  # ... and the matches cover this share of the smaller document's undated rows
LOG_MIN_DISTINCT_ROWS = 3  # ... and they span at least this many different rows (fuel or refrigerant, quantity, unit, id)
LOG_MIN_ROWS_ANY_ORDER = 30  # two logs this long with every row matching are a repeat even if sorted differently


def _undated_duplicates(records: list[EvidenceRecord]) -> list[dict[str, Any]]:
    """Bills with no service period at all are never compared by their dates. Two of them, in different documents,
    for the same facility and source, with the same non-zero quantity and unit, and nothing (account, meter,
    invoice or statement number) that tells them apart, may be one bill counted twice. Only bills (a dated purchase
    is not): the undated rows of a vehicle fuel log or a refrigerant register go to ``_undated_row_duplicates``. A
    bill is paired with the first later bill of another document that matches it, so a run of copies shows every
    copy against the first one (one finding per copy), not a chain."""

    groups: dict[tuple[Any, ...], list[EvidenceRecord]] = defaultdict(list)
    for r in records:
        if not r.periodic or r.start is not None or r.end is not None:
            continue
        if all(a is None or a == 0 for a in r.amounts):
            continue
        amounts = tuple(None if a is None else round(a, 6) for a in r.amounts)
        groups[(r.category, r.facility.lower(), (r.item or "").lower(), amounts, (r.unit or "").lower())].append(r)
    out: list[dict[str, Any]] = []
    for group in groups.values():
        ordered = sorted(group, key=lambda r: (r.document_id, _key(r)))
        for i, a in enumerate(ordered):
            b = next((x for x in ordered[i + 1:] if x.document_id != a.document_id and not _told_apart(a, x)), None)
            if b is None:
                continue
            message = (f"{a.label} and {b.label} give no service period, and have the same {_source_name(a)} "
                       "quantity and unit: they may be one bill uploaded twice, counted twice. Mark one as a "
                       "duplicate if so, or say they are separate bills.")
            out.append(_finding("Q-003", "duplicate_counting_risk", "review", [a, b], message, pairs=[(a, b)],
                                undated=True, matching_records=1))
    return out


def _longest_in_order(pairs: list[tuple[int, int]]) -> list[int]:
    """Indexes (into ``pairs``, which is sorted by its first number) of a longest run whose second numbers rise."""

    tails: list[int] = []  # tails[k]: the index of the smallest end of a run of length k + 1
    back: list[int] = [-1] * len(pairs)
    for i, (_, second) in enumerate(pairs):
        k = bisect_left([pairs[t][1] for t in tails], second)
        back[i] = tails[k - 1] if k else -1
        if k == len(tails):
            tails.append(i)
        else:
            tails[k] = i
    out: list[int] = []
    i = tails[-1] if tails else -1
    while i >= 0:
        out.append(i)
        i = back[i]
    return out[::-1]


def _undated_row_duplicates(records: list[EvidenceRecord]) -> list[dict[str, Any]]:
    """Two documents whose undated vehicle-fuel (or refrigerant register) rows repeat each other: the same facility,
    fuel (or refrigerant and equipment), quantity and unit, no vehicle, equipment, transaction or card id that
    tells two rows apart, and the rows in the same order in both files (or, for two logs of the same length of at
    least ``LOG_MIN_ROWS_ANY_ORDER`` rows, every row matching in any order). Rows are matched one to one (the i-th
    unmatched row of one document with the i-th unmatched row of the other, in file order). The documents are
    paired only when at least ``LOG_MIN_MATCHED_ROWS`` rows match in order and the matches cover
    ``LOG_MIN_MATCHED_SHARE`` of the smaller document's undated rows (per facility and source): two months of one
    fleet, whose rows only share some ordinary quantities, are not a repeat. A finding is made for each matched
    pair of rows, nothing else. So a single undated receipt or register row is never flagged by this check (nothing
    separates a repeat from two fill-ups of one size), nor is a row repeated inside one document, nor a copy of fewer than
    ``LOG_MIN_ROWS_ANY_ORDER`` rows whose rows were sorted differently. A later copy is paired with the first
    document it repeats only. Refrigerant rows with no equipment id, and rows with no quantity (or zero), are
    left out. Matches that span fewer than ``LOG_MIN_DISTINCT_ROWS`` different rows (a log of one or two repeated
    values, such as 8 gal on every row) are not a repeat."""

    parts: dict[tuple[str, str], dict[str, list[tuple[int, EvidenceRecord]]]] = defaultdict(lambda: defaultdict(list))
    for position, r in enumerate(records):
        if r.category not in UNDATED_ROW_CATEGORIES or r.start is not None or r.end is not None:
            continue
        if not r.amounts or r.amounts[0] is None or r.amounts[0] == 0:
            continue  # the quantity amount only: an equal capacity does not make a row
        if r.category == "fugitive_refrigerants" and not r.meter:
            continue  # no equipment id: two units with the same charge cannot be told from a repeat
        parts[(r.category, r.facility.lower())][r.document_id].append((position, r))

    def match_key(r: EvidenceRecord) -> tuple[Any, ...]:
        return ((r.item or "").lower(), tuple(None if a is None else round(a, 6) for a in r.amounts),
                (r.unit or "").lower())

    out: list[dict[str, Any]] = []
    for by_document in parts.values():
        documents = sorted(by_document)
        for n, later in enumerate(documents):
            for earlier in documents[:n]:  # a copy is shown against the first document it repeats, not each copy
                pairs = _repeat_of(by_document[earlier], by_document[later], match_key)
                if pairs is None:
                    continue
                smaller = min(len(by_document[earlier]), len(by_document[later]))
                for a, b in pairs:
                    message = (f"{a.label} and {b.label} give no date, and have the same {_source_name(a)} "
                               f"quantity and unit, like {len(pairs)} of the {smaller} rows of the smaller file: "
                               "they may be one log uploaded twice, counted twice. Mark one as a duplicate if so, "
                               "or say they are separate rows.")
                    out.append(_finding("Q-003", "duplicate_counting_risk", "review", [a, b], message,
                                        pairs=[(a, b)], undated=True, matching_records=len(pairs)))
                break
    return out


def _repeat_of(one: list[tuple[int, EvidenceRecord]], other: list[tuple[int, EvidenceRecord]],
               match_key: Any) -> list[tuple[EvidenceRecord, EvidenceRecord]] | None:
    """The matched row pairs when ``other`` repeats ``one`` (see ``_undated_row_duplicates``), else None."""

    keyed: dict[tuple[Any, ...], list[tuple[int, EvidenceRecord]]] = defaultdict(list)
    for entry in other:
        keyed[match_key(entry[1])].append(entry)
    taken: set[int] = set()
    found: list[tuple[tuple[int, EvidenceRecord], tuple[int, EvidenceRecord]]] = []
    for entry in one:
        mate = next((x for x in keyed.get(match_key(entry[1]), [])
                     if x[0] not in taken and not _told_apart(entry[1], x[1])), None)
        if mate is not None:
            taken.add(mate[0])
            found.append((entry, mate))
    smaller = min(len(one), len(other))

    def varied(pairs: list[tuple[EvidenceRecord, EvidenceRecord]]) -> bool:
        # A log of one or two repeated values (a cylinder log of 8 gal a row) carries no sign that it is a copy.
        return len({(match_key(a), (a.meter or "").lower()) for a, _ in pairs}) >= LOG_MIN_DISTINCT_ROWS

    if len(one) == len(other) == len(found) and smaller >= LOG_MIN_ROWS_ANY_ORDER:
        everything = [(a[1], b[1]) for a, b in found]  # every row matches, in any order, in two logs of this size
        return everything if varied(everything) else None
    rank = {position: k for k, (position, _) in enumerate(other)}
    matches = [found[i] for i in _longest_in_order([(a[0], rank[b[0]]) for a, b in found])]
    if len(matches) < LOG_MIN_MATCHED_ROWS or len(matches) < LOG_MIN_MATCHED_SHARE * smaller:
        return None
    in_order = [(a[1], b[1]) for a, b in matches]
    return in_order if varied(in_order) else None


# =========================================================================================
# BE-15c: flags on the records, resolutions, open items
# =========================================================================================
DUPLICATE_TRIGGERS = frozenset({
    "duplicate_counting_risk", "same_document_reuploaded_with_different_file_name",
    "duplicate_period_amount_with_different_invoice_id", "duplicate_statement_in_same_file"})
OVERLAP_TRIGGERS = frozenset({"overlap_same_source_different_document_id", "overlapping_period"})
RESOLUTIONS = ("not_duplicate", "separate_meters")  # a resolution that clears the finding ("reopen" removes it)


def is_flagged(finding: dict[str, Any]) -> bool:
    """A duplicate or overlap finding: it flags its records and can be resolved."""

    return "record_pairs" in finding


def _signature(finding: dict[str, Any], by_key: dict[str, EvidenceRecord], by_name: bool = False) -> str:
    """What the finding is about, as the records now read: a resolution made on other values is stale. ``by_name``: with
    the facility's name in place of its id, as it was made before."""

    parts: list[str] = []
    for ref in sorted(finding["record_refs"], key=lambda r: r["record_key"]):
        r = by_key.get(ref["record_key"])
        if r is None:
            parts.append(ref["record_key"])
            continue
        parts.append(repr((ref["record_key"], r.start, r.end, r.amounts, (r.unit or "").lower(), r.account, r.meter,
                           r.bill_ids, r.facility.lower() if by_name or not r.site else r.site, (r.item or "").lower())))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:20]


def signature_of(finding: dict[str, Any], records: list[EvidenceRecord]) -> str:
    return _signature(finding, {_key(r): r for r in records})


def _apply_resolutions(findings: list[dict[str, Any]], records: list[EvidenceRecord],
                       resolutions: dict[str, dict[str, Any]] | None) -> None:
    """Sets ``resolved`` (who, when, which resolution, why; None when open), ``stale_resolution`` (a resolution made
    on records that have since changed: the finding is open again), ``settled`` (a record of the pair was rejected, so
    it counts nowhere and the pair is no risk) and ``open`` (the finding keeps its category from being complete) on
    each duplicate or overlap finding. Nothing here sets a record aside or changes a number."""

    by_key = {_key(r): r for r in records}
    for f in findings:
        if not is_flagged(f):
            continue
        f["resolved"], f["open"], f["signature"] = None, False, _signature(f, by_key)
        if any(by_key[ref["record_key"]].rejected for ref in f["record_refs"] if ref["record_key"] in by_key):
            f["settled"] = "record_rejected"
            continue
        stored = (resolutions or {}).get(f["id"])
        if stored and stored.get("resolution") in RESOLUTIONS:
            note = {"by": stored.get("by"), "at": stored.get("at"), "resolution": stored["resolution"],
                    "reason": stored.get("reason")}
            if stored.get("signature") in (f["signature"], _signature(f, by_key, by_name=True)):
                f["resolved"] = note
                continue
            f["stale_resolution"] = note
        # Every possible duplicate holds its category; an overlap of different accounts only when it is a warning.
        f["open"] = f["trigger"] in DUPLICATE_TRIGGERS or f["severity"] == "warning"


def flags_by_record(findings: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """record key -> the flags on that record: ``possible_duplicate_of`` or ``overlaps_with``, with the other
    record's key, document and label and the reason, and whether the pair is resolved or still open."""

    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in findings:
        if not is_flagged(f) or f.get("settled"):
            continue
        refs = {r["record_key"]: r for r in f["record_refs"]}
        name = "possible_duplicate_of" if f["trigger"] in DUPLICATE_TRIGGERS else "overlaps_with"
        for a, b in f["record_pairs"]:
            for mine, other in ((a, b), (b, a)):
                out[mine].append({
                    "finding_id": f["id"], "flag": name, "trigger": f["trigger"], "severity": f["severity"],
                    "other_record_key": other, "other_document_id": refs[other]["document_id"],
                    "other_label": refs[other]["label"], "reason": f["message"], "title": f.get("title"),
                    "resolved": f["resolved"], "open": f["open"]})
    return dict(out)


def flags_of(flags: dict[str, list[dict[str, Any]]], keys: list[str]) -> list[dict[str, Any]]:
    """The flags of one row: a record's own (one key), or for a document's accepted total those of every record it
    counts, each finding once."""

    if len(keys) == 1:
        return flags.get(keys[0], [])
    out: dict[str, dict[str, Any]] = {}
    for key in keys:
        for flag in flags.get(key, []):
            out.setdefault(flag["finding_id"], flag)
    return list(out.values())


def open_items(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One ``needs_input`` entry per unresolved possible duplicate: its category is never shown as complete."""

    return [{"kind": "possible_double_count", "key": f["id"], "finding_id": f["id"], "category": f["category"],
             "message": f["message"], "title": f.get("title"), "trigger": f["trigger"],
             "document_refs": f.get("document_refs", [])} for f in findings if f.get("open")]


# =========================================================================================
# Q-005 cross-year, N-003 missing service period
# =========================================================================================
_NOT_COUNTED_WHY = {
    "off_line": "it is not on a calculation line",
    "held": "it is held until a reviewer decides",
    "no_figure": "its calculation line has no figure",
    "montreal_gas": "it is a CFC or HCFC (Montreal Protocol gas), reported outside Scope 1",
    "outside_seven_gas": "it is not one of the seven gases, so it is not counted in Scope 1",
}


def _counting(record: EvidenceRecord) -> str:
    """One sentence on what the totals do with this record."""

    if record.count_state == "in_full":
        return "It is counted in full because it was accepted."
    if record.count_state == "rejected":
        return "It is rejected, so it is not counted."
    if record.count_state == "needs_evidence":
        return "It needs more evidence, so it is not counted."
    if record.count_state == "not_counted":
        why = _NOT_COUNTED_WHY.get(record.not_counted_reason or "", "it is in no total")
        return f"It is accepted but not counted: {why}."
    return "It is not accepted, so it is not counted; once accepted and on a line it would be counted in full."


def _counted_detail(record: EvidenceRecord) -> dict[str, Any]:
    out: dict[str, Any] = {"counted": record.count_state}
    if record.count_state == "not_counted":
        out["not_counted_reason"] = record.not_counted_reason or "other"
    return out


OUTSIDE_PERIOD = "outside_period"  # Q-005 trigger; ``detail.counted`` carries what the totals do with the record(s)
LEGACY_OUTSIDE_PERIOD = "outside_period_counted"  # its id before 4 Dec 2026: read as the same trigger, never written


def _cutoff(records: list[EvidenceRecord], period: tuple[date, date] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    dated: dict[tuple[str, str, str | None], list[tuple[EvidenceRecord, tuple[date, date]]]] = {}
    for record in map(_as_corrected, records):
        counting = _counting(record)
        detail = _counted_detail(record)
        if not record.periodic:
            # A delivery, fuel-card transaction or service event is dated, not a bill for a period: it can only lie
            # outside the reporting period (a day cannot cross its edge), and it counts as accepted all the same.
            span = _span(record)
            if period is not None and span is not None and not record.date_missing and _overlap_days(span, period) == 0:
                dated.setdefault((record.document_id, record.count_state, record.not_counted_reason), []).append(
                    (record, span))
            continue
        if record.date_missing or (record.start is None and record.end is None):
            tail = "so it is counted in full" if record.count_state == "in_full" else None
            message = (f"{record.label}: the bill has no accepted service period, {tail}. Check the dates it covers."
                       if tail else
                       f"{record.label}: the bill has no accepted service period. {counting} Check the dates it covers.")
            out.append(_finding("N-003", "date_missing", "review", [record], message, **detail))
            continue
        span = _span(record)
        if period is None or span is None:
            continue
        crosses = span[0] < period[0] <= span[1] or span[0] <= period[1] < span[1]
        days = (span[1] - span[0]).days + 1
        inside = _overlap_days(span, period)
        if inside == 0:
            dated.setdefault((record.document_id, record.count_state, record.not_counted_reason), []).append(
                    (record, span))
            continue
        if not crosses:
            continue
        share = round(100 * inside / days, 1)
        how = "The accepted amount is counted in full." if record.count_state == "in_full" else counting
        message = (f"{record.label} runs {span[0].isoformat()} to {span[1].isoformat()} ({days} days); "
                   f"{inside} days ({share}%) fall in the reporting period. {how} "
                   "Confirm that is right for this bill.")
        out.append(_finding("Q-005", "cross_year_counted_in_full", "info", [record], message,
                            summary=f"{inside} of {days} days in the period",
                            days_inside=inside, days_total=days, share_percent=share, **detail))
    if period is None:
        return out  # nothing is outside a period that is not set
    for group in dated.values():  # one finding per document (and counted state), not one per bill or transaction
        first = group[0][0]
        counting = _counting(first)
        dates = sorted({d for _, span in group for d in (span[0], span[1])})
        when = (dates[0].isoformat() if dates[0] == dates[-1] else f"{dates[0].isoformat()} to {dates[-1].isoformat()}")
        all_dated = all(not r.periodic for r, _ in group)
        if len(group) == 1:
            what = f"{first.label} is dated {when}" if all_dated else f"{first.label} runs {when}"
            belongs = "this record belongs" if all_dated else "this bill belongs"
        else:
            what = f"{first.file_name}: {len(group)} records are dated {when}" if all_dated else \
                f"{first.file_name}: {len(group)} records run {when}"
            belongs = "these records belong"
        message = (f"{what}, outside the reporting period ({period[0].isoformat()} to {period[1].isoformat()}). "
                   f"{counting} Check that {belongs} to this engagement.")
        extra: dict[str, Any] = {"dated": True} if all_dated else {}
        if len(group) == 1 and not all_dated:
            extra["days_total"] = (group[0][1][1] - group[0][1][0]).days + 1
        out.append(_finding("Q-005", OUTSIDE_PERIOD, "warning", [r for r, _ in group], message,
                            summary=_short_range(dates[0], dates[-1]),
                            days_inside=0, records_outside=len(group),
                            first_date=dates[0].isoformat(), last_date=dates[-1].isoformat(),
                            **extra, **_counted_detail(first)))
    return out


# =========================================================================================
# Public
# =========================================================================================
def run_checks(records: list[EvidenceRecord], period: tuple[date | None, date | None],
               resolutions: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Every finding, warnings first. ``resolutions``: the user's resolutions of duplicate and overlap findings,
    by finding id (``{resolution, reason, by, at, signature}``)."""

    reporting = (period[0], period[1]) if period[0] is not None and period[1] is not None else None
    periodic: dict[tuple[str, str, str | None], list[EvidenceRecord]] = defaultdict(list)
    for record in records:
        if record.periodic:
            periodic[(record.category, record.facility.lower(), (record.item or "").lower() or None)].append(record)
    duplicates, duplicate_pairs = _duplicates(records)
    revisions, revision_pairs = _revisions(records)
    findings = [
        *duplicates,
        *_undated_duplicates(records),
        *_undated_row_duplicates(records),
        *revisions,
        *_overlaps(periodic, duplicate_pairs | revision_pairs),
        *(_completeness(periodic, reporting) if reporting else []),
        *_cutoff(records, reporting),
    ]
    order = {"warning": 0, "review": 1, "info": 2}
    findings = sorted(findings, key=lambda f: order[f["severity"]])
    _apply_resolutions(findings, records, resolutions)
    return findings
