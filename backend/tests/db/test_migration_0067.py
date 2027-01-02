"""Migration 0067 (PRO-198): ``workpaper_items`` takes the kind ``findings_field``. Rows of every earlier kind survive the
upgrade, a second upgrade changes nothing, an upgrade that cannot get its lock leaves nothing behind, the code from before
it still writes, and the downgrade refuses to delete what people typed.

Needs TEST_DATABASE_URL (owner), TEST_APP_DATABASE_URL (app_user) and TEST_DB_DISPOSABLE=1.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from backend.tests.db.test_document_parent_link_db import ADMIN_URL, alembic, asyncpg, pytestmark, run  # noqa: F401

OLD = "0064_summary_document_signoff"
NEW = "0067_findings_field_kind"
KINDS = ("ask", "finding", "examination", "document", "methodology", "calc_line", "consolidation_map",
         "quality_resolution", "line_plan")
ORG = uuid.UUID("aaaaaaaa-6700-0000-0000-000000000067")
ENGAGEMENT = uuid.UUID("aaaaaaaa-6700-0000-0000-0000000000e1")


def _wipe() -> None:
    run("DELETE FROM workpaper_items WHERE org_id = $1", ORG)
    run("DELETE FROM engagements WHERE org_id = $1", ORG)
    run("DELETE FROM organizations WHERE id = $1", ORG)


def insert(kind: str, key: str) -> None:
    run("INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) VALUES ($1, $2, $3, $4, '{}')",
        ORG, ENGAGEMENT, kind, key)


def check() -> str:
    return str(run("SELECT pg_get_constraintdef(oid) AS d FROM pg_constraint "
                   "WHERE conname = 'ck_workpaper_items_kind'")[0]["d"])


def version() -> str:
    return str(run("SELECT version_num FROM alembic_version")[0]["version_num"])


def rows() -> list[tuple[str, str]]:
    return sorted((r["kind"], r["item_key"])
                  for r in run("SELECT kind, item_key FROM workpaper_items WHERE org_id = $1", ORG))


@pytest.fixture
def seeded() -> Iterator[None]:
    assert alembic("upgrade", "head").returncode == 0
    run("DELETE FROM workpaper_items WHERE kind = 'findings_field'")
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    _wipe()
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'M', 'mig-0067')", ORG)
    run("INSERT INTO engagements (id, org_id, name, client_name) VALUES ($1, $2, 'E', 'C')", ENGAGEMENT, ORG)
    for kind in KINDS:
        insert(kind, f"old-{kind}")
    try:
        yield
    finally:
        _wipe()
        assert alembic("upgrade", "head").returncode == 0


def test_upgrade_keeps_every_kind_and_a_second_one_changes_nothing(seeded: None) -> None:
    before = rows()
    assert "findings_field" not in check()
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        insert("findings_field", "conclusions")
    for _ in range(2):
        assert alembic("upgrade", NEW).returncode == 0
        assert version() == NEW and rows() == before
        assert all(f"'{k}'" in check() for k in (*KINDS, "findings_field"))
    # the code from before the migration writes its kinds as before, and an unknown kind is still refused
    for kind in KINDS:
        insert(kind, f"after-{kind}")
    insert("findings_field", "conclusions")
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        insert("something_else", "x")


def test_an_upgrade_that_cannot_get_the_lock_leaves_nothing_behind(seeded: None) -> None:
    before = check(), rows()

    async def blocked() -> Any:
        holder = await asyncpg.connect(ADMIN_URL)
        try:
            async with holder.transaction():
                await holder.execute("LOCK TABLE workpaper_items IN ACCESS SHARE MODE")  # a long read
                return await asyncio.to_thread(alembic, "upgrade", NEW)
        finally:
            await holder.close()

    failed = asyncio.run(blocked())
    assert failed.returncode != 0 and "lock timeout" in failed.stderr
    assert version() == OLD and (check(), rows()) == before
    assert alembic("upgrade", NEW).returncode == 0 and version() == NEW


def test_the_downgrade_refuses_while_typed_text_exists(seeded: None) -> None:
    assert alembic("upgrade", NEW).returncode == 0
    insert("findings_field", "conclusions")
    refused = alembic("downgrade", OLD)
    assert refused.returncode != 0 and "Refusing to downgrade 0067_findings_field_kind: 1" in refused.stderr
    assert version() == NEW and ("findings_field", "conclusions") in rows()
    run("DELETE FROM workpaper_items WHERE kind = 'findings_field'")
    assert alembic("downgrade", OLD).returncode == 0
    assert version() == OLD and "findings_field" not in check()
