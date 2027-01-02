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
                    "facility": (fields.get("facility_name") or {}).get("normalized_value"),
                    "start": (fields.get("service_period_start") or {}).get("normalized_value"),
                    "end": (fields.get("service_period_end") or {}).get("normalized_value"),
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


def held(text: str) -> bool:
    """Every quantity waits for a person (``unit_ambiguous``)."""

    found = [c["validation_flags"] for c in ElectricityExtractor().extract(text_bill(text), TARGETS, "EV").candidates
             if c["field_name"] == "activity_quantity"]
    return bool(found) and all("unit_ambiguous" in flags for flags in found)


def mwh(text: str) -> list[float]:
    return [r["mwh"] for r in _read(text_bill(text))]


JAN = ("2025-01-01", "2025-01-31")


def full(text: str) -> list[tuple[float, str | None, str | None, str | None, str | None]]:
    """(MWh, facility, address, period start, period end) of each record read from ``text``."""

    return [(r["mwh"], r["facility"], r["address"], r["start"], r["end"]) for r in _read(text_bill(text))]


GEO_HEAD: list[list[tuple[str, float]]] = [[("Valley Power and Light", 0.07)],
                                           [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)]]


def geo(*lines: list[tuple[str, float]]) -> list[float]:
    return [r["mwh"] for r in _read(laid_out([*GEO_HEAD, *lines]))]


# 1. a rate read as the quantity ---------------------------------------------------------------------------------
def test_time_of_use_charge_lines_read_the_quantity_not_the_rate() -> None:
    text = HEAD + CHARGES + "On-peak energy\t5,000\tkWh\t0.50\t$2,500.00\nOff-peak energy\t3,000\tkWh\t0.30\t$900.00\n"
    assert mwh(text) == [3.0, 5.0]
    assert {(r[3], r[4]) for r in full(text)} == {JAN}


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
    assert full(HEAD + "Total usage: 12,000 kWh\n") == [(12.0, None, None, *JAN)]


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
    assert {(r["start"], r["end"]) for r in records} == {JAN}


def test_service_address_lines_above_each_meter() -> None:
    text = (HEAD + "Service address: 100 Main St\nMeter A\nUsage: 5,000 kWh\nService address: 200 Oak St\nMeter B\n"
            "Usage: 7,000 kWh\n")
    records = _read(text_bill(text))
    assert [(r["mwh"], r["address"]) for r in records] == [(5.0, "100 Main St"), (7.0, "200 Oak St")]
    assert {(r["start"], r["end"]) for r in records} == {JAN}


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
])
def test_a_unit_in_thousands_is_times_one_thousand_once(text: str) -> None:
    assert mwh(HEAD + text) == [1250.0]  # 1,250 thousand kWh = 1,250,000 kWh = 1,250 MWh


def test_thousands_said_twice_is_applied_once() -> None:
    text = "All usage in thousands of kWh\nMeter\tUsage\tUnit\nM-1\t1,250\t'000 kWh\n"
    assert mwh(HEAD + text) == [1250.0] and not held(HEAD + text)


def test_thousands_said_only_in_a_note_is_applied_once_and_waits_for_a_person() -> None:
    text = "All usage in thousands of kWh\nMeter\tPeriod\tUsage (kWh)\nM-1\tJan\t1,250\n"
    assert mwh(HEAD + text) == [1250.0] and held(HEAD + text)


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


# --- 10 Dec review of 444c5491: each input below was read wrongly; the assertions are the correct outcome ---------
SITES = "Service address: 100 Main St\nUsage: 5,000 kWh\nService address: 200 Oak St\nUsage: 7,000 kWh\n"


# 1. the bill's one facility is not the facility of records at different addresses
def test_a_bill_level_facility_is_not_attached_to_records_at_different_sites() -> None:
    text = HEAD + "Customer: Acme Corp\nFacility: North Plant\n" + SITES
    assert full(text) == [(5.0, None, "100 Main St", *JAN), (7.0, None, "200 Oak St", *JAN)]


def test_a_facility_still_goes_with_a_single_site() -> None:
    text = HEAD + "Facility: North Plant\nService address: 100 Main St\nUsage: 5,000 kWh\n"
    assert [(r[0], r[1]) for r in full(text)] == [(5.0, "North Plant")]


# 2. one site or meter is one record, however its street is spelled
@pytest.mark.parametrize("text", [
    "Meter A - 100 Main St\nUsage: 5,000 kWh\nMeter A - 100 Main Street\nUsage: 5,000 kWh\n",
    "Service address: 100 Main St\nUsage: 5,000 kWh\nService address: 100 Main Street\nUsage: 5,000 kWh\n",
    "Service address: 100 N Main St.\nUsage: 5,000 kWh\nService address: 100 North Main Street\nUsage: 5,000 kWh\n",
    "Service address: 100 Park Ave\nUsage: 5,000 kWh\nService address: 100 Park Avenue\nUsage: 5,000 kWh\n",
])
def test_the_same_site_spelled_two_ways_is_one_record(text: str) -> None:
    out = full(HEAD + text)
    assert len(out) == 1 and out[0][0] == 5.0 and (out[0][3], out[0][4]) == JAN


def test_the_same_site_with_different_figures_is_held() -> None:
    assert mwh(HEAD + "Service address: 100 Main St\nUsage: 5,000 kWh\nService address: 100 Main Street\nUsage: 7,000 kWh\n") == []
    assert mwh(HEAD + "Meter A - 100 Main St\nUsage: 5,000 kWh\nMeter A - 100 Main Street\nUsage: 7,000 kWh\n") == []


def test_one_meter_id_at_two_addresses_is_held() -> None:
    assert mwh(HEAD + "Meter A - 100 Main St\nUsage: 5,000 kWh\nMeter A - 200 Oak St\nUsage: 7,000 kWh\n") == []


def test_two_meters_at_one_site_with_their_own_readings_are_two_records() -> None:
    text = HEAD + "Meter A - 100 Main St\nUsage: 5,000 kWh\nMeter B - 100 Main Street\nUsage: 7,000 kWh\n"
    assert [r[0] for r in full(text)] == [5.0, 7.0]


def test_two_meters_at_one_site_with_equal_readings_are_held() -> None:
    assert mwh(HEAD + "Meter A - 100 Main St\nUsage: 5,000 kWh\nMeter B - 100 Main Street\nUsage: 5,000 kWh\n") == []


# 3. a thousands note speaks for the table under it, in its own unit, never for readings
def test_a_note_about_meter_readings_does_not_scale_the_usage_column() -> None:
    text = "Meter readings in thousands of kWh\nMeter\tPrevious\tCurrent\tkWh Used\nM-1\t1,000\t1,250\t250,000\n"
    assert mwh(text) == [250.0]


def test_a_kvarh_note_does_not_scale_kwh() -> None:
    assert mwh("Reactive energy in '000 kVArh\nMeter\tPeriod\tkWh Used\nM-1\tJan\t12,000\n") == [12.0]
    assert not held("Reactive energy in '000 kVArh\nMeter\tPeriod\tkWh Used\nM-1\tJan\t12,000\n")


def test_a_note_above_another_table_does_not_scale_this_one() -> None:
    text = ("Annual consumption history in thousands of kWh\nYear\tUsage\n2023\t140\n2024\t141\n"
            "Meter\tPeriod\tkWh Used\nM-1\tJan\t12,000\n")
    assert mwh(text) == [12.0]


def test_a_total_line_under_a_history_table_is_not_scaled_by_its_note() -> None:
    text = "Annual consumption history in thousands of kWh\nYear\tUsage\n2023\t140\n2024\t141\nTotal usage: 12,000 kWh\n"
    assert mwh(HEAD + text) == [12.0]


def test_a_kwh_note_does_not_scale_a_figure_in_mwh() -> None:
    assert mwh("Consumption in '000 kWh\nTotal usage: 1,250 MWh\n") == [1250.0]


def test_a_note_still_scales_the_table_directly_under_it_and_is_never_silent() -> None:
    for text in ("Consumption in '000 kWh\nMeter\tPeriod\tkWh Used\nM-1\tJan\t12\n",
                 "Consumption in '000 kWh\n" + HEAD + "Meter\tPeriod\tkWh Used\nM-1\tJan\t12\n"):
        assert mwh(text) == [12.0] and held(text)


# 4. a charge line of another period is not read with this bill's period
def _charges(*lines: str) -> str:
    return HEAD + CHARGES + "".join(f"{line}\t0.10\t$1.00\n" for line in lines)


def test_a_december_line_on_a_january_bill_is_not_dated_january() -> None:
    out = full(_charges("December energy\t5,000\tkWh", "January energy\t7,000\tkWh"))
    assert out == [(7.0, None, None, *JAN)]


def test_a_prior_period_adjustment_is_not_a_second_january_record() -> None:
    out = full(_charges("Energy charge\t12,000\tkWh", "Prior period adjustment\t3,000\tkWh"))
    assert out == [(12.0, None, None, *JAN)]


def test_a_reversal_and_a_rebill_of_december_are_not_january_records() -> None:
    out = full(_charges("Reverse estimated Dec usage\t-8,000\tkWh", "Actual Dec usage\t9,000\tkWh",
                        "Jan energy\t12,000\tkWh"))
    assert out == [(12.0, None, None, *JAN)]


def test_equal_december_and_january_lines_are_never_merged_into_one_record() -> None:
    out = full(_charges("December energy\t6,000\tkWh", "January energy\t6,000\tkWh"))
    assert out in ([], [(6.0, None, None, *JAN)])  # held, or only the January line: never a December line as January
    out = full(_charges("January energy\t6,000\tkWh", "December energy\t6,000\tkWh"))
    assert out in ([], [(6.0, None, None, *JAN)])


def test_every_month_line_of_a_bill_that_spans_two_months_is_held() -> None:
    text = ("Valley Power and Light\nService period\tDec 15, 2024 to Jan 14, 2025\n" + CHARGES
            + "December energy\t5,000\tkWh\t0.1\t$1\nJanuary energy\t7,000\tkWh\t0.1\t$1\n")
    assert mwh(text) == []


def test_a_reversal_with_no_month_leaves_the_lines_unclear_and_is_held() -> None:
    out = full(_charges("Reverse estimated usage\t-8,000\tkWh", "Actual usage\t9,000\tkWh", "Energy\t12,000\tkWh"))
    assert out == []


def test_an_estimated_energy_line_of_this_bill_is_still_read() -> None:
    assert full(_charges("Estimated energy\t12,000\tkWh")) == [(12.0, None, None, *JAN)]


def test_a_prior_period_line_beside_peak_lines_leaves_the_peak_lines() -> None:
    out = full(_charges("On-peak energy\t5,000\tkWh", "Off-peak energy\t3,000\tkWh", "Prior period adjustment\t1,000\tkWh"))
    assert out == [(3.0, None, None, *JAN), (5.0, None, None, *JAN)]


def test_on_and_off_peak_charge_lines_are_still_both_read_with_the_period() -> None:
    out = full(_charges("On-peak energy\t5,000\tkWh", "Off-peak energy\t3,000\tkWh"))
    assert out == [(3.0, None, None, *JAN), (5.0, None, None, *JAN)]


# 5. each site's record takes the period printed in its own block
def test_each_site_takes_its_own_period() -> None:
    text = ("Valley Power and Light\nService address: 100 Main St\nService period: Jan 01, 2025 to Jan 31, 2025\n"
            "Usage: 5,000 kWh\nService address: 200 Oak St\nService period: Feb 03, 2025 to Mar 04, 2025\n"
            "Usage: 7,000 kWh\n")
    assert full(text) == [(5.0, None, "100 Main St", "2025-01-01", "2025-01-31"),
                          (7.0, None, "200 Oak St", "2025-02-03", "2025-03-04")]


def test_each_meter_takes_the_billing_period_printed_under_it() -> None:
    text = ("Valley Power and Light\nMeter A - 100 Main St\nBilling period: 12/05/2024 - 01/06/2025\nUsage: 5,000 kWh\n"
            "Meter B - 200 Oak St\nBilling period: 12/20/2024 - 01/21/2025\nUsage: 7,000 kWh\n")
    assert full(text) == [(5.0, None, "100 Main St", "2024-12-05", "2025-01-06"),
                          (7.0, None, "200 Oak St", "2024-12-20", "2025-01-21")]


def test_sites_where_only_one_prints_a_period_that_is_not_the_bills_are_held() -> None:
    text = ("Valley Power and Light\nService address: 100 Main St\nService period: Jan 01, 2025 to Jan 31, 2025\n"
            "Usage: 5,000 kWh\nService address: 200 Oak St\nUsage: 7,000 kWh\n")
    assert mwh(text) == []
    text = HEAD + ("Service address: 100 Main St\nService period: Feb 01, 2025 to Feb 28, 2025\nUsage: 5,000 kWh\n"
                   "Service address: 200 Oak St\nUsage: 7,000 kWh\n")
    assert mwh(text) == []


def test_the_last_sites_address_repeated_under_its_usage_is_not_an_ambiguity() -> None:
    text = HEAD + SITES + "Service address: 200 Oak St\nUsage same month last year: 6,500 kWh\n"
    assert full(text) == [(5.0, None, "100 Main St", *JAN), (7.0, None, "200 Oak St", *JAN)]


def test_sites_with_no_period_of_their_own_keep_the_bills_period() -> None:
    assert full(HEAD + SITES) == [(5.0, None, "100 Main St", *JAN), (7.0, None, "200 Oak St", *JAN)]


# 6. a "this period" label does not outrank a heading that names another period
def test_the_last_year_block_is_not_read_when_it_says_usage_this_billing_period() -> None:
    text = HEAD + ("Last year\nUsage this billing period: 11,000 kWh\nDays in billing period: 31\nThis year\n"
                   "Usage this billing period: 12,000 kWh\n")
    assert full(text) == [(12.0, None, None, *JAN)]


def test_a_same_period_last_year_line_is_not_the_usage_even_when_it_says_this_period() -> None:
    text = HEAD + "Same period last year\nUsage this period: 11,000 kWh\nTotal usage: 12,000 kWh\n"
    assert full(text) == [(12.0, None, None, *JAN)]


def test_a_last_year_block_alone_is_held() -> None:
    assert mwh(HEAD + "Last year\nUsage this billing period: 11,000 kWh\n") == []


# 7. an address under the usage line, with others over the lines, is not placed
def test_an_address_after_the_last_usage_line_holds_the_bill() -> None:
    text = HEAD + ("Service address: 999 HQ Rd\nUsage: 5,000 kWh\nService address: 100 Main St\nUsage: 7,000 kWh\n"
                   "Service address: 200 Oak St\n")
    assert mwh(text) == []


# 8. a figure given as "x 1000"
def test_a_kwh_figure_times_1000_is_scaled() -> None:
    assert full(HEAD + "Total usage: 1,250 kWh x 1000\n") == [(1250.0, None, None, *JAN)]
    assert full(HEAD + "Meter\tPeriod\tkWh x 1000\nM-1\tJan\t12\n") == [(12.0, None, None, *JAN)]
    note = "Usage figures are kWh x 1000\nMeter\tPeriod\tkWh Used\nM-1\tJan\t12\n"
    assert mwh(note) == [12.0] and held(note)


# --- round 2 (re-review of 492bf8df) -----------------------------------------------------------------------------
def pages_bill(*pages: str) -> dict[str, Any]:
    return {"document_id": "D", "pages": [{"page_number": i + 1, "text": text} for i, text in enumerate(pages)],
            "text_blocks": [{"block_id": f"b{i}", "page_number": i + 1, "text": text, "confidence": None,
                             "bounding_box": None, "source_reference_id": None} for i, text in enumerate(pages)],
            "tables": [], "key_value_pairs": [], "source_references": []}


def pages(*texts: str) -> list[float]:
    return [r["mwh"] for r in _read(pages_bill(*texts))]


def halt_message(text: str) -> str:
    outcome = ElectricityExtractor().extract(text_bill(text), TARGETS, "EV")
    assert outcome.halt_reason is not None
    return str(outcome.halt_reason["message"])


# H1: riders and adjustments of this bill are not another period's
@pytest.mark.parametrize("lines", [
    ("Energy charge\t12,000\tkWh", "Fuel cost adjustment\t12,000\tkWh"),
    ("Energy charge\t12,000\tkWh", "Power cost adjustment\t12,000\tkWh", "Storm recovery\t12,000\tkWh"),
    ("Energy charge\t12,000\tkWh", "Corrective maintenance surcharge\t12,000\tkWh"),
    ("Energy charge\t12,000\tkWh", "2023 rate case rider\t12,000\tkWh"),
    ("Energy charge (Winter Oct-May)\t12,000\tkWh",),
    ("Energy (2024 tariff)\t12,000\tkWh",),
    ("Energy charge - Marketing\t12,000\tkWh",),
    ("Energy\t12,000\tkWh", "Annual true-up\t3,000\tkWh"),
    ("Energy\t12,000\tkWh", "Annual true-up\t12,000\tkWh"),
    ("Energy\t12,000\tkWh", "Late payment charge\t0\tkWh"),
])
def test_riders_and_adjustments_of_this_bill_still_read(lines: tuple[str, ...]) -> None:
    assert full(_charges(*lines)) == [(12.0, None, None, *JAN)]


@pytest.mark.parametrize("lines", [
    ("Energy 12/2024\t6,000\tkWh", "Energy 01/2025\t7,000\tkWh"),
    ("Dec. energy\t6,000\tkWh", "Jan. energy\t7,000\tkWh"),
    ("Energy Dec\t6,000\tkWh", "Energy Jan\t7,000\tkWh"),
])
def test_a_line_whose_subject_is_another_month_is_left_out(lines: tuple[str, ...]) -> None:
    assert full(_charges(*lines)) == [(7.0, None, None, *JAN)]


def test_a_line_with_a_date_range_of_another_month_is_left_out() -> None:
    assert full(_charges("Energy 12/01-12/31\t6,000\tkWh", "Energy 01/01-01/31\t7,000\tkWh")) == [(7.0, None, None, *JAN)]


def test_a_held_electricity_bill_says_why_not_that_it_has_no_electricity() -> None:
    message = halt_message(_charges("December energy\t6,000\tkWh", "January energy\t6,000\tkWh"))
    assert "another period" in message and "No electricity quantity" not in message


# H2: a rate's "x 1000" never scales the kWh
@pytest.mark.parametrize("text", [
    "Total usage: 12,000 kWh at $/kWh x 1000 = 0.12\n",
    "Description\tkWh\tRate per kWh x 1000\tAmount\nEnergy\t12,000\t120.00\t$1,440.00\n",
    "Description\tQuantity\tUnit\tRate ($/kWh x 1000)\tAmount\nEnergy\t12,000\tkWh\t120.00\t$1,440.00\n",
    "Prices per kWh x 1000\nMeter\tPeriod\tkWh Used\nM-1\tJan\t12,000\n",
    "Usage: 12,000 kWh (12 blocks of kWh x 1000)\n",
])
def test_a_rates_x_1000_does_not_scale_the_usage(text: str) -> None:
    assert mwh(HEAD + text) == [12.0]


def test_x_1000_in_brackets_after_the_unit_scales() -> None:
    assert mwh(HEAD + "Total usage: 1,250 kWh (x1,000)\n") == [1250.0]
    assert mwh(HEAD + "Meter\tPeriod\tkWh (x1,000)\nM-1\tJan\t1,250\n") == [1250.0]


# H3 / H5 / M4: several sites are read only in the clean layouts
def test_a_period_printed_above_each_address_holds() -> None:
    text = ("Valley Power and Light\nService period: Dec 01, 2024 to Dec 31, 2024\nService address: 100 Main St\n"
            "Usage: 5,000 kWh\nService period: Jan 01, 2025 to Jan 31, 2025\nService address: 200 Oak St\n"
            "Usage: 7,000 kWh\nBilling period: Jan 01, 2025 to Jan 31, 2025\n")
    assert mwh(text) == []
    assert "several sites, layout not clear" in halt_message(text)


def test_three_sites_with_a_period_above_each_hold() -> None:
    text = ("Valley Power and Light\nService period: Dec 01, 2024 to Dec 31, 2024\nService address: 100 Main St\n"
            "Usage: 5,000 kWh\nService period: Jan 01, 2025 to Jan 31, 2025\nService address: 200 Oak St\n"
            "Usage: 7,000 kWh\nService period: Feb 01, 2025 to Feb 28, 2025\nService address: 300 Elm St\n"
            "Usage: 9,000 kWh\nTotal: 21,000 kWh\nStatement period: Feb 01, 2025 to Feb 28, 2025\n")
    assert mwh(text) == []


def test_an_address_far_below_the_last_usage_holds() -> None:
    text = HEAD + ("Service address: 999 HQ Rd\nUsage: 5,000 kWh\nService address: 100 Main St\nUsage: 7,000 kWh\n"
                   "Charges\nEnergy charge $500\nDelivery $200\nTaxes $30\nTotal $730\nPay by Feb 20\n"
                   "Service address: 200 Oak St\n")
    assert mwh(text) == []


def test_addresses_under_each_usage_line_hold() -> None:
    assert mwh(HEAD + "Usage: 5,000 kWh\nService address: 100 Main St\nUsage: 7,000 kWh\nService address: 200 Oak St\n") == []
    assert mwh(HEAD + "Usage: 5,000 kWh\nMeter A - 100 Main St\nUsage: 7,000 kWh\nMeter B - 200 Oak St\n") == []


def test_a_site_block_split_across_pages_holds() -> None:
    first = HEAD + "Service address: 100 Main St\nUsage: 5,000 kWh\nService address: 200 Oak St\n"
    assert pages(first, "Meter B\nUsage: 7,000 kWh\n") == []
    one = HEAD + "Service address: 100 Main St\nUsage: 5,000 kWh\n"
    assert pages(one, "Service address: 200 Oak St\nService period: Feb 01, 2025 to Feb 28, 2025\nUsage: 7,000 kWh\n") == []


def test_a_site_with_no_usage_line_holds() -> None:
    assert mwh(HEAD + "Service address: 100 Main St\nService address: 200 Oak St\nUsage: 7,000 kWh\nUsage: 5,000 kWh\n") == []


def test_a_period_printed_below_each_usage_holds() -> None:
    text = ("Valley Power and Light\nService address: 100 Main St\nUsage: 5,000 kWh\n"
            "Service period: Jan 01, 2025 to Jan 31, 2025\nService address: 200 Oak St\nUsage: 7,000 kWh\n"
            "Service period: Feb 01, 2025 to Feb 28, 2025\n")
    assert mwh(text) == []


def test_a_bill_period_printed_only_at_the_bottom_of_several_sites_holds() -> None:
    assert mwh("Valley Power and Light\n" + SITES + "Service period: Jan 01, 2025 to Jan 31, 2025\n") == []


def test_the_last_sites_address_repeated_at_the_end_is_not_an_ambiguity_even_far_down() -> None:
    text = HEAD + SITES + "Charges\nEnergy charge $500\nDelivery $200\nTaxes $30\nTotal $730\nPay by Feb 20\nService address: 200 Oak Street\n"
    assert full(text) == [(5.0, None, "100 Main St", *JAN), (7.0, None, "200 Oak St", *JAN)]


def test_a_second_page_of_sites_in_the_clean_layout_is_read() -> None:
    out = _read(pages_bill(HEAD + "Facility: North Plant\nService address: 100 Main St\nUsage: 5,000 kWh\n",
                           "Service address: 200 Oak St\nUsage: 7,000 kWh\n"))
    assert [(r["mwh"], r["address"], r["facility"], r["start"], r["end"]) for r in out] == [
        (5.0, "100 Main St", None, *JAN), (7.0, "200 Oak St", None, *JAN)]


# H4: an other-period heading opens a block
@pytest.mark.parametrize("text", [
    "Last year\nPeriod: Jan 2024\nUsage this period: 11,000 kWh\nThis year\nUsage this period: 12,000 kWh\n",
    "Last year (Jan 2024)\nUsage this period: 11,000 kWh\nThis year (Jan 2025)\nUsage this period: 12,000 kWh\n",
    "Last year:\nUsage this period: 11,000 kWh\nTotal usage: 12,000 kWh\n",
    "Same month last year\nUsage this period: 11,000 kWh\nTotal usage: 12,000 kWh\n",
    "Current period\nUsage this period: 12,000 kWh\nPrevious period\nUsage this period: 11,000 kWh\n",
    "This year\nUsage this period: 12,000 kWh\nLast year\nUsage this period: 11,000 kWh\n",
])
def test_an_other_period_heading_excludes_its_block_even_for_a_this_period_label(text: str) -> None:
    assert full(HEAD + text) == [(12.0, None, None, *JAN)]


@pytest.mark.parametrize("text", [
    "Previous year\nUsage this period: 11,000 kWh\n",
    "Last year\nPeriod: Jan 2024\nUsage this period: 11,000 kWh\n",
])
def test_an_other_period_block_alone_is_held(text: str) -> None:
    assert mwh(HEAD + text) == []


# M1: one site in two periods with equal figures is not one record
def test_the_same_meter_in_two_periods_with_equal_figures_holds() -> None:
    text = ("Valley Power and Light\nMeter A - 100 Main St\nService period: Dec 01, 2024 to Dec 31, 2024\n"
            "Usage: 5,000 kWh\nMeter A - 100 Main St\nService period: Jan 01, 2025 to Jan 31, 2025\nUsage: 5,000 kWh\n")
    assert mwh(text) == []
    text = text.replace("Meter A - 100 Main St\nService period: Jan", "Meter A - 100 Main Street\nService period: Jan")
    assert mwh(text) == []


# M2: the site key
@pytest.mark.parametrize("a,b", [
    ("100 Main St, Springfield, IL 62701", "100 Main St, Springfield IL"),
    ("100 Main St #2", "100 Main St Suite 2"),
    ("100 Main St Unit 2", "100 Main Street Ste 2"),
    ("100 Main St Apt 2", "100 Main St #2"),
    ("100 5th Ave", "100 Fifth Avenue"),
])
def test_the_same_address_written_two_ways_is_one_record(a: str, b: str) -> None:
    out = full(HEAD + f"Service address: {a}\nUsage: 5,000 kWh\nService address: {b}\nUsage: 5,000 kWh\n")
    assert len(out) == 1 and out[0][0] == 5.0 and out[0][3:] == JAN


def test_a_different_unit_is_a_different_site() -> None:
    text = HEAD + "Service address: 100 Main St Suite 2\nUsage: 5,000 kWh\nService address: 100 Main St Suite 3\nUsage: 7,000 kWh\n"
    assert [r[0] for r in full(text)] == [5.0, 7.0]


# a fee row is never a zero record
def test_a_late_payment_row_never_makes_a_zero_record() -> None:
    assert full(_charges("Energy\t12,000\tkWh", "Late payment charge\t0\tkWh")) == [(12.0, None, None, *JAN)]


# --- round 3 (re-review of 959e1d79) -----------------------------------------------------------------------------
H = ("Valley Power and Light\nService address: 100 Main St, Springfield, IL 62701\n"
     "Service period\tJan 01, 2025 to Jan 31, 2025\n")
ADDR = "100 Main St, Springfield, IL 62701"
HELD_MESSAGE = "held for a reviewer"


def _one(text: str) -> list[tuple[float, str | None, str | None, str | None, str | None]]:
    return full(text)


# H1: the same site written with and without commas is one record
@pytest.mark.parametrize("first,second", [
    ("100 Main St Springfield IL 62701", "100 Main St, Springfield, IL 62701"),
    ("100 Main St, Suite 100, Springfield, IL 62701", "100 Main St, Springfield, IL 62701"),
    ("100 Main St, Springfield", "100 Main St"),
    ("100 Main Street", "100 Main St"),
    ("Acme Plant, 100 Main St, Springfield, IL", "100 Main St, Springfield, IL"),
    ("100 Main St, Springfield, IL 62701-1234", "100 Main St, Springfield, IL 62701"),
])
def test_one_site_on_two_pages_is_one_record(first: str, second: str) -> None:
    head = "Valley Power and Light\nService period\tJan 01, 2025 to Jan 31, 2025\n"
    out = _read(pages_bill(head + f"Service address: {first}\nTotal usage: 12,000 kWh\n",
                           f"Detail\nService address: {second}\nTotal usage: 12,000 kWh\n"))
    assert [(r["mwh"], r["start"], r["end"]) for r in out] == [(12.0, *JAN)]


def test_one_site_twice_on_one_page_is_one_record() -> None:
    text = (HEAD + "Service address: 100 Main St Springfield IL 62701\nTotal usage: 12,000 kWh\n"
            "Service address: 100 Main St, Springfield, IL 62701\nEnergy used: 12,000 kWh\n")
    assert [r[0] for r in full(text)] == [12.0]


def test_the_same_street_with_different_figures_is_held() -> None:
    text = (HEAD + "Service address: 100 Main St, Springfield, IL 62701\nTotal usage: 12,000 kWh\n"
            "Service address: 100 Main St, Chicago, IL 60601\nTotal usage: 8,000 kWh\n")
    assert mwh(text) == []
    assert "several sites, layout not clear" in halt_message(text)


# H2: lines above a usage line that are not a heading never drop it
@pytest.mark.parametrize("above", [
    "Previous reading: 1,000\nPresent reading: 13,000\nUsage: 12,000 kWh\n",
    "Previous reading 1,000\nPresent reading 13,000\nUsage 12,000 kWh\n",
    "Previous reading 1,000\nPresent reading 13,000\nkWh used 12,000\n",
    "Previous reading 1,000\nPresent reading 13,000\nTotal kWh 12,000\n",
    "Previous reading 1,000\nPresent reading 13,000\nUsage: 12,000 kWh\n",
    "Previous balance $120.00\nPayment received -$120.00\nTotal usage: 12,000 kWh\n",
    "Average temperature 45 F\nTotal usage: 12,000 kWh\n",
    "Prior read date 12/31/2024\nCurrent read date 01/31/2025\nTotal usage: 12,000 kWh\n",
    "Days in period 31\nRate schedule GS-1 (2025 tariff year)\nTotal usage: 12,000 kWh\n",
    "Thank you for your payment last month\nTotal usage: 12,000 kWh\n",
])
def test_lines_above_a_usage_line_that_are_not_a_heading_do_not_drop_it(above: str) -> None:
    assert _one(H + above) == [(12.0, None, ADDR, *JAN)]


def test_an_other_period_heading_alone_is_held_with_the_reviewer_message() -> None:
    for text in ("Last year (Jan 2024)\nPeriod: Jan 2024\nTotal usage: 11,000 kWh\n", "Last year\nTotal usage: 12,000 kWh\n"):
        assert mwh(H + text) == []
        assert HELD_MESSAGE in halt_message(H + text)


# H3: one usage per site and period
@pytest.mark.parametrize("lines", [
    ("Energy charge (estimated)\t12,000\tkWh", "Adjustment to actual\t11,500\tkWh"),
    ("Energy charge\t12,000\tkWh", "Corrected usage\t10,000\tkWh"),
    ("Energy charge\t12,000\tkWh", "Correction to meter reading\t2,000\tkWh"),
    ("Energy charge\t12,000\tkWh", "Billing adjustment\t-2,000\tkWh"),
    ("Energy charge\t12,000\tkWh", "Transmission\t11,800\tkWh"),
    ("Fuel adjustment\t11,800\tkWh", "Energy charge\t12,000\tkWh"),
    ("Energy charge\t12,000\tkWh", "Reversal of estimated usage\t-10,000\tkWh", "Actual usage\t11,000\tkWh"),
])
def test_charge_lines_that_disagree_on_usage_are_held_never_two_records(lines: tuple[str, ...]) -> None:
    text = H + CHARGES + "".join(f"{line}\t0.10\t$1.00\n" for line in lines)
    assert mwh(text) == []
    assert "charge lines disagree on usage" in halt_message(text) or "another period" in halt_message(text)


@pytest.mark.parametrize("lines", [
    ("Energy charge\t12,000\tkWh", "Fuel adjustment\t12,000\tkWh"),
    ("Energy\t12,000\tkWh", "Annual true-up\t12,000\tkWh"),
    ("Delivery\t12,000\tkWh", "Supply\t12,000\tkWh"),
])
def test_equal_figures_on_several_charge_lines_are_one_usage(lines: tuple[str, ...]) -> None:
    text = H + CHARGES + "".join(f"{line}\t0.10\t$1.00\n" for line in lines)
    assert [r[0] for r in full(text)] == [12.0]


def test_peak_parts_are_still_several_records() -> None:
    text = H + CHARGES + "On-peak energy\t5,000\tkWh\t0.1\t$1\nOff-peak energy\t7,000\tkWh\t0.1\t$1\n"
    assert [r[0] for r in full(text)] == [5.0, 7.0]


# M1: a priced "x 1000" next to a quantity is not read
def test_a_quantity_followed_by_x_1000_and_a_price_is_held() -> None:
    priced = H + "Total usage: 12 kWh x 1000 at $0.11\n"
    assert mwh(priced) == [0.012] and held(priced)
    assert mwh(H + "Total usage: 12 kWh x 1000\n") == [12.0]


# M2: a date range of the bill's own period is this period
@pytest.mark.parametrize("line", ["Energy Dec 15 - Jan 14", "Energy charge 12/15-01/14", "Energy charge"])
def test_a_charge_line_that_repeats_the_bills_two_month_dates_reads(line: str) -> None:
    text = ("Valley Power and Light\nService period\tDec 15, 2024 to Jan 14, 2025\n" + CHARGES
            + f"{line}\t12,000\tkWh\t0.11\t$1,320.00\n")
    assert full(text) == [(12.0, None, None, "2024-12-15", "2025-01-14")]


@pytest.mark.parametrize("line", ["Energy charge 01/01-01/31", "Energy charge Jan 1-31"])
def test_a_charge_line_that_repeats_the_bills_own_dates_reads(line: str) -> None:
    assert full(_charges(f"{line}\t12,000\tkWh")) == [(12.0, None, None, *JAN)]


# LOW: meter-reading words in a charge description are not another period
def test_meter_reading_words_in_a_charge_description_are_not_another_period() -> None:
    assert full(_charges("Energy charge (previous read 1,000, present read 13,000)\t12,000\tkWh")) == [
        (12.0, None, None, *JAN)]


# 10. review of PR 600 (15 Dec): one site written two ways, same street different part, plain runs, other periods ------
def _sites(*lines: str) -> list[float]:
    return [m for m, *_ in full(HEAD + "\n".join(lines) + "\n")]


@pytest.mark.parametrize("first, second", [
    ("100 Main", "100 Main St"),
    ("100 Broadway", "100 Broadway New York NY 10001"),
    ("100 Route 9", "100 Route 9 Springfield NJ 07081"),
    ("100 Highway 9", "100 Highway 9 Freehold"),
])
def test_one_site_written_two_ways_is_one_record(first: str, second: str) -> None:
    assert _sites(f"Service address: {first}", "Usage: 5,000 kWh",
                  f"Service address: {second}", "Usage: 5,000 kWh") == [5.0]


def test_summary_and_detail_of_one_site_are_one_record() -> None:
    assert _sites("Service address: 100 Main", "Total usage: 5,000 kWh",
                  "Service address: 100 Main St, Springfield IL", "Usage this period: 5,000 kWh") == [5.0]


@pytest.mark.parametrize("first, second", [
    ("100 Main St, Bldg A", "100 Main St, Bldg B"),
    ("100 Main St, Floor 2", "100 Main St, Floor 3"),
    ("100 Main St N", "100 Main St S"),
    ("100 County Road 5", "100 County Road 7"),
])
def test_same_street_different_part_with_equal_figures_is_two_records(first: str, second: str) -> None:
    assert _sites(f"Service address: {first}", "Usage: 5,000 kWh",
                  f"Service address: {second}", "Usage: 5,000 kWh") == [5.0, 5.0]


@pytest.mark.parametrize("line", [
    "kWh Used\t12 345 678", "Total kWh 12 345 678", "Total kWh: 12 345 678", "kWh delivered: 12 345 678",
    "Meter\tUsage\nM-1\t12 345 678 kWh",
])
def test_three_plain_spaced_groups_are_held_on_every_path(line: str) -> None:
    assert mwh(HEAD + line + "\n") == []


def test_two_different_usage_lines_without_sites_are_held() -> None:
    assert mwh(HEAD + "Total usage: 5,000 kWh\nTotal usage: 7,000 kWh\n") == []


@pytest.mark.parametrize("heading", [
    "12 Month Usage History", "Usage over the past 12 months", "Annual Usage Summary", "Same month a year ago"])
def test_other_period_headings_over_a_total_are_not_this_bill(heading: str) -> None:
    assert mwh(HEAD + f"{heading}\nTotal usage: 60,000 kWh\n") == []


def test_one_street_name_in_two_cities_is_never_silently_one_record() -> None:
    assert _sites("Service address: 100 Main St, Springfield IL", "Usage: 5,000 kWh",
                  "Service address: 100 Main St, Dayton OH", "Usage: 5,000 kWh") != [5.0]


@pytest.mark.parametrize("heading", [
    "Compared with last year", "Compared to same month last year", "Compared with last year (Jan 2024)"])
def test_a_plain_total_under_a_compared_with_heading_is_held(heading: str) -> None:
    assert mwh(HEAD + f"{heading}\nTotal usage: 9,000 kWh\n") == []
    assert mwh(HEAD + f"{heading}\nUsage: 9,000 kWh\n") == []


@pytest.mark.parametrize("first, second", [
    ("100 Oak", "100 Oak Ridge Rd"), ("100 Main St", "100 Main St Ext"), ("100 Broadway", "100 Broadway E")])
def test_a_shorter_address_that_is_a_prefix_of_another_street_is_held(first: str, second: str) -> None:
    assert _sites(f"Service address: {first}", "Usage: 5,000 kWh",
                  f"Service address: {second}", "Usage: 5,000 kWh") == []


@pytest.mark.parametrize("first, second", [
    ("100 Main St, Bldg A", "100 Main St, Building A"), ("1st Ave", "First Avenue"),
    ("100 Broadway", "100 Broadway New York NY 10001"), ("100 Highway 9", "100 Highway 9 Freehold")])
def test_verified_merges_still_merge(first: str, second: str) -> None:
    assert _sites(f"Service address: {first}", "Usage: 5,000 kWh",
                  f"Service address: {second}", "Usage: 5,000 kWh") == [5.0]


@pytest.mark.parametrize("body", [
    "kWh Used\t12 345 678\n", "Total kWh: 12 345 678\n", "Meter\tUsage\tUnit\nM-1\t12 345 678\tkWh\n",
    "Total usage: 12 345 678 kWh\n", "Meter\tUsage\nM-1\t12 345 678 kWh\n"])
def test_a_plain_spaced_run_is_held_with_a_plain_reason(body: str) -> None:
    outcome = ElectricityExtractor().extract(text_bill(HEAD + body), TARGETS, "EV")
    assert outcome.records == 0
    assert outcome.halt_reason is not None and "plain spaces" in outcome.halt_reason["message"]
