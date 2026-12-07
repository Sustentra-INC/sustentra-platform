"""C-1 through the real app and Postgres RLS: a document Sustentra's AI read only in part blocks the workpaper export and
the verification sign-off (409 ``partly_read_documents``) until a person resolves it: "reviewed as is" (a new route: writer,
note required, archived 409, audit event ``document_partial_accepted``), a full re-read, or withdrawing the document.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user)."""

from __future__ import annotations

import asyncio
import io
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook
from sqlalchemy import create_engine

from backend.app.api import documents as documents_api
from backend.app.core.db import to_sync_url
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.repositories.extraction_result_repository import PostgresExtractionResultRepository
from backend.app.repositories.pipeline_repository import PostgresPipelineRunRepository
from backend.app.repositories.processing_run_repository import ProcessingRunRepository
from backend.app.services.document_parts import LIMIT_REASON, read_in_part
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.postgres_file_store import PostgresFileStore
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    APP_URL,
    BASE,
    ORG_A,
    _admin,
    asyncpg,
    call,
    create,
    pytestmark,
    seeded,
)

@pytest.fixture(autouse=True)
def postgres_stores(seeded: None, tmp_path: Path) -> Iterator[None]:  # noqa: F811
    """The document and pipeline stores on Postgres as ``app_user`` (RLS on), as in production."""

    asyncio.run(_admin("TRUNCATE s1_documents, s1_document_files, s1_pipeline_runs, s1_extraction_results, "
                       "s1_processing_runs, workpaper_items"))
    engine = create_engine(to_sync_url(APP_URL or ""), pool_size=4, max_overflow=0)
    files = PostgresFileStore(cache_dir=tmp_path / "cache", engine=engine)
    uploads = DocumentUploadService(storage_service=files, document_repository=PostgresDocumentRepository(engine))
    pipeline = PipelineOrchestrationService(pipeline_repository=PostgresPipelineRunRepository(engine),
                                            extraction_result_repository=PostgresExtractionResultRepository(engine))
    original = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service,
                documents_api.current_run_repository())
    documents_api.configure_services(upload_service=uploads, pipeline_service=pipeline, storage_service=files,
                                     run_repository=ProcessingRunRepository(engine))
    try:
        yield
    finally:
        documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                         storage_service=original[2], run_repository=original[3])
        engine.dispose()


CUT = read_in_part("pages 12-40", LIMIT_REASON)
SENTENCE = "Read in part: pages 12-40 not read because this month's limit on Sustentra's AI and scans is reached."


def seed_document(engagement_id: str, doc: str, *warnings: str, run: str = "RUN-1", file_name: str | None = None) -> None:
    name = file_name or f"{doc}.pdf"
    record = {"org_id": str(ORG_A), "document_id": doc, "engagement_id": engagement_id,
              "file_name": name, "document_role": "source_evidence"}
    asyncio.run(_admin("INSERT INTO s1_documents (org_id, document_id, engagement_id, record) VALUES ($1, $2, $3, $4::jsonb) "
                       "ON CONFLICT DO NOTHING", ORG_A, doc, engagement_id, json.dumps(record)))
    seed_run(engagement_id, doc, *warnings, run=run)


def seed_run(engagement_id: str, doc: str, *warnings: str, run: str) -> None:
    record = {"org_id": str(ORG_A), "pipeline_run_id": run, "document_id": doc, "engagement_id": engagement_id,
               "status": "partial" if warnings else "completed", "warnings": list(warnings)}
    asyncio.run(_admin("INSERT INTO s1_pipeline_runs (org_id, pipeline_run_id, engagement_id, document_id, record) "
                       "VALUES ($1, $2, $3, $4, $5::jsonb)", ORG_A, run, engagement_id, doc, json.dumps(record)))


def sign(engagement_id: str, key: str = "verification") -> Any:
    return call("POST", f"{BASE}/{engagement_id}/signoffs", "a_member",
                {"target_type": "page", "target_key": key, "action": "sign"})


def export(engagement_id: str) -> Any:
    return call("GET", f"{BASE}/{engagement_id}/export", "a_member")


def accept(engagement_id: str, doc: str = "D", note: Any = "the missing pages are an appendix", token: str = "a_member") -> Any:
    return call("POST", f"{BASE}/{engagement_id}/documents/{doc}/partial-acceptance", token, {"note": note})


def events() -> list[Any]:
    return asyncio.run(_admin("SELECT actor_user_id, target_id, metadata::text AS metadata FROM audit_logs "
                              "WHERE event_type = 'document_partial_accepted' ORDER BY created_at"))


def summary(response: Any) -> dict[str, str]:
    sheet = load_workbook(io.BytesIO(response.content))["Summary"]
    return {str(a.value): str(b.value) for a, b in sheet.iter_rows(min_row=2, max_col=2)}


def refused(response: Any, *documents: str) -> None:
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["detail"] == "partly_read_documents"
    assert [d["document_id"] for d in body["documents"]] == list(documents)
    assert all(d["reason"] == SENTENCE and d["file_name"] == f"{d['document_id']}.pdf" for d in body["documents"])


def test_a_partly_read_document_blocks_sign_off_and_export_listing_it() -> None:
    engagement = create()["id"]
    seed_document(engagement, "B", CUT, run="RB")
    seed_document(engagement, "D", CUT, run="RD")
    seed_document(engagement, "WHOLE")  # read whole: never listed
    refused(sign(engagement), "B", "D")
    refused(export(engagement), "B", "D")
    # nothing was written by the refusals
    assert call("GET", f"{BASE}/{engagement}/signoffs", "a_member").json() == {"items": []}
    assert asyncio.run(_admin("SELECT count(*) AS n FROM audit_logs WHERE event_type = 'workpaper_exported'"))[0]["n"] == 0
    # the Methodology page depends on the methodology only: its sign-off is not held back
    assert sign(engagement, "methodology_review").status_code == 201


def test_without_a_partly_read_document_sign_off_and_export_are_as_before() -> None:
    engagement = create()["id"]
    seed_document(engagement, "D")
    assert sign(engagement).status_code == 201
    response = export(engagement)
    assert response.status_code == 200
    assert not [k for k in summary(response) if k.startswith(("INCOMPLETE", "Read in part"))]


def test_reviewed_as_is_lifts_it_for_that_read_and_is_audited_once() -> None:
    engagement = create()["id"]
    seed_document(engagement, "D", CUT)
    response = accept(engagement)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["document_id"] == "D" and body["pipeline_run_id"] == "RUN-1" and body["partly_read"] is True
    assert body["partly_read_resolved"]["by"] == "member@acme.test"
    assert body["partly_read_resolved"]["note"] == "the missing pages are an appendix" and body["partly_read_resolved"]["at"]
    (event,) = events()
    assert event["target_id"] == engagement
    assert json.loads(event["metadata"]) == {"document_id": "D", "pipeline_run_id": "RUN-1",
                                             "note": "the missing pages are an appendix"}
    # a second click changes nothing and logs nothing
    assert accept(engagement, note="again").json()["partly_read_resolved"] == body["partly_read_resolved"]
    assert len(events()) == 1
    # sign-off and export now go through, and the export Summary says who accepted what
    assert sign(engagement).status_code == 201
    response = export(engagement)
    assert response.status_code == 200
    (key, text) = next((k, v) for k, v in summary(response).items() if k.startswith("Read in part, accepted as is"))
    assert key.endswith("D.pdf") and "the missing pages are an appendix" in text and SENTENCE in text
    # the Evidence page's saved decision keeps the mark, even when a stale tab saves the document's decision again
    saved = call("PUT", f"{BASE}/{engagement}/workpaper-items/document/D", "a_member",
                 {"payload": {"documentId": "D", "note": "kept", "partialAccepted": None}})
    assert saved.status_code == 200 and saved.json()["payload"]["partialAccepted"]["note"].startswith("the missing")


def test_a_re_read_that_stops_again_needs_its_own_decision() -> None:
    engagement = create()["id"]
    seed_document(engagement, "D", CUT)
    assert accept(engagement).status_code == 200
    seed_run(engagement, "D", CUT, run="RUN-2")  # read again: stopped again
    refused(export(engagement), "D")
    assert accept(engagement, note="same pages again").json()["pipeline_run_id"] == "RUN-2"
    assert export(engagement).status_code == 200
    assert len(events()) == 2


def test_a_full_re_read_lifts_it_with_no_decision() -> None:
    engagement = create()["id"]
    seed_document(engagement, "D", CUT)
    refused(sign(engagement), "D")
    seed_run(engagement, "D", run="RUN-2")  # the latest read is whole
    assert sign(engagement).status_code == 201 and export(engagement).status_code == 200
    assert events() == []


def test_withdrawing_the_document_lifts_it() -> None:
    engagement = create()["id"]
    seed_document(engagement, "D", CUT)
    refused(export(engagement), "D")
    saved = call("PUT", f"{BASE}/{engagement}/workpaper-items/document/D", "a_member",
                 {"payload": {"documentId": "D", "disposition": "withdrawn"}})
    assert saved.status_code == 200, saved.text
    assert export(engagement).status_code == 200 and sign(engagement).status_code == 201


def test_a_split_file_is_not_listed_its_parts_are() -> None:
    engagement = create()["id"]
    seed_document(engagement, "P", CUT, run="RP")
    seed_document(engagement, "P1", CUT, run="RP1")
    asyncio.run(_admin("UPDATE s1_documents SET parent_document_id = 'P', "
                       "record = jsonb_set(record, '{parent_document_id}', '\"P\"') WHERE document_id = 'P1'"))
    refused(export(engagement), "P1")


# --- the route -------------------------------------------------------------------------------------------
def test_an_archived_engagement_refuses_the_mark_and_stores_nothing() -> None:
    engagement = create()["id"]
    seed_document(engagement, "D", CUT)
    assert call("PATCH", f"{BASE}/{engagement}", "a_member", {"status": "archived"}).status_code == 200
    response = accept(engagement)
    assert response.status_code == 409 and response.json() == {"detail": "engagement_archived"}
    assert events() == []
    stored = asyncio.run(_admin("SELECT count(*) AS n FROM workpaper_items WHERE kind = 'document'"))[0]["n"]
    assert stored == 0


def test_the_note_is_required_and_the_document_must_be_partly_read_and_the_caller_may_see_it() -> None:
    engagement = create()["id"]
    seed_document(engagement, "D", CUT)
    seed_document(engagement, "WHOLE")
    for bad in ("", "   \n ", None, "x" * 1001):
        assert accept(engagement, note=bad).status_code == 422, bad
    assert call("POST", f"{BASE}/{engagement}/documents/D/partial-acceptance", "a_member", {}).status_code == 422
    assert call("POST", f"{BASE}/{engagement}/documents/D/partial-acceptance", "a_member",
                {"note": "ok", "extra": 1}).status_code == 422
    response = accept(engagement, "WHOLE")
    assert response.status_code == 409 and response.json() == {"detail": "not_partly_read"}
    assert accept(engagement, "NOPE").status_code == 404
    assert accept(str(uuid.uuid4())).status_code == 404
    assert events() == []
    # another organization's member cannot see the engagement
    assert accept(engagement, token="b_member").status_code == 404
    assert events() == []


def test_a_reader_role_cannot_mark_a_document() -> None:
    engagement = create()["id"]
    seed_document(engagement, "D", CUT)
    assert accept(engagement, token="provider").status_code in (401, 403, 404)
    assert events() == []


@pytest.mark.parametrize("hostile", ["<script>alert(1)</script>", "O'Brien; DROP TABLE audit_logs;--", "тест 電気 CO₂ ‮"])
def test_hostile_notes_are_kept_as_text(hostile: str) -> None:
    engagement = create()["id"]
    seed_document(engagement, "D", CUT)
    response = accept(engagement, note=hostile)
    assert response.status_code == 200, response.text
    assert response.json()["partly_read_resolved"]["note"] == " ".join(hostile.split())


# --- warnings the real producers write ----------------------------------------------------------------------------
def producer_warnings() -> dict[str, list[str]]:
    from backend.tests.services.test_ai_extraction import FakeClaude, assist, candidate
    from backend.tests.services.test_ai_record_fill import BILL_TARGETS, _csv_log
    from backend.tests.services.test_ai_record_fill import run as fill_run
    from backend.tests.services.test_ai_routing import FakeLedger

    parser_output, items = _csv_log(3000)
    cut, _ = fill_run(FakeClaude([]), parser_output, items, targets=BILL_TARGETS)
    capped, _ = assist(FakeClaude([]), [candidate("account_number")], ledger=FakeLedger(spent=1_000_000))
    return {"the 200-line cut": cut.warnings, "the limit before the first call": capped.warnings}


@pytest.mark.parametrize("ending", ["the 200-line cut", "the limit before the first call"])
def test_what_the_real_producers_write_blocks_export_and_sign_off(ending: str) -> None:
    warnings = producer_warnings()[ending]
    assert warnings
    engagement = create()["id"]
    seed_document(engagement, "D", *warnings)
    for response in (sign(engagement), export(engagement)):
        assert response.status_code == 409 and response.json()["detail"] == "partly_read_documents"
        assert [d["document_id"] for d in response.json()["documents"]] == ["D"]
    assert accept(engagement).status_code == 200
    assert sign(engagement).status_code == 201 and export(engagement).status_code == 200


# --- the mark cannot be forged ------------------------------------------------------------------------------------------
def test_a_put_cannot_forge_the_mark_on_a_document_nobody_accepted() -> None:
    engagement = create()["id"]
    seed_document(engagement, "D", CUT)
    forged = {"pipeline_run_id": "RUN-1", "by": "someone@example.com", "at": "2026-12-06T10:00:00+00:00", "note": "trust me"}
    saved = call("PUT", f"{BASE}/{engagement}/workpaper-items/document/D", "a_member",
                 {"payload": {"documentId": "D", "partialAccepted": forged}})
    assert saved.status_code == 200 and "partialAccepted" not in saved.json()["payload"]
    refused(export(engagement), "D")
    assert events() == []


# --- an archived engagement (M4: documented, behaviour unchanged) -----------------------------------------------------------
def test_an_archived_engagement_with_an_unresolved_document_is_exported_only_after_reopening_marking_and_archiving() -> None:
    engagement = create()["id"]
    seed_document(engagement, "D", CUT)
    assert call("PATCH", f"{BASE}/{engagement}", "a_member", {"status": "archived"}).status_code == 200
    refused(export(engagement), "D")                                      # the export is still allowed, but waits on the mark
    assert accept(engagement).status_code == 409                          # and the mark is refused while archived
    assert call("PATCH", f"{BASE}/{engagement}", "a_member", {"status": "active"}).status_code == 200
    assert accept(engagement).status_code == 200
    assert call("PATCH", f"{BASE}/{engagement}", "a_member", {"status": "archived"}).status_code == 200
    assert export(engagement).status_code == 200
