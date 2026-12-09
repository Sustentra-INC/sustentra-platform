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
