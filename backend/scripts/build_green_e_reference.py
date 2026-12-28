"""Build the Green-e residual mix emission factor JSON.

Reads the table "2025 Green-e Residual Mix Emission Rates (2023 Data)" of the PDF (pages 2 and 3) and writes
``reference-data/emission-factors/green_e_residual_mix_2025.json`` with each eGRID subregion's residual mix rate (the
"Adjusted System Mix" column, lb CO2 per MWh), as printed, with the PDF page and the table row on that page. The table
gives CO2 only, so no CH4 or N2O value is written. The "Emission Rate" column is the subregion's total output rate
before Green-e sales are removed and is not used. The PDF is not committed: its sha256 is checked against the entry in
``sources.json``.

Every row is checked against the table's own method: CO2 tons x 2,000 / (net generation - voluntary RE MWh).

Needs pdfplumber.

Usage:
    python backend/scripts/build_green_e_reference.py "path/to/2025 Green-e Residual Mix Emissions Rates (2023 Data).pdf"
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
EF_DIR = REPO_ROOT / "reference-data" / "emission-factors"
OUT = EF_DIR / "green_e_residual_mix_2025.json"

DATASET = "2025 Green-e Residual Mix Emissions Rates (2023 Data)"
SOURCE_SHA256 = "109d233e8b5232f76226761d66b7cda7f822689a6cf57fe95ac0178d839c22e1"
PAGES = (2, 3)
SUBREGIONS = 27
LB_PER_SHORT_TON = 2000


def _words(cell: str | None) -> str:
    return " ".join(str(cell or "").split())


def _number(cell: str) -> float:
    return float(cell.replace(",", ""))  # "9,6019" (SRTV's voluntary RE, as printed) reads 96019


def read_rows(tables: dict[int, list[list[str | None]]]) -> list[dict[str, Any]]:
    """``tables``: PDF page -> that page's table, header row first."""

    out: list[dict[str, Any]] = []
    for page, table in tables.items():
        header = [_words(c) for c in table[0]]
        column = {name: next(i for i, text in enumerate(header) if text.startswith(start)) for name, start in (
            ("code", "eGrid Subregion"), ("tons", "CO 2 Emissions (tons)"), ("generation", "Net Generation"),
            ("voluntary", "Voluntary RE (MWh)"), ("residual", "Adjusted System Mix (lbs / MWh)"))}
        for number, cells in enumerate(table[1:], start=1):
            values = {name: _words(cells[i]) for name, i in column.items()}
            rate = _number(values["residual"])
            worked = _number(values["tons"]) * LB_PER_SHORT_TON / (
                _number(values["generation"]) - _number(values["voluntary"]))
            if abs(worked - rate) > 0.01:
                raise ValueError(f"page {page} row {number} ({values['code']}): {rate} is not {worked:.2f}.")
            out.append({"egrid_subregion": values["code"], "co2_lb_per_mwh": rate,
                        "source": {"table": f"page {page}", "row": number}})
    if len(out) != SUBREGIONS or len({r["egrid_subregion"] for r in out}) != SUBREGIONS:
        raise ValueError(f"expected {SUBREGIONS} subregions, read {len(out)}.")
    return out


def build(source: Path) -> dict[str, Any]:
    import pdfplumber  # only this script needs it

    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != SOURCE_SHA256:
        raise ValueError(f"{source.name}: sha256 {digest} is not the Green-e residual mix PDF's ({SOURCE_SHA256}).")
    with pdfplumber.open(source) as pdf:
        tables = {page: pdf.pages[page - 1].extract_tables()[0] for page in PAGES}
    return {
        "dataset": DATASET,
        "source_file": source.name,
        "source_sha256": digest,
        "sheet": "2025 Green-e Residual Mix Emission Rates (2023 Data), pages 2 and 3",
        "gwp_set": None,
        "units": {"electricity_residual": "lb CO2 per MWh (Adjusted System Mix, 12-month vintage); CH4 and N2O not given"},
        "stationary_combustion": [], "mobile_co2": [], "mobile_on_road_gasoline": [], "mobile_on_road_other": [],
        "mobile_non_road": [], "electricity": [],
        "electricity_residual": read_rows(tables),
        "steam_heat": [], "gwp": [], "gwp_refrigerant_blends": [],
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print('usage: python backend/scripts/build_green_e_reference.py "path/to/the.pdf"', file=sys.stderr)
        return 2
    data = build(Path(argv[1]))
    OUT.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT.name}: {len(data['electricity_residual'])} subregions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
