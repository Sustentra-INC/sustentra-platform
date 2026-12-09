"""B5: three monthly gas bills in one PDF, each printing "Service period From: <date> To: <date>" on one line.

The bundle splitter only counted a labelled period whose value began with a date, so a period written
"From: Apr 01, 2025 To: Apr 30, 2025" was not seen and the file gave one record (the first bill). These
blocks are laid out like the fictional Boise depot bundle (one bill per page, one text line per cell).
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.app.services.statement_segments import statement_period
from backend.app.services.stationary_combustion_extractor import Cell, Row

BILLS = [("Apr", "04", "30", 5130, "GGE-2504"), ("May", "05", "31", 3460, "GGE-2505"), ("Jun", "06", "30", 2180, "GGE-2506")]


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")


def _lines(page: int, lines: list[list[str]]) -> list[dict[str, Any]]:
    blocks = []
    for n, cells in enumerate(lines):
        for m, text in enumerate(cells):
            blocks.append({"block_id": f"p{page}-{n}-{m}", "page_number": page, "text": text, "confidence": 0.95,
                           "bounding_box": {"left": 0.05 + m * 0.3, "top": 0.05 + n * 0.03, "width": 0.2, "height": 0.012},
                           "source_reference_id": None})
    return blocks


def _bill(page: int, month: str, mm: str, last: str, therms: int, number: str) -> list[dict[str, Any]]:
    return _lines(page, [
        ["Gemline Gas & Electric", "STATEMENT OF ACCOUNT"], ["NATURAL GAS SERVICE"],
        ["Account number", "GGE-61-0047712"], ["Statement no.", f"{number}-0047712"], ["Meter number", "GM-55102"],
        [f"Service period From: {month} 01, 2025 To: {month} {last}, 2025 (30 days)"],
        ["METER READINGS AND USAGE"],
        ["Meter", "Prev. read date", "Curr. read date", "Usage (therms)"],
        ["GM-55102", f"{month} 01, 2025", f"{month} {last}, 2025", f"{therms:,}"],
        ["CHARGES FOR THIS PERIOD"], ["Description", "Quantity", "Rate", "Amount"],
        ["Gas commodity charge", f"{therms:,} therms", "$0.5207", "$2,671.19"],
        [f"Total therms used: {therms:,} therms", "TOTAL AMOUNT DUE $3,959.44"]])


def _terms(page: int) -> list[dict[str, Any]]:
    return _lines(page, [["Terms and conditions"], ["Payment is due by the date shown on the front of this bill."],
                         ["Late payments may be charged interest."]])


def _read(blocks: list[dict[str, Any]], targets: list[dict]) -> list[dict[str, Any]]:
    output = {"document_id": "DOC-1", "pages": [], "text_blocks": blocks, "tables": [], "key_value_pairs": [],
              "source_references": []}
    outcome = StationaryCombustionExtractor().extract(output, targets, "EV-1")
    records: dict[Any, dict[str, Any]] = {}
    for candidate in outcome.candidates:
        records.setdefault(candidate["record_index"], {})[candidate["field_name"]] = candidate
    return [records[key] for key in sorted(records, key=lambda k: (k is None, k))]


def _mmbtu(record: dict[str, Any]) -> float:
    return float(record["activity_quantity"]["normalized_value"])


def test_a_from_to_period_line_is_a_statement_period() -> None:
    row = Row(cells=[Cell("Service period From: Apr 01, 2025 To: Apr 30, 2025 (30 days)", 1, None, None, None, None, 1)],
              page=1, index=0)
    assert statement_period(row) == ("2025-04-01", "2025-04-30")


def test_three_bills_in_one_pdf_give_three_records(targets: list[dict]) -> None:
    blocks = [b for n, bill in enumerate(BILLS, start=1) for b in _bill(n, bill[0], bill[1], bill[2], bill[3], bill[4])]
    records = _read(blocks, targets)
    assert len(records) == 3
    assert [_mmbtu(r) for r in records] == pytest.approx([513, 346, 218])
    assert [(r["service_period_start"]["normalized_value"], r["service_period_end"]["normalized_value"])
            for r in records] == [("2025-04-01", "2025-04-30"), ("2025-05-01", "2025-05-31"), ("2025-06-01", "2025-06-30")]
    assert [r["activity_quantity"]["source_reference"]["page_number"] for r in records] == [1, 2, 3]


def test_a_bill_with_a_terms_page_is_one_record(targets: list[dict]) -> None:
    blocks = _bill(1, "Apr", "04", "30", 5130, "GGE-2504") + _terms(2)
    records = _read(blocks, targets)
    assert len(records) == 1 and _mmbtu(records[0]) == pytest.approx(513)


def test_a_bill_with_a_twelve_month_usage_history_is_one_record(targets: list[dict]) -> None:
    months = ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]
    history = _lines(2, [["Usage history (prior 12 months)"], ["Month", "Therms"]]
                     + [[f"{m} 2024", f"{1000 + 10 * n:,}"] for n, m in enumerate(months)]
                     + [["Prior period", "From: Mar 01, 2024 To: Mar 31, 2024"]])
    blocks = _bill(1, "Apr", "04", "30", 5130, "GGE-2504") + history
    records = _read(blocks, targets)
    assert len(records) == 1 and _mmbtu(records[0]) == pytest.approx(513)
    assert records[0]["service_period_start"]["normalized_value"] == "2025-04-01"
