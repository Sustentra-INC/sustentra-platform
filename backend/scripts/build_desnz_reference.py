"""Build the UK Government (DESNZ) 2026 conversion factor JSON, values as published.

Reads "2026 Government GHG Conversion Factors for Company Reporting.xlsx" and writes
``reference-data/emission-factors/desnz_ghg_conversion_2026.json``: the Scope 1 fuel and vehicle tables and the Scope 2
electricity, heat and steam tables (the Scope 1 "Refrigerant & other" sheet is left out), transmission and distribution
(Scope 3), and "Bioenergy" and "Outside of scopes" (biogenic), those two on net calorific value. Every factor is kg CO2e:
the total, and kg CO2e of CO2, CH4 and N2O, on the
publication's AR5 GWPs. Nothing is converted and AR5 is not backed out. An empty cell is null.

This is NOT the shape ``EmissionFactorReference`` reads (that one holds the mass of each gas), so no calculation uses
the file and the source stays ``available: false`` in ``sources.json``. The workbook is not committed: its sha256 is
checked against the entry there.

Columns are found by their header text, rows by the "Activity" header above them. Needs openpyxl.

Usage:
    python backend/scripts/build_desnz_reference.py "path/to/2026 Government GHG Conversion Factors ....xlsx"
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
EF_DIR = REPO_ROOT / "reference-data" / "emission-factors"
OUT = EF_DIR / "desnz_ghg_conversion_2026.json"

DATASET = "UK Government GHG Conversion Factors for Company Reporting 2026"
SOURCE_SHA256 = "b5c4f2f86cdc74707337b2fb013b44ded189a1b528f5e29ea99856ba65ae0205"
SHEETS = ("Fuels", "Bioenergy", "Passenger vehicles", "Delivery vehicles", "UK electricity", "UK electricity for EVs",
          "Heat and steam", "Transmission and distribution", "Outside of scopes")
# Header text -> key. "kg CO2e" is the total of the three gases.
VALUE_COLUMNS = {
    "kg CO2e": "kg_co2e",
    "kg CO2e of CO2 per unit": "kg_co2e_of_co2",
    "kg CO2e of CH4 per unit": "kg_co2e_of_ch4",
    "kg CO2e of N2O per unit": "kg_co2e_of_n2o",
}


def _text(cell: Any) -> str:
    return " ".join(str(cell).split()) if cell is not None else ""


def read_sheet(sheet: str, rows: Iterable[Sequence[Any]]) -> list[dict[str, Any]]:
    """``rows``: the sheet's cell values from row 1. One entry per published row and column group (vehicle tables give
    one group per fuel or load). A blank label continues the one above, within its table."""

    out: list[dict[str, Any]] = []
    labels: list[str] = []
    groups: list[tuple[str | None, dict[str, int]]] = []
    carried: list[str] = []
    above: list[str] = []
    for number, cells in enumerate(rows, start=1):
        texts = [_text(c) for c in cells]
        if "Activity" in texts:  # a table's header row
            first = next(i for i, t in enumerate(texts) if t in VALUE_COLUMNS)
            start = texts.index("Activity")
            labels = texts[start:first]
            groups = []
            for i in range(first, len(texts)):
                if texts[i] not in VALUE_COLUMNS:
                    continue
                if not groups or texts[i] in groups[-1][1]:
                    groups.append((above[i] if i < len(above) and above[i] else None, {}))
                groups[-1][1][texts[i]] = i
            offset, carried = start, [""] * len(labels)
        elif texts and "FAQs" in texts:
            labels = []
        elif labels:
            unit_at = offset + labels.index("Unit")
            if unit_at >= len(texts) or not texts[unit_at]:
                above = texts
                continue
            for i, name in enumerate(labels):
                label = texts[offset + i]
                if label:
                    if label != carried[i]:  # a new activity or fuel: what was under the old one does not carry on
                        carried[i + 1:] = [""] * (len(labels) - i - 1)
                    carried[i] = label
            named = {name.lower(): carried[i] for i, name in enumerate(labels)}
            for group, columns in groups:
                values = {key: cells[at] if at < len(cells) else None for header, key in VALUE_COLUMNS.items()
                          if (at := columns.get(header)) is not None}
                for key, value in values.items():
                    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
                        raise ValueError(f"{sheet} row {number}: {key} is not a number: {value!r}.")
                if all(v is None for v in values.values()):
                    continue  # nothing published for this row and group: no entry, never 0
                entry = {**named, "factors": values, "source": {"table": f"sheet {sheet}", "row": number}}
                if group:
                    entry["column_group"] = group
                out.append(entry)
        above = texts
    return out


def build(source: Path) -> dict[str, Any]:
    import openpyxl  # only this script needs it

    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != SOURCE_SHA256:
        raise ValueError(f"{source.name}: sha256 {digest} is not the DESNZ 2026 workbook's ({SOURCE_SHA256}).")
    workbook = openpyxl.load_workbook(source, read_only=True, data_only=True)
    tables = {sheet: read_sheet(sheet, workbook[sheet].iter_rows(values_only=True)) for sheet in SHEETS}
    if empty := [sheet for sheet, rows in tables.items() if not rows]:
        raise ValueError(f"no factor read from {empty}.")
    return {
        "dataset": DATASET,
        "source_file": source.name,
        "source_sha256": digest,
        "gwp_set": "AR5",
        "units": "kg CO2e per unit of activity, as published (of CO2, CH4 and N2O: CO2e, not mass of the gas)",
        "tables": tables,
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print('usage: python backend/scripts/build_desnz_reference.py "path/to/the.xlsx"', file=sys.stderr)
        return 2
    data = build(Path(argv[1]))
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.name}: " + ", ".join(f"{k} {len(v)}" for k, v in data["tables"].items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
