"""A right figure keeps its unit and is warned about only for a reason (made-up data)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pymupdf
import pytest

from backend.app.services import stationary_combustion_extractor as stationary
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService


def _read(tmp_path: Path, rows: list[list[Any]]) -> Any:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "log.xlsx"
    book.save(path)
    targets = ExtractionTargetService().get_targets_for_canonical_type(stationary.CANONICAL_TYPE_ID)
    parsed = ParserService().parse_document(path, document_id="D", processing_run_id="R")
    return stationary.StationaryCombustionExtractor().extract(parsed, targets, "E")


def _quantities(outcome: Any) -> list[tuple[Any, Any, list[str]]]:
    return [(c["normalized_value"], c.get("unit"), c["validation_flags"]) for c in outcome.candidates
            if c["field_name"] == "activity_quantity"]


def _coal(line: str) -> list[list[Any]]:
    return [["Delivery ticket"], ["Delivery date: 2025-03-09"], ["Product: Bituminous coal"], ["Quantity: 24.1 tons"],
            [line]]


@pytest.mark.parametrize("line", ["Scale certified to 40,000 kg", "Trailer limit 36,000 kg", "Sample bag 2 kg",
                                  "Truck fuel used 40 litres", "Maximum truck payload 36,000 kg"])
def test_a_metric_figure_about_something_else_says_nothing(tmp_path: Path, line: str) -> None:
    assert _quantities(_read(tmp_path, _coal(line))) == [(24.1, "short_ton", [])]


@pytest.mark.parametrize("line", ["All weights in metric tonnes", "Weigh scale in tonnes"])
def test_metric_weights_keep_the_figure_and_hold_it(tmp_path: Path, line: str) -> None:
    assert _quantities(_read(tmp_path, _coal(line))) == [(24.1, "short_ton", ["unit_ambiguous"])]


@pytest.mark.parametrize("header", ["Imp gal", "Imperial gallons", "Gallons (UK)"])
def test_a_uk_gallon_column_is_read_with_no_unit(tmp_path: Path, header: str) -> None:
    rows = [["Generator diesel"], ["Date", header], ["2025-01-06", 100], ["2025-02-06", 120]]
    assert _quantities(_read(tmp_path, rows)) == [(100, None, ["unit_missing"]), (120, None, ["unit_missing"])]


@pytest.mark.parametrize("second", [["Tank", "Diesel gallons at year end"], ["Tank", "Propane tank size (gallons)"],
                                    ["Site", "Propane tank gallons"]])
def test_stock_and_tank_sizes_are_no_unread_rows(tmp_path: Path, second: list[str]) -> None:
    rows = [["Diesel generator log"], ["Date", "Diesel gallons"], ["2025-01-06", 31], ["2025-02-03", 12], [], second,
            ["T1", 450], ["T2", 500]]
    outcome = _read(tmp_path, rows)
    assert _quantities(outcome) == [(31, "gal", []), (12, "gal", [])] and not outcome.notes


def test_combined_in_a_buildings_name_is_no_total(tmp_path: Path) -> None:
    rows = [["Natural gas by building 2025"], ["Building", "Therms"], ["North", 100], ["South", 50],
            ["Combined Heat Plant", 150]]
    flags = [flags for *_, flags in _quantities(_read(tmp_path, rows))]
    assert len(flags) == 3 and not any(stationary.POSSIBLE_SUMMARY in f for f in flags)


def test_the_same_note_is_said_once(tmp_path: Path) -> None:
    rows = [["Diesel use"], ["Month", "Diesel gallons"], ["Jan 2025", 100], ["Feb 2025", 110], [],
            ["Month", "Propane gallons"], ["Jan 2025", 40], ["Feb 2025", 42]]
    notes = _read(tmp_path, rows).notes
    assert notes and len(notes) == len(set(notes))


def test_a_second_load_under_a_heading_of_a_pdf_table_is_said(tmp_path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page()
    lines = [("Made Up Minerals",), ("Delivery date: 2025-06-03",), ("Product: Bituminous coal",), ("Load", "Net tons"),
             ("A", "24.1"), ("B", "22.9"), ("Total", "47.0")]
    for i, cells in enumerate(lines):
        for j, text in enumerate(cells):
            page.insert_text((50 + 160 * j, 50 + 16 * i), text, fontsize=9)
    path = tmp_path / "loads.pdf"
    document.save(path)
    targets = ExtractionTargetService().get_targets_for_canonical_type(stationary.CANONICAL_TYPE_ID)
    parsed = ParserService().parse_document(path, document_id="D", processing_run_id="R")
    outcome = stationary.StationaryCombustionExtractor().extract(parsed, targets, "E")
    assert _quantities(outcome) == [(24.1, "short_ton", ["period_rows_not_read"])]
    assert "B (22.9)" in outcome.notes[0]
