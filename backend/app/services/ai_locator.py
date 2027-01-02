"""Locate an AI-suggested value on the document, using only the parser's own text.

The model sees the document as numbered lines (``document_lines``: "L1", "L2", ... in
parser order) and answers with a value, the line it read it from and a short quote of
that line. It is never shown coordinates and nothing it returns is used as one: the
highlight, page, sheet and cell all come from the parser's source_reference for the line.

A suggestion is kept only when

1. its quote is printed on the line it cites (compared after ``norm``: Unicode NFKC,
   one kind of quote and dash, case and whitespace ignored). If the cited line is unknown
   the suggestion is dropped; if the quote is not on the cited line it is accepted only
   when it is printed on exactly one other line;
2. its value is printed inside that quote as a whole token, by the deterministic
   extractor's rule (``ExtractionCandidateService.has_token``: "12" is not found in
   "112" or "1,200"; "1,915.3" and "1915.3" are the same number).

Anything else is dropped with a reason, never guessed. Pure functions: no I/O, no model
call, inputs are not modified.
"""

from __future__ import annotations

import copy
import dataclasses
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from backend.app.adapters.parsers.base import snippet, to_reference_box
from backend.app.services.extraction_candidate_service import ExtractionCandidateService

DropReason = Literal["empty_value", "unknown_line", "quote_not_on_document", "ambiguous_quote", "value_not_in_quote"]

# Applied after NFKC, which already folds full-width forms.
_QUOTES = str.maketrans({c: "'" for c in "\u2018\u2019\u201a\u201b\u2032"}
                        | {c: '"' for c in "\u201c\u201d\u201e\u201f\u00ab\u00bb"})
_DASHES = re.compile("[\u2010-\u2015\u2212]")  # hyphens, en/em dashes, minus sign
ROW_SEPARATOR = " | "
ROW_MAX_CHARS = 2_000  # a longer sheet row is shown as several lines, cut between cells
_CELL = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)")


# Slots: a large workbook is hundreds of thousands of lines (RD-2), and a per-line __dict__ was a third of their memory.
@dataclass(frozen=True, slots=True)
class DocumentLine:
    """One parser text block, as the model is shown it."""

    alias: str  # "L1", "L2", ... in parser order
    text: str
    page_number: int | None
    block_id: str
    # The parser's own reference for the block, shaped by contracts/source_reference.schema.json.
    source_reference: dict[str, Any]


@dataclass(frozen=True, slots=True)
class RowLine(DocumentLine):
    """A sheet row (or a piece of a long one) as one line: its cells, left to right, joined by
    ``ROW_SEPARATOR``. ``cells`` are the cell lines it was built from, each with its own reference."""

    cells: tuple[DocumentLine, ...] = ()


@dataclass(frozen=True)
class Suggestion:
    """What the model answered. There is deliberately no page, box or cell here."""

    value: str
    quote: str
    line: str | None = None  # the alias it cites, e.g. "L17"

    @classmethod
    def from_model(cls, answer: Mapping[str, Any]) -> Suggestion:
        """Only ``value``, ``quote`` and ``line`` are read; any other key (a page, a box) is ignored."""
        line = answer.get("line")
        return cls(value=str(answer.get("value") or ""), quote=str(answer.get("quote") or ""),
                   line=str(line) if line else None)


@dataclass(frozen=True)
class Located:
    line: DocumentLine
    # A deep copy of the parser's reference for that line; text_snippet is the line text.
    source_reference: dict[str, Any]


@dataclass(frozen=True)
class NotLocated:
    reason: DropReason


def norm(text: str) -> str:
    """Compare text as printed: NFKC, one kind of quote and dash, casefolded, single spaces."""
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES)
    return " ".join(_DASHES.sub("-", text).casefold().split())


# A card number is never shown to Sustentra's AI nor kept in a line it quotes. A number is a card only when it is Luhn-valid
# (13-19 digits, grouped or not) AND the line, the cell or the table column it sits in is labelled as a card ("Card",
# "Fuel card", "Card number", "Cardholder", "PAN"). An account, meter, NMI, MPAN, ESI ID, statement, invoice or PO number is
# never masked, grouped or not, whatever else the document says.
_CARD_LABEL = re.compile(r"\bcard(?:holder)?s?\b|\bpan\b", re.IGNORECASE)
_NOT_CARD_LABEL = re.compile(
    r"\b(?:account|acct|a/c|meter|nmi|mpan|mprn|esi|esiid|statement|invoice|inv|po|purchase\s+order|reference|ref|"
    r"customer|contract|policy|order)\b", re.IGNORECASE)
# "Acct/Card", "Account / Card": a label that pairs the two is a card label (the card wins).
_PAIRED = re.compile(r"\b(?:acct|account|a/c)\s*[/&]\s*(?:fuel\s+)?card\b|\bcard\s*[/&]\s*(?:acct|account)\b", re.IGNORECASE)
_PAIRED_HEADER = re.compile(
    r"(?:(?:acct|account|a/c)\s*[/&]\s*(?:fuel\s+)?card|card\s*[/&]\s*(?:acct|account))(?:\s*(?:number|no\.?|num|#))?",
    re.IGNORECASE)
_COLUMN_WORDS = frozenset({"date", "vehicle", "unit", "driver", "fuel", "product", "gallons", "litres", "liters", "quantity",
                           "qty", "merchant", "amount", "odometer", "plate", "truck", "station", "location"})
_CARD_SHAPE = re.compile(
    r"(?<![\d/.-])(?:\d{13,19}|\d{4}([ -])(?:\d{4}\1){1,3}\d{1,4}|\d{4}([ -])\d{6}\2\d{5})(?![\d/.-])")
_ROW_SEPARATOR = " | "


def _luhn(digits: str) -> bool:
    total = 0
    for position, char in enumerate(reversed(digits)):
        n = int(char)
        if position % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def mask_cards(text: str, lengths: range = range(13, 20)) -> str:
    """Each Luhn-valid card-shaped number in the text as ``****`` and the last four digits of the whole number
    (``lengths``: the digit counts that count as a card)."""

    def mask(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        return "****" + digits[-4:] if len(digits) in lengths and _luhn(digits) else match.group(0)

    return _CARD_SHAPE.sub(mask, text)


_CARD_HEADER = re.compile(
    r"(?:(?:fuel|fleet|credit|debit|payment|company)\s+)?card(?:\s*(?:number|no\.?|num|#|holder))?|cardholder|pan", re.IGNORECASE)


def _is_card_label(text: str) -> bool:
    """A cell that is a card header and nothing else ("Card", "Fuel Card #", "Card # (16)", "Acct/Card"): a title that
    merely speaks of a card is not."""

    plain = re.sub(r"\([^)]*\)", " ", text)  # "Card # (16)": the note in brackets is no part of the name
    plain = re.sub(r"[\s:#.\d]+$", "", plain.strip())
    return _CARD_HEADER.fullmatch(plain.strip(" :#")) is not None or _PAIRED_HEADER.fullmatch(plain.strip()) is not None


def _not_card(text: str) -> bool:
    """The text labels its number as an account, meter, statement... (a label that pairs it with a card is a card's)."""

    return _NOT_CARD_LABEL.search(_PAIRED.sub(" ", text)) is not None


def _is_card_header_line(text: str) -> bool:
    """A whole line of column names that includes Card ("Date Card Vehicle Fuel Gallons"): no figure, a card word and
    two or more of the usual fuel-card column names. A title that only speaks of a card is not."""

    if re.search(r"\d", text) or _CARD_LABEL.search(text) is None:
        return False
    return len(set(re.findall(r"[a-z]+", text.lower())) & _COLUMN_WORDS) >= 2


def _column_of(block: Mapping[str, Any], reference: Mapping[str, Any]) -> tuple[str, Any] | None:
    """Where a block stands in a table: a sheet column, or the left edge on the page."""

    cell = re.fullmatch(r"([A-Za-z]+)(\d+)", str(reference.get("cell_or_range") or "").strip())
    if cell and reference.get("sheet_name"):
        return f"sheet:{reference.get('sheet_name')}:{cell.group(1).upper()}", int(cell.group(2))
    box = block.get("bounding_box")
    if isinstance(box, Mapping) and isinstance(box.get("left"), (int, float)) and isinstance(box.get("top"), (int, float)):
        return f"page:{block.get('page_number') or reference.get('page_number')}", (float(box["left"]), float(box["top"]))
    return None


def _header_columns(blocks: Sequence[Mapping[str, Any]], references: Mapping[str, Mapping[str, Any]],
                    is_header: Callable[[str], bool]) -> dict[str, list[Any]]:
    """The headers (cells that are a header and nothing else) of the columns ``is_header`` names:
    ``{column key: [header position, ...]}``."""

    found: dict[str, list[Any]] = {}
    for block in blocks:
        text = " ".join(str(block.get("text") or "").split())
        if len(text) > 60 or _ROW_SEPARATOR in text or not is_header(text):
            continue
        place = _column_of(block, references.get(block.get("source_reference_id") or "") or {})
        if place is not None:
            found.setdefault(place[0], []).append(place[1])
    return found


def _is_other_label(text: str) -> bool:
    """A cell that heads an account, meter, statement... column: its numbers are never a card's."""

    return _not_card(text) and not _is_card_label(text) and len(text.split()) <= 4


def _in_card_column(place: tuple[str, Any] | None, columns: Mapping[str, list[Any]]) -> bool:
    if place is None or place[0] not in columns:
        return False
    key, position = place
    for header in columns[key]:
        if key.startswith("sheet:"):
            if position > header:
                return True
        elif abs(position[0] - header[0]) <= 0.02 and position[1] > header[1]:
            return True
    return False


def _mask_row(text: str, header_cells: Sequence[str] | None, card_document: bool = False) -> str:
    """A row of ``" | "``-joined cells (a CSV row, a sheet row): the cells under a card header, and any cell labelled a
    card, are masked; on a card document every other cell too, for a 15-16 digit number."""

    cells = text.split(_ROW_SEPARATOR)
    out = []
    for index, cell in enumerate(cells):
        under = header_cells is not None and index < len(header_cells) and _is_card_label(header_cells[index])
        if under or _is_card_label_line(cell):
            out.append(mask_cards(cell))
        elif card_document and not _not_card(cell) and not (
                header_cells is not None and index < len(header_cells) and _not_card(header_cells[index])
                and not _is_card_label(header_cells[index])):
            out.append(mask_cards(cell, range(15, 17)))
        else:
            out.append(cell)
    return _ROW_SEPARATOR.join(out)


def _is_card_label_line(text: str) -> bool:
    """A line that labels its own number as a card ("Card Number 4111 ..."): a card word, no account-like word."""

    return (_CARD_LABEL.search(text) is not None or _PAIRED.search(text) is not None) and not _not_card(text)


def _card_document(blocks: Sequence[Mapping[str, Any]]) -> bool:
    """The document has a card label or a card header somewhere (any page or part): a cell that is a card header, a
    row of cells with one, or a header line of column names with Card among them. A bill has none."""

    for block in blocks:
        text = " ".join(str(block.get("text") or "").split())
        if any(_is_card_label(cell) for cell in text.split(_ROW_SEPARATOR)) or _is_card_header_line(text):
            return True
    return False


def document_lines(parser_output: Mapping[str, Any]) -> list[DocumentLine]:
    """The parser's text blocks as numbered lines, each tied to its parser source_reference.

    One line per text block: a visual line for PDFs and Textract, a cell for workbooks, a
    row for CSV. Blank blocks are skipped and get no number. Blocks on a sheet named in the parser's
    ``hidden_sheets`` are left out, so no AI read (routing, facility, values, record fill, methodology)
    is shown them and every read-cache digest, built from these lines, follows.
    """
    document_id = str(parser_output.get("document_id") or "")
    references = {
        reference["source_reference_id"]: reference
        for reference in parser_output.get("source_references") or []
        if isinstance(reference, Mapping) and reference.get("source_reference_id")
    }
    hidden = {str(name) for name in parser_output.get("hidden_sheets") or []}  # not what the client saw: never read
    all_blocks = [b for b in parser_output.get("text_blocks") or [] if isinstance(b, Mapping)]
    card_columns = _header_columns(all_blocks, references, _is_card_label)
    other_columns = _header_columns(all_blocks, references, _is_other_label)
    card_document = _card_document(all_blocks)
    row_header: list[str] | None = None  # the last row of " | "-joined cells before this one (a CSV or sheet header)
    lines: list[DocumentLine] = []
    for block in parser_output.get("text_blocks") or []:
        if not isinstance(block, Mapping) or not block.get("block_id"):
            continue
        if hidden and str((references.get(block.get("source_reference_id") or "") or {}).get("sheet_name") or "") in hidden:
            continue
        raw = str(block.get("text") or "")
        text = " ".join(raw.split())
        if not text:
            continue
        text = raw if text == raw else text  # the block's own string when it is already clean (kept once)
        place = _column_of(block, references.get(block.get("source_reference_id") or "") or {})
        if _ROW_SEPARATOR in text:  # a row of cells: masked by the header row above it
            masked = _mask_row(text, row_header, card_document)
            cells = text.split(_ROW_SEPARATOR)
            if any(_is_card_label(c) for c in cells) or (
                    not re.search(r"\d", text) and sum(1 for c in cells if c.strip(" |")) >= 2):
                row_header = cells  # a header row: one with a card header, or names only (a section row has one name)
            text = masked
        elif _is_card_label_line(text) or (not _not_card(text) and _in_card_column(place, card_columns)):
            text = mask_cards(text)
        elif card_document and not _not_card(text) and not _in_card_column(place, other_columns):
            text = mask_cards(text, range(15, 17))
        reference = _contract_reference(block, references.get(block.get("source_reference_id") or ""), document_id)
        cut = snippet(text)
        reference["text_snippet"] = text if cut == text else cut
        page = block.get("page_number") or reference.get("page_number")
        lines.append(DocumentLine(alias=f"L{len(lines) + 1}", text=text, page_number=page,
                                  block_id=str(block["block_id"]), source_reference=reference))
    return lines


def row_lines(parser_output: Mapping[str, Any]) -> list[DocumentLine]:
    """``document_lines`` with each workbook row as one line (a ``RowLine``) instead of one line per cell.

    A cell is a block whose reference has a sheet name and a single-cell address ("B7"); the cells of
    one sheet row are joined left to right. Every other block (PDF, Word, CSV, email, a merged range)
    stays the line ``document_lines`` gives. Cells are never merged across rows or sheets, so two
    sheets with the same row numbers stay apart. Only the AI extraction reads this; ``locate_cell``
    then finds the one cell a value is printed in."""
    rows: dict[tuple[str, int], list[tuple[int, DocumentLine]]] = {}
    order: list[DocumentLine | tuple[str, int]] = []
    for line in document_lines(parser_output):
        sheet = line.source_reference.get("sheet_name")
        address = _CELL.fullmatch(str(line.source_reference.get("cell_or_range") or "").strip())
        if not sheet or address is None:
            order.append(line)
            continue
        key = (str(sheet), int(address.group(2)))
        if key not in rows:
            rows[key] = []
            order.append(key)
        rows[key].append((_column(address.group(1)), line))
    lines: list[DocumentLine] = []
    for item in order:
        if isinstance(item, DocumentLine):
            lines.append(dataclasses.replace(item, alias=f"L{len(lines) + 1}"))
            continue
        for chunk in _chunks([cell for _, cell in sorted(rows[item], key=lambda pair: pair[0])]):
            text = ROW_SEPARATOR.join(cell.text for cell in chunk)
            lines.append(RowLine(alias=f"L{len(lines) + 1}", text=text, page_number=None, block_id=chunk[0].block_id,
                                 source_reference=copy.deepcopy(chunk[0].source_reference), cells=tuple(chunk)))
    return lines


def _column(letters: str) -> int:
    number = 0
    for letter in letters.upper():
        number = number * 26 + ord(letter) - 64
    return number


def _chunks(cells: Sequence[DocumentLine]) -> list[list[DocumentLine]]:
    chunks: list[list[DocumentLine]] = []
    size = 0
    for cell in cells:
        if chunks and size + len(ROW_SEPARATOR) + len(cell.text) <= ROW_MAX_CHARS:
            chunks[-1].append(cell)
            size += len(ROW_SEPARATOR) + len(cell.text)
        else:
            chunks.append([cell])
            size = len(cell.text)
    return chunks


def locate_cell(row: RowLine, quote: str, value: str) -> DocumentLine | NotLocated:
    """The one cell of ``row`` that holds ``value``, given a quote already found on the row.

    The value must be printed as a whole token inside one cell, in the part of that cell the quote
    covers (never across cells, whatever the cell text contains). If the quote covers the value in
    more than one cell, or the quote is on the row more than once with different cells, it is
    ambiguous and dropped."""
    wanted = norm(quote)
    pieces = [norm(cell.text) for cell in row.cells]
    full = ROW_SEPARATOR.join(pieces)
    if not wanted or full != norm(row.text):
        return NotLocated("ambiguous_quote")
    spans: list[tuple[int, int]] = []
    start = 0
    for piece in pieces:
        spans.append((start, start + len(piece)))
        start += len(piece) + len(ROW_SEPARATOR)
    holders: set[int] = set()
    at = full.find(wanted)
    while at != -1:
        end = at + len(wanted)
        for index, (low, high) in enumerate(spans):
            if low < end and at < high and value_in_quote(value, full[max(at, low):min(end, high)]) \
                    and value_in_quote(value, pieces[index]):
                holders.add(index)
        at = full.find(wanted, at + 1)
    if not holders:
        return NotLocated("value_not_in_quote")
    if len(holders) > 1:
        return NotLocated("ambiguous_quote")
    return row.cells[holders.pop()]


def locate_quote(quote: str, line_alias: str | None, lines: Sequence[DocumentLine]) -> DocumentLine | NotLocated:
    """The line the quote was read from (rule 1 in the module docstring)."""
    wanted = norm(quote)
    if not wanted:
        return NotLocated("quote_not_on_document")
    cited: DocumentLine | None = None
    if line_alias is not None:
        cited = next((line for line in lines if line.alias == line_alias.strip().upper()), None)
        if cited is None:
            return NotLocated("unknown_line")
        if wanted in norm(cited.text):
            return cited
    others = [line for line in lines if line is not cited and wanted in norm(line.text)]
    if len(others) == 1:
        return others[0]
    return NotLocated("ambiguous_quote" if others else "quote_not_on_document")


_EDGE = ".,;:!?()[]{}\"'*\u2022\u2026"  # punctuation at a word's edge: a quote may start or stop mid-sentence
_MAX_RUN = 6  # printed lines one quote may run over


def quote_words(text: str) -> list[str]:
    """The words of the text as ``norm`` reads them, without punctuation at their edges ("1,234." is "1,234")."""

    return [word for word in (token.strip(_EDGE) for token in norm(text).split()) if word]


@dataclass(frozen=True, slots=True)
class Segment:
    """One printed piece of a line, in the frame its own writing reads in: ``u`` along the line, ``v`` down the page."""

    frame: Any  # only pieces of one frame (a page, one writing direction) follow each other
    u0: float
    v0: float
    u1: float
    v1: float
    words: Sequence[Sequence[str]]  # each printed word as ``quote_words`` reads it; none empty


class PrintedPieces:
    """The pieces of a document (or page), indexed once and then asked for any number of quotes."""

    def __init__(self, segments: Sequence[Segment]) -> None:
        self.segments = segments
        self.vocabulary: set[str] = set()
        self._starts: dict[str, list[tuple[int, int]]] = {}  # a word's first token -> (piece, word) it begins
        frames: dict[Any, list[int]] = {}
        for i, segment in enumerate(segments):
            frames.setdefault(segment.frame, []).append(i)
            for at, word in enumerate(segment.words):
                self.vocabulary.update(word)
                self._starts.setdefault(word[0], []).append((i, at))
        # Each frame's pieces down the page, their tops beside them to search, and the height of its tallest.
        self._frames: dict[Any, tuple[list[float], list[int], float]] = {}
        for frame, members in frames.items():
            members.sort(key=lambda i: segments[i].v0)
            self._frames[frame] = ([segments[i].v0 for i in members], members,
                                   max(segments[i].v1 - segments[i].v0 for i in members))
        self._below: dict[int, list[int]] = {}

    def _directly_below(self, at: int) -> list[int]:
        """The pieces printed straight under piece ``at`` in its column: next line down, starting at the same left edge
        or clearly overlapping it, in writing of about the same size, with nothing in between. Where a line starts at
        the same left edge, only such lines: one that merely overlaps is then another column's."""

        if (known := self._below.get(at)) is not None:
            return known
        segments = self.segments
        a = segments[at]
        tops, members, tallest = self._frames[a.frame]
        height = a.v1 - a.v0
        out: list[int] = []
        for j in members[bisect_left(tops, a.v1 - 0.5 * height):bisect_right(tops, a.v1 + 0.8 * height)]:
            b = segments[j]
            low, high = sorted((height, b.v1 - b.v0))
            if j == at or low <= 0 or low < 0.6 * high or not -0.5 * low <= b.v0 - a.v1 <= 0.8 * low:
                continue
            left, right = max(a.u0, b.u0), min(a.u1, b.u1)
            if abs(a.u0 - b.u0) > low and right - left < 0.6 * min(a.u1 - a.u0, b.u1 - b.u0):
                continue
            top, bottom = (a.v0 + a.v1) / 2, (b.v0 + b.v1) / 2
            between = members[bisect_left(tops, a.v0 - tallest):bisect_right(tops, b.v1)]
            if any(k not in (at, j) and segments[k].u0 < right and segments[k].u1 > left
                   and top + 0.5 * low < (segments[k].v0 + segments[k].v1) / 2 < bottom - 0.5 * low for k in between):
                continue
            out.append(j)
        out = [j for j in out if abs(a.u0 - segments[j].u0) <= height] or out
        self._below[at] = out
        return out

    def runs(self, wanted: list[str]) -> list[list[tuple[int, int, int]]]:
        """Each place ``wanted`` is printed running over two or more lines of one column, as ``(piece, first word, end
        word)`` per line: it starts with the end of a line, fills every line between, and ends with the start of one.
        Whole words only, in order, none left out."""

        if len(wanted) < 2 or not self.vocabulary.issuperset(wanted):
            return []
        segments = self.segments
        found: list[list[tuple[int, int, int]]] = []

        def follow(at: int, done: int, run: list[tuple[int, int, int]]) -> None:
            for j in self._directly_below(at):
                taken = done
                for end, word in enumerate(segments[j].words, start=1):
                    if wanted[taken:taken + len(word)] != list(word):
                        break
                    taken += len(word)
                    if taken == len(wanted):
                        found.append([*run, (j, 0, end)])
                        break
                else:
                    if len(run) + 1 < _MAX_RUN:
                        follow(j, taken, [*run, (j, 0, len(segments[j].words))])

        for i, start in self._starts.get(wanted[0], ()):
            taken = 0
            for word in segments[i].words[start:]:
                if wanted[taken:taken + len(word)] != list(word):
                    break
                taken += len(word)
            else:
                if taken < len(wanted):
                    follow(i, taken, [(i, start, len(segments[i].words))])
        return found


def _segment(line: DocumentLine) -> Segment | None:
    """The line as a printed piece, or None without a place on a page (a sheet, a CSV, writing up a margin)."""

    box = line.source_reference.get("bounding_box")
    if isinstance(line, RowLine) or line.page_number is None or not isinstance(box, Mapping):
        return None
    try:
        x, y, width, height = (float(box[key]) for key in ("x", "y", "width", "height"))
    except (KeyError, TypeError, ValueError):
        return None
    words = [tokens for word in line.text.split() if (tokens := quote_words(word))]
    if not words or (height > 2 * width and len(line.text) > 2):  # tall and thin: writing up a margin
        return None
    return Segment(line.page_number, x, y, x + width, y + height, words)


class WrappedLines:
    """A document's lines, for quotes no single line holds: printed over lines one under the other in one column (an
    address beside another column). Made once for a document; what it needs is built on the first quote asked."""

    def __init__(self, lines: Sequence[DocumentLine]) -> None:
        self.lines = lines
        self._built: tuple[str, set[str], list[DocumentLine], PrintedPieces, dict[int, list[DocumentLine]]] | None = None

    def _index(self) -> tuple[str, set[str], list[DocumentLine], PrintedPieces, dict[int, list[DocumentLine]]]:
        if self._built is None:
            placed = [(line, segment) for line in self.lines if (segment := _segment(line)) is not None]
            pages: dict[int, list[DocumentLine]] = {}
            for line, segment in placed:
                pages.setdefault(segment.frame, []).append(line)
            self._built = ("\n".join(norm(line.text) for line in self.lines), {line.alias for line in self.lines},
                           [line for line, _ in placed], PrintedPieces([segment for _, segment in placed]), pages)
        return self._built

    def locate(self, quote: str, line_alias: str | None, value: str) -> DocumentLine | NotLocated:
        """The line of the run that prints ``value``, with the box of the whole run. Where the cited line is on the
        document, only a run through it; else only a quote printed so in one place."""

        text, aliases, placed, pieces, pages = self._index()
        if norm(quote) in text:
            return NotLocated("ambiguous_quote")  # a single line holds it: ``locate_quote`` decides, never a run of lines
        runs = [[placed[i] for i, _, _ in run] for run in pieces.runs(quote_words(quote))]
        alias = (line_alias or "").strip().upper()
        if alias in aliases:
            runs = [run for run in runs if any(line.alias == alias for line in run)]
        if len(runs) != 1:
            return NotLocated("ambiguous_quote" if runs else "quote_not_on_document")
        run = runs[0]
        base = next((line for line in run if value_in_quote(value, line.text)), run[0])
        return dataclasses.replace(base, text=" ".join(line.text for line in run), source_reference=_run_reference(
            base, run, pages[run[0].page_number or 0]))


def _run_reference(base: DocumentLine, run: Sequence[DocumentLine],
                   page_lines: Sequence[DocumentLine]) -> dict[str, Any]:
    """``base``'s reference with one box round the run's lines; where that box would also take in other writing, the
    box of ``base`` alone."""

    reference = copy.deepcopy(base.source_reference)
    boxes = [line.source_reference["bounding_box"] for line in run]
    x0, y0 = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
    x1, y1 = max(b["x"] + b["width"] for b in boxes), max(b["y"] + b["height"] for b in boxes)
    ids = {line.block_id for line in run}
    for other in page_lines:
        box = other.source_reference["bounding_box"]
        # Line boxes set close touch by their descenders: that much is not other writing inside the box.
        if (other.block_id not in ids and min(x1, box["x"] + box["width"]) > max(x0, box["x"])
                and min(y1, box["y"] + box["height"]) - max(y0, box["y"]) > 0.2 * box["height"]):
            return reference
    reference["bounding_box"] = {"x": x0, "y": y0, "width": round(x1 - x0, 6), "height": round(y1 - y0, 6)}
    text = " ".join(line.text for line in run)
    reference["text_snippet"] = snippet(text)
    reference["parser_block_ids"] = [line.block_id for line in run]
    return reference


def value_in_quote(value: str, quote: str) -> bool:
    """Rule 2: the value is printed in the quote as a whole token."""
    wanted = norm(value)
    if not wanted:
        return False
    text = norm(quote)
    needles = dict.fromkeys([wanted, wanted.replace(",", "")])
    return any(ExtractionCandidateService.has_token(text, needle) for needle in needles if needle)


def locate(suggestion: Suggestion, lines: Sequence[DocumentLine]) -> Located | NotLocated:
    """Where on the document the suggested value is printed, from the parser's geometry only."""
    if not norm(suggestion.value):
        return NotLocated("empty_value")
    line = locate_quote(suggestion.quote, suggestion.line, lines)
    if isinstance(line, NotLocated):
        return line
    if not value_in_quote(suggestion.value, suggestion.quote):
        return NotLocated("value_not_in_quote")
    return Located(line=line, source_reference=copy.deepcopy(line.source_reference))


def _contract_reference(block: Mapping[str, Any], parser_reference: Mapping[str, Any] | None,
                        document_id: str) -> dict[str, Any]:
    """The parser's reference for ``block``, cut to the keys contracts/source_reference.schema.json
    allows (it has additionalProperties: false, so e.g. the parser's source_kind is left out).
    A block without a reference gets an inline one, as ExtractionCandidateService does."""
    block_id = str(block["block_id"])
    # Every value below is a fresh object or an immutable one, so the parser's reference is read, not copied whole
    # (a copy per cell of a large workbook); only a record key, which may be a list or dict, is copied.
    source: Mapping[str, Any] = parser_reference or {}
    page = source.get("page_number")
    reference: dict[str, Any] = {
        "source_reference_id": source.get("source_reference_id") or f"inline::{document_id}::{block_id}",
        "document_id": source.get("document_id") or document_id,
        "page_number": page if page is not None else block.get("page_number"),
        "sheet_name": source.get("sheet_name"),
        "cell_or_range": source.get("cell_or_range"),
        "text_snippet": source.get("text_snippet"),
        # Blocks use {left, top, ...} and references {x, y, ...}; to_reference_box reads both.
        "bounding_box": to_reference_box(source.get("bounding_box") or block.get("bounding_box")),
        "parser_block_ids": list(source.get("parser_block_ids") or [block_id]),
    }
    if "record_key" in source:
        reference["record_key"] = copy.deepcopy(source["record_key"])
    return reference
