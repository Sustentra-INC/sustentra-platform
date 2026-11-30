"""Excel workbook parser adapter.

Normalizes ``.xlsx`` workbooks into a ``parser_output`` object using ``openpyxl``.
Every non-empty cell becomes a traceable text block plus source reference, and
each worksheet with content produces a table. No business-field inference is
performed here.

``parser_output_from_sheets`` builds that output from any reader's sheets, so the
Excel 97-2003 reader (``xls_parser``) gives exactly the same shape: the same block
ids, ``excel_cell`` source references and tables.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterable, Iterator, Sequence
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from backend.app.adapters.parsers.zip_budget import ArchiveTooLarge, check_budget
from backend.app.adapters.parsers.base import (
    PARSER_RUNTIME_VERSION,
    build_empty_parser_output,
    build_failed_parser_output,
    build_parser_output,
    build_source_reference,
    build_text_block,
    build_warning,
    snippet,
)

PARSER_NAME = "openpyxl"

# One cell as a reader hands it over: its coordinate ("D2") and its coerced value. An
# empty cell needs no coordinate (openpyxl's read-only rows pad with cells that have
# none), but it still takes its place in the table row.
SheetCell = tuple[str | None, Any]
# One worksheet: its name, then its rows from the top.
Sheet = tuple[str, Iterable[Sequence[SheetCell]]]


def _coerce_cell_value(value: Any) -> str | int | float | bool | None:
    """Coerce a workbook cell value into a JSON/table-safe scalar."""

    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float, str)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def parser_output_from_sheets(
    sheets: Iterable[Sheet],
    *,
    parser_name: str,
    document_id: str,
    processing_run_id: str,
    warnings: list[dict[str, str]] | None = None,
    max_sheets: int | None = None,
    max_rows_per_sheet: int | None = None,
    max_cells: int | None = None,
    max_table_slots: int | None = None,
) -> dict:
    """Build a workbook's ``parser_output`` from its sheets.

    Every non-empty cell becomes a text block ``<parser>-<sheet>-<coordinate>`` with an
    ``excel_cell`` source reference (sheet name and coordinate), and each sheet with
    content becomes one table of its rows. With a limit on sheets, rows per sheet, filled
    cells or table slots (every cell a table row holds, empty padding included), reading
    stops there and the output is ``partial``, with a ``workbook_truncated`` warning saying where.
    """

    warnings = list(warnings or [])
    text_blocks: list[dict] = []
    source_references: list[dict] = []
    tables: list[dict] = []
    cell_counter = 0
    slots_used = 0
    stopped: list[str] = []

    for sheet_index, (sheet_name, rows) in enumerate(sheets, start=1):
        if max_sheets is not None and sheet_index > max_sheets:
            stopped.append(f"after {max_sheets} sheets")
            break
        table_rows: list[list[Any]] = []
        sheet_has_content = False
        cell_limit_reached = False
        slot_limit_reached = False

        for row_index, row in enumerate(rows):
            if max_rows_per_sheet is not None and row_index >= max_rows_per_sheet:
                stopped.append(f"after row {max_rows_per_sheet} of sheet '{sheet_name}'")
                break
            if max_table_slots is not None:
                slots_used += len(row)
                if slots_used > max_table_slots:
                    slot_limit_reached = True
                    break
            table_row: list[Any] = []
            for coordinate, value in row:
                if coordinate is None or _is_blank(value):
                    table_row.append(value)
                    continue
                if max_cells is not None and cell_counter >= max_cells:
                    cell_limit_reached = True
                    break
                table_row.append(value)

                sheet_has_content = True
                cell_counter += 1
                block_id = f"{parser_name}-{sheet_name}-{coordinate}"
                source_reference_id = f"SRC-{parser_name}-c{cell_counter}"
                cell_text = str(value)
                source_references.append(
                    build_source_reference(
                        source_reference_id,
                        document_id,
                        sheet_name=sheet_name,
                        cell_or_range=coordinate,
                        text_snippet=snippet(cell_text),
                        parser_block_ids=[block_id],
                        source_kind="excel_cell",
                    )
                )
                text_blocks.append(
                    build_text_block(
                        block_id,
                        cell_text,
                        source_reference_id=source_reference_id,
                    )
                )

            table_rows.append(table_row)
            if cell_limit_reached:
                break

        if sheet_has_content:
            tables.append(
                {
                    "table_id": f"{parser_name}-{sheet_name}-t{sheet_index}",
                    "page_number": None,
                    "sheet_name": sheet_name,
                    "rows": table_rows,
                    "confidence": None,
                    "bounding_box": None,
                    "source_reference_id": None,
                }
            )
        if cell_limit_reached:
            stopped.append(f"after {max_cells} filled cells, in sheet '{sheet_name}'")
            break
        if slot_limit_reached:
            stopped.append(f"after {max_table_slots} table cells, in sheet '{sheet_name}'")
            break

    if stopped:
        warnings.append(
            build_warning(
                "workbook_truncated",
                "The workbook is larger than can be read here. Reading stopped " + "; ".join(stopped) + ".",
            )
        )

    if not text_blocks:
        warnings.append(
            build_warning(
                "empty_document",
                "Workbook contained no non-empty cells.",
                severity="info",
            )
        )
        return build_empty_parser_output(
            document_id=document_id,
            processing_run_id=processing_run_id,
            parser_name=parser_name,
            warnings=warnings,
        )

    return build_parser_output(
        document_id=document_id,
        processing_run_id=processing_run_id,
        parser_name=parser_name,
        status="partial" if stopped else "parsed",
        text_blocks=text_blocks,
        tables=tables,
        source_references=source_references,
        warnings=warnings,
    )


# openpyxl's read-only mode streams the worksheets but loads every other XML part (shared
# strings, styles, the workbook) whole. Those are budgeted tightly; the sheets, which are
# streamed, get a larger total.
_MAX_SUPPORT_PART_BYTES = 50 * 1024 * 1024
_MAX_SHEETS_BYTES = 256 * 1024 * 1024


class WorkbookTooLarge(ValueError):
    """The workbook would inflate past the budget; it is refused before openpyxl opens it."""


def _is_sheet(name: str) -> bool:
    return name.startswith("xl/worksheets/") and name.endswith(".xml")


# What openpyxl's read-only mode loads in full. Pivot caches, drawings, charts and media are never
# read for worksheets, so they do not count (a real workbook with a big pivot cache must still open).
_LOADED_WHOLE_PREFIXES = ("xl/theme/", "docProps/", "xl/externalLinks/")
_LOADED_WHOLE_NAMES = {"[Content_Types].xml", "xl/workbook.xml", "xl/sharedStrings.xml", "xl/styles.xml"}


def _loaded_whole(name: str) -> bool:
    return name in _LOADED_WHOLE_NAMES or name.endswith(".rels") or name.startswith(_LOADED_WHOLE_PREFIXES)


# Excel's own limits: a worksheet has at most 16,384 columns and 1,048,576 rows, and a cell holds at
# most 32,767 characters. openpyxl builds every <row> (all its cells) before it yields the row, so a
# sheet that is one enormous row is a memory bomb however small the file is on disk.
MAX_ROW_CELLS = 16_384
MAX_SHEET_ROWS = 1_048_576
MAX_CELL_CHARS = 32_767


_STRUCTURAL = frozenset({"worksheet", "sheetData", "row", "c", "v", "f", "is", "t", "r", "rPr", "rPh", "si", "sst"})
MAX_OTHER_ELEMENTS = 500_000  # elements openpyxl keeps whole (sheetPr, cols, mergeCells ...): ~80 B each
MAX_CELL_ELEMENTS = 100_000  # inside one cell: rich-text runs of a 32,767-character string
MAX_TEXT_OUTSIDE_CELLS = 1024 * 1024  # non-blank text outside cells, per part
MAX_TEXT_RUN = 1024 * 1024  # one unbroken text node (blank or not)
MAX_PENDING_BYTES = 256 * 1024  # bytes expat holds for one unfinished token (a tag, an attribute, a comment)
_SCAN_FEED = 16 * 1024


class WorkbookUnsafe(WorkbookTooLarge):
    """The workbook has content that cannot be read safely (not only a size)."""


def _scan_part(stream: Any, *, row_tag: str, cell_tag: str, is_sheet: bool) -> None:
    """Stream one XML part through expat and refuse what openpyxl would hold in memory without limit: a row
    over MAX_ROW_CELLS cells, more than MAX_SHEET_ROWS rows, a cell (or shared string) over MAX_CELL_CHARS
    characters, too many elements it keeps whole, long text outside cells, or a single token (tag, attribute)
    over MAX_PENDING_BYTES, which expat would buffer entire. Nothing is kept, so memory stays flat. A part that
    is not well-formed is left to openpyxl to report."""

    from xml.parsers import expat

    state = {"cells": 0, "rows": 0, "chars": 0, "in_cell": False, "other": 0, "in_cell_elements": 0,
             "outside_text": 0, "run": 0}

    def start(name: str, _attrs: Any) -> None:
        state["run"] = 0
        local = name.rsplit(" ", 1)[-1]
        if local == row_tag:
            state["rows"] += 1
            state["cells"] = 0
            if state["rows"] > MAX_SHEET_ROWS:
                raise WorkbookTooLarge("The workbook has too many rows to read.")
        elif local == cell_tag:
            state["cells"] += 1
            state["chars"] = 0
            state["in_cell"] = True
            state["in_cell_elements"] = 0
            if is_sheet and state["cells"] > MAX_ROW_CELLS:
                raise WorkbookTooLarge("A row of the workbook has too many cells to read.")
        elif state["in_cell"]:
            state["in_cell_elements"] += 1
            if state["in_cell_elements"] > MAX_CELL_ELEMENTS:
                raise WorkbookTooLarge("A cell of the workbook is too large to read.")
        elif local not in _STRUCTURAL:
            state["other"] += 1
            if state["other"] > MAX_OTHER_ELEMENTS:
                raise WorkbookTooLarge("The workbook has too many elements to read.")

    def end(name: str) -> None:
        state["run"] = 0
        if name.rsplit(" ", 1)[-1] == cell_tag:
            state["in_cell"] = False

    def text(data: str) -> None:
        state["run"] += len(data)
        if state["run"] > MAX_TEXT_RUN:
            raise WorkbookTooLarge("The workbook has too much text to read.")
        if state["in_cell"]:
            state["chars"] += len(data)
            if state["chars"] > MAX_CELL_CHARS:
                raise WorkbookTooLarge("A cell of the workbook is too large to read.")
        elif data.strip():
            state["outside_text"] += len(data)
            if state["outside_text"] > MAX_TEXT_OUTSIDE_CELLS:
                raise WorkbookTooLarge("The workbook has too much text to read.")

    def doctype(*_args: Any) -> None:
        raise WorkbookUnsafe("This workbook contains content that can't be read safely.")

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    parser.StartDoctypeDeclHandler = doctype
    fed = 0
    try:
        while chunk := stream.read(_SCAN_FEED):
            parser.Parse(chunk, False)
            fed += len(chunk)
            # Expat keeps an unfinished token whole. CurrentByteIndex is where the last event began, so what
            # lies beyond it is still buffered (a huge attribute or comment never produces an event).
            if fed - parser.CurrentByteIndex > MAX_PENDING_BYTES:
                raise WorkbookTooLarge("The workbook has content too large to read.")
        parser.Parse(b"", True)
    except expat.ExpatError:
        return


def _scan_workbook_shapes(archive: zipfile.ZipFile) -> None:
    for info in archive.infolist():
        if _is_sheet(info.filename):
            row_tag, cell_tag, is_sheet = "row", "c", True
        elif info.filename == "xl/sharedStrings.xml":
            row_tag, cell_tag, is_sheet = "sst", "si", False  # one shared string is one "cell"
        else:
            continue
        with archive.open(info) as stream:
            _scan_part(stream, row_tag=row_tag, cell_tag=cell_tag, is_sheet=is_sheet)


def _check_workbook_budget(data: bytes) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return  # not a zip: openpyxl names the problem
    with archive:
        try:
            check_budget(
                archive,
                max_part_bytes=_MAX_SUPPORT_PART_BYTES,
                max_total_bytes=_MAX_SUPPORT_PART_BYTES,
                counted=_loaded_whole,
            )
            check_budget(
                archive,
                max_part_bytes=_MAX_SHEETS_BYTES,
                max_total_bytes=_MAX_SHEETS_BYTES,
                counted=_is_sheet,
            )
            _scan_workbook_shapes(archive)
        except ArchiveTooLarge as exc:
            raise WorkbookTooLarge(str(exc)) from exc


def read_only_workbook(path: Path) -> Any:
    """openpyxl's read-only, values-only workbook, opened from the file's bytes. The caller
    closes it.

    openpyxl refuses a file *name* without an Excel extension (an .xlsx saved as .xls, an
    upload with no extension that its media type routed here); given the bytes, it goes by
    the contents.
    """

    from openpyxl import load_workbook

    data = path.read_bytes()
    _check_workbook_budget(data)
    return load_workbook(io.BytesIO(data), data_only=True, read_only=True)


def _openpyxl_sheets(workbook: Any) -> Iterator[Sheet]:
    for worksheet in workbook.worksheets:
        yield worksheet.title, (_openpyxl_row(row) for row in worksheet.iter_rows())


def _openpyxl_row(row: Iterable[Any]) -> list[SheetCell]:
    cells: list[SheetCell] = []
    for cell in row:
        value = _coerce_cell_value(cell.value)
        cells.append((None if _is_blank(value) else cell.coordinate, value))
    return cells


class ExcelParser:
    """Adapter that normalizes ``.xlsx`` workbooks into ``parser_output`` dicts."""

    parser_name = PARSER_NAME
    parser_version = PARSER_RUNTIME_VERSION

    def parse(self, file_path: str | Path, document_id: str, processing_run_id: str) -> dict:
        path = Path(file_path)

        try:
            import openpyxl  # noqa: F401
        except ImportError:
            return build_failed_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=self.parser_name,
                warnings=[
                    build_warning(
                        "missing_dependency",
                        "openpyxl is not installed; cannot parse Excel workbook.",
                        severity="error",
                    )
                ],
            )

        try:
            workbook = read_only_workbook(path)
        except WorkbookUnsafe:
            return build_failed_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=self.parser_name,
                warnings=[
                    build_warning(
                        "workbook_unsafe",
                        "This workbook contains content that can't be read safely.",
                        severity="error",
                    )
                ],
            )
        except WorkbookTooLarge:
            return build_failed_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=self.parser_name,
                warnings=[
                    build_warning(
                        "workbook_too_large",
                        "The workbook is too large to read once unpacked.",
                        severity="error",
                    )
                ],
            )
        except Exception as exc:  # noqa: BLE001 - normalize any load failure
            return build_failed_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=self.parser_name,
                warnings=[
                    build_warning(
                        "workbook_load_failed",
                        f"Could not open workbook: {type(exc).__name__}.",
                        severity="error",
                    )
                ],
            )

        try:
            return parser_output_from_sheets(
                _openpyxl_sheets(workbook),
                parser_name=self.parser_name,
                document_id=document_id,
                processing_run_id=processing_run_id,
            )
        finally:
            workbook.close()
