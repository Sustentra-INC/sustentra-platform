"""A date cell reads as the sheet prints it in the source pane; the text that is read stays as it was."""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path

import pytest
from openpyxl import Workbook

from backend.app.services.cell_dates import shown_date
from backend.app.services.document_content_service import document_content, document_content_at


def _book(tmp_path: Path) -> Path:
    book = Workbook()
    sheet = book.active
    sheet.title = "Log"
    cells = [
        (datetime(2025, 1, 1), "yyyy-mm-dd"),  # A: date only
        (datetime(2025, 1, 31, 14, 30), "d mmm yyyy h:mm"),  # B: date with time
        ("2025-01-01T00:00:00", "General"),  # C: a text that looks like a date
        (0.15, "0%"),  # D: a percentage
        (1234.5, '"$"#,##0.00'),  # E: a currency
        (None, "yyyy-mm-dd"),  # F: empty
        (datetime(2025, 3, 4), "mm-dd-yy"),  # G: Excel's locale short date
    ]
    for column, (value, number_format) in enumerate(cells, start=1):
        cell = sheet.cell(row=2, column=column, value=value)
        cell.number_format = number_format
    path = tmp_path / "dates.xlsx"
    book.save(path)
    return path


AS_READ = ["2025-01-01T00:00:00", "2025-01-31T14:30:00", "2025-01-01T00:00:00", "0.15", "1234.5", None,
           "2025-03-04T00:00:00"]
SHOWN = {"0": "2025-01-01", "1": "31 Jan 2025 14:30", "6": "2025-03-04"}


@pytest.mark.parametrize("all_sheets", [False, True])
def test_a_date_cell_is_shown_as_the_sheet_prints_it_and_read_as_before(tmp_path: Path, all_sheets: bool) -> None:
    (row,) = document_content(_book(tmp_path), all_sheets=all_sheets)["sheets"][0]["rows"]
    assert row["cells"] == AS_READ
    assert row["shown"] == SHOWN


def test_the_window_opened_at_a_cell_shows_dates_too(tmp_path: Path) -> None:
    content = document_content_at(_book(tmp_path), None, "Log", "A2")
    (row,) = content["sheets"][0]["rows"]
    assert row["cells"] == AS_READ
    assert row["shown"] == SHOWN
    assert content["focus"]["value"] == "2025-01-01T00:00:00"


def test_a_row_without_dates_carries_nothing_new(tmp_path: Path) -> None:
    path = tmp_path / "log.csv"
    path.write_text("date,litres\n2025-01-01T00:00:00,12\n")
    rows = document_content(path)["sheets"][0]["rows"]
    assert [sorted(row) for row in rows] == [["cells", "number"], ["cells", "number"]]


@pytest.mark.parametrize(("value", "number_format", "text"), [
    (datetime(2025, 1, 1), None, "2025-01-01"),
    (datetime(2025, 1, 1, 9, 5), None, "2025-01-01 09:05"),
    (datetime(2025, 1, 1, 9, 5, 7), "General", "2025-01-01 09:05:07"),
    (date(2025, 1, 1), None, "2025-01-01"),
    (time(14, 30), None, "14:30"),
    (datetime(2025, 1, 5), "dd/mm/yyyy", "05/01/2025"),
    (datetime(2025, 1, 5), "m/d/yyyy", "1/5/2025"),
    (datetime(2025, 1, 5), "d-mmm-yy", "5-Jan-25"),
    (datetime(2025, 1, 5), "[$-409]mmmm d, yyyy;@", "January 5, 2025"),
    (datetime(2025, 1, 5), 'dddd" the "d', "Sunday the 5"),
    (datetime(2025, 1, 5), "mmm\\-yyyy", "Jan-2025"),
    (datetime(2025, 1, 5, 14, 3), "yyyy-mm-dd h:mm AM/PM", "2025-01-05 2:03 PM"),
    (time(0, 5, 9), "mm:ss", "05:09"),
    (datetime(2025, 1, 5), "[$-F800]dddd, mmmm dd, yyyy", "2025-01-05"),
    (datetime(2025, 1, 5), "[$-40C]d mmmm yyyy", "2025-01-05"),
    (datetime(2025, 1, 5, 14, 30), "m/d/yy h:mm", "2025-01-05 14:30"),
    (time(14, 30), "[h]:mm", "14:30"),
    (datetime(2025, 1, 5), 'yyyy"年"m"月"', "2025年1月"),
])
def test_the_printed_text(value: date | time, number_format: str | None, text: str) -> None:
    assert shown_date(value, number_format) == text
