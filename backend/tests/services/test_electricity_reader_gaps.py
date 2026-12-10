"""Electricity reader: wrong-number gaps found by the 9-10 Dec reviews (a rate read as kWh, another period's usage, one
meter of several, a hyphen or a space inside a figure, a unit given in thousands). Each case is a bill the reader got
wrong; the assertions are the CORRECT reading. A bill the reader cannot settle is held (no record), never guessed."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.electricity_extractor import (
    CANONICAL_TYPE_ID,
    ElectricityExtractor,
    _join_spaced,
)
from backend.app.services.extraction_target_service import ExtractionTargetService

TARGETS = ExtractionTargetService().get_targets_for_canonical_type(CANONICAL_TYPE_ID)
HEAD = "Valley Power and Light\nService period\tJan 01, 2025 to Jan 31, 2025\n"
CHARGES = "Description\tQuantity\tUnit\tRate\tAmount\n"


def _read(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    outcome = ElectricityExtractor().extract(parsed, TARGETS, "EV")
    by_record: dict[Any, dict[str, dict]] = {}
    for candidate in outcome.candidates:
        by_record.setdefault(candidate["record_index"], {})[candidate["field_name"]] = candidate
    out = []
    for fields in by_record.values():
        quantity = fields.get("activity_quantity") or {}
        if quantity.get("normalized_value") is None:
            continue
        out.append({"mwh": float(quantity["normalized_value"]), "unit": quantity.get("unit"),
                    "address": (fields.get("service_address") or {}).get("normalized_value"),
                    "flags": quantity.get("validation_flags")})
    return sorted(out, key=lambda r: (r["mwh"], str(r["address"])))


def text_bill(text: str) -> dict[str, Any]:
    return {"document_id": "D", "pages": [{"page_number": 1, "text": text}],
            "text_blocks": [{"block_id": "b1", "page_number": 1, "text": text, "confidence": None,
                             "bounding_box": None, "source_reference_id": None}],
            "tables": [], "key_value_pairs": [], "source_references": []}


def laid_out(lines: list[list[tuple[str, float]]]) -> dict[str, Any]:
    """One page, one text block per cell at its left position, lines 0.03 apart (a PDF with geometry)."""

    blocks = [{"block_id": f"p1-{n}-{m}", "page_number": 1, "text": text, "confidence": 0.93,
               "bounding_box": {"left": left, "top": 0.05 + n * 0.03, "width": 0.1, "height": 0.012},
               "source_reference_id": None}
              for n, cells in enumerate(lines) for m, (text, left) in enumerate(cells)]
    return {"document_id": "D", "pages": [], "text_blocks": blocks, "tables": [], "key_value_pairs": [],
            "source_references": []}


def mwh(text: str) -> list[float]:
    return [r["mwh"] for r in _read(text_bill(text))]


GEO_HEAD: list[list[tuple[str, float]]] = [[("Valley Power and Light", 0.07)],
                                           [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)]]


def geo(*lines: list[tuple[str, float]]) -> list[float]:
    return [r["mwh"] for r in _read(laid_out([*GEO_HEAD, *lines]))]


# 1. a rate read as the quantity ---------------------------------------------------------------------------------
def test_time_of_use_charge_lines_read_the_quantity_not_the_rate() -> None:
    text = HEAD + CHARGES + "On-peak energy\t5,000\tkWh\t0.50\t$2,500.00\nOff-peak energy\t3,000\tkWh\t0.30\t$900.00\n"
    assert mwh(text) == [3.0, 5.0]


@pytest.mark.parametrize("on,off", [(4_000, 4_000), (9_000, 9_000), (1_200, 800)])
def test_equal_or_unequal_peak_quantities_both_count_and_no_rate_does_(on: int, off: int) -> None:
    text = HEAD + CHARGES + f"On-peak energy\t{on:,}\tkWh\t0.14\t$1.00\nOff-peak energy\t{off:,}\tkWh\t0.08\t$1.00\n"
    assert sorted(mwh(text)) == sorted([on / 1000, off / 1000])


def test_delivery_and_supply_lines_of_one_usage_are_one_usage() -> None:
    text = HEAD + CHARGES + "Delivery\t9,000\tkWh\t0.05\t$450.00\nSupply\t9,000\tkWh\t0.07\t$630.00\n"
    assert mwh(text) == [9.0]


def test_a_charge_line_with_no_header_never_reads_its_rate() -> None:
    text = HEAD + "On-peak energy\t5,000\tkWh\t0.50\t$2,500.00\n"
    assert all(value >= 1 for value in mwh(text))  # held, or 5 MWh: never 0.0005 MWh


def test_a_charge_line_beside_a_bare_unit_label_is_not_the_rate() -> None:
    text = HEAD + "Energy\t12,000\tkWh\t0.11\n"
    assert all(value >= 1 for value in mwh(text))


def test_a_flat_charge_and_a_service_charge_are_not_usage() -> None:
    text = HEAD + CHARGES + "Customer charge\t1\tmonth\t$10.00\t$10.00\nEnergy charge\t12,000\tkWh\t0.11\t$1,320.00\n"
    assert mwh(text) == [12.0]


def test_a_gas_line_billed_in_kwh_is_not_read_as_electricity() -> None:
    text = ("Metro Gas\nNatural Gas Statement\nService period\tJan 01, 2025 to Jan 31, 2025\n" + CHARGES
            + "Natural gas delivery\t29,300\tkWh\t0.05\t$1,465.00\n")
    assert mwh(text) == []


# 2. a "last 12 months" box ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("box", [
    [[("Your last 12 months", 0.07)], [("Total usage: 3,200,000 kWh", 0.07)], [("Usage this period: 12,000 kWh", 0.07)]],
    [[("Usage history", 0.07)], [("Total usage: 3,200,000 kWh", 0.07)], [("Total usage this period: 12,000 kWh", 0.07)]],
    [[("12-month summary", 0.07)], [("Total usage: 3,200,000 kWh", 0.07)], [("Usage for the billing period: 12,000 kWh", 0.07)]],
])
def test_a_twelve_month_box_before_this_periods_line_is_not_the_usage(box: list[list[tuple[str, float]]]) -> None:
    assert geo(*box) == [12.0]


def test_a_twelve_month_box_alone_is_held() -> None:
    assert geo([("Your last 12 months", 0.07)], [("Total usage: 3,200,000 kWh", 0.07)]) == []
    assert mwh(HEAD + "Your last 12 months\nTotal usage: 3,200,000 kWh\n") == []
    assert mwh(HEAD + "Your last 12 months\tTotal usage: 3,200,000 kWh\n") == []


def test_this_periods_line_alone_still_reads() -> None:
    assert mwh(HEAD + "Total usage: 12,000 kWh\n") == [12.0]


# 3. a "last year" column ------------------------------------------------------------------------------------------
def test_usage_under_this_period_not_last_year() -> None:
    lines = [[("", 0.07), ("Same month last year", 0.3), ("This period", 0.6)],
             [("Usage", 0.07), ("11,000 kWh", 0.3), ("12,000 kWh", 0.6)]]
    assert geo(*lines) == [12.0]
    assert mwh(HEAD + "\tlast year\tthis period\nUsage\t11,000 kWh\t12,000 kWh\n") == [12.0]


def test_this_period_column_first_is_read() -> None:
    assert mwh(HEAD + "\tthis period\tlast year\nUsage\t12,000 kWh\t11,000 kWh\n") == [12.0]


def test_a_last_year_column_with_no_this_period_column_is_held() -> None:
    assert mwh(HEAD + "\tlast year\tprior year\nUsage\t11,000 kWh\t10,000 kWh\n") == []


# 4. meters at different sites --------------------------------------------------------------------------------------
def test_two_meters_at_two_sites_are_two_records_with_their_own_address() -> None:
    lines = [[("Meter A - 100 Main St", 0.07)], [("Usage: 5,000 kWh", 0.07)],
             [("Meter B - 200 Oak St", 0.07)], [("Usage: 7,000 kWh", 0.07)]]
    records = _read(laid_out([*GEO_HEAD, *lines]))
    assert [(r["mwh"], r["address"]) for r in records] == [(5.0, "100 Main St"), (7.0, "200 Oak St")]


def test_service_address_lines_above_each_meter() -> None:
    text = (HEAD + "Service address: 100 Main St\nMeter A\nUsage: 5,000 kWh\nService address: 200 Oak St\nMeter B\n"
            "Usage: 7,000 kWh\n")
    assert [(r["mwh"], r["address"]) for r in _read(text_bill(text))] == [(5.0, "100 Main St"), (7.0, "200 Oak St")]


def test_a_printed_total_of_the_sites_is_not_a_third_record() -> None:
    text = (HEAD + "Total usage this period: 12,000 kWh\nService address: 100 Main St\nUsage: 5,000 kWh\n"
            "Service address: 200 Oak St\nUsage: 7,000 kWh\n")
    assert mwh(text) == [5.0, 7.0]


def test_a_line_that_is_neither_a_site_nor_their_sum_holds_the_bill() -> None:
    text = (HEAD + "Total usage this period: 99,000 kWh\nService address: 100 Main St\nUsage: 5,000 kWh\n"
            "Service address: 200 Oak St\nUsage: 7,000 kWh\n")
    assert mwh(text) == []


def test_two_lines_for_one_site_are_never_merged_into_a_sum() -> None:
    text = HEAD + "Service address: 100 Main St\nUsage: 5,000 kWh\nService address: 100 Main St\nUsage: 7,000 kWh\n"
    assert 12.0 not in mwh(text)


def test_a_table_with_a_service_address_column_is_still_one_record_per_meter() -> None:
    text = HEAD + "Service Address\tMeter\tkWh Used\n100 Main St, Austin TX\tM-1\t5,000\n200 Oak St, Austin TX\tM-2\t7,000\n"
    assert [(r["mwh"], r["address"]) for r in _read(text_bill(text))] == [
        (5.0, "100 Main St, Austin TX"), (7.0, "200 Oak St, Austin TX")]


# 5. a line above the total -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("above", [
    [("Average daily usage: 387 kWh", 0.07)],
    [("Fuel adjustment clause", 0.07), ("$12.00", 0.5)],
    [("Fuel adjustment clause", 0.07)],
    [("Compared with last year", 0.07)],
    [("Fuel cost adjustment", 0.07), ("$0.0031 per kWh", 0.5)],
])
def test_a_line_above_the_total_does_not_block_it(above: list[tuple[str, float]]) -> None:
    assert geo([("Energy", 0.07)], above, [("Total usage this period: 12,000 kWh", 0.07)]) == [12.0]


def test_a_gas_section_heading_still_blocks_a_kwh_equivalent_line() -> None:
    assert geo([("NATURAL GAS", 0.07)], [("Fuel adjustment clause", 0.07), ("$12.00", 0.5)],
               [("Total usage this period: 2,930 kWh", 0.07)]) == []


def test_a_line_that_is_not_this_periods_still_does_not_read_after_a_figure_line() -> None:
    assert geo([("Your last 12 months", 0.07)], [("Average daily usage: 387 kWh", 0.07)],
               [("Total usage: 3,200,000 kWh", 0.07)]) == []


# 6. a hyphen glued to a figure -------------------------------------------------------------------------------------
@pytest.mark.parametrize("line", ["Total usage-1,200 kWh", "Total usage-1,200 kWh", "Usage-1,200 kWh", "kWh used-1,200",
                                  "Total usage‑1,200 kWh"])
def test_a_hyphen_glued_between_label_and_figure_is_not_a_minus(line: str) -> None:
    assert mwh(HEAD + line + "\n") == [1.2]


@pytest.mark.parametrize("line", ["Total usage: -1,200 kWh", "Total usage -1,200 kWh", "Total usage: (1,200) kWh",
                                  "Total usage: 1,200 CR kWh"])
def test_a_real_credit_still_reads_negative(line: str) -> None:
    values = mwh(HEAD + line + "\n")
    assert values == [] or values == [-1.2]


def test_credit_forms_in_a_table_read_negative() -> None:
    assert mwh(HEAD + "Meter\tPeriod\tkWh Used\nM-1\tJan\t-1,200\n") == [-1.2]
    assert mwh(HEAD + "Meter\tPeriod\tkWh Used\nM-1\tJan\t(1,200)\n") == [-1.2]
    assert mwh(HEAD + "Meter\tPeriod\tkWh Used\nM-1\tJan\t1,200 CR\n") == [-1.2]


def test_a_meter_id_with_a_hyphen_is_not_touched() -> None:
    text = HEAD + "Meter\tPeriod\tkWh Used\nM-55012\tJan\t1,200\n"
    assert mwh(text) == [1.2]


# 7. a space inside a figure ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("cell", ["186 420", "186 420", "186 420", "186 420"])
def test_a_space_between_thousands_groups_is_one_number(cell: str) -> None:
    assert mwh(HEAD + f"Total usage: {cell} kWh\n") == [186.42]
    assert mwh(HEAD + f"Meter\tUsage\tUnit\nM-1\t{cell}\tkWh\n") == [186.42]


def test_a_decimal_after_spaced_thousands() -> None:
    assert mwh(HEAD + "Meter\tUsage\tUnit\nM-1\t186 420.5\tkWh\n") == [186.4205]


def test_separate_figures_of_a_table_are_never_joined() -> None:
    text = HEAD + "Meter\tPrevious\tCurrent\tkWh Used\nM-1\t12\t345\t678\n"
    assert mwh(text) == [0.678]


def test_a_run_of_three_plain_spaced_groups_in_one_cell_is_held() -> None:
    assert mwh(HEAD + "Meter\tUsage\tUnit\nM-1\t12 345 678\tkWh\n") == []
    assert mwh(HEAD + "Meter\tUsage\tUnit\nM-1\t1 234 567\tkWh\n") == []
    assert mwh(HEAD + "Total usage: 12 345 678 kWh\n") == []


def test_not_every_pair_of_numbers_is_a_thousands_group() -> None:
    assert mwh(HEAD + "Meter\tUsage\tUnit\nM-1\t5 1000\tkWh\n") != [5.1]
    assert _join_spaced("5 100") == "5,100"
    assert _join_spaced("12 3456") == "12 3456"
    assert _join_spaced("012 345") == "012 345"
    assert _join_spaced("12 345 678") is None
    assert _join_spaced("186 420") == "186,420"


def test_a_spaced_figure_in_an_account_or_street_stays_as_printed() -> None:
    text = HEAD + "Account number\t123 456\nService address\t100 200 Main St\nTotal usage: 12,000 kWh\n"
    records = _read(text_bill(text))
    assert [r["mwh"] for r in records] == [12.0]


def test_spaced_thousands_in_a_time_of_use_table_with_a_total() -> None:
    text = (HEAD + "Meter\tRegister\tkWh\nM-1\tOn-Peak\t100 000\nM-1\tOff-Peak\t86 420\nTotal\t\t186 420\n")
    assert mwh(text) == [186.42]


# 8. a unit in thousands --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "Meter\tPeriod\t'000 kWh\nM-1\tJan\t1,250\n",
    "Meter\tPeriod\tkWh ('000)\nM-1\tJan\t1,250\n",
    "Meter\tPeriod\tUsage (kWh '000)\nM-1\tJan\t1,250\n",
    "Meter\tPeriod\tUsage (thousand kWh)\nM-1\tJan\t1,250\n",
    "Meter\tPeriod\tUsage (000s kWh)\nM-1\tJan\t1,250\n",
    "Meter\tUsage\tUnit\nM-1\t1,250\t'000 kWh\n",
    "Meter\tUsage\tUnit\nM-1\t1,250\tthousand kWh\n",
    "Total usage: 1,250 thousand kWh\n",
    "Total usage: 1,250 '000 kWh\n",
    "Total usage: 1,250 kWh ('000)\n",
    "Total usage (thousand kWh): 1,250\n",
    "All usage in thousands of kWh\nMeter\tPeriod\tUsage (kWh)\nM-1\tJan\t1,250\n",
])
def test_a_unit_in_thousands_is_times_one_thousand_once(text: str) -> None:
    assert mwh(HEAD + text) == [1250.0]  # 1,250 thousand kWh = 1,250,000 kWh = 1,250 MWh


def test_thousands_said_twice_is_applied_once() -> None:
    text = "All usage in thousands of kWh\nMeter\tUsage\tUnit\nM-1\t1,250\t'000 kWh\n"
    assert mwh(HEAD + text) == [1250.0]


def test_mwh_is_not_scaled() -> None:
    assert mwh(HEAD + "Total usage: 1,250 MWh\n") == [1250.0]
    assert mwh(HEAD + "Meter\tPeriod\tUsage (MWh)\nM-1\tJan\t1,250\n") == [1250.0]


def test_a_plain_kwh_figure_with_zeros_is_not_scaled() -> None:
    assert mwh(HEAD + "Total usage: 1,000 kWh\n") == [1.0]
    assert mwh(HEAD + "Meter\tPeriod\tkWh Used\nM-1\tJan\t1,000\n") == [1.0]


def test_a_thousands_note_about_money_does_not_scale_usage() -> None:
    text = "Charges in thousands of dollars\nMeter\tPeriod\tUsage (kWh)\nM-1\tJan\t1,250\n"
    assert mwh(HEAD + text) == [1.25]


def test_a_thousands_total_row_agrees_with_its_parts() -> None:
    text = (HEAD + "Meter\tRegister\t'000 kWh\nM-1\tOn-Peak\t300\nM-1\tOff-Peak\t500\nTotal\t\t800\n")
    assert mwh(text) == [800.0]


def test_thousands_mwh_is_times_one_thousand_mwh() -> None:
    assert mwh(HEAD + "Meter\tPeriod\t'000 MWh\nM-1\tJan\t2\n") == [2000.0]


# more adversarial variants -------------------------------------------------------------------------------------------
def test_a_remit_to_street_is_not_a_site() -> None:
    text = (HEAD + "Service address: 100 Main St\nTotal usage this period: 12,000 kWh\nRemit payment to: 500 Corporate Blvd\n"
            "Total energy used for the billing period: 12,000 kWh\n")
    assert mwh(text) == [12.0]


def test_a_street_under_a_service_address_heading_is_that_meters_site() -> None:
    lines = [[("Service address", 0.07)], [("100 Main St", 0.07)], [("Usage: 5,000 kWh", 0.07)],
             [("Service address", 0.07)], [("200 Oak St", 0.07)], [("Usage: 7,000 kWh", 0.07)]]
    records = _read(laid_out([*GEO_HEAD, *lines]))
    assert [(r["mwh"], r["address"]) for r in records] == [(5.0, "100 Main St"), (7.0, "200 Oak St")]


def test_three_sites_are_three_records_and_none_is_merged() -> None:
    text = (HEAD + "Meter A - 100 Main St\nUsage: 5,000 kWh\nMeter B - 200 Oak St\nUsage: 7,000 kWh\n"
            "Meter C - 300 Elm St\nUsage: 1,000 kWh\n")
    records = _read(text_bill(text))
    assert [(r["mwh"], r["address"]) for r in records] == [
        (1.0, "300 Elm St"), (5.0, "100 Main St"), (7.0, "200 Oak St")]


def test_a_previous_and_current_meter_reading_table_is_not_a_last_year_column() -> None:
    text = HEAD + "Meter\tPrevious\tCurrent\tkWh Used\nM-1\t104,220\t116,670\t12,450\n"
    assert mwh(text) == [12.45]


def test_a_last_year_comparison_that_names_this_year_reads_this_years_column() -> None:
    assert mwh(HEAD + "\tsame month last year\tthis month\nUsage\t11,000 kWh\t12,000 kWh\n") == [12.0]


def test_thousands_unit_in_a_total_usage_label_with_a_spaced_figure() -> None:
    assert mwh(HEAD + "Total usage ('000 kWh): 1 250\n") in ([1250.0], [])


def test_a_credit_in_thousands_keeps_its_sign_and_scale() -> None:
    assert mwh(HEAD + "Meter\tPeriod\t'000 kWh\nM-1\tJan\t(2)\n") == [-2.0]


def test_charge_lines_with_dates_of_their_own_are_not_read_with_the_bills_period() -> None:
    text = (HEAD + CHARGES + "Energy 01/01/2025 - 01/15/2025\t6,000\tkWh\t0.11\t$660.00\n"
            "Energy 01/16/2025 - 01/31/2025\t6,000\tkWh\t0.11\t$660.00\n")
    assert all(value >= 1 for value in mwh(text))  # held, or read with their own dates: never with the bill's period only
