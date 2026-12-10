from __future__ import annotations

from backend.app.adapters.parsers.csv_parser import decode_delimited, detect_delimiter
from backend.app.services import table_layout as tl
from backend.app.services.stationary_combustion_extractor import Cell, Row


def _rows(grid: list[list[str | None]], sheet: str | None = None) -> list[Row]:
    rows = []
    for n, values in enumerate(grid, start=1):
        cells = [Cell(text=str(v), page=None, box=None, block_id="csv_parser-r1-b1", source_reference_id=None, confidence=None,
                      order=n * 100 + c, column=c) for c, v in enumerate(values, start=1) if v not in (None, "")]
        rows.append(Row(cells=cells, page=None, index=n - 1, sheet=sheet, sheet_row=n))
    return rows


def _summary(records):
    return [(r.quantity.raw, r.unit_raw, r.start.raw if r.start else None, r.end.raw if r.end else None,
             r.extra["site"].raw if "site" in r.extra else None) for r in records]


def test_months_down_sites_across_skips_the_total_row():
    rows = _rows([["Month", "North (kWh)", "South (kWh)"], ["July 2025", "1,000", "2,000"],
                  ["August 2025", "1,100", "2,100"], ["Total", "2,100", "4,100"]])
    got = _summary(tl.layout_records(rows))
    assert got == [("1,000", "kWh", "2025-07-01", "2025-07-31", "North"), ("2,000", "kWh", "2025-07-01", "2025-07-31", "South"),
                   ("1,100", "kWh", "2025-08-01", "2025-08-31", "North"), ("2,100", "kWh", "2025-08-01", "2025-08-31", "South")]


def test_units_on_their_own_row_and_merged_group_headers():
    rows = _rows([["Month", "Natural gas", None, "Electricity"], [None, "therm", None, "kWh"],
                  ["2025-07", "943", None, "43636"], ["2025-08", "890", None, "42358"]])
    got = {(r.unit_raw, r.quantity.raw) for r in tl.layout_records(rows)}
    assert got == {("therm", "943"), ("therm", "890"), ("kWh", "43636"), ("kWh", "42358")}


def test_demand_and_degree_days_are_not_usage():
    rows = _rows([["North Plant - electricity"], ["Month", "Usage (kWh)", "Peak demand (kW)", "Heating degree days"], ["2025-01", "10", "5", "300"],
                  ["2025-02", "12", "6", "280"]])
    assert [r.quantity.raw for r in tl.layout_records(rows)] == ["10", "12"]


def test_pivot_drops_grand_total_row_and_column():
    grid = [["Sum of kWh", "Column Labels"], ["Row Labels", "Q1", "Q2", "Grand Total"], ["Plant A", "10", "20", "30"],
            ["Plant B", "1", "2", "3"], ["Grand Total", "11", "22", "33"]]
    assert tl.layout_records(_rows(grid)) == []  # no year printed anywhere: the quarters are not dated by a guess
    rows = _rows([["Electricity FY2025"], *grid])
    got = tl.layout_records(rows)
    assert [(r.extra["site"].raw, r.quantity.raw) for r in got] == [("Plant A", "10"), ("Plant A", "20"), ("Plant B", "1"),
                                                                    ("Plant B", "2")]


def test_long_format_with_decimal_comma_and_footer():
    rows = _rows([["Facility", "Period start", "Period end", "Energy", "Quantity", "Unit"],
                  ["Dock", "01.01.2025", "31.01.2025", "Electricity", "78.937,50", "kWh"],
                  ["Dock", "01.02.2025", "28.02.2025", "Electricity", "1.234", "kWh"], ["SAMPLE"]])
    got = tl.layout_records(rows)
    assert [(r.start.raw, r.end.raw) for r in got] == [("2025-01-01", "2025-01-31"), ("2025-02-01", "2025-02-28")]
    from backend.app.services.stationary_combustion_extractor import parse_number
    assert [parse_number(r.quantity.raw)[0] for r in got] == [78937.5, 1234.0]


def test_consolidated_sheet_that_repeats_the_others_is_skipped():
    one = _rows([["Plant Alpha - electricity"], ["Month", "Usage (kWh)"], ["2025-01", "10"], ["2025-02", "20"]], "A")
    two = _rows([["Plant Beta - electricity"], ["Month", "Usage (kWh)"], ["2025-01", "5"], ["2025-02", "6"]], "B")
    both = _rows([["Month", "A (kWh)", "B (kWh)", "All sites (kWh)"], ["2025-01", "10", "5", "15"], ["2025-02", "20", "6", "26"]], "Consolidated")
    tables = tl.layout_tables([*one, *two, *both])
    assert tl.rollup_sheets(tables) == {"Consolidated"}
    assert len(tl.layout_records([*one, *two, *both])) == 4


def test_a_page_with_geometry_is_not_read_here():
    rows = _rows([["Month", "Usage (kWh)"], ["2025-01", "10"], ["2025-02", "20"]])
    rows[0].cells[0].box = {"left": 0.1, "top": 0.1, "width": 0.1, "height": 0.1}
    assert tl.layout_records(rows) == []


def test_delimiter_and_encoding():
    assert detect_delimiter("a;b;c\n1;2,5;3\n") == ";"
    assert detect_delimiter("a\tb\n1\t2\n") == "\t"
    assert detect_delimiter("a,b\n1,2\n") == ","
    assert decode_delimited("﻿a;b".encode("utf-8"))[0] == "a;b"
    text, note = decode_delimited("Zürich".encode("cp1252"))
    assert text == "Zürich" and note
