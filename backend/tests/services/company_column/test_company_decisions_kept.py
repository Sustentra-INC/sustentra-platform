"""A decision saved on staging stays: a figure a reviewer typed, and a total they accepted unless the workbook now gives
another figure or its row is a vehicle's. And a company row never shows an equation that is false. Decisions are made
with the decide function on a suggestion as staging stored it (no reader number, no refused rows). Invented figures."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services.company_column import column, company_side, locate, panel, rules
from backend.app.services.company_column import values as cv
from backend.app.services.company_column.values import Found, LineLocated
from backend.app.services.request_service import Actor
from backend.tests.services.company_column.test_company_column_rules import grid_of
from backend.tests.services.calc_trace.recalc_scenarios import run
from backend.tests.services.calc_trace.test_calc_trace_decisions import line_of
from backend.tests.services.company_column.test_company_panel import shown, values_of
from backend.tests.services.test_calculation_lines import _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

KEY = "s1:stationary:diesel:company"
LINE = rules.LineRef(KEY, "company", ("Company-wide",), "Distillate Fuel Oil No. 2", "gal")
MONTHS: list[list[object]] = [["Facility", "Fuel", "Period", "Gallons"],
                              ["Company-wide", "Diesel", "Jan 2025", 20], ["Company-wide", "Diesel", "Feb 2025", 30]]


def summary(unit: str, co2e: bool = False) -> list[list[object]]:
    head: list[object] = ["Facility", "Fuel", unit, *(["CO2e (t)"] if co2e else [])]
    return [head, ["Company-wide", "Diesel total", 285.1, *([2.92] if co2e else [])]]


def stored(found: LineLocated) -> dict[str, Any]:
    out = column.located_record(found, document_id="WB", file_name="a.xlsx", at="t", by={}, ai="off", read_in_part=False,
                                level=cv.LINE)
    return out


def staging(value: float, sheet: str, cell: str, value_id: str = "activity.total", unit: str | None = None,
            action: str = "accept", typed: float | None = None, typed_unit: str | None = None,
            origin: str = "rules") -> dict[str, Any]:
    """A decision as staging stored it: its read had no reader number and no refused rows."""

    before = stored(LineLocated({value_id: Found(value_id, value, unit, sheet, cell, str(value), origin, "x")}))
    del before["reader"]
    record = column.decide(column.seeded(None, value_id, before), cv.spec(value_id, cv.LINE), action,  # type: ignore[arg-type]
                           value=typed, unit=typed_unit, read_cell=lambda *_: str(value),
                           actor=Actor("u1", "Rita", "rita"), now=datetime(2026, 12, 29, tzinfo=UTC))
    return {"target": "company", "line_key": KEY, "target_id": value_id, "seq": 1, "record": record}


def state(book: dict[str, list[list[object]]], decided: list[dict[str, Any]]) -> dict[str, Any]:
    found = locate.locate(grid_of(book), [LINE], year=2025).line(KEY)
    read = {"target": "company", "line_key": KEY, "target_id": "located", "seq": 2, "record": stored(found)}
    return column.by_line(column.counted([read, *decided], {}))[KEY]


def value_of(at: dict[str, Any], value_id: str = "activity.total") -> tuple[str, Any]:
    out = next(v for v in column.company_values(at, None, None, 0.0, levels=(cv.LINE,)) if v["id"] == value_id)
    return out["status"], out["value"]


def test_a_figure_typed_over_a_unitless_one_stays() -> None:
    typed = staging(285.1, "Summary", "C2", action="edit", typed=285.1, typed_unit="gal")
    at = state({"Summary": summary("Quantity")}, [typed])
    assert value_of(at) == ("edited", 285.1)
    assert company_side.workbook_figures(at, ["gal"]).activity == {"quantity": 285.1, "unit": "gal"}


def test_an_accepted_annual_total_stays_when_the_records_tab_lists_only_some_months() -> None:
    accepted = [staging(285.1, "Summary", "C2", unit="gal"), staging(2.92, "Summary", "D2", "sum_co2e", "t CO2e")]
    at = state({"Log": MONTHS, "Summary": summary("Gallons", co2e=True)}, accepted)
    assert value_of(at) == ("accepted", 285.1) and value_of(at, "sum_co2e") == ("accepted", 2.92)


def test_an_annual_row_the_ai_found_stays_beside_a_partial_months_total() -> None:
    head: list[object] = ["Facility", "Fuel", "Period", "Gallons", "CO2e (t)"]
    book: dict[str, list[list[object]]] = {"Log": [
        head, ["Company-wide", "Diesel", "Jan 2025", 100], ["Company-wide", "Diesel total", None, 100],
        ["Company-wide", "Diesel annual", None, 285.1, 2.92]]}
    accepted = [staging(285.1, "Log", "D4", unit="gal", origin="ai"),
                staging(2.92, "Log", "E4", "sum_co2e", "t CO2e", origin="ai")]
    at = state(book, accepted)
    assert value_of(at) == ("accepted", 285.1) and value_of(at, "sum_co2e") == ("accepted", 2.92)
    assert company_side.workbook_figures(at, ["gal"]).activity == {"quantity": 285.1, "unit": "gal"}


def test_an_accepted_total_with_no_unit_printed_stays() -> None:
    at = state({"Summary": summary("Quantity")}, [staging(285.1, "Summary", "C2")])
    assert value_of(at) == ("accepted", 285.1)


FLEET: list[list[object]] = [["Fleet fuel 2025"], [], ["Facility", "Fuel", "Gallons"],
                             ["Company-wide", "Diesel, fleet total", 504.077]]


def test_the_fleets_total_stops_counting_when_the_stationary_tab_gives_another() -> None:
    at = state({"Fleet": FLEET, "Stationary": summary("Gallons")}, [staging(504.077, "Fleet", "C4")])
    assert value_of(at) == ("suggested", None) and at["located"]["found"]["activity.total"]["value"] == 285.1


@pytest.mark.parametrize("unit", [None, "gal"])
def test_the_fleets_total_stops_counting_when_it_is_all_the_workbook_has(unit: str | None) -> None:
    at = state({"Fleet": FLEET}, [staging(504.077, "Fleet", "C4", unit=unit)])
    assert value_of(at) == ("not_found", None)
    assert company_side.workbook_figures(at, ["gal"]).activity is None


def recalculated() -> dict[str, Any]:
    store = FakeStore()
    store.add_document("G1", "CT-S1-FUELQTY", [_gas(100)])
    return line_of(run(store), "s1:stationary:natural-gas:company")["trace"]


def panel_values(typed: dict[str, float]) -> list[dict[str, Any]]:
    def found(value_id: str, value: float, unit: str) -> Found:
        return Found(value_id, value, unit, "Calc", "A1", str(value), "rules", "x")

    line = LineLocated({"activity.total": found("activity.total", 285.1, "gal"), "ef.CO2": found("ef.CO2", 10.21, "kg/gal"),
                        "mass.CO2": found("mass.CO2", 2.910871, "t")})
    record = stored(line)
    decided = {value_id: column.decide(column.seeded(None, value_id, record), cv.spec(value_id, cv.LINE), "edit",  # type: ignore[arg-type]
                                       value=value, unit=record["found"][value_id]["unit"], read_cell=lambda *_: None,
                                       actor=Actor("u1", "Rita", "rita"), now=datetime(2026, 12, 29, tzinfo=UTC))
               for value_id, value in typed.items()}
    return values_of(line, **decided)


@pytest.mark.parametrize("typed, expected", [
    ({}, (285.1, 10.21, 2.910871)),
    ({"activity.total": 285.1}, (285.1, 10.21, 2.910871)),
    ({"activity.total": 300}, (300, 10.21, None)),  # the mass was the workbook's, of 285.1 gal
    ({"ef.CO2": 11}, (285.1, 11, None)),
    ({"mass.CO2": 3.5}, (None, None, 3.5)),
    ({"activity.total": 300, "mass.CO2": 3.063}, (300, 10.21, 3.063)),
], ids=["as read", "the same typed", "another activity", "another factor", "another mass", "both, and they agree"])
def test_a_company_row_shows_no_false_equation(typed: dict[str, float], expected: tuple[Any, ...]) -> None:
    after = panel.fill(recalculated(), panel_values(typed))
    row = shown(after, "emissions.CO2")
    assert (row["activity"]["value"], row["ef"]["value"], row["mass"]["value"]) == expected
    assert "_own" not in str(after)
