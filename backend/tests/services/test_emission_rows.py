"""Gas masses of an emissions inventory are never fuel: a company workbook typed as a fuel document gave records such
as "0.9781 kg of natural gas at facility CH4". Fuels really measured by mass are still read."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import (
    CANONICAL_TYPE_ID,
    StationaryCombustionExtractor,
    _is_gas_name,
    _not_usage_header,
)

MONTHS = [f"2024-{month:02d}-01" for month in range(1, 13)]


def _read(tmp_path: Path, rows: list[list[Any]]) -> list[dict[str, Any]]:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "inventory.xlsx"
    book.save(path)
    targets = ExtractionTargetService().get_targets_for_canonical_type(CANONICAL_TYPE_ID)
    outcome = StationaryCombustionExtractor().extract(ParserService().parse_document(path, "D", "R"), targets, "EV")
    records: dict[Any, dict[str, Any]] = {}
    for candidate in outcome.candidates:
        records.setdefault(candidate["record_index"], {})[candidate["field_name"]] = candidate["normalized_value"]
        if candidate["field_name"] == "activity_quantity":
            records[candidate["record_index"]]["unit"] = candidate.get("unit")
    return list(records.values())


@pytest.mark.parametrize("rows", [
    [["Natural gas combustion"], ["Month", "CO2 (kg)", "CH4 (kg)", "N2O (kg)", "CO2e (kg)"]]
    + [[m, 5300.1, 0.9781, 0.0978, 5330.2] for m in MONTHS],
    [["Natural gas"], ["Month", "Carbon dioxide (metric tons)", "Methane (kg)", "Nitrous oxide (kg)", "GHG emissions (t)"]]
    + [[m, 5.3, 0.9781, 0.0978, 5.4] for m in MONTHS],
    [["Natural gas"], ["Month", "CO₂ (t)", "CH₄ (kg)", "N₂O (kg)", "CO2 equivalent"]] + [[m, 5.3, 1, 1, 6] for m in MONTHS],
    [["Natural gas emissions"], ["Gas", "Mass (kg)"], ["CO2", 5300], ["CH4", 0.9781], ["N2O", 0.0978], ["CO2e", 5330]],
    [["Natural gas"], ["Gas", "North (kg)", "South (kg)"], ["CO2", 5300, 4200], ["CH4", 0.9781, 0.5]],
    [["Natural gas"], ["Facility", "CO2 kg", "CH4 kg", "N2O kg"], ["Plant A", 5300, 0.9781, 0.09]],
])
def test_gas_masses_are_not_fuel(tmp_path: Path, rows: list[list[Any]]) -> None:
    records = _read(tmp_path, rows)
    assert all(r.get("activity_quantity") is None for r in records)
    assert not any(_is_gas_name(str(r.get("facility_name") or "")) for r in records)


def test_the_fuel_column_beside_the_gas_columns_is_still_read(tmp_path: Path) -> None:
    records = _read(tmp_path, [["Month", "Natural gas (therms)", "CO2 (kg)", "CH4 (kg)", "N2O (kg)"]]
                    + [[m, 1000, 5300.1, 0.9781, 0.0978] for m in MONTHS])
    assert [r["activity_quantity"] for r in records] == [100] * 12  # MMBtu
    assert all(r.get("facility_name") is None for r in records)


@pytest.mark.parametrize(("rows", "quantity", "unit"), [
    ([["Month", "Coal (short tons)", "CO2 (short tons)"]] + [[m, 12.5, 29.1] for m in MONTHS[:3]], 12.5, "short_ton"),
    ([["Date", "Propane (lbs)", "Site"]] + [[m, 420, "CO2 Recovery Plant"] for m in MONTHS[:3]], 420, "lb"),
    ([["Month", "Wood pellets (metric tons)"]] + [[m, 3.5] for m in MONTHS[:3]], 3.5, "metric_ton"),
    ([["Month", "Fuel", "Quantity", "Unit"]] + [[m, "Coal", 800, "kg"] for m in MONTHS[:3]], 800, "kg"),
])
def test_fuels_measured_by_mass_are_read(tmp_path: Path, rows: list[list[Any]], quantity: float, unit: str) -> None:
    records = _read(tmp_path, rows)
    assert [(r["activity_quantity"], r["unit"]) for r in records] == [(quantity, unit)] * 3


@pytest.mark.parametrize(("header", "gas"), [
    ("co2 (kg)", True), ("ch4", True), ("total emissions (t)", True), ("methane (kg)", True),
    ("methane (scf)", False), ("biomethane (kg)", False), ("coal (short tons)", False),
    ("emission unit fuel (short tons)", False), ("natural gas (therms)", False), ("eco2 gallons", False),
])
def test_which_headers_are_emissions(header: str, gas: bool) -> None:
    assert _not_usage_header(header) is gas
