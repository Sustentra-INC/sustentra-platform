"""PRO-184: "27 905" in a meter table of text lines, read only when the same figure is printed again with its unit."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import CANONICAL_TYPE_ID, StationaryCombustionExtractor


def _quantities(tmp_path: Path, lines: list[str]) -> list:
    document = pymupdf.open()
    page = document.new_page()
    head = ["Alder Works Gas (made up)", "Meter detail", "Service period: 01/01/2024 - 01/31/2024"]
    for i, line in enumerate(head + lines):
        page.insert_text((50, 50 + 16 * i), line, fontsize=9)
    path = tmp_path / "bill.pdf"
    document.save(path)
    out = StationaryCombustionExtractor().extract(
        ParserService().parse_document(str(path), "D", "R"),
        ExtractionTargetService().get_targets_for_canonical_type(CANONICAL_TYPE_ID), "EV")
    return [c["normalized_value"] for c in out.candidates if c["field_name"] == "activity_quantity"]


def test_a_spaced_figure_printed_again_with_its_unit_is_read_whole(tmp_path: Path) -> None:
    lines = ["Meter Previous Present Therms", "M1 10 000 37 905 27 905", "Therms billed this period: 27 905 therms"]
    assert _quantities(tmp_path, lines) == [2790.5]  # 27,905 therms in MMBtu, never the last group (905)


@pytest.mark.parametrize("lines", [
    ["Therms billed this period: 27 905 therms"],
    ["M1 10 000 37 905 27 905", "Billed: 27 905 therms", "Last year: 31 200 therms"],
    ["Reference 127 905", "Billed: 27 905 therms"],
])
def test_an_unclear_spaced_figure_stays_unread(tmp_path: Path, lines: list[str]) -> None:
    assert _quantities(tmp_path, lines) == [None]
