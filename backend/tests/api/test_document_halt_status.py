"""A document whose read halted or found nothing says so, the same way everywhere.

The documents list, the processing runs and (in test_evidence_tree) the Evidence tree carry ``halted``,
``halt_code`` and ``halt_reason`` (the plain sentence). A scan needing OCR is the same halt as a PDF or a photo;
a type with no field list says so; a normal document is not marked. ``processing_status`` is unchanged.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import documents as documents_api
from backend.app.main import app
from backend.app.repositories.document_repository import InMemoryDocumentRepository
from backend.app.repositories.extraction_result_repository import InMemoryExtractionResultRepository
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_processing_runs import BILL, FUEL, assert_contract
from backend.tests.services.test_pipeline_orchestration_service import FakeTargetService

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
OCR_MESSAGE = "Photo or scan: its text is read once OCR is switched on. Ask for a text PDF meanwhile."
NO_FIELDS_MESSAGE = "No values could be read from this document type yet."


class ScanParser:
    """A parser that finds no text: a photo fails (image OCR is off), a scanned PDF page comes back empty."""

    def __init__(self, kind: str) -> None:
        self.kind = kind

    def parse_document(self, file_path: str, document_id: str, processing_run_id: str, mime_type=None, org_id=None) -> dict:
        photo = self.kind == "png"
        code = "ocr_not_implemented" if photo else "empty_page_text"
        return copy.deepcopy({
            "parser_output_id": "PO-1", "document_id": document_id, "processing_run_id": processing_run_id,
            "parser_name": "image" if photo else "pymupdf", "parser_version": "v0",
            "status": "failed" if photo else "empty", "created_at": "2026-01-01T00:00:00+00:00",
            "pages": [], "text_blocks": [], "tables": [], "key_value_pairs": [], "source_references": [],
            "warnings": [{"code": code, "message": "No extractable text.", "severity": "warning"}],
            "raw_artifact_uri": None})


@pytest.fixture
def env(tmp_path: Path, act_as, run_queue) -> Iterator[dict]:
    storage = LocalStorageService(tmp_path / "uploads")
    documents = DocumentUploadService(storage_service=storage, document_repository=InMemoryDocumentRepository(),
                                      clock=lambda: "2026-01-01T00:00:00+00:00")
    pipeline_runs = InMemoryPipelineRunRepository()
    results = InMemoryExtractionResultRepository()
    originals = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service)
    client = TestClient(app)
    act_as("org_member", ORG_A)

    def read(name: str, body: bytes, mime: str, **services: Any) -> dict:
        """Upload a document and read it inline through a pipeline built with ``services``."""

        pipeline = PipelineOrchestrationService(pipeline_repository=pipeline_runs,
                                                extraction_result_repository=results, **services)
        documents_api.configure_services(upload_service=documents, pipeline_service=pipeline,
                                         storage_service=storage)
        uploaded = client.post("/v1/engagements/ENG-1/documents/upload", files={"file": (name, body, mime)})
        assert uploaded.status_code == 200, uploaded.text
        document = uploaded.json()
        run = client.post(f"/v1/documents/{document['document_id']}/processing-runs",
                          json={"canonical_type_id_override": FUEL} if "target_service" in services else {})
        assert run.status_code == 200, run.text
        return {"document": document, "run": assert_contract(run.json())}

    try:
        yield {"client": client, "read": read, "pipeline_runs": pipeline_runs}
    finally:
        documents_api.configure_services(upload_service=originals[0], pipeline_service=originals[1],
                                         storage_service=originals[2])


def listed(env: dict) -> dict[str, dict]:
    response = env["client"].get("/v1/engagements/ENG-1/documents")
    assert response.status_code == 200, response.text
    return {d["file_name"]: d for d in response.json()["items"]}


def runs_listed(env: dict) -> dict[str, dict]:
    response = env["client"].get("/v1/engagements/ENG-1/processing-runs")
    assert response.status_code == 200, response.text
    return {r["document_id"]: assert_contract(r) for r in response.json()["items"]}


def test_a_scan_needing_ocr_is_the_same_halt_as_a_pdf_or_a_photo(env: dict) -> None:
    pdf = env["read"]("SC-X_scan_no_text.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf", parser_service=ScanParser("pdf"))
    png = env["read"]("PHOTO-X.png", PNG, "image/png", parser_service=ScanParser("png"))
    for read in (pdf, png):
        run = read["run"]
        assert (run["status"], run["error_code"], run["error"]) == ("completed", None, None)
        assert (run["halted"], run["halt_code"], run["halt_reason"]) == (True, "ocr_required", OCR_MESSAGE)
        recorded = env["pipeline_runs"].get_by_id(run["pipeline_run_id"])
        assert recorded["status"] == "partial" and recorded["halt_reason"]["code"] == "ocr_required"
    found = listed(env)
    for name in ("SC-X_scan_no_text.pdf", "PHOTO-X.png"):
        document = found[name]
        assert document["processing_status"] == "completed"  # the reader finished: unchanged
        assert (document["halted"], document["halt_code"], document["halt_reason"]) == (True, "ocr_required", OCR_MESSAGE)
    runs = runs_listed(env)
    for read in (pdf, png):
        listed_run = runs[read["document"]["document_id"]]
        assert (listed_run["status"], listed_run["halted"], listed_run["halt_code"]) == ("completed", True, "ocr_required")
    single = env["client"].get(f"/v1/documents/{png['document']['document_id']}").json()
    assert (single["halted"], single["halt_code"]) == (True, "ocr_required")
    fetched = env["client"].get(f"/v1/processing-runs/{png['run']['run_id']}").json()
    assert (fetched["halted"], fetched["halt_code"], fetched["halt_reason"]) == (True, "ocr_required", OCR_MESSAGE)


def test_a_type_with_no_field_list_says_no_values_can_be_read_yet(env: dict) -> None:
    read = env["read"]("odd-type-record.txt", BILL, "text/plain", target_service=FakeTargetService([]))
    assert read["run"]["status"] == "completed"
    assert (read["run"]["halted"], read["run"]["halt_code"], read["run"]["halt_reason"]) == (
        True, "no_extraction_targets", NO_FIELDS_MESSAGE)
    document = listed(env)["odd-type-record.txt"]
    assert (document["processing_status"], document["halted"], document["halt_code"]) == (
        "completed", True, "no_extraction_targets")


def test_a_normal_completed_document_is_not_marked(env: dict) -> None:
    read = env["read"]("ordinary-bill.txt", BILL, "text/plain")
    assert read["run"]["status"] == "completed"
    assert (read["run"]["halted"], read["run"]["halt_code"], read["run"]["halt_reason"]) == (False, None, None)
    document = listed(env)["ordinary-bill.txt"]
    assert (document["processing_status"], document["halted"], document["halt_code"], document["halt_reason"]) == (
        "completed", False, None, None)
    assert runs_listed(env)[read["document"]["document_id"]]["halted"] is False
