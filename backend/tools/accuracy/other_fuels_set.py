"""Build the fictional other-fuels set (propane, diesel, heating oil, kerosene: delivery tickets, invoices, fuel tables)
for ``ai_first_compare``, outside the repository.

    python -m backend.tools.accuracy.other_fuels_set ~/sustentra-other-fuels

writes ``~/sustentra-other-fuels/documents/*`` (PDF, CSV and XLSX files laid out from
``backend/tests/data/other_fuels_set/documents.json``) and ``~/sustentra-other-fuels/key.csv`` (the answer key, copied
from ``backend/tests/data/other_fuels_set/key.csv``). Every company, address and number in it is made up. Then:

    python -m backend.tools.accuracy.ai_first_compare ~/sustentra-other-fuels/documents ~/sustentra-other-fuels/key.csv \\
        --out ~/sustentra-other-fuels/free               # free: the rules only, prints the plan and the cost estimate
    python -m backend.tools.accuracy.ai_first_compare ~/sustentra-other-fuels/documents ~/sustentra-other-fuels/key.csv \\
        --out ~/sustentra-other-fuels/paid --max-usd 3 --allow-paid-calls --save-replies ~/sustentra-other-fuels/replies
    python -m backend.tools.accuracy.ai_first_compare ... --replay ~/sustentra-other-fuels/replies   # free re-run

The key's document_type column is ``other_fuels``. A row whose notes start ``HOLD:`` means the right outcome is that
the document is held, not read.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[2] / "tests" / "data" / "other_fuels_set"
PAGE_WIDTH, PAGE_HEIGHT, MARGIN, COLUMN, LINE = 612, 792, 50, 130, 18


def write_pdf(path: Path, lines: list[list[str]]) -> None:
    """One page: a one-cell line is written whole, a table row puts each cell in its own column."""

    import fitz  # PyMuPDF

    doc = fitz.open()
    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    y = MARGIN
    for cells in lines:
        for column, cell in enumerate(cells):
            if cell:
                page.insert_text((MARGIN + column * COLUMN if len(cells) > 1 else MARGIN, y), cell, fontsize=10)
        y += LINE
    doc.save(str(path))
    doc.close()


def write_csv(path: Path, lines: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(lines)


def write_xlsx(path: Path, lines: list[list[str]]) -> None:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Fuel"
    for row in lines:
        sheet.append([_cell(c) for c in row])
    book.save(str(path))


def _cell(text: str) -> Any:
    try:
        return float(text.replace(",", "")) if text.replace(",", "").replace(".", "", 1).isdigit() else text
    except ValueError:
        return text


WRITERS = {"pdf": write_pdf, "csv": write_csv, "xlsx": write_xlsx}


def build(out: Path) -> list[str]:
    """Write the set into ``out`` (``documents/`` and ``key.csv``); returns the file names."""

    spec = json.loads((DATA / "documents.json").read_text(encoding="utf-8"))
    folder = out / "documents"
    folder.mkdir(parents=True, exist_ok=True)
    names = []
    for document in spec["documents"]:
        name = str(document["file"])
        WRITERS[name.rsplit(".", 1)[-1]](folder / name, document["lines"])
        names.append(name)
    shutil.copyfile(DATA / "key.csv", out / "key.csv")
    return names


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.tools.accuracy.other_fuels_set", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="the folder to write (outside the repository)")
    args = parser.parse_args(argv)
    from backend.tools.accuracy.cli import refuse_inside_repo

    out = args.out.expanduser()
    refuse_inside_repo(out, "the output folder")
    names = build(out)
    print(f"wrote {len(names)} fictional documents to {out / 'documents'} and the answer key {out / 'key.csv'}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
