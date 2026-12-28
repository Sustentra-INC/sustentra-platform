"""A district energy bill with a steam table and a natural gas table. Invented text."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.thermal_extractor import ThermalExtractor


def _read(folder: Path, lines: list[str]) -> Any:
    path = folder / "bill.csv"
    path.write_text("\n".join(lines) + "\n")
    parsed = ParserService().parse_document(path, document_id="DOC-1", processing_run_id="RUN-1")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S2-THERMAL")
    return ThermalExtractor().extract(parsed, targets, "EV-1")


STEAM = ["Harbor District Energy", "Steam", "Meter,Steam used (MMBtu),Period", "SM-4,412.5,May 2024"]
GAS = ["Natural gas", "Meter,CCF used,Therms billed", "G-9,300,311"]


def test_a_gas_table_is_never_filed_as_steam(tmp_path: Path) -> None:
    outcome = _read(tmp_path, STEAM + GAS)
    quantities = [c["normalized_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"]
    assert quantities == [412.5]
    assert any("natural gas table" in n and "311" in n for n in outcome.notes)


def test_a_steam_bill_has_no_gas_note(tmp_path: Path) -> None:
    assert not any("natural gas" in n for n in _read(tmp_path, STEAM).notes)
