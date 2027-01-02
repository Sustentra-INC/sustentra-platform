"""Third review of reader-faults-2 (made-up data), each through the whole pipeline: parse, type, read."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.review_bulk_service import warning_codes
from backend.app.services.reviewed_evidence import reviewed_unit_of
from backend.tests.golden_s1.stationary_combustion_golden import _NullRepository

STATIONARY, ELECTRIC = "CT-S1-FUELQTY", "CT-S2-ELEC"


def _run(path: Path) -> tuple[str | None, str | None, list[dict[str, Any]]]:
    result = PipelineOrchestrationService(pipeline_repository=_NullRepository()).process_local_document(
        local_file_path=str(path), engagement_id="e", evidence_id="ev", document_id="d", processing_run_id="r",
        persist_run=False)
    run = result.get("pipeline_run") or result
    items = (result.get("extraction_result") or {}).get("items") or []
    return run.get("canonical_type_id"), (run.get("halt_reason") or {}).get("code"), items


def _sheet(tmp_path: Path, *rows: tuple[Any, ...]) -> Path:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(list(row))
    path = tmp_path / "doc.xlsx"
    book.save(path)
    return path


def _lines(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "doc.eml"
    path.write_text("From: a@example.test\nSubject: Fuel\n\n" + "\n".join(lines) + "\n")
    return path


def _quantities(items: list[dict[str, Any]]) -> list[tuple[float, bool]]:
    return [(float(i["normalized_value"]), bool(warning_codes(i.get("validation_flags")))) for i in items
            if i["field_name"] == "activity_quantity" and i["normalized_value"] is not None]


@pytest.mark.parametrize(("column", "count", "weight"), [
    ("Weight (kg)", 3, 47), ("Weight (lb)", 7, 99), ("Weight (kg)", 8, 13.5), ("Net weight (kg)", 5, 47),
    ("Total gross weight (kg)", 3, 240), ("Weight (lb)", "", 61),
])
def test_a_weight_beside_a_count_waits_unless_its_heading_says_total(tmp_path: Path, column: str, count: Any,
                                                                     weight: float) -> None:
    _, _, items = _run(_sheet(tmp_path, ("Made Up Gas cylinder deliveries",), ("Date", "Item", "Qty", column),
                              ("2025-03-04", "Propane cylinder", count, weight),
                              ("2025-04-08", "Propane cylinder", 2, weight)))
    assert all(held for _, held in _quantities(items)), items


@pytest.mark.parametrize(("column", "count", "weight"), [("Total weight (kg)", 3, 141), ("Total (lb)", 7, 693),
                                                         ("Weight (kg)", 1, 47)])
def test_a_total_weight_and_a_weight_of_one_item_are_clean(tmp_path: Path, column: str, count: int,
                                                           weight: float) -> None:
    _, _, items = _run(_sheet(tmp_path, ("Made Up Gas cylinder deliveries",), ("Date", "Item", "Qty", column),
                              ("2025-03-04", "Propane cylinder", count, weight)))
    assert _quantities(items) == [(weight, False)]


def test_the_natural_gas_rule_alone_types_nothing(tmp_path: Path) -> None:
    kind, halt, items = _run(_lines(tmp_path, "Natural gas supply invoice", "Bramble Gas", "Delivered 2,214 MMBtu"))
    assert (kind, halt, items) == (None, "unsupported_document", [])


@pytest.mark.parametrize("line", ["Product: Calcined petroleum coke", "Anode bake furnace receipts",
                                  "For graphite electrodes"])
def test_coke_that_is_a_material_has_no_fuel_and_waits(tmp_path: Path, line: str) -> None:
    _, _, items = _run(_lines(tmp_path, "Made Up Carbon delivery ticket", "Delivery date: 2025-03-04",
                              "Product: Petroleum coke", line, "Net weight 31.7 tons"))
    assert all(held for _, held in _quantities(items)), items
    assert [i["normalized_value"] for i in items if i["field_name"] == "fuel_type"] in ([], [None]), items


def test_a_gas_and_electricity_bill_stays_electricity(tmp_path: Path) -> None:
    kind, _, items = _run(_lines(tmp_path, "Made Up Power and Gas", "Natural gas bill and electricity bill",
                                 "Service period 03/01/2025 to 03/31/2025", "Electricity used 8,400 kWh $980.00",
                                 "Natural gas used 310 therms $372.00", "Amount due $1,352.00"))
    assert kind == ELECTRIC
    assert any(float(i["normalized_value"]) in (8400, 8.4) for i in items
               if "quantity" in i["field_name"] and i["normalized_value"] is not None), items


def test_an_edited_count_with_no_unit_gains_none_from_a_later_read() -> None:
    read = {"field_name": "activity_quantity", "unit": "lb"}
    edited = {"decision": "edited", "reviewed_value": 3, "candidate_snapshot": {"unit": None}}
    assert reviewed_unit_of(edited, read) is None
    assert reviewed_unit_of({**edited, "reviewed_unit": "kg"}, read) == "kg"
    assert reviewed_unit_of({**edited, "candidate_snapshot": {"unit": "lb"}}, read) == "lb"


def test_a_fleet_sheet_the_classifier_is_unsure_of_is_still_read(tmp_path: Path) -> None:
    kind, _, items = _run(_sheet(tmp_path, ("Fleet diesel",), ("Month", "Gallons"), ("Jan 2025", 412), ("Feb 2025", 388)))
    assert kind == "CT-S1-MOBFUEL" and [q for q, _ in _quantities(items)] == [412, 388]


def test_litres_beside_a_uk_gallon_column_are_still_typed_and_read(tmp_path: Path) -> None:
    path = tmp_path / "generator.csv"
    path.write_text("Generator diesel\nDate,Litres,UK gal\n2025-01-06,454.6,100\n2025-02-06,545.5,120\n")
    kind, _, items = _run(path)
    assert kind == "CT-S1-FUELQTY" and [q for q, _ in _quantities(items)] == [454.6, 545.5]


def test_a_uk_gallon_only_table_is_read_and_never_fails(tmp_path: Path) -> None:
    path = tmp_path / "generator.csv"
    path.write_text("Generator diesel\nDate,Imp gal\n2025-01-06,100\n2025-02-06,120\n")
    kind, _, items = _run(path)
    assert kind is None and not items  # held for a person to set the type
