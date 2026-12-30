"""A company-wide line is also the one facility a workbook lists its fuel under; with several facilities it is none of
them, never their sum. Invented company and figures."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.company_column import locate, rules
from backend.app.services.company_column.ai import AiLocator
from backend.app.services.company_column.values import Located
from backend.tests.services.company_column.test_company_column_ai import FakeClient, FakeLedger, settings
from backend.tests.services.company_column.test_company_column_rules import grid_of

KEY = "s1:stationary:propane:company"
LINE = rules.LineRef(KEY, "company", ("Company-wide",), "Propane", "gal")
HEAD: list[object] = ["Facility", "Fuel", "Month", "Quantity", "Unit", "CO2e (t)"]


def rows(site: str, *gallons: float, fuel: str = "Propane") -> list[list[object]]:
    return [[site, fuel, f"{month} 2024", q, "gal", q / 1000] for month, q in zip(("January", "February"), gallons)]


def total(site: object, gallons: float, label: str = "Total 2024") -> list[object]:
    return [site, "Propane", label, gallons, "gal", gallons / 1000]


ONE: list[list[object]] = [HEAD, *rows("Alder Point Plant", 100, 150), total("Alder Point Plant", 250)]
FLEET: list[list[object]] = [["Facility", "Vehicle", "Fuel", "Quantity", "Unit"],
                             ["Alder Point Plant", "Forklift 3", "Propane", 900, "gal"]]


def read(book: dict[str, list[list[object]]], *lines: rules.LineRef, ai: Any = None) -> Located:
    return locate.locate(grid_of(book), list(lines or (LINE,)), ai=ai, year=2024, document_id="WB",
                         org_id="11111111-1111-1111-1111-111111111111")


def said(located: Located, key: str = KEY) -> dict[str, Any]:
    return {k: v.value for k, v in located.line(key).found.items() if k.startswith(("activity.", "sum_co2e", "total"))}


@pytest.mark.parametrize("book", [{"Stationary": ONE}, {"Stationary": ONE, "Fleet": FLEET}], ids=["alone", "beside a fleet"])
def test_one_facility_is_the_company(book: dict[str, list[list[object]]]) -> None:
    located = read(book)
    assert said(located) == {"activity.total": 250, "activity.record.1": 100, "activity.record.2": 150, "sum_co2e": 0.25}
    identity = located.line(KEY).found["identity"]
    assert (identity.sheet, identity.value) == ("Stationary", "Alder Point Plant")


def test_the_fleet_tab_alone_is_refused() -> None:
    assert said(read({"Fleet": FLEET})) == {}


TWO: list[list[object]] = [*ONE, *rows("Birch Yard", 40, 60), total("Birch Yard", 100)]


@pytest.mark.parametrize("book", [
    {"Stationary": TWO},
    {"Stationary": [*TWO, total("Total", 350)]},
    {"Stationary": [*TWO, total(None, 350, "Grand total")]},
    {"Stationary": ONE, "Yard": [HEAD, *rows("Birch Yard", 40, 60)]},
], ids=["no printed total", "a total row", "a total with no facility", "the second on another tab"])
def test_several_facilities_are_neither_the_company_nor_their_sum(book: dict[str, list[list[object]]]) -> None:
    assert said(read(book)) == {}


def answers(*cells: tuple[str, str, str]) -> AiLocator:
    client = FakeClient([{"line": KEY, "value_id": value_id, "sheet": "Stationary", "cell": cell, "value": value}
                         for value_id, cell, value in cells])
    return AiLocator(settings=settings(), client_factory=lambda s: client, ledger=FakeLedger())  # type: ignore[arg-type, return-value]


def test_the_ai_takes_no_single_facilitys_row_where_there_are_several() -> None:
    book = {"Stationary": [*TWO, total("Total", 350)]}
    assert said(read(book, ai=answers(("activity.total", "D4", "250"), ("sum_co2e", "F4", "0.25")))) == {}
    assert said(read(book, ai=answers(("activity.total", "D8", "350")))) == {"activity.total": 350}


def test_a_facility_line_for_the_fuel_leaves_the_company_line_as_it_was() -> None:
    site = rules.LineRef("s1:stationary:propane:p1", "p1", ("Alder Point Plant",), "Propane", "gal")
    located = read({"Stationary": ONE}, LINE, site)
    assert said(located) == {} and said(located, site.key)["activity.total"] == 250


def test_another_fuels_company_line_does_not_read_the_facility() -> None:
    diesel = rules.LineRef("s1:stationary:diesel:company", "company", ("Company-wide",), "Distillate Fuel Oil No. 2", "gal")
    book = {"Stationary": [*ONE, *rows("Alder Point Plant", 7, 8, fuel="Diesel"),
                           *rows("Birch Yard", 5, 6, fuel="Diesel")]}
    located = read(book, LINE, diesel)
    assert said(located)["activity.total"] == 250 and said(located, diesel.key) == {}


def test_rows_that_say_company_wide_are_read_as_before() -> None:
    book: dict[str, list[list[object]]] = {"Stationary": [
        ["Facility", "Fuel", "Quantity", "Unit"], ["Company-wide", "Propane", 500, "gal"],
        ["Alder Point Plant", "Propane", 250, "gal"]]}
    assert said(read(book)) == {"activity.total": 500}
