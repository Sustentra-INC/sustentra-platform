"""A water or sewer bill is not a fuel record, and the documents the pipeline sets aside say so (e2e run of 4 Dec).

``SC-09`` (a fictional municipal water bill) shares a gas bill's labels, so the classifier took it for stationary
fuel; the Evidence page then listed it as "Stationary fuel consumption record". It now gets no type, halts
``unsupported_document`` and, like an index, a note or a contract, is flagged ``not_evidence``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.services.document_shape import WATER_BILL_MESSAGE, looks_like_a_water_bill
from backend.app.services.halt_text import document_halt
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.golden_s1.stationary_combustion_golden import _NullRepository

REPO = Path(__file__).resolve().parents[3]
WATER_PDF = REPO / "s1-test-suite" / "stationary_combustion" / "documents" / "SC-09_water_bill_unsupported.pdf"
INDEX_DOCX = REPO / "s1-test-suite" / "raw_documents" / "docx" / "EV-PACK-INDEX-2023-000.docx"

WATER_TEXT = """Clearwater Municipal Water Authority
Account Number: CMW-55102
Billing Period: 01/01/2024 - 01/31/2024
Meter Number Previous Read Current Read Usage Unit
W-88213 4,411 4,529 118 CCF
Water and sewer service. Total usage 118 CCF (88,264 gallons). Amount Due: $642.18
"""


def _output(text: str) -> dict:
    return {"text_blocks": [{"text": line} for line in text.splitlines()], "pages": [], "tables": []}


def _run(path: Path) -> dict:
    return PipelineOrchestrationService(pipeline_repository=_NullRepository()).process_local_document(
        local_file_path=str(path), engagement_id="e", evidence_id="ev", document_id="d", processing_run_id="r",
        persist_run=False)


def test_the_water_bill_gets_no_type_and_no_values() -> None:
    run = _run(WATER_PDF)["pipeline_run"]
    assert run["canonical_type_id"] is None
    assert run["halt_reason"] == {"code": "unsupported_document", "message": WATER_BILL_MESSAGE}
    assert _run(WATER_PDF)["extraction_result"]["items"] == []


def test_the_halt_says_not_evidence_for_water_bill_and_index_only_for_the_ones_the_pipeline_recognised() -> None:
    water = document_halt(_run(WATER_PDF)["pipeline_run"])
    index = document_halt(_run(INDEX_DOCX)["pipeline_run"])
    for halt in (water, index):
        assert (halt["halted"], halt["halt_code"], halt["not_evidence"]) == (True, "unsupported_document", True)
        assert halt["halt_reason"] == "We couldn't tell what kind of document this is. Choose its type in Supporting documents."
    other = document_halt({"status": "partial", "halt_reason": {"code": "unsupported_document", "message": "closest CT-X"}})
    assert (other["halted"], other["not_evidence"]) == (True, False)
    assert document_halt({"status": "partial", "halt_reason": {"code": "ocr_required", "message": "raw"}})["not_evidence"] is False
    assert document_halt(None)["not_evidence"] is False


@pytest.mark.parametrize("text", [
    WATER_TEXT,
    "Lakeside Sewer District\nWastewater charges\nAccount No. 77\nUsage 42 CCF\nAmount Due: $90.10",
])
def test_water_and_sewer_bills_are_recognised(text: str) -> None:
    assert looks_like_a_water_bill(_output(text)) is True


@pytest.mark.parametrize("text", [
    "Piedmont Ridge Gas\nNatural Gas Bill\nUsage: 1,240 therms\nWater heater rental $4.00\nAmount Due: $90",
    "Metro Power\nElectric service\nUsage 900 kWh\nWater and sewer pass-through $12",
    "District Energy\nChilled water service\nUsage 4,000 ton-hours\nAmount Due: $800",
    "City Utilities: Gas service 118 CCF; Sewer charges $40",
    "Fuel delivery ticket\nPropane 300 gallons\nDelivered to tank; sewer line crossing noted",
])
def test_energy_bills_that_mention_water_are_not_water_bills(text: str) -> None:
    assert looks_like_a_water_bill(_output(text)) is False


def test_a_reviewer_can_still_set_a_type_on_a_water_bill() -> None:
    run = PipelineOrchestrationService(pipeline_repository=_NullRepository()).process_local_document(
        local_file_path=str(WATER_PDF), engagement_id="e", evidence_id="ev", document_id="d", processing_run_id="r",
        persist_run=False, canonical_type_id_override="CT-S1-FUELQTY")["pipeline_run"]
    assert run["canonical_type_id"] == "CT-S1-FUELQTY" and run["canonical_type_source"] == "override"


def test_a_combined_water_and_gas_bill_reads_the_gas_usage(tmp_path: Path) -> None:
    path = tmp_path / "city_utilities_bill.txt"
    path.write_text("City Utilities\nAccount Number: 4471\nBilling Period: 01/01/2024 - 01/31/2024\n"
                    "Gas service\nUsage: 118 CCF\nSewer charges: $40.00\nAmount Due: $210.00\n", encoding="utf-8")
    out = _run(path)
    assert out["pipeline_run"]["halt_reason"] is None and out["pipeline_run"]["canonical_type_id"] is not None
    assert any(i["field_name"] == "activity_quantity" and i["raw_value"] == "118" for i in out["extraction_result"]["items"])


def test_a_contract_halt_is_not_flagged_not_evidence() -> None:
    from backend.app.services.document_shape import CONTRACT_MESSAGE

    halt = document_halt({"status": "partial", "halt_reason": {"code": "unsupported_document", "message": CONTRACT_MESSAGE}})
    assert (halt["halted"], halt["not_evidence"]) == (True, False)
