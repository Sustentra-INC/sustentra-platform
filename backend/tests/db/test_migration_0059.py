"""Migration 0059 on the real database: ``s1_documents.content_sha256`` and ``exact_duplicate_of`` (B6).

Up, down, up; each column must equal the record's own value (a CHECK); documents stored before keep their rows and
have NULL; a downgrade keeps the values in the records and a re-upgrade fills the columns from them; the unique index
lets one original per organization, engagement and content hash in, and never matches across organizations or
engagements.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

asyncpg = pytest.importorskip("asyncpg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set")

BACKEND = Path(__file__).resolve().parents[2]
NEW, OLD = "0059_document_exact_duplicate", "0058_email_attachment_key"
ORG_A = uuid.UUID("dddddddd-0000-0000-0000-000000005901")
ORG_B = uuid.UUID("dddddddd-0000-0000-0000-000000005902")
SHA = "a" * 64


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
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mig-0059-a'), ($2, 'B', 'mig-0059-b')", ORG_A, ORG_B)
    try:
        yield
    finally:
        _wipe()
        assert alembic("upgrade", "head").returncode == 0


def _insert(doc: str, org: uuid.UUID, engagement: str = "ENG-1", sha: str | None = SHA, copy_of: str | None = None,
            *, columns: bool = True) -> None:
    record = {"document_id": doc, "engagement_id": engagement, "evidence_id": f"EV-{doc}", "processing_status": "completed",
              "org_id": str(org), "content_sha256": sha, "exact_duplicate_of": copy_of}
    if columns:
        run("INSERT INTO s1_documents (org_id, document_id, engagement_id, evidence_id, processing_status, batch_id, "
            "content_sha256, exact_duplicate_of, record) VALUES ($1, $2, $3, $4, 'completed', NULL, $5, $6, $7::jsonb)",
            org, doc, engagement, f"EV-{doc}", sha, copy_of, json.dumps(record))
    else:  # a document stored before 0059: its record has neither key
        record = {k: v for k, v in record.items() if k not in ("content_sha256", "exact_duplicate_of")}
        run("INSERT INTO s1_documents (org_id, document_id, engagement_id, evidence_id, processing_status, batch_id, record) "
            "VALUES ($1, $2, $3, $4, 'completed', NULL, $5::jsonb)", org, doc, engagement, f"EV-{doc}", json.dumps(record))


def _columns() -> set[str]:
    return {r["column_name"] for r in run("SELECT column_name FROM information_schema.columns WHERE table_name = 's1_documents'")}


def test_0059_goes_down_and_up(seeded: None) -> None:
    assert {"content_sha256", "exact_duplicate_of"} <= _columns()
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    assert not ({"content_sha256", "exact_duplicate_of"} & _columns())
    assert not run("SELECT 1 FROM pg_indexes WHERE indexname = 'uq_s1_documents_one_original_per_content'")
    up = alembic("upgrade", NEW)
    assert up.returncode == 0, up.stderr
    assert {"content_sha256", "exact_duplicate_of"} <= _columns()
    assert run("SELECT 1 FROM pg_indexes WHERE indexname = 'uq_s1_documents_one_original_per_content'")


def test_documents_stored_before_have_null_and_keep_their_rows(seeded: None) -> None:
    assert alembic("downgrade", OLD).returncode == 0
    _insert("D-OLD", ORG_A, columns=False)
    assert alembic("upgrade", NEW).returncode == 0
    row = run("SELECT content_sha256, exact_duplicate_of FROM s1_documents WHERE document_id = 'D-OLD'")[0]
    assert row["content_sha256"] is None and row["exact_duplicate_of"] is None


def test_a_columns_value_must_equal_the_records(seeded: None) -> None:
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        run("INSERT INTO s1_documents (org_id, document_id, engagement_id, evidence_id, processing_status, batch_id, "
            "content_sha256, record) VALUES ($1, 'D-X', 'ENG-1', 'EV-X', 'completed', NULL, $2, $3::jsonb)", ORG_A, SHA,
            json.dumps({"document_id": "D-X", "engagement_id": "ENG-1", "evidence_id": "EV-X",
                        "processing_status": "completed", "org_id": str(ORG_A)}))


def test_one_original_per_organization_engagement_and_content_hash(seeded: None) -> None:
    _insert("D-1", ORG_A)
    _insert("D-2", ORG_A, copy_of="D-1")  # any number of copies
    _insert("D-3", ORG_A, copy_of="D-1")
    _insert("D-4", ORG_A, engagement="ENG-2")  # another engagement
    _insert("D-5", ORG_B)  # another organization, same engagement id
    _insert("D-6", ORG_A, sha="b" * 64)  # other bytes
    with pytest.raises(asyncpg.exceptions.UniqueViolationError):
        _insert("D-7", ORG_A)  # a second original of the same bytes


def test_values_in_the_records_survive_down_and_up(seeded: None) -> None:
    _insert("D-1", ORG_A)
    _insert("D-2", ORG_A, copy_of="D-1")
    assert alembic("downgrade", OLD).returncode == 0
    up = alembic("upgrade", "head")
    assert up.returncode == 0, up.stderr
    rows = run("SELECT document_id, content_sha256, exact_duplicate_of FROM s1_documents WHERE org_id = $1 "
               "ORDER BY document_id", ORG_A)
    assert [(r["document_id"], r["content_sha256"], r["exact_duplicate_of"]) for r in rows] == [
        ("D-1", SHA, None), ("D-2", SHA, "D-1")]
