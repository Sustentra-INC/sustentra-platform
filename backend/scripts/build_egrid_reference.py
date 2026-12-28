"""Build the eGRID2023 electricity emission factor JSON.

Reads sheet ``SRL23`` of EPA's eGRID2023 workbook (row 1: long headers, row 2: column codes, then one row per eGRID
subregion) and writes ``reference-data/emission-factors/egrid_2023_subregions.json`` with each subregion's annual total
output emission rates (CO2, CH4 and N2O in lb per MWh), as published, and the Excel row each was read from. Columns are
found by their code, never by position. The workbook (21 MB) is not committed: its sha256 is checked against the entry
in ``sources.json``.

The workbook's subregion sheet holds no US average, grid loss, fuel or vehicle factors, so those lists are empty.

Usage:
    python backend/scripts/build_egrid_reference.py path/to/eGRID2023.xlsx
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

REPO_ROOT = Path(__file__).resolve().parents[2]
EF_DIR = REPO_ROOT / "reference-data" / "emission-factors"
OUT = EF_DIR / "egrid_2023_subregions.json"

DATASET = "eGRID2023"
SHEET = "SRL23"
SOURCE_SHA256 = "895cd81dd8662406189ad8adf5a2578dcb362cdb5cff7cca81b10ee6bd2447c6"
CODE, NAME = "SUBRGN", "SRNAME"
# JSON key -> the column code of the total output emission rate (lb/MWh)
RATES = {"co2_lb_per_mwh": "SRCO2RTA", "ch4_lb_per_mwh": "SRCH4RTA", "n2o_lb_per_mwh": "SRN2ORTA"}


def read_subregions(rows: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
    """One entry per data row of the sheet; ``rows[0]`` is Excel row 1."""

    column = {code: index for index, code in enumerate(rows[1]) if code}
    missing = [c for c in (CODE, NAME, *RATES.values()) if c not in column]
    if missing:
        raise ValueError(f"{SHEET}: no column coded {', '.join(missing)} in row 2.")
    out: list[dict[str, Any]] = []
    for number, cells in enumerate(rows[2:], start=3):
        code = cells[column[CODE]]
        if not code:
            continue
        rates = {key: cells[column[source]] for key, source in RATES.items()}
        bad = [key for key, value in rates.items() if isinstance(value, bool) or not isinstance(value, (int, float))]
        if bad:
            raise ValueError(f"{SHEET} row {number} ({code}): not a number: {', '.join(bad)}.")
        out.append({"egrid_subregion": str(code), "name": str(cells[column[NAME]]), "total_output": rates,
                    "source": {"table": f"sheet {SHEET}", "row": number}})
    return out


def build(source: Path) -> dict[str, Any]:
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != SOURCE_SHA256:
        raise ValueError(f"{source.name}: sha256 {digest} is not the eGRID2023 workbook's ({SOURCE_SHA256}).")
    book = load_workbook(source, read_only=True, data_only=True)
    try:
        rows = list(book[SHEET].iter_rows(values_only=True))
    finally:
        book.close()
    return {
        "dataset": DATASET,
        "source_file": source.name,
        "source_sha256": digest,
        "sheet": SHEET,
        "electricity_table": f"sheet {SHEET}",
        "gwp_set": None,
        "units": {"electricity": "lb per MWh (eGRID2023 subregion annual total output emission rates)"},
        "stationary_combustion": [], "mobile_co2": [], "mobile_on_road_gasoline": [], "mobile_on_road_other": [],
        "mobile_non_road": [],
        "electricity": read_subregions(rows),
        "steam_heat": [], "gwp": [], "gwp_refrigerant_blends": [],
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python backend/scripts/build_egrid_reference.py path/to/eGRID2023.xlsx", file=sys.stderr)
        return 2
    data = build(Path(argv[1]))
    OUT.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT.name}: {len(data['electricity'])} subregions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
