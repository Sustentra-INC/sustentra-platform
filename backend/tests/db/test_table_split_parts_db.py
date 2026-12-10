"""MVP-440 on the real database: the parts of a spreadsheet, CSV or Word table split by kind (key ``table:<type>``).

The database refuses a second part of one kind for one file (the B7 unique index); a retired part frees its key and is
counted in nothing; another organization cannot see the parts (RLS); two files whose parts hold the same bytes are not
treated as exact copies of each other, while an exact copy of a split file is still set aside.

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
from backend.app.repositories.document_repository import AttachmentAlreadyAdded, PostgresDocumentRepository
from backend.app.services import document_split as ds
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.local_storage_service import LocalStorageService

asyncpg = pytest.importorskip("asyncpg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set")

BACKEND = Path(__file__).resolve().parents[2]
ORG_A = uuid.UUID("dddddddd-0000-0000-0000-000000044001")
ORG_B = uuid.UUID("dddddddd-0000-0000-0000-000000044002")
ELEC, GAS = "CT-S2-ELEC", "CT-S1-FUELQTY"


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
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mvp440-a'), ($2, 'B', 'mvp440-b')", ORG_A, ORG_B)
    try:
        yield
    finally:
        _wipe()


def upload(service: DocumentUploadService, org: uuid.UUID, name: str, content: bytes, **extra: Any) -> dict:
    return service.upload_document(engagement_id="ENG-1", file_name=name, content=content, mime_type=ds.XLSX_MIME,
                                   document_role="source_evidence", uploaded_by="u@x.test", org_id=str(org), **extra)


def test_a_second_part_of_one_kind_is_refused_and_a_retired_part_frees_its_key(seeded: None, tmp_path: Path) -> None:
    engine = create_engine(to_sync_url(APP_URL or ""))
    service = DocumentUploadService(storage_service=LocalStorageService(tmp_path), document_repository=PostgresDocumentRepository(engine))
    try:
        with scoped(S1Scope.tenant(ORG_A)):
            parent = upload(service, ORG_A, "log.xlsx", b"parent bytes")
            first = upload(service, ORG_A, "log_part_1.xlsx", b"part one", parent_document_id=parent["document_id"],
                           parent_attachment_key=ds.table_part_key(ELEC))
            with pytest.raises(AttachmentAlreadyAdded):
                upload(service, ORG_A, "log_part_1b.xlsx", b"part one again", parent_document_id=parent["document_id"],
                       parent_attachment_key=ds.table_part_key(ELEC))
            upload(service, ORG_A, "log_part_2.xlsx", b"part two", parent_document_id=parent["document_id"],
                   parent_attachment_key=ds.table_part_key(GAS))
            assert sorted(c["parent_attachment_key"] for c in service.list_children(parent["document_id"])) == [
                f"table:{GAS}", f"table:{ELEC}"]
            # retired: counted in nothing (an exact copy of its parent, as B6 sets a repeated file aside), its key free again
            retired = service.retire_part(first["document_id"], parent["document_id"])
            assert retired is not None and retired["split_retired"] is True
            assert retired["exact_duplicate_of"] == parent["document_id"] and not ds.is_table_part(retired)
            assert service.retire_part(first["document_id"], parent["document_id"]) == retired  # again: nothing changes
            again = upload(service, ORG_A, "log_part_1c.xlsx", b"part one, cut again", parent_document_id=parent["document_id"],
                           parent_attachment_key=ds.table_part_key(ELEC))
            assert again["document_id"] != first["document_id"]
            copies = service._document_repository.exact_copies("ENG-1")  # noqa: SLF001
            assert copies.get(first["document_id"]) == parent["document_id"] and again["document_id"] not in copies
    finally:
        engine.dispose()


def test_another_organization_cannot_see_the_parts(seeded: None, tmp_path: Path) -> None:
    engine = create_engine(to_sync_url(APP_URL or ""))
    service = DocumentUploadService(storage_service=LocalStorageService(tmp_path), document_repository=PostgresDocumentRepository(engine))
    try:
        with scoped(S1Scope.tenant(ORG_A)):
            parent = upload(service, ORG_A, "log.xlsx", b"parent bytes")
            part = upload(service, ORG_A, "log_part_1.xlsx", b"part one", parent_document_id=parent["document_id"],
                          parent_attachment_key=ds.table_part_key(ELEC))
        with scoped(S1Scope.tenant(ORG_B)):
            assert service.list_children(parent["document_id"]) == []
            assert service._document_repository.get_by_id(part["document_id"]) is None  # noqa: SLF001
        with scoped(S1Scope.tenant(ORG_A)):
            assert [c["document_id"] for c in service.list_children(parent["document_id"])] == [part["document_id"]]
    finally:
        engine.dispose()


def test_parts_with_the_same_bytes_are_not_copies_of_each_other_but_a_copy_of_the_split_file_is_set_aside(
        seeded: None, tmp_path: Path) -> None:
    engine = create_engine(to_sync_url(APP_URL or ""))
    repo = PostgresDocumentRepository(engine)
    service = DocumentUploadService(storage_service=LocalStorageService(tmp_path), document_repository=repo)
    try:
        with scoped(S1Scope.tenant(ORG_A)):
            first = upload(service, ORG_A, "log.xlsx", b"the same file")
            second = upload(service, ORG_A, "log_again.xlsx", b"the same file")  # an exact copy: set aside at upload (B6)
            assert second["exact_duplicate_of"] == first["document_id"]
            one = upload(service, ORG_A, "a_part_1.xlsx", b"same part bytes", parent_document_id=first["document_id"],
                         parent_attachment_key=ds.table_part_key(ELEC))
            two = upload(service, ORG_A, "b_part_1.xlsx", b"same part bytes", parent_document_id="ANOTHER-PARENT",
                         parent_attachment_key=ds.table_part_key(ELEC))
            assert one.get("exact_duplicate_of") is None and two.get("exact_duplicate_of") is None
            assert repo.exact_copies("ENG-1") == {second["document_id"]: first["document_id"]}
            assert [c["document_id"] for c in service.list_children(first["document_id"])] == [one["document_id"]]
    finally:
        engine.dispose()
