"""Build the fictional refrigerant set (a contractor's service invoice as a PDF, a leak log as CSV, a
maintenance log in ounces as XLSX) for ``ai_first_compare``, outside the repository.

    python -m backend.tools.accuracy.refrigerant_set ~/sustentra-refrigerant

writes ``~/sustentra-refrigerant/documents/*`` (PDF, CSV and XLSX files laid out from
``backend/tests/data/refrigerant_set/documents.json``) and ``~/sustentra-refrigerant/key.csv`` (the answer key, copied
from ``backend/tests/data/refrigerant_set/key.csv``). Every company, unit and number in it is made up. Then:

    python -m backend.tools.accuracy.ai_first_compare ~/sustentra-refrigerant/documents ~/sustentra-refrigerant/key.csv \\
        --out ~/sustentra-refrigerant/free               # free: the rules only, prints the plan and the cost estimate
    python -m backend.tools.accuracy.ai_first_compare ~/sustentra-refrigerant/documents ~/sustentra-refrigerant/key.csv \\
        --out ~/sustentra-refrigerant/paid --max-usd 3 --allow-paid-calls --save-replies ~/sustentra-refrigerant/replies
    python -m backend.tools.accuracy.ai_first_compare ... --replay ~/sustentra-refrigerant/replies   # free re-run

The key's document_type column is ``refrigerant``. A row is one service line of one piece of equipment: ``service_date``,
``equipment_id`` and ``refrigerant_type`` (the gas, scored by the name the rules give it: R-22 is HCFC-22), the gas
``refrigerant_added`` and ``refrigerant_recovered`` as printed, in ``unit`` (ounces are compared as the pounds the rules
store)."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from backend.tools.accuracy.fleet_fuel_set import write_pdf
from backend.tools.accuracy.other_fuels_set import write_csv, write_xlsx

DATA = Path(__file__).resolve().parents[2] / "tests" / "data" / "refrigerant_set"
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
    parser = argparse.ArgumentParser(prog="python -m backend.tools.accuracy.refrigerant_set", description=__doc__,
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
