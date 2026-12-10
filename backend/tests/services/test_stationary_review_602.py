"""Review of PR 602: seven regressions the independent review reproduced against staging, each with adversarial variants.

1. a fuel-oil grade is typed only from a product name that states it; a bare digit, a blend or two grades stay ``fuel_oil``;
2. a tariff or plan name in a usage header ("kWh (Plan E-1)") does not drop the column; a planning subject ("Plan kWh") does;
3. a hyphen glued to a number is a real minus on a net-metered bill;
4. "car park", "garage heating" and "wash heater" are places and heaters, not vehicles; a forklift column beside an unlabeled
   column is held;
5. a dropped target column keeps the per-month dates of the others;
6. a street or a company name never makes a therms bill purchased steam;
7. a space-grouped number is merged only in a column known to hold a quantity, or with a unit.

All data is invented.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.electricity_extractor import ElectricityExtractor
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.stationary_combustion_extractor import (
    _NOT_USAGE_STRONG,
    StationaryCombustionExtractor,
    detect_fuel,
    names_purchased_thermal_product,
    parse_number,
    use_of_header,
)
from backend.tests.services.test_stationary_combustion_extractor import _text_output
from backend.tests.services.test_stationary_table_gaps import _book, read_rows, read_text

ELEC_TARGETS = ExtractionTargetService().get_targets_for_canonical_type("CT-S2-ELEC")


def read_elec(doc: dict[str, Any]) -> list[tuple[float, Any]]:
    outcome = ElectricityExtractor().extract(doc, ELEC_TARGETS, "EV-1")
    by: dict[Any, dict[str, Any]] = {}
    for c in outcome.candidates:
        by.setdefault(c["record_index"], {})[c["field_name"]] = c
    out = []
    for fields in by.values():
        q = fields.get("electricity_quantity") or fields.get("activity_quantity")
        if q is not None and q["normalized_value"] is not None:
            out.append((float(q["normalized_value"]), (fields.get("service_period_start") or {}).get("normalized_value")))
    return sorted(out, key=lambda r: (str(r[1]), r[0]))


# --- 1. fuel-oil grade --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "FUEL OIL 1,186 GAL", "FUEL OIL 5,000 GAL CAPACITY TANK", "RESIDUAL OIL 2 DELIVERIES", "HEATING OIL (NO. 4)",
    "NO. 2 AND NO. 6 FUEL OIL BLEND", "No.2 fuel oil / No. 4 blend", "Fuel oil 1", "Fuel oil 2", "Fuel oil 4",
    "Heating oil No. 6", "Heating oil #5", "Residual oil No. 2", "Distillate No. 6", "No. 2 / No. 6 fuel oil",
    "No. 2 fuel oil cut with No. 4", "fuel oil mix", "Heating oil 500 gal", "No. 2 fuel oil 5,000 gal", "Fuel oil No. 3",
    "Tank No. 2 fuel oil", "Invoice No. 4 heating oil No. 2 and No. 6",
])
def test_no_grade_is_typed_from_a_bare_digit_a_blend_or_a_conflict(text: str) -> None:
    found = detect_fuel(text)
    assert found is not None and found[0] == "fuel_oil", (text, found)


@pytest.mark.parametrize("text, grade", [
    ("No. 2 fuel oil", "distillate_fuel_oil_no_2"), ("#2 heating oil", "distillate_fuel_oil_no_2"),
    ("Fuel Oil No. 6", "residual_fuel_oil_no_6"), ("Heating oil", "distillate_fuel_oil_no_2"),
    ("Heating oil No. 2", "distillate_fuel_oil_no_2"), ("Fuel oil grade 4", "distillate_fuel_oil_no_4"),
    ("Residual fuel oil No. 5", "residual_fuel_oil_no_5"), ("Distillate fuel oil No. 1", "distillate_fuel_oil_no_1"),
])
def test_a_named_grade_is_still_typed(text: str, grade: str) -> None:
    assert detect_fuel(text) == (grade, detect_fuel(text)[1])  # type: ignore[index]


@pytest.mark.parametrize("cell", ["Fuel oil 1", "Fuel oil 2", "FUEL OIL 1,186 GAL", "HEATING OIL (NO. 4)"])
def test_a_sheet_product_cell_without_an_explicit_grade_stays_plain_fuel_oil(cell: str) -> None:
    rows = [["Month", "Product", "Gallons"], ["Jan 2025", cell, 300], ["Feb 2025", cell, 280]]
    got = read_rows(rows)
    assert got and {r["fuel"] for r in got} == {"fuel_oil"}, got


# --- 2. a tariff or plan name in the usage header ---------------------------------------------------------------------
@pytest.mark.parametrize("header", ["kWh (Plan E-1)", "Usage (kWh) - Rate plan TOU-D", "Usage (budget plan)", "Usage (kWh) - Plan E-1",
                                    "Therms - budget billing", "kWh"])
def test_a_tariff_name_after_the_usage_word_stays_a_usage_header(header: str) -> None:
    assert not _NOT_USAGE_STRONG.search(header)


@pytest.mark.parametrize("header", ["Budget kWh", "Plan kWh", "Target therms", "Projected usage", "Forecast kWh", "Planned usage kWh",
                                    "kWh (forecast)", "Gallons - plan", "Targeted reduction therms", "Budget amount"])
def test_a_planning_subject_is_never_usage(header: str) -> None:
    assert _NOT_USAGE_STRONG.search(header)


ELEC_HEAD = "Pacific Valley Power\nAccount Number: 4401-2231-09\nService Address: 120 Main St, Fresno CA 93721\nBilling Period: 01/05/2025 - 02/04/2025\n"
GAS_HEAD = "Valley Gas Co\nAccount Number: 8812-001\nService Address: 120 Main St, Fresno CA 93721\nBilling Period: 01/05/2025 - 02/04/2025\n"


def test_a_usage_column_with_a_plan_name_is_read() -> None:
    text = ELEC_HEAD + "Meter   Prior read   Current read   kWh (Plan E-1)\n1001   45,210   46,460   1,250\n"
    assert read_elec(_text_output(text)) == [(1.25, "2025-01-05")]
    book = _book([["Month", "kWh (Plan E-1)"], ["Jan 2025", 1250], ["Feb 2025", 1100]], title="Pacific Valley Power - Fresno")
    assert read_elec(book) in ([], [(1.1, "2025-02-01"), (1.25, "2025-01-01")])  # a sheet: as on staging, never the plan figure


def test_a_plan_column_beside_kwh_reads_only_the_actual_column_with_its_dates() -> None:
    text = ELEC_HEAD + "Meter   Prior read   Current read   kWh   Plan kWh\n1001   45,210   46,460   1,250   1,300\n"
    assert read_elec(_text_output(text)) == [(1.25, "2025-01-05")]
    book = _book([["Month", "kWh", "Plan kWh"], ["Jan 2025", 1250, 1300], ["Feb 2025", 1100, 1300]], title="Pacific Valley Power - Fresno")
    assert read_elec(book) == [(1.25, "2025-01-01"), (1.1, "2025-02-01")] or read_elec(book) == [(1.1, "2025-02-01"), (1.25, "2025-01-01")]
    assert all(v != 1.3 for v, _ in read_elec(book))  # never the plan figure


def test_budget_plan_billing_on_a_gas_bill_does_not_change_its_type() -> None:
    text = GAS_HEAD + "Meter   Previous   Present   Usage (budget plan)   Rate\n1001   100   512   412 therms   0.91\nGas delivery charge"
    assert read_elec(_text_output(text)) == []
    assert [(r["quantity"], r["fuel"]) for r in read_text(text)] == [(41.2, "natural_gas")]


def test_a_budget_plan_line_beside_the_usage_is_not_read() -> None:
    text = GAS_HEAD + "Usage   412 therms\nBudget plan usage   380 therms\n"
    assert [r["quantity"] for r in read_text(text)] == [41.2]


# --- 3. a glued hyphen on a net-metered bill ---------------------------------------------------------------------------
def test_a_glued_hyphen_stays_a_minus_sign_on_a_net_metered_bill() -> None:
    text = ("Pacific Valley Power\nAccount Number: 4401-2231-09\nBilling Period: 01/05/2025 - 02/04/2025\nNet metering\n"
            "Net kWh-850\nExported kWh 1,200\nDelivered kWh 350\n")
    assert read_elec(_text_output(text)) == [(-0.85, "2025-01-05")]


@pytest.mark.parametrize("wording", ["Net energy metering customer", "Solar credit applied", "Generation: 1,200 kWh", "Exported to grid"])
def test_any_net_wording_keeps_the_minus(wording: str) -> None:
    text = f"Pacific Valley Power\nAccount Number: 4401-2231-09\nBilling Period: 01/05/2025 - 02/04/2025\n{wording}\nNet kWh-850\n"
    assert [v for v, _ in read_elec(_text_output(text))] == [-0.85]


def test_a_glued_hyphen_on_a_gross_usage_label_is_still_no_minus_without_net_wording() -> None:
    assert [r["quantity"] for r in read_text("Valley Gas Co\nBilling Period: 01/05/2025 - 02/04/2025\nTotal usage-1,200 therms\n")] == [120.0]
    assert read_elec(_text_output(ELEC_HEAD + "Total usage-850 kWh\n")) == [(0.85, "2025-01-05")]


# --- 4. use words that are places ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("header, use", [
    ("Car park boiler therms", "stationary"), ("Office boiler therms", "stationary"), ("Truck wash heater propane (gal)", "stationary"),
    ("Fleet garage space heating (gal)", "stationary"), ("Garage heating", "stationary"), ("Vehicle maintenance garage heater", "stationary"),
    ("Forklift propane", "mobile"), ("Fleet fuel", "mobile"), ("Delivery truck diesel", "mobile"), ("Fleet boiler", "mixed"),
    ("Propane (gal)", None),
])
def test_use_of_header_reads_the_subject_phrase(header: str, use: str | None) -> None:
    assert use_of_header(header) == use


def test_car_park_and_office_boiler_columns_are_both_read() -> None:
    got = read_rows([["Month", "Car park boiler therms", "Office boiler therms"], ["Jan 2025", 300, 400], ["Feb 2025", 280, 380]],
                    title="Plant gas log 2025")
    assert len(got) == 4 and {r["fuel"] for r in got} == {"natural_gas"}


@pytest.mark.parametrize("header", ["Truck wash heater propane (gal)", "Fleet garage space heating (gal)"])
def test_a_wash_heater_and_a_garage_heating_column_are_stationary(header: str) -> None:
    got = read_rows([["Month", header], ["Jan 2025", 300], ["Feb 2025", 280]], title="Plant propane log 2025")
    assert sorted(r["quantity"] for r in got) == [280.0, 300.0]


@pytest.mark.parametrize("other", ["Propane (gal)", "Total propane (gal)", "Gallons"])
def test_a_forklift_column_beside_an_unlabeled_column_is_held(other: str) -> None:
    for forklift in ("Forklift propane", "Forklift propane (gal)"):
        assert read_rows([["Month", forklift, other], ["Jan 2025", 300, 1000], ["Feb 2025", 280, 920]], title="Plant propane log 2025") == []


def test_a_forklift_column_alone_is_held() -> None:
    assert read_rows([["Month", "Forklift propane (gal)"], ["Jan 2025", 300], ["Feb 2025", 280]], title="Plant propane log 2025") == []


# --- 5. a dropped target column keeps the dates -------------------------------------------------------------------------
@pytest.mark.parametrize("header", ["Targeted reduction therms", "Target therms", "Budget therms", "Plan therms"])
def test_a_dropped_column_keeps_the_months_of_the_others(header: str) -> None:
    got = read_rows([["Month", "Therms", header], ["Jan 2025", 400, 40], ["Feb 2025", 380, 38], ["Mar 2025", 300, 30], ["Apr 2025", 250, 25]],
                    title="Valley Gas - Fresno")
    assert [(r["start"], r["quantity"]) for r in got] == [("2025-01-01", 40.0), ("2025-02-01", 38.0), ("2025-03-01", 30.0), ("2025-04-01", 25.0)]


def test_a_sheet_with_two_real_columns_and_no_period_label_is_unchanged() -> None:
    got = read_rows([["Meter", "Therms", "Targeted reduction therms"], ["M1", 400, 40], ["M2", 380, 38]], title="Valley Gas - Fresno")
    assert all(r["start"] is None for r in got)


# --- 6. purchased steam named in an address or a company ----------------------------------------------------------------
@pytest.mark.parametrize("cell", ["Steam", "Steam usage", "District heating", "Chilled water", "Purchased heat", "District energy charge"])
def test_a_product_line_that_names_steam_counts(cell: str) -> None:
    assert names_purchased_thermal_product(cell)


@pytest.mark.parametrize("cell", ["5 Steam Plant Rd, Fresno CA", "Steam Plant Rd", "Downtown District Energy Inc", "Supplier: Downtown District Energy Inc",
                                  "Service Address: 9 District Energy Way", "ACME Steam Co.", "Remit to: District Heating LLC"])
def test_an_address_or_a_company_never_does(cell: str) -> None:
    assert not names_purchased_thermal_product(cell)


@pytest.mark.parametrize("header", ["Valley Gas Co", "Steam Plant Rd Gas Co", "Downtown District Energy Inc"])
def test_a_therms_bill_with_a_steam_address_or_vendor_still_reads(header: str) -> None:
    text = (f"{header}\nAccount Number: 8812-001\nService Address: 5 Steam Plant Rd, Fresno CA\nSupplier: Downtown District Energy Inc\n"
            "Billing Period: 01/05/2025 - 02/04/2025\nUsage 412 therms\n")
    assert [r["quantity"] for r in read_text(text)] == [41.2]


def test_a_steam_line_item_still_holds_the_bill() -> None:
    text = "Valley Utility\nBilling Period: 01/05/2025 - 02/04/2025\nSteam usage 412 therms\n"
    assert read_text(text) == []


# --- 7. space grouping ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["30 450", "2 024", "186 420", "1 234 567", "(186 420)", "186 420 CR"])
def test_a_bare_grouped_cell_is_not_merged_unless_it_is_a_known_quantity(text: str) -> None:
    got = parse_number(text)
    assert got is not None and got[0] == float(text.replace("(", "").replace(")", "").replace(" CR", "").split()[0])


@pytest.mark.parametrize("text, value", [("30 450", 30450.0), ("2 024", 2024.0), ("186 420", 186420.0), ("186 420,5", 186420.5),
                                         ("(186 420)", -186420.0), ("186 420 CR", -186420.0)])
def test_a_known_quantity_cell_is_merged(text: str, value: float) -> None:
    got = parse_number(text, quantity=True)
    assert got is not None and got[0] == value


@pytest.mark.parametrize("text, value", [("186 420 gal", 186420.0), ("30 450 kWh", 30450.0), ("3 450 therms", 3450.0)])
def test_a_grouped_number_with_a_unit_word_is_merged_anywhere(text: str, value: float) -> None:
    assert parse_number(text)[0] == value  # type: ignore[index]


def test_a_quantity_column_merges_and_a_days_and_usage_cell_does_not() -> None:
    merged = read_rows([["Month", "Therms"], ["Jan 2025", "12 450"], ["Feb 2025", "10 186"]], title="Valley Gas - Fresno")
    assert [r["quantity"] for r in merged] == [1245.0, 1018.6]  # therms, in MMBtu
    book = _book([["Period", "Days Usage"], ["Jan 2025", "30 450"]], title="Pacific Valley Power - Fresno")
    assert all(v < 1 for v, _ in read_elec(book))  # never 30,450 kWh from a cell that holds days and a reading


def test_the_extractor_class_is_unchanged_for_other_callers() -> None:
    assert StationaryCombustionExtractor.CANONICAL_TYPE_ID == "CT-S1-FUELQTY"
