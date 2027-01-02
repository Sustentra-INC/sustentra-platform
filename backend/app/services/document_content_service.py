"""The content of an uploaded spreadsheet, CSV, Word/text file or email, for the source pane.

A PDF or image is shown as a page picture with the value outlined on it. These files have
no page, so the pane draws their content instead: a grid for a workbook or CSV, lines for
Word, text and emails. The numbering is the parsers' own, so an extracted value's source reference
points at the right spot:

- Excel: sheet name and cell ("D2"), as ``openpyxl`` reports them (the ``.xls`` reader
  numbers cells the same way).
- CSV: the row number in the file, counting blank rows (the CSV parser's ``r<N>``).
- Word / text / email: the n-th non-empty line (the text parser's block ``b<N>``); an email's
  lines are the email parser's own rendering (headers, message text, attachment names).

The work and the response are bounded whatever the file holds: one budget for all cells
and characters, a cap on rows scanned (empty ones included) and on line length, and Word
files whose text parts are too large are not drawn. A cut file says so (``truncated``).
"""

from __future__ import annotations

import csv
import re
import zipfile
from collections.abc import Iterable, Iterator
from datetime import date, time
from itertools import islice
from pathlib import Path
from typing import Any, NamedTuple

from backend.app.adapters.parsers.doc_parser import doc_text
from backend.app.adapters.parsers.doc_reader import DocError
from backend.app.adapters.parsers.docx_parser import MAX_DOCX_TEXT_BYTES, DocxError, docx_text
from backend.app.adapters.parsers.email_parser import email_text, read_email_file
from backend.app.adapters.parsers.email_reader import EmailError, EmailPackage
from backend.app.adapters.parsers.excel_parser import (
    WorkbookTooLarge,
    WorkbookUnsafe,
    _coerce_cell_value,
    _is_blank,
    read_only_workbook,
)
from backend.app.adapters.parsers.xls_parser import (
    FilledCells,
    XlsBudget,
    XlsError,
    is_zip,
    open_xls,
    xls_worksheets,
)
from backend.app.services.cell_dates import shown_date
from backend.app.services.parser_service import ParserService

MAX_SHEETS = 30
MAX_COLUMNS = 60
MAX_SCANNED_ROWS = 20_000  # per sheet, empty rows included
MAX_CELLS = 50_000  # in the whole response
MAX_CHARS = 2_000_000  # in the whole response
MAX_CELL_CHARS = 500
MAX_LINE_CHARS = 2_000

# Opening a workbook at a cell: the rows either side of it, the columns around it, and how much
# of the rest of the sheet is read to know its used range. Excel's own limits bound the cell.
FOCUS_ROWS_BEFORE = 100
FOCUS_ROWS_SPAN = 201  # rows returned at most, the target row included
FOCUS_TAIL_ROWS = 50_000  # rows read after the window, to find the sheet's used range
MAX_EXCEL_ROW = 1_048_576
MAX_EXCEL_COLUMN = 16_384  # XFD
MAX_SHEET_NAME_CHARS = 255
_A1 = re.compile(r"\$?([A-Za-z]{1,3})\$?([0-9]{1,7})")


class UnsupportedContent(ValueError):
    """The file is shown as pages (PDF, image), or cannot be shown at all."""


class UnreadableContent(ValueError):
    """The file could not be opened, or is too large to draw."""


class FocusError(ValueError):
    """A sheet/cell request that cannot be served. ``code`` is the ``detail`` of the response and
    ``status`` its HTTP status: 404 ``sheet_not_found``, 422 ``invalid_cell`` (not A1 notation, or outside
    Excel's limits), ``cell_not_found`` (inside the limits but outside the sheet's used range),
    ``sheet_required`` (a cell without a sheet) and ``focus_not_supported`` (a CSV, Word, text or email file)."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


class _Budget:
    """Cells and characters left for the response."""

    def __init__(self) -> None:
        self.cells = MAX_CELLS
        self.chars = MAX_CHARS

    def take(self, texts: list[str | None]) -> bool:
        used = sum(len(t) for t in texts if t)
        filled = sum(1 for t in texts if t)
        if filled > self.cells or used > self.chars:
            return False
        self.cells -= filled
        self.chars -= used
        return True


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


class _Dated(NamedTuple):
    """A date or time cell before it is made text, with the format the sheet gives it."""

    value: date | time
    number_format: str | None = None


def _held(value: Any, number_format: str | None = None) -> Any:
    """A cell's value as the pane's rows carry it: a date or time stays one until it is drawn."""

    return _Dated(value, number_format) if isinstance(value, (date, time)) else _coerce_cell_value(value)


def _row(values: dict[int, Any], cells: list[str | None], first_column: int = 0, **row: Any) -> dict[str, Any]:
    """A drawn row. ``cells`` is the text as the parsers read it; ``shown`` (only on a row with dates) is what to
    print instead, by the cell's place in ``cells``."""

    shown = {str(column - first_column): shown_date(value.value, value.number_format)
             for column, value in sorted(values.items())
             if isinstance(value, _Dated) and 0 <= column - first_column < len(cells)}
    return {**row, "cells": cells, **({"shown": shown} if shown else {})}


def _cell(value: Any) -> str | None:
    if isinstance(value, _Dated):
        value = _coerce_cell_value(value.value)
    if value is None:
        return None
    text = str(value)
    return _clip(text, MAX_CELL_CHARS) if text.strip() else None


# A sheet as the pane reads it: its name, then every row scanned (empty ones included) as
# the row's number in the workbook and its non-empty values by 0-based column.
PaneSheet = tuple[str, Iterator[tuple[int | None, dict[int, Any]]]]


def _sheet_rows(scanned_rows: Iterator[tuple[int | None, dict[int, Any]]], budget: _Budget
                ) -> tuple[list[dict[str, Any]], int, bool, bool]:
    """One sheet's drawn rows and width; whether it was cut, and whether the response's budget is what cut it."""

    rows: list[dict[str, Any]] = []
    width = 0
    for scanned, (number, values) in enumerate(scanned_rows, start=1):
        if scanned > MAX_SCANNED_ROWS:
            return rows, width, True, False
        # Placed by the cell's own column, as its "D2" reference says.
        placed = {column: text for column, value in values.items() if (text := _cell(value)) is not None}
        if not placed:
            continue
        cells = [placed.get(i) for i in range(max(placed) + 1)]
        if not budget.take(cells):
            return rows, width, True, True
        width = max(width, len(cells))
        rows.append(_row(values, cells, number=number))
    return rows, width, False, False


def _sheets(sheets: Iterable[PaneSheet], sheet_count: int, budget: _Budget) -> dict[str, Any]:
    drawn: list[dict[str, Any]] = []
    truncated = sheet_count > MAX_SHEETS
    for name, scanned_rows in islice(sheets, MAX_SHEETS):
        rows, width, cut, _ = _sheet_rows(scanned_rows, budget)
        truncated = truncated or cut
        if rows:
            drawn.append({"name": name, "columns": width, "rows": rows})
        if truncated and budget.cells <= 0:
            break
    return {"kind": "sheets", "sheets": drawn, "truncated": truncated}


def _every_sheet(sheets: Iterable[PaneSheet], budget: _Budget) -> dict[str, Any]:
    """Every sheet in the file's order, empty ones too. Cells are read from the first sheet on while the response's
    budget and ``MAX_SHEETS`` last; each sheet after that is its name alone (``loaded: false``), never opened, to be
    asked for on its own. ``truncated`` is on a sheet whose sent rows are not all of it."""

    drawn: list[dict[str, Any]] = []
    full = False
    for index, (name, scanned_rows) in enumerate(sheets):
        if not full and index < MAX_SHEETS:
            untouched = budget.cells == MAX_CELLS
            rows, width, cut, spent = _sheet_rows(scanned_rows, budget)
            full = spent
            # A sheet the earlier ones left too little for is sent whole later, not in part now.
            if not spent or untouched:
                drawn.append({"name": name, "columns": width, "rows": rows, **({"truncated": True} if cut else {})})
                continue
        drawn.append({"name": name, "columns": 0, "rows": [], "loaded": False})
    return {"kind": "sheets", "sheets": drawn, "truncated": any(s.get("truncated") for s in drawn)}


def _chosen(sheets: Iterable[PaneSheet], count: int, budget: _Budget, all_sheets: bool,
            only: str | None) -> dict[str, Any]:
    if only is not None:
        one = next((sheet for sheet in sheets if sheet[0] == only), None)
        if one is None:
            raise FocusError(404, "sheet_not_found")
        return _every_sheet([one], budget)
    return _every_sheet(sheets, budget) if all_sheets else _sheets(sheets, count, budget)


def _workbook(path: Path, budget: _Budget, all_sheets: bool = False, only: str | None = None) -> dict[str, Any]:
    try:
        workbook = read_only_workbook(path)
    except WorkbookUnsafe as exc:
        raise UnreadableContent("This workbook contains content that can't be read safely.") from exc
    except WorkbookTooLarge as exc:
        raise UnreadableContent("This workbook is too large to show here. Download it to check the value.") from exc
    except Exception as exc:  # noqa: BLE001 - any load failure is "unreadable"
        raise UnreadableContent("The workbook could not be opened.") from exc
    try:
        sheets = ((worksheet.title, _openpyxl_rows(worksheet)) for worksheet in workbook.worksheets)
        return _chosen(sheets, len(workbook.worksheets), budget, all_sheets, only)
    finally:
        workbook.close()


def _openpyxl_rows(worksheet: Any) -> Iterator[tuple[int | None, dict[int, Any]]]:
    # Read only the cells the sheet holds, not its declared (possibly huge) dimension.
    worksheet.reset_dimensions()
    for row in worksheet.iter_rows(max_col=MAX_COLUMNS):
        number: int | None = None
        values: dict[int, Any] = {}
        for cell in row:
            value = _held(cell.value, getattr(cell, "number_format", None))
            column = getattr(cell, "column", None)
            if _is_blank(value) or not isinstance(column, int):
                continue
            number = number or getattr(cell, "row", None)
            values[column - 1] = value
        yield number, values


def _xls_workbook(path: Path, budget: _Budget, all_sheets: bool = False, only: str | None = None) -> dict[str, Any]:
    """An Excel 97-2003 workbook, through the parser's own reader. An .xlsx saved with an
    .xls name is read as an .xlsx, as the parser does."""

    if is_zip(path):
        return _workbook(path, budget, all_sheets, only)
    try:
        book, _notes = open_xls(path)
    except XlsError as exc:
        raise UnreadableContent(exc.message) from exc
    loading = XlsBudget()
    try:
        # Only the columns the pane draws are looked at, and only filled cells converted.
        sheets = ((name, _xls_rows(rows)) for name, rows in xls_worksheets(book, loading, max_columns=MAX_COLUMNS, keep_dates=True))
        content = _chosen(sheets, book.nsheets, budget, all_sheets, only)
    except FocusError:
        raise
    except XlsError as exc:
        raise UnreadableContent(exc.message) from exc
    except Exception as exc:  # noqa: BLE001 - a damaged sheet stream
        raise UnreadableContent("The workbook could not be opened.") from exc
    finally:
        book.release_resources()
    if loading.stopped:
        content["truncated"] = True
    return content


def _xls_rows(rows: Iterator[FilledCells]) -> Iterator[tuple[int | None, dict[int, Any]]]:
    for number, cells in enumerate(rows, start=1):
        yield number, {column: _held(value) for column, value in cells}


def _decoded(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="replace")


def _csv(path: Path, budget: _Budget) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    width = 0
    truncated = False
    try:
        for number, values in enumerate(csv.reader(_decoded(path).splitlines()), start=1):
            if number > MAX_SCANNED_ROWS:
                truncated = True
                break
            if not any(str(v).strip() for v in values):
                continue
            truncated = truncated or len(values) > MAX_COLUMNS
            cells = [_cell(v) for v in values[:MAX_COLUMNS]]
            if not budget.take(cells):
                truncated = True
                break
            width = max(width, len(cells))
            rows.append({"number": number, "cells": cells})
    except csv.Error as exc:  # a field longer than the csv module's limit (131,072 characters)
        raise UnreadableContent("This CSV file could not be read (a field is too long).") from exc
    return {"kind": "sheets", "sheets": [{"name": None, "columns": width, "rows": rows}] if rows else [],
            "truncated": truncated}


def _lines(text: str, budget: _Budget) -> dict[str, Any]:
    lines: list[str] = []
    truncated = False
    for line in (line for line in text.splitlines() if line.strip()):
        clipped = _clip(line, MAX_LINE_CHARS)
        if not budget.take([clipped]):
            truncated = True
            break
        truncated = truncated or clipped != line
        lines.append(clipped)
    return {"kind": "lines", "lines": lines, "truncated": truncated}


def _docx_text_size(path: Path) -> int:
    try:
        with zipfile.ZipFile(path) as archive:
            return sum(info.file_size for info in archive.infolist()
                       if info.filename == "word/document.xml"
                       or (info.filename.startswith(("word/header", "word/footer")) and info.filename.endswith(".xml")))
    except zipfile.BadZipFile as exc:
        raise UnreadableContent("The file is not a valid .docx (it could not be opened).") from exc


def document_content(path: Path, mime_type: str | None = None, *, email: EmailPackage | None = None,
                     all_sheets: bool = False, only_sheet: str | None = None) -> dict[str, Any]:
    """The file's content as sheets (Excel, CSV) or lines (Word, text, email). ``email`` is the
    already-read package of an email file, so a caller that also needs it reads (and converts) it once.

    ``all_sheets``: a workbook lists every sheet, those past the budget without cells (``_every_sheet``).
    ``only_sheet``: a workbook's one sheet of that name, read whole within the same limits."""

    kind = ParserService.parser_kind(path, mime_type)
    budget = _Budget()
    if only_sheet is not None:
        if kind not in ("excel", "xls"):
            if kind in ("csv", "docx", "doc", "text", "email"):
                raise FocusError(422, "focus_not_supported")
            raise UnsupportedContent("This file is shown as pages, not as content.")
        if len(only_sheet) > MAX_SHEET_NAME_CHARS:
            raise FocusError(404, "sheet_not_found")
    if kind == "excel":
        return _workbook(path, budget, all_sheets, only_sheet)
    if kind == "xls":
        return _xls_workbook(path, budget, all_sheets, only_sheet)
    if kind == "csv":
        return _csv(path, budget)
    if kind == "docx":
        if _docx_text_size(path) > MAX_DOCX_TEXT_BYTES:
            raise UnreadableContent("This Word document is too large to show here. Download it to check the value.")
        try:
            return _lines(docx_text(path), budget)
        except DocxError as exc:
            raise UnreadableContent(str(exc)) from exc
    if kind == "doc":
        try:
            return _lines(doc_text(path), budget)
        except DocError as exc:
            raise UnreadableContent(exc.message) from exc
    if kind == "text":
        return _lines(_decoded(path), budget)
    if kind == "email":
        try:
            return _lines(email_text(email if email is not None else read_email_file(path)), budget)
        except EmailError as exc:
            raise UnreadableContent(exc.message) from exc
    raise UnsupportedContent("This file is shown as pages, not as content.")


def parse_cell(cell: str) -> tuple[int, int]:
    """A1 notation (``B12``, ``$B$12``, ``xfd1048576``) as (row, 0-based column), within Excel's limits."""

    match = _A1.fullmatch(cell) if isinstance(cell, str) else None
    if match is None:
        raise FocusError(422, "invalid_cell")
    column = 0
    for letter in match.group(1).upper():
        column = column * 26 + (ord(letter) - 64)
    row = int(match.group(2))
    if not 1 <= row <= MAX_EXCEL_ROW or not 1 <= column <= MAX_EXCEL_COLUMN:
        raise FocusError(422, "invalid_cell")
    return row, column - 1


def _column_letters(column: int) -> str:
    letters = ""
    number = column + 1
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _window(row: int | None, column: int | None) -> tuple[int, int, int, int]:
    """(first row, last row, first column, end column exclusive) of the window around the cell."""

    first = 1 if row is None else max(1, row - FOCUS_ROWS_BEFORE)
    start = 0 if column is None else max(0, column - MAX_COLUMNS // 2)
    return first, first + FOCUS_ROWS_SPAN - 1, start, start + MAX_COLUMNS


def _focused(name: str, rows: Iterator[tuple[int | None, dict[int, Any]]], row: int | None, column: int | None,
             *, first_read: int = 1, declared: tuple[int | None, int | None] = (None, None),
             exact: bool = False) -> dict[str, Any]:
    """One sheet's window. ``rows`` are the rows from row ``first_read`` on (empty ones included), each with its
    non-empty values by 0-based column, and are only consumed up to the end of the window (and, for a reader that
    cannot skip, a bounded tail; then ``exact`` says the rows seen are the whole sheet, so they give its used range). With no ``row``, the window is the top of the sheet. ``declared`` is the sheet's
    own (rows, columns) dimension, when it has one."""

    first, last, start, end = _window(row, column)
    budget = _Budget()
    drawn: list[dict[str, Any]] = []
    used_row = used_column = 0
    exhausted = True
    width = 0
    value: str | None = None
    seen_row = seen_column = 0  # the furthest content in the window
    for number, (_ignored, values) in enumerate(rows, start=first_read):
        if number > last + FOCUS_TAIL_ROWS:
            exhausted = False
            break
        if values:
            used_row, used_column = number, max(used_column, max(values) + 1)
        if not first <= number <= last:
            continue
        placed = {c: t for c, v in values.items() if start <= c < end and (t := _cell(v)) is not None}
        if placed:
            seen_row, seen_column = max(seen_row, number), max(seen_column, max(placed) + 1)
        if number == row and column is not None:
            value = placed.get(column)
        if not placed and number != row:
            continue
        cells = [placed.get(i) for i in range(start, max(placed) + 1)] if placed else []
        budget.take(cells)  # at most 201 rows of 60 cells: far under the response budget
        width = max(width, len(cells))
        drawn.append(_row(values, cells, start, number=number))
    if exact and exhausted:
        declared = (used_row, used_column)
    elif exact and row is not None and column is not None:
        # Rows go on past what was read (the sheet is longer than the tail): its rows reach at least this far, so a
        # blank cell of the window is a blank cell, not a missing one. The columns are those of the rows seen.
        declared = (last + FOCUS_TAIL_ROWS, used_column)
    if row is not None and column is not None:
        # Outside the used range: nothing in the window, or beyond the sheet's own dimension when the content
        # seen agrees with it (a dimension the content already exceeds is not trusted).
        declared_rows, declared_columns = declared
        known = declared_rows is not None and declared_columns is not None
        inside = known and row <= (declared_rows or 0) and column < (declared_columns or 0)
        agrees = known and seen_row <= (declared_rows or 0) and seen_column <= (declared_columns or 0)
        if (seen_row == 0 and not inside) or (seen_row > 0 and agrees and not inside):
            raise FocusError(422, "cell_not_found")
    sheet: dict[str, Any] = {"name": name, "columns": width, "first_column": start, "rows": drawn,
                             "first_row": first, "last_row": max(first, drawn[-1]["number"]) if drawn else first}
    more_below = used_row > last or not exhausted or (declared[0] or 0) > last
    content: dict[str, Any] = {"kind": "sheets", "sheets": [sheet], "truncated": first > 1 or more_below}
    if row is not None and column is not None:
        content["focus"] = {"sheet": name, "row": row, "column": column, "cell": f"{_column_letters(column)}{row}",
                            "value": value}
    return content


def _focus_workbook(path: Path, sheet: str, row: int | None, column: int | None) -> dict[str, Any]:
    try:
        workbook = read_only_workbook(path)
    except WorkbookUnsafe as exc:
        raise UnreadableContent("This workbook contains content that can't be read safely.") from exc
    except WorkbookTooLarge as exc:
        raise UnreadableContent("This workbook is too large to show here. Download it to check the value.") from exc
    except Exception as exc:  # noqa: BLE001 - any load failure is "unreadable"
        raise UnreadableContent("The workbook could not be opened.") from exc
    try:
        worksheet = next((w for w in workbook.worksheets if w.title == sheet), None)
        if worksheet is None:
            raise FocusError(404, "sheet_not_found")
        first, last, start, end = _window(row, column)
        declared = (getattr(worksheet, "max_row", None), getattr(worksheet, "max_column", None))
        rows_declared, columns_declared = declared
        if (rows_declared and columns_declared and rows_declared * columns_declared > 1 and row is not None
                and column is not None and (row > rows_declared or column >= columns_declared)):
            # The sheet's own dimension (a lone A1 is how some writers say "unknown") ends before the cell: refused
            # without reading rows, so a far cell costs no more than opening the workbook.
            raise FocusError(422, "cell_not_found")
        if not (rows_declared and columns_declared) or rows_declared * columns_declared <= 1:
            # No dimension (or a lone A1, how some writers say "unknown"): the window alone cannot say whether the
            # sheet goes on below it or has content elsewhere, so the rows are read from the top (whole rows) up to a
            # bounded tail past the window, and the sheet's used range comes from what is seen (as for a .xls).
            worksheet.reset_dimensions()  # a lone A1 would otherwise bound the read to that one cell
            cells = worksheet.iter_rows(min_col=start + 1, max_col=end)  # the window's columns, which hold the target's
            return _focused(worksheet.title, _openpyxl_rows_in(cells), row, column, exact=True)
        # Only the window is read: the rows before it are skipped, nothing after it is looked at.
        cells = worksheet.iter_rows(min_row=first, max_row=last, min_col=start + 1, max_col=end)
        return _focused(worksheet.title, _openpyxl_rows_in(cells), row, column, first_read=first,
                        declared=declared)
    finally:
        workbook.close()


def _openpyxl_rows_in(rows: Iterable[Any]) -> Iterator[tuple[int | None, dict[int, Any]]]:
    for cells in rows:
        values: dict[int, Any] = {}
        for cell in cells:
            value = _held(cell.value, getattr(cell, "number_format", None))
            index = getattr(cell, "column", None)
            if not _is_blank(value) and isinstance(index, int):
                values[index - 1] = value
        yield None, values


def _focus_xls(path: Path, sheet: str, row: int | None, column: int | None) -> dict[str, Any]:
    if is_zip(path):
        return _focus_workbook(path, sheet, row, column)
    try:
        book, _notes = open_xls(path)
    except XlsError as exc:
        raise UnreadableContent(exc.message) from exc
    try:
        wanted = (0 if column is None else max(0, column - MAX_COLUMNS // 2)) + MAX_COLUMNS
        for name, rows in xls_worksheets(book, XlsBudget(), max_columns=wanted, keep_dates=True):
            if name == sheet:
                return _focused(name, _xls_rows(rows), row, column, exact=True)
        raise FocusError(404, "sheet_not_found")
    except XlsError as exc:
        raise UnreadableContent(exc.message) from exc
    except FocusError:
        raise
    except Exception as exc:  # noqa: BLE001 - a damaged sheet stream
        raise UnreadableContent("The workbook could not be opened.") from exc
    finally:
        book.release_resources()


def document_content_at(path: Path, mime_type: str | None, sheet: str | None, cell: str | None) -> dict[str, Any]:
    """A workbook's ``sheet`` as a window of rows around ``cell`` (A1 notation), the cell marked in ``focus`` with
    the value read there. The sheet name is matched exactly. Nothing but that one sheet is returned, at most
    ``FOCUS_ROWS_SPAN`` rows and ``MAX_COLUMNS`` columns, whatever the workbook holds. A sheet with no cell
    is its top rows. Raises ``FocusError`` for a request that cannot be served."""

    if cell is not None and sheet is None:
        raise FocusError(422, "sheet_required")
    row, column = parse_cell(cell) if cell is not None else (None, None)
    assert sheet is not None
    if len(sheet) > MAX_SHEET_NAME_CHARS:
        raise FocusError(404, "sheet_not_found")
    kind = ParserService.parser_kind(path, mime_type)
    if kind == "excel":
        return _focus_workbook(path, sheet, row, column)
    if kind == "xls":
        return _focus_xls(path, sheet, row, column)
    if kind in ("csv", "docx", "doc", "text", "email"):
        raise FocusError(422, "focus_not_supported")
    raise UnsupportedContent("This file is shown as pages, not as content.")
