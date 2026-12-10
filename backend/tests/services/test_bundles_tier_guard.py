"""MVP-439: utility bills and bundled PDFs.

- a labelled total-usage line ("Total usage this period: 272,759 kWh") is the electricity bill's quantity;
- a bundle whose statements print their period in a Meter / From / To table is cut on those periods;
- a tier or season word in a charges table keeps a repeated line only when it names a different block than the line it
  repeats (delivery + supply of the same block are one usage).

Laid-out pages (cells with positions, page by page) as the PDF reader gives them; plain text for the charges tables.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import electricity_extractor as elec
from backend.app.services import stationary_combustion_extractor as gas
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.statement_segments import split_statements

Line = list[tuple[str, float]]  # (text, left) cells of one visual row


def _page(page: int, lines: list[Line]) -> list[dict[str, Any]]:
    blocks = []
    for n, cells in enumerate(lines):
        for m, (text, left) in enumerate(cells):
            blocks.append({"block_id": f"p{page}-{n}-{m}", "page_number": page, "text": text, "confidence": 0.93,
                           "bounding_box": {"left": left, "top": 0.05 + n * 0.03, "width": 0.1, "height": 0.012},
                           "source_reference_id": None})
    return blocks


def _output(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    return {"document_id": "DOC-1", "pages": [], "text_blocks": blocks, "tables": [], "key_value_pairs": [],
            "source_references": []}


def _read(extractor: Any, type_id: str, blocks: list[dict[str, Any]]) -> Any:
    targets = ExtractionTargetService().get_targets_for_canonical_type(type_id)
    return extractor.extract(_output(blocks), targets, "EV-1")


def _quantities(outcome: Any) -> list[float]:
    found = {c["record_index"]: c["normalized_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"}
    return [float(found[k]) for k in sorted(found, key=lambda k: (k is None, k))]


def _periods(outcome: Any) -> list[tuple[str, str]]:
    start = {c["record_index"]: c["normalized_value"] for c in outcome.candidates if c["field_name"] == "service_period_start"}
    end = {c["record_index"]: c["normalized_value"] for c in outcome.candidates if c["field_name"] == "service_period_end"}
    return [(start[k], end[k]) for k in sorted(start, key=lambda k: (k is None, k))]


# --- 1. a labelled total-usage line -----------------------------------------------------------------------------
def _electric_statement(page: int, start: str, end: str, usage: str, kwh_line: str | None = None) -> list[dict[str, Any]]:
    return _page(page, [
        [("Lakeshore Power & Light", 0.07), ("ELECTRIC SERVICE STATEMENT", 0.6)],
        [("Account No.:", 0.6), ("4417-20931", 0.8)],
        [("BILL TO", 0.07), ("SERVICE ADDRESS", 0.5)],
        [("Tamarack Lane Brewing Co.", 0.07), ("Tamarack Brewery & Maltings", 0.5)],
        [("410 Canal Park Dr", 0.5)], [("Duluth, MN 55802", 0.5)],
        [(f"Service period: {start} to {end} (31 days)", 0.07)],
        [("Meter EM-883201", 0.07)],
        [(kwh_line or f"Total usage this period: {usage}", 0.07)],
        [("Description", 0.07), ("Quantity", 0.4), ("Unit", 0.55), ("Rate", 0.7), ("Amount", 0.85)],
        [("Energy charge", 0.07), ("272,759", 0.4), ("kWh", 0.55), ("$0.0712", 0.7), ("$19,420.44", 0.85)],
        [("Demand charge (billed peak)", 0.07), ("678", 0.4), ("kW", 0.55), ("$14.25", 0.7), ("$9,661.50", 0.85)],
        [("TOTAL AMOUNT DUE", 0.07), ("$30,876.62", 0.85)],
    ])


def test_a_labelled_total_usage_line_is_the_electric_quantity() -> None:
    blocks = _electric_statement(1, "Jan 01, 2025", "Jan 31, 2025", "272,759 kWh")
    outcome = _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, blocks)
    assert outcome.halt_reason is None
    assert _quantities(outcome) == pytest.approx([272.759])


@pytest.mark.parametrize("line", [
    "Total usage this period: 272,759 kWh",
    "Total Usage This Billing Period: 272,759 kWh",
    "Electricity used for the billing period: 272,759 kWh",
    "Net consumption (kWh): 272,759 kWh",
    "Usage this period = 272,759 kWh",
])
def test_the_labelled_total_usage_line_in_its_usual_wordings(line: str) -> None:
    # the figure is on the line alone: the table below it is another reader's business
    blocks = _page(1, [[("Valley Power and Light", 0.07)], [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)],
                       [(line, 0.07)]])
    outcome = _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, blocks)
    assert outcome.halt_reason is None, line
    assert _quantities(outcome) == pytest.approx([272.759])


def test_the_label_alone_with_its_figure_in_the_next_cell() -> None:
    blocks = _page(1, [[("Valley Power and Light", 0.07)], [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)],
                       [("Total usage this period", 0.07), ("9,100 kWh", 0.5)]])
    outcome = _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, blocks)
    assert outcome.halt_reason is None
    assert _quantities(outcome) == pytest.approx([9.1])


@pytest.mark.parametrize("line", [
    "Total usage last year: 250,000 kWh",            # another period
    "Previous total usage this period: 250,000 kWh",  # a previous period's figure
    "Average usage this period: 9,000 kWh",          # an average
    "Peak demand usage this period: 678 kW",         # demand, not energy
    "Total usage this period: $1,200.00",            # money
    "Total usage this period: 272,759 therms",       # another service's unit
    "Total usage this period 272,759 kWh",           # no colon: a phrase, not a labelled line
])
def test_a_line_that_is_not_this_bills_usage_gives_no_record(line: str) -> None:
    blocks = _page(1, [[("Valley Power and Light", 0.07)], [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)],
                       [(line, 0.07)]])
    outcome = _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, blocks)
    assert _quantities(outcome) == [] or outcome.halt_reason is not None, line


def test_a_three_statement_electric_bundle_with_labelled_usage_gives_three_records() -> None:
    months = [("Jan 01, 2025", "Jan 31, 2025", "272,759 kWh"), ("Feb 01, 2025", "Feb 28, 2025", "275,773 kWh"),
              ("Mar 01, 2025", "Mar 31, 2025", "286,177 kWh")]
    blocks: list[dict[str, Any]] = []
    for n, (start, end, usage) in enumerate(months, start=1):
        blocks += _electric_statement(n, start, end, usage)
    outcome = _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, blocks)
    assert outcome.halt_reason is None
    assert _quantities(outcome) == pytest.approx([272.759, 275.773, 286.177])
    assert _periods(outcome) == [("2025-01-01", "2025-01-31"), ("2025-02-01", "2025-02-28"), ("2025-03-01", "2025-03-31")]


# --- 2. a period printed as a Meter / From / To table ---------------------------------------------------------
def _gas_statement(page: int, number: str, issued: str, due: str, start: str, end: str, therms: int,
                   *, heads: tuple[str, str] = ("From", "To")) -> list[dict[str, Any]]:
    return _page(page, [
        [("FOUR LAKES NATURAL GAS", 0.07), ("Statement of Account", 0.6)],
        [("ACCOUNT NUMBER", 0.07), ("STATEMENT #", 0.3), ("STATEMENT DATE", 0.5), ("PAYMENT DUE", 0.75)],
        [("31-770912", 0.07), (number, 0.3), (issued, 0.5), (due, 0.75)],
        [("Customer", 0.07)], [("Tamarack Lane Brewing Co., Accounts Payable", 0.07)],
        [("Premises served", 0.07)], [("Tamarack Taproom & Kitchen - 88 State St, Madison, WI 53703", 0.07)],
        [("Natural Gas Statement", 0.07)],
        [("Meter", 0.07), (heads[0], 0.3), (heads[1], 0.5), ("Days", 0.65), ("Usage", 0.8)],
        [("GM-7731904", 0.07), (start, 0.3), (end, 0.5), ("31", 0.65), (f"{therms:,} therm", 0.8)],
        [("Description", 0.07), ("Quantity", 0.4), ("Unit", 0.55), ("Rate", 0.7), ("Amount", 0.85)],
        [("Gas supply charge", 0.07), (f"{therms:,}", 0.4), ("therm", 0.55), ("$0.6400", 0.7), ("$2,536.96", 0.85)],
        [("Distribution charge", 0.07), (f"{therms:,}", 0.4), ("therm", 0.55), ("$0.2150", 0.7), ("$852.26", 0.85)],
        [("TOTAL AMOUNT DUE", 0.07), ("$3,598.84", 0.85)],
    ])


GAS_MONTHS = [("01/01/2025", "01/31/2025", 3964), ("02/01/2025", "02/28/2025", 3555), ("03/01/2025", "03/31/2025", 2839)]


def _gas_bundle(heads: tuple[str, str] = ("From", "To")) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for n, (start, end, therms) in enumerate(GAS_MONTHS, start=1):
        blocks += _gas_statement(n, f"70912250{n}0", f"0{n + 1}/05/2025", f"0{n + 1}/26/2025", start, end, therms,
                                 heads=heads)
    return blocks


def test_a_gas_bundle_with_a_from_to_table_is_cut_per_statement() -> None:
    outcome = _read(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, _gas_bundle())
    assert outcome.halt_reason is None
    assert _quantities(outcome) == pytest.approx([396.4, 355.5, 283.9])  # MMBtu
    assert _periods(outcome) == [("2025-01-01", "2025-01-31"), ("2025-02-01", "2025-02-28"), ("2025-03-01", "2025-03-31")]


@pytest.mark.parametrize("heads", [("Service From", "Service To"), ("Start", "End"), ("Period Start", "Period End")])
def test_the_table_headings_in_their_usual_wordings(heads: tuple[str, str]) -> None:
    rows = gas.StationaryCombustionExtractor()._rows(_output(_gas_bundle(heads)))
    parts = split_statements(rows).parts
    assert parts is not None and len(parts) == 3


def test_a_statement_date_and_a_due_date_are_not_a_period() -> None:
    # one statement: its "Statement date | Payment due" row holds two dates, and a read date is not a start either
    rows = gas.StationaryCombustionExtractor()._rows(_output(_gas_statement(1, "7091225010", "02/05/2025", "02/26/2025",
                                                                          "01/01/2025", "01/31/2025", 3964)))
    assert split_statements(rows).parts is None


def test_a_history_table_of_periods_under_one_statement_is_not_a_bundle() -> None:
    blocks = _gas_statement(1, "7091225010", "02/05/2025", "02/26/2025", "01/01/2025", "01/31/2025", 3964)
    blocks += _page(2, [[("Usage History", 0.07)],
                        [("Meter", 0.07), ("From", 0.3), ("To", 0.5), ("Days", 0.65), ("Usage", 0.8)],
                        [("GM-7731904", 0.07), ("12/01/2024", 0.3), ("12/31/2024", 0.5), ("31", 0.65), ("4,100 therm", 0.8)],
                        [("GM-7731904", 0.07), ("11/01/2024", 0.3), ("11/30/2024", 0.5), ("30", 0.65), ("3,300 therm", 0.8)]])
    outcome = _read(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, blocks)
    assert 3.964 * 100 == pytest.approx(396.4)
    assert 396.4 in [round(q, 1) for q in _quantities(outcome)]
    assert not any(q in (410.0, 330.0) for q in _quantities(outcome)), "a history line is not a statement"


def test_from_to_periods_that_go_backward_are_not_cut() -> None:
    months = [("03/01/2025", "03/31/2025", 2839), ("02/01/2025", "02/28/2025", 3555), ("01/01/2025", "01/31/2025", 3964)]
    blocks: list[dict[str, Any]] = []
    for n, (start, end, therms) in enumerate(months, start=1):
        blocks += _gas_statement(n, f"70912250{n}0", f"0{n + 1}/05/2025", f"0{n + 1}/26/2025", start, end, therms)
    rows = gas.StationaryCombustionExtractor()._rows(_output(blocks))
    assert split_statements(rows).parts is None  # newest first: read whole, with the note


def _summary_page(page: int, start: str, end: str, therms: int) -> list[dict[str, Any]]:
    """A statement that prints its period on a labelled line, under an "Account Summary" heading."""

    return _page(page, [
        [("River Bluff Gas & Propane", 0.07), ("ACCOUNT SUMMARY", 0.6)],
        [("Account number", 0.07), ("31-770912", 0.3)],
        [("Billing period", 0.07), (f"{start} - {end}", 0.3)],
        [("Service location", 0.07), ("Tamarack Taproom & Kitchen, 88 State St, Madison, WI 53703", 0.3)],
        [("Metered usage:", 0.07), (f"{therms:,} therm", 0.3)]])


def test_a_statement_with_a_labelled_period_between_two_with_tables_is_not_lost() -> None:
    blocks = (_gas_statement(1, "7091225010", "02/05/2025", "02/26/2025", "01/01/2025", "01/31/2025", 3964)
              + _summary_page(2, "01 February 2025", "28 February 2025", 3555)
              + _gas_statement(3, "7091225030", "04/05/2025", "04/26/2025", "03/01/2025", "03/31/2025", 2839))
    rows = gas.StationaryCombustionExtractor()._rows(_output(blocks))
    parts = split_statements(rows).parts
    assert parts is not None and len(parts) == 3


def test_a_labelled_period_that_leaves_a_gap_is_not_taken_for_a_statement() -> None:
    # under a heading that might restate periods, and not contiguous with its neighbours: nothing is cut
    blocks = (_gas_statement(1, "7091225010", "02/05/2025", "02/26/2025", "01/01/2025", "01/31/2025", 3964)
              + _summary_page(2, "01 June 2025", "30 June 2025", 3555)
              + _gas_statement(3, "7091225030", "04/05/2025", "04/26/2025", "03/01/2025", "03/31/2025", 2839))
    rows = gas.StationaryCombustionExtractor()._rows(_output(blocks))
    assert split_statements(rows).parts is None


def test_an_account_number_under_its_heading_is_the_account() -> None:
    from backend.app.services.statement_segments import accounts_of

    rows = gas.StationaryCombustionExtractor()._rows(_output(
        _gas_statement(1, "7091225010", "02/05/2025", "02/26/2025", "01/01/2025", "01/31/2025", 3964)))
    assert accounts_of(rows) == {"31-770912"}


# --- 3. mixed services: each reader reads its own service, water is nothing ------------------------------------
def _water_statement(page: int) -> list[dict[str, Any]]:
    return _page(page, [
        [("Madison Metro Water Utility", 0.07), ("WATER & SEWER STATEMENT", 0.6)],
        [("Account No.:", 0.6), ("55-81200-3", 0.8)],
        [("Service period: Mar 01, 2025 to Mar 31, 2025 (31 days)", 0.07)],
        [("Meter WM-3358120", 0.07)],
        [("Total usage this period: 181 CCF", 0.07)],
        [("Description", 0.07), ("Quantity", 0.4), ("Unit", 0.55), ("Rate", 0.7), ("Amount", 0.85)],
        [("Water usage", 0.07), ("181", 0.4), ("CCF", 0.55), ("$4.18", 0.7), ("$756.58", 0.85)],
        [("TOTAL AMOUNT DUE", 0.07), ("$1,837.27", 0.85)],
    ])


def _mixed() -> list[dict[str, Any]]:
    return (_electric_statement(1, "Mar 01, 2025", "Mar 31, 2025", "33,556 kWh")
            + _gas_statement(2, "7091225030", "04/05/2025", "04/26/2025", "03/01/2025", "03/31/2025", 2839)
            + _water_statement(3))


def test_in_an_electric_gas_water_file_the_electric_reader_reads_the_electric_statement_only() -> None:
    outcome = _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, _mixed())
    assert outcome.halt_reason is None
    assert _quantities(outcome) == pytest.approx([33.556])  # the electric page's own line; never therms or CCF


def test_in_an_electric_gas_water_file_the_gas_reader_reads_the_gas_statement_only() -> None:
    outcome = _read(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, _mixed())
    assert outcome.halt_reason is None
    assert _quantities(outcome) == pytest.approx([283.9])  # MMBtu of 2,839 therms; the 181 CCF of water is no record
    assert any("another service" in n for n in outcome.notes)


def test_a_water_bill_alone_is_no_emissions_evidence() -> None:
    blocks = _water_statement(1)
    assert _read(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, blocks).halt_reason is not None
    assert _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, blocks).halt_reason is not None


# --- 4. the tier guard -----------------------------------------------------------------------------------------
def _charges(*lines: tuple[str, str, str], extractor: Any = None, type_id: str = gas.CANONICAL_TYPE_ID) -> list[float]:
    body = "".join(f"{label}\t{quantity}\t{unit}\t0.50\t$40.00\n" for label, quantity, unit in lines)
    text = ("Sierra Gas\nService period\t01-16-25 thru 02-15-25\nDescription\tQuantity\tUnit\tRate\tAmount\n" + body)
    targets = ExtractionTargetService().get_targets_for_canonical_type(type_id)
    page = {"document_id": "DOC-1", "pages": [{"page_number": 1, "text": text}],
            "text_blocks": [{"block_id": "b1", "page_number": 1, "text": text, "confidence": None,
                             "bounding_box": None, "source_reference_id": None}],
            "tables": [], "key_value_pairs": [], "source_references": []}
    outcome = (extractor or gas.StationaryCombustionExtractor()).extract(page, targets, "EV-1")
    found = {c["record_index"]: c["raw_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"}
    return [float(str(found[k]).replace(",", "")) for k in sorted(found, key=lambda k: (k is None, k))]


def test_delivery_and_supply_of_the_same_block_are_one_usage() -> None:
    assert _charges(("Natural gas delivery - summer", "3,811", "therms"),
                    ("Natural gas supply - summer", "3,811", "therms")) == [3811.0]


def test_delivery_and_supply_with_no_block_word_are_one_usage() -> None:
    assert _charges(("Natural gas delivery", "3,811", "therms"), ("Natural gas supply", "3,811", "therms")) == [3811.0]


def test_a_block_word_on_another_line_does_not_keep_the_delivery_supply_repeat() -> None:
    # the "summer rider" is a different quantity: it must not turn the guard off for the delivery and supply lines
    assert _charges(("Natural gas delivery", "3,811", "therms"), ("Natural gas supply", "3,811", "therms"),
                    ("Natural gas summer rider", "120", "therms")) == [3811.0, 120.0]


def test_equal_tier_blocks_are_both_counted() -> None:
    assert _charges(("First 50 therms", "50", "therms"), ("Over 50 therms", "50", "therms")) == [50.0, 50.0]


def test_numbered_tiers_with_equal_quantities_are_both_counted() -> None:
    assert _charges(("Natural gas tier 1", "500", "therms"), ("Natural gas tier 2", "500", "therms")) == [500.0, 500.0]


def test_the_same_numbered_tier_priced_twice_is_one_usage() -> None:
    assert _charges(("Natural gas delivery tier 1", "500", "therms"), ("Natural gas supply tier 1", "500", "therms")) == [500.0]


def test_summer_and_winter_blocks_with_equal_quantities_are_both_counted() -> None:
    assert _charges(("Natural gas - summer", "700", "therms"), ("Natural gas - winter", "700", "therms")) == [700.0, 700.0]


def test_a_tier_word_on_the_repeat_only_does_not_keep_it() -> None:
    # nothing says the first line is another block: the safe reading is one usage priced twice
    assert _charges(("Natural gas delivery", "3,811", "therms"), ("Natural gas supply - summer", "3,811", "therms")) == [3811.0]


def test_three_tiers_and_a_delivery_repeat() -> None:
    assert _charges(("First 50 therms", "50", "therms"), ("Next 50 therms", "50", "therms"),
                    ("Over 100 therms", "50", "therms")) == [50.0, 50.0, 50.0]


def test_the_electric_tier_guard() -> None:
    kwh = elec.ElectricityExtractor()
    assert _charges(("Electricity delivery - summer", "9,100", "kWh"), ("Electricity supply - summer", "9,100", "kWh"),
                    extractor=kwh, type_id=elec.CANONICAL_TYPE_ID) == [9100.0]
    assert _charges(("First 500 kWh", "500", "kWh"), ("Next 500 kWh", "500", "kWh"),
                    extractor=kwh, type_id=elec.CANONICAL_TYPE_ID) == [500.0, 500.0]


# --- the fuel a statement's own title names, not its supplier's name ----------------------------------------------
@pytest.mark.parametrize("title,fuel", [("Natural Gas Statement", "natural_gas"), ("Propane Delivery Statement", "propane"),
                                        ("Your Natural Gas Service Bill", "natural_gas")])
def test_the_statement_title_names_the_fuel_not_the_suppliers_name(title: str, fuel: str) -> None:
    blocks = _page(1, [[("RIVER BLUFF GAS & PROPANE", 0.07)], [(title, 0.07)],
                       [("Total usage this period: 1,200 therm", 0.07)],
                       [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)]])
    outcome = _read(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, blocks)
    found = {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "fuel_type"}
    assert found == {fuel}


def test_a_supplier_name_alone_still_names_the_fuel_when_no_title_does() -> None:
    blocks = _page(1, [[("Valley Propane Co.", 0.07)], [("Total usage this period: 1,200 gal", 0.07)],
                       [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)]])
    outcome = _read(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, blocks)
    assert {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "fuel_type"} == {"propane"}
