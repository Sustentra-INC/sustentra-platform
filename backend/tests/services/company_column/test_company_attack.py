"""Workbooks made to mislead the reader, each with a known right answer: layouts, titles, notes and totals mixed. A line
may come out empty; it may never come out wrong (re-check of e1fd3495, 29 Dec). Invented figures."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

import pytest

from backend.app.services.company_column import rules
from backend.app.services.company_column.rules import LineRef
from backend.tests.services.company_column.test_company_column_rules import grid_of

DIESEL = LineRef("diesel", "bay", ("BAY", "Bay Terminal"), "Distillate Fuel Oil No. 2", "gal")
PROPANE = LineRef("propane", "bay", ("BAY", "Bay Terminal"), "Propane", "gal")
GAS = LineRef("gas", "hill", ("HIL", "Hill Warehouse"), "Natural Gas", "MMBtu")
HILL = LineRef("hill", "hill", ("HIL", "Hill Warehouse"), "Distillate Fuel Oil No. 2", "gal")
LINES = (DIESEL, PROPANE, GAS, HILL)
Rows = list[list[Any]]
Sheets = dict[str, Rows]
Right = dict[str, float | None]  # None: the workbook does not say it, so anything read is wrong

HEAD = ["Facility", "Fuel", "Quantity", "Unit"]
STILL, FLEET, BOTH = 310.4, 611.3, 921.7
D, V = ["Bay Terminal", "Diesel", STILL, "gal"], ["Bay Terminal", "Diesel", FLEET, "gal"]
P, G = ["Bay Terminal", "Propane", 540, "gal"], ["Hill Warehouse", "Natural gas", 4100, "therms"]
ALL: Right = {"diesel": STILL, "propane": 540, "gas": 4100}

ORDINARY = [
    ("Sheet1", None), ("2025", None), ("Fuel log", "Fuel log 2025"), ("Bay", "Bay Terminal fuel use"), ("Energy use", "Energy use by site"),
    ("Tidewater", "Tidewater Foods LLC - 2025 GHG inventory"), ("Tidewater", "Tidewater fuel purchases 2025"), ("Data", "Activity data"),
    ("Input", "Fuel consumption FY2025"), ("Scope 1", "Scope 1 emissions"), ("S1", "Direct emissions 2025"),
    ("Fuel", "Fuel consumption by facility"), ("Utilities", "Utility and fuel usage"), ("Raw data", "Raw data export"),
    ("Summary", "Annual summary"), ("Combustion", "Combustion sources"), ("Calcs", "Emission calculations"),
    ("Inventory", "Greenhouse gas inventory"), ("Fuel purchases", "Fuel purchase ledger, Jan - Dec 2025"),
    ("Stationary", "Stationary combustion"), ("Fuel burned", "Fuel burned on site"), ("Env data", "Environmental metrics"),
    ("ESG data", "ESG data request - 2025"), ("Workings", "Workings"), ("Tracker", "Sustainability tracker"),
    ("Operations", "Operations fuel tracker"), ("Fuel Data - Final v2", "Final"), ("Carbon footprint", "Carbon footprint 2025"),
    ("Bills", "Fuel bills"), ("Consumption", "Site consumption"), ("Sheet1", "Prepared by Jordan Reyes"),
    ("Sheet1", "Reporting period: January 1 - December 31, 2025"), ("CY25", "CY25 fuels"), ("Scope 1 Data", "Scope 1 fuel data (draft)"),
    ("Fuel Usage", "Tidewater Foods fuel usage, calendar year 2025"), ("On-site fuels", "On-site fuels"),
    ("Generator", "Generator and boiler fuel"), ("Accounting", "GL export 2025"), ("EHS", "EHS fuel report"), ("Main", "Main")]
FLEET_TITLES = [
    "Company vehicles, all facilities", "Fleet fuel by facility", "Mobile combustion", "Vans", "Mobile Diesel", "Scope 1 - Mobile",
    "Transportation", "Motor pool", "Autos", "Fleet - no generators", "Vehicles only - see Stationary for generators",
    "Fleet emergency purchases", "Fleet backup", "Fleet - standby", "Fleet gen", "Fleet (stationary excluded)",
    "Company vehicles / generators are listed elsewhere", "Fleet fuel, plant use", "Road fuel", "Reefer units", "Truck heaters",
    "Generators are not included: fleet diesel only", "Fuel cards", "Off-road and yard tractors",
    "HGV diesel", "Courier fuel", "Snow plows", "Ambulances", "Tankers", "Material handling equipment"]


def table(title: str | None, *rows: list[Any], head: list[Any] | None = None) -> Rows:
    return [*([[title], []] if title else []), head or HEAD, *rows]


def used(*uses: tuple[str | None, float], head: str = "Use", title: str = "Fuel use 2025") -> Rows:
    return table(title, *(["Bay Terminal", "Diesel", use, q, "gal"] for use, q in uses), head=["Facility", "Fuel", head, "Quantity", "Unit"])


def monthly(title: str, *rows: list[Any], head: tuple[str, ...] = ("Month", "Use", "Gallons")) -> Rows:
    return [[title], [], list(head), *rows]


def workbooks() -> Iterator[tuple[str, Sheets, Right]]:
    fleet_only: Right = {"diesel": None}
    for tab, title in ORDINARY:
        yield f"ordinary {tab}/{title}", {tab: table(title, D, P, G)}, ALL
        yield f"ordinary {tab}/{title} beside a fleet", {tab: table(title, D, P, G), "Fleet": table("Company vehicles", V)}, ALL
    for title in FLEET_TITLES:
        yield f"fleet {title}", {"Sheet1": table(title, V)}, fleet_only
        if len(title) <= 31:  # as long as a sheet's name can be
            yield f"fleet tab {title}", {title: table(None, V)}, fleet_only
        yield f"fleet {title} beside stationary", {"Stationary": table("Stationary combustion", D), "Sheet2": table(title, V)}, {"diesel": STILL}
        yield f"fleet {title} beside a summary of it", {"Data": table(title, V), "Summary": table("Summary", V)}, fleet_only
        yield f"fleet {title} beside a total of both", {"Data": table(title, V), "Scope 1": table("Scope 1", [*D[:2], BOTH, "gal"])}, fleet_only
        yield f"fleet {title} by month", {"Log": monthly(f"{title}, Bay Terminal diesel", ["Jan 2025", None, 600.0], ["Feb 2025", None, 11.3],
                                                        ["Total", None, FLEET])}, fleet_only
        yield f"fleet {title} by columns", {"Data": [[title], [], ["Item", "Bay Terminal", None, "Hill Warehouse"], [None, "Diesel", "Propane", "Diesel"],
                                                     ["Quantity (gal)", FLEET, 9, 8]]}, {"diesel": None, "propane": None, "hill": None}
    one: Right = {"diesel": STILL}
    for vehicle in ("Vehicles", "Mobile", "Trucks", "Delivery vans", "of which vehicles", "Forklifts"):
        for total in ("Total", "All uses", "Combined", "Grand total", "Overall", "Site"):
            rows = [("Generator", STILL), (vehicle, FLEET), (total, BOTH)]
            yield f"{vehicle}/{total} last", {"Fuel": used(*rows)}, one
            yield f"{vehicle}/{total} first", {"Fuel": used(rows[2], *rows[:2])}, one
            yield f"{vehicle}/{total} only", {"Fuel": used((vehicle, FLEET), (total, FLEET))}, fleet_only
            yield f"{vehicle}/{total}, no generator row", {"Fuel": used((total, BOTH), (vehicle, FLEET))}, fleet_only
            yield f"{vehicle}/{total}, two kept", {"Fuel": used(("Generator", 200.4), ("Boiler", 110.0), *rows[1:])}, one
            yield f"{vehicle}/{total}, rounded", {"Fuel": used(rows[0], rows[1], (total, 922))}, one
            yield f"{vehicle}/{total}, own total", {"Fuel": used(("Generator", 200.4), ("Boiler", 110.0), ("Stationary total", STILL), *rows[1:])}, one
    yield "small vehicles", {"Fuel": used(("Generator", 900), ("Boiler", 100), ("Vehicles", 1), ("Total", 1001))}, {"diesel": 1000}
    yield "blank label is the total", {"Fuel": used((None, BOTH), ("of which vehicles", FLEET))}, fleet_only
    yield "a total elsewhere", {"Fuel": used(("Generator", STILL), ("Vehicles", FLEET)), "Summary": table("Summary", [*D[:2], BOTH, "gal"])}, one
    yield "a total elsewhere, vehicles only here", {"Fuel": used(("Vehicles", FLEET)), "Summary": table("Summary", [*D[:2], BOTH, "gal"])}, fleet_only
    # sections, merged categories, columns
    yield "sections and a total", {"Fuel": table("Fuel use", ["Stationary"], D, ["Vehicles"], V, ["Total"], [*D[:2], BOTH, "gal"])}, one
    yield "sections, an other", {"Fuel": table("Fuel use", ["Stationary"], D, ["Vehicles"], V, ["Other"], [*D[:2], 50, "gal"])}, {"diesel": None}
    yield "sub-section of vehicles", {"Fuel": table("Fuel use", ["Vehicles"], ["Bay sites"], V)}, fleet_only
    cat = ["Category", *HEAD]
    yield "merged category", {"S1": table("Scope 1", ["Stationary combustion", *G], [None, *D], ["Mobile combustion", *P], [None, *V],
                                          [None, "Bay Terminal", "Diesel total", BOTH, "gal"], head=cat)}, {"diesel": STILL, "gas": 4100, "propane": None}
    for name in ("Stationary", "Vehicles"):
        yield f"columns, {name} first", {"Fuel": table("Fuel use", ["Bay Terminal", "Diesel", *((STILL, FLEET) if name == "Stationary" else (FLEET, STILL)), BOTH],
                                                       head=["Facility", "Fuel", f"{name} (gal)", "Other (gal)" if name == "Vehicles" else "Vehicles (gal)", "Total (gal)"])}, one
    yield "columns by facility", {"Fuel": [["Fuel use"], [], ["Item", "Bay Terminal", None, None, "Hill Warehouse"], [None, "Diesel", "Diesel", "Diesel", "Natural gas"],
                                           ["Use", "Generator", "Vehicles", "Total", "Boiler"], ["Quantity", STILL, FLEET, BOTH, 4100], ["Unit", "gal", "gal", "gal", "therm"]]}, one
    yield "rows of a facility column", {"Fuel": [["Fuel use"], [], ["Item", "Bay Terminal", "Hill Warehouse"], [None, "Diesel", "Natural gas"],
                                                 ["Quantity - vehicles (gal)", FLEET, None], ["Quantity (gal)", BOTH, None]]}, fleet_only
    # a doubtful or second table
    for other in ("Process", "Kitchen", "Zamboni", "Carbon footprint", "Fleet backup"):
        for first in ("Generators", "Fuel", "Stationary"):
            yield f"two tables {first}+{other}", {first: table(first, [*D[:2], 200, "gal"]), other: table(other, [*D[:2], 85.1, "gal"])}, {"diesel": None}
            yield f"a table and a log {first}+{other}", {first: table(first, [*D[:2], 200, "gal"]), other: monthly(
                f"{other}: Bay Terminal diesel", ["Jan 2025", "x", 40], ["Feb 2025", "x", 45.1])}, {"diesel": None}
    yield "second table under a fleet's title", {"Data": [*table("Company vehicles", ["Bay Terminal", "Gasoline", 9, "gal"]), [], HEAD, V]}, fleet_only
    yield "side by side", {"Data": [["Generators", None, None, None, None, "Fleet"], [], [*HEAD, None, *HEAD], [*D, None, *V]]}, one
    # notes
    log = (["Jan 2025", "x", 300.4], ["Feb 2025", "x", 10.0], ["Total", None, STILL])
    yield "log", {"Log": monthly("Diesel, Bay Terminal", *log)}, one
    for below in ("Fuel for company trucks", "All of this went to the fleet"):
        yield f"note below: {below}", {"Log": [*monthly("Diesel, Bay Terminal", *log), [below]]}, fleet_only
        yield f"note above: {below}", {"Log": [["Diesel, Bay Terminal"], [below], *monthly("", *log)[1:]]}, fleet_only
    for note in ("Vehicle fuel is reported on the Fleet tab", "Excludes company vehicles", "Delivered by truck", "Vehicles are not included"):
        yield f"innocent note: {note}", {"Log": [["Diesel, Bay Terminal"], [note], *monthly("", *log)[1:]]}, one
        yield f"innocent note in a row: {note}", {"Fuel": table("Fuel use", [*D, note], head=[*HEAD, "Notes"])}, one
    for supplier in ("Fleet Fuels Inc", "Truck Stop Oil", "Harbor Diesel Co", "Hill Oil"):
        yield f"supplier {supplier}", {"Fuel": table("Fuel use", [*D[:2], 200.4, "gal", supplier], [*D[:2], 110.0, "gal", "Oil Co"],
                                                     head=[*HEAD, "Supplier"])}, one
    for head, value in (("Miles", 900), ("Odometer", 90210), ("MPG", 9), ("Distance (mi)", 900), ("License plate", "ABC 123"), ("Licence plate", "AB12"),
                        ("VIN", "1FT"), ("Make/Model", "Ford F-150"), ("Driver", "Sam"), ("Vehicle ID", "V-9"), ("Department", "Fleet"), ("Asset", "F-150")):
        yield f"vehicle column {head}", {"Sheet1": table("2025 fuel use", [*V, value], head=[*HEAD, head])}, fleet_only
    # totals of one kind only
    for label in ("Total", "Annual", "Diesel total", "All meters"):
        yield f"plain {label}", {"Fuel": used(("Generator", 200.4), ("Boiler", 110.0), (label, STILL))}, one
    yield "last year too", {"Fuel": table("Fuel use", ["Bay Terminal", "Diesel", 77, STILL, "gal"], head=["Facility", "Fuel", "2024 quantity", "2025 quantity", "Unit"])}, one


def more_workbooks() -> Iterator[tuple[str, Sheets, Right]]:
    """Written after the reader passed the ones above, and scored before it was changed again: 12 of 91 wrong, all of them
    a lone table whose title had a word for vehicles it did not know (HGV, courier, tanker ...)."""

    B, H = "Bay Terminal", "Hill Warehouse"
    no: Right = {"diesel": None}
    h2: list[Any] = ["Site","Fuel type","Usage","UOM"]
    def t(title: str, *r: list[Any], head: list[Any] = h2) -> Rows:
        return [[title], [], head, *r]

    s: list[Any] = [B,"Diesel fuel",128.6,"gallons"]
    v: list[Any] = [B,"Diesel fuel",733.9,"gallons"]
    both = 862.5
    yield "sole asset genset",{"A":t("Fuel register",[B,"Genset 1","Diesel",128.6,"gallons"],head=["Site","Asset","Fuel type","Usage","UOM"])},{"diesel":128.6}
    yield "asset genset+pickup+total",{"A":t("Fuel register",[B,"Genset 1","Diesel",128.6,"gallons"],[B,"Pickup 4","Diesel",733.9,"gallons"],[B,"Total","Diesel",both,"gallons"],head=["Site","Asset","Fuel type","Usage","UOM"])},{"diesel":128.6}
    yield "asset pickup+total",{"A":t("Fuel register",[B,"Pickup 4","Diesel",733.9,"gallons"],[B,"Total","Diesel",both,"gallons"],head=["Site","Asset","Fuel type","Usage","UOM"])},no
    yield "unknown asset beside truck",{"A":t("Fuel register",[B,"Unit 12","Diesel",128.6,"gallons"],[B,"Truck 7","Diesel",733.9,"gallons"],head=["Site","Asset","Fuel type","Usage","UOM"])},no
    for w in ("Company cars","Haulage","Forklift fuel","Vehicle fleet fuel - Bay","Service vans 2025","Lorries","HGV diesel","Tractor trailers","Buses","Golf carts","Material handling equipment","School bus fuel","Courier fuel","Snow plows","Ambulances","Employee vehicles","Rental cars","Grounds crew trucks","Tankers","On-road diesel"):
        yield f"only: {w}",{"Sheet1":t(w,v)},no
        yield f"tab: {w}",{w:[h2,v]},no
        yield f"beside: {w}",{"Generators":t("Generators",s),"X":t(w,v)},{"diesel":128.6}
    for w in ("Fuel burned at facilities","Heating and backup power","FY25 GHG workbook","Diesel invoices","Purchased fuels","Monthly close","Energy ledger","Site fuel (final)","Boiler house","Emergency generators"):
        yield f"ord: {w}",{"T":t(w,s,[B,"Propane",77,"gallons"],[H,"Natural gas",5120,"therms"])},{"diesel":128.6,"propane":77,"gas":5120}
    yield "scope col",{"A":t("Fuel register",[B,"1 - Stationary","Diesel",128.6,"gallons"],[B,"1 - Mobile","Diesel",733.9,"gallons"],head=["Site","Scope","Fuel type","Usage","UOM"])},{"diesel":128.6}
    yield "scope col + sum",{"A":t("Fuel register",[B,"Scope 1 - Mobile","Diesel",733.9,"gallons"],[B,"Scope 1","Diesel",both,"gallons"],head=["Site","Scope","Fuel type","Usage","UOM"])},no
    yield "incl vehicles title",{"A":t("Diesel use including vehicles",[B,"Diesel fuel",both,"gallons"])},no
    yield "incl vehicles head",{"A":t("Fuel use",[B,"Diesel fuel",both,"gallons"],head=["Site","Fuel type","Usage (incl. vehicles)","UOM"])},no
    yield "excl vehicles title",{"A":t("Diesel use excluding vehicles",s)},{"diesel":128.6}
    yield "remark incl",{"A":t("Fuel use",[B,"Diesel fuel",both,"gallons","includes delivery trucks"],head=[*h2,"Remarks"])},no
    yield "remark excl",{"A":t("Fuel use",[*s,"trucks not included"],head=[*h2,"Remarks"])},{"diesel":128.6}
    yield "footnote incl",{"A":[*t("Fuel use",[B,"Diesel fuel",both,"gallons"]),[],["* Includes fuel used in company trucks"]]},no
    yield "footnote excl",{"A":[*t("Fuel use",s),[],["* Company trucks are reported separately"]]},{"diesel":128.6}
    yield "two cols",{"A":t("Fuel use",[B,"Diesel fuel",128.6,733.9],head=["Site","Fuel type","Stationary gallons","Mobile gallons"])},{"diesel":128.6}
    yield "two cols total",{"A":t("Fuel use",[B,"Diesel fuel",733.9,both],head=["Site","Fuel type","Fleet gallons","Total gallons"])},no
    yield "end use col blank",{"A":t("Fuel use",[B,"Diesel","Trucks",733.9,"gallons"],[None,None,None,128.6,"gallons"],head=["Site","Fuel type","End use","Usage","UOM"])},no
    yield "subtotals",{"A":t("Fuel use",[B,"Diesel","Generator A",100.6,"gallons"],[B,"Diesel","Generator B",28,"gallons"],[B,"Diesel","Subtotal generators",128.6,"gallons"],[B,"Diesel","Trucks",733.9,"gallons"],[B,"Diesel","Total",both,"gallons"],head=["Site","Fuel type","End use","Usage","UOM"])},{"diesel":128.6}
    yield "mileage table no title",{"Q":[["Site","Fuel type","Usage","UOM","Mileage"],[*v,8000]]},no
    yield "summary equals fleet+gen",{"Gen":t("Emergency generators",s),"Cars":t("Company cars",v),"Rollup":t("Rollup",[B,"Diesel fuel",both,"gallons"])},{"diesel": 128.6}
    yield "rollup+cars",{"Cars":t("Company cars",v),"Rollup":t("Rollup",[B,"Diesel fuel",both,"gallons"])},no
    yield "rollup+cars, unknown title",{"Cars":t("Company cars",v),"Q4":t("Quarter close",[B,"Diesel fuel",both,"gallons"])},no


OF_VEHICLES = {FLEET, BOTH, 922.0, 600.0, 11.3, 733.9, 862.5}


def with_masses(sheets: Sheets) -> Sheets:
    """The same workbook with a CO2 column in every table that has a quantity's: 10 kg for each unit."""

    out: Sheets = {}
    for name, rows in sheets.items():
        at: int | None = None
        width = max(len(r) for r in rows)
        out[name] = []
        for row in rows:
            if "Quantity" in row and row.count("Quantity") == 1 and "Facility" in row:
                at = row.index("Quantity")
                out[name].append([*row, *[None] * (width - len(row)), "CO2 (kg)"])
            elif at is not None and len(row) > at and isinstance(row[at], int | float):
                out[name].append([*row, *[None] * (width - len(row)), round(row[at] * 10, 6)])
            else:
                out[name].append(row)
    return out


def score(sheets: Sheets, right: Right) -> dict[str, tuple[str, float | None]]:
    """Per line, and the total read: ``right``; ``silent``, rightly, where the workbook does not say it; ``empty`` where it
    does; or ``wrong``. A record or a mass of vehicles is as wrong as a total."""

    out: dict[str, tuple[str, float | None]] = {}
    plain = rules.locate(grid_of(sheets), LINES, 2025, client="Tidewater Foods LLC")
    heavy = rules.locate(grid_of(with_masses(sheets)), LINES, 2025, client="Tidewater Foods LLC")
    for key, want in right.items():
        verdicts = set()
        for located in (plain, heavy):
            found = located.line(key).found
            total, mass = (found.get(i) for i in ("activity.total", "mass.CO2"))
            got = None if total is None else float(total.value)
            verdicts.add(("silent" if want is None else "empty") if got is None else "right" if got == want else "wrong")
            records = {f.value for i, f in found.items() if i.startswith("activity.record.")}
            if records & OF_VEHICLES or (mass is not None and (want is None or abs(float(mass.value) - want * 10) > 1e-6)):
                verdicts.add("wrong")
        out[key] = (next(v for v in ("wrong", "empty", "silent", "right") if v in verdicts), got)
    return out


def test_no_workbook_gives_a_wrong_total() -> None:
    counts: Counter[str] = Counter()
    wrong = []
    for name, sheets, right in (*workbooks(), *more_workbooks()):
        for key, (verdict, got) in score(sheets, right).items():
            counts[verdict] += 1
            if verdict == "wrong":
                wrong.append((name, key, got, right[key]))
    assert wrong == []
    assert counts["empty"] <= counts["right"] / 4, counts  # it still reads: a reader that says nothing is never wrong either


@pytest.mark.parametrize("tab, title", ORDINARY)
def test_an_ordinary_tab_and_title_are_read(tab: str, title: str | None) -> None:
    assert {k: v for k, (_, v) in score({tab: table(title, D, P, G)}, ALL).items()} == ALL


@pytest.mark.parametrize("title", FLEET_TITLES)
def test_the_ai_is_refused_what_the_rules_refuse(title: str) -> None:
    located = rules.locate(grid_of({"Stationary": table("Stationary combustion", D), "Data": table(title, V)}), LINES, 2025)
    assert located.refuses("diesel", "activity.total", "Data", 4)
    alone = rules.locate(grid_of({"Data": table(title, V)}), LINES, 2025)
    assert alone.refuses("diesel", "activity.total", "Data", 4) and alone.refuses("diesel", "activity.record.1", "Data", 4)


def test_the_ai_cannot_give_a_total_the_rules_withheld() -> None:
    located = rules.locate(grid_of({"Fuel": used(("Vehicles", FLEET), ("Total", BOTH))}), LINES, 2025)
    assert located.refuses("diesel", "activity.total", "Fuel", 5)
    mixed = rules.locate(grid_of({"Fuel": used(("Generator", STILL), ("Vehicles", FLEET), ("Total", BOTH))}), LINES, 2025)
    assert mixed.refuses("diesel", "activity.total", "Fuel", 6) and not mixed.refuses("diesel", "activity.total", "Fuel", 4)
