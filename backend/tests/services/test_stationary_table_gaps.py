"""Stationary and table reader: six general gaps of the 9-10 Dec reviews, each with adversarial variants.

1. heating oil names its grade (No. 2 / distillate / No. 4 / 5 / 6 with the system's own fuel codes); plain "fuel oil" stays
   generic for a reviewer;
2. purchased steam is never natural gas, however it is billed (therms);
3. a bulk-fuel sheet's use (forklift / fleet / boiler / generator) comes from its headers; a mix of uses is held;
4. a budget, target, plan, forecast or variance column is never a reading;
5. a quarter's subtotal line inside a table of months is never a record;
6. a facility name or account number that points at one facility and an address at another is a conflict, never placed.

All data is invented.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from backend.app.adapters.parsers.excel_parser import parser_output_from_sheets
from backend.app.reference.emission_factor_loader import EmissionFactorReference, default_emission_factor_reference
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.reviewed_evidence import (
    STATIONARY_AUTO,
    group_reviewed_records,
    place_on_facility,
    resolve_fuel_name,
)
from backend.app.services.stationary_combustion_extractor import (
    FUEL_OIL_GRADES,
    QUARTER_TOTAL_RE,
    StationaryCombustionExtractor,
    detect_fuel,
    use_of_header,
)
from backend.tests.services.test_stationary_combustion_extractor import _text_output

TARGETS = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")


def _book(rows: list[list[Any]], title: str | None = "Tamarack Brewery - fuel log 2025") -> dict[str, Any]:
    grid = ([[title]] if title else []) + rows
    built = [("S", [[(f"{'ABCDEFGHIJ'[j]}{i + 1}" if v is not None else None, v) for j, v in enumerate(r)] for i, r in enumerate(grid)])]
    return parser_output_from_sheets(built, parser_name="openpyxl", document_id="DOC-1", processing_run_id="R")


def read_rows(rows: list[list[Any]], title: str | None = "Tamarack Brewery - fuel log 2025") -> list[dict[str, Any]]:
    """Every record of a sheet as {quantity, unit, fuel, start}; [] when the sheet is held."""

    outcome = StationaryCombustionExtractor().extract(_book(rows, title), TARGETS, "EV-1")
    by: dict[Any, dict[str, Any]] = {}
    for c in outcome.candidates:
        by.setdefault(c["record_index"], {})[c["field_name"]] = c
    out = []
    for fields in by.values():
        quantity = fields.get("activity_quantity")
        if quantity is None or quantity["normalized_value"] is None:
            continue
        out.append({"quantity": float(quantity["normalized_value"]), "unit": quantity.get("unit"),
                    "fuel": (fields.get("fuel_type") or {}).get("normalized_value"),
                    "start": (fields.get("service_period_start") or {}).get("normalized_value"),
                    "flags": quantity.get("validation_flags") or []})
    return sorted(out, key=lambda r: (str(r["start"]), r["quantity"]))


def read_text(text: str) -> list[dict[str, Any]]:
    outcome = StationaryCombustionExtractor().extract(_text_output(text), TARGETS, "EV-1")
    fuel = next((c["normalized_value"] for c in outcome.candidates if c["field_name"] == "fuel_type"), None)
    quantities = [c for c in outcome.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"] is not None]
    return [{"quantity": float(q["normalized_value"]), "fuel": fuel} for q in quantities]


def m(month: int) -> dt.datetime:
    return dt.datetime(2025, month, 1)


# ============================================================================================================
# 1. Heating oil
# ============================================================================================================
@pytest.mark.parametrize(("text", "code"), [
    ("Heating Oil", "distillate_fuel_oil_no_2"),
    ("HOME HEATING OIL", "distillate_fuel_oil_no_2"),
    ("No. 2 Fuel Oil", "distillate_fuel_oil_no_2"),
    ("#2 fuel oil", "distillate_fuel_oil_no_2"),
    ("No.2 heating oil", "distillate_fuel_oil_no_2"),
    ("Fuel oil no 2", "distillate_fuel_oil_no_2"),
    ("Distillate", "distillate_fuel_oil_no_2"),
    ("Distillate fuel oil", "distillate_fuel_oil_no_2"),
    ("Distillate fuel oil No. 1", "distillate_fuel_oil_no_1"),
    ("No. 4 fuel oil", "distillate_fuel_oil_no_4"),
    ("#4 fuel oil", "distillate_fuel_oil_no_4"),
    ("Residual fuel oil No. 5", "residual_fuel_oil_no_5"),
    ("No. 5 residual oil", "residual_fuel_oil_no_5"),
    ("No. 6 Residual Fuel Oil", "residual_fuel_oil_no_6"),
    ("#6 fuel oil", "residual_fuel_oil_no_6"),
    ("Bunker C fuel oil", "residual_fuel_oil_no_6"),
    ("Kerosene K-1", "kerosene"),
])
def test_a_named_fuel_oil_grade_is_the_precise_fuel(text: str, code: str) -> None:
    assert detect_fuel(text) is not None and detect_fuel(text)[0] == code  # type: ignore[index]


@pytest.mark.parametrize("text", [
    "Fuel Oil",  # no grade named: a reviewer chooses
    "Residual oil",  # residual is No. 5 or No. 6
    "Fuel oil delivery, tank No. 2",  # the number names a tank, not a grade
    "Tank No. 2 fuel oil",
    "Unit #4 fuel oil",
    "Invoice No. 6 fuel oil",
    "No. 3 fuel oil",  # the factor table has no No. 3
    "No. 2 fuel oil and No. 6 fuel oil",  # two grades: not guessed
])
def test_an_unnamed_or_doubtful_grade_stays_generic_fuel_oil_for_a_reviewer(text: str) -> None:
    hit = detect_fuel(text)
    assert hit is not None and hit[0] == "fuel_oil"


@pytest.mark.parametrize("text", ["Diesel #2", "ULSD", "Natural gas", "Propane", "Heating degree days", "Motor oil No. 2"])
def test_other_fuels_and_words_are_untouched(text: str) -> None:
    hit = detect_fuel(text)
    assert hit is None or hit[0] not in FUEL_OIL_GRADES


def test_the_grade_codes_are_the_systems_own_fuels_and_resolve_to_the_epa_factor() -> None:
    reference: EmissionFactorReference = default_emission_factor_reference()
    for code, name in FUEL_OIL_GRADES.items():
        assert STATIONARY_AUTO[code] == name
        resolved, flags = resolve_fuel_name(reference, "stationary", code, "gal", {})
        assert resolved == name and "fuel_auto_matched" in flags
        assert name in reference.stationary_fuel_types()
    resolved, _ = resolve_fuel_name(reference, "stationary", "fuel_oil", "gal", {})
    assert resolved is None  # plain fuel oil asks the reviewer


@pytest.mark.parametrize(("product", "code"), [
    ("Heating Oil", "distillate_fuel_oil_no_2"), ("No. 6 Fuel Oil", "residual_fuel_oil_no_6"), ("Fuel Oil", "fuel_oil"),
    ("Kerosene", "kerosene"),
])
def test_a_delivery_ticket_types_its_fuel_oil(product: str, code: str) -> None:
    got = read_text(f"Harbor Fuel Co.\nDelivery Invoice\nDelivery date: 03/14/2025\nProduct: {product}\nQuantity delivered: 1,250.0 gallons")
    assert [(r["quantity"], r["fuel"]) for r in got] == [(1250.0, code)]


def test_a_grade_in_a_table_column_is_typed_and_a_plain_column_is_not() -> None:
    got = read_rows([["Month", "Heating oil (gal)", "Fuel oil (gal)"], [m(1), 100, 10], [m(2), 110, 11], [m(3), 90, 12]])
    assert {r["fuel"] for r in got if r["quantity"] >= 90} == {"distillate_fuel_oil_no_2"}
    assert {r["fuel"] for r in got if r["quantity"] < 90} == {"fuel_oil"}


# ============================================================================================================
# 2. Steam
# ============================================================================================================
@pytest.mark.parametrize("header", ["Steam (therms)", "Purchased steam (therms)", "District heating (therms)", "STEAM USAGE therms",
                                    "Steam service - therm"])
def test_steam_billed_in_therms_is_not_natural_gas(header: str) -> None:
    assert detect_fuel(header, steam_aware=True) is None
    assert read_rows([["Month", header], [m(1), 900], [m(2), 800], [m(3), 700]], "Tamarack - utilities") == []


@pytest.mark.parametrize("title", ["Tamarack Brewery - purchased steam", "Tamarack - district steam statement 2025"])
def test_a_sheet_that_names_steam_and_only_a_heat_unit_is_held(title: str) -> None:
    assert read_rows([["Month", "Usage (therms)"], [m(1), 900], [m(2), 800], [m(3), 700]], title) == []


def test_a_steam_column_beside_a_gas_column_is_not_read_as_gas() -> None:
    got = read_rows([["Month", "Natural gas (therms)", "Steam (therms)"], [m(1), 900, 400], [m(2), 800, 300], [m(3), 700, 200]])
    assert [r["quantity"] for r in got] == [90.0, 80.0, 70.0]  # the gas column only (MMBtu), none of the steam
    assert {r["fuel"] for r in got} == {"natural_gas"}


def test_a_steam_row_of_a_long_table_is_not_a_fuel_record() -> None:
    got = read_rows([["Month", "Fuel", "Quantity", "Unit"], [m(1), "Natural gas", 900, "therm"], [m(1), "Steam", 400, "therm"],
                     [m(2), "Natural gas", 800, "therm"], [m(2), "Steam", 300, "therm"]])
    assert [r["quantity"] for r in got] == [90.0, 80.0]


@pytest.mark.parametrize("text", [
    "Valley Gas Company\nGas Service Statement\nBilling period: 02/01/2025 - 02/28/2025\nUsage: 1,486 therms\nNote: serves the steam boiler",
    "Natural gas bill\nBilling period: 02/01/2025 - 02/28/2025\nTotal 1,486 therms used\nSteam boiler room meter",
])
def test_a_gas_bill_that_mentions_a_steam_boiler_is_still_gas(text: str) -> None:
    got = read_text(text)
    assert got and got[0]["fuel"] == "natural_gas"


def test_a_text_bill_of_steam_in_therms_names_no_fuel() -> None:
    assert read_text("Metro District Steam\nSteam Service Statement\nBilling period: 02/01/2025 - 02/28/2025\nSteam delivered: 4,310 therms") == []


# ============================================================================================================
# 3. Bulk fuel sheets: the use comes from the headers
# ============================================================================================================
def _bulk(groups: list[str], heads: list[str]) -> list[list[Any]]:
    """Two header rows (a use per pair of columns, then the fuel and unit) and three months of 100 gallons each."""

    top: list[Any] = ["Month"]
    for group in groups:
        top += [group, None]
    return [top, [None, *heads], [m(1), 100, 50, 30, 40], [m(2), 110, 60, 31, 41], [m(3), 90, 55, 32, 42]]


@pytest.mark.parametrize(("text", "use"), [
    ("Forklift fuel", "mobile"), ("Fleet", "mobile"), ("Delivery trucks", "mobile"), ("Company vehicles - propane", "mobile"),
    ("Boiler", "stationary"), ("Standby generators", "stationary"), ("Space heating", "stationary"), ("Process oven", "stationary"),
    ("Forklift boiler", "mixed"), ("Heating oil (gal)", None), ("Propane (gal)", None), ("Fleetwood Dairy propane", None),
    ("Trucker", None), ("Carbon", None),
])
def test_the_use_a_header_names(text: str, use: str | None) -> None:
    assert use_of_header(text) == use


@pytest.mark.parametrize("groups", [["Forklift fuel", "Boiler"], ["Fleet", "Generators"], ["Vehicles", "Space heating"],
                                    ["Boiler", "Fleet"]])
def test_a_table_mixing_a_mobile_and_a_stationary_use_is_held(groups: list[str]) -> None:
    rows = _bulk(groups, ["Propane (gal)", "Diesel (gal)", "Propane (gal)", "Diesel (gal)"])
    assert read_rows(rows) == []


def test_flat_columns_for_a_forklift_and_a_boiler_are_held_not_read_one_column_at_a_time() -> None:
    rows = [["Month", "Forklift propane (gal)", "Boiler propane (gal)"], [m(1), 100, 30], [m(2), 110, 31], [m(3), 90, 32]]
    assert read_rows(rows) == []


@pytest.mark.parametrize("group", ["Forklift fuel", "Fleet", "Delivery trucks", "Company vehicles"])
def test_a_mobile_use_group_is_never_read_as_stationary(group: str) -> None:
    rows = [["Month", group, None], [None, "Propane (gal)", "Diesel (gal)"], [m(1), 100, 50], [m(2), 110, 60], [m(3), 90, 55]]
    assert read_rows(rows) == []


@pytest.mark.parametrize("group", ["Boiler", "Standby generators", "Space heating", "Process oven"])
def test_a_stationary_use_group_is_read_as_stationary(group: str) -> None:
    rows = [["Month", group, None], [None, "Propane (gal)", "Diesel (gal)"], [m(1), 100, 50], [m(2), 110, 60], [m(3), 90, 55]]
    got = read_rows(rows)
    assert len(got) == 6 and {r["fuel"] for r in got} == {"propane", "diesel"}


def test_a_mobile_column_beside_a_natural_gas_column_leaves_the_gas_to_stationary() -> None:
    rows = [["Month", "Forklift fuel (gal)", "Natural gas (therms)"], [m(1), 100, 900], [m(2), 110, 800], [m(3), 90, 700]]
    got = read_rows(rows, "Tamarack Brewery - natural gas and heating")
    assert {r["fuel"] for r in got} <= {"natural_gas"}


# ============================================================================================================
# 4. Budget, target, plan, forecast, variance, estimate columns
# ============================================================================================================
@pytest.mark.parametrize("header", ["Budget (therms)", "Target (therms)", "Plan (therms)", "Planned usage (therms)",
                                    "Forecast (therms)", "Forecasted therms", "Projected usage (therms)", "Variance (therms)",
                                    "Budgeted therms", "Gas - Budget", "Target"])
def test_a_budget_style_column_alone_is_never_a_reading(header: str) -> None:
    rows = [["Month", header], [m(1), 1000], [m(2), 950], [m(3), 900]]
    assert read_rows(rows, "Tamarack Brewery - natural gas 2025") == []


@pytest.mark.parametrize("budget", ["Budget (therms)", "Target (therms)", "Plan (therms)", "Forecast (therms)", "Estimate (therms)",
                                    "Variance (therms)", "Projected (therms)"])
@pytest.mark.parametrize("actual_first", [True, False])
def test_the_actual_column_is_read_and_the_budget_one_is_not(budget: str, actual_first: bool) -> None:
    heads = ["Actual (therms)", budget] if actual_first else [budget, "Actual (therms)"]
    cols = [[900, 1000], [800, 950], [700, 900]]
    rows = [["Month", *heads]] + [[m(i + 1), *(c if actual_first else c[::-1])] for i, c in enumerate(cols)]
    got = read_rows(rows, "Tamarack Brewery - natural gas 2025")
    assert [r["quantity"] for r in got] == [90.0, 80.0, 70.0]  # the actuals (MMBtu); never 100, 95, 90


def test_three_quantity_columns_read_only_the_actual_one() -> None:
    rows = [["Month", "Gas used (therms)", "Plan (therms)", "Estimate (therms)", "Variance (therms)"],
            [m(1), 900, 1000, 920, -100], [m(2), 800, 950, 810, -150], [m(3), 700, 900, 720, -200]]
    assert [r["quantity"] for r in read_rows(rows, "Tamarack - gas")] == [90.0, 80.0, 70.0]


def test_a_budget_column_is_not_a_facility_or_a_site() -> None:
    rows = [["Month", "Gas used (therms)", "Plan (therms)"], [m(1), 900, 1000], [m(2), 800, 950]]
    outcome = StationaryCombustionExtractor().extract(_book(rows, "Tamarack - gas"), TARGETS, "EV-1")
    sites = {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "facility_name" and c["normalized_value"]}
    assert "Plan" not in sites


def test_words_that_only_contain_a_budget_word_are_not_budget_columns() -> None:
    rows = [["Month", "Plant A (therms)", "Planter Dr (therms)"], [m(1), 900, 100], [m(2), 800, 90]]
    assert len(read_rows(rows, "Tamarack - gas")) == 4


# ============================================================================================================
# 5. Quarter subtotals inside monthly tables
# ============================================================================================================
@pytest.mark.parametrize("label", ["Q1 total", "Q1 Total", "Q1 subtotal", "Q1 sub-total", "Quarter 1 Subtotal", "1st quarter total",
                                   "Total Q1", "Q1 2025 total", "Q1", "Q1 2025", "Qtr 1", "Quarter 1"])
def test_a_quarter_line_after_its_months_is_not_a_record(label: str) -> None:
    rows = [["Month", "Usage (therms)"], [m(1), 900], [m(2), 800], [m(3), 700], [label, 2400],
            [m(4), 600], [m(5), 500], [m(6), 400], [label.replace("1", "2"), 1500]]
    got = [r["quantity"] for r in read_rows(rows, "Tamarack - gas 2025")]
    assert not {240.0, 150.0} & set(got)  # the quarter line is never a record
    if not QUARTER_TOTAL_RE.match(label):  # a bare "Q1" line: every month is read
        assert got == [90.0, 80.0, 70.0, 60.0, 50.0, 40.0]
    else:  # TABLE-AFTER-QTOTAL (deferred): the months after a "Q1 total" line are still missed, as on staging
        assert got[:3] == [90.0, 80.0, 70.0]


@pytest.mark.xfail(strict=True, reason="TABLE-AFTER-QTOTAL: deferred (the months after a 'Q1 total' line are not read)")
def test_the_months_after_a_quarter_total_line_are_read() -> None:
    rows = [["Month", "Usage (therms)"], [m(1), 900], [m(2), 800], [m(3), 700], ["Q1 total", 2400], [m(4), 600], [m(5), 500]]
    assert [r["quantity"] for r in read_rows(rows, "Tamarack - gas 2025")] == [90.0, 80.0, 70.0, 60.0, 50.0]


def test_a_quarter_line_whose_figure_is_not_the_sum_is_still_a_subtotal() -> None:
    rows = [["Month", "Usage (therms)"], [m(1), 900], [m(2), 800], [m(3), 700], ["Q1 total", 2500], [m(4), 600], [m(5), 500]]
    assert [r["quantity"] for r in read_rows(rows, "Tamarack - gas 2025")][:3] == [90.0, 80.0, 70.0]  # 250 is never read


def test_months_written_as_text_with_quarter_lines() -> None:
    rows = [["Month", "Usage (therms)"], ["Jan-25", 900], ["Feb-25", 800], ["Mar-25", 700], ["Q1", 2400],
            ["Apr-25", 600], ["May-25", 500], ["Jun-25", 400], ["Q2", 1500]]
    got = read_rows(rows, "Tamarack - gas 2025")
    assert [r["quantity"] for r in got] == [90.0, 80.0, 70.0, 60.0, 50.0, 40.0]


def test_half_year_total_is_not_a_record() -> None:
    rows = [["Month", "Usage (therms)"], [m(1), 900], [m(2), 800], [m(3), 700], [m(4), 600], [m(5), 500], [m(6), 400], ["H1 total", 3900]]
    assert len(read_rows(rows, "Tamarack - gas 2025")) == 6


def test_two_fuel_columns_each_lose_their_quarter_line() -> None:
    rows = [["Month", "Natural gas (therms)", "Propane (gal)"], [m(1), 900, 10], [m(2), 800, 11], [m(3), 700, 12], ["Q1 total", 2400, 33],
            [m(4), 600, 13], [m(5), 500, 14], [m(6), 400, 15], ["Q2 subtotal", 1500, 42]]
    got = read_rows(rows, "Tamarack - fuels 2025")
    assert len(got) in (0, 12)  # read in full, or held as a whole; never an extra quarter line
    assert not {240.0, 150.0, 33.0, 42.0} & {r["quantity"] for r in got}


def test_a_table_of_quarters_alone_keeps_its_quarters() -> None:
    rows = [["Quarter", "Usage (therms)"], ["Q1 2025", 2400], ["Q2 2025", 1500], ["Q3 2025", 1000], ["Q4 2025", 2000]]
    assert [r["quantity"] for r in read_rows(rows, "Tamarack - gas 2025")] == [240.0, 150.0, 100.0, 200.0]


def test_a_quarter_line_with_months_of_another_quarter_is_not_dropped() -> None:
    rows = [["Month", "Usage (therms)"], [m(1), 900], [m(2), 800], ["Q3", 2000], ["Q4", 1000]]
    got = read_rows(rows, "Tamarack - gas 2025")
    assert 200.0 in [r["quantity"] for r in got]  # Q3 has none of its months in the table: it is a reading of its own


@pytest.mark.parametrize("label", ["Q1 total", "Q2 subtotal", "Total Q3", "Quarter 4 total", "H1 total", "1st Quarter Total", "q1 - total"])
def test_the_quarter_total_pattern(label: str) -> None:
    assert QUARTER_TOTAL_RE.match(label)


@pytest.mark.parametrize("label", ["January", "Q1", "Total", "Quarterly report total", "Q5 total", "Q1 total usage in therms"])
def test_the_quarter_total_pattern_is_not_wider(label: str) -> None:
    assert not QUARTER_TOTAL_RE.match(label)


# ============================================================================================================
# 6. A name or account number at one facility and the address at another
# ============================================================================================================
ACME = [
    {"facilityId": "N", "name": "Acme Plant", "address": "1 N Rd, Dayton, OH", "accountNumbers": ["4417-66-10001"]},
    {"facilityId": "S", "name": "Acme North Plant", "address": "2 S Rd, Dayton, OH", "accountNumbers": ["4417-66-20001"]},
]
HALVORSEN = [
    {"facilityId": "F", "name": "Halvorsen Fresno DC", "address": "4410 E Harlan Ave, Fresno, CA", "accountNumbers": ["4417-72-10001"]},
    {"facilityId": "R", "name": "Halvorsen Reno Plant", "address": "900 Sierra Gate Rd, Reno, NV", "accountNumbers": ["4417-72-20001"]},
]


def place(facilities: list[dict[str, Any]], company: str, name: Any = None, address: Any = None, account: Any = None,
          meter: Any = None) -> Any:
    rows = {"facility_name": name, "service_address": address, "account_number": account, "meter_number": meter}
    items = [{"field_name": k, "normalized_value": v, "record_index": 1} for k, v in rows.items() if v is not None]
    items += [{"field_name": "activity_quantity", "normalized_value": "100", "record_index": 1},
              {"field_name": "activity_unit", "normalized_value": "therms", "record_index": 1}]
    record = group_reviewed_records({"document_id": "D"}, "CT-S1-FUELQTY", items, [])[0]
    return place_on_facility(facilities, {}, "D", record, company)


def test_the_address_of_one_facility_and_the_account_of_another_is_a_conflict() -> None:
    got = place(HALVORSEN, "Halvorsen Cold Storage, Inc.", "Halvorsen Cold Storage", "4410 E Harlan Ave, Fresno, CA", "4417-72-20001")
    assert got.facility is None and got.conflict and "Choose the facility" in (got.note or "")
    assert {c["facilityId"] for c in got.candidates} == {"F", "R"}


def test_a_meter_number_of_another_facility_is_a_conflict_too() -> None:
    facilities = [{**HALVORSEN[0]}, {**HALVORSEN[1], "meterNumbers": ["M-77881"]}]
    got = place(facilities, "Halvorsen Cold Storage, Inc.", address="4410 E Harlan Ave, Fresno, CA", meter="M-77881")
    assert got.facility is None and got.conflict


def test_the_account_and_the_address_of_the_same_facility_place_it() -> None:
    got = place(HALVORSEN, "Halvorsen Cold Storage, Inc.", "Halvorsen Cold Storage", "4410 E Harlan Ave, Fresno, CA", "4417-72-10001")
    assert (got.facility or {}).get("facilityId") == "F" and not got.conflict


def test_the_address_alone_places_and_an_unlisted_account_does_not_contradict_it() -> None:
    assert (place(HALVORSEN, "Halvorsen", address="4410 E Harlan Ave, Fresno, CA").facility or {}).get("facilityId") == "F"
    got = place(HALVORSEN, "Halvorsen", address="4410 E Harlan Ave, Fresno, CA", account="999-000")
    assert (got.facility or {}).get("facilityId") == "F" and not got.conflict


def test_the_account_alone_places_when_it_is_the_only_evidence() -> None:
    got = place(HALVORSEN, "Halvorsen", account="4417-72-20001")
    assert (got.facility or {}).get("facilityId") == "R"


def test_a_generic_name_of_one_facility_and_the_address_of_another_is_a_conflict() -> None:
    got = place(ACME, "Acme", "Plant", "2 S Rd, Dayton, OH")
    assert got.facility is None and got.conflict
    assert {c["facilityId"] for c in got.candidates} == {"N", "S"}


@pytest.mark.parametrize(("name", "address", "want"), [
    ("Plant", "1 N Rd, Dayton, OH", "N"),  # the generic name and the address are the same facility
    ("Acme Plant", "1 N Rd, Dayton, OH", "N"),
    ("Acme North Plant", "2 S Rd, Dayton, OH", "S"),
    (None, "2 S Rd, Dayton, OH", "S"),
    ("Warehouse", "2 S Rd, Dayton, OH", "S"),  # no facility is called "Acme Warehouse": the address decides
])
def test_agreeing_or_single_evidence_still_places(name: str | None, address: str, want: str) -> None:
    got = place(ACME, "Acme", name, address)
    assert (got.facility or {}).get("facilityId") == want and not got.conflict


def test_a_full_facility_name_still_outweighs_an_account_on_another_facility() -> None:
    got = place(ACME, "Acme", "Acme Plant", account="4417-66-20001")
    assert (got.facility or {}).get("facilityId") == "N"  # the existing rule: a full name beats a number (see the fixture)


def test_a_shortened_name_and_an_account_on_another_facility_stay_a_conflict() -> None:
    got = place(HALVORSEN, "Halvorsen", "Fresno DC", account="4417-72-20001")
    assert got.facility is None and got.conflict


# ============================================================================================================
# 7. A hyphen glued between a label and a number is no minus sign
# ============================================================================================================
@pytest.mark.parametrize("text", ["Total usage-1,200 therms", "Total usage-1200 therms", "Total Usage-1,200 therms"])
def test_a_hyphen_glued_to_the_label_is_not_a_minus(text: str) -> None:
    got = read_text(f"Lakeshore Gas\n{text}\n")
    assert [r["quantity"] for r in got] == [120.0]  # MMBtu, positive


@pytest.mark.parametrize("text", ["Total usage -1,200 therms", "Total usage: -1,200 therms", "Total usage (1,200) therms",
                                  "Total usage: 1,200 CR therms", "Total usage: 1,200- therms"])
def test_real_credits_still_read_negative(text: str) -> None:
    got = read_text(f"Lakeshore Gas\n{text}\n")
    assert [r["quantity"] for r in got] == [-120.0]


# ============================================================================================================
# 8. Steam bills: no stationary record at all, and no re-typing on the strength of a heat unit
# ============================================================================================================
_BILL = ["Metro Energy Services", "Statement", "Account: 7781-22", "Service address: 12 Rail Rd, Medford OR",
         "Billing period: 02/01/2025 - 02/28/2025"]


@pytest.mark.parametrize("lines", [
    ["Steam Service", "Steam used: 845 Mlb", "Equivalent: 8,450 therms"],
    ["Steam Service", "Steam used: 845 Mlb", "Fuel adjustment: 120 therms"],
    ["Steam Service", "Steam used: 845 Mlb", "Condensate return: 300 Mlb"],
    ["Purchased Steam", "Usage 1,200,000 lbs of steam (12,000 therms)"],
    ["District Heating", "Energy delivered: 1,020 MMBtu"],
    ["Steam Service", "Steam used: 845 Mlb", "Gas cost adjustment: 12 therms"],
])
def test_a_steam_or_district_heat_bill_gives_the_stationary_reader_no_record(lines: list[str]) -> None:
    assert read_text("\n".join([*_BILL, *lines, "Amount due $21,500.00"])) == []


def test_a_bill_with_a_separate_gas_service_reads_only_the_gas() -> None:
    got = read_text("\n".join([*_BILL, "Natural Gas Service", "Usage: 400 therms", "Steam Service", "Steam used: 845 Mlb"]))
    assert [r["fuel"] for r in got] == ["natural_gas"]


def test_the_fuel_check_the_pipeline_routes_by_still_reads_a_therm_as_a_gas_cue() -> None:
    # so a steam bill in therms is held by the stationary reader, not re-typed as another record by the content check
    assert detect_fuel("Steam (therms)") is not None
    assert detect_fuel("Steam (therms)", steam_aware=True) is None
