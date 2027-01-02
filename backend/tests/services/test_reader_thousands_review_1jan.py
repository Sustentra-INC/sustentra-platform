"""Review of the thousands rule (made-up documents), each through the whole pipeline, as xlsx, csv and pdf."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import openpyxl
import pymupdf
import pytest

from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.golden_s1.stationary_combustion_golden import _NullRepository

STATIONARY, ELECTRIC = "CT-S1-FUELQTY", "CT-S2-ELEC"
FORMATS = ("xlsx", "csv", "pdf")


def _write(tmp_path: Path, kind: str, suffix: str, rows: list[tuple[Any, ...]]) -> Path:
    path = tmp_path / f"doc.{suffix}"
    if suffix == "xlsx":
        book = openpyxl.Workbook()
        for row in rows:
            book.active.append(list(row))
        book.save(path)
    elif suffix == "csv":
        with path.open("w", newline="") as out:
            csv.writer(out).writerows(rows)
    else:
        document = pymupdf.open()
        page = document.new_page(width=1190, height=842)
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                page.insert_text((40 + (220 * j), 60 + 28 * i), str(value), fontsize=9)
        document.save(path)
    return path


def _read(tmp_path: Path, suffix: str, heading: list[str], values: list[list[Any]], *, note: str | None = None,
          kind: str = STATIONARY) -> list[tuple[float, list[str]]]:
    title = ("Quarry Lane boiler house natural gas usage 2025" if kind == STATIONARY
             else "Quarry Lane electricity usage 2025")
    rows: list[tuple[Any, ...]] = [(title,)]
    if note:
        rows.append((note,))
    rows.append(("Meter", "Start date", "End date", *heading))
    for month, row in zip(("01", "02"), values, strict=False):
        rows.append(("M-7", f"{month}/01/2025", f"{month}/28/2025", *row))
    path = _write(tmp_path, kind, suffix, rows)
    result = PipelineOrchestrationService(pipeline_repository=_NullRepository()).process_local_document(
        local_file_path=str(path), engagement_id="e", evidence_id="ev", document_id="d", processing_run_id="r",
        persist_run=False, canonical_type_id_override=kind)
    return [(float(i["normalized_value"]), sorted(f for f in i.get("validation_flags") or []
                                                  if f in ("unit_ambiguous", "period_rows_not_read")))
            for i in (result.get("extraction_result") or {}).get("items") or []
            if i["field_name"] == "activity_quantity" and i["normalized_value"] is not None]


OK: list[str] = []
HELD = ["unit_ambiguous"]


def _both(value: float, flags: list[str]) -> list[tuple[float, list[str]]]:
    return [(value, flags), (value, flags)]


# 1. Mcf is never multiplied, nor is a unit by words that only say what it is
@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize(("heading", "unit", "flags"), [
    ("Usage (in thousands of cubic feet)", "Mcf", OK),
    ("Gas used Mcf (in thousands of cubic feet)", None, OK),
    ("Usage MMBtu (in thousands of Btu)", None, HELD),
    ("Usage Mcf ('000 cubic feet)", None, OK),
    ("Usage ('000 cubic feet)", "Mcf", OK),
    ("Volume (thousands)", "Mcf", HELD),
    ("Volume (000s)", "Mcf", HELD),
    ("Usage (MCF, thousand cubic feet)", None, OK),
    ("Usage (MMBtu, million Btu)", None, OK),
    ("Usage (Dth, million Btu)", None, OK),
    ("Usage (Mcf)", None, OK),
])
def test_a_unit_with_its_own_thousand_is_never_multiplied(tmp_path: Path, suffix: str, heading: str,
                                                          unit: str | None, flags: list[str]) -> None:
    head = [heading, "Unit"] if unit else [heading]
    row = [1250, unit] if unit else [1250]
    assert _read(tmp_path, suffix, head, [row, row]) == _both(1250, flags)


@pytest.mark.parametrize("suffix", FORMATS)
def test_a_bare_thousand_over_dekatherms_is_thousands_of_them(tmp_path: Path, suffix: str) -> None:
    assert _read(tmp_path, suffix, ["Volume (000s)", "Unit"], [[1250, "Dth"], [1250, "Dth"]]) == _both(1_250_000, OK)


# 2. one column's thousands is never another's
@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize("heading", [["Output (000s)", "Usage (therms)"], ["Usage (therms)", "Output (000s)"],
                                     ["Number of customers (000s)", "Usage (therms)"]])
def test_another_columns_thousands_is_not_applied(tmp_path: Path, suffix: str, heading: list[str]) -> None:
    usage = heading.index("Usage (therms)")
    rows = [[1250, 1250], [1250, 1250]]
    rows[1][1 - usage] = 900
    assert _read(tmp_path, suffix, heading, rows) == _both(125, OK)


# 3. multiplied where the heading says so plainly, else the printed figure waits
@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize("heading", ["Usage therms (in thousands)", "Usage (therms, '000)", "Usage (000 therms)",
                                     "Usage (thousand therms)", "Usage (000s)"])
def test_plain_thousands_of_therms(tmp_path: Path, suffix: str, heading: str) -> None:
    head = [heading, "Unit"] if heading == "Usage (000s)" else [heading]
    row = [1250, "therms"] if heading == "Usage (000s)" else [1250]
    assert _read(tmp_path, suffix, head, [row, row]) == _both(125000, OK)


@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize(("heading", "value"), [("Usage (million therms)", 125), ("Usage (hundred therms)", 125)])
def test_another_multiplier_is_never_read_silently(tmp_path: Path, suffix: str, heading: str, value: float) -> None:
    got = _read(tmp_path, suffix, [heading], [[1250], [1250]])
    assert got and all(flags == HELD and v == value for v, flags in got) or got == _both(value * 10**6, OK)


@pytest.mark.parametrize("suffix", FORMATS)
def test_thousand_cubic_meters(tmp_path: Path, suffix: str) -> None:
    got = _read(tmp_path, suffix, ["Usage (thousand cubic meters)"], [[12], [12]])
    plain = _read(tmp_path, suffix, ["Usage (cubic meters)"], [[12000], [12000]])
    assert got == plain


@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize("heading", ["Usage (kWh, '000)", "Usage kWh (in thousands)", "Usage (000 kWh)",
                                     "Usage (thousand kWh)"])
def test_plain_thousands_of_kwh(tmp_path: Path, suffix: str, heading: str) -> None:
    assert _read(tmp_path, suffix, [heading], [[1250], [1250]], kind=ELECTRIC) == _both(1250, OK)


@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize("heading", ["Usage (million kWh)", "Usage (hundred kWh)"])
def test_another_multiplier_of_kwh_is_never_read_silently(tmp_path: Path, suffix: str, heading: str) -> None:
    got = _read(tmp_path, suffix, [heading], [[1250], [1250]], kind=ELECTRIC)
    assert all("unit_ambiguous" in flags and v == 1.25 for v, flags in got) or got == _both(1250000, OK)


# 4 and 5
@pytest.mark.parametrize("suffix", FORMATS)
def test_a_multiplied_month_table_is_not_called_unread(tmp_path: Path, suffix: str) -> None:
    rows = [("Quarry Lane boiler house natural gas usage 2025",), ("Month", "Usage (thousand therms)"),
            ("January", 1250), ("February", 900)]
    path = _write(tmp_path, STATIONARY, suffix, rows)
    result = PipelineOrchestrationService(pipeline_repository=_NullRepository()).process_local_document(
        local_file_path=str(path), engagement_id="e", evidence_id="ev", document_id="d", processing_run_id="r",
        persist_run=False, canonical_type_id_override=STATIONARY)
    got = [(float(i["normalized_value"]), "period_rows_not_read" in (i.get("validation_flags") or []))
           for i in result["extraction_result"]["items"]
           if i["field_name"] == "activity_quantity" and i["normalized_value"] is not None]
    # a CSV file and a PDF are read with no unit here (flagged unit_missing): the printed figure waits for a person
    assert got == ([(125000, False), (90000, False)] if suffix == "xlsx" else [(1250, False), (900, False)])
    held = ["unit_ambiguous" in (i.get("validation_flags") or []) for i in result["extraction_result"]["items"]
            if i["field_name"] == "activity_quantity" and i["normalized_value"] is not None]
    assert held == [suffix != "xlsx"] * 2


@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize("note", ["Number of customers (000s)", "Population served in thousands"])
def test_a_note_about_something_else_flags_nothing(tmp_path: Path, suffix: str, note: str) -> None:
    assert _read(tmp_path, suffix, ["Usage (therms)"], [[1250], [1250]], note=note) == _both(125, OK)


@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize("note", ["Numbers in thousands", "Natural gas in thousands", "All in thousands"])
def test_a_note_that_may_be_about_the_usage_still_waits(tmp_path: Path, suffix: str, note: str) -> None:
    assert _read(tmp_path, suffix, ["Usage (therms)"], [[1250], [1250]], note=note) == _both(125, HELD)


# ordinary files, unchanged
@pytest.mark.parametrize("suffix", FORMATS)
@pytest.mark.parametrize(("heading", "value"), [("Usage (therms)", 125), ("Usage (CCF)", None), ("Usage (MMBtu)", 1250)])
def test_an_ordinary_gas_table(tmp_path: Path, suffix: str, heading: str, value: float | None) -> None:
    got = _read(tmp_path, suffix, [heading], [[1250], [1250]])
    assert len(got) == 2 and all(flags == OK for _, flags in got)
    assert value is None or got == _both(value, OK)


@pytest.mark.parametrize("suffix", FORMATS)
def test_an_ordinary_electricity_table(tmp_path: Path, suffix: str) -> None:
    assert _read(tmp_path, suffix, ["Usage (kWh)"], [[1250], [1250]], kind=ELECTRIC) == _both(1.25, OK)
