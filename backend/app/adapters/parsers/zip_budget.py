"""Size budgets and an XML pre-scan for zip-based Office files (.docx, .xlsx), checked before the reader opens them.

The rule: an entry is classified by what the reader will actually open as XML, never by its name, extension or
declared content type. Every entry in that set is streamed through ``scan_part`` (it must be well-formed XML and
within the caps); every other entry is only size-budgeted (``BinaryBudget``), because nothing ever opens it. The
.xlsx set is computed in ``excel_parser`` from openpyxl's own resolution code; the .docx set is the parts the
docx parser reads.

A zip bomb is small on disk and huge once inflated: one deflated part can shrink a
thousand-fold, and a parser that loads every part whole can be sent past the container's
memory by an upload of a few hundred KiB. The sizes checked here are the central
directory's declared ``file_size``. ``zipfile`` stops reading a part at its declared size,
so a header that understates a part cannot be used to slip past the check; it only
truncates the part and fails its CRC.

The scan streams each part in 16 KiB chunks and keeps nothing, so no part is inflated into memory whole.
"""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from typing import Any

MAX_ARCHIVE_ENTRIES = 5_000


class ArchiveTooLarge(ValueError):
    """The archive would inflate past the budget, so it is refused unread."""


class ArchiveUnsafe(ArchiveTooLarge):
    """The archive has content that cannot be read safely (not only a size), such as a DOCTYPE."""


class ArchiveMalformed(ArchiveUnsafe):
    """A part the reader opens as XML is not well-formed XML (whatever its name or declared content type)."""


def check_budget(
    archive: zipfile.ZipFile,
    *,
    max_part_bytes: int,
    max_total_bytes: int,
    counted: Callable[[str], bool],
    max_parts: int | None = None,
) -> None:
    """Refuse the archive when too many entries exist, a counted part is over ``max_part_bytes``,
    the counted parts together are over ``max_total_bytes`` or (with ``max_parts``) more than
    that many parts are counted. ``counted`` says which parts the reader will inflate."""

    infos = archive.infolist()
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        raise ArchiveTooLarge("The file holds too many parts to read.")
    total = 0
    parts = 0
    for info in infos:
        if not counted(info.filename):
            continue
        parts += 1
        if info.file_size > max_part_bytes:
            raise ArchiveTooLarge("A part of the file is too large to read.")
        total += info.file_size
        if total > max_total_bytes:
            raise ArchiveTooLarge("The file is too large to read once unpacked.")
    if max_parts is not None and parts > max_parts:
        raise ArchiveTooLarge("The file holds too many parts to read.")


def read_bounded(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    """One part's bytes, never more than ``limit`` of them (a second line of defence)."""

    with archive.open(info) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ArchiveTooLarge("A part of the file is too large to read.")
    return data


# Excel's own limits: a worksheet has at most 16,384 columns and 1,048,576 rows, and a cell holds at
# most 32,767 characters. openpyxl builds every <row> (all its cells) before it yields the row, so a
# sheet that is one enormous row is a memory bomb however small the file is on disk.
MAX_ROW_CELLS = 16_384
MAX_SHEET_ROWS = 1_048_576
MAX_CELL_CHARS = 32_767
# openpyxl holds a whole row's values at once. Excel would allow 16,384 cells of 32,767 characters (512M) in one
# row; no real sheet comes near this, and a row this long is already about 100 MiB once openpyxl holds it.
MAX_ROW_CHARS = 8 * 1024 * 1024
MAX_SHARED_STRINGS = 2_000_000
MAX_SHARED_STRING_CHARS = 100 * 1024 * 1024


_STRUCTURAL = frozenset({"worksheet", "sheetData", "row", "c", "v", "f", "is", "t", "r", "rPr", "rPh", "si", "sst"})
MAX_OTHER_ELEMENTS = 500_000  # elements openpyxl keeps whole (sheetPr, cols, mergeCells ...): ~80 B each
MAX_CELL_ELEMENTS = 100_000  # inside one cell: rich-text runs of a 32,767-character string
MAX_TEXT_OUTSIDE_CELLS = 1024 * 1024  # non-blank text outside cells, per part
MAX_TEXT_RUN = 1024 * 1024  # one unbroken text node (blank or not)
MAX_PENDING_BYTES = 256 * 1024  # bytes expat holds for one unfinished token (a tag, an attribute, a comment)
_SCAN_FEED = 16 * 1024


def scan_part(stream: Any, *, row_tag: str = "", cell_tag: str = "", is_sheet: bool = False,
              max_elements: int = MAX_OTHER_ELEMENTS, strict: bool = False) -> int:
    """Stream one XML part through expat and refuse what the reader would hold in memory without limit: a row
    over MAX_ROW_CELLS cells or MAX_ROW_CHARS characters, more than MAX_SHEET_ROWS rows, a cell (or shared
    string) over MAX_CELL_CHARS characters, too many elements it keeps whole, long text outside cells, a DOCTYPE,
    or a single token (tag, attribute) over MAX_PENDING_BYTES, which expat would buffer entire. Nothing is kept,
    so memory stays flat. With ``strict``, a part that is not well-formed XML is refused (``ArchiveUnsafe``);
    without it, it is left to the reader to report."""

    from xml.parsers import expat

    generic = not row_tag  # no known row/cell structure: every element counts
    state = {"cells": 0, "rows": 0, "chars": 0, "in_cell": False, "other": 0, "in_cell_elements": 0,
             "outside_text": 0, "run": 0, "all_chars": 0, "row_chars": 0}

    def start(name: str, _attrs: Any) -> None:
        state["run"] = 0
        local = name.rsplit(" ", 1)[-1]
        if local == row_tag:
            state["rows"] += 1
            state["cells"] = 0
            state["row_chars"] = 0
            if state["rows"] > MAX_SHEET_ROWS:
                raise ArchiveTooLarge("The workbook has too many rows to read.")
        elif local == cell_tag:
            state["cells"] += 1
            state["chars"] = 0
            state["in_cell"] = True
            state["in_cell_elements"] = 0
            if is_sheet and state["cells"] > MAX_ROW_CELLS:
                raise ArchiveTooLarge("A row of the workbook has too many cells to read.")
            if not is_sheet and state["cells"] > MAX_SHARED_STRINGS:
                raise ArchiveTooLarge("The workbook has too many shared strings to read.")
        elif state["in_cell"]:
            state["in_cell_elements"] += 1
            if state["in_cell_elements"] > MAX_CELL_ELEMENTS:
                raise ArchiveTooLarge("A cell of the workbook is too large to read.")
        elif generic or local not in _STRUCTURAL:
            state["other"] += 1
            if state["other"] > max_elements:
                raise ArchiveTooLarge("The workbook has too many elements to read.")

    def end(name: str) -> None:
        state["run"] = 0
        if name.rsplit(" ", 1)[-1] == cell_tag:
            state["in_cell"] = False

    def text(data: str) -> None:
        state["run"] += len(data)
        if state["run"] > MAX_TEXT_RUN:
            raise ArchiveTooLarge("The workbook has too much text to read.")
        if state["in_cell"]:
            state["all_chars"] += len(data)
            state["row_chars"] += len(data)
            if is_sheet and state["row_chars"] > MAX_ROW_CHARS:
                raise ArchiveTooLarge("A row of the workbook is too large to read.")
            if not is_sheet and state["all_chars"] > MAX_SHARED_STRING_CHARS:
                raise ArchiveTooLarge("The workbook has too much shared-string text to read.")
            state["chars"] += len(data)
            if state["chars"] > MAX_CELL_CHARS:
                raise ArchiveTooLarge("A cell of the workbook is too large to read.")
        elif data.strip():
            state["outside_text"] += len(data)
            if state["outside_text"] > MAX_TEXT_OUTSIDE_CELLS:
                raise ArchiveTooLarge("The workbook has too much text to read.")

    def doctype(*_args: Any) -> None:
        raise ArchiveUnsafe("This workbook contains content that can't be read safely.")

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
                raise ArchiveTooLarge("The workbook has content too large to read.")
        parser.Parse(b"", True)
    except expat.ExpatError as exc:
        if strict:  # an entry that is not well-formed XML is not read at all
            raise ArchiveMalformed("This file contains content that can't be read safely.") from exc
    return state["other"]  # the elements counted (every element when there is no row/cell structure)


# --- entries the reader never opens ---------------------------------------------------------------------------

# An entry that no reader opens (media, embedded workbooks and documents, ``[trash]/*.dat``, ``vbaProject.bin``,
# printer settings, thumbnails, fonts, pivot-cache records) cannot blow memory, whatever it holds, so it is never
# required to be XML. It is still size-budgeted, so one upload cannot claim to hold gigabytes. Entries that a
# reader loads whole as bytes but not as XML (a workbook's theme, an image a chartsheet's drawing shows) get the
# tighter part cap.
MAX_UNREAD_PART_BYTES = 256 * 1024 * 1024
MAX_BYTES_PART_BYTES = 25 * 1024 * 1024
MAX_BINARY_TOTAL_BYTES = 384 * 1024 * 1024


class BinaryBudget:
    """The running total of entries budgeted by size alone."""

    def __init__(self) -> None:
        self.total = 0

    def charge(self, info: zipfile.ZipInfo, *, read_as_bytes: bool = False) -> None:
        limit = MAX_BYTES_PART_BYTES if read_as_bytes else MAX_UNREAD_PART_BYTES
        if info.file_size > limit:
            raise ArchiveTooLarge("A part of the file is too large to read.")
        self.total += info.file_size
        if self.total > MAX_BINARY_TOTAL_BYTES:
            raise ArchiveTooLarge("The file is too large to read once unpacked.")


def is_effective(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bool:
    """Whether ``info`` is the entry a read by name returns. A zip may repeat a name; ``ZipFile`` (and so every
    reader) opens the last one, and the others are never read."""

    return archive.getinfo(info.filename) is info
