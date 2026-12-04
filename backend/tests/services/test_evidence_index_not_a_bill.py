"""An evidence-pack index is not a bill (e2e run of 2 Dec, problem 4); bills that mention "index" are unaffected."""

from __future__ import annotations

from pathlib import Path

from backend.app.services.document_shape import INDEX_MESSAGE, looks_like_an_index
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.golden_s1.stationary_combustion_golden import _NullRepository

REPO = Path(__file__).resolve().parents[3]
INDEX_DOCX = REPO / "s1-test-suite" / "raw_documents" / "docx" / "EV-PACK-INDEX-2023-000.docx"

BILL_WITH_INDEX = """Piedmont Ridge Gas
Natural Gas Bill
Account Number: 3305-118
Service Address: 100 Ridge Road, Erie, PA
Billing Period: 01/03/2024 - 02/01/2024
Gas cost is tied to the Henry Hub index price for the month. See the pricing index notes on the back.
Usage: 1,240 therms
Amount Due: $1,474.33
"""


def _run(path: Path, override: str | None = None) -> dict:
    return PipelineOrchestrationService(pipeline_repository=_NullRepository()).process_local_document(
        local_file_path=str(path), engagement_id="e", evidence_id="ev", document_id="d", processing_run_id="r",
        persist_run=False, canonical_type_id_override=override)


def _output(text: str) -> dict:
    return {"text_blocks": [{"text": line} for line in text.splitlines()], "pages": [], "tables": []}


def test_the_evidence_pack_index_gets_no_type_and_no_values() -> None:
    output = _run(INDEX_DOCX)
    run = output["pipeline_run"]
    assert run["canonical_type_id"] is None
    assert run["halt_reason"] == {"code": "unsupported_document", "message": INDEX_MESSAGE}
    assert output["extraction_result"]["items"] == []
    assert output["extraction_result"]["candidate_count"] == 0


def test_a_reviewer_can_still_set_a_type_on_an_index(tmp_path: Path) -> None:
    run = _run(INDEX_DOCX, "CT-S1-FUELQTY")["pipeline_run"]
    assert run["canonical_type_id"] == "CT-S1-FUELQTY" and run["halt_reason"] is None


def test_a_gas_bill_that_mentions_an_index_is_still_a_bill(tmp_path: Path) -> None:
    path = tmp_path / "gas_bill.txt"
    path.write_text(BILL_WITH_INDEX, encoding="utf-8")
    assert looks_like_an_index(_output(BILL_WITH_INDEX)) is False
    output = _run(path)
    assert output["pipeline_run"]["canonical_type_id"] == "CT-S1-FUELQTY"
    assert output["pipeline_run"]["halt_reason"] is None
    quantity = next(i for i in output["extraction_result"]["items"] if i["field_name"] == "activity_quantity")
    assert quantity["raw_value"] == "1,240"  # read as a bill (therms, converted to mmBtu on the way)


def test_the_shape_needs_the_title_and_five_listed_documents() -> None:
    rows = "\n".join(f"EV-NG-2023-00{n}\tNatural Gas Utility Bill\tMeter\tJan 2023" for n in range(1, 7))
    assert looks_like_an_index(_output("Evidence Pack Index\nDocument ID\tDocument Type\n" + rows)) is True
    assert looks_like_an_index(_output("Table of Contents\n" + rows)) is True
    assert looks_like_an_index(_output("Gas Statement\nDocument ID\tDocument Type\n" + rows)) is False  # no index title
    few = "\n".join(rows.splitlines()[:4])
    assert looks_like_an_index(_output("Evidence Pack Index\n" + few)) is False  # four rows is not an index
    # a bill titled with the word, but with no list of documents
    assert looks_like_an_index(_output("Index Rate Natural Gas Bill\nUsage: 1,240 therms\nAmount Due: $12.00")) is False


# --- review fixes: real evidence that happens to look like a listing is never set aside ------------------------------
PACK_DOCX = REPO / "s1-test-suite" / "s1-test-suite-converted-inputs" / "source_docx" / "Evidence_Pack_Generated_Review_Pack_Nora.docx"


def test_a_fuel_card_statement_with_ticket_ids_and_a_price_index_is_not_an_index() -> None:
    rows = "\n".join(f"TX-2024-000{n}\t03/0{n}/2024\tUnleaded\t{10 + n}.5 gal\t$4{n}.20" for n in range(1, 7))
    text = "OPIS Rack Price Index applied\nFleet Fuel Card Statement\nCard\tDate\tProduct\tQty\tAmount\n" + rows
    assert looks_like_an_index(_output(text)) is False
    # even with the index first: the rows state gallons and amounts
    assert looks_like_an_index(_output("Document Index\n" + rows)) is False


def test_a_gas_bill_that_starts_with_a_table_of_contents_and_lists_meters_is_not_an_index() -> None:
    rows = "\n".join(f"MTR-RG-00{n}\tRegulator {n}\t{100 * n} therms\t01/2024" for n in range(1, 7))
    assert looks_like_an_index(_output("Table of Contents\nGas Statement\n" + rows)) is False
    # the same rows with no quantity are a listing; the heading is what makes it one
    plain = "\n".join(f"MTR-RG-00{n}\tRegulator {n}\tNorth yard" for n in range(1, 7))
    assert looks_like_an_index(_output("Table of Contents\n" + plain)) is True
    assert looks_like_an_index(_output("Regulator Station Notes\n" + plain)) is False


def test_a_refrigerant_log_titled_document_index_at_the_end_is_not_an_index() -> None:
    rows = "\n".join(f"RF-2024-00{n}\tR-410A\t{n}.5 lbs\tAdded" for n in range(1, 7))
    assert looks_like_an_index(_output("Refrigerant Service Log Document Index\n" + rows)) is False
    assert looks_like_an_index(_output("Refrigerant Service Log Document Index\n" + "\n".join(
        f"RF-2024-00{n}\tR-410A\tAdded" for n in range(1, 7)))) is False  # not a heading that starts the line


def test_a_pack_whose_bills_follow_the_index_is_read_as_before() -> None:
    output = _run(PACK_DOCX)
    run = output["pipeline_run"]
    assert run["halt_reason"] is None or run["halt_reason"]["message"] != INDEX_MESSAGE
    assert output["extraction_result"]["items"], "the pack's quantities must not be dropped"


def test_a_pack_whose_quantities_are_only_in_table_cells_is_not_an_index() -> None:
    rows = "\n".join(f"EV-NG-2023-00{n}\tNatural Gas Utility Bill\tMeter\tJan 2023" for n in range(1, 7))
    output = _output("Evidence Pack Index\n" + rows)
    assert looks_like_an_index(output) is True
    output["tables"] = [{"rows": [["EV-NG-2023-001", "Usage", "1,240 therms"]]}]
    assert looks_like_an_index(output) is False
