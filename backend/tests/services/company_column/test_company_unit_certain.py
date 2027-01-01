"""A company number is filled in only when its unit is certain: one the workbook prints no unit for, or whose unit holds
a mass it does not print, stays empty. Invented company and figures."""

from __future__ import annotations

from backend.app.services.company_column import locate, rules
from backend.app.services.company_column.ai import AiLocator
from backend.app.services.company_column.values import Found, LineLocated
from backend.tests.services.company_column.test_company_column_ai import FakeClient, FakeLedger, settings
from backend.tests.services.company_column.test_company_column_rules import grid_of

KEY = "s1:stationary:diesel:company"
LINE = rules.LineRef(KEY, "company", ("Company-wide",), "Distillate Fuel Oil No. 2", "gal")


def read(book: dict[str, list[list[object]]]) -> LineLocated:
    return locate.locate(grid_of(book), [LINE], year=2025).line(KEY)


def test_a_total_with_no_unit_printed_is_left_empty() -> None:
    found = read({"Log": [["Facility", "Fuel", "Quantity"], ["Company-wide", "Diesel total", 505]]})
    assert "activity.total" not in found.found


def test_the_same_total_with_its_unit_is_filled() -> None:
    found = read({"Log": [["Facility", "Fuel", "Gallons"], ["Company-wide", "Diesel total", 505]]})
    item = found.found["activity.total"]
    assert isinstance(item, Found) and (item.value, item.unit) == (505.0, "gal")


def test_a_factor_whose_mass_is_not_printed_is_left_empty() -> None:
    found = read({"Calc": [["Facility", "Fuel", "Gallons", "CO2 EF per gal"], ["Company-wide", "Diesel total", 505, 10.21]]})
    assert "ef.CO2" not in found.found


def test_a_factor_with_its_mass_printed_is_filled() -> None:
    found = read({"Calc": [["Facility", "Fuel", "Gallons", "CO2 EF (kg/gal)"], ["Company-wide", "Diesel total", 505, 10.21]]})
    assert found.found["ef.CO2"].unit == "kg/gal"


def test_the_ais_number_with_no_unit_is_left_empty_too() -> None:
    book: dict[str, list[list[object]]] = {
        "Burn notes": [["The boiler house used this much diesel in January 2025"], ["Used", 120]]}
    client = FakeClient([{"line": KEY, "value_id": "activity.total", "sheet": "Burn notes", "cell": "B2", "value": "120"}])
    ai = AiLocator(settings=settings(), client_factory=lambda s: client, ledger=FakeLedger())  # type: ignore[arg-type, return-value]
    found = locate.locate(grid_of(book), [LINE], ai=ai, org_id="11111111-1111-1111-1111-111111111111",
                          document_id="WB").line(KEY)
    assert "activity.total" not in found.found


def test_a_lower_heating_value_is_not_put_on_the_screen() -> None:
    from backend.app.api import company_column

    values: list[dict[str, object]] = [
        {"id": "lhv.1", "status": "suggested", "unit": "Btu/gal"},
        {"id": "ef.CO2", "status": "suggested", "unit": "kg/MMBtu (LHV)"},
        {"id": "ef.CH4", "status": "accepted", "unit": "g/MMBtu (LHV)"},
        {"id": "activity.total", "status": "suggested", "unit": "gal"}]
    shown = company_column.shown(values)
    assert [(v["id"], v["unit"]) for v in shown] == [("ef.CH4", "g/MMBtu"), ("activity.total", "gal")]


def test_a_converted_activity_whose_unit_is_not_printed_is_left_empty() -> None:
    def book(head: str) -> dict[str, list[list[object]]]:
        return {"Calc": [["Facility", "Fuel", "Gallons", head], ["Company-wide", "Diesel total", 1000, 138]]}

    assert "activity.converted" not in read(book("Energy")).found
    assert read(book("Energy (MMBtu)")).found["activity.converted"].unit == "MMBtu"
