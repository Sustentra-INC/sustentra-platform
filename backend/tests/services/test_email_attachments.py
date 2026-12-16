"""B7: an email's attachments are read as documents of their own; the email counts nothing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from email import message_from_bytes, policy
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest

from backend.app.repositories.document_repository import InMemoryDocumentRepository
from backend.app.repositories.extraction_result_repository import InMemoryExtractionResultRepository
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.repositories.processing_run_repository import InMemoryProcessingRunRepository
from backend.app.services import document_audit
from backend.app.services import document_split as ds
from backend.app.services.document_processing_service import DocumentProcessingService, RunParams
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService

ORG = "aaaaaaaa-0000-4000-8000-00000000000a"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
GALLONS = (612, 588, 640, 625, 655, 630, 648, 662, 619, 644, 601, 579)
CSV = ("month,facility,propane_gallons,use\r\n"
       + "".join(f"2025-{m:02d},Halvorsen Fresno DC,{g},Forklift cylinders (LPG)\r\n" for m, g in enumerate(GALLONS, 1))
       + "SAMPLE – FICTIONAL\r\n").encode("utf-8")


def eml(attachments: list[tuple[str, str, str, bytes]], body: str = "Attached is our monthly propane use at Fresno DC.") -> bytes:
    message = EmailMessage()
    message["From"] = "Dana <dana@example.com>"
    message["To"] = "ghg@example.com"
    message["Subject"] = "Fresno DC propane use for 2025"
    message.set_content(body + "\n\nSAMPLE – FICTIONAL")
    for name, maintype, subtype, data in attachments:
        if subtype == "rfc822":  # a message attached as a message
            message.add_attachment(message_from_bytes(data, policy=policy.default), filename=name)
        else:
            message.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return message.as_bytes()


@dataclass
class World:
    service: DocumentProcessingService
    runs: InMemoryProcessingRunRepository
    uploads: DocumentUploadService
    pipeline: PipelineOrchestrationService
    results: InMemoryExtractionResultRepository

    def upload(self, data: bytes, name: str = "Email_FresnoDC_Propane_2025.eml", mime: str = "message/rfc822") -> dict:
        return self.uploads.upload_document(engagement_id="ENG-1", file_name=name, content=data, mime_type=mime,
                                            document_role="source_evidence", uploaded_by="reader@example.com",
                                            org_id=ORG, batch_id="B-1")

    def read(self, document: dict, **params: Any) -> None:
        run, _ = self.service.request(document=document, org_id=ORG, requested_by="reader@example.com",
                                      params=RunParams(**params))
        started = self.runs.start(run, "reader:1", 600)
        assert started is not None
        self.service.finish(started, self.service.execute(started, resume=False), retry=False)

    def children(self, parent: dict) -> list[dict]:
        return self.uploads.list_children(parent["document_id"])

    def run_of(self, document_id: str) -> dict:
        run = self.pipeline.latest_run_for_document({"document_id": document_id})
        assert run is not None
        return run

    def items(self, document_id: str) -> list[dict]:
        results = self.results.list_by_document(document_id)
        return results[-1]["items"] if results else []


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    storage = LocalStorageService(tmp_path / "uploads")
    uploads = DocumentUploadService(storage_service=storage, document_repository=InMemoryDocumentRepository())
    results = InMemoryExtractionResultRepository()
    pipeline = PipelineOrchestrationService(pipeline_repository=InMemoryPipelineRunRepository(),
                                            extraction_result_repository=results)
    runs = InMemoryProcessingRunRepository(lambda: NOW)
    service = DocumentProcessingService(runs, uploads, pipeline, storage, worker_id="reader:1")
    monkeypatch.setattr(document_audit, "write_audit_event_in_own_transaction", lambda event: None)
    return World(service, runs, uploads, pipeline, results)


def test_a_csv_attachment_becomes_a_child_document_and_the_email_counts_nothing(world: World) -> None:
    parent = world.upload(eml([("FresnoDC_Propane_2025.csv", "text", "csv", CSV)]))
    world.read(parent)
    children = world.children(parent)
    assert [c["file_name"] for c in children] == ["FresnoDC_Propane_2025.csv"]
    child = children[0]
    assert child["parent_document_id"] == parent["document_id"] and child["mime_type"] == "text/csv"
    assert child["batch_id"] == "B-1" and child["org_id"] == ORG and child["engagement_id"] == "ENG-1"
    # the email: halted with a plain sentence, no type, no values (so no empty "to review" record)
    run = world.run_of(parent["document_id"])
    assert run["halt_reason"]["code"] == ds.HALT_SPLIT and run["canonical_type_id"] is None
    assert "FresnoDC_Propane_2025.csv" in run["halt_reason"]["message"]
    assert world.items(parent["document_id"]) == []
    assert world.uploads.get_document(parent["document_id"])["split_parts"] == 1
    # the attachment is read on its own (inline, once the email's run has ended; see the identity tests)
    world.service._read_attachments_inline(world.runs.latest_per_document("ENG-1")[0])
    assert world.uploads.get_document(child["document_id"])["processing_status"] == "completed"


def test_the_csv_gives_twelve_records_of_propane_and_its_footer_is_not_one(world: World) -> None:
    parent = world.upload(eml([("FresnoDC_Propane_2025.csv", "text", "csv", CSV)]))
    world.read(parent)
    child = world.children(parent)[0]
    world.read(child, canonical_type_id_override="CT-S1-MOBFUEL")
    items = world.items(child["document_id"])
    quantities = [i["normalized_value"] for i in items if i["field_name"] == "activity_quantity"]
    assert quantities == list(GALLONS) and sum(quantities) == 7503
    assert {i["unit"] for i in items if i["field_name"] == "activity_quantity"} == {"gal"}
    assert {i["normalized_value"] for i in items if i["field_name"] == "fuel_type"} == {"propane"}
    assert not any("FICTIONAL" in str(i.get("raw_value")) for i in items)


def test_the_forklift_csv_read_as_stationary_is_held_with_a_reason(world: World) -> None:
    # every row's use is "Forklift cylinders (LPG)": mobile combustion. Even when the type is chosen as stationary it is held
    parent = world.upload(eml([("FresnoDC_Propane_2025.csv", "text", "csv", CSV)]))
    world.read(parent)
    child = world.children(parent)[0]
    world.read(child, canonical_type_id_override="CT-S1-FUELQTY")
    items = world.items(child["document_id"])
    assert [i for i in items if i["field_name"] == "activity_quantity" and i["normalized_value"] is not None] == []
    reasons = str((world.run_of(child["document_id"]).get("halt_reason") or {}).get("message", ""))
    assert "forklift" in reasons.lower()


def test_every_supported_attachment_is_a_child_and_an_unsupported_one_is_not(world: World) -> None:
    pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
    attachments = [("a.csv", "text", "csv", CSV), ("b.pdf", "application", "pdf", pdf),
                   ("c.exe", "application", "octet-stream", b"MZ\x90\x00"), ("d.zip", "application", "zip", b"PK\x03\x04zz"),
                   ("e.xlsm", "application", "octet-stream", b"PK\x03\x04zz")]
    parent = world.upload(eml(attachments))
    world.read(parent)
    assert sorted(c["file_name"] for c in world.children(parent)) == ["a.csv", "b.pdf"]


def test_an_email_with_nothing_to_read_attached_is_read_as_before(world: World) -> None:
    for data in (eml([]), eml([("n.zip", "application", "zip", b"PK\x03\x04zz")])):
        parent = world.upload(data)
        world.read(parent)
        assert world.children(parent) == []
        run = world.run_of(parent["document_id"])
        assert not (run.get("halt_reason") or {}).get("code") == ds.HALT_SPLIT
        assert world.uploads.get_document(parent["document_id"]).get("split_parts") is None


def test_an_attachment_is_never_split_again_or_treated_as_an_email_with_attachments(world: World) -> None:
    inner = eml([("FresnoDC_Propane_2025.csv", "text", "csv", CSV)])
    parent = world.upload(eml([("forwarded.eml", "message", "rfc822", inner)]))
    world.read(parent)
    assert [c["file_name"] for c in world.children(parent)] == ["FresnoDC_Propane_2025.csv"]
