"""Adversarial layouts found in the review of #589: totals by period, year headers, scaled units, semicolon files, run
dates, titles that are not sites, equipment columns, a company column equal to the only site, repeats by place."""

from __future__ import annotations

import unicodedata

from backend.app.services import table_layout as tl
from backend.app.services.pipeline_orchestration_service import _GHG_SUMMARY_WORDS
from backend.app.services.stationary_combustion_extractor import Cell, Row, parse_number


def _rows(grid: list[list[str | None]], sheet: str | None = None) -> list[Row]:
    rows = []
    for n, values in enumerate(grid, start=1):
        cells = [Cell(text=str(v), page=None, box=None, block_id="csv_parser-r1-b1", source_reference_id=None,
                      confidence=None, order=n * 100 + c, column=c) for c, v in enumerate(values, start=1) if v not in (None, "")]
        rows.append(Row(cells=cells, page=None, index=n - 1, sheet=sheet, sheet_row=n))
    return rows


def _months(year: int = 2025) -> list[str]:
    return [f"{year}-{m:02d}" for m in range(1, 13)]


def test_a_row_whose_period_covers_the_others_is_their_total() -> None:
    grid: list[list[str | None]] = [["Month", "North (kWh)", "South (kWh)"]]
    grid += [[m, str(1000 + i), str(2000 + i)] for i, m in enumerate(_months())]
    for label in ("FY2025", "Jan - Dec 2025", "2025-01 to 2025-12"):
        assert len(tl.layout_records(_rows([*grid, [label, "12078", "24078"]]))) == 24, label


def test_year_headers_are_never_places_and_each_column_keeps_its_year() -> None:
    rows = _rows([["Fresno DC electricity"], ["Month", "2024 (kWh)", "2025 (kWh)"], ["January", "10", "20"],
                  ["February", "11", "21"], ["March", "12", "22"]])
    got = tl.layout_records(rows)
    assert [(r.quantity.raw, r.start.raw if r.start else None) for r in got] == [
        ("10", "2024-01-01"), ("20", "2025-01-01"), ("11", "2024-02-01"), ("21", "2025-02-01"), ("12", "2024-03-01"),
        ("22", "2025-03-01")]
    assert not any("site" in r.extra for r in got)
    clash = _rows([["Month", "2024 (kWh)", "2025 (kWh)"], ["2025-01", "10", "20"], ["2025-02", "11", "21"]])
    assert tl.layout_records(clash) == []  # 2025 values are never filed under 2024


def test_scaled_units_apply_their_multiplier() -> None:
    for header in ("Usage ('000 kWh)", "Usage (kWh, thousands)", "Usage (kWh x1000)", "Usage (MWh in thousands)"):
        got = tl.layout_records(_rows([["North Plant - electricity"], ["Month", header], ["2025-01", "101"], ["2025-02", "102"]]))
        values = [parse_number(r.quantity.raw) for r in got]
        assert [v[0] for v in values if v] == [101000.0, 102000.0], header


def test_a_semicolon_file_reads_a_lone_dot_as_a_thousand() -> None:
    rows = _rows([["Monat", "Werk Nord (kWh)"], ["2025-01", "13.345"], ["2025-02", "14.001"]])
    for row in rows:
        row.delimiter = ";"
    values = [parse_number(r.quantity.raw) for r in tl.layout_records(rows)]
    assert [v[0] for v in values if v] == [13345.0, 14001.0]


def test_a_run_date_is_not_the_year_of_the_figures() -> None:
    rows = _rows([["Report run 2026-01-09"], ["Month", "North (kWh)", "South (kWh)"], ["January", "1", "2"],
                  ["February", "3", "4"]])
    assert tl._year_hint(rows) is None
    assert not [r for r in tl.layout_records(rows) if r.start is not None and r.start.raw.startswith("2026")]


def test_a_title_must_look_like_a_site() -> None:
    for title in ("Prepared by M. Hale", "Report run 2026-01-09", "Tamarack Lane Brewing Co.", "Boiler 1 log"):
        rows = _rows([[title], ["Month", "Usage (kWh)"], ["2025-01", "1"], ["2025-02", "2"]])
        assert tl.layout_records(rows) == [], title
    rows = _rows([["Fresno Cross-Dock - electricity"], ["Month", "Usage (kWh)"], ["2025-01", "1"], ["2025-02", "2"]])
    assert [r.extra["layout_site"].raw for r in tl.layout_records(rows)] == ["Fresno Cross-Dock"] * 2


def test_equipment_columns_are_not_facilities() -> None:
    rows = _rows([["Month", "Boiler 1 (therms)", "Boiler 2 (therms)"], ["2025-01", "10", "20"], ["2025-02", "11", "21"]])
    got = tl.layout_records(rows)
    assert len(got) == 4 and not any("layout_site" in r.extra for r in got)


def test_a_company_column_equal_to_the_only_site_is_a_total() -> None:
    grid: list[list[str | None]] = [["Month", "Fresno DC (kWh)", "Company (kWh)"]]
    grid += [[m, str(1000 + i), str(1000 + i)] for i, m in enumerate(_months())]
    assert len(tl.layout_records(_rows(grid))) == 12


def test_a_repeat_must_be_the_same_place_too() -> None:
    a = _rows([["Plant Alpha - electricity"], ["Month", "Usage (kWh)"], ["2025-01", "10"], ["2025-02", "20"]], "Alpha")
    b = _rows([["Plant Beta - electricity"], ["Month", "Usage (kWh)"], ["2025-01", "10"], ["2025-02", "20"]], "Beta")
    both = _rows([["Month", "Alpha (kWh)", "Beta (kWh)", "All sites (kWh)"], ["2025-01", "10", "10", "20"],
                  ["2025-02", "20", "20", "40"]], "Consolidated")
    assert tl.rollup_sheets(tl.layout_tables([*a, *b, *both])) == {"Consolidated"}
    other = _rows([["Month", "Gamma (kWh)", "Delta (kWh)", "All sites (kWh)"], ["2025-01", "10", "10", "20"],
                   ["2025-02", "20", "20", "40"]], "Consolidated")
    assert tl.rollup_sheets(tl.layout_tables([*a, *b, *other])) == set()


def test_ghg_summary_words_fold_the_subscript_and_catch_inventories() -> None:
    for text in ("Emissions (kg CO₂e)", "GHG inventory 2025", "Total tCO2e", "Greenhouse gas emissions", "Scope 2"):
        assert _GHG_SUMMARY_WORDS.search(unicodedata.normalize("NFKC", text)), text
    assert not _GHG_SUMMARY_WORDS.search("Month Usage (kWh)")
