"""Made-up fuel documents in many layouts, each with what the readers must read from it (quantity, unit, fuel).

``fixtures/reading_layouts.json`` holds one layout a line: its name, its rows (a string is one line of text, a list
is the cells of one row), and per reading what is expected. A reading is "<format>" or "<format> mobile". In what is
expected, records are separated by "; ", "-" is a figure or unit left to the reviewer, "+" marks a row only the second
reading finds (it waits for a person), and "held: <reason>" a document the reader does not read.

Every company, person and number in it is invented. To add a layout, add its line and run this file with
``LAYOUTS_WRITE=1``, then read the diff: only a change that is meant may stay.
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Any

import pymupdf
import pytest

from backend.app.services import mobile_combustion_extractor as mobile
from backend.app.services import stationary_combustion_extractor as stationary
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService

FILE = Path(__file__).parents[1] / "fixtures" / "reading_layouts.json"
LAYOUTS: list[dict[str, Any]] = [json.loads(line) for line in FILE.read_text().splitlines() if line]
READERS = {"": (stationary.StationaryCombustionExtractor, stationary.CANONICAL_TYPE_ID),
           "mobile": (mobile.MobileCombustionExtractor, mobile.CANONICAL_TYPE_ID)}


def _csv(path: Path, rows: list[Any]) -> None:
    with path.open("w", newline="") as out:
        csv.writer(out).writerows([row] if isinstance(row, str) else row for row in rows)


def _pdf(path: Path, rows: list[Any]) -> None:
    document = pymupdf.open()
    page, y = document.new_page(), 50
    for row in rows:
        cells = [row] if isinstance(row, str) else row
        if y > 780:
            page, y = document.new_page(), 50
        for at, cell in enumerate(cells):
            if cell not in (None, ""):
                page.insert_text((40 + at * 520 / max(len(cells), 1), y), str(cell), fontsize=9)
        y += 17
    document.save(path)


def _said(outcome: Any) -> str:
    if outcome.halt_reason:
        return f"held: {outcome.halt_reason['code']}"
    records: dict[Any, dict[str, dict[str, Any]]] = {}
    for c in outcome.candidates:
        records.setdefault(c.get("record_index"), {})[c["field_name"]] = c
    out = []
    for fields in records.values():
        quantity = fields.get("activity_quantity", {})
        number = quantity.get("normalized_value")
        unit = fields.get("activity_unit", {}).get("normalized_value") or quantity.get("unit")
        fuel = fields.get("fuel_type", {}).get("normalized_value")
        later = "+" if "found_on_second_read" in quantity.get("validation_flags", []) else ""
        out.append(f"{'-' if number is None else format(number, 'g')} {unit or '-'} {fuel or '-'}{later}")
    return "; ".join(out)


def _read(folder: Path, name: str, rows: list[Any], reading: str) -> str:
    kind, _, reader = reading.partition(" ")
    path = folder / f"{name}.{kind}"
    if not path.exists():
        (_csv if kind == "csv" else _pdf)(path, rows)
    parsed = ParserService().parse_document(path, document_id="D", processing_run_id="R")
    extractor, type_id = READERS[reader]
    targets = ExtractionTargetService().get_targets_for_canonical_type(type_id)
    return _said(extractor().extract(parsed, targets, "E"))


def test_there_are_enough_layouts() -> None:
    assert sum(len(layout["reads"]) for layout in LAYOUTS) >= 200
    assert len({layout["name"] for layout in LAYOUTS}) == len(LAYOUTS)


@pytest.mark.parametrize("layout", LAYOUTS, ids=[layout["name"] for layout in LAYOUTS])
def test_layout(tmp_path: Path, layout: dict[str, Any]) -> None:
    got = {reading: _read(tmp_path, layout["name"], layout["rows"], reading) for reading in layout["reads"]}
    if os.environ.get("LAYOUTS_WRITE"):
        layout["reads"] = got
        FILE.write_text("".join(json.dumps(each, ensure_ascii=False) + "\n" for each in LAYOUTS))
    assert got == layout["reads"]
