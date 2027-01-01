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

import hashlib
import io
import re
import zipfile
from collections import OrderedDict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from backend.app.adapters.parsers.zip_budget import (
    MAX_ARCHIVE_ENTRIES,
    ArchiveTooLarge,
    ArchiveUnsafe,
    MAX_BYTES_PART_BYTES,
    BinaryBudget,
    is_effective,
    read_bounded,
    scan_part,
)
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

# What one .xlsx read keeps (RD-2). The sheet is streamed, so the output is what takes memory, and it grows with the
# cells read: about 1.05 KiB per filled cell (its text block, source reference and table slot). Measured at the cap
# itself (a 60,000 x 12 utility export stopped there): 250,000 cells peak at 267 MiB over the process, 300,000 at
# 319 MiB, 400,000 at 403 MiB; reading all 1.8M cells of a 150,000 x 12 export would take 1.4 GiB, past the API's
# 896m and the reader's 768m. 300,000 keeps every workbook that read whole before RD-2 at its size class whole (a
# 20,000 x 12 export is 240,012 cells; the EPA power-profiler tool 214,914) and one read under about 350 MiB. Past
# any cap the read stops, the output is ``partial`` with ``read_counts`` and ``skipped_counts``, and the pipeline
# marks it "Read in part".
MAX_XLSX_CELLS = 300_000  # filled cells, the whole workbook
MAX_XLSX_TABLE_SLOTS = 3_000_000  # table cells up to each row's last filled cell (10 per filled cell)
# openpyxl pads every row to the sheet's declared width, and the table keeps that padding (as before RD-2): one stray
# cell at XFD1 makes every row 16,384 wide. The padding costs 8 bytes a slot; 20,000,000 is about 160 MiB, which still
# reads a 1,000-row sheet with a stray cell at XFD1 whole, and stops a sheet declared 16,384 x 1,048,576.
MAX_XLSX_PADDED_SLOTS = 20_000_000
MAX_XLSX_TEXT_CHARS = 20_000_000  # characters of cell text, the whole workbook (long notes cells)
# Counting what a stopped read skipped parses the rest of the workbook; past this many cells parsed (empty ones
# included: about 30 s) it stops and the rest is reported as not counted (``skipped_counts: null``).
MAX_COUNTED_CELLS = 10_000_000


def mark_partial_read(output: dict, progress: ReadProgress, skipped: dict[str, int] | None) -> None:
    """Flag an output that a limit stopped: ``partial`` with what was read and what was not (filled cells, rows
    holding one, sheets holding one); ``skipped_counts`` is None when the rest could not be counted. An output read
    whole never carries these keys, so it is exactly what it was before RD-2."""

    output["partial"] = True
    output["read_counts"] = {"sheets": progress.sheets, "rows": progress.rows, "cells": progress.cells}
    output["skipped_counts"] = skipped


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


@dataclass
class ReadProgress:
    """How far ``parser_output_from_sheets`` read: the filled cells, rows holding one and sheets holding one that
    became output, and, when a limit stopped the read, the sheet it stopped in (1-based) with what was read there.
    Filled out as the read goes; the output itself does not depend on it."""

    cells: int = 0
    rows: int = 0
    sheets: int = 0
    stopped_sheet: int | None = None
    stopped_sheet_cells: int = 0
    stopped_sheet_rows: int = 0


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
    max_content_slots: int | None = None,
    max_text_chars: int | None = None,
    progress: ReadProgress | None = None,
) -> dict:
    """Build a workbook's ``parser_output`` from its sheets.

    Every non-empty cell becomes a text block ``<parser>-<sheet>-<coordinate>`` with an
    ``excel_cell`` source reference (sheet name and coordinate), and each sheet with
    content becomes one table of its rows. With a limit on sheets, rows per sheet, filled
    cells, table slots (every cell a table row holds, empty padding included), content slots (a
    row's cells up to its last filled one) or the characters of
    the cells' text, reading stops there and the output is ``partial``, with a ``workbook_truncated``
    warning saying where. Rows are taken one at a time from ``sheets``, so only the output is held,
    never a whole sheet. ``progress``, when given, is filled with what was read and, when a limit that
    ends the read (sheets, cells, table slots, text) stopped it, the sheet it stopped in.
    """

    warnings = list(warnings or [])
    text_blocks: list[dict] = []
    source_references: list[dict] = []
    tables: list[dict] = []
    cell_counter = 0
    slots_used = 0
    content_slots_used = 0
    text_chars = 0
    stopped: list[str] = []
    progress = progress if progress is not None else ReadProgress()

    for sheet_index, (sheet_name, rows) in enumerate(sheets, start=1):
        if max_sheets is not None and sheet_index > max_sheets:
            stopped.append(f"after {max_sheets} sheets")
            progress.stopped_sheet = sheet_index
            break
        table_rows: list[list[Any]] = []
        sheet_has_content = False
        cell_limit_reached = False
        text_limit_reached = False
        slot_limit_reached = False
        content_limit_reached = False
        sheet_cells_before = cell_counter
        sheet_rows = 0

        for row_index, row in enumerate(rows):
            if max_rows_per_sheet is not None and row_index >= max_rows_per_sheet:
                stopped.append(f"after row {max_rows_per_sheet} of sheet '{sheet_name}'")
                break
            if max_table_slots is not None:
                slots_used += len(row)
                if slots_used > max_table_slots:
                    slot_limit_reached = True
                    break
            if max_content_slots is not None:
                content_slots_used += next(
                    (len(row) - i for i, (coordinate, _) in enumerate(reversed(row)) if coordinate is not None), 0)
                if content_slots_used > max_content_slots:
                    content_limit_reached = True
                    break
            table_row: list[Any] = []
            row_cells_before = cell_counter
            for coordinate, value in row:
                if coordinate is None or _is_blank(value):
                    table_row.append(value)
                    continue
                if max_cells is not None and cell_counter >= max_cells:
                    cell_limit_reached = True
                    break
                cell_text = str(value)
                if max_text_chars is not None:
                    text_chars += len(cell_text)
                    if text_chars > max_text_chars:
                        text_limit_reached = True
                        break
                table_row.append(value)

                sheet_has_content = True
                cell_counter += 1
                block_id = f"{parser_name}-{sheet_name}-{coordinate}"
                source_reference_id = f"SRC-{parser_name}-c{cell_counter}"
                cell_snippet = snippet(cell_text)
                source_references.append(
                    build_source_reference(
                        source_reference_id,
                        document_id,
                        sheet_name=sheet_name,
                        cell_or_range=coordinate,
                        # the same text kept once when the snippet is the whole cell (most cells)
                        text_snippet=cell_text if cell_snippet == cell_text else cell_snippet,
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
            if cell_counter > row_cells_before:
                sheet_rows += 1
            if cell_limit_reached or text_limit_reached:
                break

        progress.cells = cell_counter
        progress.rows += sheet_rows
        progress.sheets += 1 if sheet_has_content else 0
        if cell_limit_reached or text_limit_reached or slot_limit_reached or content_limit_reached:
            progress.stopped_sheet = sheet_index
        if progress.stopped_sheet == sheet_index:
            progress.stopped_sheet_cells = cell_counter - sheet_cells_before
            progress.stopped_sheet_rows = sheet_rows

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
        if text_limit_reached:
            stopped.append(f"after {max_text_chars} characters of cell text, in sheet '{sheet_name}'")
            break
        if slot_limit_reached:
            stopped.append(f"after {max_table_slots} table cells (empty padding included), in sheet '{sheet_name}'")
            break
        if content_limit_reached:
            stopped.append(f"after {max_content_slots} table cells, in sheet '{sheet_name}'")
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


# What openpyxl 3.1 opens, in the read-only, values-only mode used here (``openpyxl/reader/excel.py``
# ``ExcelReader.read`` with ``read_only=True, data_only=True, keep_links=False``), and how. Parts are found by
# fixed name, by content type in ``[Content_Types].xml`` and through the relationships openpyxl follows, never by
# what an entry is called or declared as:
#   XML, parsed whole (``fromstring``):
#     [Content_Types].xml; the workbook part (the first workbook content-type Override, ``_find_workbook_part``)
#     and its .rels; docProps/core.xml and docProps/custom.xml (fixed names); xl/styles.xml (fixed name); each
#     worksheet's .rels; each chartsheet, its .rels, the drawings it links to, their .rels, and the charts (and
#     chart .rels) those drawings link to.
#   XML, streamed (``iterparse``): the sharedStrings part (found by content type) and each worksheet.
#   Bytes, not XML: xl/theme/theme1.xml (kept as bytes), and the images a chartsheet's drawing shows (kept as
#     bytes and opened with Pillow, which reads only the header).
# External links are not opened: with ``keep_links=False`` ``WorkbookParser.parse`` empties the workbook's
# external references before its only call to ``read_external_link`` (their cached values are never used here).
# Read-only mode skips everything else: worksheet comments, legacy VML, drawings, charts, images, tables and
# pivot tables are never opened (``read_worksheets`` continues before them), nor are pivot caches,
# docProps/app.xml, calcChain, customXml, embeddings, vbaProject.bin or printer settings.
#
# ``_openpyxl_parts`` replays exactly those steps with openpyxl's own resolution code (``Manifest``,
# ``_find_workbook_part``, ``get_dependents``, ``get_rel``), scanning each XML part strictly before it is parsed
# to find the next. Every part openpyxl opens as XML must then be well-formed and pass the scan, whatever its name,
# extension or content type; every other entry is budgeted by size alone. openpyxl is then handed an archive
# that refuses to open any entry outside that set, so if the replay ever missed a part, the read fails closed.
#
# openpyxl parses and keeps a part once per *reference* to it (a chart frame, an image ref, a sheet entry), so the
# budgets are charged per read, not per entry: a part read N times costs N times its size, and the references
# that drive the reads are capped too.
_MAX_SHEET_PART_BYTES = 256 * 1024 * 1024  # one worksheet
_MAX_SHARED_STRINGS_BYTES = 50 * 1024 * 1024
_MAX_XML_PART_BYTES = 4 * 1024 * 1024  # a part parsed whole: styles, workbook, rels, chartsheets, charts ...
# Per read, over the whole parse (together at most 384 MiB of inflated bytes):
_MAX_SHEET_READ_BYTES = 256 * 1024 * 1024  # worksheets streamed (one at a time)
_MAX_XML_READ_BYTES = 64 * 1024 * 1024  # parts parsed whole and kept, plus the shared strings
_MAX_BYTES_READ_BYTES = 64 * 1024 * 1024  # theme and chartsheet images, kept as bytes
_MAX_PART_READS = 10_000
# References openpyxl follows, one read (and one kept object) each:
_MAX_EXTERNAL_REFERENCES = 64
_MAX_DRAWING_CHARTS = 256
_MAX_DRAWING_IMAGES = 256

_XML, _SHEET, _STRINGS, _BYTES = "xml", "sheet", "strings", "bytes"


class WorkbookTooLarge(ValueError):
    """The workbook would inflate past the budget; it is refused before openpyxl opens it."""


class WorkbookUnsafe(WorkbookTooLarge):
    """The workbook has content that cannot be read safely (not only a size)."""


class _PartNotChecked(RuntimeError):
    """openpyxl asked for an entry the pre-check did not cover. Not a ValueError, so openpyxl does not wrap it."""


def _too_many_references() -> ArchiveTooLarge:
    return ArchiveTooLarge("The workbook has too many references to read.")


class _Reads:
    """Every read openpyxl will make, as the replay finds it: which entries, in which roles, and the inflated bytes
    of each read, charged as it is found (so a reference repeated a thousand times is refused at its budget, not
    replayed a thousand times)."""

    _LIMITS = {_XML: _MAX_XML_READ_BYTES, _STRINGS: _MAX_XML_READ_BYTES, _SHEET: _MAX_SHEET_READ_BYTES,
               _BYTES: _MAX_BYTES_READ_BYTES}
    _POOL = {_XML: _XML, _STRINGS: _XML, _SHEET: _SHEET, _BYTES: _BYTES}

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self._archive = archive
        self.roles: dict[str, set[str]] = {}
        self._spent = {_XML: 0, _SHEET: 0, _BYTES: 0}
        self._count = 0

    def charge(self, name: str, role: str) -> zipfile.ZipInfo:
        info = self._archive.getinfo(name)  # KeyError for a missing part, as openpyxl's read or open raises
        self._count += 1
        if self._count > _MAX_PART_READS:
            raise _too_many_references()
        pool = self._POOL[role]
        self._spent[pool] += info.file_size
        if self._spent[pool] > self._LIMITS[role]:
            raise ArchiveTooLarge("The file is too large to read once unpacked.")
        self.roles.setdefault(name, set()).add(role)
        return info


class _ScanningArchive:
    """The few ``ZipFile`` methods openpyxl's resolution helpers use. Every read through it is charged as a part
    read whole, and the part is size-checked and scanned strictly as XML the first time."""

    def __init__(self, archive: zipfile.ZipFile, reads: _Reads) -> None:
        self._archive = archive
        self._reads = reads
        self._scanned: set[str] = set()

    def namelist(self) -> list[str]:
        return self._archive.namelist()

    def read(self, name: str) -> bytes:
        info = self._reads.charge(name, _XML)
        if name not in self._scanned:
            if info.file_size > _MAX_XML_PART_BYTES:
                raise ArchiveTooLarge("A part of the file is too large to read.")
            with self._archive.open(info) as stream:
                scan_part(stream, strict=True)
            self._scanned.add(name)
        return read_bounded(self._archive, info, _MAX_XML_PART_BYTES)


def _openpyxl_parts(archive: zipfile.ZipFile) -> dict[str, set[str]]:
    """Every entry openpyxl will open for ``read_only_workbook`` and how (XML parsed whole, a streamed worksheet,
    the streamed shared strings, or bytes). XML parts are scanned on the way, every read is charged against the
    per-read budgets, and the references that drive repeated reads are capped.

    A step that fails here fails the same way in openpyxl (the same code runs on the same bytes), and openpyxl then
    opens nothing more, so stopping early never lets a part through unchecked."""

    from openpyxl.chart.chartspace import ChartSpace
    from openpyxl.drawing.image import PILImage
    from openpyxl.drawing.spreadsheet_drawing import SpreadsheetDrawing
    from openpyxl.packaging.manifest import Manifest
    from openpyxl.packaging.relationship import get_dependents, get_rel, get_rels_path
    from openpyxl.packaging.workbook import WorkbookPackage
    from openpyxl.reader.excel import _find_workbook_part
    from openpyxl.xml.constants import (
        ARC_CONTENT_TYPES,
        ARC_CORE,
        ARC_CUSTOM,
        ARC_STYLE,
        ARC_THEME,
        IMAGE_NS,
        SHARED_STRINGS,
    )
    from openpyxl.xml.functions import fromstring

    reads = _Reads(archive)
    xml = _ScanningArchive(archive, reads)
    names = set(archive.namelist())

    # ExcelReader.read_manifest, read_strings
    manifest = Manifest.from_tree(fromstring(xml.read(ARC_CONTENT_TYPES)))
    strings = manifest.find(SHARED_STRINGS)
    if strings is not None:
        reads.charge(strings.PartName[1:], _STRINGS)

    # read_workbook -> WorkbookParser.parse. keep_links=False: the external references are dropped unread.
    workbook_name = _find_workbook_part(manifest).PartName[1:]
    package = WorkbookPackage.from_tree(fromstring(xml.read(workbook_name)))
    if len(package.externalReferences) > _MAX_EXTERNAL_REFERENCES:
        raise _too_many_references()
    workbook_rels: dict[str, Any] | None = None

    def rels() -> dict[str, Any]:
        nonlocal workbook_rels
        if workbook_rels is None:
            workbook_rels = get_dependents(xml, get_rels_path(workbook_name)).to_dict()
        return workbook_rels

    # read_properties, read_custom, read_theme, apply_stylesheet
    for fixed in (ARC_CORE, ARC_CUSTOM, ARC_STYLE):
        if fixed in names:
            xml.read(fixed)
    if ARC_THEME in names:
        reads.charge(ARC_THEME, _BYTES)

    # read_worksheets (read-only: a worksheet is streamed later; nothing it links to is opened). Excel never lists
    # one sheet part twice, and openpyxl would read it once per listing.
    sheet_targets: set[str] = set()
    drawing_targets: set[str] = set()
    for sheet in package.sheets:
        if not sheet.id:
            continue
        rel = rels()[sheet.id]
        if rel.target not in names:
            continue
        if rel.target in sheet_targets:
            raise _too_many_references()
        sheet_targets.add(rel.target)
        if "chartsheet" not in rel.Type:
            if get_rels_path(rel.target) in names:
                get_dependents(xml, get_rels_path(rel.target))
            reads.charge(rel.target, _SHEET)
            continue
        # read_chartsheet, then reader.drawings.find_images for each drawing
        sheet_rels: Any = []
        if get_rels_path(rel.target) in names:
            sheet_rels = get_dependents(xml, get_rels_path(rel.target))
        xml.read(rel.target)
        for drawing_rel in sheet_rels.find(SpreadsheetDrawing._rel_type):
            if drawing_rel.target in drawing_targets:  # one drawing linked twice is read (and kept) twice
                raise _too_many_references()
            drawing_targets.add(drawing_rel.target)
            try:
                drawing = SpreadsheetDrawing.from_tree(fromstring(xml.read(drawing_rel.target)))
            except TypeError:
                continue  # openpyxl warns and skips the drawing
            # Read each property once, as find_images does: _chart_rels detaches the frames it returns, so a second
            # read would find no charts.
            chart_rels, blip_rels = drawing._chart_rels, drawing._blip_rels
            if len(chart_rels) > _MAX_DRAWING_CHARTS or len(blip_rels) > _MAX_DRAWING_IMAGES:
                raise _too_many_references()
            deps: Any = []
            if get_rels_path(drawing_rel.target) in names:
                deps = get_dependents(xml, get_rels_path(drawing_rel.target))
            for chart_rel in chart_rels:
                try:
                    get_rel(xml, deps, chart_rel.id, ChartSpace)  # the chart, then its .rels when present
                except TypeError:
                    continue  # openpyxl warns and skips the chart
            if PILImage:
                for blip in blip_rels:
                    dep = deps.get(blip.embed)
                    if dep.Type == IMAGE_NS:
                        info = reads.charge(dep.target, _BYTES)
                        if info.file_size > MAX_BYTES_PART_BYTES:
                            raise ArchiveTooLarge("A part of the file is too large to read.")
    return reads.roles


def _check_workbook(archive: zipfile.ZipFile) -> frozenset[str]:
    """Refuse an .xlsx that would blow memory when openpyxl opens it, before anything is inflated whole.
    Returns the entries openpyxl may open. (The replay has already charged every read; here each entry openpyxl
    opens is scanned once in its streamed roles, and every other entry is size-budgeted.)"""

    if len(archive.infolist()) > MAX_ARCHIVE_ENTRIES:
        raise ArchiveTooLarge("The file holds too many parts to read.")
    roles = _openpyxl_parts(archive)
    binary = BinaryBudget()
    for info in archive.infolist():
        role = roles.get(info.filename, set()) if is_effective(archive, info) else set()
        if not role:
            binary.charge(info)  # never opened by openpyxl: size only, whatever it holds
            continue
        if _STRINGS in role:
            if info.file_size > _MAX_SHARED_STRINGS_BYTES:
                raise ArchiveTooLarge("A part of the file is too large to read.")
            with archive.open(info) as stream:
                scan_part(stream, row_tag="sst", cell_tag="si", strict=True)
        if _SHEET in role:
            if info.file_size > _MAX_SHEET_PART_BYTES:
                raise ArchiveTooLarge("The file is too large to read once unpacked.")
            with archive.open(info) as stream:
                scan_part(stream, row_tag="row", cell_tag="c", is_sheet=True, strict=True)
        if _BYTES in role and info.file_size > MAX_BYTES_PART_BYTES:
            raise ArchiveTooLarge("A part of the file is too large to read.")
    return frozenset(roles)


class _OnlyCheckedParts(zipfile.ZipFile):
    """The archive openpyxl reads from: it opens only the entries ``_check_workbook`` covered."""

    def __init__(self, file: Any, allowed: frozenset[str]) -> None:
        super().__init__(file)
        self._allowed = allowed

    def open(self, name: Any, mode: Any = "r", pwd: Any = None, *, force_zip64: bool = False) -> Any:
        filename = name.filename if isinstance(name, zipfile.ZipInfo) else name
        if filename not in self._allowed:
            self.getinfo(filename)  # a missing entry raises KeyError, as openpyxl expects (it probes for .rels)
            raise _PartNotChecked(filename)
        return super().open(name, mode, pwd, force_zip64=force_zip64)


def _check_workbook_budget(data: bytes) -> frozenset[str]:
    """``_check_workbook`` on an .xlsx's bytes, with the outcome as ``WorkbookTooLarge`` / ``WorkbookUnsafe``.
    Returns the entries openpyxl may open (empty for a file that is not a zip: openpyxl names that problem)."""

    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return frozenset()
    with archive:
        try:
            return _check_workbook(archive)
        except ArchiveUnsafe as exc:
            raise WorkbookUnsafe(str(exc)) from exc
        except ArchiveTooLarge as exc:
            raise WorkbookTooLarge(str(exc)) from exc


# The parts openpyxl may open, by the SHA-256 of a file that passed the check: the check takes seconds on a large
# workbook, and the viewer opens the same file again for each sheet. A refused file is never kept.
_CHECKED: OrderedDict[bytes, frozenset[str]] = OrderedDict()
_CHECKED_KEPT = 32


def _allowed_parts(data: bytes) -> frozenset[str]:
    key = hashlib.sha256(data).digest()
    allowed = _CHECKED.get(key)
    if allowed is None:
        allowed = _CHECKED[key] = _check_workbook_budget(data)
        while len(_CHECKED) > _CHECKED_KEPT:
            _CHECKED.popitem(last=False)
    return allowed


def read_only_workbook(path: Path) -> Any:
    """openpyxl's read-only, values-only workbook, opened from the file's bytes once they pass
    ``_check_workbook``. The caller closes it.

    openpyxl refuses a file *name* without an Excel extension (an .xlsx saved as .xls, an
    upload with no extension that its media type routed here); given the bytes, it goes by
    the contents.
    """

    from openpyxl.reader.excel import ExcelReader

    data = path.read_bytes()
    allowed = _allowed_parts(data)
    # load_workbook(BytesIO(data), read_only=True, data_only=True, keep_links=False), reading through an archive
    # that opens only the entries checked above. External links' cached values are never used, and keeping them
    # would make openpyxl parse and hold the link once per reference.
    reader = ExcelReader(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    reader.archive.close()
    reader.archive = _OnlyCheckedParts(io.BytesIO(data), allowed)
    try:
        reader.read()
    except _PartNotChecked as exc:
        reader.archive.close()
        raise WorkbookUnsafe("This workbook contains content that can't be read safely.") from exc
    return reader.wb


def _openpyxl_sheets(workbook: Any) -> Iterator[Sheet]:
    for worksheet in workbook.worksheets:
        yield worksheet.title, _openpyxl_rows(worksheet)


def _openpyxl_rows(worksheet: Any) -> Iterator[list[SheetCell]]:
    """A worksheet's rows from the top, streamed one at a time (openpyxl's read-only ``iter_rows``), each cell with
    the coordinate openpyxl gives it: its own ``r`` ("A5") when the file has one, so a row written without a row
    number still cites the cell where the file puts it. Empty padding cells are openpyxl's one shared empty cell."""

    for row in worksheet.iter_rows():
        cells: list[SheetCell] = []
        for cell in row:
            value = _coerce_cell_value(cell.value)
            cells.append((None if _is_blank(value) else cell.coordinate, value))
        yield cells


_ROW_TAG = re.compile(rb"<row\b[^>]*>")
_ROW_NUMBER = re.compile(rb"\br=\"(\d+)\"")
_ROW_HIDDEN = re.compile(rb"\bhidden=\"(?:1|true)\"")


def _hidden_row_ranges(worksheet: Any) -> list[list[int]]:
    """The row numbers a worksheet hides (a hidden row, or one an autofilter hides), as sorted [first, last] runs.
    Read from the sheet's row tags only, in chunks, so no row is parsed or held. A row written without its number
    cannot be placed and is left out (read as visible, as every row was before). Any failure gives none."""

    rows: list[int] = []
    try:
        with worksheet._get_source() as source:
            tail = b""
            while True:
                chunk = source.read(1 << 16)
                if not chunk:
                    break
                buffer = tail + chunk
                end = 0
                for tag in _ROW_TAG.finditer(buffer):
                    end = tag.end()
                    text = tag.group()
                    numbered = _ROW_NUMBER.search(text)
                    if numbered and _ROW_HIDDEN.search(text):
                        rows.append(int(numbered.group(1)))
                    if len(rows) > 1_100_000:
                        return []
                start = buffer.rfind(b"<row", end)
                tail = buffer[start:] if start != -1 else buffer[max(end, len(buffer) - 3):]
    except Exception:  # noqa: BLE001 - nothing known to be hidden is what every read did before
        return []
    runs: list[list[int]] = []
    for number in sorted(set(rows)):
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return runs


def _clip_runs(runs: list[list[int]], last_row: int) -> list[list[int]]:
    """The hidden runs cut to the rows a read that stopped early actually read (rows 1..last_row)."""

    return [[first, min(last, last_row)] for first, last in runs if first <= last_row]


class _NoRowDimensions(dict[str, Any]):
    """openpyxl's worksheet parser keeps every row's height and style here; counting needs none of them."""

    def __setitem__(self, key: Any, value: Any) -> None:
        return None


class _CountTooLong(RuntimeError):
    """Counting the rest of a workbook went past ``MAX_COUNTED_CELLS``."""


def _filled_in_sheet(workbook: Any, worksheet: Any, parsed: list[int]) -> tuple[int, int]:
    """(filled cells, rows holding one) in a worksheet, every cell the sheet holds, by openpyxl's own parser.
    Only counts are kept: no row is padded and nothing is held, whatever the sheet's size or declared width.
    ``parsed`` is the cells parsed so far across the count (one item); past ``MAX_COUNTED_CELLS`` it stops."""

    from openpyxl.worksheet._reader import WorkSheetParser

    cells = rows = 0
    with worksheet._get_source() as source:
        parser = WorkSheetParser(source, worksheet._shared_strings, data_only=workbook.data_only,
                                 epoch=workbook.epoch, date_formats=workbook._date_formats,
                                 timedelta_formats=workbook._timedelta_formats)
        parser.row_dimensions = _NoRowDimensions()
        # A whole read stops at the declared last row and drops cells past the declared last column (openpyxl's
        # read-only rows); the count does the same, so it never counts a cell a whole read would not have.
        max_row, max_column = worksheet.max_row, worksheet.max_column
        for number, row in parser.parse():
            if max_row is not None and number > max_row:
                break
            parsed[0] += len(row)
            if parsed[0] > MAX_COUNTED_CELLS:
                raise _CountTooLong
            filled = sum(1 for cell in row if not _is_blank(cell["value"])
                         and (max_column is None or cell["column"] <= max_column))
            if filled:
                cells += filled
                rows += 1
    return cells, rows


def _skipped_counts(workbook: Any, progress: ReadProgress) -> dict[str, int] | None:
    """What a read that a limit stopped did not read: the filled cells, rows holding one and sheets holding one,
    from where it stopped to the end of the workbook. None when the rest could not be counted (a damaged part, or
    more than ``MAX_COUNTED_CELLS`` to parse)."""

    try:
        worksheets = workbook.worksheets
        cells = rows = sheets = 0
        parsed = [0]
        for index, worksheet in enumerate(worksheets, start=1):
            if progress.stopped_sheet is None or index < progress.stopped_sheet:
                continue
            sheet_cells, sheet_rows = _filled_in_sheet(workbook, worksheet, parsed)
            if index == progress.stopped_sheet:
                sheet_cells -= progress.stopped_sheet_cells
                sheet_rows -= progress.stopped_sheet_rows
                read_any = progress.stopped_sheet_cells > 0
            else:
                read_any = False
            cells += max(sheet_cells, 0)
            rows += max(sheet_rows, 0)
            sheets += 1 if sheet_cells > 0 and not read_any else 0
        return {"sheets": sheets, "rows": rows, "cells": cells}
    except Exception:  # noqa: BLE001 - the read itself is done; an uncountable rest is reported as unknown
        return None


class ExcelParser:
    """Adapter that normalizes ``.xlsx`` workbooks into ``parser_output`` dicts."""

    parser_name = PARSER_NAME
    parser_version = PARSER_RUNTIME_VERSION

    def parse(self, file_path: str | Path, document_id: str, processing_run_id: str) -> dict:
        path = Path(file_path)

        try:
            import openpyxl  # noqa: F401
        except ImportError:
            return self._failed(document_id, processing_run_id, "missing_dependency",
                                "openpyxl is not installed; cannot parse Excel workbook.")

        try:
            workbook = read_only_workbook(path)
        except WorkbookUnsafe:
            return self._failed(document_id, processing_run_id, "workbook_unsafe",
                                "This workbook contains content that can't be read safely.")
        except WorkbookTooLarge:
            return self._failed(document_id, processing_run_id, "workbook_too_large",
                                "The workbook is too large to read once unpacked.")
        except Exception as exc:  # noqa: BLE001 - normalize any load failure
            return self._failed(document_id, processing_run_id, "workbook_load_failed",
                                f"Could not open workbook: {type(exc).__name__}.")

        progress = ReadProgress()
        try:
            output = parser_output_from_sheets(
                _openpyxl_sheets(workbook),
                parser_name=self.parser_name,
                document_id=document_id,
                processing_run_id=processing_run_id,
                max_cells=MAX_XLSX_CELLS,
                max_table_slots=MAX_XLSX_PADDED_SLOTS,
                max_content_slots=MAX_XLSX_TABLE_SLOTS,
                max_text_chars=MAX_XLSX_TEXT_CHARS,
                progress=progress,
            )
            if progress.stopped_sheet is not None:
                mark_partial_read(output, progress, _skipped_counts(workbook, progress))
            hidden = [str(ws.title) for ws in workbook.worksheets if getattr(ws, "sheet_state", "visible") != "visible"]
            if hidden:  # a hidden sheet is not what the client saw: the extractors leave it out
                output["hidden_sheets"] = hidden
            read_rows = {str(t.get("sheet_name")): len(t.get("rows") or []) for t in output.get("tables") or []}
            hidden_rows = {
                title: clipped for ws in workbook.worksheets
                if (title := str(ws.title)) in read_rows  # a sheet a limit stopped before is not reported
                and (clipped := _clip_runs(_hidden_row_ranges(ws), read_rows[title]))
            }
            if hidden_rows:  # a hidden row is not what the client saw: no unit or note is taken from one
                output["hidden_rows"] = hidden_rows
            return output
        finally:
            workbook.close()

    def _failed(self, document_id: str, processing_run_id: str, code: str, message: str) -> dict:
        return build_failed_parser_output(
            document_id=document_id,
            processing_run_id=processing_run_id,
            parser_name=self.parser_name,
            warnings=[build_warning(code, message, severity="error")],
        )
