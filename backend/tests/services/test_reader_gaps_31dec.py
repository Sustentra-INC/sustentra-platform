"""Gaps left open by the reader fixes of 31 Dec (made-up data): remarks under a table, weights in common layouts,
plain invoice lines."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services import mobile_combustion_extractor as mobile
from backend.app.services import stationary_combustion_extractor as stationary
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService


def _read(tmp_path: Path, rows: list[list[Any]], module: Any = stationary) -> list[dict[str, Any]]:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "log.xlsx"
    book.save(path)
    reader = (module.MobileCombustionExtractor if module is mobile else module.StationaryCombustionExtractor)()
    targets = ExtractionTargetService().get_targets_for_canonical_type(module.CANONICAL_TYPE_ID)
    outcome = reader.extract(ParserService().parse_document(path, "D", "R"), targets, "EV")
    records: dict[int, dict[str, Any]] = {}
    for c in outcome.candidates:
        records.setdefault(c["record_index"], {})[c["field_name"]] = c["normalized_value"]
    return list(records.values())


def _quantities(records: list[dict[str, Any]]) -> list[float]:
    return [r["activity_quantity"] for r in records if r.get("activity_quantity") is not None]


@pytest.mark.parametrize("module", [stationary, mobile])
@pytest.mark.parametrize("first", ["Date", "Vehicle"])
@pytest.mark.parametrize("remark", [["Note", "Gate code 1234"], ["Remarks:", "PO 4411 attached"],
                                    ["Account", "Number 88123"], ["Comments", "555 ext 2"]])
def test_a_remark_under_a_table_is_not_a_quantity(tmp_path: Path, module: Any, first: str, remark: list[str]) -> None:
    keys = ["2025-01-05", "2025-02-05"] if first == "Date" else ["TRK-1", "TRK-2"]
    rows = [[first, "Diesel gallons"], [keys[0], 100], [keys[1], 100]]
    for gap in ([], [[]]):
        assert _quantities(_read(tmp_path, rows + gap + [remark], module)) == [100, 100]


@pytest.mark.parametrize("figure", ["est 500", "approx. 500", "Actual 500", "500 delivered", "gal 500"])
def test_a_figure_with_its_usual_words_is_still_read(tmp_path: Path, figure: str) -> None:
    rows = [["Vehicle", "Diesel gallons"], ["TRK-1", 100], ["TRK-2", figure]]
    assert _quantities(_read(tmp_path, rows)) == [100, 500]


def test_a_number_inside_words_is_not_the_lines_figure(tmp_path: Path) -> None:
    rows = [["Date", "Diesel gallons"], ["2025-01-05", 100], ["2025-02-05", "see ticket 88"], ["2025-03-05", 100]]
    records = _read(tmp_path, rows)
    assert _quantities(records) == [100, 100] and len(records) == 3
