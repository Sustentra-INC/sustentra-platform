"""A stationary propane record is stationary, all its quarters are read, and a row that cannot be read is flagged.

Source: the e2e run of 2 Dec (problem 1). ``PDF-PROP-001`` is a propane purchase record for a dryer (DRY-001):
Q1 25,200, Q2 26,400, Q3 27,100 and Q4 27,900 gallons, annual 106,600. It was read as mobile fuel with only Q1.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.tests.golden_s1.stationary_combustion_golden import _NullRepository

REPO = Path(__file__).resolve().parents[3]
RELIABILITY = REPO / "parser_reliability_test_set" / "raw_documents"
QUARTERS = {1: 25200, 2: 26400, 3: 27100, 4: 27900}


def _run(path: Path, override: str | None = None) -> dict:
    return PipelineOrchestrationService(pipeline_repository=_NullRepository()).process_local_document(
        local_file_path=str(path), engagement_id="e", evidence_id="ev", document_id="d", processing_run_id="r",
        persist_run=False, canonical_type_id_override=override)


def _records(output: dict) -> dict[int, dict[str, dict]]:
    records: dict[int, dict[str, dict]] = {}
    for item in output["extraction_result"]["items"]:
        records.setdefault(item["record_index"], {})[item["field_name"]] = item
    return records


@pytest.mark.parametrize("relative", ["pdf/PDF-PROP-001.pdf", "text/TXT-PROP-001.txt"])
def test_propane_record_for_a_dryer_is_stationary_with_every_quarter(relative: str) -> None:
    output = _run(RELIABILITY / relative)
    assert output["pipeline_run"]["canonical_type_id"] == "CT-S1-FUELQTY"
    assert output["pipeline_run"]["halt_reason"] is None
    records = _records(output)
    assert {i: r["activity_quantity"]["normalized_value"] for i, r in records.items()} == QUARTERS
    assert sum(r["activity_quantity"]["normalized_value"] for r in records.values()) == 106600
    assert {r["activity_unit"]["normalized_value"] for r in records.values()} == {"gal"}
    assert {r["fuel_type"]["normalized_value"] for r in records.values()} == {"propane"}
    # each quarter carries its own period, from the document's year
    assert records[2]["service_period_start"]["normalized_value"] == "2023-04-01"
    assert records[4]["service_period_end"]["normalized_value"] == "2023-12-31"
    assert not any(i["validation_flags"] and "period_rows_not_read" in i["validation_flags"]
                   for i in output["extraction_result"]["items"])
    assert not output["extraction_result"].get("notes")


def test_propane_with_a_vehicle_is_still_mobile_fuel(tmp_path: Path) -> None:
    path = tmp_path / "fleet_propane.txt"
    path.write_text("Fleet Propane Fuel Card Statement\nFuel Type: Propane (LPG)\nVehicle: Truck 14\n"
                    "Odometer: 41,220\nQuantity: 31.4 gallons\nDelivery: pump 3\nSupplier account: 99812\n",
                    encoding="utf-8")
    assert _run(path)["pipeline_run"]["canonical_type_id"] != "CT-S1-FUELQTY"


def _csv(tmp_path: Path, rows: list[str]) -> Path:
    path = tmp_path / "quarters.csv"
    path.write_text("\n".join(["Reporting Year,2023", "Fuel Type,Propane (LPG)", "Quarter,Gallons", *rows]) + "\n",
                    encoding="utf-8")
    return path


def test_unreadable_later_rows_are_flagged_not_dropped(tmp_path: Path) -> None:
    """Q1 and Q4 read; Q2 and Q3 have no number. Nothing may vanish: the document says so on every quantity."""

    output = _run(_csv(tmp_path, ["Q1,25200", "Q2,n/a", "Q3,see attached", "Q4,27900"]), "CT-S1-FUELQTY")
    records = _records(output)
    assert [r["activity_quantity"]["normalized_value"] for r in records.values()] == [25200, None, None, 27900]
    quantities = [i for i in output["extraction_result"]["items"] if i["field_name"] == "activity_quantity"]
    assert quantities and all("period_rows_not_read" in i["validation_flags"] for i in quantities)
    notes = " ".join(output["extraction_result"]["notes"])
    assert "2 of 4 period rows" in notes and "Q2" in notes and "Q3" in notes


def test_a_table_that_reads_in_full_has_no_gap_flag(tmp_path: Path) -> None:
    output = _run(_csv(tmp_path, ["Q1,25200", "Q2,26400", "Q3,27100", "Q4,27900", "Annual,106600"]), "CT-S1-FUELQTY")
    assert sum(r["activity_quantity"]["normalized_value"] for r in _records(output).values()) == 106600
    assert not output["extraction_result"].get("notes")
    assert all("period_rows_not_read" not in i["validation_flags"] for i in output["extraction_result"]["items"])


def test_a_total_that_does_not_match_the_quarters_is_flagged(tmp_path: Path) -> None:
    output = _run(_csv(tmp_path, ["Q1,25200", "Q2,26400", "Q3,27100", "Q4,27900", "Annual,100000"]), "CT-S1-FUELQTY")
    checks = [i for i in output["extraction_result"]["items"] if i["field_name"] == "statement_total_check"]
    assert checks and "106,600" in checks[0]["raw_value"] and "100,000" in checks[0]["raw_value"]


def test_a_year_after_the_quarter_is_not_a_quantity() -> None:
    # "Q1 2023" is a label with a year: the inline list reader must not take 2023 as gallons.
    from backend.app.services.stationary_combustion_extractor import Cell, Row

    cell = Cell(text="Q1 2023 report", page=1, box=None, block_id="b", source_reference_id=None, confidence=None, order=0)
    assert StationaryCombustionExtractor()._period_rows([Row([cell], 1)])[0] == []


# --- review fixes: period rows are only the stationary fuel reader's, and only without a quantity of its own ---------
def _csv_lines(tmp_path: Path, lines: list[str], name: str = "doc.csv") -> Path:
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def test_an_electricity_bill_with_a_usage_history_is_one_record(tmp_path: Path) -> None:
    lines = ["Account Number,3301", "Total Usage,1240 kWh", "Usage History,", "Month,kWh",
             *[f"{m},{1000 + 20 * i}" for i, m in enumerate(MONTHS)]]
    for override in ("CT-S2-ELEC",):
        output = _run(_csv_lines(tmp_path, lines), override)
        quantities = [i for i in output["extraction_result"]["items"] if i["field_name"] == "activity_quantity"]
        assert len(quantities) == 1, override
        assert quantities[0]["raw_value"] in ("1,240", "1240", "1240.0"), override


def test_a_gas_bill_with_a_therms_history_is_one_record(tmp_path: Path) -> None:
    lines = ["Fuel Type,Natural Gas", "Total Usage,1240 therms", "12-Month Usage History,", "Month,Therms",
             *[f"{m},{90 + i}" for i, m in enumerate(MONTHS)]]
    output = _run(_csv_lines(tmp_path, lines), "CT-S1-FUELQTY")
    quantities = [i for i in output["extraction_result"]["items"] if i["field_name"] == "activity_quantity"]
    assert len(quantities) == 1 and quantities[0]["raw_value"] in ("1,240", "1240", "1240.0")
    # history alone, with no quantity of its own, is still not read as the bill's usage
    lines = ["Fuel Type,Natural Gas", "Usage History,", "Month,Therms", *[f"{m},{90 + i}" for i, m in enumerate(MONTHS)]]
    output = _run(_csv_lines(tmp_path, lines, "history_only.csv"), "CT-S1-FUELQTY")
    assert all(i["raw_value"] is None for i in output["extraction_result"]["items"] if i["field_name"] == "activity_quantity")


def test_a_diesel_fleet_summary_is_not_split_into_period_records(tmp_path: Path) -> None:
    lines = ["Fleet Fuel Summary 2024,", "Vehicle,Gallons", "Month,Gallons", "Jan,310", "Feb,295", "Mar,330"]
    output = _run(_csv_lines(tmp_path, lines), "CT-S1-MOBFUEL")
    quantities = [i for i in output["extraction_result"]["items"] if i["field_name"] == "activity_quantity"]
    assert len(quantities) <= 1


def test_quarter_subtotals_between_months_are_not_counted_twice(tmp_path: Path) -> None:
    lines = ["Reporting Year,2023", "Fuel Type,Propane (LPG)", "Month,Gallons", "Jan,1000", "Feb,900", "Mar,800", "Q1,2700",
             "Apr,700", "May,600", "Jun,500", "Q2,1800"]
    output = _run(_csv_lines(tmp_path, lines), "CT-S1-FUELQTY")
    values = [r["activity_quantity"]["normalized_value"] for r in _records(output).values()]
    assert values == [1000, 900, 800, 700, 600, 500] and sum(values) == 4500
    assert not output["extraction_result"].get("notes")


def test_a_month_with_a_blank_value_is_listed_as_not_read(tmp_path: Path) -> None:
    lines = ["Reporting Year,2023", "Fuel Type,Propane (LPG)", "Month,Gallons", "Jan,1000", "Feb,", "Mar,800"]
    output = _run(_csv_lines(tmp_path, lines), "CT-S1-FUELQTY")
    assert [r["activity_quantity"]["normalized_value"] for r in _records(output).values()] == [1000, None, 800]
    assert "1 of 3 period rows" in " ".join(output["extraction_result"]["notes"]) and "Feb" in " ".join(output["extraction_result"]["notes"])


def test_the_results_template_is_classified_as_on_staging() -> None:
    """A template or register that lists several fuels, deliveries and a dryer is not a propane record."""

    path = REPO / "s1-test-suite" / "evaluation" / "pipeline_results_template.csv"
    run = _run(path)["pipeline_run"]
    assert run["canonical_type_id"] is None and run["halt_reason"]["code"] == "unsupported_document"  # staging's result
