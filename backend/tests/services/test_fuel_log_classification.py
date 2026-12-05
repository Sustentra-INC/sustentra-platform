"""Ordinary Scope 1 fuel logs are typed with Sustentra's AI off (e2e run of 4 Dec, problem 6).

Four logs had no document type and halted: a gas meter log (scf), a monthly fuel/quantity/unit register in a
workbook and in a PDF, and a delivery-ticket log. They carry no bill words, no vehicle and no fuel card, and their
headers match no vocabulary glob. The cues only apply when no other type already meets its threshold.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.services.classification_service import ClassificationService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.golden_s1.stationary_combustion_golden import _NullRepository

REPO = Path(__file__).resolve().parents[3]
RELIABILITY = REPO / "parser_reliability_test_set" / "raw_documents"


def _type_of(text: str, file_name: str = "log.csv") -> str | None:
    result = ClassificationService().classify({"file_name": file_name, "extracted_text": text})
    return result["primary_canonical_type_id"] if result["status"] == "classified" else None


def test_gas_meter_log_in_scf_is_fuel_quantity() -> None:
    text = "Month,Meter Start (scf),Meter End (scf),Consumed (scf)\nJanuary,1000,1500,500\nFebruary,1500,2100,600"
    assert _type_of(text) == "CT-S1-FUELQTY"


def test_fuel_quantity_unit_register_of_natural_gas_is_fuel_quantity() -> None:
    text = "Month,Fuel Type,Quantity,Unit\nJanuary,Natural Gas,100,Mcf\nFebruary,Natural Gas,90,Mcf"
    assert _type_of(text) == "CT-S1-FUELQTY"


def test_delivery_ticket_log_in_gallons_is_fuel_quantity() -> None:
    text = "Ticket,Date,Gallons,Notes\nT-1,2023-01-18,700,ok\nT-2,2023-04-27,650,ok"
    assert _type_of(text) == "CT-S1-FUELQTY"


@pytest.mark.parametrize("text", [
    # vehicle, distance and fuel-card cues keep it away from stationary
    "Ticket,Date,Gallons,Vehicle\nT-1,2023-01-18,70,Truck 4",
    "Month,Fuel Type,Quantity,Unit\nJanuary,Diesel,100,gal",   # road fuel: the reviewer's call
    "Month,Fuel Type,Quantity,Unit\nJanuary,Natural Gas,100,Mcf\nkWh 400",   # an electricity bill
    "Month,Meter Start,Meter End,Usage (kWh)\nJanuary,10,20,10",
    "Month,Quantity,Unit\nJanuary,100,Mcf",   # no fuel column header, no fuel named
])
def test_lookalikes_are_not_typed_by_the_new_cues(text: str) -> None:
    assert _type_of(text) != "CT-S1-FUELQTY"


def test_a_document_that_already_has_a_type_keeps_it() -> None:
    # a gas bill in therms passes its threshold on its own; the fuel-log cue never touches it
    text = "Account Number 123 Billing Period Jan Usage 120 therms Amount Due $90 natural gas service"
    service = ClassificationService()
    with_cue = service.classify({"file_name": "gas_bill.pdf", "extracted_text": text})
    assert with_cue["primary_canonical_type_id"] == "CT-S1-FUELQTY"
    assert not any("fuel log" in str(c["matched_signals"]) or "fuel register" in str(c["matched_signals"])
                   for c in with_cue["candidate_matches"])


@pytest.mark.parametrize("relative, rows", [
    ("excel/XLSX-MULTI-002.xlsx", 108),
    ("pdf/PDF-BLR-001.pdf", 9),
    ("csv/CSV-BLR-001.csv", 108),
])
def test_reliability_fixtures_are_typed_and_read(relative: str, rows: int) -> None:
    out = PipelineOrchestrationService(pipeline_repository=_NullRepository()).process_local_document(
        local_file_path=str(RELIABILITY / relative), engagement_id="e", evidence_id="ev", document_id="d",
        processing_run_id="r", persist_run=False)
    assert out["pipeline_run"]["canonical_type_id"] == "CT-S1-FUELQTY"
    assert out["pipeline_run"]["halt_reason"] is None
    assert len(out["extraction_result"]["items"]) == rows


@pytest.mark.parametrize("relative", ["csv/CSV-BIO-001.csv", "excel/XLSX-HIDDEN-001.xlsx"])
def test_logs_that_name_no_fuel_get_a_type_but_still_halt_for_the_reviewer(relative: str) -> None:
    out = PipelineOrchestrationService(pipeline_repository=_NullRepository()).process_local_document(
        local_file_path=str(RELIABILITY / relative), engagement_id="e", evidence_id="ev", document_id="d",
        processing_run_id="r", persist_run=False)
    assert out["pipeline_run"]["canonical_type_id"] == "CT-S1-FUELQTY"
    assert out["pipeline_run"]["halt_reason"]["code"] == "unsupported_document"
    assert out["extraction_result"]["items"] == []
