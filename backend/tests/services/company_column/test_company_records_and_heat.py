"""The workbook's activity records stand beside the bill for the same period, never by position; a heat content keeps
the unit its header prints; a lower heating value is never a higher one (review of 13371137, 28 Dec). Invented figures."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from backend.app.services.company_column import column, panel, periods, rules
from backend.app.services.company_column import values as cv
from backend.app.services.company_column.values import LineLocated
from backend.tests.services.company_column.test_company_column_rules import grid_of

KEY = "s1:stationary:propane:kc"
LINE = rules.LineRef(KEY, "KC", ("Kansas City Plant",), "Propane", "gal")
YEAR = (date(2025, 1, 1), date(2025, 12, 31))


def read(rows: list[list[object]], reporting: periods.Span | None = YEAR, sheet: str = "Fuel") -> LineLocated:
    return rules.locate(grid_of({sheet: rows}), [LINE], 2025, reporting).line(KEY)


def shown(found: LineLocated) -> list[dict[str, Any]]:
    record = column.located_record(found, document_id="WB", file_name="a.xlsx", at="t", by={}, ai="off", read_in_part=False,
                                   level=cv.LINE)
    return column.company_values({"located": record, "decisions": {}}, None, None, 0.0, levels=(cv.LINE,))


def beside(found: LineLocated, *bills: tuple[str, str | None]) -> dict[Any, float]:
    """{bill id (or the record's own printed period): the workbook's value on that row}."""

    values = shown(found)
    panel.pair_records({"inputs": {"activity.total": {"rows": [{"id": i, "period": p} for i, p in bills]}}}, values)
    return {v.get("row_id") or ("own", (v.get("period") or {}).get("text")): v["suggestion"]["value"] for v in values
            if v["id"].startswith("activity.record.")}


BILLS = (("jan", "01/01/25 – 01/31/25"), ("feb", "02/01/25 – 02/28/25"), ("mar", "03/01/25 – 03/31/25"))
HEAD = ["Site", "Fuel", "Month", "Quantity", "Unit"]


def month(name: object, value: float) -> list[object]:
    return ["Kansas City Plant", "Propane", name, value, "gal"]


def test_a_record_stands_beside_the_bill_for_its_own_month_whatever_the_order() -> None:
    found = read([HEAD, month("Mar", 200), month("Feb", 100), month("Jan", 85)])
    assert beside(found, *BILLS) == {"jan": 85, "feb": 100, "mar": 200}


def test_a_record_with_no_bill_or_no_period_is_on_its_own_row() -> None:
    found = read([HEAD, month("Mar", 200), month("Apr", 40), month(None, 7), month("Feb", 100)])
    assert beside(found, *BILLS) == {"mar": 200, ("own", "Apr"): 40, ("own", None): 7, "feb": 100}


def test_a_different_or_doubtful_period_is_never_paired() -> None:
    jan = [HEAD, month("Jan", 85), month("Feb", 100)]
    # a bill that is not the calendar month, one with no date, two bills for one month
    assert "x" not in beside(read(jan), ("x", "01/03/25 – 02/02/25"))
    assert "x" not in beside(read(jan), ("x", None))
    assert not {"x", "y"} & set(beside(read(jan), ("x", BILLS[0][1]), ("y", BILLS[0][1])))
    twice = read([HEAD, month("Jan", 85), month("Jan", 15), month("Feb", 1)])  # two records for one bill: neither is chosen
    assert beside(twice, *BILLS) == {("own", "Jan"): 15, "feb": 1} and len(shown(twice)) > 3
    # a month without a year where the reporting period is not known
    assert "jan" not in beside(read(jan, None), *BILLS)
    assert beside(read([HEAD, month("Jan 2024", 85), month("Feb 2025", 1)]), *BILLS) == {("own", "Jan 2024"): 85, "feb": 1}


def test_periods_from_dates_two_columns_month_columns_and_sheet_names() -> None:
    dated = read([["Site", "Fuel", "Period start", "Period end", "Quantity", "Unit"],
                  ["Kansas City Plant", "Propane", "2025-02-01", "2025-02-28", 100, "gal"],
                  ["Kansas City Plant", "Propane", "2025-01-01T00:00:00", "2025-01-31T00:00:00", 85, "gal"]])
    assert beside(dated, *BILLS) == {"feb": 100, "jan": 85}
    across = read([["Site", "Fuel", "Unit", "Mar", "Feb", "Jan"], ["Kansas City Plant", "Propane", "gal", 200, 100, 85]])
    assert beside(across, *BILLS) == {"jan": 85, "feb": 100, "mar": 200}
    tab = read([["Site", "Fuel", "Quantity", "Unit"], ["Kansas City Plant", "Propane", 100, "gal"]], sheet="Feb-25")
    assert beside(tab, *BILLS) == {"feb": 100}
    invoiced = read([["Site", "Fuel", "Invoice date", "Quantity", "Unit"],
                     ["Kansas City Plant", "Propane", "2025-01-31", 85, "gal"]])
    assert beside(invoiced, ("x", "01/31/25")) == {("own", None): 85}  # when it was billed is not what it is for


# --- heat contents ------------------------------------------------------------------------------------------------------
def heat(header: str, value: float, note: str | None = None) -> LineLocated:
    return read([["Site", "Fuel", "Annual quantity", "Unit", header, "Notes"],
                 ["Kansas City Plant", "Propane", 385, "gal", value, note]])


@pytest.mark.parametrize(("header", "value", "unit", "mmbtu_per_gal"), [
    ("Heat content (Btu/gal)", 91000, "Btu/gal", 0.091), ("Heat content (MMBtu per unit)", 0.091, "MMBtu/gal", 0.091),
    ("HHV (kBtu/gal)", 91, "kBtu/gal", 0.091), ("HHV (Btu per unit)", 91000, "Btu/gal", 0.091),
    ("Heat content", 91000, None, None), ("Heat content per gallon", 91000, None, None),
    ("Heat content (1,000 Btu/gal)", 91, None, None), ("HHV (MBtu/gal)", 91, "MBtu/gal", None),
])
def test_a_heat_content_has_the_unit_its_header_prints(header: str, value: float, unit: str | None,
                                                      mmbtu_per_gal: float | None) -> None:
    found = heat(header, value).found["hhv.1"]
    assert (found.value, found.unit) == (value, unit)
    converted = column.heat_mmbtu(value, unit, "gal") if unit else None
    assert converted == (pytest.approx(mmbtu_per_gal, rel=1e-12) if mmbtu_per_gal else None)


@pytest.mark.parametrize(("header", "note"), [
    ("LHV (Btu/gal)", None), ("Net heating value (Btu/gal)", None), ("Lower heating value (Btu/gal)", None),
    ("Heat content, net (Btu/gal)", None), ("Net calorific value (Btu/gal)", None), ("Heat content (Btu/gal)", "supplier, LHV"),
])
def test_a_lower_heating_value_is_only_ever_that(header: str, note: str | None) -> None:
    found = heat(header, 84250, note).found
    assert "hhv.1" not in found and (found["lhv.1"].value, found["lhv.1"].unit) == (84250, "Btu/gal")
    value = next(v for v in shown(heat(header, 84250, note)) if v["id"] == "lhv.1")
    assert value["label"] == "Heat content (LHV) 1"
    assert panel.heat_contents({"lhv.1": value}) == []


def test_a_btu_heat_content_is_compared_in_our_unit() -> None:
    judged = column.compare(91000.0, "Btu/gal", [(0.091, "MMBtu/gal")], 5.0)
    assert judged is not None and judged["company"] == pytest.approx(0.091) and judged["difference"] == pytest.approx(0)


def test_a_record_accepted_before_periods_were_read_stands_beside_its_bill() -> None:
    """Review of e070ef95, 5: the period is the one its own cell has in the new read; the accepted value stays."""

    found = read([HEAD, month("Mar", 200), month("Jan", 85)])
    located = column.located_record(found, document_id="WB", file_name="a.xlsx", at="t", by={}, ai="off", read_in_part=False,
                                    level=cv.LINE)
    old = {k: v for k, v in located["found"]["activity.record.1"].items() if k != "period"}
    source = old["source"]

    def paired(**decision: Any) -> dict[str, Any]:
        record = {"suggestion": old, "decision": {"status": "accepted", "value": 200, "unit": "gal", "at": "t", **decision}}
        values = column.company_values({"located": located, "decisions": {"activity.record.1": record}}, None, None, 0.0,
                                       levels=(cv.LINE,))
        panel.pair_records({"inputs": {"activity.total": {"rows": [{"id": i, "period": p} for i, p in BILLS]}}}, values)
        return next(v for v in values if v["id"] == "activity.record.1")

    cell = {k: source[k] for k in ("document_id", "sheet", "cell")}
    kept = paired(kind="workbook_cell", **cell)
    assert (kept["row_id"], kept["value"], kept["period"]["text"]) == ("mar", 200, "Mar")
    assert paired(status="edited", value=199, kind="entered")["row_id"] == "mar"  # typed over that record's reading
    january = located["found"]["activity.record.2"]["source"]["cell"]
    assert paired(status="edited", kind="workbook_cell", **{**cell, "cell": january})["period"]["text"] == "Jan"  # its own cell's
    for elsewhere in ({"cell": "Z99"}, {"document_id": "WB-0"}):  # not read there: no period is made up
        assert "row_id" not in paired(kind="workbook_cell", **{**cell, **elsewhere})


@pytest.mark.parametrize("header", [
    "Low heating value (MMBtu/gal)", "Heat content, lower (MMBtu/gal)", "Heat content (inferior)",
    "Heat content (MMBtu/gal, net)", "Heating value - low (MMBtu/gal)", "Inferior calorific value (MMBtu/gal)",
    "Calorific value (net) MMBtu/gal", "NCV (MMBtu/gal)", "LCV (MMBtu/gal)", "Heat content LCV (MMBtu/gal)",
])
def test_every_wording_of_a_lower_heating_value(header: str) -> None:
    found = heat(header, 0.084)
    assert "hhv.1" not in found.found and found.found["lhv.1"].value == 0.084
    assert panel.heat_contents({v["id"]: v for v in shown(found)}) == []


PLAIN: list[list[object]] = [["Site", "Fuel", "Annual quantity", "Unit", "Heat content (MMBtu/gal)"],
         ["Kansas City Plant", "Propane", 385, "gal", 0.084]]


@pytest.mark.parametrize("note", [
    "Heat content on an LHV basis", "All heat contents are lower heating values.", "Net calorific values used",
    "Heat contents are on a net basis.", "All heat contents are net.", "Heat contents are LHV, not HHV.",
])
@pytest.mark.parametrize("place", ["above", "below", "labelled"])
def test_a_note_on_the_sheet_says_the_heat_contents_are_lower(note: str, place: str) -> None:
    said: list[object] = [note]
    rows: dict[str, list[list[object]]] = {"above": [said, [], *PLAIN], "below": [*PLAIN, [], said],
                                           "labelled": [*PLAIN, [], ["Note", *said]]}
    found = read(rows[place]).found
    assert "hhv.1" not in found and found["lhv.1"].value == 0.084


@pytest.mark.parametrize("note", [
    "Net usage is shown.", "Low sulfur diesel is used.", "Heat content of low sulfur diesel",
    "All heat contents are higher heating values.", "Gross calorific values used", "LCV fleet fuel is listed separately.",
])
def test_a_note_that_does_not_say_lower(note: str) -> None:
    said: list[object] = [note]
    found = read([said, [], *PLAIN]).found
    assert "lhv.1" not in found and found["hhv.1"].value == 0.084


@pytest.mark.parametrize("header", [
    "Higher heating value (MMBtu/gal)", "Gross calorific value (MMBtu/gal)", "Heat content, low sulfur diesel (MMBtu/gal)",
    "Low sulfur heating oil heat content (MMBtu/gal)",
])
def test_a_header_that_does_not_say_lower(header: str) -> None:
    found = heat(header, 0.138).found
    assert "lhv.1" not in found and found["hhv.1"].value == 0.138


ELSEWHERE: list[list[object]] = [list[object](["All heat contents are lower heating values."])]


@pytest.mark.parametrize("note", ["All heat contents are lower heating values.", "Net calorific values used",
                                  "Heat content on an LHV basis"])
def test_a_note_for_the_whole_workbook_on_its_own_tab(note: str) -> None:
    found = rules.locate(grid_of({"Fuel": PLAIN, "Notes": [list[object]([note])]}), [LINE], 2025, YEAR).line(KEY).found
    assert "hhv.1" not in found and found["lhv.1"].value == 0.084


@pytest.mark.parametrize("tab", [
    [["The Kansas City Plant boiler supplier quotes its LHV as 0.084 MMBtu/gal."]],
    [["Kansas City Plant heat contents are lower heating values."]],
    [["Lower heating values, for reference"], [], ["Fuel", "LHV (MMBtu/gal)"], ["Propane", 0.084]],
    [["Heat contents are HHV, not LHV."]], [["Converted from LHV to HHV."]], [["Net heating oil delivered"]],
])
def test_any_mention_on_any_tab_takes_a_plain_heat_content_away(tab: list[list[object]]) -> None:
    found = rules.locate(grid_of({"Fuel": PLAIN, "Notes": tab}), [LINE], 2025, YEAR).line(KEY).found
    assert "hhv.1" not in found and found["lhv.1"].value == 0.084


def test_a_tab_that_says_higher_takes_nothing_away() -> None:
    book = {"Fuel": PLAIN, "Notes": [list[object](["All heat contents are higher heating values."])]}
    assert rules.locate(grid_of(book), [LINE], 2025, YEAR).line(KEY).found["hhv.1"].value == 0.084


@pytest.mark.parametrize("header", ["HHV (MMBtu/gal)", "Higher heating value (MMBtu/gal)",
                                    "Gross calorific value (MMBtu/gal)", "Heat content, gross (MMBtu/gal)"])
@pytest.mark.parametrize("other", ["note", "row", "tab", "table"])
def test_a_column_that_says_higher_wins(header: str, other: str) -> None:
    head: list[object] = ["Site", "Fuel", "Annual quantity", "Unit", header, "Notes"]
    row: list[object] = ["Kansas City Plant", "Propane", 385, "gal", 0.091, "supplier, LHV" if other == "row" else None]
    rows: list[list[object]] = [head, row]
    if other == "note":
        rows = [list[object](["All heat contents are lower heating values."]), [], *rows]
    if other == "table":
        rows += [[], list[object](["Lower heating values, for reference"]), [],
                 list[object](["Fuel", "LHV (MMBtu/gal)"]), ["Propane", 0.084]]
    book = {"Fuel": rows, **({"Notes": ELSEWHERE} if other == "tab" else {})}
    found = rules.locate(grid_of(book), [LINE], 2025, YEAR).line(KEY).found
    if other == "row":  # its own row against its header: in doubt
        assert "hhv.1" not in found
        return
    assert found["hhv.1"].value == 0.091
    assert all(v.value != 0.091 for k, v in found.items() if k.startswith("lhv."))


def test_higher_and_lower_columns_side_by_side() -> None:
    found = read([["Site", "Fuel", "Annual quantity", "Unit", "HHV (MMBtu/gal)", "LHV (MMBtu/gal)"],
                  ["Kansas City Plant", "Propane", 385, "gal", 0.091, 0.084]]).found
    assert (found["hhv.1"].value, found["lhv.1"].value) == (0.091, 0.084) and "hhv.2" not in found
