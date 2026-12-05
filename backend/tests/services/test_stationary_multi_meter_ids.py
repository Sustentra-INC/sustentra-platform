"""A bill or log of several meters: which id after a meter's Total starts another meter (fictional workbooks)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

openpyxl = pytest.importorskip("openpyxl")

from backend.app.adapters.parsers.excel_parser import ExcelParser  # noqa: E402
from backend.app.services.extraction_target_service import ExtractionTargetService  # noqa: E402
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor  # noqa: E402

HEADER = ["Meter", "From", "To", "Usage (CCF)"]


def _read(tmp_path: Path, rows: list[list[Any]]) -> list[tuple[str, float]]:
    """(meter id, usage) of every record read, in order."""
    path = tmp_path / "bill.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in [["Natural Gas Service"], *rows]:
        ws.append(row)
    wb.save(path)
    parsed = ExcelParser().parse(path, document_id="D", processing_run_id="R")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
    outcome = StationaryCombustionExtractor().extract(parsed, targets, "EV")
    by_record: dict[Any, dict[str, Any]] = {}
    for c in outcome.candidates:
        by_record.setdefault(c["record_index"], {})[c["field_name"]] = c
    out = []
    for index in sorted(by_record, key=lambda i: (i is None, i or 0)):
        fields = by_record[index]
        if "activity_quantity" in fields:
            meter = fields.get("meter_number")
            out.append((str(meter["normalized_value"]) if meter else "", float(fields["activity_quantity"]["normalized_value"])))
    return out


def _block(meter: Any, usage: int) -> list[list[Any]]:
    return [[meter, "01/01/2025", "01/31/2025", usage], ["Total", None, None, usage]]


def test_digit_length_grows_with_the_same_prefix(tmp_path: Path) -> None:
    rows = [HEADER, *_block("G-9", 300), *_block("G-10", 120)]
    assert _read(tmp_path, rows) == [("G-9", 300.0), ("G-10", 120.0)]  # 300 + 120 = 420


def test_digit_length_grows_with_a_longer_prefix(tmp_path: Path) -> None:
    rows = [HEADER, *_block("MTR-99", 300), *_block("MTR-100", 120)]
    assert _read(tmp_path, rows) == [("MTR-99", 300.0), ("MTR-100", 120.0)]


def test_a_numeric_id_of_another_length_is_not_a_meter(tmp_path: Path) -> None:
    rows = [HEADER, *_block(123456789, 300), *_block(1234567890, 120)]
    assert [q for _, q in _read(tmp_path, rows)] == [300.0]


@pytest.mark.parametrize(
    "ident", ["GM-22", "TAX-1", "FEE-2", "GS-2", "G-9A", "G-09", "G-0009", "G-12", "G-2025", "LATEFEE-1", "P.O.-12345"]
)
def test_only_the_next_number_is_read_after_a_total(tmp_path: Path, ident: str) -> None:
    rows = [HEADER, *_block("G-9", 300), *_block(ident, 120)]
    assert _read(tmp_path, rows) == [("G-9", 300.0)]


def test_a_different_prefix_stays_unread_under_a_meter_header(tmp_path: Path) -> None:
    rows = [HEADER, *_block("G-1", 300), *_block("GM-22", 120)]
    assert _read(tmp_path, rows) == [("G-1", 300.0)]


def test_a_jump_in_the_same_digit_length_class_is_not_read(tmp_path: Path) -> None:
    rows = [HEADER, *_block("G-1", 300), *_block("G-10", 120)]
    assert _read(tmp_path, rows) == [("G-1", 300.0)]


def test_a_repeat_of_the_same_meter_written_differently_is_not_counted_twice(tmp_path: Path) -> None:
    rows = [HEADER, *_block("G-9", 300), *_block("G-10", 120), *_block("G-010", 120)]
    assert _read(tmp_path, rows) == [("G-9", 300.0), ("G-10", 120.0)]


def test_the_next_number_read_is_flagged_for_review(tmp_path: Path) -> None:
    path = tmp_path / "bill.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in [["Natural Gas Service"], HEADER, *_block("G-9", 300), *_block("G-10", 120)]:
        ws.append(row)
    wb.save(path)
    parsed = ExcelParser().parse(path, document_id="D", processing_run_id="R")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
    outcome = StationaryCombustionExtractor().extract(parsed, targets, "EV")
    flagged = {c["record_index"] for c in outcome.candidates if "meter_id_length_differs" in c["validation_flags"]}
    assert flagged == {2}  # G-10 only; G-9 is the first meter


def test_an_account_row_after_a_total_is_not_a_meter(tmp_path: Path) -> None:
    rows = [HEADER, *_block("G-1", 300), ["Account 0012345678", "01/01/2025", "01/31/2025", 120]]
    assert [q for _, q in _read(tmp_path, rows)] == [300.0]


def test_a_bare_account_number_after_a_total_is_not_a_meter(tmp_path: Path) -> None:
    rows = [HEADER, *_block("G-1", 300), ["0012345678", "01/01/2025", "01/31/2025", 120]]
    assert [q for _, q in _read(tmp_path, rows)] == [300.0]


@pytest.mark.parametrize("ident", ["INV-20250101", "ACCT-0012345", "INV-9"])
def test_an_invoice_or_account_id_is_not_a_meter(tmp_path: Path, ident: str) -> None:
    rows = [HEADER, *_block("G-1", 300), [ident, "01/01/2025", "01/31/2025", 120]]
    assert [q for _, q in _read(tmp_path, rows)] == [300.0]


def test_a_total_row_is_never_a_meter(tmp_path: Path) -> None:
    rows = [HEADER, *_block("G-1", 300), *_block("G-2", 120), ["Total", None, None, 420]]
    assert _read(tmp_path, rows) == [("G-1", 300.0), ("G-2", 120.0)]


def _flagged_usage(tmp_path: Path, rows: list[list[Any]]) -> dict[Any, bool]:
    """{usage: flagged} for every quantity read."""
    path = tmp_path / "flags.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in [["Natural Gas Service"], HEADER, *rows]:
        ws.append(row)
    wb.save(path)
    parsed = ExcelParser().parse(path, document_id="D", processing_run_id="R")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
    outcome = StationaryCombustionExtractor().extract(parsed, targets, "EV")
    return {float(c["normalized_value"]): "meter_id_length_differs" in c["validation_flags"]
            for c in outcome.candidates if c["field_name"] == "activity_quantity"}


def test_every_row_of_a_next_number_meter_is_flagged(tmp_path: Path) -> None:
    rows = [["G-9", "01/01/2025", "01/31/2025", 300], ["Total", None, None, 300],
            ["G-10", "01/01/2025", "01/31/2025", 120], ["G-10", "02/01/2025", "02/28/2025", 110],
            ["Total", None, None, 230]]
    assert _flagged_usage(tmp_path, rows) == {300.0: False, 120.0: True, 110.0: True}


def test_a_meter_that_only_matches_an_unconfirmed_one_is_flagged_too(tmp_path: Path) -> None:
    rows = [*_block("G-9", 300), *_block("G-10", 120), *_block("G-11", 80)]
    assert _flagged_usage(tmp_path, rows) == {300.0: False, 120.0: True, 80.0: True}


def test_an_exact_shape_meter_is_not_flagged(tmp_path: Path) -> None:
    rows = [*_block("G-1", 300), *_block("G-2", 120)]
    assert _flagged_usage(tmp_path, rows) == {300.0: False, 120.0: False}


def test_a_blank_meter_cell_inside_a_flagged_block_is_flagged(tmp_path: Path) -> None:
    rows = [["G-9", "01/01/2025", "01/31/2025", 300], ["Total", None, None, 300],
            ["G-10", "01/01/2025", "01/31/2025", 120], [None, "02/01/2025", "02/28/2025", 110],
            ["Total", None, None, 230]]
    assert _flagged_usage(tmp_path, rows) == {300.0: False, 120.0: True, 110.0: True}


def test_a_blank_row_then_another_row_of_the_meter_are_all_flagged(tmp_path: Path) -> None:
    rows = [["G-9", "01/01/2025", "01/31/2025", 300], ["Total", None, None, 300],
            ["G-10", "01/01/2025", "01/31/2025", 120], [None, "02/01/2025", "02/28/2025", 110],
            ["G-10", "03/01/2025", "03/31/2025", 90], ["Total", None, None, 320]]
    assert _flagged_usage(tmp_path, rows) == {300.0: False, 120.0: True, 110.0: True, 90.0: True}


def test_the_flag_ends_at_the_total(tmp_path: Path) -> None:
    rows = [*_block("G-9", 300), *_block("G-10", 120),
            [None, "02/01/2025", "02/28/2025", 50]]
    flags = _flagged_usage(tmp_path, rows)
    assert flags.get(300.0) is False and flags.get(120.0) is True
