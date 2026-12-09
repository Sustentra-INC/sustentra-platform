"""A statement total, a quantity-table net line or an invoice line restating the same quantity is never a record.

The fixtures are fictional sample files (Halvorsen Cold Storage), read through the real parser.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor
from backend.app.services.parser_service import ParserService
from backend.app.services.refrigerant_extractor import RefrigerantServiceExtractor

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "halvorsen"


def _read(name: str, canonical_type: str, extractor: MobileCombustionExtractor | RefrigerantServiceExtractor):
    parser_output = ParserService().parse_document(FIXTURES / name, "DOC-1", "RUN-1")
    targets = ExtractionTargetService().get_targets_for_canonical_type(canonical_type)
    return extractor.extract(parser_output, targets, "EV-1")


def test_fuel_card_statement_total_is_not_a_transaction() -> None:
    outcome = _read("FuelCard_Statement_2025-Q1.pdf", "CT-S1-MOBFUEL", MobileCombustionExtractor())
    assert outcome.records == 18
    gallons: dict[str, float] = defaultdict(float)
    fuel_by_record = {c["record_index"]: c["normalized_value"] for c in outcome.candidates
                      if c["field_name"] == "fuel_type"}
    for c in outcome.candidates:
        if c["field_name"] == "activity_quantity":
            gallons[fuel_by_record[c["record_index"]]] += c["normalized_value"]
    assert gallons["diesel"] == pytest.approx(1686.259)
    assert gallons["gasoline"] == pytest.approx(79.051)
    assert all(c["normalized_value"] != 1765.31 for c in outcome.candidates if c["field_name"] == "activity_quantity")


def test_work_order_is_one_record_with_recovered_on_it() -> None:
    outcome = _read("Refrigerant_WorkOrder_FresnoDC_RTU-3_2025-07-22.pdf", "CT-S1-REFRSVC",
                    RefrigerantServiceExtractor())
    assert outcome.records == 1
    fields = {c["field_name"]: c for c in outcome.candidates}
    assert (fields["refrigerant_added"]["normalized_value"], fields["refrigerant_added"]["unit"]) == (12.5, "lb")
    assert fields["refrigerant_recovered"]["normalized_value"] == 0
    assert fields["refrigerant_type"]["normalized_value"] == "R-404A"
    assert fields["equipment_id"]["normalized_value"].startswith("RTU-3")
    assert fields["service_date"]["normalized_value"] == "2025-07-22"
    assert fields["service_type"]["normalized_value"] == "service"


def test_refrigerant_log_still_one_record_per_line() -> None:
    outcome = _read("Refrigerant_Log_FY2025.xlsx", "CT-S1-REFRSVC", RefrigerantServiceExtractor())
    assert outcome.records == 17


def test_fleet_fuel_log_still_one_record_per_fill() -> None:
    outcome = _read("Fleet_Fuel_Log_FY2025.xlsx", "CT-S1-MOBFUEL", MobileCombustionExtractor())
    assert outcome.records == 95


# --- reviewer findings on #571: no real record may be lost ------------------------------------
@pytest.mark.parametrize(("name", "gas", "added", "unit"), [
    ("EvergreenCooling_WO_EC-55102.pdf", "HCFC-22", 14, "lb"),
    ("InlandCooling_WO_ICS-8890_R22_kg.pdf", "HCFC-22", 3.2, "kg"),
])
def test_charged_reclaimed_gas_is_added_not_recovered(name: str, gas: str, added: float, unit: str) -> None:
    outcome = _read(name, "CT-S1-REFRSVC", RefrigerantServiceExtractor())
    assert outcome.records == 1
    fields = {c["field_name"]: c for c in outcome.candidates}
    assert fields["refrigerant_type"]["normalized_value"] == gas
    assert (fields["refrigerant_added"]["normalized_value"], fields["refrigerant_added"]["unit"]) == (added, unit)


def _csv_read(tmp_path: Path, lines: list[str]):
    path = tmp_path / "card.csv"
    path.write_text("NorthWind Fleet Card statement,Q1 2025\n" + "\n".join(lines) + "\n")
    parser_output = ParserService().parse_document(path, "DOC-1", "RUN-1")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-MOBFUEL")
    outcome = MobileCombustionExtractor().extract(parser_output, targets, "EV-1")
    return outcome.records, sorted(c["normalized_value"] for c in outcome.candidates
                                   if c["field_name"] == "activity_quantity")


_HEAD = "Date,Vehicle,Merchant,Fuel,Gallons,Cost"


@pytest.mark.parametrize("rows", [
    # a merchant called Total / Summary, a vehicle called TOTAL: dated rows are transactions
    ["2025-01-03,T-101,Shell Tacoma,Diesel,50.10,180", "2025-01-05,T-101,Total,Diesel,60.20,200",
     "2025-01-04,T-102,Chevron Kent,Diesel,70.30,230", "2025-01-09,T-102,Chevron Kent,Diesel,40.40,140"],
    ["2025-01-03,T-101,Shell Tacoma,Diesel,50.10,180", "2025-01-05,TOTAL,Shell Tacoma,Diesel,60.20,200",
     "2025-01-04,T-102,Chevron Kent,Diesel,70.30,230", "2025-01-09,T-102,Chevron Kent,Diesel,40.40,140"],
    ["2025-01-03,T-101,Shell Tacoma,Diesel,50.10,180", "2025-01-05,T-101,Summary,Diesel,60.20,200",
     "2025-01-04,T-102,Chevron Kent,Diesel,70.30,230"],
])
def test_a_merchant_or_vehicle_named_total_is_still_a_transaction(tmp_path: Path, rows: list[str]) -> None:
    count, quantities = _csv_read(tmp_path, [_HEAD, *rows])
    assert count == len(rows)
    assert sum(quantities) == pytest.approx(sum(float(r.split(",")[4]) for r in rows))


def test_a_subtotal_in_the_middle_skips_that_row_and_reading_goes_on(tmp_path: Path) -> None:
    rows = [_HEAD, "2025-01-03,T-101,Shell Tacoma,Diesel,50.10,180", "2025-01-05,T-101,Shell Tacoma,Diesel,60.20,200",
            ",Subtotal,,,110.30,380", "2025-01-04,T-102,Chevron Kent,Diesel,70.30,230",
            "2025-01-09,T-102,Chevron Kent,Diesel,40.40,140", ",Card total,,,110.70,370"]
    assert _csv_read(tmp_path, rows)[0] == 4
    rows = ["Vehicle,Date,Merchant,Fuel,Gallons,Cost", "T-101,2025-01-03,Shell,Diesel,50.10,180",
            "T-101,2025-01-05,Shell,Diesel,60.20,200", "T-101,Subtotal,,,110.30,380",
            "T-102,2025-01-04,Chevron,Diesel,70.30,230"]
    assert _csv_read(tmp_path, rows)[0] == 3


_ORDER = """Service Co
SERVICE WORK ORDER
Date of service\tJul 22, 2025
Equipment\tRTU-3
Refrigerant\tR-404A
REFRIGERANT ACCOUNTING
Item\tRefrigerant\tQuantity (lb)
{lines}
CHARGES
Description\tQty\tRate\tAmount
R-404A refrigerant\t{bill} lb\t$38.50\t$481.25
"""


def _order(lines: list[str], bill: str):
    text = _ORDER.format(lines="\n".join(lines), bill=bill)
    page = {"document_id": "D", "pages": [{"page_number": 1, "text": text}], "tables": [], "key_value_pairs": [],
            "source_references": [], "text_blocks": [{"block_id": "b1", "page_number": 1, "text": text,
                                                       "confidence": None, "bounding_box": None,
                                                       "source_reference_id": None}]}
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-REFRSVC")
    outcome = RefrigerantServiceExtractor().extract(page, targets, "EV-1")
    return outcome.records, sorted(c["normalized_value"] for c in outcome.candidates
                                   if c["field_name"] == "refrigerant_added")


def test_recovered_plus_net_with_the_invoice_line_counts_the_added_amount_once() -> None:
    lines = ["Refrigerant recovered\tR-404A\t4.0", "Net refrigerant added to system\tR-404A\t8.5"]
    assert _order(lines, "12.5") == (1, [12.5])


def test_one_invoice_line_holding_two_events_added_is_not_counted_on_top() -> None:
    lines = ["Refrigerant added (unit 1)\tR-404A\t12.5", "Refrigerant added (unit 2)\tR-404A\t8.0"]
    assert _order(lines, "20.5") == (2, [8.0, 12.5])
