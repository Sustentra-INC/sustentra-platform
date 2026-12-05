"""Q-003 on logs and registers: the same fuel log uploaded as a CSV and as an .xlsx, and undated vehicle-fuel and
refrigerant rows (fictional data).

Hand-worked: Diesel 100 gal, Propane 40 gal, Natural gas 500 therm at "Riverside Brewery" is 3 rows in each file, so
3 pairs (row 1 with row 1, and so on), never 1 pair of whole documents and never 6 findings. 500 therm is
500 x 0.1 = 50 MMBtu, and 100 MMBtu of natural gas is 5.306 t CO2 (100 x 53.06 / 1000), so two copies of the
500-therm row are 2 x 50 = 100 MMBtu = 5.306 t CO2, both counted: a flag never changes a number.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from backend.app.services.data_quality_checks import EvidenceRecord, run_checks
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.tests.services.test_calculation_lines import _engagement
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own, _service

ROWS = [("Diesel", 100, "gal"), ("Propane", 40, "gal"), ("Natural gas", 500, "therm")]


def _csv(path: Path, rows: list[tuple], dated: bool) -> Path:
    lines = ["Facility,Fuel,Quantity,Unit" + (",Date" if dated else "")]
    for i, (fuel, qty, unit) in enumerate(rows):
        lines.append(f"Riverside Brewery,{fuel},{qty},{unit}" + (f",2025-0{i + 1}-15" if dated else ""))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _xlsx(path: Path, rows: list[tuple], dated: bool) -> Path:
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Facility", "Fuel", "Quantity", "Unit"] + (["Date"] if dated else []))
    for i, (fuel, qty, unit) in enumerate(rows):
        sheet.append(["Riverside Brewery", fuel, qty, unit] + ([f"2025-0{i + 1}-15"] if dated else []))
    book.save(path)
    return path


def _records(path: Path, document_id: str) -> list[dict[str, tuple]]:
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
    parsed = ParserService().parse_document(path, document_id=document_id, processing_run_id="RUN-1")
    outcome = StationaryCombustionExtractor().extract(parsed, targets, document_id)
    by_record: dict[int, dict[str, tuple]] = {}
    for c in outcome.candidates:
        by_record.setdefault(c["record_index"], {})[c["field_name"]] = (c["normalized_value"], c.get("unit"))
    return [by_record[i] for i in sorted(by_record)]


PER_100 = 100 * 53.06 / 1000  # t CO2 of 100 MMBtu of natural gas
YEAR = (date(2025, 1, 1), date(2025, 12, 31))


def _run(tmp_path: Path, rows: list[tuple], dated: bool, facility_two: str | None = None,
         facility: str | None = None) -> dict:
    first = _records(_csv(tmp_path / "log.csv", rows, dated), "LOG-CSV")
    second = _records(_xlsx(tmp_path / "log.xlsx", rows, dated), "LOG-XLSX")
    if facility:  # a site the engagement lists in Setup, so that the rows are on a calculation line
        for record in first + second:
            record["facility_name"] = (facility, None)
    if facility_two:
        for record in second:
            record["facility_name"] = (facility_two, None)
    store = FakeStore()
    store.add_document("LOG-CSV", "CT-S1-FUELQTY", first)
    store.add_document("LOG-XLSX", "CT-S1-FUELQTY", second)
    return _service(store).recalculate(_engagement(), _own)


def _q003(result: dict) -> list[dict]:
    return [f for f in result["quality_checks"] if f["check"] == "Q-003"]


def _co2(result: dict) -> float:
    return sum(line["mass_t"]["CO2"] for line in result["categories"]["stationary_combustion"]["lines"])


def test_an_undated_log_uploaded_as_csv_and_xlsx_is_flagged_row_by_row(tmp_path: Path) -> None:
    result = _run(tmp_path, ROWS, dated=False)
    found = _q003(result)
    assert [(f["trigger"], f["severity"], f["detail"]["undated"]) for f in found] == [
        ("duplicate_counting_risk", "review", True)] * 3
    assert sorted(tuple(f["record_pairs"][0]) for f in found) == [
        ("LOG-CSV:1", "LOG-XLSX:1"), ("LOG-CSV:2", "LOG-XLSX:2"), ("LOG-CSV:3", "LOG-XLSX:3")]
    assert all(f["open"] and not f["resolved"] for f in found)


def test_a_dated_copy_is_still_one_whole_document_finding(tmp_path: Path) -> None:
    (finding,) = _q003(_run(tmp_path, ROWS, dated=True))
    assert finding["trigger"] == "same_document_reuploaded_with_different_file_name"
    assert finding["detail"]["matching_records"] == 3


def test_the_flagged_copies_both_still_count(tmp_path: Path) -> None:
    one = [("Natural gas", 500, "therm")]
    result = _run(tmp_path, one, dated=False, facility="Kansas City Plant")
    (finding,) = _q003(result)
    assert finding["detail"]["undated"] and finding["open"]
    assert _co2(result) == pytest.approx(2 * 50 * 53.06 / 1000, rel=1e-12)  # 5.306 t, nothing dropped
    assert _co2(result) == pytest.approx(PER_100, rel=1e-12)
    assert not result["excluded"]


def test_two_facilities_with_the_same_rows_are_not_flagged(tmp_path: Path) -> None:
    assert not _q003(_run(tmp_path, ROWS, dated=False, facility_two="Hillside Brewery"))
    assert not _q003(_run(tmp_path, ROWS, dated=True, facility_two="Hillside Brewery"))


def test_the_same_quantity_in_two_different_months_is_not_flagged() -> None:
    store = FakeStore()
    for document, day in (("JAN", "2025-01-15"), ("FEB", "2025-02-15")):
        store.add_document(document, "CT-S1-FUELQTY", [
            {"fuel_type": ("natural_gas", None), "activity_quantity": (50, "MMBtu"), "activity_unit": ("MMBtu", None),
             "facility_name": ("Riverside Brewery", None), "service_period_start": (day, None),
             "service_period_end": (day, None)}])
    assert not _q003(_service(store).recalculate(_engagement(), _own))


# --- vehicle fuel logs and refrigerant registers: rows with no date ------------------------------------------
def row(document: str, category: str, index: int, item: str, quantity: float, unit: str, *,
        facility: str = "Riverside Brewery", day: date | None = None, meter: str | None = None,
        amounts: tuple[float | None, ...] | None = None) -> EvidenceRecord:
    return EvidenceRecord(
        category=category, document_id=document, file_name=f"{document}.csv", label=f"{document}.csv (record {index})",
        facility=facility, item=item, account=None, start=day, end=day, amounts=amounts or (quantity,), unit=unit,
        periodic=False, meter=meter, meter_kind="other" if meter else None, record_key=f"{document}:{index}")


def q003(records: list[EvidenceRecord]) -> list[dict]:
    return [f for f in run_checks(records, YEAR) if f["check"] == "Q-003"]


def fuel_log(document: str, **kwargs: object) -> list[EvidenceRecord]:
    return [row(document, "mobile_combustion", 1, "diesel", 100, "gal", **kwargs),
            row(document, "mobile_combustion", 2, "gasoline", 40, "gal", **kwargs)]


def test_undated_vehicle_fuel_rows_in_two_documents_are_flagged_row_by_row() -> None:
    found = q003(fuel_log("A") + fuel_log("B"))
    assert [(f["trigger"], f["severity"], f["detail"]["undated"]) for f in found] == [
        ("duplicate_counting_risk", "review", True)] * 2
    assert sorted(tuple(f["record_pairs"][0]) for f in found) == [("A:1", "B:1"), ("A:2", "B:2")]
    assert "no date" in found[0]["message"] and "one row uploaded twice" in found[0]["message"]


def test_undated_refrigerant_register_rows_are_flagged_and_equipment_tells_them_apart() -> None:
    def register(document: str, equipment: str) -> EvidenceRecord:
        return row(document, "fugitive_refrigerants", 1, f"R-410A {equipment}", 0, "lb", amounts=(10, None, 12))

    (found,) = q003([register("A", "RTU-1"), register("B", "RTU-1")])
    assert found["detail"]["undated"] and found["record_pairs"] == [["A:1", "B:1"]]
    assert not q003([register("A", "RTU-1"), register("B", "RTU-2")])  # another unit
    other = row("B", "fugitive_refrigerants", 1, "R-410A RTU-1", 0, "lb", amounts=(11, None, 12))
    assert not q003([register("A", "RTU-1"), other])  # another quantity


def test_undated_rows_that_differ_are_not_flagged() -> None:
    base = fuel_log("A")
    assert not q003(base + fuel_log("B", facility="Hillside Brewery"))  # another facility
    assert not q003(base + [row("B", "mobile_combustion", 1, "diesel", 101, "gal")])  # another quantity
    assert not q003(base + [row("B", "mobile_combustion", 1, "diesel", 100, "L")])  # another unit
    assert not q003(base + [row("B", "mobile_combustion", 1, "propane", 100, "gal")])  # another fuel
    assert not q003(base[:1] + [row("B", "mobile_combustion", 1, "diesel", 100, "gal", meter="TRUCK-7")])  # a vehicle id


def test_the_same_undated_row_twice_inside_one_log_is_not_flagged() -> None:
    twice = [row("A", "mobile_combustion", 1, "diesel", 100, "gal"), row("A", "mobile_combustion", 2, "diesel", 100, "gal")]
    assert not q003(twice)  # a within-document question: equal quantities in one log are ordinary


def test_dated_rows_in_different_months_are_not_flagged_and_the_same_day_still_is() -> None:
    jan, feb = date(2025, 1, 15), date(2025, 2, 15)
    assert not q003([row("A", "mobile_combustion", 1, "diesel", 100, "gal", day=jan),
                     row("B", "mobile_combustion", 1, "diesel", 100, "gal", day=feb)])
    (found,) = q003([row("A", "mobile_combustion", 1, "diesel", 100, "gal", day=jan),
                     row("B", "mobile_combustion", 1, "diesel", 100, "gal", day=jan)])
    assert not found["detail"].get("undated")  # the dated check, unchanged
