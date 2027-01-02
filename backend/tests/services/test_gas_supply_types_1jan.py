"""PRO-188 and PRO-189 from real layouts (made-up data): gas sheets and supply invoices are stationary fuel, a cylinder
invoice reads the weight, and a ship date is read."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf
import pytest

from backend.app.services import stationary_combustion_extractor as stationary
from backend.app.services.classification_service import ClassificationService
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService


def _pdf(tmp_path: Path, lines: list[tuple[str, ...]]) -> dict[str, Any]:
    document = pymupdf.open()
    page = document.new_page()
    for i, cells in enumerate(lines):
        for j, text in enumerate(cells):
            page.insert_text((50 + 110 * j, 50 + 18 * i), text, fontsize=9)
    path = tmp_path / "doc.pdf"
    document.save(path)
    return ParserService().parse_document(path, document_id="D", processing_run_id="R")


def _type(parsed: dict[str, Any]) -> str | None:
    return ClassificationService().classify({"document_id": "D", "engagement_id": "E", "file_name": "doc.pdf",
                                             "parser_output": parsed})["primary_canonical_type_id"]


def _read(parsed: dict[str, Any]) -> list[tuple[Any, Any, Any]]:
    targets = ExtractionTargetService().get_targets_for_canonical_type(stationary.CANONICAL_TYPE_ID)
    outcome = stationary.StationaryCombustionExtractor().extract(parsed, targets, "E")
    by_record: dict[Any, dict[str, Any]] = {}
    for c in outcome.candidates:
        by_record.setdefault(c.get("record_index"), {})[c["field_name"]] = c
    return [(v["activity_quantity"]["normalized_value"], v["activity_quantity"].get("unit"),
             v["service_period_start"]["normalized_value"]) for v in by_record.values()]


SUPPLY = [("NATURAL GAS SUPPLY INVOICE 44",), ("Service period: 08/01/2025 - 08/31/2025",),
          ("Commodity", "Volume (MMBtu)", "Price", "Amount"), ("Natural gas", "620", "$3.10", "$1,922.00"),
          ("Total 620 MMBtu",)]


def test_a_gas_supply_invoice_in_mmbtu_is_stationary_fuel(tmp_path: Path) -> None:
    assert _type(_pdf(tmp_path, SUPPLY)) == stationary.CANONICAL_TYPE_ID


def test_a_gas_usage_sheet_with_no_charge_words_is_stationary_fuel(tmp_path: Path) -> None:
    lines = [("Made Up Plant natural gas usage 2025",), ("Month", "Start date", "End date", "Usage (therms)"),
             ("January", "01/01/2025", "01/31/2025", "1010")]
    assert _type(_pdf(tmp_path, lines)) == stationary.CANONICAL_TYPE_ID


@pytest.mark.parametrize("line", ["Electricity generated from natural gas", "Vehicle fleet log", "CNG dispensed",
                                  "Purchased steam", "CO2 emissions"])
def test_other_words_leave_the_type_to_the_other_cues(tmp_path: Path, line: str) -> None:
    text = " ".join(" ".join(cells) for cells in [*SUPPLY, (line,)]).lower()
    assert ClassificationService._reads_as_fuel_log(text) is None


def test_a_cylinder_invoice_reads_the_weight_not_the_count(tmp_path: Path) -> None:
    lines = [("Made Up Propane Supply",), ("Delivery date 06/12/2025",),
             ("Item", "Qty", "Weight (lb)", "Price", "Amount"),
             ("Propane cylinder 33 lb", "20", "660", "$31.50", "$630.00"), ("Total $630.00",)]
    assert _read(_pdf(tmp_path, lines)) == [(660, "lb", "2025-06-12")]


def test_a_ship_date_column_is_the_lines_date(tmp_path: Path) -> None:
    lines = [("Made Up Fuels",), ("Invoice date 07/22/2025",),
             ("Product", "Ship date", "Short tons", "Price/ton", "Amount"),
             ("Petroleum coke", "07/21/2025", "24.50", "$142.00", "$3,479.00")]
    assert _read(_pdf(tmp_path, lines)) == [(24.5, "short_ton", "2025-07-21")]
