"""Inquiry suggestions: fixed rules, one line per calculation line, never twice. Invented data."""

from __future__ import annotations

from datetime import date

from backend.app.services import calculation_lines as cl
from backend.app.services import inquiry_suggest as suggest
from backend.tests.services.test_calculation_lines import KC, STL

YEAR = (date(2025, 1, 1), date(2025, 12, 31))


def _lines() -> list[cl.CalculationLine]:
    return [cl.facility_line("stationary", "natural_gas", "Natural gas", KC),
            cl.facility_line("stationary", "propane", "Propane", STL),
            cl.facility_line("purchased_energy", "electricity", "Electricity", KC),
            cl.make_line("mobile", "diesel_fuel", "Diesel", "vehicle_group", "vg-a", "Trucks", created_by_user=False),
            cl.make_line("mobile", "diesel_fuel", "Diesel", "vehicle_group", "vg-b", "Vans", created_by_user=False)]


def test_one_line_per_calculation_line_with_the_sheets_names_only() -> None:
    found = suggest.suggestions(_lines(), [KC, STL], YEAR)
    assert [(f["document"], f["category"], f["facility"]) for f in found] == [
        ("Gas bills", "Natural gas", "Kansas City Plant"), ("", "Propane", "St Louis Plant"),
        ("Electricity bills", "Electricity", "Kansas City Plant"),
        ("Fuel card statements", "Diesel", "Company-wide"), ("Fuel card statements", "Diesel", "Company-wide")]
    assert {f["period_text"] for f in found} == {"Jan to Dec 2025"}
    # two vehicle groups on one fuel would ask for the very same thing: one line
    assert len(suggest.new_ones(found, [])) == 4


def test_running_again_adds_nothing_even_after_an_edit_or_a_removal() -> None:
    found = suggest.suggestions(_lines(), [KC, STL], YEAR)
    rows = [{**f, "removed_at": None} for f in suggest.new_ones(found, [])]
    assert suggest.new_ones(found, rows) == []
    rows[0] = {**rows[0], "document": "My words", "facility": "Somewhere else"}  # a person's edit
    rows[3] = {**rows[3], "facility": "Depot", "removed_at": "2025-01-01"}
    assert suggest.new_ones(found, rows) == []


def test_a_line_a_person_already_added_is_not_suggested_again() -> None:
    found = suggest.suggestions(_lines(), [KC, STL], YEAR)
    mine = {"source_line_key": None, "category_key": "stationary:natural-gas", "facility": "kansas city plant",
            "removed_at": None}
    assert "Gas bills" not in [n["document"] for n in suggest.new_ones(found, [mine])]
