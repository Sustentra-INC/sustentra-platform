"""B6: a file whose bytes are identical to a document already in the engagement is an exact copy.

Real app, Postgres S1 stores as ``app_user`` (RLS applies). An exact copy is stored and listed, but set aside as a
duplicate of the original ("Exact copy of <file>") so it counts in nothing; the first file stored is the original, also
when identical files arrive together (the unique index of migration 0059). Identical bytes in another engagement or
another organization are never a match.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import os
import threading
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.core import db
from backend.app.core.config import Settings
from backend.app.core.db import to_sync_url
from backend.app.core.rate_limit import limiter
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.core.security_primitives import hash_token
from backend.app.main import create_app
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.repositories.extraction_result_repository import PostgresExtractionResultRepository
from backend.app.repositories.pipeline_repository import PostgresPipelineRunRepository
from backend.app.repositories.processing_run_repository import ProcessingRunRepository
from backend.app.services import evidence_cache
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.postgres_file_store import PostgresFileStore
from backend.app.services.sessions import SESSION_COOKIE

asyncpg = pytest.importorskip("asyncpg")
httpx = pytest.importorskip("httpx")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set"
)

ORIGIN = "https://app.sustentra.test"
ORG_A = uuid.UUID("aaaaaaaa-0000-0000-0000-0000000006b6")
ORG_B = uuid.UUID("bbbbbbbb-0000-0000-0000-0000000006b6")
TOKENS = {
    "a_member": (uuid.UUID("aaaaaaaa-2222-0000-0000-0000000006b6"), ORG_A, "member@acme.test", "org_member"),
    "b_member": (uuid.UUID("bbbbbbbb-2222-0000-0000-0000000006b6"), ORG_B, "member@beta.test", "org_member"),
}
BILL = b"Fuel Type: Natural Gas\nTotal Usage: 804 MMBtu\nService Period: 07/01/2025 - 07/31/2025\n"
OTHER = b"Fuel Type: Natural Gas\nTotal Usage: 790 MMBtu\nService Period: 08/01/2025 - 08/31/2025\n"


async def _admin(sql: str, *args: Any) -> Any:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def _seed() -> None:
    await _admin("TRUNCATE sessions, auth_tokens, users, organizations CASCADE")
    await _admin("TRUNCATE s1_documents, s1_document_files, s1_pipeline_runs, s1_extraction_results, "
                 "s1_processing_runs")
    await _admin("INSERT INTO organizations (id, name, slug) VALUES ($1, 'Acme', 'dup-acme'), "
                 "($2, 'Beta', 'dup-beta')", ORG_A, ORG_B)
    now = datetime.now(UTC)
    for token, (user_id, org_id, email, role) in TOKENS.items():
        await _admin("INSERT INTO users (id, org_id, email, role) VALUES ($1, $2, $3, $4)", user_id, org_id, email, role)
        await _admin("INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
                     "VALUES ($1, $2, $3, $4, $5, $4)", user_id, org_id, hash_token(token), now, now + timedelta(days=1))


@pytest.fixture
def stores(tmp_path: Path) -> Iterator[DocumentUploadService]:
    limiter.reset()
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    asyncio.run(_seed())
    engine = create_engine(to_sync_url(APP_URL or ""), pool_size=8, max_overflow=0)
    files = PostgresFileStore(cache_dir=tmp_path / "cache", engine=engine)
    uploads = DocumentUploadService(storage_service=files, document_repository=PostgresDocumentRepository(engine))
    pipeline = PipelineOrchestrationService(pipeline_repository=PostgresPipelineRunRepository(engine),
                                            extraction_result_repository=PostgresExtractionResultRepository(engine))
    original = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service,
                documents_api.current_run_repository())
    documents_api.configure_services(upload_service=uploads, pipeline_service=pipeline, storage_service=files,
                                     run_repository=ProcessingRunRepository(engine))
    try:
        yield uploads
    finally:
        documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                         storage_service=original[2], run_repository=original[3])
        engine.dispose()


async def _call(method: str, path: str, token: str, **kwargs: Any) -> Any:
    engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
    app = create_app(Settings(environment="test", git_sha="t", ALLOWED_ORIGINS=ORIGIN))  # type: ignore[call-arg]
    sessionmaker = db.build_sessionmaker(engine)

    async def session_dep() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session, session.begin():
            yield session

    app.dependency_overrides[db.get_db_session] = session_dep
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
            return await client.request(method, path, cookies={SESSION_COOKIE: token},
                                        headers={"Origin": ORIGIN}, **kwargs)
    finally:
        await engine.dispose()


def call(method: str, path: str, token: str = "a_member", **kwargs: Any) -> Any:
    return asyncio.run(_call(method, path, token, **kwargs))


def engagement(token: str, name: str) -> str:
    response = call("POST", "/api/v1/engagements", token, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def upload(token: str, engagement_id: str, name: str, content: bytes = BILL, batch_id: str | None = None) -> dict:
    response = call("POST", f"/api/v1/engagements/{engagement_id}/documents/upload", token,
                    files={"file": (name, content, "text/plain")}, data={"batch_id": batch_id} if batch_id else {})
    assert response.status_code == 200, response.text
    return response.json()


def listed(engagement_id: str, token: str = "a_member") -> dict[str, dict]:
    items = call("GET", f"/api/v1/engagements/{engagement_id}/documents", token).json()["items"]
    return {d["file_name"]: d for d in items}


def tree(engagement_id: str, token: str = "a_member") -> dict:
    response = call("GET", f"/api/v1/engagements/{engagement_id}/evidence-tree", token)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_copy_in_the_same_batch_is_set_aside_as_a_copy_of_the_first(stores: Any) -> None:
    eng = engagement("a_member", "Same batch")
    batch = call("POST", f"/api/v1/engagements/{eng}/document-batches", "a_member", json={})
    assert batch.status_code in (200, 201), batch.text
    batch_id = batch.json()["batch_id"]
    first = upload("a_member", eng, "FresnoDC_Gas_2025-07.pdf.txt", batch_id=batch_id)
    second = upload("a_member", eng, "EDGE_duplicate_Fresno_gas_bill_July_copy.txt", batch_id=batch_id)
    assert first["batch_id"] == second["batch_id"] == batch_id
    assert first["exact_duplicate_of"] is None
    assert second["exact_duplicate_of"] == first["document_id"]
    assert first["content_sha256"] == second["content_sha256"] and len(first["content_sha256"]) == 64

    docs = listed(eng)
    assert docs["FresnoDC_Gas_2025-07.pdf.txt"]["set_aside"] is None
    copy = docs["EDGE_duplicate_Fresno_gas_bill_July_copy.txt"]
    assert copy["set_aside"] == "duplicate"
    assert copy["duplicate_of"] == {"document_id": first["document_id"], "file_name": "FresnoDC_Gas_2025-07.pdf.txt",
                                    "exact": True}
    assert "duplicate_of" not in docs["FresnoDC_Gas_2025-07.pdf.txt"]

    aside = tree(eng)["set_aside"]
    assert aside == [{"document_id": second["document_id"], "file_name": "EDGE_duplicate_Fresno_gas_bill_July_copy.txt",
                      "reason": "duplicate", "duplicate_of": {"document_id": first["document_id"],
                                                              "file_name": "FresnoDC_Gas_2025-07.pdf.txt", "exact": True},
                      "reason_text": "Exact copy of FresnoDC_Gas_2025-07.pdf.txt"}]


def test_a_copy_in_a_later_batch_is_a_copy_and_a_different_file_is_not(stores: Any) -> None:
    eng = engagement("a_member", "Later batch")
    first = upload("a_member", eng, "july.txt")
    other = upload("a_member", eng, "august.txt", OTHER)
    later = upload("a_member", eng, "july (1).txt")  # another upload, after the others
    third = upload("a_member", eng, "july again.txt")
    assert other["exact_duplicate_of"] is None
    assert later["exact_duplicate_of"] == first["document_id"]
    assert third["exact_duplicate_of"] == first["document_id"]  # a copy of the original, not of a copy
    assert {e["document_id"] for e in tree(eng)["set_aside"]} == {later["document_id"], third["document_id"]}


def test_identical_bytes_in_another_engagement_or_org_are_not_a_copy(stores: Any) -> None:
    eng_one, eng_two = engagement("a_member", "One"), engagement("a_member", "Two")
    eng_b = engagement("b_member", "Beta")
    one, two = upload("a_member", eng_one, "bill.txt"), upload("a_member", eng_two, "bill.txt")
    other_org = upload("b_member", eng_b, "bill.txt")
    assert one["exact_duplicate_of"] is None and two["exact_duplicate_of"] is None
    assert other_org["exact_duplicate_of"] is None
    for engagement_id, token in ((eng_one, "a_member"), (eng_two, "a_member"), (eng_b, "b_member")):
        assert tree(engagement_id, token)["set_aside"] == []
        assert [d["set_aside"] for d in listed(engagement_id, token).values()] == [None]


def test_identical_files_uploaded_together_have_exactly_one_original(stores: DocumentUploadService) -> None:
    """Twelve rounds of four identical files, each uploaded at the same moment on its own thread."""

    for round_number in range(12):
        engagement_id = f"ENG-B6-{round_number}"
        results: list[dict] = []
        errors: list[BaseException] = []
        start = threading.Barrier(4)

        def worker(index: int, engagement_id: str = engagement_id, start: threading.Barrier = start) -> None:
            try:
                start.wait()
                with scoped(S1Scope.tenant(ORG_A)):
                    results.append(stores.upload_document(
                        engagement_id=engagement_id, file_name=f"copy-{index}.txt", content=BILL, mime_type="text/plain",
                        document_role="source_evidence", uploaded_by="member@acme.test", org_id=str(ORG_A)))
            except BaseException as exc:  # noqa: BLE001 - reported below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert not errors, errors
        originals = [r for r in results if r["exact_duplicate_of"] is None]
        assert len(originals) == 1, results
        assert {r["exact_duplicate_of"] for r in results if r is not originals[0]} == {originals[0]["document_id"]}
        with scoped(S1Scope.tenant(ORG_A)):
            stored = stores.list_documents(engagement_id)
        assert sorted(d["document_id"] for d in stored) == sorted(r["document_id"] for r in results)


def test_the_database_allows_one_original_per_engagement_and_content(stores: Any) -> None:
    eng = engagement("a_member", "Index")
    first = upload("a_member", eng, "a.txt")
    row = asyncio.run(_admin("SELECT content_sha256, exact_duplicate_of FROM s1_documents WHERE document_id = $1",
                             first["document_id"]))[0]
    assert row["content_sha256"] == first["content_sha256"] and row["exact_duplicate_of"] is None
    with pytest.raises(asyncpg.exceptions.UniqueViolationError):  # a second original of the same bytes
        asyncio.run(_admin(
            "INSERT INTO s1_documents (org_id, document_id, engagement_id, evidence_id, processing_status, "
            "content_sha256, record) VALUES ($1, 'D-2', $2, 'EV-2', 'completed', $3, $4::jsonb)",
            ORG_A, eng, first["content_sha256"],
            f'{{"document_id": "D-2", "engagement_id": "{eng}", "evidence_id": "EV-2", "processing_status": "completed", '
            f'"org_id": "{ORG_A}", "content_sha256": "{first["content_sha256"]}"}}'))


def test_the_system_logs_the_automatic_set_aside_and_only_for_a_copy(stores: Any) -> None:
    eng = engagement("a_member", "Activity")
    upload("a_member", eng, "FresnoDC_Gas_2025-07.txt")
    copy = upload("a_member", eng, "EDGE_copy.txt")
    upload("a_member", eng, "august.txt", OTHER)
    items = call("GET", f"/api/v1/engagements/{eng}/activity?limit=200", "a_member").json()["items"]
    found = [i for i in items if "exact copy" in i["summary"]]
    assert len(found) == 1, items
    assert found[0]["summary"] == "Sustentra set aside EDGE_copy.txt as an exact copy of FresnoDC_Gas_2025-07.txt"
    assert copy["document_id"] in str(found[0])


def test_a_reviewer_can_restore_an_exact_copy(stores: Any) -> None:
    eng = engagement("a_member", "Restore")
    first = upload("a_member", eng, "july.txt")
    copy = upload("a_member", eng, "july_copy.txt")
    assert [e["document_id"] for e in tree(eng)["set_aside"]] == [copy["document_id"]]
    path = f"/api/v1/engagements/{eng}/workpaper-items/document/{copy['document_id']}"
    saved = call("PUT", path, "a_member", json={"payload": {"documentId": copy["document_id"], "relationships": [
        {"kind": "not_duplicate", "otherDocumentId": first["document_id"]}]}})
    assert saved.status_code == 200, saved.text
    assert tree(eng)["set_aside"] == []  # it counts again
    assert listed(eng)["july_copy.txt"]["set_aside"] is None
    assert "duplicate_of" not in listed(eng)["july_copy.txt"]
    # taking the mark off puts it aside again
    call("PUT", path, "a_member", json={"payload": {"documentId": copy["document_id"], "relationships": []}})
    assert [e["document_id"] for e in tree(eng)["set_aside"]] == [copy["document_id"]]


def withdraw(eng: str, document_id: str) -> None:
    saved = call("PUT", f"/api/v1/engagements/{eng}/workpaper-items/document/{document_id}", "a_member",
                 json={"payload": {"documentId": document_id, "disposition": "withdrawn"}})
    assert saved.status_code == 200, saved.text


def counting(eng: str) -> list[str]:
    return sorted(d["file_name"] for d in listed(eng).values() if d["set_aside"] is None)


def test_a_file_uploaded_again_after_the_original_was_withdrawn_counts(stores: Any) -> None:
    eng = engagement("a_member", "Withdrawn first")
    first = upload("a_member", eng, "x.txt")
    withdraw(eng, first["document_id"])
    second = upload("a_member", eng, "y.txt")  # the same bytes
    assert counting(eng) == ["y.txt"]
    assert {e["document_id"] for e in tree(eng)["set_aside"]} == {first["document_id"]}
    assert second["exact_duplicate_of"] == first["document_id"]  # stored as a copy; derived as the one that counts
    items = call("GET", f"/api/v1/engagements/{eng}/activity?limit=200", "a_member").json()["items"]
    assert not [i for i in items if "exact copy" in i["summary"]]  # nothing was set aside as a copy
    # a third upload is the copy of the one that counts
    third = upload("a_member", eng, "z.txt")
    assert counting(eng) == ["y.txt"]
    assert [e["duplicate_of"]["document_id"] for e in tree(eng)["set_aside"] if e["document_id"] == third["document_id"]] \
        == [second["document_id"]]


def test_withdrawing_the_original_after_the_copy_exists_leaves_one_that_counts(stores: Any) -> None:
    eng = engagement("a_member", "Withdrawn after")
    first = upload("a_member", eng, "x.txt")
    upload("a_member", eng, "y.txt")
    assert counting(eng) == ["x.txt"]
    withdraw(eng, first["document_id"])
    assert counting(eng) == ["y.txt"]
    call("PUT", f"/api/v1/engagements/{eng}/workpaper-items/document/{first['document_id']}", "a_member",
         json={"payload": {"documentId": first["document_id"], "disposition": "active"}})
    assert counting(eng) == ["x.txt"]  # restored: the original counts again, the copy goes back aside


def test_the_documents_list_names_the_file_that_counts_like_the_tree(stores: Any) -> None:
    eng = engagement("a_member", "Names")
    first = upload("a_member", eng, "x.txt")
    withdraw(eng, first["document_id"])
    second = upload("a_member", eng, "y.txt")
    third = upload("a_member", eng, "z.txt")
    shown = listed(eng)["z.txt"]
    assert shown["duplicate_of"] == {"document_id": second["document_id"], "file_name": "y.txt", "exact": True}
    in_tree = [e for e in tree(eng)["set_aside"] if e["document_id"] == third["document_id"]][0]
    assert in_tree["duplicate_of"] == shown["duplicate_of"]
    assert "duplicate_of" not in listed(eng)["y.txt"] and "duplicate_of" not in listed(eng)["x.txt"]


def test_the_exports_set_aside_count_matches_the_tree(stores: Any) -> None:
    import io

    from openpyxl import load_workbook

    eng = engagement("a_member", "Export")
    upload("a_member", eng, "x.txt")
    upload("a_member", eng, "y.txt")  # identical to x
    upload("a_member", eng, "august.txt", OTHER)
    assert len(tree(eng)["set_aside"]) == 1
    asyncio.run(_admin("UPDATE engagements SET reporting_period_start = '2025-01-01', "
                       "reporting_period_end = '2025-12-31' WHERE id = $1", uuid.UUID(eng)))
    response = call("GET", f"/api/v1/engagements/{eng}/export", "a_member")
    assert response.status_code == 200, response.text[:300]
    summary = {row[0]: row[1] for row in load_workbook(io.BytesIO(response.content))["Summary"].iter_rows(
        min_row=2, max_col=2, values_only=True)}
    assert summary["Documents uploaded"] == 3
    assert [v for k, v in summary.items() if str(k).startswith("Documents set aside")] == [1]


def test_a_failed_unused_original_is_replaced_by_the_same_bytes_sent_again(stores: DocumentUploadService) -> None:
    def put(name: str) -> dict:
        return stores.upload_document(
            engagement_id="ENG-B6-F", file_name=name, content=BILL, mime_type="text/plain",
            document_role="source_evidence", uploaded_by="member@acme.test", org_id=str(ORG_A))

    with scoped(S1Scope.tenant(ORG_A)):
        failed = put("a.txt")
        stores.update_processing_status(failed["document_id"], "failed")  # no discard mark: the older failure
        other = put("b.txt")  # another name: a copy, and the failed entry keeps its name
        assert other["exact_duplicate_of"] == failed["document_id"]
        again = put("a.txt")
        assert (again["document_id"], again["exact_duplicate_of"]) == (failed["document_id"], None)
        assert [(d["document_id"], d["file_name"], d["processing_status"])
                for d in stores.list_documents("ENG-B6-F")] == [
                    (failed["document_id"], "a.txt", "not_started"), (other["document_id"], "b.txt", "not_started")]
        assert put("a.txt")["exact_duplicate_of"] == again["document_id"]
