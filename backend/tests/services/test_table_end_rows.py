"""Where a usage table ends: lines under its Total, tables with no dates, and quarter, half-year and year rows beside
their months."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from backend.tests.services.test_blank_quantity_rows import FORMATS, KINDS, _records


def _values(kind: str, folder: Path, rows: list[list[object]], fmt: str = "csv") -> list[float | None]:
    found = [r["activity_quantity"]["normalized_value"] for r in _records(kind, folder, rows, fmt)]
    return [None if v is None else round(v / KINDS[kind][4], 6) for v in found]  # as printed


def _head(kind: str) -> list[object]:
    return ["Start date", "End date", f"Usage ({KINDS[kind][3]})"]


def _month(q: int, value: object, year: int = 2025) -> list[object]:
    return [f"{year}-{q:02d}-01", f"{year}-{q:02d}-28", value]


@pytest.mark.parametrize("line", ["Payment received", "Late fee", "Balance forward", "Deposit", "Sales tax"])
def test_a_dated_line_about_money_under_the_total_is_not_usage(tmp_path: Path, line: str) -> None:
    rows = [_head("gas"), _month(1, 100), _month(2, 110), _month(3, 120), ["Total", "", 330], [line, "2025-04-05", 120]]
    assert _values("gas", tmp_path, rows) == [100, 110, 120]


@pytest.mark.parametrize("figure", [120, -40])
def test_a_dated_number_under_the_total_that_cannot_be_told_apart_is_never_counted(tmp_path: Path, figure: int) -> None:
    rows = [_head("gas"), _month(1, 100), _month(2, 110), _month(3, 120), ["Total", "", 330],
            ["2025-09-17", "", figure]]
    assert sum(v or 0 for v in _values("gas", tmp_path, rows)) == 330


@pytest.mark.parametrize("fmt", FORMATS)
def test_a_month_under_the_total_is_still_read(tmp_path: Path, fmt: str) -> None:
    rows = [_head("gas"), _month(1, 100), _month(2, 110), _month(3, 120), ["Total", "", 330], _month(4, 130)]
    assert _values("gas", tmp_path, rows, fmt) == [100, 110, 120, 130]


@pytest.mark.parametrize("header", [["Meter", "Usage (therms)"], ["Site", "Therms"]])
def test_a_table_with_no_dates_is_read_past_a_blank(tmp_path: Path, header: list[str]) -> None:
    names = ["M-1", "M-2", "M-3"] if header[0] == "Meter" else ["North Plant", "South Plant", "East Plant"]
    rows = [header, *[[n, v] for n, v in zip(names, [100, "", 300])]]
    assert _values("gas", tmp_path, rows) == [100, None, 300]


@pytest.mark.parametrize("below", [["Rate per therm", "0.85"], ["Summary", "900"], ["Delivery charge", "$12.00"]])
def test_a_block_under_a_table_with_no_dates_stays_out(tmp_path: Path, below: list[str]) -> None:
    rows = [["Meter", "Usage (therms)"], ["M-1", 100], ["M-2", 200], ["M-3", ""], below]
    assert [v for v in _values("gas", tmp_path, rows) if v] == [100, 200]


def _named(q: int) -> str:
    return date(2025, q, 1).strftime("%B %Y")


def _with_quarters(kind: str, header: str, blank: tuple[int, ...] = ()) -> list[list[object]]:
    rows: list[list[object]] = [[header, f"Usage ({KINDS[kind][3]})", "Cost"]]
    for q in range(12):
        month = q + 1
        rows.append([_named(month), "" if month in blank else 100, "$5.00"])
        if month % 3 == 0:
            rows.append([f"Q{month // 3} 2025", 300 - 100 * sum(month - b in (0, 1, 2) for b in blank), "$15.00"])
    return rows


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("header", ["Month", "Billing month", "Period"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_quarter_rows_beside_their_months_are_not_counted_again(tmp_path: Path, kind: str, header: str, fmt: str) -> None:
    assert _values(kind, tmp_path, _with_quarters(kind, header), fmt) == [100] * 12


@pytest.mark.parametrize("kind", list(KINDS))
def test_a_blank_month_beside_quarter_rows_stays_and_reading_goes_on(tmp_path: Path, kind: str) -> None:
    values = _values(kind, tmp_path, _with_quarters(kind, "Month", blank=(6,)))
    assert values == [100] * 5 + [None] + [100] * 6


def test_half_year_and_year_rows_beside_their_months_are_left_out(tmp_path: Path) -> None:
    months = [[_named(q), 100, "$5"] for q in range(1, 13)]
    rows = [["Month", "Usage (therms)", "Cost"], *months[:6], ["H1 2025", 600, "$1"], *months[6:],
            ["H2 2025", 600, "$1"], ["2025", 1200, "$1"]]
    assert _values("gas", tmp_path, rows) == [100] * 12


def test_a_quarter_or_year_whose_months_are_not_listed_is_read(tmp_path: Path) -> None:
    months = [[_named(q), 100, "$5"] for q in range(1, 4)]
    rows = [["Month", "Usage (therms)", "Cost"], *months, ["Q2 2025", 310, "$1"], ["Q3 2025", 320, "$1"],
            ["2024", 1100, "$1"]]
    assert _values("gas", tmp_path, rows) == [100, 100, 100, 310, 320, 1100]
    two = [["Month", "Usage (therms)"], *[r[:2] for r in months], ["Q2 2025", 310]]
    found = _records("gas", tmp_path, two)
    assert [r["activity_quantity"]["raw_value"] for r in found] == ["100", "100", "100", "310"]


def test_a_blank_quarter_in_a_table_of_quarters_does_not_end_it(tmp_path: Path) -> None:
    rows = [["Quarter", "Usage (therms)", "Cost"], ["Q1 2025", 300, "$1"], ["Q2 2025", "", "$1"],
            ["Q3 2025", 320, "$1"], ["Q4 2025", 330, "$1"]]
    assert _values("gas", tmp_path, rows) == [300, None, 320, 330]


@pytest.mark.parametrize("figure, kept", [(1278, False), (5000, True)])
def test_a_dated_year_line_is_left_out_only_when_it_adds_up_the_months(tmp_path: Path, figure: int, kept: bool) -> None:
    rows = [_head("gas"), *[_month(q, 100 + q) for q in range(1, 13)], ["2025-01-01", "2025-12-31", figure]]
    assert (figure in _values("gas", tmp_path, rows)) is kept
