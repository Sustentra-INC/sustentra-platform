"""A dated usage row with a blank or unreadable quantity is passed over, not the end of the table: the rows after it are
read, and the row itself is a record with an empty quantity, so the reviewer sees its period and site."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services.electricity_extractor import ElectricityExtractor
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.app.services.thermal_extractor import ThermalExtractor

HEAD = ["Facility", "Fuel", "Start date", "End date", "Quantity", "Unit"]
KINDS: dict[str, tuple[Any, str, str, str, float]] = {
    # reader, type, fuel cell, unit, what one unit printed is in the record's unit
    "gas": (StationaryCombustionExtractor, "CT-S1-FUELQTY", "Natural Gas", "therms", 0.1),
    "electricity": (ElectricityExtractor, "CT-S2-ELEC", "Electricity", "kWh", 0.001),
    "steam": (ThermalExtractor, "CT-S2-THERMAL", "Steam", "MMBtu", 1.0),
}
FORMATS = ("csv", "xlsx")


def _row(kind: str, month: int, quantity: object, site: str = "North Plant") -> list[object]:
    start = date(2025, month, 1)
    end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return [site, KINDS[kind][2], start.isoformat(), end.isoformat(), quantity, KINDS[kind][3]]


def _year(kind: str, blank: dict[int, object] | None = None, site: str = "North Plant", base: int = 100) -> list[list[object]]:
    return [_row(kind, m, (blank or {}).get(m, base + m), site) for m in range(1, 13)]


def _file(folder: Path, fmt: str, rows: list[list[object]]) -> Path:
    path = folder / f"usage.{fmt}"
    if fmt == "csv":
        path.write_text("\n".join(",".join(f'"{v}"' if "," in str(v) else str(v) for v in row) for row in rows) + "\n")
    else:
        book = openpyxl.Workbook()
        for row in rows:
            book.active.append([None if v == "" else v for v in row])
        book.save(path)
    return path


def _records(kind: str, folder: Path, rows: list[list[object]], fmt: str = "csv") -> list[dict[str, dict]]:
    reader, type_id = KINDS[kind][0], KINDS[kind][1]
    parsed = ParserService().parse_document(_file(folder, fmt, rows), document_id="DOC-1", processing_run_id="RUN-1")
    outcome = reader().extract(parsed, ExtractionTargetService().get_targets_for_canonical_type(type_id), "EV-1")
    assert outcome.halt_reason is None, outcome.halt_reason
    records: dict[Any, dict[str, dict]] = {}
    for candidate in outcome.candidates:
        records.setdefault(candidate.get("record_index"), {})[candidate["field_name"]] = candidate
    assert outcome.records == len(records)
    return list(records.values())


def _total(records: list[dict[str, dict]]) -> float:
    return round(sum(r["activity_quantity"]["normalized_value"] or 0 for r in records), 6)


def _expected(kind: str, months: set[int], base: int = 100) -> float:
    return round(sum(base + m for m in range(1, 13) if m not in months) * KINDS[kind][4], 6)


def _assert_empty(record: dict[str, dict], month: int, site: str = "North Plant", printed: str | None = None) -> None:
    quantity = record["activity_quantity"]
    assert quantity["normalized_value"] is None and quantity["raw_value"] == printed  # what is printed stays
    assert "field_not_found" in quantity["validation_flags"]
    assert record["service_period_start"]["normalized_value"] == date(2025, month, 1).isoformat()
    assert record["facility_name"]["normalized_value"] == site
    assert f"2025-{month:02d}-01" in quantity["display_label"]


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("months", [{6}, {1}, {12}, {6, 7}, {11, 12}], ids=["june", "january", "december", "two", "last-two"])
def test_a_blank_month_is_an_empty_record_and_the_rest_are_read(tmp_path: Path, fmt: str, kind: str, months: set[int]) -> None:
    records = _records(kind, tmp_path, [HEAD, *_year(kind, dict.fromkeys(months, ""))], fmt)
    assert len(records) == 12
    assert _total(records) == _expected(kind, months)
    for month in range(1, 13):
        if month in months:
            _assert_empty(records[month - 1], month)
        else:
            assert records[month - 1]["activity_quantity"]["normalized_value"] is not None


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("month", [6, 12])
@pytest.mark.parametrize("mark", ["n/a", "-", "TBD", "see note", "see note 3", "pending", "1,2 34"])
def test_an_unreadable_quantity_is_empty_and_never_guessed(tmp_path: Path, kind: str, month: int, mark: str) -> None:
    records = _records(kind, tmp_path, [HEAD, *_year(kind, {month: mark})])
    assert len(records) == 12
    assert _total(records) == _expected(kind, {month})
    _assert_empty(records[month - 1], month, printed=mark)


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("kind", KINDS)
def test_a_blank_in_one_site_does_not_lose_the_next_site(tmp_path: Path, fmt: str, kind: str) -> None:
    rows = [HEAD, *_year(kind, {6: ""}), *_year(kind, site="South Yard", base=200)]
    records = _records(kind, tmp_path, rows, fmt)
    assert len(records) == 24
    assert _total(records) == round(_expected(kind, {6}) + _expected(kind, set(), 200), 6)
    _assert_empty(records[5], 6)
    assert records[17]["activity_quantity"]["normalized_value"] is not None


@pytest.mark.parametrize("kind", KINDS)
def test_a_blank_last_row_of_a_site_before_its_total(tmp_path: Path, kind: str) -> None:
    rows = [HEAD, *_year(kind, {12: ""}), ["Total", "", "", "", 1166, ""], *_year(kind, site="South Yard", base=200)[:2]]
    records = _records(kind, tmp_path, rows)
    assert len(records) == 14
    assert _total(records) == round(_expected(kind, {12}) + (201 + 202) * KINDS[kind][4], 6)
    _assert_empty(records[11], 12)


BELOW = [
    ["Total", "", "", "", 1278, ""],
    ["Rate schedule", "", "", "", "", ""],
    ["Tier 1", "First 100", "", "", 0.85, ""],
    ["Payment history", "", "", "", "", ""],
    ["Date", "Description", "Amount", "", "", ""],
    ["2025-02-03", "Payment received", "$120.00", "", "", ""],
    ["Usage history", "", "", "", "", ""],
    ["Month", "Usage", "", "", "", ""],
    ["December 2024", "", "", "", "", ""],
    ["November 2024", 90, "", "", "", ""],
    ["Meter readings are estimated when the meter cannot be reached.", "", "", "", "", ""],
]
PAYMENT_LINES = [["Payment received", "thank you", "2025-12-30", "2025-12-30", "", ""],
                 ["Balance", "", "2025-12-31", "2025-12-31", "$120.00", ""]]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("below", [BELOW, PAYMENT_LINES], ids=["totals-rates-history", "payments"])
def test_what_is_under_the_table_is_read_as_it_is_under_a_complete_one(tmp_path: Path, kind: str,
                                                                        below: list[list[object]]) -> None:
    """Passing a row over changes that row only: the lines under the table are no more usage than they were."""

    complete = _records(kind, tmp_path, [HEAD, *_year(kind), *below])
    records = _records(kind, tmp_path, [HEAD, *_year(kind, {6: ""}), *below])
    assert len(complete) == len(records) == 12
    assert _total(complete) == _expected(kind, set())
    assert _total(records) == _expected(kind, {6})


def test_time_of_use_columns_with_no_figure_in_a_row(tmp_path: Path) -> None:
    head = ["Facility", "Start date", "End date", "On-peak kWh", "Off-peak kWh"]
    rows = [head]
    for m in range(1, 13):
        row = _row("electricity", m, 0)
        rows.append([row[0], row[2], row[3], *(["", "-"] if m in (6, 12) else [60, 40])])
    records = _records("electricity", tmp_path, rows)
    assert len(records) == 12
    assert _total(records) == 1.0  # ten months of 100 kWh
    _assert_empty(records[5], 6)
    _assert_empty(records[11], 12)


def test_a_table_of_months_with_no_date_column(tmp_path: Path) -> None:
    months = ["January", "February", "March", "April", "May", "June", "July", "August"]
    rows = [["Month", "Usage (therms)", "Cost"], *([f"{m} 2025", "" if m == "June" else 100, "$5"] for m in months)]
    records = _records("gas", tmp_path, rows)
    assert len(records) == 8
    assert _total(records) == 70.0
    assert records[5]["activity_quantity"]["normalized_value"] is None


def test_the_unit_printed_on_an_empty_row_is_kept(tmp_path: Path) -> None:
    records = _records("gas", tmp_path, [HEAD, *_year("gas", {6: ""})])
    assert records[5]["activity_unit"]["normalized_value"] == records[4]["activity_unit"]["normalized_value"] == "MMBtu"


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("quarter", [2, 4])
def test_a_blank_quarter(tmp_path: Path, kind: str, quarter: int) -> None:
    starts, ends = ("01-01", "04-01", "07-01", "10-01"), ("03-31", "06-30", "09-30", "12-31")
    rows = [HEAD, *(["North Plant", KINDS[kind][2], f"2025-{s}", f"2025-{e}", "" if q == quarter else 300, KINDS[kind][3]]
                    for q, (s, e) in enumerate(zip(starts, ends), start=1))]
    records = _records(kind, tmp_path, rows)
    assert len(records) == 4
    assert records[quarter - 1]["activity_quantity"]["normalized_value"] is None
    assert _total(records) == round(900 * KINDS[kind][4], 6)


@pytest.mark.parametrize("kind", KINDS)
def test_a_blank_month_of_one_meter_in_a_table_of_meters(tmp_path: Path, kind: str) -> None:
    year = _year(kind, {6: ""})
    rows = [["Meter", *HEAD[2:]], *(["M-1001", *r[2:]] for r in year)]
    records = _records(kind, tmp_path, rows)
    assert len(records) == 12
    assert _total(records) == _expected(kind, {6})


def _priced(kind: str, year: int = 2025, base: int = 100, blank: set[int] = frozenset()) -> list[list[object]]:
    return [[f"{year}-{m:02d}-01", f"{year}-{m:02d}-28", "" if m in blank else base + m, "$50.00"] for m in range(1, 13)]


PRICED_HEAD = {kind: ["Start date", "End date", f"Usage ({KINDS[kind][3]})", "Cost"] for kind in KINDS}
PRIOR = _priced("gas", 2024, 50)
ANNUAL = ["2025-01-01", "2025-12-31", 1278, "$600.00"]
# what stands under a complete table of 2025 months: none of it is 2025 usage
UNDER = {
    "dates alone": [["2024-01-01", "2024-12-31", "", ""], *PRIOR],
    "prior year": [["Prior year 2024-01-01 to 2024-12-31", "", "", ""], *PRIOR],
    "previous year": [["Previous year: 01/01/2024 - 12/31/2024", "", "", ""], *PRIOR],
    "as of": [["As of 12/31/2025", "", "", ""], *PRIOR],
    "comparison": [["Comparison period", "2024-01-01 to 2024-12-31", "", ""], *PRIOR],
    "one date": [["12/31/2024", "", "", ""], *PRIOR],
    "rates": [["Rates changed on 07/01/2025", "", "", ""], *PRIOR],
    "printed": [["Printed 01/15/2026", "", "", ""], *PRIOR],
    "months": [["January 2024 - December 2024", "", "", ""], *PRIOR],
    "meter note": [["Meter replaced 11/15/2025", "", "", ""], ANNUAL],
    "next read": [["Next read date 01/31/2026", "", "", ""], ANNUAL],
    "credit": [["Credit adjustment", "2025-12-15", "", ""], ["2025-12-20", "2025-12-20", 12, "$5.00"]],
}


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("under", UNDER)
@pytest.mark.parametrize("blank", [frozenset(), frozenset({6}), frozenset({12})], ids=["complete", "june", "december"])
def test_nothing_under_the_table_is_read_as_its_usage(tmp_path: Path, fmt: str, kind: str, under: str,
                                                      blank: frozenset[int]) -> None:
    records = _records(kind, tmp_path, [PRICED_HEAD[kind], *_priced(kind, blank=blank), *UNDER[under]], fmt)
    assert _total(records) == _expected(kind, set(blank))
    assert len(records) == 12
