"""A figure that names a site is that site's. A company-wide line takes only what is plainly the company's, or the one
listed facility's where nothing else of the fuel is there; anything uncertain is empty. Invented company and figures."""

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
                         client="Example Co",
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


# --- what is plainly the company's -----------------------------------------------------------------------------------
GI = ["Example Co GHG inventory 2024"]
HK = ["Facility", "Fuel", "Quantity", "Unit", "CO2e (kg)"]
BOTH = [*log(A, 100), *log(B, 50)]


def summary(*rows_: list[Any]) -> Sheets:
    return one({"Summary": [GI, *rows_]})


def found(book: Sheets, facilities: list[str] | None = None) -> dict[str, tuple[Any, str | None]]:
    return {k: (v.value, v.unit) for k, v in read(book, facilities).line(KEY).found.items()
            if k in ("activity.total", "sum_co2e")}


@pytest.mark.parametrize("book, shown", [
    ({"Stationary": [H, *BOTH, ["Total", "Propane", "2024", 1800, "gal", 10.26]]},
     {"activity.total": (1800, "gal"), "sum_co2e": (10.26, "t CO2e")}),
    ({"Summary": [GI, ["Source", "t CO2e"], ["Propane", 10.26]],
      "Stationary": [H, *BOTH, ["Total", "Propane", "2024", 1800, "gal", 10.26]]},
     {"activity.total": (1800, "gal"), "sum_co2e": (10.26, "t CO2e")}),
    ({"S": [HK, [A, "Propane", 1200, "gal", 6840], [B, "Propane", 600, "gal", 3420],
            ["Total", "Propane", 1800, "gal", 10260]]},
     {"activity.total": (1800, "gal"), "sum_co2e": (10260, "kg CO2e")}),
    ({"S": [HK, ["Company-wide", "Propane", 1800, "gal", 10260]]},
     {"activity.total": (1800, "gal"), "sum_co2e": (10260, "kg CO2e")}),
], ids=["a table of two sites", "and a summary apart", "in kg", "a company-wide row"])
@pytest.mark.parametrize("facilities", [None, [A, B]], ids=["no list", "two listed"])
def test_the_companys_own_row_is_read(book: Sheets, shown: dict[str, Any], facilities: list[str] | None) -> None:
    assert found(book, facilities) == shown


Q: list[list[Any]] = [["Fuel", "Quantity", "Unit", "t CO2e"], ["Propane", 600, "gal", 3.42]]
BIRCH = [GI, [B], [], *Q]
NOT_THE_COMPANYS: dict[str, Sheets] = {
    "P1 a site title under the inventory's": one({"Birch": BIRCH}),
    "P2 a tab named for a site's summary": one({"Birch Hollow summary": Q}),
    "P3 a title naming a site's summary": one({"Birch": [[f"{B} - summary"], [], *Q]}),
    "P4 an Address column": one({"Other": [GI, [], ["Address", "Fuel", "Quantity", "Unit"],
                                           ["19 Ferry St", "Propane", 600, "gal"]]}),
    "P5 a Warehouse column": one({"Other": [GI, [], ["Warehouse", "Fuel", "Quantity", "Unit"],
                                            ["Kent", "Propane", 600, "gal"]]}),
    "P9 another site's tab with only a larger total": one({"Birch": [[B], [], ["Month", "Propane (gal)"],
                                                                     ["Total", 2000]]}),
    "P13 site blocks on the summary": summary([], [B], ["Source", "t CO2e"], ["Propane", 3.42], ["Scope 1", 3.42]),
    "P14 a summary in kg": summary(["Source", "kg CO2e"], ["Propane", 10260]),
    "P15 a summary in lb": summary(["Source", "CO2e (lb)"], ["Propane", 22619]),
    "P16 a unit column in kg": summary(["Source", "CO2e", "Unit"], ["Propane", 10260, "kg"]),
    "P21 thousand gal": summary(["Source", "Quantity", "Unit"], ["Propane", 1.8, "thousand gal"]),
    "M3 the company's tonnes, the site's gallons": {"S": [r[:5] for r in ONE],
                                                    "Summary": [GI, ["Source", "t CO2e"], ["Propane", 10.26]]},
    "a site's total in the site's own tab": {A: [[f"{A} GHG inventory 2024"], [], ["Facility", "Fuel", "Quantity", "Unit"],
                                                 [A, "Propane", 1200, "gal"], ["Total", "Propane", 1200, "gal"]]},
    "a larger total under one site": {"S": [*ROWS, ["Total", "Propane", "2024", 1800, "gal", 10.26]]},
    "a summary that only agrees": summary(["Source", "Quantity", "Unit"], ["Propane", 1200, "gal"]),
    "a scope 3 total": summary(["Source", "t CO2e"], ["Scope 3 upstream propane", 1.1]),
    "a baseline column": summary(["Source", "Baseline t CO2e"], ["Propane", 9.9]),
    "two sites, no total": {"S": [H, *BOTH]},
    "two sites, quantity total that differs": {"S": [H, *BOTH, ["Total", "Propane", "2024", 2000, "gal", None]]},
}


@pytest.mark.parametrize("book", NOT_THE_COMPANYS.values(), ids=NOT_THE_COMPANYS)
@pytest.mark.parametrize("facilities", [None, [A, B]], ids=["no list", "two listed"])
def test_what_is_not_plainly_the_companys_is_not_shown(book: Sheets, facilities: list[str] | None) -> None:
    assert read(book, facilities).line(KEY).found == {}


@pytest.mark.parametrize("book", [v for k, v in NOT_THE_COMPANYS.items() if k.startswith(("P", "M"))],
                         ids=[k for k in NOT_THE_COMPANYS if k.startswith(("P", "M"))])
def test_nor_with_a_list_of_one(book: Sheets) -> None:
    assert read(book, [A]).line(KEY).found == {}


def test_a_stationary_total_that_is_just_the_sites_emissions_fills_the_line() -> None:
    book = summary(["Greenhouse gas emissions", "t CO2e"], ["Stationary combustion", 6.84])
    assert found(book) == {"activity.total": (1200, "gal"), "sum_co2e": (6.84, "t CO2e")}
    without_tonnes: Sheets = {"Stationary": [r[:5] for r in ONE], "Summary": book["Summary"]}
    assert found(without_tonnes) == {}
    on_the_sites_tab: Sheets = {"Stationary": ONE, "Other": [[f"{A} summary"], ["Source", "t CO2e"],
                                                     ["Stationary combustion", 6.84]]}
    assert found(on_the_sites_tab) == {}


@pytest.mark.parametrize("listed, filled", [
    ("Alder Point Plant", True), ("ALDER POINT PLANT ", True), ("Alder Point", True), ("Alder Point Plant 2", False),
    ("Point", False), ("Plant", False), ("Alder", False), ("Alder Point Plant, Kent WA", False),
    ("The Alder Point Plant", False), ("Alder Pt. Plant", False),
])
def test_the_listed_facility_has_to_be_the_site_by_name(listed: str, filled: bool) -> None:
    assert bool(found(one(), [listed])) is filled


@pytest.mark.parametrize("written", ["Plant", "Alder Point Plant 2", "Alder Point Plant North", "AP-01", "Plant 2"])
def test_another_name_in_the_workbook_is_not_the_listed_facility(written: str) -> None:
    assert found({"S": [H, *log(written, 100), tot(written, 1200)]}, [A]) == {}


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


# --- the company's total has to cover every site in the workbook ------------------------------------------------------
HH: list[object] = ["Facility", "Fuel", "Quantity", "Unit", "CO2e (t)"]
OWN = ["Example Co"]
AA: list[object] = [A, "Propane", 1200, "gal", 6.84]
BB: list[object] = [B, "Propane", 600, "gal", 3.42]
CC: list[object] = ["Cedar Mill", "Propane", 300, "gal", 1.71]
AB_TOTAL: list[object] = ["Total", "Propane", 1800, "gal", 10.26]
NOT_EVERY_SITE: dict[str, Sheets] = {
    "a third site on another tab": {"T1": [HH, AA, BB, AB_TOTAL], "T2": [HH, CC]},
    "a site tab with no facility column": {"T1": [HH, AA, BB, AB_TOTAL],
                                           "Cedar Mill": [["Fuel", "Quantity", "Unit"], ["Propane", 300, "gal"]]},
    "a site with the company's name": {"S": [HH, ["Example Co", "Propane", 1200, "gal", 6.84], BB]},
    "a tab headed with the company name": {"Stationary": [HH, AA], "S2": [OWN, [], *Q]},
    "the same with an equal figure": {"Stationary": [HH, AA], "S2": [OWN, [], ["Fuel", "Quantity", "Unit", "t CO2e"],
                                                                     ["Propane", 1200, "gal", 6.84]]},
    "a summary that says more for a site": {"S": [HH, AA, BB, AB_TOTAL],
                                            "Summary": [HH, [A, "Propane", 1300, "gal", 7.41]]},
}


@pytest.mark.parametrize("book", NOT_EVERY_SITE.values(), ids=NOT_EVERY_SITE)
@pytest.mark.parametrize("facilities", [[A], None], ids=["a list of one", "no list"])
def test_a_total_that_does_not_cover_every_site_is_not_the_companys(book: Sheets,
                                                                    facilities: list[str] | None) -> None:
    assert read(book, facilities).line(KEY).found == {}


@pytest.mark.parametrize("book", [
    {"S": [HH, AA, ["Subtotal Alder", "Propane", 1200, "gal", 6.84], BB, ["Subtotal Birch", "Propane", 600, "gal", 3.42],
           ["Grand total", "Propane", 1800, "gal", 10.26]]},
    {"S": [HH, AA, BB, AB_TOTAL], "Summary": [GI, HH, AA, BB, AB_TOTAL]},
], ids=["subtotals and a grand total", "two sites and a summary repeating them"])
@pytest.mark.parametrize("facilities", [[A, B], None], ids=["two listed", "no list"])
def test_a_total_over_every_site_is_read(book: Sheets, facilities: list[str] | None) -> None:
    assert found(book, facilities) == {"activity.total": (1800, "gal"), "sum_co2e": (10.26, "t CO2e")}


def test_the_companys_name_above_one_listed_sites_table_says_nothing_about_the_site() -> None:
    book: Sheets = {"Stationary": [OWN, [], *ONE]}
    assert found(book, [A]) == {"activity.total": (1200, "gal"), "sum_co2e": (6.84, "t CO2e")}
    assert found(book) == {}
    assert found(book, [A, B]) == {}


@pytest.mark.parametrize("hidden", [[HH, BB], [[B], [], *Q]], ids=["rows", "a titled tab"])
@pytest.mark.parametrize("facilities", [[A], None], ids=["a list of one", "no list"])
def test_a_hidden_sheet_with_the_fuel_is_another_site(hidden: list[list[Any]], facilities: list[str] | None) -> None:
    for shown in ([HH, AA], [HH, AA, BB, AB_TOTAL]):
        grid = grid_of({"S": shown})
        grid.unseen += [x for row in hidden for value in row for x in ("Extra", str(value))]
        located = locate.locate(grid, [LINE], year=2024, document_id="WB", facilities=facilities, client="Example Co",
                                org_id="11111111-1111-1111-1111-111111111111")
        assert located.line(KEY).found == {}


def test_a_hidden_list_of_fuels_is_no_site() -> None:
    grid = grid_of({"S": ONE})
    grid.unseen += [x for value in ("Fuel", "Propane", "Diesel") for x in ("Lists", value)]
    located = locate.locate(grid, [LINE], year=2024, document_id="WB", facilities=[A], client="Example Co",
                            org_id="11111111-1111-1111-1111-111111111111")
    assert "activity.total" in located.line(KEY).found
