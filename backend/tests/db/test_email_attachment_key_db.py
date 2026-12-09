"""Migration 0058 on the real database: ``s1_documents.parent_attachment_key`` (B7).

Up, down, up; the column must equal the record's own value (a CHECK); the database refuses a second child of one email
for the same attachment (a UNIQUE index), also when two reads save it at the same moment; the Postgres store says so as
``AttachmentAlreadyAdded``.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user)."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from backend.app.core.db import to_sync_url
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.repositories.document_repository import AttachmentAlreadyAdded, PostgresDocumentRepository
from backend.app.services.document_upload_service import DocumentUploadService

asyncpg = pytest.importorskip("asyncpg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set")

BACKEND = Path(__file__).resolve().parents[2]
NEW, OLD = "0058_email_attachment_key", "0057_exam_notes_rerun"
ORG_A = uuid.UUID("dddddddd-0000-0000-0000-000000005801")
INDEX = "ux_s1_documents_parent_attachment"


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
    run("DELETE FROM s1_documents WHERE org_id = $1", ORG_A)
    run("DELETE FROM s1_evidence_owners WHERE org_id = $1", ORG_A)
    run("DELETE FROM organizations WHERE id = $1", ORG_A)


@pytest.fixture
def seeded() -> Iterator[None]:
    assert alembic("upgrade", "head").returncode == 0
    _wipe()
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mig-0058-a')", ORG_A)
    try:
        yield
    finally:
        _wipe()
        assert alembic("upgrade", "head").returncode == 0


def _document(doc: str, **extra: Any) -> dict[str, Any]:
    return {"document_id": doc, "engagement_id": "ENG-1", "evidence_id": f"EV-{doc}", "file_name": f"{doc}.csv",
            "mime_type": "text/csv", "storage_uri": f"{ORG_A}/ENG-1/EV-{doc}/{doc}/{doc}.csv",
            "document_role": "source_evidence", "uploaded_by": "u@x.test", "uploaded_at": "2026-12-09T10:00:00+00:00",
            "processing_status": "completed", "org_id": str(ORG_A), **extra}


def _columns() -> set[str]:
    return {r["column_name"] for r in run(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 's1_documents'")}


def test_0058_goes_down_and_up(seeded: None) -> None:
    assert "parent_attachment_key" in _columns()
    assert run("SELECT 1 FROM pg_indexes WHERE indexname = $1", INDEX)
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    assert "parent_attachment_key" not in _columns() and not run("SELECT 1 FROM pg_indexes WHERE indexname = $1", INDEX)
    assert alembic("upgrade", NEW).returncode == 0
    assert "parent_attachment_key" in _columns() and run("SELECT 1 FROM pg_indexes WHERE indexname = $1", INDEX)


def test_a_key_on_file_survives_down_and_up(seeded: None) -> None:
    run("INSERT INTO s1_documents (org_id, document_id, engagement_id, evidence_id, processing_status, batch_id, "
        "parent_document_id, parent_attachment_key, record) VALUES ($1, 'C-1', 'ENG-1', 'EV-C1', 'completed', NULL, "
        "'P-1', '0:abc', $2::jsonb)", ORG_A,
        '{"document_id": "C-1", "engagement_id": "ENG-1", "evidence_id": "EV-C1", "processing_status": "completed", '
        f'"org_id": "{ORG_A}", "parent_document_id": "P-1", "parent_attachment_key": "0:abc"}}')
    assert alembic("downgrade", OLD).returncode == 0
    assert alembic("upgrade", "head").returncode == 0
    assert run("SELECT parent_attachment_key FROM s1_documents WHERE document_id = 'C-1'")[0]["parent_attachment_key"] == "0:abc"


def test_the_column_must_equal_the_records_own_value(seeded: None) -> None:
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        run("INSERT INTO s1_documents (org_id, document_id, engagement_id, evidence_id, processing_status, batch_id, "
            "parent_document_id, parent_attachment_key, record) VALUES ($1, 'D-X', 'ENG-1', 'EV-X', 'completed', NULL, "
            "'P-1', '0:x', $2::jsonb)", ORG_A,
            '{"document_id": "D-X", "engagement_id": "ENG-1", "evidence_id": "EV-X", '
            f'"processing_status": "completed", "org_id": "{ORG_A}", "parent_document_id": "P-1"}}')


def test_the_database_refuses_a_second_child_for_one_attachment_but_not_another_email_or_a_status_change(seeded: None) -> None:
    engine = create_engine(to_sync_url(APP_URL or ""))
    try:
        repo = PostgresDocumentRepository(engine)
        with scoped(S1Scope.tenant(ORG_A)):
            repo.save(_document("C-1", parent_document_id="P-1", parent_attachment_key="0:abc"))
            with pytest.raises(AttachmentAlreadyAdded):
                repo.save(_document("C-2", parent_document_id="P-1", parent_attachment_key="0:abc"))
            repo.save(_document("C-3", parent_document_id="P-1", parent_attachment_key="1:abc"))  # another attachment
            repo.save(_document("C-4", parent_document_id="P-2", parent_attachment_key="0:abc"))  # another email
            repo.save(_document("PLAIN-1"))
            repo.save(_document("PLAIN-2"))  # documents with no key are never limited
            repo.update_processing_status("C-1", "failed")  # a status change replaces the same row
            assert sorted(c["document_id"] for c in repo.list_by_parent("P-1")) == ["C-1", "C-3"]
    finally:
        engine.dispose()


def test_two_reads_saving_the_same_attachment_at_the_same_moment_make_one_child(seeded: None, tmp_path: Path) -> None:
    from backend.app.services.local_storage_service import LocalStorageService

    engine = create_engine(to_sync_url(APP_URL or ""), pool_size=8)
    service = DocumentUploadService(storage_service=LocalStorageService(tmp_path),
                                    document_repository=PostgresDocumentRepository(engine))
    made: list[str] = []
    refused: list[str] = []
    gate = threading.Barrier(6)

    def read() -> None:
        with scoped(S1Scope.tenant(ORG_A)):
            gate.wait()
            try:
                made.append(service.upload_document(
                    engagement_id="ENG-1", file_name="a.csv", content=b"a,b\n1,2\n", mime_type="text/csv",
                    document_role="source_evidence", uploaded_by="u@x.test", org_id=str(ORG_A),
                    parent_document_id="P-RACE", parent_attachment_key="0:same")["document_id"])
            except AttachmentAlreadyAdded:
                refused.append("x")

    try:
        threads = [threading.Thread(target=read) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert len(made) == 1 and len(refused) == 5
        with scoped(S1Scope.tenant(ORG_A)):
            assert [c["document_id"] for c in service.list_children("P-RACE")] == made
        # the files of the reads that lost were removed
        assert len([p for p in tmp_path.rglob("a.csv")]) == 1
    finally:
        engine.dispose()
