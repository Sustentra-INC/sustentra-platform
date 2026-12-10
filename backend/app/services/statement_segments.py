"""Where one statement ends and the next begins, in a file that holds several (EXT-015).

A utility sends an annual package, or a client scans a stack of bills into one PDF: twelve monthly
statements in one file. Read as a single bill it gives one record, for the first statement only.
Here the rows (as the extractors build them, with their pages) are cut into one part per statement,
and each part is then read like the single bill it is. A wrong cut is worse than no cut (a quantity
paired with another month's period, or one bill counted twice), so the rules are strict and a cut that
is not clean is not made:

- A statement's period is a labelled period line ("Billing Period: 12/16/2024 - 01/15/2025") whose value
  begins with its first date. When a file prints several names for it (a billing period, a meter-read
  period a few days apart), only the name most lines carry counts. A line under an adjustment,
  restatement, prior-period, correction, history or summary heading is not a statement's period.
- Periods that overlap (two days or more), or start within a few days of each other, are the same
  statement: a summary page and its detail page state their periods a day apart.
- Statements run forward in time: a new period that starts before the previous statement's means the file
  is not read as a bundle (a newest-first bundle is read whole, with the note).
- A new part counts as a statement only when it repeats the first statement's title row or its account
  number; otherwise nothing is split.
- A new statement starts at the top of a page. The one exception is a page that also holds the earlier
  statement's usage table: there the new one must start at a title line that repeats the first
  statement's title ("Electric Service Statement"; a title line may have several cells).
- If the file holds two or more statements by those periods but a cut would not be clean, nothing is
  split: ``Split.note`` says so, and the caller reads the file whole and passes the note on.

Pure and layout-only: it reads no values. Each part's rows are renumbered from 0.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

from backend.app.domain import fuel_units
from backend.app.services.stationary_combustion_extractor import (
    ACCOUNT_LABELS,
    RANGE_PERIOD_LABELS,
    Cell,
    Row,
    _norm,
    parse_date,
    parse_dates,
)

# "period" alone also heads columns and sentences ("reporting period"); a statement's period is named.
_PERIOD_LABELS = tuple(sorted(
    {label for group in RANGE_PERIOD_LABELS for label in group if label != "period"},
    key=lambda label: (-len(label), label)))  # longest first, then by name: the same order in every process
_FROM_PREFIX_RE = re.compile(r"^\s*from\b\s*:?\s*", re.IGNORECASE)
_TITLE_RE = re.compile(r"\b(?:statement|invoice|bill)\b")
_TITLE_MAX_WORDS = 8
_TITLE_REACH = 14  # how far above its period line a statement's title can sit
_HEADING_REACH = 8  # how far above a period line its heading is looked for
# A period under one of these headings restates, compares or lists periods; it does not start a statement
# ("Your Previous Bill", "Usage Comparison", "Last Year", "Budget Plan Detail", "Prior Period Adjustment").
_NOT_A_STATEMENT_RE = re.compile(
    r"\b(adjustment|adjustments|restatement|restated|correction|corrected|comparison|compare|compared|"
    r"previous|prior|last (?:year|month|bill|period)|budget|plan detail|history|summary)\b")
# Of those, the words that name a restatement outright. "summary" and "budget" alone can head every page of a
# real bundle ("Bill Summary", "Budget Billing Plan Customer"): see ``_statement_headings``.
_STRONG_RE = re.compile(
    r"\b(adjustment|adjustments|restatement|restated|correction|corrected|comparison|compare|compared|"
    r"previous|prior|last (?:year|month|bill|period)|plan detail|history|summary of accounts)\b")
_PAGE_HEADING_ROWS = 5  # a page's heading is among its first rows
SAME_STATEMENT_OVERLAP_DAYS = 2  # periods sharing this many days or more are one statement
SAME_STATEMENT_START_DAYS = 5  # periods starting this close are one statement

SPLIT_NOTE = ("This file may hold more than one statement, but it was read as one. "
              "Check the billing periods.")


@dataclass(frozen=True)
class Split:
    """``parts``: one row list per statement; None when the file is read whole. ``note``: to tell the
    reviewer when the file may hold more statements than were told apart (it was not cut, periods that
    differ were taken for one statement, or period lines were left out as restatements); None when the
    periods leave no doubt. ``summaries``: which parts are statements of account (see ``split_statements``)."""

    parts: list[list[Row]] | None
    note: str | None = None
    summaries: tuple[bool, ...] = ()  # per part: a statement of account listing the file's invoices


def _labelled_period(row: Row) -> tuple[str, tuple[str, str]] | None:
    """(label, (start, end)) when the row is a labelled billing-period line, else None. The value must
    begin with its first date, so "Billing period adjustment: ..." or "Next read date" are not periods."""

    for at, cell in enumerate(row.cells):
        text = _norm(cell.text)
        for label in _PERIOD_LABELS:
            if text.startswith(label) and (len(text) == len(label) or text[len(label)] in ": "):
                after = cell.text[len(label):].lstrip(" :")
                value = after if after.strip() else " ".join(c.text for c in row.cells[at + 1: at + 2])
                value = _FROM_PREFIX_RE.sub("", value)  # "Service period From: Apr 01, 2025 To: Apr 30, 2025"
                first = parse_date(value)
                dates = parse_dates(value)
                if first is not None and first[1] == 0 and len(dates) >= 2:
                    return label, (dates[0], dates[1])
                break
    return None


# A period printed as a table, not on a labelled line: "Meter | From | To | Days | Usage" over
# "GM-7731904 | 01/01/2025 | 01/31/2025 | 31 | 3,964 therm". Only plain start and end headings count (not the
# read dates of a meter), and only the first data row under the header: a usage-history table lists many periods
# under one heading and does not start a statement per line.
_TABLE_PERIOD_LABEL = "from/to table"
_TABLE_START_HEADS = frozenset({"from", "from date", "start", "start date", "service from", "period start",
                                "billing period start", "bill start", "bill start date", "service start"})
_TABLE_END_HEADS = frozenset({"to", "to date", "end", "end date", "service to", "period end", "billing period end",
                              "bill end", "bill end date", "through", "service end"})
_TABLE_DATA_REACH = 2  # the data row is the next one (a blank gap row aside)


def _cell_date(text: str) -> str | None:
    """The ISO date when the cell holds nothing but a date."""

    found = parse_date(text)
    if found is None or found[1] != 0 or text[found[2]:].strip(" ,"):
        return None
    return found[0]


def _same_column(header: Row, at: int, data: Row) -> Cell | None:
    """The cell of ``data`` that sits under the ``at``-th cell of ``header``: by position on the page when both
    are laid out, else by index when both rows have the same number of cells."""

    cell = header.cells[at]
    if cell.box is not None:
        centre = cell.left + (cell.right - cell.left) / 2
        under = [c for c in data.cells if c.box is not None and c.left - 0.01 <= centre <= c.right + 0.01]
        if len(under) == 1:
            return under[0]
        if under or any(c.box is not None for c in data.cells):
            return None
    return data.cells[at] if len(data.cells) == len(header.cells) else None


def _table_period(rows: Sequence[Row], at: int) -> tuple[str, str] | None:
    """(start, end) when ``rows[at]`` is a data row whose From and To cells (under such headings in the row above)
    hold the two ends of a period."""

    header = rows[at - 1] if at > 0 else None
    row = rows[at]
    if header is None or header.page != row.page or len(header.cells) < 2:
        return None
    heads = [_norm(c.text).strip(" :") for c in header.cells]
    starts = [i for i, h in enumerate(heads) if h in _TABLE_START_HEADS]
    ends = [i for i, h in enumerate(heads) if h in _TABLE_END_HEADS]
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        return None
    first, last = _same_column(header, starts[0], row), _same_column(header, ends[0], row)
    if first is None or last is None:
        return None
    start, end = _cell_date(first.text), _cell_date(last.text)
    if start is None or end is None or end < start:
        return None
    return start, end


def _period_line(rows: Sequence[Row], at: int) -> tuple[str, tuple[str, str]] | None:
    """The period a row states: a labelled period line, else the first data row of a From/To table."""

    found = _labelled_period(rows[at])
    if found is not None:
        return found
    table = _table_period(rows, at)
    return (_TABLE_PERIOD_LABEL, table) if table is not None else None


def statement_period(row: Row) -> tuple[str, str] | None:
    """(start, end) ISO dates when the row is a labelled billing-period line, else None."""

    found = _labelled_period(row)
    return found[1] if found else None


def _is_heading(row: Row) -> bool:
    """A short line of words with no figures: a section heading, not a value line."""

    text = " ".join(_norm(c.text) for c in row.cells)
    return bool(text) and len(row.cells) <= 2 and len(text.split()) <= 8 and not re.search(r"\d|\$", text) \
        and ":" not in text


def _row_text(row: Row) -> str:
    return " ".join(_norm(c.text) for c in row.cells)


def _restates(row: Row) -> bool:
    return _NOT_A_STATEMENT_RE.search(_row_text(row)) is not None


def _restating_heading(rows: Sequence[Row], at: int) -> tuple[str, bool] | None:
    """(heading text, whether it names a restatement outright) when the period line sits under a heading that
    restates, compares or lists periods: the nearest heading above it on its page, or any cell of the page's
    first rows (a heading can sit in a logo | utility | heading row, or carry a colon)."""

    first = next(i for i, r in enumerate(rows) if r.page == rows[at].page)
    for above in range(at - 1, max(at - _HEADING_REACH, first - 1) - 1, -1):
        if _is_heading(rows[above]):
            if _restates(rows[above]):
                return _row_text(rows[above]), _STRONG_RE.search(_row_text(rows[above])) is not None
            break
    for row in rows[first:min(at, first + _PAGE_HEADING_ROWS)]:
        if _restates(row):
            return _row_text(row), _STRONG_RE.search(_row_text(row)) is not None
    return None


def _statement_headings(rows: Sequence[Row], infos: list[tuple[int, tuple[str, tuple[str, str]],
                                                               tuple[str, bool] | None]]) -> set[str]:
    """Headings that only look like a restatement: "Bill Summary" or "Budget Billing Plan Customer" printed on
    every statement. A heading without a strongly restating word, on two or more pages that each state a
    different period and an account number (or a title of their own), is a statement's own heading, but only
    when the page of the file's first period line carries it too: appendix pages headed "Budget Billing
    Summary" after a bill that does not are restatements."""

    pages: dict[str, dict[int, set[tuple[str, str]]]] = {}
    for at, (_, period), restating in infos:
        if restating is not None and not restating[1]:
            pages.setdefault(restating[0], {}).setdefault(rows[at].page or 0, set()).add(period)
    first_heading = infos[0][2][0] if infos and infos[0][2] is not None else None
    out: set[str] = set()
    for heading, by_page in pages.items():
        periods = {p for found in by_page.values() for p in found}
        if heading != first_heading or len(by_page) < 2 or len(periods) < 2:
            continue
        if all(_accounts([r for r in rows if (r.page or 0) == page])
               or any((t := _title_text(r)) is not None and t != heading
                      for r in rows if (r.page or 0) == page) for page in by_page):
            out.add(heading)
    return out


def _days(iso: str) -> date:
    return date.fromisoformat(iso)


def _same_statement(first: tuple[str, str], other: tuple[str, str]) -> bool:
    """Periods that overlap, or start within a few days of each other, belong to one statement."""

    try:
        start_a, end_a, start_b, end_b = _days(first[0]), _days(first[1]), _days(other[0]), _days(other[1])
    except ValueError:
        return True  # an unreadable date is never grounds for a cut
    overlap = (min(end_a, end_b) - max(start_a, start_b)).days + 1
    return overlap >= SAME_STATEMENT_OVERLAP_DAYS or abs((start_a - start_b).days) <= SAME_STATEMENT_START_DAYS


def _fills_a_gap(period: tuple[str, str], others: list[tuple[str, str]]) -> bool:
    """Whether ``period`` follows one of ``others`` and is followed by another, with no gap between them."""

    try:
        start, end = _days(period[0]), _days(period[1])
        after = any(0 <= (start - _days(o[1])).days <= 1 for o in others)
        before = any(0 <= (_days(o[0]) - end).days <= 1 for o in others)
    except ValueError:
        return False
    return after and before


def _runs_backward(previous: tuple[str, str], period: tuple[str, str]) -> bool:
    """True when a statement's period starts before the previous statement's: statements are in time order,
    while a restated or earlier period points back (a newest-first bundle is read whole and flagged)."""

    try:
        return _days(period[0]) < _days(previous[0])
    except ValueError:
        return False


def _title_text(row: Row) -> str | None:
    """The statement title a row carries ("Your Electric Service Statement"), whatever else is on the row."""

    for cell in row.cells:
        text = _norm(cell.text)
        if _TITLE_RE.search(text) and len(text.split()) <= _TITLE_MAX_WORDS and not re.search(r"\d", text):
            return text
    return None


_NOT_AN_ACCOUNT_RE = re.compile(
    r"\b(?:po|p\.o\.?|box|suite|ste|street|st|avenue|ave|road|rd|drive|dr|invoice|statement|inv)\b|,")


def _account_like(value: str) -> bool:
    """A value under an account heading is an account number: it has a digit, and is no address, PO box or invoice."""

    return bool(re.search(r"\d", value)) and _NOT_AN_ACCOUNT_RE.search(value.lower()) is None


def _accounts(rows: Sequence[Row]) -> set[str]:
    """The account numbers a run of rows states ("Account Number: 4471-20983-6")."""

    labels = {label for group in ACCOUNT_LABELS for label in group}
    found: set[str] = set()
    for position, row in enumerate(rows):
        for at, cell in enumerate(row.cells):
            text = _norm(cell.text).rstrip(":").strip()
            value = None
            if text in labels:
                value = " ".join(c.text for c in row.cells[at + 1: at + 2])
                if not re.search(r"\d", value) and position + 1 < len(rows):
                    # "ACCOUNT NUMBER | STATEMENT # | ..." over "31-770912 | 7091225010 | ...": the value is under its heading
                    under = _same_column(row, at, rows[position + 1]) if rows[position + 1].page == row.page else None
                    value = under.text if under is not None and _account_like(under.text) else value
            else:
                for label in labels:
                    if _norm(cell.text).startswith(label + ":"):
                        value = cell.text.split(":", 1)[1]
                        break
            if value and re.search(r"\d", value):
                found.add(re.sub(r"\s+", "", value).lower())
    return found


# A figure on its own ("1,000", "5,130"), not a part of an identifier ("GGE-61-0047712" is an account, not gasoline gallons).
_STANDALONE_NUMBER = re.compile(r"(?<![\w-])\d[\d,]*(?:\.\d+)?(?![\w-])")


def _has_usage_table_row(row: Row) -> bool:
    """A table row with a figure and its unit ("WEC-1  Total kWh  1,000  2,000  1,000 kWh")."""

    return len(row.cells) >= 3 and any(
        _STANDALONE_NUMBER.search(cell.text) and fuel_units.find_unit(cell.text) is not None for cell in row.cells)


def _split_invoices(rows: Sequence[Row]) -> Split:
    """The rows cut into one list per statement, or ``Split(None)`` (with a note when the file looks like
    several statements but could not be cut cleanly)."""

    # a From/To table's own heading row ("Meter | From | To | Previous | Usage") is not a restating heading above it
    infos = [(at, found, _restating_heading(rows, at - 1 if found[0] == _TABLE_PERIOD_LABEL else at))
             for at in range(len(rows)) if (found := _period_line(rows, at)) is not None]
    real = _statement_headings(rows, infos)
    labelled = [(at, found) for at, found, restating in infos if restating is None or restating[0] in real]
    left_out = {found[1] for _, found, restating in infos if restating is not None and restating[0] not in real}
    if not labelled:
        return Split(None, SPLIT_NOTE if left_out else None)  # every period line was taken for a restatement
    counts: dict[str, int] = {}
    for _, (name, _) in labelled:
        if name != _TABLE_PERIOD_LABEL:
            counts[name] = counts.get(name, 0) + 1
    table = [(at, period) for at, (name, period) in labelled if name == _TABLE_PERIOD_LABEL]
    if counts:
        label = max(counts, key=lambda name: (counts[name], -_PERIOD_LABELS.index(name)))
        periods = [(at, period) for at, (name, period) in labelled if name == label]
    else:
        periods = []
    # A From/To table is the weakest way a statement prints its period: its periods count where no labelled period
    # already states the same statement (a bundle whose statements word it differently)
    periods = sorted([*periods, *((at, period) for at, period in table
                                  if not any(_same_statement(other, period) for _, other in periods))])
    if table:
        # A period under a heading that only might restate ("Account Summary", a word no real restatement needs) is
        # a statement's own when it fills the gap between two statements that the table states: it ends the day
        # before the next one starts and starts the day after the previous one ended.
        weak = [(at, found[1]) for at, found, restating in infos
                if restating is not None and restating[0] not in real and not restating[1]]
        for at, period in weak:
            if period not in {p for _, p in periods} and _fills_a_gap(period, [p for _, p in periods]):
                periods = sorted([*periods, (at, period)])
                left_out = left_out - {period}
    if table and left_out - {period for _, period in periods}:
        # a period line was taken for a restatement and no statement states it: with a table's periods only, a
        # statement the cut cannot see would be run into its neighbour and lost
        return Split(None, SPLIT_NOTE)

    # where each new statement's period line sits (a period the current statement already states is not new)
    def page_accounts(at: int) -> set[str]:
        return _accounts([r for r in rows if r.page == rows[at].page])

    firsts = [periods[0]]
    merged = False  # a period that differs from its statement's but was taken for the same statement
    for at, period in periods[1:]:
        before, here = page_accounts(firsts[-1][0]), page_accounts(at)
        if before and here and not before & here:
            firsts.append((at, period))  # another account is another statement, whatever its period
        elif not _same_statement(firsts[-1][1], period):
            if _runs_backward(firsts[-1][1], period):
                return Split(None, SPLIT_NOTE)  # a bundle runs forward in time; this one does not
            firsts.append((at, period))
        elif period != firsts[-1][1]:
            merged = True
    # Two real statements can overlap or start days apart, and a period line left out as a restatement may have
    # been a statement's own: either way the reviewer is told.
    note = SPLIT_NOTE if merged or (left_out - {period for _, period in periods}) else None
    if len(firsts) < 2:
        return Split(None, note)

    title = next((t for i in range(firsts[0][0], max(firsts[0][0] - _TITLE_REACH, -1) - 1, -1)
                  if (t := _title_text(rows[i])) is not None), None)
    starts = [0]
    for number, (at, _) in enumerate(firsts[1:], start=1):
        row = rows[at]
        page_first = next(i for i, r in enumerate(rows) if r.page == row.page)
        previous_at = firsts[number - 1][0]
        fresh_page = rows[previous_at].page != row.page and not any(_has_usage_table_row(r) for r in
                                                                       rows[page_first:at])
        if fresh_page:
            starts.append(page_first)  # the new statement starts at the top of a page
            continue
        floor = max(previous_at + 1, page_first, at - _TITLE_REACH)
        start = next((i for i in range(at - 1, floor - 1, -1)
                      if title is not None and _title_text(rows[i]) == title), None)
        if start is None:
            return Split(None, SPLIT_NOTE)  # two statements share the page and nothing marks where one ends
        starts.append(start)
    bounds = [*starts, len(rows)]
    # The readers address rows by ``row.index`` as a position in the list they are given, so each part's
    # rows are renumbered from 0 (the cells are shared, nothing is copied).
    parts = [[replace(row, index=n) for n, row in enumerate(rows[bounds[i]:bounds[i + 1]])]
             for i in range(len(starts)) if bounds[i] < bounds[i + 1]]
    # A new part is a statement only when it repeats the first one's title or its account number: a page that
    # merely carries a billing-period line and a total (a previous bill, a comparison) is not one.
    first_accounts = _accounts(parts[0])
    for part in parts[1:]:
        titles = {t for r in part if (t := _title_text(r)) is not None}
        if not ((title is not None and title in titles) or (first_accounts & _accounts(part))):
            return Split(None, SPLIT_NOTE)
    return Split(parts, note)


# A "Statement of Account" lists the invoices it summarises: it is not a statement of usage of its own, and it
# is never part of an invoice. Only that heading, as a title line near the top of a page that lists two or more
# invoices (their numbers or billing periods), is one: a real bill headed "Your Account Statement" or "Account
# Summary" is not.
_ACCOUNT_SUMMARY_RE = re.compile(r"^(?:your |the )?statements? of accounts?$")
_INVOICE_NUMBER_RE = re.compile(r"\binvoice\s*(?:no\.?|number|#)?\s*[:#]?\s*([a-z0-9][a-z0-9-]{2,})", re.IGNORECASE)


# A date column that names another date than a period's end ("Statement date", "Payment due"): two dates under such
# headings are the bill's own dates, not a period.
_OTHER_DATE_HEAD_RE = re.compile(
    r"\b(?:due|statement|invoice|bill|issue|issued|mail|mailed|print|printed|posted|payment|paid|read|reading|"
    r"disconnect|cutoff|cut-off)\b")


def _head_over(header: Row, data: Row, cell: Cell) -> str | None:
    """The text of the cell of ``header`` over ``cell`` of ``data``: by position on the page when laid out, else by
    index when both rows have the same number of cells."""

    if cell.box is not None:
        centre = cell.left + (cell.right - cell.left) / 2
        over = [h for h in header.cells if h.box is not None and h.left - 0.01 <= centre <= h.right + 0.01]
        return _norm(over[0].text) if len(over) == 1 else None
    if len(header.cells) == len(data.cells):
        return _norm(header.cells[data.cells.index(cell)].text)
    return None


def _is_other_dates(header: Row | None, row: Row) -> bool:
    """Whether the dates of ``row`` sit under headings that name other dates (Statement date, Payment due)."""

    if header is None or header.page != row.page:
        return False
    dated = [c for c in row.cells if parse_date(c.text) is not None]
    heads = [h for c in dated if (h := _head_over(header, row, c)) is not None]
    return any(_OTHER_DATE_HEAD_RE.search(h) for h in heads)


def _page_ranges(page_rows: Sequence[Row]) -> set[tuple[str, str]]:
    """The billing periods (two dates in one cell or one row) a page prints."""

    found: set[tuple[str, str]] = set()
    for at, row in enumerate(page_rows):
        for cell in [*row.cells, None]:
            if cell is None and _is_other_dates(page_rows[at - 1] if at else None, row):
                continue
            dates = parse_dates(cell.text if cell is not None else row.text)
            if len(dates) >= 2:
                found.add((dates[0], dates[1]))
    return found


def account_summary_pages(rows: Sequence[Row]) -> set[int]:
    """The pages of a file that are a statement of account (whole file, before any cut)."""

    by_page: dict[int, list[Row]] = {}
    for row in rows:
        by_page.setdefault(row.page or 0, []).append(row)
    found: set[int] = set()
    for page, page_rows in by_page.items():
        titled = any(len(row.cells) <= 3 and any(_ACCOUNT_SUMMARY_RE.match(_norm(c.text)) for c in row.cells)
                     for row in page_rows[:_PAGE_HEADING_ROWS])
        if not titled:
            continue
        numbers = {m.group(1).lower() for row in page_rows for m in _INVOICE_NUMBER_RE.finditer(row.text)}
        if len(numbers) >= 2 or len(_page_ranges(page_rows)) >= 2:
            found.add(page)
            continue
        # one period, spanning the periods of two or more other statements of the same account in the file
        period, accounts = summary_period(page_rows), _accounts(page_rows)
        if period is None or not accounts:
            continue
        spanned = {p for other, other_rows in by_page.items() if other != page and accounts & _accounts(other_rows)
                   and (p := next((q for r in other_rows if (q := statement_period(r)) is not None), None)) is not None
                   and p != period and inside(p, period)}
        if len(spanned) >= 2:
            found.add(page)
    return found


def summary_period(rows: Sequence[Row]) -> tuple[str, str] | None:
    """What a statement of account covers: its own period line, else the span of the periods it lists."""

    own = next((p for r in rows if (p := statement_period(r)) is not None), None)
    listed = _page_ranges(rows)
    if own is not None:
        listed = listed | {own}
    if not listed:
        return None
    return min(start for start, _ in listed), max(end for _, end in listed)


def split_statements(rows: Sequence[Row]) -> Split:
    """The rows cut into one list per statement, or ``Split(None)`` (with a note when the file looks like
    several statements but could not be cut cleanly). A statement of account is found on the whole file first and
    is always a part of its own (``Split.summaries``), wherever it sits; the invoices are cut around it."""

    summary_pages = account_summary_pages(rows)
    if not summary_pages:
        return _split_invoices(rows)
    rest = [row for row in rows if (row.page or 0) not in summary_pages]
    if not rest:
        return Split(None)
    inner = _split_invoices(rest)
    segments: list[tuple[int, bool, list[Row]]] = []
    for part in inner.parts or [rest]:
        segments.append((part[0].page or 0, False, part))
    for page in sorted(summary_pages):
        segments.append((page, True, [row for row in rows if (row.page or 0) == page]))
    segments.sort(key=lambda seg: (seg[0], seg[1]))
    parts = [[replace(row, index=n) for n, row in enumerate(rows_)] for _, _, rows_ in segments]
    return Split(parts, inner.note, tuple(flag for _, flag, _ in segments))


def _covered(period: tuple[str, str], invoices: list[tuple[str, str]]) -> bool:
    """Whether the invoices' periods, end to end, run across the whole of ``period`` (give or take the few days a
    summary and its invoices state differently)."""

    try:
        reach = _days(period[0]) - timedelta(days=1)
        for start, end in sorted(invoices):
            if _days(start) - reach > timedelta(days=SAME_STATEMENT_START_DAYS + 1):
                return False  # a gap before this invoice
            reach = max(reach, _days(end))
        return reach >= _days(period[1]) - timedelta(days=SAME_STATEMENT_START_DAYS)
    except ValueError:
        return False


def inside(inner: tuple[str, str], outer: tuple[str, str]) -> bool:
    """Whether ``inner`` lies within ``outer``, or states it a few days off (a summary and its invoice)."""

    try:
        return (_days(outer[0]) <= _days(inner[0]) and _days(inner[1]) <= _days(outer[1])) \
            or _same_statement(outer, inner)
    except ValueError:
        return False


def covers(period: tuple[str, str], invoices: list[tuple[str, str]]) -> bool:
    return _covered(period, invoices)


def accounts_of(rows: Sequence[Row]) -> set[str]:
    return _accounts(rows)


# What a page prints as its own period, as opposed to a period it merely mentions: only a labelled range at the
# start of a cell ("Billing Period: ...", "Service Period", "Statement Period", "Read period"), on a row that
# does not look back (previous, last, prior, compared, same month last year, budget), and not under a heading
# that does. "Rates effective 01/01/2025 through 12/31/2025" or "Compared with your previous billing period:"
# supply nothing.
_WEAK_PERIOD_RE = re.compile(
    r"\b(previous|prior|last|compared|compare|comparison|same month|rates? effective|effective|budget|history|"
    r"average|adjustment|restated|restatement)\b")
_NOTICE_RE = re.compile(r"\b(notice|reminder|estimate|estimated|advice|interim|preview|quote|proforma|pro forma)\b")


def strong_period_row(page_rows: Sequence[Row]) -> Row | None:
    """The row of a page that states the page's own period (see above), else None."""

    for at, row in enumerate(page_rows):
        if _labelled_period(row) is None or _WEAK_PERIOD_RE.search(_row_text(row)):
            continue
        if _restating_heading(page_rows, at) is not None:
            continue
        return row
    for at, row in enumerate(page_rows):  # "Service From: ..." and "Service To: ..." on rows of their own
        if any(_norm(c.text).startswith("service from") for c in row.cells) and not _WEAK_PERIOD_RE.search(_row_text(row)) \
                and _restating_heading(page_rows, at) is None:
            return row
    return None


def is_notice_page(page_rows: Sequence[Row]) -> bool:
    """A page whose heading names it a notice, reminder or estimate: it states a period but is not a statement."""

    return any(_NOTICE_RE.search(_row_text(r)) for r in page_rows[:_PAGE_HEADING_ROWS])
