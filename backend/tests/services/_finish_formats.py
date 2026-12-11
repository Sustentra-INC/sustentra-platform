"""Build one small table in every format the readers take (xlsx, csv, docx, pdf, text) and read it with the stationary reader."""

from __future__ import annotations

import csv
import tempfile
from pathlib import Path
from typing import Any

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor

TARGETS = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
FORMATS = ("xlsx", "csv", "docx", "pdf", "text")


def _parse(path: Path, kind: str) -> dict[str, Any]:
    from backend.app.adapters.parsers.csv_parser import CsvParser
    from backend.app.adapters.parsers.docx_parser import DocxParser
    from backend.app.adapters.parsers.excel_parser import ExcelParser
    from backend.app.adapters.parsers.pdf_parser import PdfParser
    from backend.app.adapters.parsers.text_parser import TextParser

    parser = {"xlsx": ExcelParser, "csv": CsvParser, "docx": DocxParser, "pdf": PdfParser, "text": TextParser}[kind]()
    return parser.parse(path, "D", "R")


def build(kind: str, grid: list[list[Any]], folder: Path) -> dict[str, Any]:
    """``grid``: every row of the document in order (a one-cell row is a title or note line)."""

    path = folder / f"doc.{'txt' if kind == 'text' else kind}"
    if kind == "xlsx":
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        for row in grid:
            ws.append(list(row))
        wb.save(path)
    elif kind == "csv":
        with open(path, "w", newline="") as fh:
            csv.writer(fh).writerows(grid)
    elif kind == "docx":
        import docx

        d = docx.Document()
        run: list[list[Any]] = []

        def flush() -> None:
            if run:
                t = d.add_table(rows=len(run), cols=max(len(r) for r in run))
                for i, r in enumerate(run):
                    for j, v in enumerate(r):
                        t.cell(i, j).text = "" if v is None else str(v)
                run.clear()

        for row in grid:
            if len([v for v in row if v not in (None, "")]) <= 1 and len(row) <= 1:
                flush()
                d.add_paragraph(str(row[0]))
            else:
                run.append(list(row))
        flush()
        d.save(path)
    elif kind == "pdf":
        import pymupdf

        d = pymupdf.open()
        page = d.new_page()
        y = 72
        for row in grid:
            for j, v in enumerate(row):
                if v not in (None, ""):
                    page.insert_text((72 + 150 * j, y), str(v), fontsize=10)
            y += 16
        d.save(path)
    else:
        path.write_text("\n".join("   ".join("" if v is None else str(v) for v in row) for row in grid) + "\n")
    return _parse(path, kind)


def read(kind: str, grid: list[list[Any]]) -> dict[str, Any]:
    """{"recs": [(quantity, fuel)], "halt": code or None} of a document built in ``kind``."""

    with tempfile.TemporaryDirectory() as tmp:
        parsed = build(kind, grid, Path(tmp))
    outcome = StationaryCombustionExtractor().extract(parsed, TARGETS, "EV-1")
    by: dict[Any, dict[str, Any]] = {}
    for c in outcome.candidates:
        by.setdefault(c["record_index"], {})[c["field_name"]] = c.get("normalized_value")
    recs = sorted((float(f["activity_quantity"]), f.get("fuel_type")) for f in by.values() if f.get("activity_quantity") is not None)
    return {"recs": recs, "halt": (outcome.halt_reason or {}).get("code")}
