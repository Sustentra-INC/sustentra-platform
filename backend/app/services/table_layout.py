"""Layout reader for grid-like documents: spreadsheets, CSV/TSV files and Word tables.

Clients package evidence as they please: a sheet per facility next to a consolidated sheet, months down and sites across, a header
over two or three rows with merged group cells, the unit on a row of its own, a quarterly pivot, one row per site and month in
long format, a total row, a footer line, a decimal comma. This module finds the data table in such a document and reads it
as usage records, whatever the shape, using only what the table itself says:

* the header rows above the first data row (up to four, a merged group cell carried over the columns it spans) name each column;
* a column is a period (a month, a date, a quarter, a range), a start or an end, a facility, a unit, a stream (what is measured),
  a quantity, or something that is not usage at all (demand, degree days, cost, area, a ticket number);
* the unit comes from the column's own header, a row of units, a unit column, or one unit stated for the whole table;
* a total is never a record: a row or column that is labelled a total or equals the sum of the others is left out, and so is
  a sheet that only repeats the other sheets (a consolidated sheet);
* a decimal comma is told from a thousands comma by the numbers of the table itself.

Nothing here knows a file name, a fuel list or a facility. It reads rows without page geometry (``Cell.box`` empty): a PDF, whose
layout is read by the page layout engine, never comes here. The records it returns are the extractor's own ``UsageRecord``: the
type-specific extractors keep the ones whose unit and fuel they read, as they do for any other table.
"""

from __future__ import annotations

import bisect
import math
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Sequence

from backend.app.domain import fuel_units
from backend.app.services.stationary_combustion_extractor import (
    _MONTHS,
    _RunningSum,
    CONF_TABLE,
    Cell,
    Located,
    Row,
    UsageRecord,
    _BARE_PEAK,
    _NOT_USAGE_STRONG,
    _PLANNED_OR_ESTIMATED_HEADER,
    _QTY_EXCLUDE,
    _not_usage_header,
    _TIME_OF_USE,
    detect_fuel,
    is_use_count,
    parse_number,
    record_number,
    use_of_header,
)

MAX_HEADER_ROWS = 4
MIN_DATA_ROWS = 2
SUM_TOLERANCE = 0.005

_ENERGY_WORD = re.compile(
    r"\b(?:electricity|electric|power|kwh|mwh|gwh|natural gas|gas|therms?|propane|lpg|diesel|gasoline|petrol|fuel oil|heating oil|"
    r"kerosene|coal|biomass|steam|chilled water|hot water|fuel|energy)\b", re.I)
_NOT_USAGE = re.compile(
    r"\b(?:demand|kva|kvar|power factor|load factor|degree|hdd|cdd|temperature|temp|cost|costs|price|rate|rates|charge|charges|"
    r"bill|billed amount|amount due|dollars|usd|eur|sq\.? ?ft|square|floor|area|employees|headcount|hours|odometer|miles|"
    r"mileage|per|ticket|invoice|account|meter|supplier|vendor|notes?|comments?|remarks?|id|number|no\.?|pct|percent|share|%)\b|[$€£%/]",
    re.I)
_TOTAL_LABEL = re.compile(
    r"^\W*(?:(?:grand|sub|sheet|column|row|report|overall|annual|year|ytd)[- ]*)?totals?\b|^\W*all\s+(?:sites|facilities|locations|"
    r"buildings|plants)\b|^\W*(?:sum|average|avg|mean|overall|combined|consolidated|subtotal|year to date|ytd|annual)\b",
    re.I)
_TOTAL_ROW = re.compile(r"\b(?:totals?|subtotals?|sum|grand)\b", re.I)
_SUMS_ALL = re.compile(r"\b(?:company|total|all|combined|overall|consolidated|portfolio|group|sum)\b", re.I)
_ROLLUP_WORD = re.compile(
    r"\b(?:consolidated|summary|totals?|all sites|all facilities|combined|company|portfolio|overall|rollup|roll-up|sums? of)\b", re.I)
_PERIOD_HEADER = re.compile(r"\b(?:month|period|date|quarter|week|year|day|billing|delivered|delivery|service|reading)\b", re.I)
_START_HEADER = re.compile(r"\b(?:start|begin|beginning|from|first|opening)\b", re.I)
_END_HEADER = re.compile(r"\b(?:end|through|thru|to|last|closing)\b", re.I)
_FACILITY_HEADER = re.compile(
    r"\b(?:facility|facilities|site|sites|location|plant|building|premises|property|branch|entity|store|warehouse|office|campus|"
    r"asset|row labels?)\b", re.I)
_UNIT_HEADER = re.compile(r"^\W*(?:units?|uom|unit of measure|measure)\W*$", re.I)
_STREAM_HEADER = re.compile(r"\b(?:stream|energy|fuel|commodity|utility|service|product|type|category|source|resource)\b", re.I)
_VALUE_HEADER = re.compile(r"\b(?:value|values|quantity|qty|usage|used|consumption|consumed|amount|volume|total|reading|delivered)\b", re.I)
_GENERIC_MEASURE = re.compile(
    r"^(?:usage|use|used|consumption|quantity|qty|value|amount|total|volume|gallons?|gal|litres?|liters?|therms?|ccf|mcf|kwh|mwh|"
    r"mmbtu|energy|units?|reading|sum|sum of|monthly|actual|billed)$", re.I)
_QUARTER = re.compile(r"^(?:q\s?([1-4])|([1-4])\s?q|(?:quarter|qtr\.?)\s*([1-4]))(?:\s*[-,/ ]\s*(?:fy|cy)?\s*((?:19|20)\d{2}))?$", re.I)
_ISO = re.compile(r"^((?:19|20)\d{2})-(\d{2})-(\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$")
_YEAR_MONTH = re.compile(r"^((?:19|20)\d{2})[-/.](\d{1,2})$")
_DMY = re.compile(r"^(\d{1,2})([./-])(\d{1,2})\2((?:19|20)?\d{2})$")
_MONTH_NAME = re.compile(r"^([A-Za-z]{3,9})\.?(?:[ ,/-]+((?:19|20)?\d{2}))?$")
_YEAR_ONLY = re.compile(r"^(?:(?:fy|cy|year)\s*)?((?:19|20)\d{2})$", re.I)
_RANGE_SPLIT = re.compile(r"\s+(?:-|–|—|to|through|thru)\s+", re.I)
_YEAR_IN_TEXT = re.compile(r"(?<![\d])((?:19|20)\d{2})(?![\d])")  # also "FY2025"
_YEAR_HEADER = re.compile(r"^(?:(?:fy|cy|year)\s*)?(?:19|20)\d{2}(?:\s*[(\[].*[)\]])?$", re.I)
# a line about when it was made, not about the period the figures cover
_RUN_LINE = re.compile(
    r"\b(?:report run|run (?:date|on|at)|printed|print date|generated|prepared by|prepared on|exported|export date|created|"
    r"as of|as at|page \d+|downloaded|last (?:updated|modified)|date run)\b", re.I)
_LEGAL_SUFFIX = re.compile(r"\b(?:inc|incorporated|llc|ltd|limited|corp|corporation|co|company|gmbh|plc|llp|lp)\.?$", re.I)
# a column that names a piece of equipment, a meter or a line, not a place
_EQUIPMENT = re.compile(
    r"\b(?:boilers?|furnaces?|heaters?|generators?|gens?|kilns?|ovens?|dryers?|burners?|chillers?|rtus?|tanks?|forklifts?|"
    r"trucks?|vans?|vehicles?|pumps?|lines?|meters?|units?|loops?|stoves?|fryers?|retorts?|equipment|compressors?)\b", re.I)
_SCALE = re.compile(
    r"(?P<mil>\bmillions?\b|[x×]\s?1[, .]?000[, .]?000\b|\(\s*000[, ]?000s?\s*\))"
    r"|(?P<th>['’`]\s?000s?\b|\bthousands?\b|[x×]\s?1[, .]?000\b|\(\s*000s?\s*\)|\b000s\b)",
    re.I)
_UNIT_PAREN = re.compile(r"\s*[(\[][^()\[\]]{1,24}[)\]]\s*")
_NUMBER_CELL = re.compile(r"^\(?[-+]?\s*[$€£]?\s*\d[\d.,'  ]*\)?$")
_NUMBER_WITH_UNIT = re.compile(r"^(\(?[-+]?\s*\d[\d.,'  ]*\)?)\s*([A-Za-z][A-Za-z0-9 /.³]{0,14})$")
_EUROPEAN_NUMBER = re.compile(r"^\d{1,3}(?:\.\d{3})+,\d+$|^\d+,\d{1,2}$|^\d{1,3}(?:\.\d{3})+$")
_US_NUMBER = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$|^\d+\.\d+$")


# ------------------------------------------------------------------------------------------------------------------
# Values
# ------------------------------------------------------------------------------------------------------------------
def _norm(text: str) -> str:
    return " ".join(str(text).replace(" ", " ").split())


def _is_european(texts: Sequence[str], delimiter_hint: bool = False) -> bool:
    """A decimal comma (``1.234,50`` or ``12,5``) and no US-style number (``1,234.50``) among the numbers of a table."""

    european = us = 0
    for text in texts:
        token = _norm(text).lstrip("(-+").rstrip(")")
        if _EUROPEAN_NUMBER.match(token) and ("," in token):
            european += 1
        elif _US_NUMBER.match(token) and ("," in token or not re.fullmatch(r"\d{1,3}\.\d{3}", token)):
            us += 1  # "1.234" alone could be either, so it votes for neither
    if delimiter_hint:  # a semicolon-delimited file: a decimal comma unless a number is plainly written the other way
        return us == 0
    return european > 0 and us == 0


def _number(text: str, european: bool) -> tuple[float, str] | None:
    """(value, raw text the extractor can read back) of a cell that is only a number, else ``None``. A thousands dot
    in a table that writes a decimal comma ("1.234") is a thousands separator."""

    cleaned = _norm(text)
    if not cleaned or not _NUMBER_CELL.match(cleaned) or _DMY.match(cleaned) or re.fullmatch(r"(?:19|20)\d{2}[-/]\d{1,2}", cleaned):
        return None  # a date ("01.01.2025", "2025-07") is not a number
    negative = cleaned.startswith("(") and cleaned.endswith(")") or cleaned.lstrip("(").lstrip().startswith("-")
    token = re.sub(r"[^\d.,'  ]", "", cleaned).replace("'", "").replace(" ", "").replace(" ", "")
    if not token or not re.search(r"\d", token):
        return None
    if "," in token and "." in token:
        decimal = "," if token.rfind(",") > token.rfind(".") else "."
    elif "," in token:
        thousands = re.fullmatch(r"\d{1,3}(?:,\d{3}){2,}", token) if european else re.fullmatch(r"\d{1,3}(?:,\d{3})+", token)
        decimal = "" if thousands else ","
    elif "." in token:
        thousands = re.fullmatch(r"\d{1,3}(?:\.\d{3})+", token) if european else re.fullmatch(r"\d{1,3}(?:\.\d{3}){2,}", token)
        decimal = "" if thousands else "."
    else:
        decimal = "."
    if decimal == ",":
        digits = token.replace(".", "").replace(",", ".")
    elif decimal == ".":
        digits = token.replace(",", "")
    else:
        digits = token.replace(",", "").replace(".", "")
    try:
        value = float(digits)
    except ValueError:
        return None
    value = -value if negative else value
    read_back = parse_number(cleaned, quantity=True)
    if read_back is not None and math.isclose(read_back[0], value, rel_tol=1e-9, abs_tol=1e-9):
        return value, cleaned
    return value, f"{value:.10g}"


def _month_range(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def _year(value: str, hint: int | None) -> int | None:
    if not value:
        return hint
    year = int(value)
    return year + 2000 if year < 100 else year


def parse_period(text: str, year_hint: int | None, day_first: bool, month_grain: bool = False) -> tuple[date, date] | None:
    """The (first day, last day) a cell labels: a date, a month ("2025-07", "July 2025", "July"), a quarter ("Q1"), a year,
    or a range of two dates. ``month_grain``: a date on the 1st that labels a whole month (a column of first-of-month dates)."""

    value = _norm(text).strip(" :")
    if not value:
        return None
    try:
        if (iso := _ISO.match(value)) is not None:
            day = date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
            return _month_range(day.year, day.month) if month_grain and day.day == 1 else (day, day)
        if (ym := _YEAR_MONTH.match(value)) is not None and 1 <= int(ym.group(2)) <= 12:
            return _month_range(int(ym.group(1)), int(ym.group(2)))
        if (dmy := _DMY.match(value)) is not None:
            first, second, year = int(dmy.group(1)), int(dmy.group(3)), _year(dmy.group(4), None)
            if year is None:
                return None
            dotted = dmy.group(2) == "."
            month, day_of = (second, first) if (dotted or day_first or first > 12) and not second > 12 else (first, second)
            day = date(year, month, day_of)
            return _month_range(day.year, day.month) if month_grain and day.day == 1 else (day, day)
        if (quarter := _QUARTER.match(value)) is not None:
            number = int(quarter.group(1) or quarter.group(2) or quarter.group(3))
            year = _year(quarter.group(4) or "", year_hint)
            if year is None:
                return None
            return date(year, 3 * number - 2, 1), _month_range(year, 3 * number)[1]
        if (named := _MONTH_NAME.match(value)) is not None and named.group(1).lower().rstrip(".") in _MONTHS:
            year = _year(named.group(2) or "", year_hint)
            return _month_range(year, _MONTHS[named.group(1).lower().rstrip(".")]) if year else None
        if (only := _YEAR_ONLY.match(value)) is not None:
            return date(int(only.group(1)), 1, 1), date(int(only.group(1)), 12, 31)
        parts = _RANGE_SPLIT.split(value)
        if len(parts) == 2:
            first_half = parse_period(parts[0], year_hint, day_first)
            second_half = parse_period(parts[1], year_hint, day_first)
            if first_half and second_half and first_half[0] <= second_half[1]:
                return first_half[0], second_half[1]
    except ValueError:
        return None
    return None


def _is_period_text(text: str, year_hint: int | None, day_first: bool) -> bool:
    return parse_period(text, year_hint or 2000, day_first) is not None


# ------------------------------------------------------------------------------------------------------------------
# Table structure
# ------------------------------------------------------------------------------------------------------------------
_EXCLUDED_WORDS = re.compile(r"(?<![a-z])(?:" + "|".join(re.escape(w.strip()) for w in _QTY_EXCLUDE if w.strip()) + r")(?![a-z])")


def _not_quantity(header: str) -> bool:
    """A header the page reader never takes for a quantity (a factor, a rate, days, a budget, an estimate, a share...)."""

    low = header.lower()
    return bool(_NOT_USAGE.search(low) or _not_usage_header(low) or _PLANNED_OR_ESTIMATED_HEADER.search(low)
                or _EXCLUDED_WORDS.search(low))


def _key(cell: Cell, ordinal: int) -> int:
    return cell.column or cell.part or ordinal


def _keyed(row: Row) -> dict[int, Cell]:
    return {_key(cell, n): cell for n, cell in enumerate(row.cells, start=1)}


def _unit_of(text: str) -> str | None:
    """A unit named by a header or a cell: the parenthesised one first ("Usage (kWh)"), else any in the text."""

    for match in re.finditer(r"[(\[]([^()\[\]]{1,20})[)\]]", text):
        unit = fuel_units.canonical_unit(match.group(1))
        if unit:
            return unit
    return fuel_units.canonical_unit(text) or fuel_units.find_unit(text)


def _scale_of(text: str) -> float:
    """The multiplier a header states for its figures: thousands ("'000 kWh", "(000s)", "x1000") or millions. 1 when none."""

    match = _SCALE.search(text)
    if match is None:
        return 1.0
    return 1_000_000.0 if match.group("mil") else 1_000.0


def _without_unit(text: str) -> str:
    return _norm(_UNIT_PAREN.sub(" ", text))


@dataclass
class _Column:
    key: int
    header: str = ""  # every header row's text over the column, merged group cell first
    label: str = ""  # the lowest header row's own text
    group: str = ""
    header_cells: list[Cell] = field(default_factory=list)
    unit: str | None = None
    unit_cell: Cell | None = None
    role: str = "other"  # period | start | end | facility | unit | stream | value | measure | skip | other
    total: bool = False
    unit_upper: bool = False  # its unit is in a header row above its own name (a super header over several columns)
    scale: float = 1.0  # the multiplier its header states, 1000 for thousands
    unit_stated: bool = False  # its unit is a line of the sheet, not part of the column's own header
    levels: list[str] = field(default_factory=list)  # the text it shows on each header row (a merged group cell carried over it)


@dataclass
class _Table:
    rows: list[Row]  # data rows, a total row among them
    columns: dict[int, _Column]
    header_rows: list[Row]
    above: list[Row]
    sheet: str | None
    cells: list[dict[int, Cell]]
    year: int | None
    day_first: bool
    european: bool
    records: list[UsageRecord] = field(default_factory=list)
    sources: list[tuple[int, int]] = field(default_factory=list)  # (data row index, column key) of each record
    kind: str = ""
    mixed_use: bool = False  # its quantity columns name both a mobile and a stationary use of the fuel: read by nobody


_GRID_SOURCES = ("csv_parser-", "docx_parser-", "doc_parser-")


def _is_gridlike(rows: Sequence[Row]) -> bool:
    """Rows of a spreadsheet, a CSV/TSV file or a Word document, which have columns of their own. A PDF page (boxes) and
    running text or an email body (lines split on spaces) are read by the page layout engine."""

    return bool(rows) and all(
        row.sheet is not None or all(str(c.block_id or "").startswith(_GRID_SOURCES) for c in row.cells)
        for row in rows) and not any(cell.box for row in rows for cell in row.cells)


def _is_numeric_cell(cell: Cell, european: bool) -> bool:
    return _number(cell.text, european) is not None or _NUMBER_WITH_UNIT.match(_norm(cell.text)) is not None and bool(
        fuel_units.canonical_unit(_NUMBER_WITH_UNIT.match(_norm(cell.text)).group(2)))  # type: ignore[union-attr]


def _data_like(row: Row, european: bool, year: int | None, day_first: bool) -> bool:
    """A row of data: a number that is not a period label (a date, "2025-07", a quarter) in at least one cell."""

    for cell in row.cells:
        if _is_numeric_cell(cell, european):
            return True
    return False


def _header_like(row: Row, european: bool, year: int | None, day_first: bool) -> bool:
    """A row of column names: two or more cells, none of them a bare number (a period label or a year is allowed)."""

    if len(row.cells) < 2:
        return False
    return not any(_number(cell.text, european) is not None and not _YEAR_ONLY.match(_norm(cell.text)) for cell in row.cells)


def _year_hint(rows: Sequence[Row]) -> int | None:
    """The year a table's title or heading names ("Electricity FY2025"), never a run, print or export date and never a
    column header that is itself a year ("2024 (kWh)")."""

    for row in rows:
        if len(row.cells) <= 3 or any(not _is_numeric_cell(c, False) for c in row.cells):
            for cell in row.cells:
                if _RUN_LINE.search(cell.text) or _YEAR_HEADER.match(_norm(cell.text)):
                    continue
                match = _YEAR_IN_TEXT.search(cell.text)
                if match is not None and not _is_numeric_cell(cell, False):
                    return int(match.group(1))
    return None


def _blocks(rows: Sequence[Row]) -> list[list[Row]]:
    """Rows grouped by sheet (a document that is not a workbook is one block), in order."""

    out: list[list[Row]] = []
    for row in rows:
        if not out or out[-1][0].sheet != row.sheet:
            out.append([row])
        else:
            out[-1].append(row)
    return out


def _contiguous(previous: Row, row: Row) -> bool:
    """Whether two rows are next to each other (a sheet's blank rows between them are a gap; text lines have none)."""

    if previous.sheet_row is None or row.sheet_row is None:
        return True
    return row.sheet_row - previous.sheet_row <= 1 or (row.sheet is None and row.sheet_row - previous.sheet_row <= 2)


def _find_tables(block: list[Row], global_year: int | None, european: bool, day_first: bool) -> list[_Table]:
    tables: list[_Table] = []
    year = _year_hint(block) or global_year
    n, i = len(block), 0
    while i < n:
        headers: list[Row] = []
        j = i
        while (j < n and len(headers) < MAX_HEADER_ROWS and _header_like(block[j], european, year, day_first)
               and (not headers or _contiguous(block[j - 1], block[j]))):
            headers.append(block[j])
            j += 1
        if not headers or j >= n or not _data_like(block[j], european, year, day_first) or not _contiguous(block[j - 1], block[j]):
            i += max(1, len(headers))
            continue
        data: list[Row] = []
        k = j
        while k < n and _data_like(block[k], european, year, day_first) and (not data or _contiguous(block[k - 1], block[k])):
            data.append(block[k])
            k += 1
        if len(data) >= MIN_DATA_ROWS or (len(data) == 1 and len(headers[-1].cells) >= 2):
            tables.append(_Table(rows=data, columns={}, header_rows=headers, above=block[max(0, i - 4):i],
                                 sheet=block[0].sheet, cells=[_keyed(r) for r in data], year=year, day_first=day_first,
                                 european=european))
        i = max(k, i + 1)
    return tables


def _build_columns(table: _Table) -> None:
    keys = sorted({k for row in table.header_rows for k in _keyed(row)} | {k for cells in table.cells for k in cells})
    columns = {k: _Column(key=k, levels=[""] * len(table.header_rows)) for k in keys}
    header_cells = [_keyed(row) for row in table.header_rows]
    for level, own in enumerate(header_cells):
        last_group = ""
        for k in keys:
            cell = own.get(k)
            lower_has = any(k in below for below in header_cells[level + 1:])
            if cell is not None:
                last_group = _norm(cell.text) if lower_has else ""
                columns[k].levels[level] = cell.text
                columns[k].header_cells.append(cell)
                columns[k].header = _norm(f"{columns[k].header} {cell.text.replace('_', ' ')}")
                columns[k].label = _norm(cell.text.replace("_", " "))
            elif last_group and lower_has:  # a merged group cell spans the columns to its right that have lower headers
                columns[k].group = last_group
                columns[k].levels[level] = last_group
                columns[k].header = _norm(f"{columns[k].header} {last_group}")
    for column in columns.values():
        column.scale = _scale_of(column.header)
        column.unit = _unit_of(column.label)
        if column.unit is None:  # the unit is in a header row above the column's own name, or in its group: a "super header"
            column.unit = _unit_of(column.header)
            column.unit_upper = column.unit is not None
        if column.unit is not None and column.header_cells:
            column.unit_cell = next((c for c in reversed(column.header_cells) if _unit_of(c.text)), column.header_cells[-1])
    table.columns = columns


def _classify_columns(table: _Table) -> None:
    columns, cells = table.columns, table.cells
    for key, column in columns.items():
        values = [row[key] for row in cells if key in row and row[key].text.strip() and not _TOTAL_ROW.search(row[key].text)]
        if not values:
            column.role = "skip" if not column.header else "other"
            continue
        numeric = sum(1 for c in values if _is_numeric_cell(c, table.european))
        periods = sum(1 for c in values if _is_period_text(c.text, table.year, table.day_first)
                      and (_number(c.text, table.european) is None or _ISO.match(_norm(c.text)) is not None))
        share_numeric, share_period = numeric / len(values), periods / len(values)
        header = column.header.lower()
        label = _without_unit(column.label).lower()
        if _UNIT_HEADER.match(column.label) and all(fuel_units.canonical_unit(c.text) for c in values):
            column.role = "unit"
        elif share_period >= 0.7 and share_numeric < 0.5:
            column.role = "start" if _START_HEADER.search(header) and not _END_HEADER.search(label) else (
                "end" if _END_HEADER.search(label) and not _START_HEADER.search(label) else "period")
        elif share_numeric >= 0.6:
            column.role = "skip" if _not_quantity(header) else "measure"
        elif _STREAM_HEADER.search(header) and sum(1 for c in values if _ENERGY_WORD.search(c.text) or fuel_units.canonical_unit(c.text)
                                                  ) >= 0.5 * len(values):
            column.role = "stream"
        else:
            column.role = "other"
    # a text column that names the place: its header says so, or it is the first column of a table of numbers
    first_text = next((c for c in columns.values() if c.role == "other" and c.header
                       and not _NOT_USAGE.search(c.header.lower())), None)
    for column in columns.values():
        if column.role == "other" and _FACILITY_HEADER.search(column.header.lower()) and not _NOT_USAGE.search(
                _without_unit(column.header).lower().replace("name", "")):
            column.role = "facility"
    if not any(c.role == "facility" for c in columns.values()) and first_text is not None \
            and first_text.key == min(columns) and any(c.role == "measure" for c in columns.values()) \
            and not any(c.role in ("period", "start", "end") for c in columns.values()):
        first_text.role = "facility"  # a pivot: the first column labels the rows
    # the unit stated once for the table, in a header cell that is not a usage column of its own
    measures = [c for c in columns.values() if c.role == "measure"]
    if measures and any(c.unit is None for c in measures):
        stated = {_unit_of(cell.text) for row in table.header_rows if not _UNIT_HEADER.match(row.cells[0].text) for cell in row.cells
                  if _unit_of(cell.text) and not (len(row.cells) > 4)}
        stated.discard(None)
        if len(stated) == 1:
            unit = next(iter(stated))
            for column in measures:
                if column.unit is None:
                    column.unit, column.unit_stated = unit, True
    for column in list(columns.values()):
        if column.role == "measure" and _NOT_USAGE.search(_without_unit(column.header).lower()) and not _ENERGY_WORD.search(column.header):
            column.role = "skip"


def _sum_check(values: list[float], parts: list[list[float]]) -> bool:
    """Whether ``values`` are the sums of ``parts`` (one list per other column), in every row that has them all."""

    checked = hit = 0
    for index, value in enumerate(values):
        pieces = [p[index] for p in parts if index < len(p) and not math.isnan(p[index])]
        if len(pieces) != len(parts) or math.isnan(value) or value == 0:
            continue
        checked += 1
        hit += abs(sum(pieces) - value) <= SUM_TOLERANCE * abs(value)
    return checked >= 2 and hit == checked


def _mark_totals(table: _Table) -> set[int]:
    """Mark total columns; return the indexes of the total rows (by label, or by being the sum of the rows above)."""

    columns, european = table.columns, table.european
    measures = [c for c in columns.values() if c.role == "measure"]
    for column in measures:
        if _TOTAL_LABEL.match(_without_unit(column.label)) or _ROLLUP_WORD.search(_without_unit(column.label)) and re.search(
                r"\b(?:all|total|sum|combined|overall)\b", column.label, re.I):
            column.total = True
    series = {c.key: [(_number(row[c.key].text, european) or (math.nan, ""))[0] if c.key in row else math.nan
                      for row in table.cells] for c in measures}
    for column in measures:
        others = [series[o.key] for o in measures if o.key != column.key and o.unit == column.unit and not o.total]
        if len(others) >= 2 and not column.total and _sum_check(series[column.key], others):
            column.total = True
        elif (len(others) == 1 and not column.total and _SUMS_ALL.search(_without_unit(column.label))
              and _sum_check(series[column.key], others)):
            column.total = True  # "Company (kWh)" equal to the one site beside it, in every row
    total_rows: set[int] = set()
    label_keys = [c.key for c in columns.values() if c.role in ("facility", "period", "start", "end", "other", "stream")]
    for index, row in enumerate(table.cells):
        texts = [row[k].text for k in label_keys if k in row and row[k].text.strip()]
        if any(_TOTAL_LABEL.match(_norm(t)) or _TOTAL_ROW.search(_norm(t)) for t in texts):
            total_rows.add(index)
            continue
    # a row with no label of its own that is the sum of every row above it
    above = {c.key: _Above(series[c.key]) for c in measures}
    for index, row in enumerate(table.cells):
        if index in total_rows or index < 2:
            continue
        mine = [(c, series[c.key][index]) for c in measures if not c.total and not math.isnan(series[c.key][index])]
        if mine and all(value != 0 for _, value in mine) \
                and not any(row[k].text.strip() for k in label_keys if k in row and parse_period(
                    row[k].text, table.year, table.day_first)) \
                and all(above[c.key].adds_to(index, value) for c, value in mine):
            total_rows.add(index)
    return total_rows


class _Above:
    """Whether the figures above a row add to it. The rows above are added up once, as they are passed; they are added
    again, exactly as ``sum`` does it, only for a row the running total says may be theirs."""

    def __init__(self, values: list[float]) -> None:
        self.values = values
        self.upto = 0
        self.total, self.size = _RunningSum(), _RunningSum()

    def adds_to(self, index: int, value: float) -> bool:
        for figure in self.values[self.upto:index]:
            if not math.isnan(figure):
                self.total.add(figure)
                self.size.add(abs(figure))
        self.upto = max(self.upto, index)
        allowed = SUM_TOLERANCE * abs(value or 1)
        try:
            # ``sum`` rounds as it goes: it is never further from the exact total than this margin
            if abs(self.total.value() - value) > allowed + 1e-9 * self.size.value():
                return False
        except (OverflowError, ValueError):
            pass  # figures past the largest number: ``sum`` judges them
        return abs(sum(v for v in self.values[:index] if not math.isnan(v)) - value) <= allowed


def _covered_rows(periods: list[tuple[date, date] | None]) -> Callable[[tuple[date, date]], tuple[int, ...]]:
    """For a period, the rows whose own period lies inside it and differs from it. Each period is looked up once, among
    the different periods in order of their first day."""

    by_period: dict[tuple[date, date], list[int]] = {}
    for index, found in enumerate(periods):
        if found is not None:
            by_period.setdefault(found, []).append(index)
    ordered = sorted(p for p in by_period if p[0] <= p[1])
    backwards = [p for p in by_period if p[0] > p[1]]  # a row that ends before it starts: looked at every time
    firsts = [p[0] for p in ordered]
    known: dict[tuple[date, date], tuple[int, ...]] = {}

    def covered(outer: tuple[date, date]) -> tuple[int, ...]:
        if outer not in known:
            inside: list[int] = []
            for position in range(bisect.bisect_left(firsts, outer[0]), len(ordered)):
                inner = ordered[position]
                if inner[0] > outer[1]:
                    break
                if inner[1] <= outer[1] and inner != outer:
                    inside.extend(by_period[inner])
            for inner in backwards:
                if outer[0] <= inner[0] and inner[1] <= outer[1] and inner != outer:
                    inside.extend(by_period[inner])
            known[outer] = tuple(inside)
        return known[outer]

    return covered


def _title_facility(table: _Table, sheet_name: str | None) -> str | None:
    """The place a table is about, from the single-cell line above it ("Tamarack Brewery - electricity FY2025")."""

    for row in reversed(table.above):
        if len(row.cells) != 1:
            continue
        text = _norm(row.cells[0].text)
        head = _norm(re.split(r"\s+[-–—:|]\s+", text)[0])
        if not head or len(head) > 60 or _ROLLUP_WORD.search(head) or _ENERGY_WORD.fullmatch(head) \
                or re.fullmatch(r"(?:memo(?:randum)?|re|to|from|date|subject)\b.*", head, re.I) \
                or _RUN_LINE.search(head) or _LEGAL_SUFFIX.search(head) or _EQUIPMENT.search(head) \
                or re.search(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\b(?:19|20)\d{2}-\d{2}-\d{2}\b", head):
            continue  # a run line, the company itself, a piece of equipment or a date names no place
        words = re.sub(r"\b(?:fy|cy|h[12]|q[1-4]|(?:19|20)\d{2})\b", " ", head, flags=re.I)
        words = _norm(re.sub(r"\b(?:utility|usage|consumption|log|summary|report|fuel|statement|electricity|gas|energy)\b", " ",
                             words, flags=re.I))
        if len(words) < 3 or _ENERGY_WORD.search(head):  # "Natural gas usage" names what, not where
            continue
        return head
    return None


_SHEET_NOISE = re.compile(
    r"\b(?:fy|cy|h[12]|q[1-4]|(?:19|20)\d{2}|data|log|logs|sheet\d*|summary|report|usage|consumption|monthly|annual|statement|"
    r"utility|utilities|fuel|energy|electricity|electric|gas|propane|diesel|kwh|therms?|history|detail|details|export|import|"
    r"copy|tab|old|new|final|draft)\b|[_\-]+\d*", re.I)


def _sheet_place(sheet: str | None) -> str | None:
    """A sheet's tab name as a weak candidate for the place the sheet is about ("Taproom gas H2" -> "Taproom"): what is left
    when fuel, period and generic words are taken out, if it is a word or two."""

    if not sheet or _ROLLUP_WORD.search(sheet):
        return None
    rest = _norm(_SHEET_NOISE.sub(" ", sheet))
    return rest if 3 <= len(rest) <= 40 and re.search(r"[^\W\d_]{3}", rest) and not parse_period(rest, 2000, False) else None


def _located(cell: Cell | None, row: Row | None, text: str, confidence: float, context: str | None = None) -> Located:
    return Located(text, [cell] if cell is not None else [], row, confidence, context=context)


def _month_grain(table: _Table, key: int) -> bool:
    days = []
    for row in table.cells:
        cell = row.get(key)
        if cell is None or not cell.text.strip():
            continue
        iso = _ISO.match(_norm(cell.text))
        dotted = _DMY.match(_norm(cell.text))
        if iso:
            days.append(int(iso.group(3)))
        elif dotted:
            days.append(int(dotted.group(1)) if dotted.group(2) == "." or table.day_first else int(dotted.group(3)))
        elif parse_period(cell.text, table.year or 2000, table.day_first) is None:
            continue  # a total or a note among the dates
        else:
            return False
    return len(days) >= 3 and all(d == 1 for d in days)


def _read_table(table: _Table) -> None:
    """Turn one table into usage records (``table.records``) using the roles of its columns."""

    _build_columns(table)
    _classify_columns(table)
    columns = table.columns
    measures = [c for c in columns.values() if c.role == "measure"]
    period_cols = [c for c in columns.values() if c.role in ("period", "start", "end")]
    unit_col = next((c for c in columns.values() if c.role == "unit"), None)
    stream_col = next((c for c in columns.values() if c.role == "stream"), None)
    facility_col = next((c for c in columns.values() if c.role == "facility"), None)
    above = " ".join(c.text for row in table.above[-2:] for c in row.cells).lower()
    if re.search(r"\b(?:history|historical|prior|previous|last year)\b", above):
        return  # a usage history on a bill is not the bill's usage
    if not measures or any(_TIME_OF_USE.search(c.header.lower()) or (_BARE_PEAK.search(c.header.lower())
                                                                     and not _not_quantity(c.header))
                           for c in measures):
        return  # time-of-use parts are summed by the page layout engine, not read one by one here
    for column in measures:
        if _NOT_USAGE_STRONG.search(column.header.lower()):
            column.role = "skip"
    for column in measures:
        if is_use_count(column.header):
            column.role = "skip"  # "Forklift propane cylinders" beside "Boiler propane (gal)": a count, not a fuel quantity
    measures = [c for c in measures if c.role == "measure"]
    if not measures:
        return
    uses = {use_of_header(c.header) for c in measures if not c.total} - {None}
    if len(uses) > 1 or "mixed" in uses:
        table.mixed_use = True
        return  # columns for a forklift or a fleet beside columns for a boiler or a generator: the use is not clear, a person decides
    value_col = None
    if unit_col is not None or stream_col is not None:
        named = [c for c in measures if _VALUE_HEADER.search(c.header.lower())]
        value_col = (named or measures)[0]
        table.kind = "long"
    elif period_cols:
        table.kind = "wide"
    else:
        # a pivot: the measure columns are periods ("Q1" ... "Q4", months), the rows are the places
        labelled = [c for c in measures if parse_period(c.label, table.year or 2000, table.day_first) is not None]
        if len(labelled) >= 2 and facility_col is not None:
            table.kind = "pivot"
            measures = labelled
        else:
            return
    _mark_totals_and_apply(table, measures, value_col, unit_col, stream_col, facility_col, period_cols)


def _mark_totals_and_apply(table: _Table, measures: list[_Column], value_col: _Column | None, unit_col: _Column | None,
                           stream_col: _Column | None, facility_col: _Column | None, period_cols: list[_Column]) -> None:
    european = table.european
    total_rows = _mark_totals(table)
    use = [value_col] if value_col is not None else [c for c in measures if not c.total]
    use = [c for c in use if c is not None and not c.total]
    if len(use) >= 2 and table.kind == "wide":  # several quantity columns: each one says its own unit, or it is no quantity
        use = [c for c in use if not c.unit_stated and not c.unit_upper]
    if not use:
        return
    # in a table of facility columns, a column's name is the place unless it names what is measured
    named_by_header = len(use) >= 1 and table.kind == "wide"
    several = len(use) >= 2 or table.kind == "pivot" or (
        stream_col is not None and len({_norm(r[stream_col.key].text).lower() for r in table.cells if stream_col.key in r}) >= 2)
    title_place = _title_facility(table, table.sheet) if facility_col is None else None
    # beside a UK gallon column, which is never used, the other column is still the table's to read
    if len(use) == 1 and table.kind == "wide" and facility_col is None and not title_place \
            and not any(fuel_units.is_imperial_gallon(c.header) for c in measures) and not (
            named_by_header and use[0].label and not _GENERIC_MEASURE.match(_without_unit(use[0].label))
            and not _ENERGY_WORD.search(_without_unit(use[0].label)) and not _YEAR_ONLY.match(_without_unit(use[0].label))
            and not _EQUIPMENT.search(use[0].label)):
        return  # one quantity column naming no place: the label and column reads (and their rules) are the judge
    grain = {c.key: _month_grain(table, c.key) for c in period_cols}
    start_col = next((c for c in period_cols if c.role == "start"), None)
    end_col = next((c for c in period_cols if c.role == "end"), None)
    period_col = next((c for c in period_cols if c.role == "period"), None) or start_col
    # a column headed by a year ("2024 (kWh)", "2025 (kWh)") carries its own year: the rows are months of that year
    column_year = {c.key: int(m.group(1)) for c in use
                   if (m := _YEAR_ONLY.match(_without_unit(c.label))) is not None} if table.kind == "wide" else {}
    if column_year and len(column_year) != len(use):
        return  # some columns are years and some are not: the year of a figure is not told
    periods_by_year: dict[int | None, list[tuple[date, date] | None]] = {}

    def periods_for(year: int | None) -> list[tuple[date, date] | None]:
        if year in periods_by_year:
            return periods_by_year[year]
        found_rows: list[tuple[date, date] | None] = []
        for by_key in table.cells:
            found = None
            if start_col is not None and end_col is not None and start_col.key in by_key and end_col.key in by_key:
                first = parse_period(by_key[start_col.key].text, year, table.day_first, False)
                last = parse_period(by_key[end_col.key].text, year, table.day_first, False)
                found = (first[0], last[1]) if first and last else None
            elif period_col is not None and period_col.key in by_key:
                found = parse_period(by_key[period_col.key].text, year, table.day_first, grain.get(period_col.key, False))
            found_rows.append(found)
        periods_by_year[year] = found_rows
        return found_rows

    rows_period = periods_for(table.year if not column_year else next(iter(column_year.values())))
    if column_year:
        # a row that names its own year must agree with the column's, else the table is not read
        for year in set(column_year.values()):
            for found in periods_for(year):
                if found is not None and found[0].year != year:
                    return
    # a row whose period covers other rows' periods ("FY2025", "Jan - Dec 2025") is their total when it says so or when its
    # figures equal the sum of the rows it covers; a covering row that is neither is a reading of its own (a quarterly bill
    # beside monthly ones) and stays
    covering: set[int] = set()
    covered_by = _covered_rows(rows_period)
    part_sums: dict[tuple[tuple[date, date], int], float | None] = {}  # of the covered rows, by period and column
    for index, found in enumerate(rows_period):
        if found is None:
            continue
        covered = covered_by(found)
        if len(covered) < 2:
            continue
        label = " ".join(c.text for k, c in table.cells[index].items()
                         if k in {pc.key for pc in period_cols})
        if _TOTAL_ROW.search(label) or _TOTAL_LABEL.match(_norm(label)) or _YEAR_ONLY.match(_norm(label)) \
                or _norm(label).lower().startswith(("fy", "cy", "annual", "year")):
            total_rows.add(index)
            continue
        sums = []
        for column in use:
            mine = _number(table.cells[index][column.key].text, european) if column.key in table.cells[index] else None
            if mine is None:
                continue
            if (found, column.key) not in part_sums:
                parts = [_number(table.cells[o][column.key].text, european) for o in covered if column.key in table.cells[o]]
                part_sums[found, column.key] = math.fsum(p[0] for p in parts if p) if parts and all(parts) else None
            summed = part_sums[found, column.key]
            if summed is not None:
                sums.append(abs(summed - mine[0]) <= SUM_TOLERANCE * abs(mine[0] or 1))
        if sums and all(sums):
            total_rows.add(index)
        else:
            covering.add(index)  # kept, and flagged: it may repeat the rows it covers
    has_period_column = bool(period_cols)
    for index, (row_cells, row) in enumerate(zip(table.cells, table.rows)):
        if index in total_rows:
            continue
        period = rows_period[index]
        if has_period_column and period is None:
            continue  # no month or date that can be told (a note, or a month with no year): never read without its period
        facility_cell = row_cells.get(facility_col.key) if facility_col is not None else None
        if facility_cell is not None and (not facility_cell.text.strip() or _TOTAL_LABEL.match(_norm(facility_cell.text))
                                          or _TOTAL_ROW.search(_norm(facility_cell.text))):
            continue
        for column in use:
            cell = row_cells.get(column.key)
            if cell is None or not cell.text.strip():
                continue
            numeric = _number(cell.text, european)
            unit = column.unit
            if numeric is None:
                inline = _NUMBER_WITH_UNIT.match(_norm(cell.text))
                if inline is None or not fuel_units.canonical_unit(inline.group(2)):
                    continue
                numeric = _number(inline.group(1), european)
                unit = fuel_units.canonical_unit(inline.group(2))
                if numeric is None:
                    continue
            unit_cell = column.unit_cell
            if unit_col is not None and unit_col.key in row_cells:
                unit = fuel_units.canonical_unit(row_cells[unit_col.key].text) or unit
                unit_cell = row_cells[unit_col.key]
            if unit is None and fuel_units.is_imperial_gallon(column.header) and not any(m.unit for m in measures):
                # "Imp gal", "Gallons (UK)": no unit we hold. The figure is read and its unit left missing.
                unit, unit_cell = column.header, column.header_cells[-1] if column.header_cells else None
            if unit is None:
                continue
            row_period = periods_for(column_year[column.key])[index] if column.key in column_year else period
            if table.kind == "pivot":
                row_period = parse_period(column.label, table.year, table.day_first)
                if row_period is None:
                    continue  # "Q1" with no year printed anywhere: the year is not guessed
            context = f"{column.header or column.label} | {row.text}"
            raw_quantity = numeric[1]
            if column.scale != 1.0:  # "'000 kWh": the figure is in thousands (once, whatever the unit comes from)
                raw_quantity = f"{numeric[0] * column.scale:.10g}"
            quantity = _located(cell, row, raw_quantity, CONF_TABLE, context)
            unit_located = _located(unit_cell, row if unit_cell is not None and unit_col is not None else None,
                                    unit_cell.text if unit_cell is not None else unit, CONF_TABLE, context)
            record = UsageRecord(quantity=quantity, unit_raw=unit, unit_located=unit_located, hint=None,
                                 quantity_header=column.header or None,
                                 doc_unit="applied" if column.unit_stated and unit_col is None else None,
                                 layout_wide=several, quantity_cell=True,
                                 double_count="covers_other_rows" if index in covering else None)
            if row_period is not None and period_col is not None and table.kind != "pivot":
                source = row_cells.get(period_col.key)
                record.start = _located(source, row, row_period[0].isoformat(), CONF_TABLE, context)
                record.end = _located(source, row, row_period[1].isoformat(), CONF_TABLE, context)
            elif row_period is not None and table.kind == "pivot":
                source = next((c for c in column.header_cells), None)
                record.start = _located(source, row, row_period[0].isoformat(), CONF_TABLE, context)
                record.end = _located(source, row, row_period[1].isoformat(), CONF_TABLE, context)
            fuel_text = None
            if stream_col is not None and stream_col.key in row_cells:
                fuel_text = row_cells[stream_col.key].text
                record.fuel = _located(row_cells[stream_col.key], row, fuel_text, CONF_TABLE, context)
            elif stream_col is not None:
                # the fuel column is empty on this line: the line has no fuel unless its own quantity column names one
                record.fuel_empty = True
                record.table_header = table.header_rows[0].index if table.header_rows else row.index
                if (_ENERGY_WORD.search(column.header) or detect_fuel(column.header)) and column.header_cells:
                    record.fuel_stated = _located(column.header_cells[-1], table.header_rows[-1] if table.header_rows else row,
                                                  column.header, CONF_TABLE, context)
            elif _ENERGY_WORD.search(column.header) or detect_fuel(column.header):
                fuel_text = column.header
                record.fuel = _located(column.header_cells[-1] if column.header_cells else None, row, column.header, CONF_TABLE,
                                       context)
            place = None
            if facility_cell is not None:
                place = _located(facility_cell, row, _norm(facility_cell.text), CONF_TABLE - 0.03, context)
            elif named_by_header and column.label:
                name = _without_unit(column.label)
                if (name and not _GENERIC_MEASURE.match(name) and not _ENERGY_WORD.search(name) and not detect_fuel(name)
                        and not _YEAR_ONLY.match(name) and parse_period(name, table.year or 2000, table.day_first) is None
                        and not _EQUIPMENT.search(name) and not _LEGAL_SUFFIX.search(name)):
                    place = _located(column.header_cells[-1] if column.header_cells else None, row, name, CONF_TABLE - 0.1,
                                     context)
            if place is None and title_place:
                place = _located(None, row, title_place, 0.5, f"Title above the table: {title_place}")
            if place is None and facility_col is None and table.sheet and (sheet_place := _sheet_place(table.sheet)):
                place = _located(None, row, sheet_place, 0.4, f"Sheet name: {table.sheet}")
            if place is not None:
                record.extra["layout_site"] = place
                if place.confidence >= 0.7:  # a column or a header names it; a title or a tab name is a weaker claim
                    record.extra["site"] = place
            table.records.append(record)
            table.sources.append((index, column.key))


# ------------------------------------------------------------------------------------------------------------------
# The documents
# ------------------------------------------------------------------------------------------------------------------
def _signature(record: UsageRecord) -> tuple[str, str, str]:
    start = record.start.raw if record.start else ""
    number = record_number(record)
    return start, f"{number[0]:.6g}" if number else record.quantity.raw, str(record.unit_raw or "")


def layout_tables(rows: Sequence[Row]) -> list[_Table]:
    """Every data table of a grid-like document with the records read from it. Empty for a laid-out page."""

    tables = [t for t in _read_tables(rows) if t.records]
    return [t for t in tables if not any(o is not t and _summarises(t, o) for o in tables)]


def has_mixed_use(rows: Sequence[Row]) -> bool:
    """Whether a table of the document has fuel columns for a forklift or a fleet beside columns for a boiler or a generator
    (or a column that says both): its use is not clear, so no reader takes a quantity from it."""

    return any(t.mixed_use for t in _read_tables(rows))


def _read_tables(rows: Sequence[Row]) -> list[_Table]:
    if not _is_gridlike(rows):
        return []
    texts = [cell.text for row in rows for cell in row.cells]
    european = _is_european(texts, any(r.delimiter == ";" for r in rows))
    day_first = any(re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{2,4}", _norm(t)) for t in texts) or (
        european and not any(int(m.group(2)) > 12 >= int(m.group(1)) for t in texts
                             for m in re.finditer(r"(?<!\d)(\d{1,2})[/-](\d{1,2})[/-]\d{2,4}(?!\d)", t)))
    global_year = _year_hint(rows)
    tables: list[_Table] = []
    for block in _blocks(rows):
        for table in _find_tables(block, global_year, european, day_first):
            _read_table(table)
            tables.append(table)
    return tables


def _amount(record: UsageRecord) -> float | None:
    number = record_number(record)
    return number[0] if number else None


def _summarises(small: _Table, big: _Table) -> bool:
    """Whether ``small`` only restates ``big`` over longer periods: it has fewer lines, and each of its quantities (nearly all of
    them) is the sum of the lines of ``big`` that fall inside its period, in the same unit ("Gallons by month" under a dispense
    log). A table of the document that does is a summary, not more readings."""

    if len(small.records) >= len(big.records) or len(small.records) < 2:
        return False
    detail = [(r.start.raw, r.end.raw if r.end else r.start.raw, _amount(r), r.unit_raw)
              for r in big.records if r.start is not None and _amount(r) is not None]
    hits = 0
    for record in small.records:
        value = _amount(record)
        if record.start is None or record.end is None or value is None:
            return False
        inside = [a for start, end, a, unit in detail
                  if unit == record.unit_raw and start >= record.start.raw and end <= record.end.raw]
        if inside and abs(math.fsum(a for a in inside if a is not None) - value) <= SUM_TOLERANCE * abs(value or 1):
            hits += 1
    return hits >= 0.8 * len(small.records)


def rollup_sheets(tables: Sequence[_Table]) -> set[str]:
    """Sheets that only repeat what other sheets of the workbook say: a consolidated or summary sheet whose readings (period,
    quantity and unit) are nearly all read on another sheet. Both cues must hold: the sheet or its title says it is a roll-up
    and its numbers are found elsewhere, so a sheet that merely carries the word "summary" and has numbers of its own is read."""

    by_sheet: dict[str, list[tuple[tuple[str, str, str], frozenset[str]]]] = {}
    names: dict[str, frozenset[str]] = {}
    cue: dict[str, bool] = {}
    for table in tables:
        if table.sheet is None:
            continue
        names[table.sheet] = _words(table.sheet)
        by_sheet.setdefault(table.sheet, []).extend(
            (_signature(r), _words(r.extra["layout_site"].raw) if "layout_site" in r.extra else frozenset())
            for r in table.records)
        titles = " ".join(c.text for row in table.above + table.header_rows for c in row.cells)
        cue[table.sheet] = cue.get(table.sheet, False) or bool(
            _ROLLUP_WORD.search(titles) or any(c.total for c in table.columns.values()))
    skipped: set[str] = set()
    for name, entries in by_sheet.items():
        if not cue.get(name) or not entries:
            continue
        repeated = 0
        for signature, site in entries:
            # the same period, quantity and unit on another sheet, and (when the line names its place) a place that sheet is about
            repeated += any(
                other_signature == signature and (not site or site & (other_site | names[other]))
                for other, others in by_sheet.items() if other != name and other not in skipped
                for other_signature, other_site in others)
        if repeated >= 0.8 * len(entries):
            skipped.add(name)
    return skipped


def _words(text: str) -> frozenset[str]:
    """The words of a name that can tell one place from another (3 letters or more, no fuel or period words)."""

    return frozenset(w for w in re.findall(r"[^\W\d_]{3,}", _SHEET_NOISE.sub(" ", text).lower()))


def layout_records(rows: Sequence[Row]) -> list[UsageRecord]:
    """The usage records of every data table of a grid-like document, a sheet that only repeats others left out."""

    tables = layout_tables(rows)
    skip = rollup_sheets(tables)
    return [record for table in tables if table.sheet not in skip for record in table.records]


# ------------------------------------------------------------------------------------------------------------------
# One table, several kinds of evidence (a sheet with electricity and gas side by side, or one under the other)
# ------------------------------------------------------------------------------------------------------------------
@dataclass
class PartSheet:
    """One sheet of a part: ``rows`` are cell values (text, or a number for a quantity), ``None`` for an empty cell."""

    name: str
    rows: list[list[object]]


@dataclass
class KindPart:
    """What one kind of evidence takes from a workbook: its sheets, and the readings the layout read for it (signatures)."""

    kind: str
    sheets: list[PartSheet] = field(default_factory=list)
    expected: list[tuple] = field(default_factory=list)


def record_signature(record: UsageRecord) -> tuple:
    """What a reading says, for comparing two reads of the same table: period, quantity, unit, the place a column or header named
    (strong), the place only a title or tab gave (weak) and the repeated-rows flag."""

    number = record_number(record)
    strong = record.extra.get("site")
    weak = record.extra.get("layout_site") if strong is None else None
    return (record.start.raw if record.start else "", record.end.raw if record.end else "",
            round(number[0], 6) if number else record.quantity.raw, fuel_units.canonical_unit(record.unit_raw) or "",
            _norm(strong.raw).lower() if strong is not None else "", _norm(weak.raw).lower() if weak is not None else "",
            bool(record.double_count))


def _grid_rows(grid: Sequence[Sequence[object]], sheet: str | None) -> list[Row]:
    """Rows as the reader would get them from a sheet holding ``grid`` (text and numbers; ``None`` is an empty cell)."""

    rows = []
    for number, values in enumerate(grid, start=1):
        cells = [Cell(text=str(v), page=None, box=None, block_id=None, source_reference_id=None, confidence=None,
                      order=number * 100 + c, column=c) for c, v in enumerate(values, start=1) if v not in (None, "")]
        rows.append(Row(cells=cells, page=None, index=number - 1, sheet=sheet, sheet_row=number))
    return rows


def _cell_value(cell: Cell | None, is_quantity: bool, european: bool) -> object:
    if cell is None or not cell.text.strip():
        return None
    if is_quantity and (numeric := _number(cell.text, european)) is not None:
        value = numeric[0]
        return int(value) if float(value).is_integer() and abs(value) < 1e15 else value
    return cell.text


_SHEET_NAME_BAD = re.compile(r"[\[\]:*?/\\]")


def _sheet_name(wanted: str | None, taken: set[str]) -> str:
    base = _norm(_SHEET_NAME_BAD.sub(" ", wanted or "")) or "Data"
    name, number = base[:31], 1
    while name.lower() in taken:
        number += 1
        suffix = f"_{number}"
        name = base[:31 - len(suffix)] + suffix
    taken.add(name.lower())
    return name


@dataclass
class _OutColumn:
    levels: list[str]  # the text on each header row
    label: str  # its own name (the lowest header row's)
    context: bool  # says where, when or what it is (not a quantity)
    values: dict[int, object]  # the cell for each data row kept


def _row_periods(table: _Table, picks: list[tuple[int, int, UsageRecord]]) -> dict[int, tuple[str, str]] | None:
    """The period each data row's readings were read for, when it is one period for the whole row (a table of months or dates, one
    row per month or per site and month); ``None`` when it is not (a pivot of periods across, a year per column) or a
    reading has none."""

    if table.kind not in ("wide", "long") or not any(c.role in ("period", "start", "end") for c in table.columns.values()):
        return None
    found: dict[int, tuple[str, str]] = {}
    for row, _, record in picks:
        if record.start is None:
            return None
        period = (record.start.raw, record.end.raw if record.end is not None else record.start.raw)
        if found.setdefault(row, period) != period:
            return None
    return found


def _part_sheet(table: _Table, picks: list[tuple[int, int, UsageRecord]], taken: set[str],
                normalize: bool) -> PartSheet | None:
    """The rows and columns of ``table`` that one kind of evidence reads: its quantity cells (``picks``: data row, column,
    reading), the columns that say where and what (facility, unit, stream) and the header rows over them, whatever merged cell
    they sat under. The period is written as a start and an end the table's own reading gave (a month label or a date cell
    that stands for a month would be read as a day by a reader that does not read the layout); with ``normalize`` off the
    period columns are kept as they were. The title lines above the table go with it, and a place only the tab's name gave is
    written as a line."""

    columns = table.columns
    quantity_keys = {key for _, key, _ in picks}
    periods = _row_periods(table, picks) if normalize else None
    kept_roles = ("facility", "unit", "stream") if periods is not None else ("facility", "period", "start", "end", "unit", "stream")
    levels_count = len(table.header_rows)
    rows_kept = sorted({row for row, _, _ in picks})
    out_columns: list[_OutColumn] = []
    for key in sorted(quantity_keys | {c.key for c in columns.values() if c.role in kept_roles}):
        column = columns[key]
        out_columns.append(_OutColumn(
            [column.levels[n] if n < len(column.levels) else "" for n in range(levels_count)], column.label,
            key not in quantity_keys,
            {i: _cell_value(table.cells[i].get(key), key in quantity_keys, table.european) for i in rows_kept}))
    if periods is not None:
        for number, name in enumerate(("Period start", "Period end")):
            out_columns.append(_OutColumn([""] * (levels_count - 1) + [name], name, True,
                                          {i: periods[i][number] for i in rows_kept}))
    out: list[list[object]] = []
    for row in table.above:
        if len(row.cells) == 1:
            out.append([row.cells[0].text])
    # A place only a title line or the tab's name gave stays a weak claim: the title lines go with the part and a tab's place is
    # one line of its own. It is never written as a Facility column, which every reader takes for a strong claim.
    if (not any(c.role == "facility" for c in columns.values()) and _title_facility(table, table.sheet) is None
            and (place := _sheet_place(table.sheet))):
        out.append([place])
    for level in range(levels_count):
        shown = [c.levels[level] for c in out_columns]
        if sum(1 for text in shown if text.strip()) == 1:
            # a header row of one cell is no header row: the columns that said where and when had a merged cell down
            # over it ("Month" over two rows); each says its own name again, which changes nothing it reads
            shown = [text if text.strip() or not c.context else c.label for text, c in zip(shown, out_columns)]
        if any(text.strip() for text in shown):
            out.append([text if text.strip() else None for text in shown])
    for index in rows_kept:
        out.append([c.values[index] for c in out_columns])
    if table.year is not None and _year_hint(_grid_rows(out, table.sheet)) != table.year:
        out.insert(0, [f"Energy data {table.year}"])  # a line that names the year and no place
    return PartSheet(_sheet_name(table.sheet, taken), out)


def split_by_kind(rows: Sequence[Row], kind_of: Callable[[UsageRecord], str | None],
                  normalize: bool = True) -> dict[str, KindPart]:
    """The data tables of a grid-like document cut into one part per kind of evidence (``kind_of`` names a reading's kind, or
    ``None`` for one that is no evidence of any kind we read: that reading goes into no part). A quantity cell belongs to one
    part only, so nothing is counted in two parts; totals and columns that are no usage are in none. Empty when the document
    has no layout tables or its readings are of one kind."""

    tables = layout_tables(rows)
    skip = rollup_sheets(tables)
    kept = [t for t in tables if t.sheet not in skip]
    parts: dict[str, KindPart] = {}
    taken: dict[str, set[str]] = {}
    for table in kept:
        by_kind: dict[str, list[int]] = {}
        for position, record in enumerate(table.records):
            kind = kind_of(record)
            if kind is not None:
                by_kind.setdefault(kind, []).append(position)
        for kind, positions in by_kind.items():
            sheet = _part_sheet(table, [(*table.sources[p], table.records[p]) for p in sorted(positions)],
                                taken.setdefault(kind, set()), normalize)
            if sheet is None:
                continue
            part = parts.setdefault(kind, KindPart(kind))
            part.sheets.append(sheet)
            part.expected.extend(record_signature(table.records[p]) for p in positions)
    return parts if len(parts) >= 2 else {}
