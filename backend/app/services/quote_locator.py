"""Where a quoted passage is printed on a PDF page, from the PDF's own text layer.

The Methodology review keeps, for each suggestion, the words quoted from a document and the
page they were read on. This finds those words on that page so the viewer can highlight them.
Nothing is guessed: a quote is "located" only when its words are printed, in order, on the page
(compared as ``ai_locator.norm`` compares: Unicode NFKC, one kind of quote and dash, case and
whitespace ignored). When the PDF's own word order does not hold them (another column comes between),
they may run over lines printed one under the other in one column. A quote that is not found (a scanned page with no text layer, words the
PDF splits differently) is reported as not located, never placed approximately.

When the suggestion kept no page, the whole document is searched and the quote must be printed
on exactly one page. Every place a page prints the quote is returned, so a repeated phrase is
not pinned on one of its occurrences.

Pure with respect to the database; reads the file only.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.app.services.ai_locator import PrintedPieces, Segment, quote_words

MAX_PAGES = 300  # the viewer shows no more (documents.py _MAX_PAGES)
MAX_RECTS = 12  # boxes returned for one quote


@dataclass(frozen=True)
class Placed:
    page: int  # 1-based
    rects: list[dict[str, float]]  # {x, y, w, h}, 0..1 of the page as the viewer draws it


def _word_tokens(words: Sequence[Sequence[Any]]) -> tuple[list[str], list[int]]:
    """Every token of the page's words (a word can fold into several), and the word each came from."""

    tokens: list[str] = []
    owner: list[int] = []
    for index, word in enumerate(words):
        for token in quote_words(str(word[4])):
            tokens.append(token)
            owner.append(index)
    return tokens, owner


def _matches(tokens: list[str], wanted: list[str]) -> list[int]:
    if not wanted or len(wanted) > len(tokens):
        return []
    first = wanted[0]
    return [i for i in range(len(tokens) - len(wanted) + 1)
            if tokens[i] == first and tokens[i:i + len(wanted)] == wanted]


def _page_rects(page: Any, found: Sequence[Sequence[Sequence[Any]]]) -> list[dict[str, float]]:
    """One box per printed line of each match's words, as fractions of the page the viewer draws."""

    import fitz

    shown = page.rect
    if shown.width <= 0 or shown.height <= 0:
        return []
    rects: list[dict[str, float]] = []
    for words in found:
        by_line: dict[tuple[int, int], Any] = {}
        for word in words:
            box = fitz.Rect(word[:4]) * page.rotation_matrix
            key = (int(word[5]), int(word[6]))
            by_line[key] = by_line[key] | box if key in by_line else box
        for box in by_line.values():
            x0, y0 = max(box.x0 - shown.x0, 0.0), max(box.y0 - shown.y0, 0.0)
            x1, y1 = min(box.x1 - shown.x0, shown.width), min(box.y1 - shown.y0, shown.height)
            if x1 > x0 and y1 > y0:
                rects.append({"x": x0 / shown.width, "y": y0 / shown.height,
                              "w": (x1 - x0) / shown.width, "h": (y1 - y0) / shown.height})
    return rects[:MAX_RECTS]


class _Page:
    """One page's words, read once for all the quotes asked of one file."""

    def __init__(self, page: Any) -> None:
        self.words = page.get_text("words")
        self.tokens, self.owner = _word_tokens(self.words)
        self.vocabulary = set(self.tokens)
        self.pieces: tuple[PrintedPieces, list[list[Any]]] | None = None  # built for the first quote that needs them


def _on_page(page: Any, wanted: list[str], read: _Page) -> list[dict[str, float]]:
    starts = _matches(read.tokens, wanted)
    if not starts:
        return []
    spans: list[tuple[int, int]] = []
    last_end = -1
    for start in starts:
        first, last = read.owner[start], read.owner[start + len(wanted) - 1]
        if first > last_end:  # overlapping matches share their words once
            spans.append((first, last))
            last_end = last
    return _page_rects(page, [read.words[first:last + 1] for first, last in spans])


_SPLIT = 0.6  # a gap wider than this many line heights starts another column


def _segments(page: Any) -> tuple[list[Segment], list[list[Any]]]:
    """The page's words as printed pieces of lines, by where they stand and not by the PDF's word order, each in the
    frame its own writing reads in (so a sideways or turned page reads the same), and the words of each piece."""

    import fitz

    text = page.get_textpage(flags=fitz.TEXTFLAGS_WORDS)
    directions = {(b["number"], n): line["dir"]
                  for b in page.get_text("dict", textpage=text)["blocks"] for n, line in enumerate(b.get("lines", []))}
    frames: dict[tuple[float, float], list[tuple[float, float, float, float, Any]]] = {}
    for word in page.get_text("words", textpage=text):
        if not quote_words(str(word[4])):
            continue
        dx, dy = (round(float(n), 2) for n in directions.get((word[5], word[6]), (1.0, 0.0)))
        corners = [(x, y) for x in (word[0], word[2]) for y in (word[1], word[3])]
        along = [x * dx + y * dy for x, y in corners]
        down = [y * dx - x * dy for x, y in corners]
        frames.setdefault((dx, dy), []).append((min(along), min(down), max(along), max(down), word))
    segments: list[Segment] = []
    owners: list[list[Any]] = []
    for frame, placed in frames.items():
        rows: list[list[tuple[float, float, float, float, Any]]] = []
        for item in sorted(placed, key=lambda w: (w[1] + w[3], w[0])):
            head = rows[-1][0] if rows else None
            if head is not None and abs((item[1] + item[3]) - (head[1] + head[3])) < head[3] - head[1]:
                rows[-1].append(item)
            else:
                rows.append([item])
        for row in rows:
            pieces: list[list[tuple[float, float, float, float, Any]]] = []
            for item in sorted(row, key=lambda w: w[0]):
                if pieces and item[0] - pieces[-1][-1][2] <= _SPLIT * (item[3] - item[1]):
                    pieces[-1].append(item)
                else:
                    pieces.append([item])
            for piece in pieces:
                segments.append(Segment(frame, piece[0][0], min(w[1] for w in piece), piece[-1][2],
                                        max(w[3] for w in piece), [quote_words(str(w[4][4])) for w in piece]))
                owners.append([w[4] for w in piece])
    return segments, owners


def _over_lines(page: Any, wanted: list[str], read: _Page) -> list[dict[str, float]]:
    """The quote's words where it runs over lines of one column (``ai_locator.PrintedPieces``)."""

    if not read.vocabulary.issuperset(wanted):
        return []
    if read.pieces is None:
        segments, owners = _segments(page)
        read.pieces = PrintedPieces(segments), owners
    pieces, owners = read.pieces
    runs = pieces.runs(wanted)
    for run in runs:  # a heading over a figure: the figure's row cannot be told when its column prints it again
        at, first, end = run[-1]
        last = [token for word in pieces.segments[at].words[first:end] for token in word]
        if not any(char.isalpha() for token in last for char in token) and len(_matches(read.tokens, last)) > 1:
            return []
    parts = dict.fromkeys(part for run in runs for part in run)
    return _page_rects(page, [owners[i][first:end] for i, first, end in parts])


def locate_on_pdf(path: Path, quote: str, page: int | None, read: dict[int, Any] | None = None) -> Placed | None:
    """The quote's place on the PDF, or None when it is not printed there (or the file cannot be read). ``read``: kept
    between the quotes asked of this one file, so a page's words are read once."""

    wanted = quote_words(quote)
    if not wanted:
        return None
    import fitz

    try:
        with fitz.open(path) as pdf:
            count = min(pdf.page_count, MAX_PAGES)
            if page is not None and not 1 <= page <= count:
                return None
            numbers = range(count) if page is None else range(page - 1, page)
            pages = {} if read is None else read

            def words(n: int) -> _Page:
                if n not in pages:
                    pages[n] = _Page(pdf[n])
                return pages[n]

            hits = [(n + 1, rects) for n in numbers if (rects := _on_page(pdf[n], wanted, words(n)))]
            if not hits:  # no line-by-line order holds it: it may run over lines beside another column
                hits = [(n + 1, rects) for n in numbers if (rects := _over_lines(pdf[n], wanted, words(n)))]
    except Exception:  # an unreadable or encrypted file: the quote is simply not located
        return None
    return Placed(hits[0][0], hits[0][1]) if len(hits) == 1 else None


def sources_on_document(record: Mapping[str, Any], document_id: str) -> list[dict[str, Any]]:
    """The quotes of one stored methodology record that were read from ``document_id``: the
    suggestion's own quote (``entry`` None) and one per list entry (``entry`` its index)."""

    suggestion = record.get("suggestion")
    if not isinstance(suggestion, Mapping):
        return []
    out: list[dict[str, Any]] = []

    def add(item: Mapping[str, Any], entry: int | None) -> None:
        quote = item.get("quote")
        if item.get("document_id") != document_id or not isinstance(quote, str) or not quote.strip():
            return
        reference = item.get("source_reference")
        page = reference.get("page_number") if isinstance(reference, Mapping) else None
        out.append({"entry": entry, "quote": quote, "reference": dict(reference) if isinstance(reference, Mapping) else {},
                    "page": page if isinstance(page, int) and not isinstance(page, bool) and page >= 1 else None})

    evidence = suggestion.get("evidence")
    if isinstance(evidence, list) and evidence:
        for index, item in enumerate(evidence):
            if isinstance(item, Mapping):
                add(item, index)
    else:
        add(suggestion, None)
    return out
