"""PRO-161: the year of the figures is the year they were used in, not the year the document was prepared in.

Fictional usage download, no network and no database."""

from __future__ import annotations

from calendar import monthrange
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

from backend.app.services import printed_total
from backend.app.services.parser_service import ParserService

THERMS = (510, 470, 400, 260, 150, 90)


def _file(tmp_path: Path, label: str) -> dict[str, Any]:
    book = Workbook()
    sheet = book.active
    sheet.title = "Usage"
    sheet.append(["Usage download, prepared January 9, 2026"])
    sheet.append(["Billing month", "Therms billed"])
    for n, therms in enumerate(THERMS, 1):
        sheet.append([f"Month {n}", therms])
    sheet.append([label, sum(THERMS)])
    path = tmp_path / "usage.xlsx"
    book.save(path)
    return ParserService()._read_document(path, "document::d", "t", None, None)


def _items(dates: dict[str, str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for n, therms in enumerate(THERMS, 1):
        cell = f"B{n + 2}"
        values: dict[str, Any] = {"activity_quantity": therms, **{k: v.format(m=n, d=monthrange(2025, n)[1]) for k, v in dates.items()}}
        for name, value in values.items():
            items.append({"field_name": name, "record_index": n, "candidate_id": f"{name}-{n}", "document_id": "document::d",
                          "raw_value": str(value), "normalized_value": value, "unit": "therms" if name == "activity_quantity" else None,
                          "source_reference": {"sheet_name": "Usage", "cell_or_range": cell, "text_snippet": str(value),
                                               "parser_block_ids": [f"openpyxl-Usage-{cell}"]}})
    return items


def _totals(tmp_path: Path, label: str, dates: dict[str, str]) -> list[str]:
    result = printed_total.noted({"items": _items(dates)}, _file(tmp_path, label))
    return [i["source_reference"][printed_total.KEY]["number"] for i in result["items"] if printed_total.KEY in i["source_reference"]]


PERIOD = {"service_period_start": "2025-{m:02d}-01", "service_period_end": "2025-{m:02d}-{d}"}
SINGLE = {"transaction_date": "2025-{m:02d}-05"}


@pytest.mark.parametrize("used", [PERIOD, SINGLE])
@pytest.mark.parametrize("written", [{}, {"statement_date": "2026-01-09"}, {"due_date": "2026-01-30"}])
def test_a_document_prepared_the_year_after_keeps_its_total(tmp_path: Path, used: dict[str, str], written: dict[str, str]) -> None:
    assert _totals(tmp_path, "Total 2025", {**used, **written}) == ["1880"]


@pytest.mark.parametrize("label", ["Total 2026", "Total 2024"])
def test_a_total_of_another_year_is_still_not_theirs(tmp_path: Path, label: str) -> None:
    assert _totals(tmp_path, label, {**PERIOD, "statement_date": "2026-01-09"}) == []


def test_the_statement_date_counts_when_there_is_no_other(tmp_path: Path) -> None:
    assert _totals(tmp_path, "Total 2025", {"statement_date": "2025-12-31"}) == ["1880"]
    assert _totals(tmp_path, "Total 2024", {"statement_date": "2025-12-31"}) == []
