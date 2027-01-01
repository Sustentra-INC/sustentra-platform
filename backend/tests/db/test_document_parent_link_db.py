"""Migration 0056 on the real database: ``s1_documents.parent_document_id`` (a part split off a mixed PDF).

Up, down, up; the column must equal the record's own value (a CHECK); the Postgres document store finds a file's
children by it, in the caller's organization only (RLS); documents with no parent are untouched.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user)."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from backend.app.core.db import to_sync_url
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.services.document_upload_service import DocumentUploadService

asyncpg = pytest.importorskip("asyncpg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set")

BACKEND = Path(__file__).resolve().parents[2]
NEW, OLD = "0056_document_parent_link", "0055_document_type_confirmations"
ORG_A = uuid.UUID("dddddddd-0000-0000-0000-000000005601")
ORG_B = uuid.UUID("dddddddd-0000-0000-0000-000000005602")


def alembic(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": ADMIN_URL or ""}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True, text=True)


async def _run(sql: str, *args: Any) -> list[Any]:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.is_provider', 'true', true)")
            return list(await conn.fetch(sql, *args))
    finally:
        await conn.close()


def run(sql: str, *args: Any) -> list[Any]:
    return asyncio.run(_run(sql, *args))


def _wipe() -> None:
    run("DELETE FROM s1_documents WHERE org_id = ANY($1)", [ORG_A, ORG_B])
    run("DELETE FROM s1_evidence_owners WHERE org_id = ANY($1)", [ORG_A, ORG_B])
    run("DELETE FROM organizations WHERE id = ANY($1)", [ORG_A, ORG_B])


@pytest.fixture
def seeded() -> Iterator[None]:
    assert alembic("upgrade", "head").returncode == 0
    _wipe()
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mig-0056-a'), ($2, 'B', 'mig-0056-b')",
        ORG_A, ORG_B)
    try:
        yield
    finally:
        _wipe()
        assert alembic("upgrade", "head").returncode == 0


def _document(doc: str, org: uuid.UUID, **extra: Any) -> dict[str, Any]:
    return {"document_id": doc, "engagement_id": "ENG-1", "evidence_id": f"EV-{doc}", "file_name": f"{doc}.pdf",
            "mime_type": "application/pdf", "storage_uri": f"{org}/ENG-1/EV-{doc}/{doc}/{doc}.pdf",
            "document_role": "source_evidence", "uploaded_by": "u@x.test", "uploaded_at": "2026-12-05T10:00:00+00:00",
            "processing_status": "completed", "org_id": str(org), **extra}


def _columns() -> set[str]:
    return {r["column_name"] for r in run(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 's1_documents'")}


def test_0056_goes_down_and_up(seeded: None) -> None:
    assert "parent_document_id" in _columns()
    assert run("SELECT version_num FROM alembic_version")[0]["version_num"] in (NEW, "0057_exam_notes_rerun", "0058_email_attachment_key", "0059_document_exact_duplicate", "0060_methodology_edit_reaccept", "0061_ai_read_progress_ai_first", "0063_evidence_line_signoff", "0062_company_wide_lines", "0064_summary_document_signoff", "0065_email_fallback", "0066_inquiry_lines", "0067_inquiry_uploads")
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    assert "parent_document_id" not in _columns()
    assert not run("SELECT 1 FROM pg_indexes WHERE indexname = 'ix_s1_documents_parent_document_id_seq'")
    assert alembic("upgrade", NEW).returncode == 0
    assert "parent_document_id" in _columns()
    assert run("SELECT 1 FROM pg_indexes WHERE indexname = 'ix_s1_documents_parent_document_id_seq'")


def test_a_documents_stored_before_have_no_parent_and_keep_their_rows(seeded: None) -> None:
    assert alembic("downgrade", OLD).returncode == 0
    run("INSERT INTO s1_documents (org_id, document_id, engagement_id, evidence_id, processing_status, batch_id, record) "
        "VALUES ($1, 'D-OLD', 'ENG-1', 'EV-OLD', 'completed', NULL, $2::jsonb)", ORG_A,
        '{"document_id": "D-OLD", "engagement_id": "ENG-1", "evidence_id": "EV-OLD", "processing_status": "completed", '
        f'"org_id": "{ORG_A}"}}')
    assert alembic("upgrade", NEW).returncode == 0
    row = run("SELECT parent_document_id, record FROM s1_documents WHERE document_id = 'D-OLD'")[0]
    assert row["parent_document_id"] is None


def test_the_column_must_equal_the_records_own_value(seeded: None) -> None:
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        run("INSERT INTO s1_documents (org_id, document_id, engagement_id, evidence_id, processing_status, batch_id, "
            "parent_document_id, record) VALUES ($1, 'D-X', 'ENG-1', 'EV-X', 'completed', NULL, 'P-1', $2::jsonb)",
            ORG_A, '{"document_id": "D-X", "engagement_id": "ENG-1", "evidence_id": "EV-X", '
            f'"processing_status": "completed", "org_id": "{ORG_A}"}}')


def test_the_store_finds_a_files_children_in_its_own_organization_only(seeded: None) -> None:
    engine = create_engine(to_sync_url(APP_URL or ""))
    try:
        repo = PostgresDocumentRepository(engine)
        pages = {"from": 3, "to": 5}
        with scoped(S1Scope.tenant(ORG_A)):
            repo.save(_document("P-1", ORG_A))
            repo.save(_document("C-1", ORG_A, parent_document_id="P-1", parent_pages={"from": 1, "to": 2}))
            repo.save(_document("C-2", ORG_A, parent_document_id="P-1", parent_pages=pages))
            repo.save(_document("OTHER", ORG_A))
            children = repo.list_by_parent("P-1")
            assert [c["document_id"] for c in children] == ["C-1", "C-2"] and children[1]["parent_pages"] == pages
            assert repo.get_by_id("C-2")["parent_document_id"] == "P-1"  # type: ignore[index]
            assert repo.list_by_parent("none") == []
            # a status change replaces the row, and the link stays
            repo.update_processing_status("C-1", "failed")
            assert [c["processing_status"] for c in repo.list_by_parent("P-1")] == ["failed", "completed"]
        with scoped(S1Scope.tenant(ORG_B)):
            assert repo.list_by_parent("P-1") == []  # RLS: another organization's children are not visible
        with scoped(S1Scope.platform()):
            assert len(repo.list_by_parent("P-1")) == 2
        rows = run("SELECT document_id, parent_document_id FROM s1_documents WHERE org_id = $1 ORDER BY document_id", ORG_A)
        assert [(r["document_id"], r["parent_document_id"]) for r in rows] == [
            ("C-1", "P-1"), ("C-2", "P-1"), ("OTHER", None), ("P-1", None)]
    finally:
        engine.dispose()


def test_the_upload_service_stores_the_link_only_on_a_part(seeded: None, tmp_path: Path) -> None:
    from backend.app.services.local_storage_service import LocalStorageService

    engine = create_engine(to_sync_url(APP_URL or ""))
    try:
        service = DocumentUploadService(storage_service=LocalStorageService(tmp_path), document_repository=PostgresDocumentRepository(engine))
        with scoped(S1Scope.tenant(ORG_A)):
            plain = service.upload_document(engagement_id="ENG-1", file_name="a.pdf", content=b"%PDF-1.4", mime_type="application/pdf",
                                            document_role="source_evidence", uploaded_by="u@x.test", org_id=str(ORG_A))
            part = service.upload_document(engagement_id="ENG-1", file_name="a_pages_1-2.pdf", content=b"%PDF-1.4",
                                           mime_type="application/pdf", document_role="source_evidence",
                                           uploaded_by="u@x.test", org_id=str(ORG_A),
                                           parent_document_id=plain["document_id"], parent_pages={"from": 1, "to": 2})
            assert "parent_document_id" not in plain and "parent_pages" not in plain
            assert part["parent_document_id"] == plain["document_id"] and part["parent_pages"] == {"from": 1, "to": 2}
            assert [c["document_id"] for c in service.list_children(plain["document_id"])] == [part["document_id"]]
    finally:
        engine.dispose()


def test_a_child_on_file_survives_down_and_up(seeded: None) -> None:
    run("INSERT INTO s1_documents (org_id, document_id, engagement_id, evidence_id, processing_status, batch_id, "
        "parent_document_id, record) VALUES ($1, 'C-1', 'ENG-1', 'EV-C1', 'completed', NULL, 'P-1', $2::jsonb)",
        ORG_A, '{"document_id": "C-1", "engagement_id": "ENG-1", "evidence_id": "EV-C1", "processing_status": "completed", '
        f'"org_id": "{ORG_A}", "parent_document_id": "P-1", "parent_pages": {{"from": 1, "to": 2}}}}')
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    assert "parent_document_id" not in _columns()
    up = alembic("upgrade", "head")  # the record still names its parent: the column is filled from it
    assert up.returncode == 0, up.stderr
    row = run("SELECT parent_document_id FROM s1_documents WHERE document_id = 'C-1'")[0]
    assert row["parent_document_id"] == "P-1"
