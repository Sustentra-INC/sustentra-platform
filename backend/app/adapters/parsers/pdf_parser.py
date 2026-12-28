"""PDF text parser adapter.

Extracts embedded text from PDFs using ``pymupdf`` (preferred) or ``pdfplumber``
when available. With ``pymupdf`` every visual text line becomes its own text block
with a bounding box normalized to the page (0-1), so downstream candidates can point
at the exact line they came from. ``pdfplumber`` (fallback) yields one block per page. OCR is intentionally out of scope for parser runtime v0: if a
page has no embedded text it is reported with a warning rather than rasterized.
No Textract or other external calls are made.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.app.adapters.parsers.base import (
    PARSER_RUNTIME_VERSION,
    build_empty_parser_output,
    build_failed_parser_output,
    build_parser_output,
    build_source_reference,
    build_text_block,
    build_warning,
    snippet,
    to_reference_box,
)

PARSER_NAME_PYMUPDF = "pymupdf"
PARSER_NAME_PDFPLUMBER = "pdfplumber"
PARSER_NAME_FALLBACK = "pdf_parser"

# (line text, parser_output bounding box {left, top, width, height} normalized 0-1)
PageLine = tuple[str, dict[str, float]]
CELL_LENGTH = 25  # a piece of text this short is taken for a table cell
MIN_CELLS = 6  # fewer short pieces than this say nothing about a table


class PdfParser:
    """Adapter that normalizes extractable-text PDFs into ``parser_output`` dicts."""

    parser_version = PARSER_RUNTIME_VERSION

    def parse(
        self,
        file_path: str | Path,
        document_id: str,
        processing_run_id: str,
        page_range: tuple[int, int] | None = None,
    ) -> dict:
        """``page_range``: read only these pages (1-based, inclusive); their page numbers in the
        output are the document's own. ``None``: the whole document."""

        path = Path(file_path)
        first_page = page_range[0] if page_range else 1

        page_texts, page_lines, parser_name, load_error = self._extract_page_texts(path, page_range)

        if load_error is not None:
            return build_failed_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=parser_name,
                warnings=[load_error],
            )

        if not page_texts:
            return build_empty_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=parser_name,
                warnings=[
                    build_warning(
                        "empty_document",
                        "PDF contained no pages.",
                        severity="info",
                    )
                ],
            )

        pages: list[dict] = []
        text_blocks: list[dict] = []
        source_references: list[dict] = []
        warnings: list[dict] = []
        block_counter = 0
        pages_with_text = 0

        for page_number, page_text in enumerate(page_texts, start=first_page):
            normalized_text = page_text or ""
            pages.append({"page_number": page_number, "text": normalized_text})

            if not normalized_text.strip():
                warnings.append(
                    build_warning(
                        "empty_page_text",
                        f"Page {page_number} had no extractable text.",
                    )
                )
                continue

            pages_with_text += 1
            index = page_number - first_page
            lines = page_lines[index] if index < len(page_lines) else []
            if lines:
                for line_text, bounding_box in lines:
                    block_counter += 1
                    block_id = f"{parser_name}-p{page_number}-b{block_counter}"
                    source_reference_id = f"SRC-{parser_name}-p{page_number}-{block_counter}"
                    source_references.append(
                        build_source_reference(
                            source_reference_id,
                            document_id,
                            page_number=page_number,
                            text_snippet=snippet(line_text),
                            bounding_box=to_reference_box(bounding_box),
                            parser_block_ids=[block_id],
                            source_kind="line_text",
                        )
                    )
                    text_blocks.append(
                        build_text_block(
                            block_id,
                            line_text,
                            page_number=page_number,
                            bounding_box=bounding_box,
                            source_reference_id=source_reference_id,
                        )
                    )
                continue

            block_counter += 1
            block_id = f"{parser_name}-p{page_number}-b{block_counter}"
            source_reference_id = f"SRC-{parser_name}-p{page_number}-{block_counter}"
            source_references.append(
                build_source_reference(
                    source_reference_id,
                    document_id,
                    page_number=page_number,
                    text_snippet=snippet(normalized_text),
                    parser_block_ids=[block_id],
                    source_kind="page_text",
                )
            )
            text_blocks.append(
                build_text_block(
                    block_id,
                    normalized_text.strip(),
                    page_number=page_number,
                    source_reference_id=source_reference_id,
                )
            )

        if pages_with_text == 0:
            return build_empty_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=parser_name,
                warnings=warnings,
                pages=pages,
            )

        status = "parsed" if pages_with_text == len(page_texts) else "partial"
        return build_parser_output(
            document_id=document_id,
            processing_run_id=processing_run_id,
            parser_name=parser_name,
            status=status,
            pages=pages,
            text_blocks=text_blocks,
            source_references=source_references,
            warnings=warnings,
        )

    def _extract_page_texts(
        self, path: Path, pages: tuple[int, int] | None = None
    ) -> tuple[list[str], list[list[PageLine]], str, dict[str, str] | None]:
        """Return (page_texts, page_lines, parser_name, load_error_warning_or_None).

        ``page_lines`` holds, per page, ``(text, bounding_box)`` for each visual line
        (pymupdf only; empty for the pdfplumber fallback).
        """

        try:
            import fitz
        except ImportError:
            fitz = None

        if fitz is not None:
            try:
                page_texts: list[str] = []
                page_lines: list[list[PageLine]] = []
                with fitz.open(path) as document:
                    first, last = (pages[0] - 1, min(pages[1], document.page_count)) if pages else (0, document.page_count)
                    for number in range(first, last):
                        page = document[number]
                        page_texts.append(page.get_text() or "")
                        page_lines.append(self._page_lines(page))
                return page_texts, page_lines, PARSER_NAME_PYMUPDF, None
            except Exception as exc:  # noqa: BLE001 - normalize any parse failure
                return (
                    [],
                    [],
                    PARSER_NAME_PYMUPDF,
                    build_warning(
                        "pdf_open_failed",
                        f"pymupdf could not read the PDF: {type(exc).__name__}.",
                        severity="error",
                    ),
                )

        try:
            import pdfplumber
        except ImportError:
            pdfplumber = None  # type: ignore[assignment]

        if pdfplumber is not None:
            try:
                page_texts = []
                with pdfplumber.open(path) as document:
                    wanted = document.pages[pages[0] - 1:pages[1]] if pages else document.pages
                    for page in wanted:
                        page_texts.append(page.extract_text() or "")
                return page_texts, [], PARSER_NAME_PDFPLUMBER, None
            except Exception as exc:  # noqa: BLE001 - normalize any parse failure
                return (
                    [],
                    [],
                    PARSER_NAME_PDFPLUMBER,
                    build_warning(
                        "pdf_open_failed",
                        f"pdfplumber could not read the PDF: {type(exc).__name__}.",
                        severity="error",
                    ),
                )

        return (
            [],
            [],
            PARSER_NAME_FALLBACK,
            build_warning(
                "missing_dependency",
                "No PDF text dependency available (pymupdf or pdfplumber required).",
                severity="error",
            ),
        )

    @staticmethod
    def _page_lines(page: Any) -> list[PageLine]:
        """Visual lines of a pymupdf page with boxes normalized to the size of the page as shown.

        pymupdf gives positions on the page as stored. A rotated page whose table reads left to right once shown is
        turned to the shown page (``shows_upright``). Any other page keeps the stored positions, the whole page one way."""

        width = float(page.rect.width) or 1.0
        height = float(page.rect.height) or 1.0
        raw = [line for block in page.get_text("dict").get("blocks", []) for line in block.get("lines", []) or []]
        turn = bool(page.rotation) and PdfParser.shows_upright(page, raw)
        lines: list[PageLine] = []
        for line in raw:
            segments = PdfParser._shown_segments(page, line) if turn else PdfParser._line_segments(line.get("spans", []))
            for text, (x0, y0, x1, y1) in segments:
                lines.append(
                    (
                        text,
                        {
                            "left": round(max(0.0, x0 / width), 6),
                            "top": round(max(0.0, y0 / height), 6),
                            "width": round(max(0.0, (x1 - x0) / width), 6),
                            "height": round(max(0.0, (y1 - y0) / height), 6),
                        },
                    )
                )
        return lines

    @staticmethod
    def _reads_left_to_right(page: Any, line: dict) -> bool:
        """Whether a line of a pymupdf page reads left to right on the page as shown."""

        import fitz

        matrix = page.rotation_matrix
        direction = fitz.Point(line.get("dir") or (1, 0)) * matrix - fitz.Point(0, 0) * matrix
        return bool(direction.x > 0.9)

    @staticmethod
    def shows_upright(page: Any, lines: list[dict]) -> bool:
        """Whether a page's table reads left to right on the page as shown: at least half of its short pieces of text
        (table cells, not notes or footers) do. A page with fewer than ``MIN_CELLS`` of them has no table to go by (a
        lone "Page 1 of 1" must not decide it): it goes by its characters."""

        pieces = [
            (text, PdfParser._reads_left_to_right(page, line))
            for line in lines
            for text, _ in PdfParser._shown_segments(page, line)
        ]
        cells = [upright for text, upright in pieces if len(text) <= CELL_LENGTH]
        if len(cells) >= MIN_CELLS:
            return 2 * sum(cells) >= len(cells)
        return 2 * sum(len(text) for text, upright in pieces if upright) >= sum(len(text) for text, _ in pieces)

    @staticmethod
    def _shown_segments(page: Any, line: dict) -> list[tuple[str, tuple[float, float, float, float]]]:
        """``_line_segments`` of one line of a rotated page, in the coordinates of the page as shown.

        A line that reads left to right once shown is turned first, so the column gap is measured across the page.
        The few that do not (writing in a margin) are split along their own writing and their boxes turned after."""

        import fitz

        spans = line.get("spans", []) or []
        matrix = page.rotation_matrix

        def turned(box: Any) -> tuple[float, float, float, float]:
            return tuple(fitz.Rect(box) * matrix)

        if PdfParser._reads_left_to_right(page, line):
            return PdfParser._line_segments([{**span, "bbox": turned(span["bbox"])} for span in spans])
        return [(text, turned(box)) for text, box in PdfParser._line_segments(spans)]

    @staticmethod
    def _line_segments(spans: list[dict]) -> list[tuple[str, tuple[float, float, float, float]]]:
        """Split a pymupdf line where spans are separated by a column-sized gap.

        pymupdf joins spans that share a baseline into one line even when they are
        separate table cells ("Qty" and "UOM", "1,915.3" and "L"). A gap wider than
        ~0.6 em (a word space is ~0.28 em) starts a new segment.
        """

        segments: list[tuple[str, tuple[float, float, float, float]]] = []
        text_parts: list[str] = []
        box: list[float] | None = None
        previous_x1: float | None = None
        for span in spans:
            span_text = span.get("text", "")
            if not span_text.strip():
                continue
            sx0, sy0, sx1, sy1 = span["bbox"]
            size = float(span.get("size") or (sy1 - sy0) or 10.0)
            if box is not None and previous_x1 is not None and sx0 - previous_x1 > 0.6 * size:
                segments.append((" ".join("".join(text_parts).split()), (box[0], box[1], box[2], box[3])))
                text_parts, box = [], None
            text_parts.append(span_text)
            box = [sx0, sy0, sx1, sy1] if box is None else [min(box[0], sx0), min(box[1], sy0), max(box[2], sx1), max(box[3], sy1)]
            previous_x1 = sx1
        if box is not None:
            joined = " ".join("".join(text_parts).split())
            if joined:
                segments.append((joined, (box[0], box[1], box[2], box[3])))
        return segments
