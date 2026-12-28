"""A bill's meter detail table (meter, readings, kWh used) is one record per meter; its printed total is no record."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf
import pytest

from backend.app.services import electricity_extractor as elec
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.tests.services.test_utility_bill_layouts import _records

SITE_A = ("Alder Works\n40 Kiln Lane, Brookfield, OH 44001\n"
          "Lakeside Power account 550-1200-7710 Service May 1 to May 31, 2025\n"
          "Meter\tPrevious read\tCurrent read\tMultiplier\tkWh used\n"
          "LP-1001\t100\t200\t100\t10,000\nLP-1002\t300\t350\t100\t5,000\nAlder Works usage\t15,000\n")
SITE_B = ("Birch Depot\n9 Dock Road, Fairport, OH 44002\n"
          "Ridge Electric account 8800-34001 Service May 1 to May 31, 2025\n"
          "Meter\tPrevious read\tCurrent read\tMultiplier\tkWh used\n"
          "RE-7\t10\t80\t100\t7,000\nBirch Depot usage\t7,000\n")
HEAD = "Unity Consolidated Billing\nStatement date June 6, 2025\nElectricity this period\t22,000 kWh\n"


def _found(records: list[dict[str, dict]], field: str) -> list[Any]:
    return [r[field]["normalized_value"] if field in r else None for r in records]


def _read_all(text: str) -> list[dict[str, dict]]:
    return _records(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, text)


def test_two_sites_each_give_their_meters_their_own_address_account_and_dates() -> None:
    records = _read_all(HEAD + SITE_A + SITE_B)
    assert _found(records, "activity_quantity") == [10, 5, 7]
    assert _found(records, "meter_number") == ["LP-1001", "LP-1002", "RE-7"]
    assert _found(records, "account_number") == ["550-1200-7710", "550-1200-7710", "8800-34001"]
    assert _found(records, "facility_name") == ["Alder Works", "Alder Works", "Birch Depot"]
    assert _found(records, "service_address")[2].startswith("9 Dock Road")
    assert _found(records, "service_period_start") == ["2025-05-01"] * 3


def test_a_meter_listed_twice_or_a_total_that_does_not_add_up_is_left_to_the_other_reads() -> None:
    extractor = elec.ElectricityExtractor()
    for text in (HEAD + SITE_A.replace("LP-1002", "LP-1001"), HEAD + SITE_A.replace("15,000", "16,000")):
        assert extractor._meter_records(extractor._rows(
            {"pages": [{"page_number": 1, "text": text}], "tables": [], "text_blocks": [
                {"block_id": "b1", "page_number": 1, "text": text}]})) == []


def test_a_side_column_and_a_history_table_give_one_record_per_meter(tmp_path: Path) -> None:
    pdf = pymupdf.open()
    page = pdf.new_page()

    def line(y: float, *cells: tuple[float, str]) -> None:
        for x, text in cells:
            page.insert_text((x, y), text, fontsize=9)

    side, main = 30.0, 190.0
    line(40, (side, "Lakeside Power"))
    line(60, (side, "Payment advice"), (main, "Payment received February 3, 2025"), (520, "-$900.00"))
    line(90, (main, "Meter"), (290, "Previous"), (350, "Current"), (420, "Multiplier"), (500, "kWh used"))
    line(104, (side, "550-1200-7710"), (main, "LP-1001"), (290, "100"), (350, "200"), (420, "100"), (500, "10,000"))
    line(118, (main, "LP-1002"), (290, "300"), (350, "350"), (420, "100"), (500, "5,000"))
    line(132, (main, "Total, both meters"), (500, "15,000"))
    line(160, (side, "CUSTOMER"), (main, "Transmission service"), (400, "15,000 kWh"), (500, "$150.00"))
    line(180, (side, "Alder Works"))
    line(220, (main, "Usage history"))
    line(236, (main, "Period"), (300, "kWh"))
    for n, (month, used) in enumerate((("Dec 2024", "14,100"), ("Jan 2025", "14,500"), ("Feb 2025", "15,000"))):
        line(250 + 14 * n, (main, month), (300, used))
    path = tmp_path / "bill.pdf"
    pdf.save(path)

    parsed = ParserService().parse_document(path, document_id="D", processing_run_id="R")
    targets = ExtractionTargetService().get_targets_for_canonical_type(elec.CANONICAL_TYPE_ID)
    candidates = elec.ElectricityExtractor().extract(parsed, targets, "EV-1").candidates
    by_record: dict[Any, dict[str, Any]] = {}
    for c in candidates:
        by_record.setdefault(c["record_index"], {})[c["field_name"]] = c
    records = list(by_record.values())
    assert _found(records, "activity_quantity") == [10, 5]
    assert _found(records, "meter_number") == ["LP-1001", "LP-1002"]
    for field in ("facility_name", "supplier_name"):  # no charge or payment line is a name
        assert not any("service" in str(v) or "Payment" in str(v) for v in _found(records, field)), field


TWO_SITES = HEAD + SITE_A + SITE_B


def _steps_in(text: str) -> bool:
    extractor = elec.ElectricityExtractor()
    extractor.extract({"document_id": "D", "pages": [{"page_number": 1, "text": text}], "tables": [],
                       "text_blocks": [{"block_id": "b1", "page_number": 1, "text": text}]},
                      ExtractionTargetService().get_targets_for_canonical_type(elec.CANONICAL_TYPE_ID), "EV-1")
    return extractor._metered


@pytest.mark.parametrize("old,new", [
    ("Statement date", "All usage in thousands of kWh\nStatement date"),
    ("10,000\nLP-1002", "10 000\nLP-1002"),
    ("Meter\tPrevious", "Facility\tMeter\tPrevious"),
    ("Meter\tPrevious", "From\tTo\tMeter\tPrevious"),
    ("Statement date", "Unmetered usage\t4,321 kWh\nStatement date"),
], ids=["in thousands", "spaced thousands", "facility column", "date columns", "unmetered usage"])
def test_the_usual_read_stays_where_the_meter_table_does_not_say_everything(old: str, new: str) -> None:
    assert _steps_in(TWO_SITES)
    assert not _steps_in(TWO_SITES.replace(old, new))


def test_a_bill_nothing_else_can_read_stays_held() -> None:
    extractor = elec.ElectricityExtractor()
    extractor._usual_part_records = lambda rows, hint: ([], [])  # type: ignore[method-assign]
    rows = extractor._rows({"pages": [{"page_number": 1, "text": TWO_SITES}], "tables": [], "text_blocks": [
        {"block_id": "b1", "page_number": 1, "text": TWO_SITES}]})
    assert extractor._meter_records(rows) and extractor._part_records(rows, None)[0] == []


LETTERHEAD = "Lakeside Power\n900 Commerce Street, Dallas, TX 75201\n"
TABLE = "Meter\tPrevious read\tCurrent read\tMultiplier\tkWh used\n"


@pytest.mark.parametrize("above", [
    "Service Address\t40 Kiln Lane, Brookfield, OH 44001\n",
    "Facility\tAlder Works\nService Address\t40 Kiln Lane, Brookfield, OH 44001\n",
    "Service Address: 40 Kiln Lane, Brookfield, OH 44001\n",
    "Remit payment to\n",
], ids=["labelled address", "facility and address", "one cell", "remit address"])
def test_a_supplier_letterhead_over_each_table_is_not_taken_as_its_site(above: str) -> None:
    head = LETTERHEAD if not above.startswith("Remit") else above + LETTERHEAD
    text = "".join(head + ("" if above.startswith("Remit") else above) + TABLE + row
                   for row in ("LP-1001\t100\t200\t100\t10,000\nUsage\t10,000\n",
                               "LP-3003\t100\t170\t100\t7,000\nUsage\t7,000\n"))
    assert not _steps_in(text)
