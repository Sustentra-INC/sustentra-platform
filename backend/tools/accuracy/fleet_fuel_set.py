"""Build the fictional fleet fuel set (fuel card statements, fuel logs as CSV and XLSX, a pump receipt) for
``ai_first_compare``, outside the repository.

    python -m backend.tools.accuracy.fleet_fuel_set ~/sustentra-fleet-fuel

writes ``~/sustentra-fleet-fuel/documents/*`` (PDF, CSV and XLSX files laid out from
``backend/tests/data/fleet_fuel_set/documents.json``) and ``~/sustentra-fleet-fuel/key.csv`` (the answer key, copied
from ``backend/tests/data/fleet_fuel_set/key.csv``). Every company, vehicle and number in it is made up. Then:

    python -m backend.tools.accuracy.ai_first_compare ~/sustentra-fleet-fuel/documents ~/sustentra-fleet-fuel/key.csv \\
        --out ~/sustentra-fleet-fuel/free               # free: the rules only, prints the plan and the cost estimate
    python -m backend.tools.accuracy.ai_first_compare ~/sustentra-fleet-fuel/documents ~/sustentra-fleet-fuel/key.csv \\
        --out ~/sustentra-fleet-fuel/paid --max-usd 3 --allow-paid-calls --save-replies ~/sustentra-fleet-fuel/replies
    python -m backend.tools.accuracy.ai_first_compare ... --replay ~/sustentra-fleet-fuel/replies   # free re-run

The key's document_type column is ``fleet_fuel``. A row is one purchase: ``transaction_date`` and
``vehicle_or_equipment_id`` take the place of a period, and ``fuel_type`` is the fuel as the rules store it (``b20`` for
a B20 blend). Documents have several rows on one day, some with the same vehicle and the same quantity: the harness pairs
those in order (see ``ai_first_compare``).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from backend.tools.accuracy.other_fuels_set import LINE, MARGIN, PAGE_HEIGHT, PAGE_WIDTH, write_csv, write_xlsx

DATA = Path(__file__).resolve().parents[2] / "tests" / "data" / "fleet_fuel_set"


def write_pdf(path: Path, lines: list[list[str]]) -> None:
    """One page: a one-cell line is written whole; a table row spreads its cells over the page width (a card statement
    has seven columns)."""

    import fitz  # PyMuPDF

    width = max(len(cells) for cells in lines)
    column = (PAGE_WIDTH - 2 * MARGIN) / max(width, 1)
    doc = fitz.open()
    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    y = MARGIN
    for cells in lines:
        for index, cell in enumerate(cells):
            if cell:
                page.insert_text((MARGIN + index * column if len(cells) > 1 else MARGIN, y), cell, fontsize=8)
        y += LINE
    doc.save(str(path))
    doc.close()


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
    parser = argparse.ArgumentParser(prog="python -m backend.tools.accuracy.fleet_fuel_set", description=__doc__,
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
