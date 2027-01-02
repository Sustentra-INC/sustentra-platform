"""Use printed beside the use that was read and left out of it is said, never silent (``unread_usage``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.tests.services.test_scale_marks import _items

GAS, POWER = "Ridge Dairy natural gas statement", "Ridge Dairy electricity usage 2025"
DATES = ["01/01/2025", "01/31/2025"]


def _said(tmp_path: Path, reader: str, rows: list[list[Any]]) -> set[bool]:
    return {"period_rows_not_read" in i["validation_flags"] for i in _items(tmp_path, reader, rows) if i["field_name"] == "activity_quantity"}


def test_the_other_part_of_the_day_is_said(tmp_path: Path) -> None:
    head = ["Meter", "Start date", "End date"]
    assert _said(tmp_path, "electricity", [[POWER], [*head, "Peak", "Off-Peak", "Shoulder"],
                                           ["", "", "", "kWh", "kWh", "kWh"], ["M-3", *DATES, "640", "210", "90"]]) == {True}
    assert _said(tmp_path, "electricity", [[POWER], [*head, "Peak", "Off-Peak", "Total"], ["", "", "", "kWh", "kWh", "kWh"],
                                           ["M-3", *DATES, "640", "210", "850"]]) == {False}


def test_the_other_site_on_the_line_is_said(tmp_path: Path) -> None:
    rows = [[GAS], ["Service period 01/01/2025 to 01/31/2025"], ["Mill", "Annex"], ["Usage: 640 therms", "Usage: 210 therms"]]
    assert _said(tmp_path, "stationary", rows) == {True}


@pytest.mark.parametrize(("title", "heads", "figure", "said"), [
    ("Annex", ["Meter", "Start date", "End date", "Therms used"], "210", True),
    ("", ["Meter", "Start date", "End date", "Usage (therms)"], "210", True),
    ("Prior year comparison", ["Meter", "Start date", "End date", "Therms used"], "210", False),
    ("Annex", ["Meter", "Start date", "End date", "Therms used"], "640", False)])  # the same figure printed again
def test_a_second_table_with_the_same_columns_is_said(tmp_path: Path, title: str, heads: list[str], figure: str, said: bool) -> None:
    rows = [[GAS], ["Meter", "Start date", "End date", "Usage (therms)"], ["M-3", *DATES, "640"], [title], heads, ["M-3", *DATES, figure]]
    assert _said(tmp_path, "stationary", rows) == {said}


@pytest.mark.parametrize("beside", ["Average daily therms", "Previous therms", "Metered therms", "Contract therms"])
def test_a_column_that_is_no_further_use_is_not(tmp_path: Path, beside: str) -> None:
    rows = [[GAS], ["Meter", "Start date", "End date", "Usage (therms)", beside], ["M-3", *DATES, "640", "21"]]
    assert _said(tmp_path, "stationary", rows) == {False}
