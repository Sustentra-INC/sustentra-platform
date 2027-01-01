"""Where a quoted passage sits in a file that has no page to outline it on: a workbook, a CSV, a Word, text or
email file (PDFs and images: ``quote_locator``).

The stored source reference says which cell, row or line the quote was read from, and it wins: the quote is looked
for there first. A reference that names a cell or row is what the link says, so a quote that is not in it is not
highlighted anywhere else (``place`` still opens the named sheet). Otherwise a text search is the fallback, and then
the quote must be on exactly one place; one printed twice is never guessed. A quote that runs over several cells or
lines gets all of them, so a value in the next cell is highlighted with its label.

Numbering is the parsers' own, the same ``GET /documents/{id}/content`` draws, and only what it draws (its limits on
sheets, rows, columns and cells) counts as located. Reads the stored file only.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from functools import cached_property
from pathlib import Path
from typing import Any

from backend.app.services.ai_locator import DocumentLine, document_lines, norm
from backend.app.services.document_content_service import MAX_COLUMNS, document_content
from backend.app.services.methodology_prefill import _ELLIPSIS, _find, _words
from backend.app.services.parser_service import ParserService

MAX_SPAN = 12  # cells or lines one quote may run over
CUT_WORDS = 20
SQUASH_CHARS = 16  # letters and digits enough that they cannot match by chance
_BLOCK = re.compile(r"-b(\d+)$")
_A1 = re.compile(r"([A-Z]{1,3})([1-9]\d*)$")
_ANCHORED_KINDS = ("excel", "xls", "csv", "docx", "doc", "text", "email")  # read from the file itself: no AI, no OCR
_CSV_ROW = re.compile(r"-r(\d+)-b\d+$")
_PERCENT = re.compile(r"(\d+(?:,\d{3})*(?:\.\d+)?)%[.,;:)]?$")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:e-?\d+)?$")
_SPACED_PERCENT = re.compile(r"(?<=\d)\s+%")
_QUOTE_CHARS = str.maketrans({c: "'" for c in "\u2018\u2019\u201a\u201b\u2032"}
                             | {c: '"' for c in "\u201c\u201d\u201e\u201f\u00ab\u00bb"}
                             | {c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"})


def _percent(word: str) -> float | None:
    match = _PERCENT.match(word)
    return float(match.group(1).replace(",", "")) if match else None


def _same_word(held: str, wanted: str) -> bool:
    """The same word, or a quoted percentage and the fraction a workbook stores for it ("5.3%" and 0.053)."""

    rate = _percent(wanted)
    if rate is None or held == wanted:
        return held == wanted
    return bool(_NUMBER.match(held)) and math.isclose(float(held) * 100, rate, rel_tol=1e-9)


def _within_number(held: str, wanted: str) -> bool:
    """Whether a quoted percentage is only the tail of a longer one ("5.3%" in "15.3%")."""

    before = held[:-len(wanted)] if held.endswith(wanted) else ""
    return _percent(wanted) is not None and before[-1:] in tuple("0123456789.,")


def _sheet(line: DocumentLine) -> str | None:
    name = line.source_reference.get("sheet_name")
    return str(name) if name else None


class SourceFile:
    """One parsed file: its numbered cells or lines, a CSV's own cells and what the viewer draws of it."""

    def __init__(self, output: Mapping[str, Any], content: Mapping[str, Any] | None) -> None:
        self.lines = document_lines(output)
        self.delimiter = output.get("delimiter")
        tables = output.get("tables") or []
        # A CSV's rows as the parser split them, in the order of its blocks ("-b<n>" is rows[n - 1]).
        is_csv = bool(self.lines and _CSV_ROW.search(self.lines[0].block_id))
        self.rows: list[list[Any]] = tables[0].get("rows") or [] if is_csv and tables else []
        self.sheets = {name for line in self.lines if (name := _sheet(line))}  # visible ones only
        self._words: dict[int, list[str]] = {}
        self._joined: dict[int, list[str]] = {}
        content = content or {}
        self.drawn_lines = len(content.get("lines") or [])
        # Sheets the viewer reads later, or past the rows it was sent: it opens them at the cell, so any row counts.
        self.later = {sheet.get("name") for sheet in content.get("sheets") or []
                      if sheet.get("loaded") is False or sheet.get("truncated")}
        drawn = [(sheet.get("name"), row) for sheet in content.get("sheets") or [] for row in sheet["rows"]]
        self.drawn_cells = {(name, row["number"]): len(row["cells"]) for name, row in drawn}
        self.drawn_rows = {row["number"] for _, row in drawn}

    def words(self, index: int, joined: bool = False) -> list[str]:
        """The line's words; ``joined``: a "%" printed apart from its number belongs to it."""

        kept = self._joined if joined else self._words
        found = kept.get(index)
        if found is None:
            text = self.lines[index].text
            found = kept[index] = _words(_SPACED_PERCENT.sub("%", text) if joined else text)
        return found

    @cached_property
    def _text(self) -> tuple[str, list[int]]:
        """Every line's words run together, hyphens left out, and where each line starts in that."""

        keys = ["".join(self.words(i)).replace("-", "") for i in range(len(self.lines))]
        offsets, at = [], 0
        for key in keys:
            offsets.append(at)
            at += len(key)
        return "".join(keys), offsets

    def may_start(self, wanted: list[str]) -> Iterator[int]:
        """The lines a quote could start in: every way ``_covered`` matches leaves the quote's letters together in the
        file's, so only where they are is looked at closely."""

        key = "".join(wanted).replace("-", "")
        text, offsets = self._text
        at, last = text.find(key) if key else -1, -1
        while at >= 0:
            index = bisect_right(offsets, at) - 1
            if index != last:
                yield index
                last = index
            at = text.find(key, at + 1)

    def shows(self, anchor: Mapping[str, Any]) -> bool:
        if anchor["kind"] == "line":
            return bool(anchor["line"] <= self.drawn_lines)
        if anchor["kind"] == "row":
            return anchor["row"] in self.drawn_rows
        address = _A1.match(anchor["cell"].upper())
        if address is None:
            return False
        column = 0
        for letter in address.group(1):
            column = column * 26 + ord(letter) - 64
        width = self.drawn_cells.get((anchor["sheet"], int(address.group(2))))
        if width is None and anchor["sheet"] in self.later:
            width = MAX_COLUMNS
        return column <= (width or 0)


_LOCK = threading.Lock()  # one file read at a time: a large workbook's lines and cells are large
_LAST: tuple[tuple[str, str, int], SourceFile] | None = None


def read_source(path: Path, document_id: str, mime_type: str | None) -> SourceFile | None:
    """The file's numbered cells or lines; None for a file shown as pages or one that cannot be read (its quotes are
    then not located). The last file read is kept, for the sources clicked one after another."""

    global _LAST
    try:
        if ParserService.parser_kind(path, mime_type) not in _ANCHORED_KINDS:
            return None
        key = (document_id, str(path), path.stat().st_mtime_ns)
        with _LOCK:
            if _LAST is not None and _LAST[0] == key:
                return _LAST[1]
            _LAST = None  # let the old one go before the next is read
            output = ParserService().parse_document(path, document_id, "source-locations", mime_type=mime_type)
            source = SourceFile(output, document_content(path, mime_type, all_sheets=True))
            _LAST = (key, source)
            return source
    except Exception as exc:  # noqa: BLE001 - the page must open without highlights; log the type only
        logging.getLogger(__name__).warning("methodology: document %s not read for sources (%s)", document_id,
                                            type(exc).__name__)
        return None


def _covered(source: SourceFile, at: int, wanted: list[str], joined: bool = False) -> int:
    """How many cells or lines from ``at`` the quote takes when it starts in that one; 0 when it does not. A word
    split by a hyphen at a line's end, or words the file runs together or spaces apart, still match."""

    lines = source.lines
    hay: list[str] = []
    squashed = "".join(wanted)
    rated = any(_percent(word) is not None for word in wanted)
    for count, index in enumerate(range(at, min(at + MAX_SPAN, len(lines))), start=1):
        if _sheet(lines[index]) != _sheet(lines[at]):
            break
        tokens = source.words(index, joined)
        # A word split by its hyphen; not a line of dashes ("---------- Forwarded message ---------").
        if hay and tokens and hay[-1].endswith("-") and hay[-1][-2:-1].isalnum() and tokens[0][:1].isalpha():
            hay[-1] = hay[-1][:-1] + tokens[0]
            hay.extend(tokens[1:])
        else:
            hay.extend(tokens)
        if any(found < len(source.words(at, joined)) and not (rated and _within_number(hay[found], wanted[0]))
               for found in _find(hay, wanted)):
            return count
        if len(squashed) >= SQUASH_CHARS and 0 <= "".join(hay).find(squashed) < len("".join(source.words(at, joined))):
            return count
    return 0


def _stored_rate(source: SourceFile, stored: int, wanted: list[str], first: bool) -> int | None:
    """The cell that stores a quoted percentage as its fraction: the named one, or for a later piece of a quote the one
    cell of the named cell's row that does. Never another row or sheet."""

    def holds(index: int) -> bool:
        held = source.words(index, True)
        return len(held) == len(wanted) and all(map(_same_word, held, wanted))

    if first:
        return stored if holds(stored) else None
    sheet = _sheet(source.lines[stored])
    row = str(source.lines[stored].source_reference.get("cell_or_range") or "").lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    found = [i for i, line in enumerate(source.lines) if _sheet(line) == sheet
             and str(line.source_reference.get("cell_or_range") or "").lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ") == row
             and holds(i)]
    return found[0] if len(found) == 1 else None


def _named(reference: Mapping[str, Any]) -> tuple[str, str]:
    """The sheet and the cell or row the reference names, as its link shows them."""

    cell = str(reference.get("cell_or_range") or "").split(":")[0].replace("$", "").upper()
    return str(reference.get("sheet_name") or ""), cell


def _stored(lines: Sequence[DocumentLine], reference: Mapping[str, Any]) -> int | None:
    """The line the stored reference names: its sheet and cell, else its parser block."""

    sheet, cell = _named(reference)
    if sheet and cell:
        return next((i for i, line in enumerate(lines) if _sheet(line) == sheet
                     and str(line.source_reference.get("cell_or_range") or "").upper() == cell), None)
    blocks = reference.get("parser_block_ids")
    block = str(blocks[0]) if isinstance(blocks, list) and blocks else ""
    return next((i for i, line in enumerate(lines) if line.block_id == block), None)


def place(source: SourceFile, reference: Mapping[str, Any] | None) -> dict[str, str] | None:
    """The stored sheet and cell, to open the file there when the quote is not located; never a hidden sheet."""

    sheet, cell = _named(reference or {})
    return {"sheet": sheet, "cell": cell} if sheet in source.sheets and _A1.match(cell) else None


def _exact(text: str, quote: str) -> str | None:
    """The quote as ``text`` prints it (its own quotation marks, dashes, case and spacing), or None."""

    flat: list[str] = []
    where: list[int] = []
    for index, char in enumerate(text):
        for made in unicodedata.normalize("NFKC", char).translate(_QUOTE_CHARS).casefold():
            if made.isspace():
                if not flat or flat[-1] == " ":
                    continue
                made = " "
            flat.append(made)
            where.append(index)
    wanted = norm(quote)
    start = "".join(flat).find(wanted) if wanted else -1
    return text[where[start]:where[start + len(wanted) - 1] + 1] if start >= 0 else None


def _anchor(source: SourceFile, line: DocumentLine, part: str) -> dict[str, Any] | None:
    sheet = _sheet(line)
    if sheet:
        return {"kind": "cell", "sheet": sheet, "cell": str(line.source_reference.get("cell_or_range") or "")}
    row = _CSV_ROW.search(line.block_id)
    if row:  # a CSV row: the one cell that holds the quote, else the whole row
        block = _BLOCK.search(line.block_id)
        position = int(block.group(1)) - 1 if block else -1
        cells = source.rows[position] if 0 <= position < len(source.rows) else []
        holding = [i for i, cell in enumerate(cells) if _exact(str(cell), part) is not None
                   or ("%" in part and _exact(_SPACED_PERCENT.sub("%", str(cell)), _SPACED_PERCENT.sub("%", part)) is not None)]
        # The viewer splits on commas, so a column of any other file is not the one it draws.
        column = holding[0] if len(holding) == 1 and source.delimiter is None else None
        return {"kind": "row", "row": int(row.group(1)), "column": column}
    block = _BLOCK.search(line.block_id)
    if block is None:
        return None
    return {"kind": "line", "line": int(block.group(1)), "text": _exact(line.text, part)}


def locate(source: SourceFile, quote: str, reference: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The cells, CSV rows or lines that hold the quote; empty when they cannot be told. A quote joined by "..."
    is located piece by piece (the stored reference is the first piece's)."""

    parts = [p.strip() for p in _ELLIPSIS.split(quote) if p.strip()]
    stored = _stored(source.lines, reference or {})
    sheet, named_cell = _named(reference or {})
    named = bool(named_cell)
    out: list[dict[str, Any]] = []
    for number, part in enumerate(parts):
        quoted = _words(part)
        if not quoted:
            continue
        # As printed first; then with a "%" printed apart from its number joined to it, in the quote and the file.
        forms = [(quoted, False)]
        if "%" in part:
            forms.append((_words(_SPACED_PERCENT.sub("%", part)), True))
        at, count, printed = None, 0, False
        for wanted, joined in forms:
            if number == 0 and stored is not None:
                count = _covered(source, stored, wanted, joined)
                if not count and len(wanted) > CUT_WORDS:  # a long quote is stored cut, mid-word perhaps
                    count = _covered(source, stored, wanted[:-1], joined)
                if count:
                    at = stored
                    break
            if printed:
                continue
            starts: list[tuple[int, int]] = []
            for index in source.may_start(wanted):
                if found := _covered(source, index, wanted, joined):
                    starts.append((index, found))
                if len(starts) > 1:
                    break
            printed = bool(starts)
            # The link names a cell or row: what is highlighted must include it.
            holds_named = len(starts) == 1 and stored is not None and starts[0][0] <= stored < sum(starts[0])
            if len(starts) == 1 and (holds_named or number or not named):
                at, count = starts[0]
                break
        # Printed nowhere: a workbook may store the fraction, looked for only where the reference points.
        if not count and not printed and "%" in part and sheet and named and stored is not None:
            at = _stored_rate(source, stored, forms[-1][0], number == 0)
            count = int(at is not None)
        if at is None or not count:
            if number == 0 and named:
                return []
            continue
        for line in source.lines[at:at + count]:
            anchor = _anchor(source, line, part)
            if anchor is not None and anchor not in out and source.shows(anchor):
                out.append(anchor)
    return out
