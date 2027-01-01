"""PRO-137: a month's row with nothing entered made the reader drop every later month (made-up data)."""

from __future__ import annotations

import calendar
from pathlib import Path

import openpyxl
import pytest

from backend.app.services.electricity_extractor import CANONICAL_TYPE_ID as ELECTRIC_ID
from backend.app.services.electricity_extractor import ElectricityExtractor
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import CANONICAL_TYPE_ID as MOBILE_ID
from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import CANONICAL_TYPE_ID, StationaryCombustionExtractor

MONTHS = ["January", "February", "March", "April", "May", "June"]
READERS = [(StationaryCombustionExtractor, CANONICAL_TYPE_ID, "Natural gas usage", "Usage (therms)"),
           (ElectricityExtractor, ELECTRIC_ID, "Electricity usage", "Usage (kWh)"),
           (MobileCombustionExtractor, MOBILE_ID, "Fleet fuel", "Diesel gallons")]


def _read(tmp_path: Path, reader: type, type_id: str, rows: list[list]) -> list[dict]:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "year.xlsx"
    book.save(path)
    parsed = ParserService().parse_document(str(path), "D", "R")
    out = reader().extract(parsed, ExtractionTargetService().get_targets_for_canonical_type(type_id), "EV")
    records: dict[int, dict] = {}
    for c in out.candidates:
        records.setdefault(c["record_index"], {})[c["field_name"]] = c["normalized_value"]
    return list(records.values())


def _row(month: int, value: float) -> list:
    last = calendar.monthrange(2024, month)[1]
    return [MONTHS[month - 1], f"2024-{month:02d}-01", f"2024-{month:02d}-{last}", value]


@pytest.mark.parametrize(("reader", "type_id", "title", "header"), READERS)
@pytest.mark.parametrize("blank", [["March"], ["March", None, None, None], ["March", "-", "-", "-"]])
@pytest.mark.parametrize("closing", ["Total", "Sum", "Grand total"])
def test_the_months_after_a_blank_one_are_read(tmp_path: Path, reader: type, type_id: str, title: str, header: str,
                                               blank: list, closing: str) -> None:
    rows = [[f"{title} 2024 (made up)"], ["Month", "Start date", "End date", header], _row(1, 101), _row(2, 102), blank,
            _row(4, 104), _row(5, 105), _row(6, 106), [closing, None, None, 518]]
    records = _read(tmp_path, reader, type_id, rows)
    assert [r["service_period_start"][5:7] for r in records] == ["01", "02", "04", "05", "06"]


def test_blank_months_first_together_and_after_a_row_with_no_quantity(tmp_path: Path) -> None:
    reader, type_id, title, header = READERS[0]
    head = [[f"{title} 2024 (made up)"], ["Month", "Start date", "End date", header]]
    records = _read(tmp_path, reader, type_id, head + [["January"], _row(2, 102), ["March"], ["April"], _row(5, 105)])
    assert [r["service_period_start"][5:7] for r in records] == ["02", "05"]
    no_quantity = [MONTHS[1], "2024-02-01", "2024-02-29", None]
    records = _read(tmp_path, reader, type_id, head + [_row(1, 101), no_quantity, ["March"], _row(4, 104)])
    assert [(r["service_period_start"][5:7], r["activity_quantity"] is None) for r in records] == [
        ("01", False), ("02", True), ("04", False)]
