"""A figure that names a site is that site's. It is a company-wide line's only where a total the workbook prints for no
one site agrees, or the engagement's facility list is that one site and the workbook names no other. Invented company
and figures."""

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
A, B = "Alder Point Plant", "Birch Hollow Depot"
MONTHS = "January February March April May June July August September October November December".split()
H: list[object] = ["Facility", "Fuel", "Month", "Quantity", "Unit", "CO2e (t)"]
Sheets = dict[str, list[list[Any]]]


def log(site: str, q: float, fuel: str = "Propane") -> list[list[Any]]:
    return [[site, fuel, f"{m} 2024", q, "gal", round(q * .0057, 4)] for m in MONTHS]


def tot(site: str | None, q: float, label: str = "Total 2024") -> list[Any]:
    return [site, "Propane", label, q, "gal", round(q * .0057, 3)]


ROWS = [H, *log(A, 100)]
ONE: list[list[Any]] = [*ROWS, tot(A, 1200)]


def titled(gallons: float, title: str = B) -> list[list[Any]]:
    return [[title], [], ["Month", "Propane (gal)"], *[[f"{m} 2024", gallons] for m in MONTHS]]


def read(book: Sheets, facilities: list[str] | None, ai: Any = None) -> Located:
    return locate.locate(grid_of(book), [LINE], ai=ai, year=2024, document_id="WB", facilities=facilities,
                         org_id="11111111-1111-1111-1111-111111111111")


def said(located: Located) -> dict[str, Any]:
    return {k: v.value for k, v in located.line(KEY).found.items() if k in ("activity.total", "sum_co2e")}


# --- a second site, however it is laid out: never the first one's figure -------------------------------------------
def column(header: str, first: str = "Fuel") -> list[list[Any]]:
    return [["Birch Hollow propane"], [], [first, header], ["Propane", 600]]


def under(heading: str, q: float = 500) -> list[list[Any]]:
    return [[heading, "Fuel", "Quantity", "Unit"], ["BH2", "Propane", q, "gal"]]


def per_site(*names: str) -> list[list[Any]]:
    return [["Propane use, gallons"], [], ["Month", *names], *[[m, 100, 60] for m in MONTHS]]


YEARLY: list[list[Any]] = [["Facility", "Fuel", "Quantity", "Unit"], [A, "Propane", 500, "gal"]]
TWO_SITES: dict[str, Sheets] = {
    "titled tab": {"S": ONE, "Birch": titled(50)},
    "titled tab, equal months and a total": {"S": ONE, "Birch": [*titled(100), ["Total", 1200]]},
    "titled tab, one equal yearly row": {"S": YEARLY, "Birch": [[B], [], ["Fuel", "Quantity", "Unit"],
                                                                 ["Propane", 500, "gal"]]},
    "Facility ID": {"S": YEARLY, "S2": under("Facility ID")},
    **{h: {"S": ONE, "S2": under(h)} for h in ("Site ID", "Facility/Site", "Branch", "Store", "Entity", "Site code")},
    "a column": {"S": ONE, "By site": [["Fuel", "Unit", A, B], ["Propane", "gal", 1200, 600]]},
    "an equal column": {"S": ONE, "By site": [["Fuel", "Unit", A, B], ["Propane", "gal", 1200, 1200]]},
    "columns by month": {"S": ONE, "By site": per_site(A, B)},
    **{f"columns {n}": {"S": ONE, "By site": per_site(n, "Plant No. 2")} for n in ("Plant No. 1", "Site #1")},
    "a column named Line": {"S": ONE, "By site": per_site(A, "State Line Depot")},
    "litres": {"S": ONE, "Birch": [[B], [], ["Fuel", "Quantity", "Unit"], ["Propane", 300, "L"]]},
    "litres, fuel in the tab": {"S": ONE, "Birch propane": [["Month", "Litres"], ["January", 300]]},
    "MMBtu": {"S": ONE, "Birch": [[B], [], ["Fuel", "MMBtu"], ["Propane", 55]]},
    "CO2e only, titled": {"S": ONE, "Birch": [[B], [], ["Fuel", "CO2e (t)"], ["Propane", 3.4]]},
    "transposed": {"S": ONE, "B": [["Site code", *MONTHS], ["BH2 propane", *[50] * 12]]},
    "label and value": {"S": ONE, "Birch": [["Site", B], ["Fuel", "Propane"], ["Annual use (gal)", 600]]},
    "LPG": {"S": ONE, "Birch": [[B], [], ["Fuel", "Quantity", "Unit"], ["LPG", 600, "gal"]]},
    "fleet-like tab": {"S": ONE, "Yard equipment": [["Site", "Propane (gal)"], [B, 600]]},
    "rows from row 41": {"S": [H, *log(A, 100) * 4, *log(B, 50)]},
    **{f"written {w}": {"S": ONE, "Birch": [[B], [], ["Fuel", "Quantity", "Unit"], ["Propane", w, "gal"]]}
       for w in ("600 gal", "~600", "600 (est.)")},
    "written in a site-code table": {"S": [["Site code", "Fuel", "Used"], ["AP1", "Propane", "1,200 gal"],
                                           ["BH2", "Propane", "600 gal"]], "T": ONE},
    "CO2e only, by site code": {"S": ONE, "S2": [["Site code", "Fuel", "CO2e (t)"], ["AP1", "Propane", 6.84],
                                                 ["BH2", "Propane", 3.42]]},
    **{f"header {h}": {"S": ONE, "Birch": column(h)} for h in (
        "Year total (gal)", "Full year (gal)", "Meter total (gal)", "Gallons (meter reading)", "Gallons per month",
        "Gallons delivered to date", "Gallons (invoices)", "Gallons (bill)", "Gallons by delivery date",
        "Month total gal", "Total gallons", "Annual gallons", "Site #2", "Plant #2 gal", "Bldg #2")},
}


@pytest.mark.parametrize("book", TWO_SITES.values(), ids=TWO_SITES)
@pytest.mark.parametrize("facilities", [[A], None], ids=["a list of one", "no list"])
def test_a_second_site_leaves_the_line_empty(book: Sheets, facilities: list[str] | None) -> None:
    located = read(book, facilities)
    assert located.line(KEY).found == {}
    assert all(located.refuses(KEY, "activity.total", sheet, 2) for sheet in book)


SUMMARY_T = [["GHG inventory 2024"], ["Source", "t CO2e"], ["Propane, stationary", 10.26], ["Scope 1", 10.26]]


@pytest.mark.parametrize("book, shown", [
    ({"S": [*ROWS, ["Total", "Propane", "2024", 1800, "gal", 10.26]]}, {"activity.total": 1800, "sum_co2e": 10.26}),
    ({"S": [*ROWS, [None, None, "Grand total", 1800, "gal", 10.26]]}, {"activity.total": 1800, "sum_co2e": 10.26}),
    ({"S": [*ROWS, ["Total", "Propane", "2024", None, None, 10.26]]}, {"sum_co2e": 10.26}),
    ({"S": ONE, "Summary": SUMMARY_T}, {"sum_co2e": 10.26}),
    ({"S": ONE, "S2": [H, *log(B, 50), tot(B, 600)], "Summary": [["Summary"], ["Fuel", "Quantity", "Unit"],
                                                                  ["Propane", 1800, "gal"]]}, {"activity.total": 1800}),
], ids=["a larger total", "a grand total", "a larger CO2e total", "a summary in tonnes", "two sites and a summary"])
@pytest.mark.parametrize("facilities", [[A], None], ids=["a list of one", "no list"])
def test_a_different_printed_total_is_the_only_thing_said(book: Sheets, shown: dict[str, float],
                                                          facilities: list[str] | None) -> None:
    located = read(book, facilities)
    assert {k: v.value for k, v in located.line(KEY).found.items()} == shown
    assert located.refuses(KEY, "activity.total", "S", 2)


# --- one site, in ordinary workbooks --------------------------------------------------------------------------------
def one(extra: Sheets | None = None, stationary: list[list[Any]] = ONE) -> Sheets:
    return {"Stationary": stationary, **(extra or {})}


def with_column(header: str, site_of_total: str = A) -> list[list[Any]]:
    return [[*H, header], *[[*r, 210] for r in log(A, 100)], [*tot(site_of_total, 1200), 2520]]


def tab(name: str, *rows_: list[Any]) -> Sheets:
    return one({name: list(rows_)})


QUARTERS = [r for q in range(4) for r in (*log(A, 100)[q * 3:q * 3 + 3], tot(A, 300, f"Q{q + 1} subtotal"))]
ORDINARY: dict[str, Sheets] = {
    "plain": one(),
    "quarter subtotals": one(stationary=[H, *QUARTERS, tot(A, 1200)]),
    "quarter subtotals, no facility": one(stationary=[H, *[
        [None, None, *r[2:]] if "subtotal" in r[2] else r for r in QUARTERS], tot(A, 1200)]),
    "prior-year column": one(stationary=[["Facility", "Fuel", "Unit", "2023 quantity", "2024 quantity", "CO2e (t)"],
                                         [A, "Propane", "gal", 1100, 1200, 6.84]]),
    **{f"column {h}": one(stationary=with_column(h)) for h in (
        "Cost ($)", "Cost", "Amount", "Amount paid", "Total paid", "Spend (USD)", "USD", "Unit price", "Tank size (gal)",
        "Invoice no.", "Delivery #")},
    "heat content and MMBtu": one(stationary=[
        ["Facility", "Fuel", "Month", "Quantity", "Unit", "HHV (MMBtu/gal)", "MMBtu", "CO2e (t)"],
        *[[A, "Propane", f"{m} 2024", 100, "gal", .091, 9.1, .57] for m in MONTHS],
        [A, "Propane", "Total 2024", 1200, "gal", None, 109.2, 6.84]]),
    "factors per MMBtu": tab("Emission Factors", ["Fuel", "kg CO2 per MMBtu", "g CH4 per MMBtu"], ["Propane", 62.87, 3]),
    "factors with a unit column": tab("Emission Factors", ["Fuel", "CO2", "CH4", "Units"],
                                      ["Propane", 62.87, .003, "kg/MMBtu"]),
    "factors as value and unit": tab("Emission Factors", ["Fuel", "Gas", "Value", "Unit"],
                                     ["Propane", "CO2", 62.87, "kg/MMBtu"]),
    "conversions": tab("Conversions", ["From", "To", "Multiply by"], ["gal propane", "MMBtu", .091]),
    "GWP": tab("GWP", ["Gas", "AR5"], ["CO2", 1], ["CH4", 28]),
    "floor area": tab("Facility List", ["Facility", "Floor area (sq ft)"], [A, 42000], [B, 9000]),
    "employees": tab("Facility List", ["Facility", "Employees"], [A, 42], [B, 9]),
    "year opened": tab("Facility List", ["Facility", "Opened"], [A, 1998], [B, 2004]),
    "production": tab("Production", ["Month", "Units produced"], ["January", 900]),
    "electricity": tab("Electricity", ["Facility", "Usage", "Unit"], [A, 5000, "kWh"], [B, 700, "kWh"]),
    "electricity, unit in the title": tab("Electricity", ["Purchased electricity, kWh"], [], ["Facility", "Usage"],
                                          [A, 5000], [B, 700]),
    "refrigerants": tab("Refrigerants", ["Refrigerant", "Charge (kg)", "CO2e (t)"], ["R-410A", 50, 3.8]),
    "water": tab("Water", ["Month", "Gallons"], ["January", 9000]),
    "diesel": tab("Diesel", ["Facility", "Fuel", "Quantity", "Unit"], [A, "Diesel", 300, "gal"],
                  [B, "Diesel", 200, "gal"]),
    "diesel by tab": tab("Diesel", ["Generator diesel 2024"], [], ["Facility", "Gallons"], [A, 300], [B, 200]),
    "natural gas": tab("Natural Gas", ["Month", "Therms"], ["January", 900]),
    "generators": tab("Equipment", ["Equipment", "Fuel", "Capacity (MMBtu/hr)"], ["Boiler 1", "Propane", 5]),
    "tank": tab("Equipment", ["Equipment", "Fuel", "Tank size (gal)"], ["Tank 1", "Propane", 1000]),
    "fleet diesel": tab("Fleet", ["Vehicle", "Fuel", "Gallons"], ["Truck 1", "Diesel", 700]),
    "fleet propane": tab("Fleet", ["Facility", "Vehicle", "Fuel", "Quantity", "Unit"],
                         [A, "Forklift", "Propane", 912, "gal"]),
    "a rounded summary": tab("Summary", ["GHG inventory 2024"], ["Source", "Quantity (thousand gal)"], ["Propane", 1.2]),
    "a value column": tab("Summary", ["Example Co 2024"], ["Metric", "Value"], ["Reporting year", 2024]),
    "revenue": tab("Intensity", ["Metric", "Amount"], ["Revenue (million)", 12.5]),
    "notes": tab("Notes", ["Version", "2"], ["Date", "2025-02-01"]),
    "CO2e by fuel": tab("By fuel", ["Fuel", "CO2e (t)"], ["Propane", 6.84], ["Diesel", 3]),
}


@pytest.mark.parametrize("book", ORDINARY.values(), ids=ORDINARY)
def test_with_one_facility_listed_an_ordinary_workbook_is_read(book: Sheets) -> None:
    located = read(book, [A])
    assert said(located)["activity.total"] == 1200
    assert (located.line(KEY).found["identity"].value, located.line(KEY).found["identity"].sheet) == (A, "Stationary")


@pytest.mark.parametrize("book", [one(), one({"Fleet": ORDINARY["fleet propane"]["Fleet"]})], ids=["alone", "fleet"])
@pytest.mark.parametrize("facilities", [None, [], [A, B], [B], ["Alder Road Yard"]],
                         ids=["no list", "an empty list", "two listed", "another listed", "a look-alike listed"])
def test_without_that_one_facility_a_sites_figure_is_not_the_companys(book: Sheets,
                                                                      facilities: list[str] | None) -> None:
    assert read(book, facilities).line(KEY).found == {}


# --- (a): a total the workbook prints for no one site ----------------------------------------------------------------
def summary(*rows_: list[Any]) -> Sheets:
    return one({"Summary": [["Example Co GHG inventory 2024"], *rows_]})


AGREEING = {
    "the fuel's quantity": summary(["Source", "Quantity", "Unit", "t CO2e"], ["Propane", 1200, "gal", 6.84]),
    "the fuel's tonnes": summary(["Source", "t CO2e"], ["Propane", 6.84]),
    "every stationary tonne": summary(["Greenhouse gas emissions", "t CO2e"], ["Stationary combustion", 6.84]),
    "a total row": one(stationary=[*ROWS, ["Total", "Propane", "2024", 1200, "gal", 6.84]]),
    "a total row under a cost column": one(stationary=[[*H, "Cost"], *[[*r, 210] for r in log(A, 100)],
                                                       ["Total", "Propane", "2024", 1200, "gal", 6.84, 2600]]),
}


@pytest.mark.parametrize("book", AGREEING.values(), ids=AGREEING)
@pytest.mark.parametrize("facilities", [None, [A, B]], ids=["no list", "two listed"])
def test_a_total_for_no_one_site_that_agrees_fills_the_line(book: Sheets, facilities: list[str] | None) -> None:
    assert said(read(book, facilities))["activity.total"] == 1200


def test_a_row_in_the_companys_name_is_read_as_before() -> None:
    book = one(stationary=[*ROWS, ["Company-wide", "Propane", "2024", 1800, "gal", 10.26]])
    assert read(book, None).line(KEY).found["activity.record.1"].value == 1800


def answers(*cells: tuple[str, str, str]) -> AiLocator:
    client = FakeClient([{"line": KEY, "value_id": value_id, "sheet": "Stationary", "cell": cell, "value": value}
                         for value_id, cell, value in cells])
    return AiLocator(settings=settings(), client_factory=lambda s: client, ledger=FakeLedger())  # type: ignore[arg-type, return-value]


def test_the_ai_takes_no_row_of_a_site_that_is_not_the_company() -> None:
    located = read(one(), None, ai=answers(("activity.total", "D14", "1200"), ("sum_co2e", "F14", "6.84")))
    assert located.line(KEY).found == {}
