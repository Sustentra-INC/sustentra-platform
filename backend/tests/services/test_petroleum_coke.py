"""PRO-190: petroleum coke is a fuel of its own, never coal (made-up data)."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from backend.app.reference.emission_factor_loader import fuel_key
from backend.app.services import ai_first_extraction as ai
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.reviewed_evidence import STATIONARY_AUTO
from backend.app.services.stationary_combustion_extractor import CANONICAL_TYPE_ID, StationaryCombustionExtractor


def _fuels(tmp_path: Path, rows: list[list]) -> list[tuple]:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "kiln.xlsx"
    book.save(path)
    parsed = ParserService().parse_document(str(path), "D", "R")
    out = StationaryCombustionExtractor().extract(
        parsed, ExtractionTargetService().get_targets_for_canonical_type(CANONICAL_TYPE_ID), "EV")
    records: dict[int, dict] = {}
    for c in out.candidates:
        records.setdefault(c["record_index"], {})[c["field_name"]] = c
    return [(r["fuel_type"]["normalized_value"], r["activity_quantity"]["normalized_value"],
             r["activity_quantity"]["unit"], "value_not_in_allowed_values" in r["fuel_type"]["validation_flags"])
            for r in records.values()]


@pytest.mark.parametrize("name", ["Petroleum coke", "PETCOKE", "Pet coke", "Pet-coke (fuel grade)"])
def test_petroleum_coke_is_read_as_itself(tmp_path: Path, name: str) -> None:
    rows = [["Red Hill Lime Works (made up) kiln fuel"], ["Date", "Fuel", "Quantity", "Unit"],
            ["2024-01-05", name, 12.5, "short tons"], ["2024-02-05", name, 13, "metric tons"]]
    assert _fuels(tmp_path, rows) == [("petroleum_coke_solid", 12.5, "short_ton", False),
                                      ("petroleum_coke_solid", 13, "metric_ton", False)]


def test_coal_stays_coal(tmp_path: Path) -> None:
    rows = [["Date", "Fuel", "Quantity (short tons)"], ["2024-01-05", "Bituminous coal", 12.5]]
    assert [f[0] for f in _fuels(tmp_path, rows)] == ["coal"]


def test_the_code_is_the_factor_tables_fuel_and_the_ai_uses_it() -> None:
    assert fuel_key(STATIONARY_AUTO["petroleum_coke_solid"]) == "petroleum_coke_solid"
    for name in ("petroleum coke", "petcoke", "pet coke"):
        assert ai._FUEL_SYNONYMS[name] == "petroleum_coke_solid"
    assert "petroleum_coke_solid" in ai.OTHER_FUELS
