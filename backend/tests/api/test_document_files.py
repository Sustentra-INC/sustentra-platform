"""S1-BE-001: extraction-result/latest, download and preview."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.api import documents as documents_api
from backend.app.main import app
from backend.app.repositories.document_repository import InMemoryDocumentRepository
from backend.app.repositories.extraction_result_repository import (
    InMemoryExtractionResultRepository,
    JsonlExtractionResultRepository,
)
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.api.conftest import ORG_A, ORG_B

BILL = b"Fuel Type: Natural Gas\nTotal Usage: 120 therms\nService Period: 01/01/2024 - 01/31/2024\n"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
HTML = b"<html><script>alert(document.cookie)</script></html>"

# The fields `features/s1/adapters/fieldAdapter.ts` reads from each candidate.
ADAPTER_FIELDS = {"candidate_id", "evidence_id", "document_id", "field_name", "display_label",
                  "normalized_value", "unit", "confidence", "validation_flags", "source_reference"}


@pytest.fixture
def env(tmp_path: Path, act_as) -> Iterator[dict]:
    storage = LocalStorageService(tmp_path / "uploads")
    repository = InMemoryDocumentRepository()
    documents = DocumentUploadService(storage_service=storage, document_repository=repository,
                                      clock=lambda: "2026-01-01T00:00:00+00:00")
    results = InMemoryExtractionResultRepository()
    pipeline = PipelineOrchestrationService(pipeline_repository=InMemoryPipelineRunRepository(),
                                            extraction_result_repository=results)
    originals = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service)
    documents_api.configure_services(upload_service=documents, pipeline_service=pipeline, storage_service=storage)
    client = TestClient(app)

    def upload(name: str, body: bytes, mime: str, org=ORG_A, evidence_id: str | None = None) -> dict:
        act_as("org_member", org)
        data = {"evidence_id": evidence_id} if evidence_id else {}
        response = client.post("/v1/engagements/ENG-1/documents/upload", files={"file": (name, body, mime)},
                               data=data)
        assert response.status_code == 200, response.text
        return response.json()

    def stored(name: str, body: bytes, mime: str) -> dict:
        # A file the upload route now refuses (no parser reads it), stored the way older
        # uploads were, so serving it back is still covered.
        act_as("org_member", ORG_A)
        return documents.upload_document(engagement_id="ENG-1", file_name=name, content=body, mime_type=mime,
                                         document_role="source_evidence", uploaded_by="dev@example.com",
                                         org_id=str(ORG_A))

    def process(document: dict, org=ORG_A, **payload) -> dict:
        act_as("org_member", org)
        response = client.post(f"/v1/documents/{document['document_id']}/pipeline/process", json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    try:
        yield {"client": client, "act_as": act_as, "upload": upload, "stored": stored, "process": process,
               "storage": storage, "repository": repository, "results": results}
    finally:
        documents_api.configure_services(upload_service=originals[0], pipeline_service=originals[1],
                                         storage_service=originals[2])


def url(document: dict, what: str) -> str:
    return f"/v1/documents/{document['document_id']}/{what}"


# --- extraction-result/latest ---------------------------------------------------------------
def test_latest_extraction_result_matches_the_frontend_adapter(env: dict) -> None:
    doc = env["upload"]("bill.txt", BILL, "text/plain")
    processed = env["process"](doc, canonical_type_id_override="CT-S1-FUELQTY")

    response = env["client"].get(url(doc, "extraction-result/latest"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["document_id"] == doc["document_id"]
    assert body["evidence_id"] == doc["evidence_id"]
    assert body["canonical_type_id"] == "CT-S1-FUELQTY"
    assert body["pipeline_run_id"] == processed["pipeline_run"]["pipeline_run_id"]
    assert body["candidate_count"] == len(body["items"]) > 0
    # what the read stored, plus the one thing the page sends back with a decision: when that read was stored (PRO-135),
    # and how the document prints a unit that was converted (PRO-161)
    (stored,) = env["results"].list_by_document(doc["document_id"])
    assert {item["read_at"] for item in body["items"]} == {stored["created_at"]}
    assert ([{k: v for k, v in item.items() if k not in ("read_at", "printed_unit")} for item in body["items"]]
            == processed["extraction_result"]["items"])
    for item in body["items"]:
        assert ADAPTER_FIELDS <= set(item), ADAPTER_FIELDS - set(item)
        assert item["document_id"] == doc["document_id"]
    quantity = next(i for i in body["items"] if i["field_name"] == "activity_quantity")
    assert quantity["normalized_value"] is not None and "120" in str(quantity["raw_value"])
    assert {i["field_name"]: i["printed_unit"] for i in body["items"] if "printed_unit" in i} == {"activity_quantity": "therms"}


def test_latest_is_the_most_recent_run(env: dict) -> None:
    doc = env["upload"]("bill.txt", BILL, "text/plain")
    env["process"](doc, canonical_type_id_override="CT-S1-FUELQTY")
    second = env["process"](doc, canonical_type_id_override="CT-S1-FUELQTY")
    body = env["client"].get(url(doc, "extraction-result/latest")).json()
    assert body["pipeline_run_id"] == second["pipeline_run"]["pipeline_run_id"]
    assert len(env["results"].list_by_document(doc["document_id"])) == 2


def test_a_halted_run_is_the_latest_result_with_no_candidates(env: dict) -> None:
    doc = env["upload"]("notes.txt", b"nothing to see here", "text/plain")
    processed = env["process"](doc)
    body = env["client"].get(url(doc, "extraction-result/latest")).json()
    assert body["pipeline_run_id"] == processed["pipeline_run"]["pipeline_run_id"]
    assert body["items"] == [] and body["candidate_count"] == 0


def test_no_result_before_processing_or_without_persisting(env: dict) -> None:
    doc = env["upload"]("bill.txt", BILL, "text/plain")
    assert env["client"].get(url(doc, "extraction-result/latest")).status_code == 404
    env["process"](doc, canonical_type_id_override="CT-S1-FUELQTY", persist_run=False)
    response = env["client"].get(url(doc, "extraction-result/latest"))
    assert response.status_code == 404
    assert response.json()["detail"] == "Extraction result not found."


def test_results_are_stored_in_jsonl_by_default(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    service = PipelineOrchestrationService()
    assert isinstance(service._extraction_result_repository, JsonlExtractionResultRepository)
    service._extraction_result_repository.save({"document_id": "D", "items": []})
    assert (tmp_path / "local-data/extraction-results/extraction_results.jsonl").exists()
    assert service.list_extraction_results_by_document("D") == [{"document_id": "D", "items": []}]


# --- download / preview ---------------------------------------------------------------------
def test_download_is_an_attachment_with_the_original_bytes(env: dict) -> None:
    doc = env["upload"]("March bill.pdf", PDF, "application/pdf")
    response = env["client"].get(url(doc, "download"))
    assert response.status_code == 200
    assert response.content == PDF
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["content-disposition"] == 'attachment; filename="March_bill.pdf"'
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "sandbox" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "private, no-store"


def test_pdf_preview_is_inline_and_frameable_by_the_app_only(env: dict) -> None:
    doc = env["upload"]("bill.pdf", PDF, "application/pdf")
    response = env["client"].get(url(doc, "preview"))
    assert response.status_code == 200
    assert response.content == PDF
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline;")
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["content-security-policy"] == "frame-ancestors 'self'"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_image_preview_is_sandboxed(env: dict) -> None:
    doc = env["upload"]("meter.png", PNG, "image/png")
    response = env["client"].get(url(doc, "preview"))
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    csp = response.headers["content-security-policy"]
    assert "sandbox" in csp and "frame-ancestors 'self'" in csp and "default-src 'none'" in csp


def test_the_served_type_comes_from_the_bytes_not_the_upload(env: dict) -> None:
    # HTML claiming to be a PDF: never rendered as HTML, never previewed.
    doc = env["upload"]("bill.pdf", HTML, "application/pdf")
    assert env["client"].get(url(doc, "preview")).status_code == 415
    download = env["client"].get(url(doc, "download"))
    assert download.headers["content-type"] == "application/octet-stream"
    assert download.headers["content-disposition"].startswith("attachment;")
    # A real PDF uploaded as text/html is still served as a PDF.
    pdf = env["stored"]("x.html", PDF, "text/html")
    assert env["client"].get(url(pdf, "preview")).headers["content-type"] == "application/pdf"


@pytest.mark.parametrize(("name", "media"), [
    ("data.csv", "text/csv"),
    ("data.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ("page.html", "application/octet-stream"),
    ("logo.svg", "application/octet-stream"),
])
def test_other_files_download_but_do_not_preview(env: dict, name: str, media: str) -> None:
    doc = env["stored"](name, b"a,b\n1,2\n", "text/html")
    response = env["client"].get(url(doc, "download"))
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == media
    preview = env["client"].get(url(doc, "preview"))
    assert preview.status_code == 415
    assert preview.json()["detail"] == "Preview is not available for this file type."


def test_missing_file_is_404(env: dict) -> None:
    doc = env["upload"]("bill.pdf", PDF, "application/pdf")
    env["storage"].resolve_storage_uri(doc["storage_uri"]).unlink()
    for what in ("download", "preview"):
        response = env["client"].get(url(doc, what))
        assert response.status_code == 404
        assert response.json()["detail"] == "Stored document file is missing."


def test_a_record_pointing_into_another_orgs_folder_is_not_served(env: dict) -> None:
    theirs = env["upload"]("secret.pdf", PDF, "application/pdf", org=ORG_B)
    mine = env["upload"]("bill.pdf", PDF, "application/pdf")
    env["repository"].save({**mine, "storage_uri": theirs["storage_uri"]})  # e.g. a tampered record
    env["act_as"]("org_member", ORG_A)
    for what in ("download", "preview"):
        assert env["client"].get(url(mine, what)).status_code == 404


# --- auth and org scoping -------------------------------------------------------------------
def test_unknown_and_cross_org_documents_are_404(env: dict) -> None:
    doc = env["upload"]("bill.pdf", PDF, "application/pdf")
    env["process"](doc)
    client = env["client"]
    for what in ("extraction-result/latest", "download", "preview"):
        env["act_as"]("org_member", ORG_A)
        assert client.get(f"/v1/documents/DOC-NOPE/{what}").status_code == 404
        env["act_as"]("org_admin", ORG_B)
        response = client.get(url(doc, what))
        assert response.status_code == 404, what
        assert response.json()["detail"] == "Document not found."


def test_provider_admin_can_read_every_org(env: dict) -> None:
    doc = env["upload"]("bill.pdf", PDF, "application/pdf")
    env["process"](doc)
    env["act_as"]("provider_admin")
    for what in ("extraction-result/latest", "download", "preview"):
        assert env["client"].get(url(doc, what)).status_code == 200, what


def test_signed_out_is_401_on_both_mounts(env: dict) -> None:
    doc = env["upload"]("bill.pdf", PDF, "application/pdf")
    env["act_as"](None)
    for prefix in ("", "/api"):
        for what in ("extraction-result/latest", "download", "preview"):
            assert env["client"].get(prefix + url(doc, what)).status_code == 401


# --- unreadable documents are a 422 with the reason, not a 500 ---------------------------
def test_an_unreadable_pdf_is_a_422_with_the_reason(env: dict) -> None:
    doc = env["upload"]("scan.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")  # corrupt: no objects
    env["act_as"]("org_member", ORG_A)
    response = env["client"].post(url(doc, "pipeline/process"), json={})
    assert response.status_code == 422
    # The pipeline's own sentence (with what the parser said) stays in the run record.
    assert response.json()["detail"] == "File could not be read."

    client = env["client"]
    assert client.get(f"/v1/documents/{doc['document_id']}").json()["processing_status"] == "failed"
    result = client.get(url(doc, "extraction-result/latest")).json()
    assert result["items"] == [] and result["status"] == "failed"


def test_a_failed_run_without_a_halt_is_still_a_server_error() -> None:
    from backend.app.api.documents import failed_run_error

    halted = failed_run_error({"status": "failed", "halt_reason": {"code": "unreadable_document", "message": "Nope."}})
    assert (halted.status_code, halted.detail) == (422, "File could not be read.")
    raw = "Unsupported document type: the closest match was CT-S1-ONSGEN with confidence 0.41, below the 0.55 needed."
    unsupported = failed_run_error({"status": "failed", "halt_reason": {"code": "unsupported_document", "message": raw}})
    assert unsupported.detail == "We couldn't tell what kind of document this is. Choose its type in Supporting documents."
    # A code nobody mapped never falls back to the raw sentence.
    unknown = failed_run_error({"status": "failed", "halt_reason": {"code": "new_halt", "message": raw}})
    assert (unknown.status_code, "CT-S1" in str(unknown.detail)) == (422, False)
    # Sentences written to be acted on are kept.
    locked = failed_run_error({"status": "failed", "halt_reason": {"code": "password_protected", "message": "Ask for a copy."}})
    assert locked.detail == "Ask for a copy."
    broken = failed_run_error({"status": "failed", "errors": ["Parser crashed."]})
    assert (broken.status_code, broken.detail) == (500, ["Parser crashed."])
    assert failed_run_error({"status": "failed"}).detail == ["Pipeline run failed."]


# --- page images for the source pane -----------------------------------------------------------
def _real_pdf(pages: int = 2) -> bytes:
    import fitz

    with fitz.open() as pdf:
        for number in range(pages):
            pdf.new_page().insert_text((72, 72), f"Total Usage: 120 therms (page {number + 1})")
        return pdf.tobytes()


def test_pdf_pages_render_as_png_for_the_highlight(env: dict) -> None:
    doc = env["upload"]("bill.pdf", _real_pdf(2), "application/pdf")
    assert env["client"].get(url(doc, "pages")).json() == {"pages": 2, "kind": "pdf"}
    page = env["client"].get(url(doc, "pages/2/image"))
    assert page.status_code == 200
    assert page.headers["content-type"] == "image/png" and page.content.startswith(b"\x89PNG")
    assert page.headers["cache-control"] == "private, no-store"
    assert "sandbox" in page.headers["content-security-policy"]
    assert env["client"].get(url(doc, "pages/3/image")).status_code == 404
    assert env["client"].get(url(doc, "pages/0/image")).status_code == 404


def test_an_image_is_one_page_and_other_files_have_none(env: dict) -> None:
    image = env["upload"]("meter.png", PNG, "image/png")
    assert env["client"].get(url(image, "pages")).json() == {"pages": 1, "kind": "image"}
    assert env["client"].get(url(image, "pages/1/image")).headers["content-type"] == "image/png"
    csv = env["upload"]("data.csv", b"a,b\n1,2\n", "text/csv")
    assert env["client"].get(url(csv, "pages")).status_code == 415


def test_another_org_cannot_see_page_images(env: dict) -> None:
    doc = env["upload"]("bill.pdf", _real_pdf(1), "application/pdf")
    env["act_as"]("org_member", ORG_B)
    assert env["client"].get(url(doc, "pages")).status_code == 404
    assert env["client"].get(url(doc, "pages/1/image")).status_code == 404


# --- content: spreadsheets, CSV and Word/text, numbered the way the parsers number them ---------
def _xlsx() -> bytes:
    import io

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "2025 log"
    sheet["A1"], sheet["B1"], sheet["D1"] = "Date", "Site", "Gallons"
    sheet["A3"], sheet["B3"], sheet["D3"] = "02/10/2025", "Richmond", 450
    book.create_sheet("Notes")["C2"] = "Generator only"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_a_workbook_is_its_sheets_with_cell_positions(env: dict) -> None:
    doc = env["upload"]("log.xlsx", _xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response = env["client"].get(url(doc, "content"))
    assert response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
    body = response.json()
    log, notes = body["sheets"]
    assert body["kind"] == "sheets" and log["name"] == "2025 log"
    # Blank row 2 is left out, but the numbers stay the workbook's own; C stays an empty column.
    assert log["rows"] == [{"number": 1, "cells": ["Date", "Site", None, "Gallons"]},
                           {"number": 3, "cells": ["02/10/2025", "Richmond", None, "450"]}]
    assert notes["rows"] == [{"number": 2, "cells": [None, None, "Generator only"]}]


def _xls(**options) -> bytes:
    from backend.tests.adapters.parsers._xls_builder import xls_bytes

    return xls_bytes({"2025 log": [["Date", "Site", None, "Gallons"], [], ["02/10/2025", "Richmond", None, 450]],
                      "Notes": [[], [None, None, "Generator only"]]}, **options)


def test_an_excel_97_2003_workbook_is_drawn_like_the_same_xlsx(env: dict) -> None:
    xlsx = env["upload"]("log.xlsx", _xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    xls = env["upload"]("log.xls", _xls(), "application/vnd.ms-excel")
    response = env["client"].get(url(xls, "content"))
    assert response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
    assert response.json() == env["client"].get(url(xlsx, "content")).json()
    # An .xlsx saved with an .xls name is still drawn.
    renamed = env["upload"]("renamed.xls", _xlsx(), "application/vnd.ms-excel")
    assert env["client"].get(url(renamed, "content")).json()["sheets"][0]["name"] == "2025 log"


def _big_xlsx(rows: int = 5000, name: str = "Fuel log") -> bytes:
    import io

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = name
    for r in range(1, rows + 1):
        sheet.cell(row=r, column=1, value=f"row {r}")
        sheet.cell(row=r, column=3, value=r * 10)
    book.create_sheet("Other")["A1"] = "elsewhere"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _at(env: dict, doc: dict, sheet: str | None, cell: str | None):
    params = {k: v for k, v in (("sheet", sheet), ("cell", cell)) if v is not None}
    return env["client"].get(url(doc, "content"), params=params)


def test_a_cell_deep_in_a_large_sheet_opens_in_a_bounded_window(env: dict) -> None:
    doc = env["upload"]("big.xlsx", _big_xlsx(), XLSX_MIME)
    response = _at(env, doc, "Fuel log", "C3500")
    assert response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["focus"] == {"sheet": "Fuel log", "row": 3500, "column": 2, "cell": "C3500", "value": "35000"}
    assert [s["name"] for s in body["sheets"]] == ["Fuel log"]  # that sheet only
    sheet = body["sheets"][0]
    numbers = [r["number"] for r in sheet["rows"]]
    assert numbers == list(range(3400, 3601)) and len(numbers) <= 201
    assert (sheet["first_row"], sheet["last_row"], sheet["first_column"]) == (3400, 3600, 0)
    target = next(r for r in sheet["rows"] if r["number"] == 3500)
    assert target["cells"] == ["row 3500", None, "35000"]  # placed from first_column, as the workbook has them
    assert body["truncated"] is True


def test_the_first_and_last_row_and_a_blank_cell_inside_the_range(env: dict) -> None:
    doc = env["upload"]("big.xlsx", _big_xlsx(300), XLSX_MIME)
    first = _at(env, doc, "Fuel log", "A1").json()
    assert first["focus"]["value"] == "row 1" and first["sheets"][0]["rows"][0]["number"] == 1
    assert first["sheets"][0]["first_row"] == 1 and len(first["sheets"][0]["rows"]) == 201
    last = _at(env, doc, "Fuel log", "C300").json()
    assert last["focus"]["value"] == "3000"
    assert last["sheets"][0]["rows"][-1]["number"] == 300 and last["truncated"] is True  # rows above are cut
    blank = _at(env, doc, "Fuel log", "B7").json()  # a hole in the used range: still the focus, with no value
    assert blank["focus"] == {"sheet": "Fuel log", "row": 7, "column": 1, "cell": "B7", "value": None}
    assert 7 in [r["number"] for r in blank["sheets"][0]["rows"]]
    # Absolute references and lower case are the same cell.
    assert _at(env, doc, "Fuel log", "$c$300").json()["focus"]["cell"] == "C300"


def test_a_sheet_with_spaces_quotes_and_unicode_is_matched_exactly(env: dict) -> None:
    import io

    from openpyxl import Workbook

    book = Workbook()
    names = ["Fuel use 2025", "Bob's \"log\"", "Électricité ☀", "日本語 シート"]
    book.active.title = names[0]
    for name in names[1:]:
        book.create_sheet(name)
    for index, name in enumerate(names):
        book[name]["B2"] = f"in {index}"
    out = io.BytesIO()
    book.save(out)
    doc = env["upload"]("names.xlsx", out.getvalue(), XLSX_MIME)
    for index, name in enumerate(names):
        body = _at(env, doc, name, "B2").json()
        assert body["focus"]["value"] == f"in {index}" and body["sheets"][0]["name"] == name
    for wrong in ("Fuel use 2025 ", "FUEL USE 2025", "Electricite", "", "x" * 300, "Fuel use  2025"):
        response = _at(env, doc, wrong, "B2")
        assert (response.status_code, response.json()) == (404, {"detail": "sheet_not_found"}), wrong


@pytest.mark.parametrize("cell", ["", "12", "B", "B0", "B-1", "B12 ", " B12", "B1.5", "AB C1", "XFE1", "A1048577",
                                  "A0000000001", "٣A1", "A١", "B12\n", "A1:B2", "'B12", "ÅA1", "A" * 4000])
def test_a_cell_that_is_not_a_valid_a1_reference_is_422(env: dict, cell: str) -> None:
    doc = env["upload"]("big.xlsx", _big_xlsx(20), XLSX_MIME)
    response = _at(env, doc, "Fuel log", cell)
    assert (response.status_code, response.json()) == (422, {"detail": "invalid_cell"})


def test_a_cell_outside_the_used_range_and_other_bad_requests_are_coded(env: dict) -> None:
    doc = env["upload"]("big.xlsx", _big_xlsx(20), XLSX_MIME)
    for cell in ("A21", "A1048576", "D1", "XFD1"):
        response = _at(env, doc, "Fuel log", cell)
        assert (response.status_code, response.json()) == (422, {"detail": "cell_not_found"}), cell
    assert _at(env, doc, "Fuel log", "XFD1").status_code == 422  # far-right column, still a clean refusal
    assert (_at(env, doc, None, "B2").status_code, _at(env, doc, None, "B2").json()) == (422, {"detail": "sheet_required"})
    response = _at(env, doc, "Nope", "A1")
    assert (response.status_code, response.json()) == (404, {"detail": "sheet_not_found"})
    # A bad cell is reported before the sheet is looked up; a sheet alone opens the top of that sheet.
    assert _at(env, doc, "Nope", "zz").json() == {"detail": "invalid_cell"}
    top = _at(env, doc, "Other", None).json()
    assert "focus" not in top and top["sheets"][0]["rows"] == [{"number": 1, "cells": ["elsewhere"]}]


def test_a_far_column_is_windowed_and_the_response_stays_bounded(env: dict) -> None:
    import io

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Wide"
    for column in range(1, 301):
        sheet.cell(row=2, column=column, value=f"c{column}")
    out = io.BytesIO()
    book.save(out)
    doc = env["upload"]("wide.xlsx", out.getvalue(), XLSX_MIME)
    body = _at(env, doc, "Wide", "KA2").json()  # column 287
    assert body["focus"]["column"] == 286 and body["focus"]["value"] == "c287"
    window = body["sheets"][0]
    assert window["first_column"] == 256 and len(window["rows"][0]["cells"]) <= 60
    assert window["rows"][0]["cells"][286 - window["first_column"]] == "c287"


def test_opening_at_a_far_cell_reads_only_its_window_in_bounded_time(tmp_path: Path) -> None:
    """XFD1 and A1048576 on a large sheet are refused quickly, and a deep cell is read without padding the sheet."""

    import subprocess
    import sys

    from openpyxl import Workbook

    book = Workbook(write_only=True)
    sheet = book.create_sheet("Big")
    for r in range(1, 60_001):
        sheet.append([f"r{r}", None, r])
    path = tmp_path / "big.xlsx"
    book.save(path)
    script = (
        "import sys, time, json\n"
        "from pathlib import Path\n"
        "from backend.app.services.document_content_service import FocusError, document_content_at\n"
        "out = {}\n"
        "for cell in ('XFD1', 'A1048576', 'C45000', 'A1'):\n"
        "    t = time.perf_counter()\n"
        "    try:\n"
        "        r = document_content_at(Path(sys.argv[1]), None, 'Big', cell)\n"
        "        res = [r['focus']['value'], len(r['sheets'][0]['rows'])]\n"
        "    except FocusError as e:\n"
        "        res = e.code\n"
        "    out[cell] = [res, time.perf_counter() - t]\n"
        "print(json.dumps(out))\n"
    )
    done = subprocess.run([sys.executable, "-c", script, str(path)], capture_output=True, text=True, timeout=120,
                          cwd=Path(__file__).resolve().parents[3])
    assert done.returncode == 0, done.stderr
    import json

    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["XFD1"][0] == "cell_not_found" and out["A1048576"][0] == "cell_not_found"
    assert out["C45000"][0] == ["45000", 201] and out["A1"][0][0] == "r1"
    # (Opening the workbook, which the #406 guards read through once, is most of what is left.)
    # The point is "seconds, not minutes" (a full scan took ~14 min); CI runners are 2-3x slower than a laptop.
    assert all(seconds < 6.0 for _result, seconds in out.values()), out


def _without_dimension(cells: dict[str, str], ref: str | None = None) -> bytes:
    """A real .xlsx whose sheet has no ``<dimension>`` (some writers leave it out): the cells given, nothing else."""

    import io
    import re
    import zipfile

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Log"
    for address, value in cells.items():
        sheet[address] = value
    out = io.BytesIO()
    book.save(out)
    stripped = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(out.getvalue())) as source, zipfile.ZipFile(stripped, "w") as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                data = re.sub(rb"<dimension[^>]*/>", b"" if ref is None else f'<dimension ref="{ref}"/>'.encode(), data)
                assert (b"<dimension" in data) == (ref is not None)
            target.writestr(item, data)
    return stripped.getvalue()


def test_a_sheet_with_no_dimension_says_truncated_from_its_data_and_a_blank_cell_is_empty(env: dict) -> None:
    cells = {f"{c}{r}": f"{c}{r} v" for c in "AB" for r in range(1, 6)} | {"A500": "far"}
    del cells["B3"]  # a hole inside the data
    doc = env["upload"]("nodim.xlsx", _without_dimension(cells), XLSX_MIME)
    top = _at(env, doc, "Log", "A1").json()
    assert top["focus"]["value"] == "A1 v" and top["truncated"] is True  # data below the window: A500
    hole = _at(env, doc, "Log", "B3")
    assert hole.status_code == 200 and hole.json()["focus"] == {"sheet": "Log", "row": 3, "column": 1, "cell": "B3",
                                                                 "value": None}
    blank = _at(env, doc, "Log", "B300")  # nothing near it, but inside the used range (rows to 500, columns A:B)
    assert blank.status_code == 200 and blank.json()["focus"]["value"] is None
    assert [r["number"] for r in blank.json()["sheets"][0]["rows"]] == [300]  # an empty window: the cell's own row is still shown
    assert blank.json()["truncated"] is True  # rows above are cut, row 500 is below
    far = _at(env, doc, "Log", "A500").json()
    assert far["focus"]["value"] == "far" and far["sheets"][0]["last_row"] == 500  # the last row: nothing below
    for outside in ("C3", "A501", "A1048576", "XFD1"):  # beyond the used range: still refused
        refused = _at(env, doc, "Log", outside)
        assert (refused.status_code, refused.json()) == (422, {"detail": "cell_not_found"}), outside


def test_a_lone_a1_dimension_is_no_dimension_and_every_cell_is_found(env: dict) -> None:
    cells = {f"{c}{r}": f"{c}{r} v" for c in "AB" for r in range(1, 6)} | {"A500": "far"}
    doc = env["upload"]("lone.xlsx", _without_dimension(cells, ref="A1"), XLSX_MIME)
    assert _at(env, doc, "Log", "A500").json()["focus"]["value"] == "far"
    assert _at(env, doc, "Log", "B3").json()["focus"]["value"] == "B3 v"
    top = _at(env, doc, "Log", "A1").json()
    assert top["truncated"] is True and [r["number"] for r in top["sheets"][0]["rows"]] == [1, 2, 3, 4, 5]
    assert _at(env, doc, "Log", "B300").json()["focus"]["value"] is None
    assert _at(env, doc, "Log", "A501").status_code == 422


def test_a_wide_sheet_with_no_dimension_opens_in_bounded_time(tmp_path: Path) -> None:
    """60,000 rows x 40 columns, no dimension: the scan past the window reads only the window's columns, so it costs
    at most about what the workbook guard's own pass over the sheet costs (measured here, so a slow runner does not matter)."""

    import subprocess
    import sys

    from openpyxl import Workbook

    book = Workbook(write_only=True)
    sheet = book.create_sheet("Wide")
    for r in range(1, 60_001):
        sheet.append([f"r{r}c{c}" for c in range(40)])
    path = tmp_path / "wide.xlsx"
    book.save(path)
    script = (
        "import sys, time, json\n"
        "from pathlib import Path\n"
        "from backend.app.services.document_content_service import FocusError, document_content_at\n"
        "from backend.app.adapters.parsers.excel_parser import read_only_workbook\n"
        "t = time.perf_counter(); wb = read_only_workbook(Path(sys.argv[1]))\n"
        "n = sum(1 for _ in wb['Wide'].iter_rows(values_only=True)); wb.close(); base = time.perf_counter() - t\n"
        "out = {'base': base, 'rows': n}\n"
        "for cell in ('A1', 'AM45000'):\n"
        "    t = time.perf_counter(); r = document_content_at(Path(sys.argv[1]), None, 'Wide', cell)\n"
        "    out[cell] = [r['focus']['value'], time.perf_counter() - t]\n"
        "print(json.dumps(out))\n"
    )
    done = subprocess.run([sys.executable, "-c", script, str(path)], capture_output=True, text=True, timeout=300,
                          cwd=Path(__file__).resolve().parents[3])
    assert done.returncode == 0, done.stderr
    import json

    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["rows"] == 60_000 and out["A1"][0] == "r1c0"
    assert out["AM45000"][0] == "r45000c38"
    assert all(out[c][1] < 3 * out["base"] + 5 for c in ("A1", "AM45000")), out


def test_a_short_sheet_with_no_dimension_is_not_truncated(env: dict) -> None:
    cells = {f"{c}{r}": f"{c}{r} v" for c in "AB" for r in range(1, 6)}
    doc = env["upload"]("nodim.xlsx", _without_dimension(cells), XLSX_MIME)
    body = _at(env, doc, "Log", "A1").json()
    assert body["truncated"] is False and [r["number"] for r in body["sheets"][0]["rows"]] == [1, 2, 3, 4, 5]
    assert _at(env, doc, "Log", "A6").status_code == 422


def test_an_excel_97_2003_workbook_opens_at_a_cell_like_the_xlsx(env: dict) -> None:
    xls = env["upload"]("log.xls", _xls(), "application/vnd.ms-excel")
    xlsx = env["upload"]("log.xlsx", _xlsx(), XLSX_MIME)
    from_xls, from_xlsx = _at(env, xls, "2025 log", "D3").json(), _at(env, xlsx, "2025 log", "D3").json()
    assert from_xls["focus"]["value"] == "450" and from_xls == from_xlsx
    assert (_at(env, xls, "Missing", "D3").status_code, _at(env, xls, "2025 log", "A50").json()) == (
        404, {"detail": "cell_not_found"})
    renamed = env["upload"]("renamed.xls", _xlsx(), "application/vnd.ms-excel")
    assert _at(env, renamed, "2025 log", "B3").json()["focus"]["value"] == "Richmond"


def test_only_a_workbook_opens_at_a_cell(env: dict) -> None:
    csv = env["upload"]("log.csv", b"a,b\n1,2\n", "text/csv")
    text = env["upload"]("bill.txt", b"Acme Gas\n", "text/plain")
    for doc in (csv, text):
        response = _at(env, doc, "Sheet1", "A1")
        assert (response.status_code, response.json()) == (422, {"detail": "focus_not_supported"})
    pdf = env["upload"]("bill.pdf", _real_pdf(1), "application/pdf")
    assert _at(env, pdf, "Sheet1", "A1").status_code == 415
    # Without sheet or cell nothing changes for these callers.
    assert env["client"].get(url(csv, "content")).json()["sheets"][0]["rows"][0] == {"number": 1, "cells": ["a", "b"]}


def test_a_workbook_the_guards_refuse_is_422_at_a_cell_too(env: dict, monkeypatch) -> None:
    from backend.app.services import document_content_service as content

    doc = env["upload"]("big.xlsx", _big_xlsx(20), XLSX_MIME)
    monkeypatch.setattr(content, "read_only_workbook", lambda path: (_ for _ in ()).throw(content.WorkbookUnsafe("x")))
    response = _at(env, doc, "Fuel log", "A1")
    assert response.status_code == 422 and "safely" in response.json()["detail"]
    damaged = env["upload"]("bad.xlsx", b"PK\x03\x04 not a workbook", XLSX_MIME)
    monkeypatch.undo()
    assert _at(env, damaged, "Fuel log", "A1").status_code == 422


def test_another_org_and_a_client_cannot_open_a_document_at_a_cell(env: dict) -> None:
    doc = env["upload"]("big.xlsx", _big_xlsx(20), XLSX_MIME)
    env["act_as"]("org_member", ORG_B)
    response = _at(env, doc, "Fuel log", "A1")
    assert (response.status_code, response.json()["detail"]) == (404, "Document not found.")
    env["act_as"]("org_member", ORG_A)
    assert _at(env, doc, "Fuel log", "A1").status_code == 200
    env["act_as"]("provider_admin", None)
    assert _at(env, doc, "Fuel log", "A1").status_code == 200
    env["act_as"]("client", ORG_A)
    assert _at(env, doc, "Fuel log", "A1").status_code == 404


def test_an_xls_that_cannot_be_read_says_why(env: dict) -> None:
    from backend.app.adapters.parsers.xls_parser import NOT_A_LEGACY_WORKBOOK, PASSWORD_PROTECTED

    page = env["upload"]("export.xls", b"<html><table><tr><td>450</td></tr></table></html>", "application/vnd.ms-excel")
    response = env["client"].get(url(page, "content"))
    assert (response.status_code, response.json()["detail"]) == (422, NOT_A_LEGACY_WORKBOOK)
    locked = env["upload"]("locked.xls", _xls(encrypted=True), "application/vnd.ms-excel")
    response = env["client"].get(url(locked, "content"))
    assert (response.status_code, response.json()["detail"]) == (422, PASSWORD_PROTECTED)
    damaged = env["upload"]("damaged.xls", _xls()[:700], "application/vnd.ms-excel")
    assert env["client"].get(url(damaged, "content")).status_code == 422


def test_an_xls_with_an_invalid_sector_size_is_422_not_500(env: dict) -> None:
    import struct

    # Sector shift 0/1 used to raise struct.error out of the content route (a 500).
    for shift in (0, 1):
        data = bytearray(_xls())
        data[30:32] = struct.pack("<H", shift)
        doc = env["upload"](f"bad{shift}.xls", bytes(data), "application/vnd.ms-excel")
        assert env["client"].get(url(doc, "content")).status_code == 422


def test_an_xls_whose_sheets_run_past_its_workbook_stream_is_422(env: dict) -> None:
    from backend.app.adapters.parsers.xls_parser import DAMAGED_SHEETS
    from backend.tests.adapters.parsers._xls_builder import past_the_stream_xls

    # Sheets starting in the stream's last bytes (same or adjacent offsets), or a sheet with no
    # EOF before the stream's end, made xlrd read what follows the stream in the file.
    for shape in ("identical", "adjacent", "no_eof"):
        doc = env["upload"](f"past_{shape}.xls", past_the_stream_xls(shape), "application/vnd.ms-excel")
        response = env["client"].get(url(doc, "content"))
        assert (response.status_code, response.json()["detail"]) == (422, DAMAGED_SHEETS)


def test_processing_a_password_protected_workbook_halts_with_what_to_ask_for(env: dict) -> None:
    wording = ("This file is password-protected, so it could not be read. Ask the client for a copy without a "
               "password.")
    doc = env["upload"]("locked.xls", _xls(encrypted=True), "application/vnd.ms-excel")
    env["act_as"]("org_member", ORG_A)
    response = env["client"].post(url(doc, "pipeline/process"), json={})
    assert (response.status_code, response.json()["detail"]) == (422, wording)
    # The source pane says the same, in the same words.
    content = env["client"].get(url(doc, "content"))
    assert (content.status_code, content.json()["detail"]) == (422, wording)
    result = env["client"].get(url(doc, "extraction-result/latest")).json()
    assert result["items"] == [] and result["status"] == "failed"


def test_an_encrypted_email_halts_as_password_protected_with_what_to_do(env: dict) -> None:
    encrypted = (b'From: a@example.com\r\nSubject: s\r\nContent-Type: application/pkcs7-mime; smime-type=enveloped-data;'
                 b' name="smime.p7m"\r\nContent-Transfer-Encoding: base64\r\n\r\nMIAGCSqGSIb3DQEHA6CA\r\n')
    wording = ("This email is encrypted. Ask the client to send it without encryption, or upload its attachments "
               "on their own.")
    doc = env["upload"]("locked.eml", encrypted, "message/rfc822")
    env["act_as"]("org_member", ORG_A)
    response = env["client"].post(url(doc, "pipeline/process"), json={})
    assert (response.status_code, response.json()["detail"]) == (422, wording)
    content = env["client"].get(url(doc, "content"))
    assert (content.status_code, content.json()["detail"]) == (422, wording)


def test_an_email_is_its_lines_numbered_as_the_parser_numbers_them(env: dict) -> None:
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"] = "Acme Gas <billing@acme.example>"
    message["Subject"] = "Your February bill"
    message.set_content("Fuel Type: Natural Gas\n\nTotal Usage: 120 therms\n")
    message.add_attachment(b"%PDF", maintype="application", subtype="pdf", filename="bill.pdf")
    doc = env["upload"]("Fwd February bill.eml", message.as_bytes(), "message/rfc822")

    response = env["client"].get(url(doc, "content"))
    assert response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
    lines = ["From: Acme Gas <billing@acme.example>", "Subject: Your February bill", "Fuel Type: Natural Gas",
             "Total Usage: 120 therms", "Attachments: bill.pdf"]
    assert response.json() == {"kind": "lines", "lines": lines, "truncated": False}

    # Line n of the pane is the parser's block n.
    from backend.app.adapters.parsers.email_parser import EmailParser

    stored = env["storage"].resolve_storage_uri(doc["storage_uri"])
    blocks = EmailParser().parse(stored, document_id="D", processing_run_id="R")["text_blocks"]
    assert [(b["block_id"], b["text"]) for b in blocks] == [(f"email_parser-p1-b{n}", line)
                                                            for n, line in enumerate(lines, start=1)]

    renamed_msg = env["upload"]("note.eml", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "message/rfc822")
    response = env["client"].get(url(renamed_msg, "content"))
    assert response.status_code == 422 and "Outlook message (.msg)" in response.json()["detail"]


def test_csv_rows_keep_their_line_numbers_and_text_is_its_non_empty_lines(env: dict) -> None:
    csv = env["upload"]("log.csv", b"Date,Gallons\n\n02/10/2025,450\n", "text/csv")
    body = env["client"].get(url(csv, "content")).json()
    assert body["sheets"][0]["rows"] == [{"number": 1, "cells": ["Date", "Gallons"]},
                                         {"number": 3, "cells": ["02/10/2025", "450"]}]
    text = env["upload"]("bill.txt", b"Acme Gas\n\nTotal Usage: 120 therms\n", "text/plain")
    assert env["client"].get(url(text, "content")).json() == {
        "kind": "lines", "lines": ["Acme Gas", "Total Usage: 120 therms"], "truncated": False}


def test_pages_and_unreadable_files_have_no_content(env: dict) -> None:
    pdf = env["upload"]("bill.pdf", _real_pdf(1), "application/pdf")
    assert env["client"].get(url(pdf, "content")).status_code == 415
    broken = env["upload"]("bill.docx", b"not a zip", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert env["client"].get(url(broken, "content")).status_code == 422
    csv = env["upload"]("log.csv", b"a,b\n", "text/csv")
    env["act_as"]("org_member", ORG_B)
    assert env["client"].get(url(csv, "content")).status_code == 404


def test_content_stays_bounded_whatever_the_file_holds(env: dict, monkeypatch) -> None:
    from backend.app.services import document_content_service as content

    monkeypatch.setattr(content, "MAX_CELLS", 3)
    many = env["upload"]("many.csv", b"a,b\n1,2\n3,4\n5,6\n", "text/csv")
    body = env["client"].get(url(many, "content")).json()
    assert body["truncated"] is True and [r["number"] for r in body["sheets"][0]["rows"]] == [1]
    monkeypatch.setattr(content, "MAX_LINE_CHARS", 10)
    long_line = env["upload"]("long.txt", b"x" * 50 + b"\nshort\n", "text/plain")
    body = env["client"].get(url(long_line, "content")).json()
    assert body["lines"][0] == "x" * 10 + "…" and body["truncated"] is True


def test_a_doc_uploads_is_read_as_lines_and_an_encrypted_one_halts(env: dict) -> None:
    from backend.app.adapters.parsers.xls_parser import PASSWORD_PROTECTED
    from backend.tests.adapters.parsers._doc_builder import Table, doc_bytes

    body = ["Account Number: 12-345", Table([["Month", "Therms"], ["January", "120"]])]
    doc = env["upload"]("old bill.doc", doc_bytes(body), "application/msword")
    response = env["client"].get(url(doc, "content"))
    assert response.status_code == 200
    assert response.json() == {"kind": "lines", "lines": ["Account Number: 12-345", "Month\tTherms", "January\t120"],
                               "truncated": False}

    locked = env["upload"]("locked.doc", doc_bytes(body, encrypted=True), "application/msword")
    env["act_as"]("org_member", ORG_A)
    processed = env["client"].post(url(locked, "pipeline/process"), json={})
    assert (processed.status_code, processed.json()["detail"]) == (422, PASSWORD_PROTECTED)
    content = env["client"].get(url(locked, "content"))
    assert (content.status_code, content.json()["detail"]) == (422, PASSWORD_PROTECTED)


def test_a_msg_uploads_reads_as_lines_and_an_encrypted_one_halts(env: dict) -> None:
    from backend.app.adapters.parsers.email_reader import ENCRYPTED_EMAIL
    from backend.tests.adapters.parsers._msg_builder import OID_ENVELOPED_DATA, Attachment, Message, cms, msg_bytes

    plain = msg_bytes(Message(subject="Your February bill", sender_smtp="billing@acme.example",
                              body="Total Usage: 120 therms", attachments=[Attachment("bill.pdf", b"%PDF-1.4")]))
    doc = env["upload"]("Fwd February bill.msg", plain, "application/vnd.ms-outlook")
    body = env["client"].get(url(doc, "content")).json()
    assert body == {"kind": "lines", "lines": ["From: billing@acme.example", "Subject: Your February bill",
                                               "Total Usage: 120 therms", "Attachments: bill.pdf"],
                    "truncated": False}

    locked = msg_bytes(Message(subject="Secret", body="x", message_class="IPM.Note.SMIME",
                               attachments=[Attachment("smime.p7m", cms(OID_ENVELOPED_DATA))]))
    doc = env["upload"]("locked.msg", locked, "message/rfc822")
    env["act_as"]("org_member", ORG_A)
    response = env["client"].post(url(doc, "pipeline/process"), json={})
    assert (response.status_code, response.json()["detail"]) == (422, ENCRYPTED_EMAIL)


def test_the_content_route_sends_every_tab_and_one_whole_sheet_when_asked(env: dict) -> None:
    import io

    from openpyxl import Workbook

    book = Workbook()
    book.active.title = "Log"
    book.active["A1"] = "x"
    book.create_sheet("Blank")
    out = io.BytesIO()
    book.save(out)
    doc = env["upload"]("two.xlsx", out.getvalue(), XLSX_MIME)
    assert [s["name"] for s in env["client"].get(url(doc, "content")).json()["sheets"]] == ["Log", "Blank"]
    one = env["client"].get(url(doc, "content"), params={"sheet": "Log", "whole": "true"}).json()
    assert one == {"kind": "sheets", "sheets": [{"name": "Log", "columns": 1,
                                                 "rows": [{"number": 1, "cells": ["x"]}]}], "truncated": False}
