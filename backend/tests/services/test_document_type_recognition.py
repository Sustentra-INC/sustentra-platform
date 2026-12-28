"""PRO-142: documents that got the wrong type or no values. Every document here is invented."""

from __future__ import annotations

from pathlib import Path


from backend.app.services.classification_service import ClassificationService
from backend.app.services.extraction_service import ExtractionService
from backend.app.services.parser_service import ParserService


def _lines(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _read(path: Path) -> tuple[dict, dict, dict]:
    parsed = ParserService().parse_document(path, "DOC-1", "RUN-1")
    typed = ClassificationService().classify({"file_name": path.name, "parser_output": parsed})
    read = ExtractionService().extract_for_classification_result(parsed, typed, "EV-1")
    return parsed, typed, read


def _run_log(path: Path, fuel_column: str, unit_id: str = "GEN-4") -> Path:
    return _lines(path, [
        f"Date,Generator ID,Reason,Run hours,{fuel_column}",
        f"2025-02-03,{unit_id},Weekly test,0.4,2.6",
        f"2025-03-09,{unit_id},Power cut,3.0,31.5",
    ])


def test_a_generator_log_is_read_one_record_per_run_with_the_printed_fuel(tmp_path: Path) -> None:
    _, typed, read = _read(_run_log(tmp_path / "gen4_2025.csv", "Diesel used (gal)"))

    assert typed["primary_canonical_type_id"] == "CT-S1-FUELQTY" and read["record_count"] == 2
    quantities = [(c["normalized_value"], c["unit"]) for c in read["items"] if c["field_name"] == "activity_quantity"]
    assert quantities == [(2.6, "gal"), (31.5, "gal")]
    assert {c["normalized_value"] for c in read["items"] if c["field_name"] == "fuel_type"} == {"diesel"}


def test_a_generator_log_that_names_no_fuel_leaves_it_for_the_reviewer(tmp_path: Path) -> None:
    _, typed, read = _read(_run_log(tmp_path / "gen4_2025.csv", "Fuel used (gal)"))

    assert typed["primary_canonical_type_id"] == "CT-S1-FUELQTY" and read["record_count"] == 2
    assert {c["normalized_value"] for c in read["items"] if c["field_name"] == "fuel_type"} == {None}


def test_the_hours_log_of_a_machine_is_not_typed_as_a_generator_log(tmp_path: Path) -> None:
    path = _lines(tmp_path / "ex2_2025.csv", [
        "Date,Excavator,Run hours,Diesel used (gal)", "2025-02-03,EX-2,6.0,21.0", "2025-02-04,EX-2,5.5,19.0"])

    _, typed, _ = _read(path)

    assert typed["primary_canonical_type_id"] != "CT-S1-FUELQTY" or typed["status"] != "classified"
