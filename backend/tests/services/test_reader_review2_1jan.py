"""Second review of reader-faults-2 (made-up data): a weight is the fuel only where it can be the row's total, a ship
date only where there is no other date, each fuel column keeps its fuel, a quarter row after a blank month hides no
month, and the natural gas typing rule asks for a check."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services import stationary_combustion_extractor as stationary
from backend.app.services.classification_service import ClassificationService
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService


def _sheet(tmp_path: Path, rows: list[tuple[Any, ...]]) -> dict[str, Any]:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(list(row))
    path = tmp_path / "doc.xlsx"
    book.save(path)
    return ParserService().parse_document(path, document_id="D", processing_run_id="R")


def _read(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    targets = ExtractionTargetService().get_targets_for_canonical_type(stationary.CANONICAL_TYPE_ID)
    outcome = stationary.StationaryCombustionExtractor().extract(parsed, targets, "E")
    by_record: dict[Any, dict[str, Any]] = {}
    for c in outcome.candidates:
        by_record.setdefault(c.get("record_index"), {})[c["field_name"]] = c
    out = []
    for fields in by_record.values():
        quantity = fields["activity_quantity"]
        out.append({"q": quantity["normalized_value"], "u": quantity.get("unit"), "flags": quantity["validation_flags"],
                    "fuel": fields["fuel_type"]["normalized_value"],
                    "date": (fields.get("service_period_start") or {}).get("normalized_value")})
    return out


def _cylinders(tmp_path: Path, header: tuple[str, ...], *rows: tuple[Any, ...]) -> list[dict[str, Any]]:
    return _read(_sheet(tmp_path, [("Made Up Gas: cylinder deliveries 2025",), header, *rows]))


@pytest.mark.parametrize(("column", "name", "weights", "kept"), [
    ("Weight (lb)", "Propane cylinder 33 lb", (33, 33), 33),      # the size in the name, not a total
    ("Weight (lb)", "Propane cylinder", (33, 33), 33),            # one weight whatever the count
    ("Weight per cylinder (lb)", "Propane cylinder", (33, 33), None),
    ("Gross weight (lb)", "Propane cylinder", (1400, 700), 1400),
    ("Pallet weight (lb)", "Propane cylinders on pallet", (1600, 1600), None),
])
def test_a_weight_that_may_not_be_the_total_is_flagged(tmp_path: Path, column: str, name: str,
                                                       weights: tuple[int, int], kept: int | None) -> None:
    rows = _cylinders(tmp_path, ("Ship date", "Item", "Qty", column),
                      ("2025-01-06", name, 20, weights[0]), ("2025-02-06", name, 10, weights[1]))
    assert all("unit_ambiguous" in r["flags"] for r in rows), rows
    assert rows[0]["q"] not in (660, 20 * weights[0]), "nothing is multiplied"
    if kept is not None:
        assert rows[0]["q"] == kept, "what was read before is kept"


def test_a_total_weight_is_still_read(tmp_path: Path) -> None:
    rows = _cylinders(tmp_path, ("Ship date", "Item", "Qty", "Weight (lb)"),
                      ("2025-01-06", "Propane cylinder 33 lb", 20, 660), ("2025-02-06", "Propane cylinder 33 lb", 12, 396))
    # the heading does not say total, so the figure is read and a person clears it
    assert [(r["q"], r["u"], r["flags"]) for r in rows] == [(660, "lb", ["unit_ambiguous"]), (396, "lb", ["unit_ambiguous"])]


@pytest.mark.parametrize("header", [("Ship date", "Delivery date"), ("Delivery date", "Ship date"),
                                    ("Ship date", "Date delivered")])
def test_the_delivery_date_wins_over_the_ship_date_in_any_order(tmp_path: Path, header: tuple[str, str]) -> None:
    dates = {"Ship date": ("2024-12-30", "2025-01-30"), "Delivery date": ("2025-01-02", "2025-02-02"),
             "Date delivered": ("2025-01-02", "2025-02-02")}
    rows = _read(_sheet(tmp_path, [("Diesel deliveries",), (*header, "Diesel gallons"),
                                   *[(dates[header[0]][i], dates[header[1]][i], 100 + i) for i in (0, 1)]]))
    assert [r["date"] for r in rows] == ["2025-01-02", "2025-02-02"]


@pytest.mark.parametrize("columns", [("Petcoke (tons)", "Coal (tons)"), ("Coal (tons)", "Petcoke (tons)")])
def test_each_fuel_column_keeps_its_own_fuel(tmp_path: Path, columns: tuple[str, str]) -> None:
    rows = _read(_sheet(tmp_path, [("Petcoke use",), ("Month", *columns), ("Jan 2025", 40, 100), ("Feb 2025", 41, 110)]))
    fuels = {"Petcoke (tons)": "petroleum_coke_solid", "Coal (tons)": "coal"}
    assert sorted((r["q"], r["fuel"]) for r in rows) == sorted(
        (value, fuels[column]) for column, values in zip(columns, ((40, 41), (100, 110))) for value in values)


def test_a_quarter_row_after_a_blank_month_hides_no_month(tmp_path: Path) -> None:
    rows = _read(_sheet(tmp_path, [("Natural gas 2025",), ("Month", "Therms"), ("Jan 2025", 1200), ("Feb 2025", None),
                                   ("Mar 2025", 1100), ("Q1", 2300), ("Apr 2025", 900), ("May 2025", 800)]))
    counted = [r["q"] for r in rows if r["q"] is not None and "found_on_second_read" not in r["flags"]]
    assert counted == [120, 110, 90, 80]


def _classify(*lines: str) -> dict[str, Any]:
    return ClassificationService().classify({"document_id": "D", "engagement_id": "E", "file_name": "doc.pdf",
                                             "extracted_text": "\n".join(lines)})


def test_the_gas_rule_alone_types_the_document_and_still_asks_for_a_check() -> None:
    result = _classify("Natural gas supply invoice", "Delivered 1,245 MMBtu")
    assert result["primary_canonical_type_id"] == stationary.CANONICAL_TYPE_ID
    assert result["status"] == "low_confidence" and result["review_required"] is True


@pytest.mark.parametrize("word", ["quote", "contract", "agreement", "budget", "forecast", "vented", "flared", "sold",
                                  "produced", "feedstock", "hydrogen", "landlord", "survey"])
def test_a_paper_that_is_no_supply_is_not_typed_by_the_gas_rule(word: str) -> None:
    text = f"natural gas usage 12,000 therms {word}"
    assert ClassificationService._reads_as_fuel_log(text) is None


def test_a_ticket_with_a_load_not_read_carries_the_rows_not_read_flag(tmp_path: Path) -> None:
    rows = _read(_sheet(tmp_path, [("Made Up Minerals weighbridge ticket 5",), ("Delivery date: 2025-06-03",),
                                   ("Product: Bituminous coal",), ("Load", "Net tons"), ("A", 18.4), ("B", 17.2),
                                   ("Total", 35.6)]))
    assert rows and all("period_rows_not_read" in r["flags"] for r in rows if r["q"] not in (None, 35.6)), rows
