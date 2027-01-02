"""One rule for figures stated in thousands, millions or hundreds (``scale_marks``), in every reader. The answer for each
made-up document is worked out here, apart from the readers: it is right, or it waits for a person; never silently wrong."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services.company_column import column, locate, rules
from backend.app.services.electricity_extractor import ElectricityExtractor
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor
from backend.app.services.parser_service import ParserService
from backend.app.services.refrigerant_extractor import RefrigerantServiceExtractor
from backend.app.services.review_bulk_service import plan_accept_all
from backend.app.services.scale_marks import marks_in, without
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.app.services.thermal_extractor import CANONICAL_TYPE_ID as THERMAL
from backend.app.services.thermal_extractor import ThermalExtractor
from backend.tests.services.company_column.test_company_column_rules import grid_of

PERIOD = ["Meter", "Start date", "End date"]
# reader -> (its class, type, title, leading headings, heading of the figure, unit, what one of it is when stored)
READERS: dict[str, tuple[Any, str, str, list[str], str, str, float]] = {
    "stationary": (StationaryCombustionExtractor, "CT-S1-FUELQTY", "Quarry Lane boiler natural gas usage 2025", PERIOD,
                   "Usage", "therms", 0.1),
    "mobile": (MobileCombustionExtractor, "CT-S1-MOBFUEL", "Quarry Lane fleet diesel log 2025",
               ["Vehicle", "Date", "Fuel type"], "Quantity", "gallons", 1),
    "electricity": (ElectricityExtractor, "CT-S2-ELEC", "Quarry Lane electricity usage 2025", PERIOD, "Usage", "kWh", 0.001),
    "thermal": (ThermalExtractor, THERMAL, "Quarry Lane district steam usage 2025", PERIOD, "Steam used", "lb", 1),
    "refrigerant": (RefrigerantServiceExtractor, "CT-S1-REFRSVC", "Quarry Lane refrigerant service log 2025",
                    ["Service date", "Equipment", "Refrigerant"], "Refrigerant added", "lbs", 1),
}
LEAD = {"mobile": ["TRK-1", "01/05/2025", "Diesel"], "refrigerant": ["01/05/2025", "RTU-1", "R-410A"]}
CLEAR = {"thousand {}": 1_000, "thousands of {}": 1_000, "Thou {}": 1_000, "'000 {}": 1_000, "\u2019000 {}": 1_000,
         "000s {}": 1_000, "1,000 {}": 1_000, "1000s of {}": 1_000, "10^3 {}": 1_000, "k {}": 1_000, "{} (000)": 1_000,
         "{} x 1,000": 1_000, "{} in thousands": 1_000, "{} (thou.)": 1_000, "mn {}": 10**6, "million {}": 10**6}
UNCLEAR = ["M {}", "MM {}", "hundred {}", "hundred thousand {}", "{} (M)"]


def _items(tmp_path: Path, reader: str, rows: list[list[Any]], suffix: str = "xlsx") -> list[dict[str, Any]]:
    path = tmp_path / f"doc.{suffix}"
    if suffix == "csv":
        with path.open("w", newline="") as out:
            csv.writer(out).writerows(rows)
    else:
        book = openpyxl.Workbook()
        for row in rows:
            book.active.append(row)
        book.save(path)
    parsed = ParserService().parse_document(path, document_id="D", processing_run_id="R")
    extractor, type_id = READERS[reader][:2]
    outcome = extractor().extract(parsed, ExtractionTargetService().get_targets_for_canonical_type(type_id), "E")
    return list(outcome.candidates)


def _figures(items: list[dict[str, Any]], klb: float = 1) -> list[tuple[float, bool]]:
    return [(float(i["normalized_value"]) * (klb if i["unit"] == "klb" else 1), "unit_ambiguous" in i["validation_flags"]) for i in items
            if i["field_name"] in ("activity_quantity", "refrigerant_added") and i["normalized_value"] is not None]


def _table(reader: str, heading: list[str], values: list[Any], *notes: str) -> list[list[Any]]:
    _, _, title, lead, *_ = READERS[reader]
    return [[title], *[[n] for n in notes], [*lead, *heading], [*LEAD.get(reader, ["M-7", "01/01/2025", "01/31/2025"]), *values]]


@pytest.mark.parametrize("suffix", ["xlsx", "csv"])
@pytest.mark.parametrize("reader", READERS)
def test_one_clear_mark_in_the_heading_is_applied_once(tmp_path: Path, reader: str, suffix: str) -> None:
    word, unit, stored = READERS[reader][4:]
    for form, factor in CLEAR.items():
        got = _figures(_items(tmp_path, reader, _table(reader, [f"{word} ({form.format(unit)})"], ["1,250"]), suffix), klb=1_000)
        assert got == [(pytest.approx(1250 * factor * stored), False)], form


@pytest.mark.parametrize("reader", READERS)
def test_an_unclear_mark_keeps_the_printed_figure_and_waits(tmp_path: Path, reader: str) -> None:
    word, unit, stored = READERS[reader][4:]
    for form in UNCLEAR:
        if (reader, form) == ("thermal", "M {}"):
            continue  # "M lb" is the steam trade's thousand pounds
        got = _figures(_items(tmp_path, reader, _table(reader, [f"{word} ({form.format(unit)})"], ["1,250"])))
        assert got == [(pytest.approx(1250 * stored), True)], form


@pytest.mark.parametrize("reader", READERS)
@pytest.mark.parametrize("note", ["All figures in thousands", "Figures are in 1,000s", "Amounts in 000", "Production use, in thousands",
                                  "Figures in M", "All quantities in thousands of {}", "Multiply {} by 1,000", "Customer {} in thousands"])
def test_a_note_is_never_silent_and_scales_only_electricity(tmp_path: Path, reader: str, note: str) -> None:
    word, unit, stored = READERS[reader][4:]
    got = _figures(_items(tmp_path, reader, _table(reader, [f"{word} ({unit})"], ["1,250"], note.format(unit))))
    by_note = reader == "electricity" and ("{}" in note or note == "Production use, in thousands")
    assert got == [(pytest.approx(1250 * stored * (1000 if by_note else 1)), True)]


@pytest.mark.parametrize("reader", READERS)
@pytest.mark.parametrize("note", ["Costs in thousands of dollars", "Number of customers (000s)", "Serving thousands of homes",
                                  "Thousand Oaks, CA", "Account 4411000", "Price per 1,000 {}", "Tank size 1,000 gal", "Building K",
                                  "5 x 1,000 lb bags", "Date format MM/DD/YYYY", "Meter M-1000", "CCF = hundred cubic feet",
                                  "Our customers saved 5 million kWh last year", "Gas is measured in hundreds of cubic feet",
                                  "MCF = 1,000 cubic feet", "Meter multiplier x 1000", "Gas rate (M)", "First 1,000 kWh @ 0.11",
                                  "Tank capacity 10 thousand gallons", "Boiler 2.5 million Btu/hr"])
def test_words_about_something_else_change_nothing(tmp_path: Path, reader: str, note: str) -> None:
    word, unit, stored = READERS[reader][4:]
    got = _figures(_items(tmp_path, reader, _table(reader, [f"{word} ({unit})"], ["1,250"], note.format(unit))))
    assert got == [(pytest.approx(1250 * stored), False)]


@pytest.mark.parametrize("reader", READERS)
def test_a_note_that_says_the_heading_again_changes_nothing_and_another_one_waits(tmp_path: Path, reader: str) -> None:
    word, unit, stored = READERS[reader][4:]
    for note, times, waits in (("thousands", 1000, False), ("millions", 1, True)):
        rows = _table(reader, [f"{word} ('000 {unit})"], ["1,250"], f"All figures in {note} of {unit}")
        assert _figures(_items(tmp_path, reader, rows)) == [(pytest.approx(1250 * stored * times), waits)], note


@pytest.mark.parametrize(("reader", "unit"), [("stationary", "Mcf"), ("stationary", "MMBtu"), ("stationary", "CCF"), ("stationary", "Dth"),
                                              ("thermal", "MMBtu"), ("thermal", "klb")])
@pytest.mark.parametrize("heading", ["{} (000s)", "{} ('000 [u])", "{} (1,000)"])
def test_a_mark_over_a_unit_that_is_itself_a_thousand_waits(tmp_path: Path, reader: str, unit: str, heading: str) -> None:
    head = heading.format(READERS[reader][4]).replace("[u]", unit)
    got = _figures(_items(tmp_path, reader, _table(reader, [head, "Unit"], ["1,250", unit])))
    clear = unit not in ("Mcf", "klb")  # those are a thousand themselves: it may only say so again
    assert got == [(1_250_000, False) if clear else (1250, True)]


@pytest.mark.parametrize("line", ["Steam used: 410 1,000 lbs", "Steam used: 410 thousand klb"])
def test_a_line_that_is_not_clear_waits(tmp_path: Path, line: str) -> None:
    rows = [["Quarry Lane district steam usage 2025"], ["Service period 01/01/2025 to 01/31/2025"], [line]]
    assert _figures(_items(tmp_path, "thermal", rows)) == [(410, True)]


def test_a_thousand_pounds_as_the_unit_cell_is_the_steam_trades_unit(tmp_path: Path) -> None:
    for line in (["Steam used", "410", "1,000 lbs"], ["Steam used", "410", "1000 lb"]):
        rows = [["Quarry Lane district steam usage 2025"], ["Service period 01/01/2025 to 01/31/2025"], line]
        assert _figures(_items(tmp_path, "thermal", rows), klb=1_000) == [(410_000, False)]


def test_a_figure_scaled_in_its_own_cell_leaves_no_other_row_silent(tmp_path: Path) -> None:
    rows = _table("stationary", ["Usage (therms)"], ["1,250 (000s)"])
    rows.append(["M-7", "02/01/2025", "02/28/2025", "1,300"])
    assert _figures(_items(tmp_path, "stationary", rows)) == [(125_000, False), (130, True)]


def test_a_thousands_row_beside_another_fuel_is_read(tmp_path: Path) -> None:
    rows = [["Quarry Lane fuel usage 2025"], ["Fuel", "Period", "Quantity", "Unit"], ["Natural gas", "Jan 2025", "1,250", "'000 therms"],
            ["Propane", "Jan 2025", "300", "gal"]]
    assert _figures(_items(tmp_path, "stationary", rows)) == [(125_000, False), (300, False)]


def test_a_large_figure_keeps_every_digit_and_the_source_keeps_its_words(tmp_path: Path) -> None:
    items = _items(tmp_path, "mobile", _table("mobile", ["Quantity ('000 gallons)"], ["12,345,678.9"]))
    quantity = next(i for i in items if i["field_name"] == "activity_quantity")
    assert (quantity["raw_value"], quantity["normalized_value"]) == ("12345678900", 12_345_678_900)
    assert "'000 gallons" in quantity["source_reference"]["text_snippet"]


def test_a_cost_in_thousands_beside_the_usage_does_not_hide_the_table(tmp_path: Path) -> None:
    for reader in READERS:
        word, unit, stored = READERS[reader][4:]
        got = _figures(_items(tmp_path, reader, _table(reader, [f"{word} ({unit})", "Cost ($000)"], ["1,250", "41"])))
        assert got == [(pytest.approx(1250 * stored), False)], reader


@pytest.mark.parametrize("include_flagged", [False, True])
@pytest.mark.parametrize("reader", READERS)
def test_a_held_figure_is_never_accepted_in_bulk(tmp_path: Path, reader: str, include_flagged: bool) -> None:
    word, unit, _ = READERS[reader][4:]
    for form, taken in (("MM {}", False), ("{}", True)):
        items = _items(tmp_path, reader, _table(reader, [f"{word} ({form.format(unit)})"], ["1,250"]))
        plan = plan_accept_all([{"items": items}], [], include_flagged=include_flagged, document_id="D", evidence_id="E")
        names = {c["field_name"] for c in plan.accept}
        assert bool(names & {"activity_quantity", "refrigerant_added"}) is taken, form


# --- the words -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "Ticket 1,000", "Delivered 1,000 gal", "2,000 lb tons", "125 000 therms", "Meter 000 123", "800-555-0000", "K-1 kerosene", "Plant M",
    "M & K Foods", "MMBtu", "MMcf", "1 therm = 100,000 Btu", "$/1,000 gal", "over one thousand gallons", "Therms (100,000 Btu)", "10,000 gal tank", "Multiplier 1000", "MM/DD/YYYY",
    "Minneapolis, MN 55401", "Cost ($000)", "Thousand Oaks", "over a million homes", "Building K gallons", "1,000 gal tank"])
def test_what_only_looks_like_a_mark_is_none(text: str) -> None:
    assert marks_in(text) == []


@pytest.mark.parametrize(("text", "plain"), [
    ("Usage ('000 therms)", "Usage (therms)"), ("Therms (thou.)", "Therms"), ("kWh x 10^3", "kWh"), ("1,250k therms", "1,250 therms"),
    ("410 '000 lbs", "410 lbs"), ("kgal", "gal"), ("Usage (000s)", "Usage"), ("thousands of kWh", "kWh")])
def test_the_text_without_its_mark(text: str, plain: str) -> None:
    assert without(text, marks_in(text)) == plain


# --- the company's workbook: nothing can hold a figure there, so it gets no unit and is left empty -----------------------
LINE = rules.LineRef("K", "bay", ("Bay Terminal",), "Distillate Fuel Oil No. 2", "gal")


def _company(book: dict[str, list[list[object]]]) -> dict[str, tuple[Any, str | None]]:
    found = locate.locate(grid_of(book), [LINE], year=2025).line("K").found
    return {k: (v.value, v.unit) for k, v in found.items() if k != "identity"}


def _sheet(heading: str = "Quantity (gal)", unit: str | None = None, *notes: str) -> dict[str, list[list[object]]]:
    return {"Stationary": [["Stationary combustion 2025"], *[[n] for n in notes], [],
                           ["Facility", "Fuel", heading, *(["Unit"] if unit else [])], ["Bay Terminal", "Diesel", 1250, *([unit] if unit else [])]]}


@pytest.mark.parametrize("book", [
    _sheet("Quantity ('000 gal)"), _sheet("Quantity (MM gal)"), _sheet("Quantity", "'000 gal"), _sheet("Quantity", "thousand gal"),
    _sheet("Quantity (000s)", "gal"), _sheet("Quantity (gal)", None, "All figures in thousands"),
    {"About": [["Figures are in 1,000s"]], **_sheet()}, {"Stationary (000s)": _sheet()["Stationary"]}])
def test_a_company_figure_in_thousands_is_left_empty(book: dict[str, list[list[object]]]) -> None:
    assert _company(book) == {}


@pytest.mark.parametrize("note", ["Costs in thousands of dollars", "Serving thousands of homes", "Tank size 1,000 gal", "Building K"])
def test_a_company_figure_with_no_mark_is_still_found(note: str) -> None:
    assert list(_company(_sheet("Quantity (gal)", None, note)).values()) == [(1250.0, "gal")]


def test_company_emissions_in_thousands_of_tonnes_are_left_empty() -> None:
    def book(unit: str) -> dict[str, list[list[object]]]:
        return {"Calc": [["Facility", "Fuel", "Gallons", f"CO2e ({unit})"], ["Bay Terminal", "Diesel total", 505, 5]]}

    assert any(v == (5.0, "t CO2e") for v in _company(book("t CO2e")).values())
    got = _company(book("'000 t CO2e"))
    assert got.get("activity.total") == (505.0, "gal") and not any(v[0] == 5.0 for v in got.values())


# --- a round quantity is a quantity ----------------------------------------------------------------------------------
@pytest.mark.parametrize("reader", ["stationary", "electricity", "thermal"])
@pytest.mark.parametrize("figure", ["1,000", "1000"])
def test_a_reading_of_one_thousand_is_read_wherever_it_stands(tmp_path: Path, reader: str, figure: str) -> None:
    title, (word, unit, stored) = READERS[reader][2], READERS[reader][4:]
    for heading, cells in (([f"{word} ({unit})"], [figure]), ([word], [f"{figure} {unit}"]), ([word, "Unit"], [figure, unit])):
        rows = [[title], ["Site", "Month", *heading], ["North", "Jan 2025", "3,000" if cells[0] == figure else f"3,000 {unit}", *cells[1:]],
                ["North", "Feb 2025", *cells], ["North", "Mar 2025", "2,000" if cells[0] == figure else f"2,000 {unit}", *cells[1:]]]
        got = _items(tmp_path, reader, rows)
        assert _figures(got) == [(pytest.approx(n * stored), False) for n in (3000, 1000, 2000)], heading
        assert "klb" not in {i["unit"] for i in got}


def test_a_second_table_in_thousands_is_not_taken_for_the_first_again(tmp_path: Path) -> None:
    head, line = [*PERIOD, "Usage (therms)"], ["M-7", "01/01/2025", "01/31/2025", "777"]
    rows = [[READERS["stationary"][2]], head, line, [""], [*PERIOD, "Usage ('000 therms)"], ["M-8", "02/01/2025", "02/28/2025", "1,250"]]
    items = _items(tmp_path, "stationary", rows)
    assert _figures(items) == [(pytest.approx(77.7), False)]
    assert all("period_rows_not_read" in i["validation_flags"] for i in items if i["field_name"] == "activity_quantity")


def test_a_row_in_hundred_thousands_is_held_not_lost(tmp_path: Path) -> None:
    rows = [[READERS["thermal"][2]], [*PERIOD, "Steam used", "Unit"], ["S-7", "01/01/2025", "01/31/2025", "1,250", "hundred thousand lb"],
            ["S-7", "02/01/2025", "02/28/2025", "2,310", "lb"]]
    assert _figures(_items(tmp_path, "thermal", rows)) == [(1250, True), (2310, False)]


@pytest.mark.parametrize("unit", ["10,000 therms", "100,000 therms", "ten thousand therms", "hundred thousand therms"])
def test_ten_and_hundred_thousands_are_held(tmp_path: Path, unit: str) -> None:
    lines = [["M-7", "01/01/2025", "01/31/2025", "1,250"], ["M-7", "02/01/2025", "02/28/2025", "10,000"]]
    for head, last in ((f"Usage ({unit})", []), ("Usage", [unit])):
        rows = [[READERS["stationary"][2]], [*PERIOD, head, *(["Unit"] if last else [])], *[[*line, *last] for line in lines]]
        assert _figures(_items(tmp_path, "stationary", rows)) == [(125, True), (1000, True)], head


@pytest.mark.parametrize("note", ["All figures in 10,000 therms", "Figures in 100,000 therms", "Figures are in 10,000"])
def test_a_note_in_ten_or_hundred_thousands_is_never_silent(tmp_path: Path, note: str) -> None:
    assert _figures(_items(tmp_path, "stationary", _table("stationary", ["Usage (therms)"], ["1,250"], note))) == [(125, True)]


@pytest.mark.parametrize("line", ["Gas used Jan 31 10,000 therms", "Total usage 10,000 therms", "Total usage: 100,000 therms"])
def test_ten_thousand_used_is_a_quantity(line: str) -> None:
    assert marks_in(line) == []


# --- what the review of the first version found, as rules ------------------------------------------------------------------
def _bill(reader: str, *lines: str) -> list[list[Any]]:
    return [[READERS[reader][2]], ["Service period 01/01/2025 to 01/31/2025"], *[[line] for line in lines]]


@pytest.mark.parametrize("suffix", ["xlsx", "csv"])
@pytest.mark.parametrize("reader", ["stationary", "electricity", "thermal"])
def test_a_scale_in_brackets_before_the_figure_on_one_line_is_applied(tmp_path: Path, reader: str, suffix: str) -> None:
    word, unit, stored = READERS[reader][4:]
    for form in ("{w} (1,000 {u}): 640", "{w} (1000 {u}): 640", "{w} ('000 {u}): 640", "{w} (thousand {u}): 640"):
        got = _figures(_items(tmp_path, reader, _bill(reader, form.format(w=word, u=unit)), suffix), klb=1_000)
        assert got == [(pytest.approx(640_000 * stored), False)], form
    for form in ("{w} (1,000 {u}) 640", "{w}, 1,000 {u}: 640"):  # not read, as without the scale; never 1,000 of them
        assert _figures(_items(tmp_path, reader, _bill(reader, form.format(w=word, u=unit)), suffix)) == [], form


def test_a_trade_unit_on_a_bill_line_is_itself(tmp_path: Path) -> None:
    for unit in ("M lb", "M lbs", "Mlb", "klb"):
        items = _items(tmp_path, "thermal", _bill("thermal", f"Steam delivered: 935 {unit}"))
        assert [(i["normalized_value"], i["unit"], i["validation_flags"]) for i in items if i["field_name"] == "activity_quantity"] == [
            (935, "klb", [])], unit


@pytest.mark.parametrize("account", ["61207K", "61207MM", "0061207M", "9000K"])
def test_a_number_or_a_name_keeps_every_letter_and_holds_nothing(tmp_path: Path, account: str) -> None:
    for place in ("Foundry 4K", "Unit 3000s", "Boiler 10^6 Btu", "Paint Shop (MM)", "Hall (K)"):
        table = [[READERS["stationary"][2]], ["Account", "Meter number", "Site", "Start date", "End date", "Usage (therms)"],
                 [account, f"8{account}", place, "01/01/2025", "01/31/2025", "9,000"]]
        bill = _bill("stationary", f"Account number: {account}", f"Meter number: 8{account}", f"Service address: 12 Mill Rd {place}",
                     "Total usage: 9,000 therms")
        for rows, names, said_place in ((table, ("account_number", "meter_number", "facility_name"), place),
                                        (bill, ("account_number", "meter_number", "service_address"), f"12 Mill Rd {place}")):
            items = _items(tmp_path, "stationary", rows)
            assert _figures(items) == [(900, False)], (place, rows)
            said = {i["field_name"]: i["normalized_value"] for i in items}
            assert [said.get(n) for n in names] == [account, f"8{account}", said_place]


@pytest.mark.parametrize("note", ["Values in thousands, excluding visitors", "Figures in thousands other than payroll", "Sent to all tenants. Numbers are in thousands",
                                  "Income in dollars; volumes in thousands", "Except for fees, amounts are in thousands", "Values, except payroll, are in thousands",
                                  "All numbers, including staff, are in thousands", "Visitors will see that values are in thousands"])
@pytest.mark.parametrize("reader", READERS)
def test_another_subject_on_the_line_does_not_cancel_the_scale(tmp_path: Path, reader: str, note: str) -> None:
    word, unit, _ = READERS[reader][4:]
    (_, held), = _figures(_items(tmp_path, reader, _table(reader, [f"{word} ({unit})"], ["1,250"], note)))
    assert held
    assert _company(_sheet("Quantity (gal)", None, note)) == {}


@pytest.mark.parametrize("note", ["Payroll in thousands", "Visitors (000s)", "Turnover, in thousands of pounds", "Fees and taxes in millions",
                                  "Number of tenants shown in thousands"])
def test_a_scale_of_something_else_holds_and_empties_nothing(tmp_path: Path, note: str) -> None:
    for reader in READERS:
        word, unit, stored = READERS[reader][4:]
        assert _figures(_items(tmp_path, reader, _table(reader, [f"{word} ({unit})"], ["1,250"], note))) == [(pytest.approx(1250 * stored), False)]
    right_above = {"Stationary": [["Stationary combustion 2025"], [note], ["Facility", "Fuel", "Quantity (gal)"], ["Bay Terminal", "Diesel", 1250]]}
    assert list(_company(right_above).values()) == [(1250.0, "gal")]


@pytest.mark.parametrize("note", ["Factors are per thousand gallons", "Default factor: kg per thousand gallons", "Emission factors in kg per thousand gallons"])
def test_a_note_about_a_factor_leaves_the_amounts(note: str) -> None:
    book = {"Stationary": [["Stationary combustion 2025"], [note], ["Facility", "Fuel", "Quantity (gal)", "CO2 factor (kg/gal)", "CO2e (t CO2e)"],
                           ["Bay Terminal", "Diesel", 1250, 10.21, 12.8]]}
    got = _company(book)
    assert got["activity.total"] == (1250.0, "gal") and got["sum_co2e"] == (12.8, "t CO2e") and "ef.CO2" not in got


def test_a_title_that_ends_with_a_multiplier_waits(tmp_path: Path) -> None:
    rows = _table("stationary", ["Usage (therms)"], ["1,250"])
    rows[0][0] = "Quarry Lane natural gas report 2025 x 1,000"
    assert _figures(_items(tmp_path, "stationary", rows)) == [(125, True)]


def test_a_line_under_a_row_of_notes_is_not_scaled_by_them(tmp_path: Path) -> None:
    rows = [[READERS["thermal"][2]], ["Guests in thousands", "see page 2"], ["Service period 01/01/2025 to 01/31/2025"], ["Steam used (lb): 2,310"]]
    assert _figures(_items(tmp_path, "thermal", rows)) == [(2310, False)]


def test_a_spaced_mass_is_one_number(tmp_path: Path) -> None:
    assert _figures(_items(tmp_path, "refrigerant", _table("refrigerant", ["Refrigerant added"], ["1 250 lb"]))) == [(1250, False)]


def test_a_figure_the_ai_had_found_is_dropped_when_it_may_be_in_thousands() -> None:
    def item(cell: str, unit: str | None) -> dict[str, Any]:
        return {"origin": "ai", "value": 1250.0, "unit": unit, "source": {"sheet": "Stationary", "cell": cell}}

    before = {"found": {"activity.total": item("C5", "gal"), "share": item("C5", None)}}
    for heading, kept in (("Quantity ('000 gal)", {"share"}), ("Quantity (gal)", {"activity.total", "share"})):
        located = locate.locate(grid_of(_sheet(heading, None, "")), [LINE], year=2025)
        fresh = {"found": {}, "not_found": ["activity.total", "share"], "ambiguous": {}}
        assert set(column.with_ai_answers(fresh, before, scaled=located.scaled_at)["found"]) == kept, heading
    assert column.READER == 8 and column.HEAT_READER == 7


@pytest.mark.parametrize("note", ["Quantities are stated in thousand kWh", "Usage is in thousands"])
def test_a_note_in_two_cells_is_a_note(tmp_path: Path, note: str) -> None:
    rows = _table("electricity", ["Usage (kWh)"], ["1,250"])
    assert _figures(_items(tmp_path, "electricity", [rows[0], ["Note", note], *rows[1:]])) == [(1_250, True)]


def test_a_fleet_log_with_its_unit_under_unit_is_scaled_and_keeps_its_vehicles(tmp_path: Path) -> None:
    rows = [["Quarry Lane fleet diesel fuel log 2025"], ["Vehicle", "Date", "Fuel type", "Quantity (000)", "Unit"],
            ["TRK-1", "01/05/2025", "Diesel", "1,250", "gallons"], ["TRK-2", "01/06/2025", "Diesel", "310", "gallons"]]
    items = _items(tmp_path, "mobile", rows)
    assert _figures(items) == [(1_250_000, False), (310_000, False)]
    assert [i["normalized_value"] for i in items if i["field_name"] == "vehicle_or_equipment_id"] == ["TRK-1", "TRK-2"]
