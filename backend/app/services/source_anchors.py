"""Where a quoted passage sits in a file that has no page to outline it on: a workbook, a CSV, a Word, text or
email file (PDFs and images: ``quote_locator``).

The stored source reference says which cell, row or line the quote was read from, and it wins: the quote is looked
for there first. A text search is only the fallback, for a reference the file no longer answers to, and then the
quote must be on exactly one place; one printed twice is never guessed. A quote that runs over several cells or
lines gets all of them, so a value in the next cell is highlighted with its label.

Numbering is the parsers' own, the same ``GET /documents/{id}/content`` draws. Pure functions.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

from backend.app.services.ai_locator import DocumentLine, norm
from backend.app.services.methodology_prefill import _ELLIPSIS, _find, _words

MAX_SPAN = 12  # cells or lines one quote may run over
CUT_WORDS = 20
SQUASH_CHARS = 16  # letters and digits enough that they cannot match by chance
_BLOCK = re.compile(r"-b(\d+)$")
_CSV_ROW = re.compile(r"-r(\d+)-b\d+$")
_QUOTE_CHARS = str.maketrans({c: "'" for c in "\u2018\u2019\u201a\u201b\u2032"}
                             | {c: '"' for c in "\u201c\u201d\u201e\u201f\u00ab\u00bb"}
                             | {c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"})


def _sheet(line: DocumentLine) -> str | None:
    name = line.source_reference.get("sheet_name")
    return str(name) if name else None


def _covered(lines: Sequence[DocumentLine], words: Sequence[list[str]], at: int, wanted: list[str]) -> int:
    """How many cells or lines from ``at`` the quote takes when it starts in that one; 0 when it does not. A word
    split by a hyphen at a line's end, or words the file runs together or spaces apart, still match."""

    hay: list[str] = []
    squashed = "".join(wanted)
    for count, index in enumerate(range(at, min(at + MAX_SPAN, len(lines))), start=1):
        if _sheet(lines[index]) != _sheet(lines[at]):
            break
        tokens = words[index]
        if hay and tokens and hay[-1].endswith("-") and len(hay[-1]) > 1 and tokens[0][:1].isalpha():
            hay[-1] = hay[-1][:-1] + tokens[0]
            hay.extend(tokens[1:])
        else:
            hay.extend(tokens)
        if any(found < len(words[at]) for found in _find(hay, wanted)):
            return count
        if len(squashed) >= SQUASH_CHARS and 0 <= "".join(hay).find(squashed) < len("".join(words[at])):
            return count
    return 0


def _stored(lines: Sequence[DocumentLine], reference: Mapping[str, Any]) -> int | None:
    """The line the stored reference names: its sheet and cell, else its parser block."""

    sheet = reference.get("sheet_name")
    cell = str(reference.get("cell_or_range") or "").split(":")[0].replace("$", "").upper()
    if sheet and cell:
        return next((i for i, line in enumerate(lines) if _sheet(line) == str(sheet)
                     and str(line.source_reference.get("cell_or_range") or "").upper() == cell), None)
    blocks = reference.get("parser_block_ids")
    block = str(blocks[0]) if isinstance(blocks, list) and blocks else ""
    return next((i for i, line in enumerate(lines) if line.block_id == block), None)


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


def _anchor(line: DocumentLine, part: str, delimiter: str | None) -> dict[str, Any] | None:
    sheet = _sheet(line)
    if sheet:
        return {"kind": "cell", "sheet": sheet, "cell": str(line.source_reference.get("cell_or_range") or "")}
    row = _CSV_ROW.search(line.block_id)
    if row:  # a CSV row: the one cell that holds the quote, else the whole row
        cells = line.text.split(" | ")
        holding = [i for i, cell in enumerate(cells) if _exact(cell, part) is not None]
        column = holding[0] if len(holding) == 1 and delimiter is None else None
        return {"kind": "row", "row": int(row.group(1)), "column": column}
    block = _BLOCK.search(line.block_id)
    if block is None:
        return None
    return {"kind": "line", "line": int(block.group(1)), "text": _exact(line.text, part)}


def locate(lines: Sequence[DocumentLine], quote: str, reference: Mapping[str, Any] | None,
           delimiter: str | None = None) -> list[dict[str, Any]]:
    """The cells, CSV rows or lines that hold the quote; empty when they cannot be told. A quote joined by "..."
    is located piece by piece (the stored reference is the first piece's)."""

    parts = [p.strip() for p in _ELLIPSIS.split(quote) if p.strip()]
    words = [_words(line.text) for line in lines]
    stored = _stored(lines, reference or {})
    out: list[dict[str, Any]] = []
    for number, part in enumerate(parts):
        wanted = _words(part)
        if not wanted:
            continue
        at = stored if number == 0 else None
        count = _covered(lines, words, at, wanted) if at is not None else 0
        if not count and at is not None and len(wanted) > CUT_WORDS:  # a long quote is stored cut, mid-word perhaps
            count = _covered(lines, words, at, wanted[:-1])
        if not count:
            starts = [(i, n) for i in range(len(lines)) if words[i] and (n := _covered(lines, words, i, wanted))]
            if len(starts) != 1:
                continue
            at, count = starts[0]
        assert at is not None
        for line in lines[at:at + count]:
            anchor = _anchor(line, part, delimiter)
            if anchor is not None and anchor not in out:
                out.append(anchor)
    return out
