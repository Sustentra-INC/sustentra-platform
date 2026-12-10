"""CSV parser adapter.

Normalizes ``.csv`` files into parser_output with both text blocks and one
structured table. It performs no business-field inference.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from pathlib import Path

from backend.app.adapters.parsers.base import (
    PARSER_RUNTIME_VERSION,
    build_empty_parser_output,
    build_parser_output,
    build_source_reference,
    build_text_block,
    build_warning,
    snippet,
)

PARSER_NAME = "csv_parser"
_DELIMITERS = (",", ";", "\t", "|")
_SAMPLE_LINES = 60


def detect_delimiter(text: str) -> str:
    """The field separator of a delimited text file: a comma, semicolon, tab or pipe. The one that splits the most lines
    into the same number of fields (two or more) wins, a comma on a tie; a quoted field's own separators are not counted.
    A file with none of them (one column) is read with a comma, as before."""

    lines = [line for line in text.splitlines()[:400] if line.strip()][:_SAMPLE_LINES]
    best, best_score = ",", 0
    for delimiter in _DELIMITERS:
        counts = []
        for line in lines:
            try:
                counts.append(len(next(csv.reader([line], delimiter=delimiter))) - 1)
            except (csv.Error, StopIteration):
                counts.append(0)
        modal = Counter(c for c in counts if c > 0).most_common(1)
        if not modal:
            continue
        score = modal[0][1] * 1000 + modal[0][0]  # lines that agree first, then how many fields
        if score > best_score:
            best, best_score = delimiter, score
    return best


def decode_delimited(data: bytes) -> tuple[str, str | None]:
    """(text, a note when it was not plain UTF-8). A byte order mark is dropped; a UTF-16 file is read as UTF-16; bytes that
    are not UTF-8 are read as Windows-1252 (what a spreadsheet saves a European CSV as), never with characters lost."""

    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), None
    try:
        return data.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), "File was not UTF-8; it was read as Windows-1252."


class CsvParser:
    """Adapter that normalizes CSV files into ``parser_output`` dicts."""

    parser_name = PARSER_NAME
    parser_version = PARSER_RUNTIME_VERSION

    def parse(self, file_path: str | Path, document_id: str, processing_run_id: str) -> dict:
        path = Path(file_path)
        warnings: list[dict[str, str]] = []

        try:
            raw_text, note = decode_delimited(path.read_bytes())
        except UnicodeError:
            raw_text, note = path.read_bytes().decode("utf-8", errors="replace"), "undecodable"
        if note is not None:
            warnings.append(
                build_warning(
                    "non_utf8_content",
                    "File was not valid UTF-8; undecodable bytes were replaced."
                    if note == "undecodable" else note,
                )
            )

        delimiter = detect_delimiter(raw_text)
        try:
            rows = list(csv.reader(io.StringIO(raw_text, newline=""), delimiter=delimiter))
        except csv.Error:
            rows = list(csv.reader(raw_text.splitlines(), delimiter=delimiter))
        non_empty_rows = [
            (row_number, row)
            for row_number, row in enumerate(rows, start=1)
            if any(str(cell).strip() for cell in row)
        ]

        if not non_empty_rows:
            warnings.append(
                build_warning(
                    "empty_document",
                    "CSV file contained no non-empty rows.",
                    severity="info",
                )
            )
            return build_empty_parser_output(
                document_id=document_id,
                processing_run_id=processing_run_id,
                parser_name=self.parser_name,
                warnings=warnings,
                pages=[{"page_number": 1, "text": raw_text}],
            )

        text_blocks: list[dict] = []
        source_references: list[dict] = []

        for position, (row_number, row_values) in enumerate(non_empty_rows, start=1):
            row_text = " | ".join(str(cell).strip() for cell in row_values)
            block_id = f"{self.parser_name}-r{row_number}-b{position}"
            source_reference_id = f"SRC-{self.parser_name}-r{row_number}"
            source_references.append(
                build_source_reference(
                    source_reference_id,
                    document_id,
                    page_number=1,
                    cell_or_range=f"row {row_number}",
                    text_snippet=snippet(row_text),
                    parser_block_ids=[block_id],
                    source_kind="page_text",
                )
            )
            text_blocks.append(
                build_text_block(
                    block_id,
                    row_text,
                    page_number=1,
                    source_reference_id=source_reference_id,
                )
            )

        table_rows = [[cell for cell in row_values] for _, row_values in non_empty_rows]
        tables = [
            {
                "table_id": f"{self.parser_name}-table-1",
                "page_number": 1,
                "sheet_name": None,
                "rows": table_rows,
                "confidence": None,
                "bounding_box": None,
                "source_reference_id": None,
            }
        ]

        output = build_parser_output(
            document_id=document_id,
            processing_run_id=processing_run_id,
            parser_name=self.parser_name,
            status="parsed",
            pages=[{"page_number": 1, "text": raw_text}],
            text_blocks=text_blocks,
            tables=tables,
            source_references=source_references,
            warnings=warnings,
        )
        if delimiter != ",":
            output["delimiter"] = delimiter  # the layout reader reads "1.234" as a thousand in a semicolon file
        return output
