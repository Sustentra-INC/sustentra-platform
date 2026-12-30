"""PRO-137: a row that adds up the rows above it is never usage, whatever it is called; a month that only happens to
equal that sum stays."""

from pathlib import Path

import openpyxl
import pymupdf
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor

GAS = "CT-S1-FUELQTY"
SUMMARY = "possible_summary_or_continuation"
USED = [3012, 2876, 2410, 1765, 1102, 803, 655, 641, 792, 1450, 2630, 3591]  # 21,727
DATED = [["Start date", "End date", "Usage (therms)"],
         *[[f"2025-{m:02d}-01", f"2025-{m:02d}-28", str(v)] for m, v in enumerate(USED, 1)]]


def _read(tmp_path: Path, rows: list[list[str]], kind: str = "csv") -> tuple[list[float], set[str]]:
    path = tmp_path / f"usage.{kind}"
    if kind == "csv":
        path.write_text("".join(",".join(row) + "\n" for row in rows))
    elif kind == "xlsx":
        book = openpyxl.Workbook()
        for row in rows:
            book.active.append([int(c) if c.isdigit() else c or None for c in row])
        book.save(path)
    else:
        pdf = pymupdf.open()
        page = pdf.new_page()
        page.insert_text((72, 60), "Natural gas usage", fontsize=14)
        for y, row in enumerate(rows):
            for x, cell in enumerate(row):
                box = pymupdf.Rect(72 + 130 * x, 90 + 20 * y, 202 + 130 * x, 110 + 20 * y)
                page.draw_rect(box)
                if cell:
                    page.insert_text((box.x0 + 4, box.y0 + 14), cell, fontsize=10)
        pdf.save(path)
    parsed = ParserService().parse_document(path, document_id="D", processing_run_id="R")
    targets = ExtractionTargetService().get_targets_for_canonical_type(GAS)
    found = [c for c in StationaryCombustionExtractor().extract(parsed, targets, "E").candidates
             if c["field_name"] == "activity_quantity" and c["raw_value"] not in (None, "")]
    return ([float(str(c["raw_value"]).replace(",", "")) for c in found],
            {flag for c in found for flag in c["validation_flags"]})


@pytest.mark.parametrize("kind", ["csv", "xlsx", "pdf"])
@pytest.mark.parametrize("label", ["Sum", "Annual", "Annual usage", "Grand total", "12-month total", "2025 Total", "FY2025 Sum", ""])
def test_a_table_s_own_total_is_no_month(tmp_path: Path, kind: str, label: str) -> None:
    figures, flags = _read(tmp_path, [*DATED, [label, "", "21727"]], kind)
    assert figures == [float(v) for v in USED]
    assert SUMMARY not in flags


def test_a_total_dated_over_the_whole_year_is_no_month(tmp_path: Path) -> None:
    assert sum(_read(tmp_path, [*DATED, ["2025-01-01", "2025-12-28", "21727", "Sum"]])[0]) == 21727


def test_a_meter_s_subtotal_and_the_grand_total_are_no_readings(tmp_path: Path) -> None:
    rows = [["Meter", "Month", "Therms"], ["G-100", "Jan 2025", "10"], ["G-100", "Feb 2025", "20"], ["Sum", "", "30"],
            ["G-200", "Jan 2025", "5"], ["G-200", "Feb 2025", "6"], ["Sum", "", "11"], ["Sum", "", "41"]]
    assert _read(tmp_path, rows)[0] == [10, 20, 5, 6]


@pytest.mark.parametrize("rows", [
    [["Start date", "End date", "Usage (therms)"], ["2025-01-01", "2025-01-28", "100"],
     ["2025-02-01", "2025-02-28", "100"]],
    [["Start date", "End date", "Usage (therms)"], ["2025-01-01", "2025-01-28", "50"],
     ["2025-02-01", "2025-02-28", "50"], ["2025-03-01", "2025-03-28", "100"]],
    [["Meter", "Therms"], ["G-100", "50"], ["G-200", "50"], ["G-300", "100"]],
    [["Month", "Usage (therms)"], ["Jan 2025", "50"], ["Feb 2025", "50"], ["Mar 2025", "100"]],
])
def test_a_month_or_meter_that_equals_the_sum_of_others_is_usage(tmp_path: Path, rows: list[list[str]]) -> None:
    figures, flags = _read(tmp_path, rows)
    assert figures == [float(row[-1]) for row in rows[1:]]
    assert SUMMARY not in flags


def test_a_row_that_may_be_a_total_is_kept_and_says_so(tmp_path: Path) -> None:
    figures, flags = _read(tmp_path, [*DATED, ["Everything", "", "21727"]])
    assert sum(figures) == 2 * 21727
    assert SUMMARY in flags


def test_a_total_after_a_blank_month_is_no_month_and_is_not_among_the_waiting_rows(tmp_path: Path) -> None:
    rows = [*DATED[:3], ["2025-03-01", "2025-03-28", ""], *DATED[4:], ["Sum", "", str(21727 - USED[2])]]
    figures, flags = _read(tmp_path, rows)
    assert figures == [float(v) for n, v in enumerate(USED) if n != 2]


def test_a_word_like_total_inside_other_words_is_no_total_label(tmp_path: Path) -> None:
    rows = [["Meter", "Therms", "Source"], ["G-100", "7", "total output rates"], ["Grand Ave", "7", "total output rates"]]
    assert _read(tmp_path, rows)[0] == [7, 7]


def test_a_total_row_with_one_date_of_its_own_is_kept_and_says_so(tmp_path: Path) -> None:
    rows = [["Date", "Usage (therms)", "Note"], ["2025-01-28", "100", "read"], ["2025-02-28", "110", "read"],
            ["2025-02-28", "210", "Total"]]
    figures, flags = _read(tmp_path, rows)
    assert figures == [100, 110, 210]
    assert SUMMARY in flags
