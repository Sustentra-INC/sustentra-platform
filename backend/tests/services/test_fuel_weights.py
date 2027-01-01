"""PRO-189: weights of solid fuels and cylinders (made-up data)."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pymupdf
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import CANONICAL_TYPE_ID, StationaryCombustionExtractor


def _quantities(parsed: dict) -> list[tuple]:
    out = StationaryCombustionExtractor().extract(
        parsed, ExtractionTargetService().get_targets_for_canonical_type(CANONICAL_TYPE_ID), "EV")
    records: dict[int, tuple] = {}
    for c in out.candidates:
        if c["field_name"] == "activity_quantity":
            records[c["record_index"]] = (c["normalized_value"], c.get("unit"))
    return list(records.values())


def _sheet(tmp_path: Path, rows: list[list]) -> list[tuple]:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "weights.xlsx"
    book.save(path)
    return _quantities(ParserService().parse_document(str(path), "D", "R"))


def _page(tmp_path: Path, line: str) -> list[tuple]:
    document = pymupdf.open()
    page = document.new_page()
    for i, text in enumerate(["Made Up Coal Co", "Delivery ticket 5", "Date: 2024-01-05", "Product: Bituminous coal", line]):
        page.insert_text((50, 50 + 16 * i), text, fontsize=9)
    path = tmp_path / "ticket.pdf"
    document.save(path)
    return _quantities(ParserService().parse_document(str(path), "D", "R"))


def _cylinders(tmp_path: Path, headers: list[str], *values: list) -> list[tuple]:
    return _sheet(tmp_path, [["Made up propane cylinder deliveries"], ["Date", "Fuel", *headers],
                             *[[f"2024-0{i}-05", "Propane", *v] for i, v in enumerate(values, 1)]])


@pytest.mark.parametrize("headers", [["Cylinders", "Weight (lbs)"], ["Cylinders delivered", "Weight (lbs)"],
                                     ["Quantity", "Weight (lbs)"], ["Cylinders", "Pounds"]])
def test_the_weight_is_the_quantity_not_the_cylinder_count(tmp_path: Path, headers: list[str]) -> None:
    assert _cylinders(tmp_path, headers, [6, 198], [4, 132]) == [(198, "lb"), (132, "lb")]


@pytest.mark.parametrize("headers", [["Cylinders delivered"], ["Cylinder count"], ["No. of cylinders"],
                                     ["Cylinder size (lb)", "Cylinders"]])
def test_with_only_a_count_the_quantity_is_empty(tmp_path: Path, headers: list[str]) -> None:
    values = [[33, 6][-len(headers):], [20, 4][-len(headers):]]
    assert _cylinders(tmp_path, headers, *values) == [(None, None), (None, None)]


def test_of_gross_tare_and_net_the_net_is_the_quantity_and_the_total_is_no_record(tmp_path: Path) -> None:
    rows = [["Date", "Fuel", "Gross weight (tons)", "Tare weight (tons)", "Net weight (tons)"],
            ["2024-01-05", "Coal", 40, 15, 25], ["2024-01-09", "Coal", 41, 15, 26], ["January total", "", 81, 30, 51]]
    assert _sheet(tmp_path, rows) == [(25, "short_ton"), (26, "short_ton")]


@pytest.mark.parametrize("header", ["Tons", "Quantity (tons)", "Net weight (tons)"])
def test_a_bare_ton_on_a_metric_document_is_held_for_a_person(tmp_path: Path, header: str) -> None:
    rows = [["Coal receipts, all weights in metric tonnes"], ["Date", "Fuel", header], ["2024-01-05", "Coal", 25],
            ["2024-01-09", "Coal", 26]]
    assert _sheet(tmp_path, rows) == [(25.0, "short_ton"), (26.0, "short_ton")]  # flagged: see test_reader_warnings


@pytest.mark.parametrize(("line", "expected"), [
    ("Net weight: 24.6 metric tons", (24.6, "metric_ton")), ("Net weight (MT): 24.6", (24.6, "metric_ton")),
    ("Net weight (short tons): 24.6", (24.6, "short_ton")), ("Net tons: 24.6", (24.6, "short_ton")),
    ("Net tons: 24.6 MT", (24.6, "metric_ton")), ("Net weight: 49,200 lb", (49200, "lb")),
    ("Net weight: 24.6 tons (metric)", (24.6, None)), ("Net weight: 24.6 long tons", (24.6, None)),
    ("Gross weight: 40.0 tons", (None, None)),
])
def test_the_net_weight_on_a_text_line(tmp_path: Path, line: str, expected: tuple) -> None:
    assert _page(tmp_path, line) == [expected]


def test_of_as_received_and_dry_the_as_received_weight_is_read(tmp_path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page()
    for i, text in enumerate(["Made Up Coal Co", "Coal analysis", "Date: 2024-01-05",
                              "Net weight (dry basis): 22.5 short tons", "Net weight (as received): 25.0 short tons"]):
        page.insert_text((50, 50 + 16 * i), text, fontsize=9)
    path = tmp_path / "lab.pdf"
    document.save(path)
    assert _quantities(ParserService().parse_document(str(path), "D", "R")) == [(25, "short_ton")]
