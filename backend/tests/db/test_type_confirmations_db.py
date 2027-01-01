"""Migration 0055 on the real database: ``s1_document_type_confirmations`` (a person's confirmation of a document's
type after the AI double-check disagreed). Up, down, up; RLS (org B cannot see org A's rows, in the repository and in
raw SQL as ``app_user``); add-only grants; the one row per (organization, document, type); concurrent confirms.

Needs TEST_DATABASE_URL (owner, for seeding and alembic) and TEST_APP_DATABASE_URL (app_user)."""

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
from sqlalchemy.engine import Engine

from backend.app.core.db import to_sync_url
from backend.app.repositories.type_confirmation_repository import PostgresTypeConfirmationRepository

asyncpg = pytest.importorskip("asyncpg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set")

BACKEND = Path(__file__).resolve().parents[2]
NEW, OLD = "0055_document_type_confirmations", "0054_exam_notes_to_comments"
TABLE = "s1_document_type_confirmations"
ORG_A = uuid.UUID("dddddddd-0000-0000-0000-000000005501")
ORG_B = uuid.UUID("dddddddd-0000-0000-0000-000000005502")
FUEL, REFR = "CT-S1-FUELQTY", "CT-S1-REFRSVC"


def alembic(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": ADMIN_URL or ""}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True, text=True)


async def _run(sql: str, *args: Any, as_app: bool = False, tenant: uuid.UUID | None = None) -> list[Any]:
    conn = await asyncpg.connect(APP_URL if as_app else ADMIN_URL)
    try:
        async with conn.transaction():
            if tenant is not None:
                await conn.execute("SELECT set_config('app.tenant_id', $1, true)", str(tenant))
            elif not as_app:
                await conn.execute("SELECT set_config('app.is_provider', 'true', true)")
            return list(await conn.fetch(sql, *args))
    finally:
        await conn.close()


def run(sql: str, *args: Any, **kw: Any) -> list[Any]:
    return asyncio.run(_run(sql, *args, **kw))


def _wipe() -> None:
    run(f"DELETE FROM {TABLE} WHERE org_id = ANY($1)", [ORG_A, ORG_B])
    run("DELETE FROM organizations WHERE id = ANY($1)", [ORG_A, ORG_B])


@pytest.fixture
def seeded() -> Iterator[None]:
    assert alembic("upgrade", "head").returncode == 0
    _wipe()
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mig-0055-a'), ($2, 'B', 'mig-0055-b')",
        ORG_A, ORG_B)
    try:
        yield
    finally:
        _wipe()
        assert alembic("upgrade", "head").returncode == 0


@pytest.fixture
def repo() -> Iterator[PostgresTypeConfirmationRepository]:
    engine: Engine = create_engine(to_sync_url(APP_URL or ""))
    try:
        yield PostgresTypeConfirmationRepository(engine)
    finally:
        engine.dispose()


def _exists() -> bool:
    return bool(run("SELECT 1 FROM pg_class WHERE relname = $1", TABLE))


def test_0055_goes_down_and_up_and_a_single_head(seeded: None) -> None:
    assert _exists()
    # at or past 0055: a later migration (0056, the document parent link) sits on top of it
    assert run("SELECT version_num FROM alembic_version")[0]["version_num"] in (
        NEW, "0056_document_parent_link", "0057_exam_notes_rerun", "0058_email_attachment_key",
        "0059_document_exact_duplicate", "0060_methodology_edit_reaccept", "0061_ai_read_progress_ai_first", "0063_evidence_line_signoff", "0062_company_wide_lines", "0064_summary_document_signoff", "0065_email_fallback", "0066_inquiry_lines", "0067_inquiry_uploads")
    heads = alembic("heads")
    assert heads.returncode == 0 and heads.stdout.count("(head)") == 1
    down = alembic("downgrade", OLD)  # down through 0056 and 0055 when this is not the head
    assert down.returncode == 0, down.stderr
    assert not _exists() and not run("SELECT 1 FROM pg_policies WHERE tablename = $1", TABLE)
    up = alembic("upgrade", NEW)
    assert up.returncode == 0, up.stderr
    assert alembic("upgrade", "head").returncode == 0
    assert alembic("downgrade", NEW).returncode == 0
    assert _exists() and run("SELECT count(*) AS n FROM pg_policies WHERE tablename = $1", TABLE)[0]["n"] == 1
    assert run("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = $1", TABLE)[0][:] == (True, True)


def test_confirm_stores_once_and_a_second_confirm_changes_nothing(seeded: None, repo: Any) -> None:
    row, created = repo.confirm(org_id=str(ORG_A), engagement_id="ENG-1", document_id="D", canonical_type_id=FUEL,
                                confirmed_by="first@x.test")
    again, created_again = repo.confirm(org_id=str(ORG_A), engagement_id="ENG-1", document_id="D",
                                        canonical_type_id=FUEL, confirmed_by="second@x.test")
    assert created is True and created_again is False
    assert again == row and row["confirmed_by"] == "first@x.test"
    repo.confirm(org_id=str(ORG_A), engagement_id="ENG-1", document_id="D", canonical_type_id=REFR, confirmed_by="a@x.test")
    assert repo.confirmed_pairs(str(ORG_A), ["D", "E"]) == {("D", FUEL), ("D", REFR)}
    assert run(f"SELECT count(*) AS n FROM {TABLE}")[0]["n"] == 2


def test_org_b_cannot_read_or_use_org_as_confirmation(seeded: None, repo: Any) -> None:
    repo.confirm(org_id=str(ORG_A), engagement_id="ENG-1", document_id="D", canonical_type_id=FUEL, confirmed_by="a@x.test")
    assert repo.get(str(ORG_B), "D", FUEL) is None and repo.confirmed_pairs(str(ORG_B), ["D"]) == set()
    # raw SQL as app_user in B's scope: nothing is visible, and a row for A cannot be written
    assert run(f"SELECT * FROM {TABLE}", as_app=True, tenant=ORG_B) == []
    assert len(run(f"SELECT * FROM {TABLE}", as_app=True, tenant=ORG_A)) == 1
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):  # RLS WITH CHECK
        run(f"INSERT INTO {TABLE} (org_id, engagement_id, document_id, canonical_type_id, confirmed_by) "
            "VALUES ($1, 'E', 'D2', 'T', 'b@x.test')", ORG_A, as_app=True, tenant=ORG_B)
    # B confirming the same document id and type has its own row (the organization is part of the key)
    _, created = repo.confirm(org_id=str(ORG_B), engagement_id="ENG-B", document_id="D", canonical_type_id=FUEL,
                              confirmed_by="b@x.test")
    assert created is True and repo.get(str(ORG_A), "D", FUEL)["confirmed_by"] == "a@x.test"


def test_the_app_user_can_only_add_rows(seeded: None, repo: Any) -> None:
    repo.confirm(org_id=str(ORG_A), engagement_id="ENG-1", document_id="D", canonical_type_id=FUEL, confirmed_by="a@x.test")
    for sql in (f"UPDATE {TABLE} SET confirmed_by = 'x'", f"DELETE FROM {TABLE}", f"TRUNCATE {TABLE}"):
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            run(sql, as_app=True, tenant=ORG_A)


def test_empty_ids_are_refused(seeded: None) -> None:
    for ids in (("", "D", "T"), ("E", "", "T"), ("E", "D", "")):
        with pytest.raises(asyncpg.exceptions.CheckViolationError):
            run(f"INSERT INTO {TABLE} (org_id, engagement_id, document_id, canonical_type_id, confirmed_by) "
                "VALUES ($1, $2, $3, $4, 'a@x.test')", ORG_A, *ids)


def test_two_tabs_confirming_at_once_make_one_row_and_one_created(seeded: None, repo: Any) -> None:
    created: list[bool] = []

    def confirm(i: int) -> None:
        _, new = repo.confirm(org_id=str(ORG_A), engagement_id="ENG-1", document_id="D", canonical_type_id=FUEL,
                              confirmed_by=f"u{i}@x.test")
        created.append(new)

    threads = [threading.Thread(target=confirm, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(created) == [False] * 5 + [True]
    assert run(f"SELECT count(*) AS n FROM {TABLE}")[0]["n"] == 1
