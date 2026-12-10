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
            assert copies.get(first["document_id"]) == f"retired:{parent['document_id']}" and again["document_id"] not in copies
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


def test_a_status_write_by_a_read_still_running_cannot_undo_a_retirement(seeded: None, tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_engine(to_sync_url(APP_URL or ""))
    repo = PostgresDocumentRepository(engine)
    service = DocumentUploadService(storage_service=LocalStorageService(tmp_path), document_repository=repo)
    try:
        with scoped(S1Scope.tenant(ORG_A)):
            parent = upload(service, ORG_A, "log.xlsx", b"parent bytes")
            part = upload(service, ORG_A, "log_part_1.xlsx", b"part one", parent_document_id=parent["document_id"],
                          parent_attachment_key=ds.table_part_key(ELEC))
            stale = repo.get_by_id(part["document_id"])  # what the still-running read holds
            service.retire_part(part["document_id"], parent["document_id"])
            monkeypatch.setattr(repo, "get_by_id", lambda _id: stale)  # the read writes its old copy's status back
            repo.update_processing_status(part["document_id"], "completed")
            monkeypatch.undo()
            now = repo.get_by_id(part["document_id"])
            assert now is not None and now["processing_status"] == "completed"
            assert now["split_retired"] is True and now["exact_duplicate_of"] == parent["document_id"]
            assert not ds.is_table_part(now) and repo.exact_copies("ENG-1") == {part["document_id"]: f"retired:{parent['document_id']}"}
            row = run("SELECT exact_duplicate_of, parent_attachment_key FROM s1_documents WHERE document_id = $1", part["document_id"])[0]
            assert row["exact_duplicate_of"] == parent["document_id"] and row["parent_attachment_key"].startswith("retired:")
    finally:
        engine.dispose()


def test_the_real_split_flow_on_postgres_and_its_rollback(seeded: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.tests.services import test_split_mixed_tables as flow
    from backend.tests.services.test_split_mixed_tables import WIDE_MERGES, XLSX, Plant, wide_rows, workbook

    monkeypatch.setattr(flow, "ORG", str(ORG_A))  # the flow's uploads and reads belong to this test's organization

    engine = create_engine(to_sync_url(APP_URL or ""))
    try:
        with scoped(S1Scope.tenant(ORG_A)):
            plant = Plant(tmp_path, monkeypatch, repository=PostgresDocumentRepository(engine))
            # 1) the split: two parts with their keys, the file halted and counting nothing, each part read on its own
            parent = plant.upload(workbook({"Brewery log": wide_rows()}, WIDE_MERGES), "log.xlsx", XLSX)
            plant.read(parent)
            parts = plant.children(parent)
            assert sorted(c["parent_attachment_key"] for c in parts) == [f"table:{GAS}", f"table:{ELEC}"]
            assert plant.run_of(parent["document_id"])["halt_reason"]["code"] == ds.HALT_SPLIT and plant.items(parent["document_id"]) == []
            assert sorted(plant.run_of(c["document_id"])["canonical_type_id"] for c in parts) == sorted([GAS, ELEC])
            assert all(len(plant.records(c["document_id"])) == 6 for c in parts)
            plant.read(parent)  # a re-read makes none
            assert len(plant.children(parent)) == 2
            # 2) the rollback: a second file whose second part cannot be stored
            second = plant.upload(workbook({"Taproom log": wide_rows("Tamarack Taproom - utility log H1 2025")}, WIDE_MERGES), "log2.xlsx", XLSX)
            real, calls = plant.uploads.upload_document, {"n": 0}

            def flaky(**kw: Any) -> dict:
                if kw.get("parent_document_id") == second["document_id"]:
                    calls["n"] += 1
                    if calls["n"] == 2:
                        raise RuntimeError("store down")
                return real(**kw)

            monkeypatch.setattr(plant.uploads, "upload_document", flaky)
            plant.read(second)
            made = plant.children(second)
            assert len(made) == 1 and made[0]["split_retired"] is True and not ds.is_table_part(made[0])
            assert plant.items(second["document_id"]) != []  # the file was read whole
            assert plant.uploads._document_repository.exact_copies("ENG-1")  # noqa: SLF001 == {made[0]["document_id"]: f"retired:{second['document_id']}"}
    finally:
        engine.dispose()
