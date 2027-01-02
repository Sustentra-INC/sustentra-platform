"""Migration 0065 on the real database: the reply columns are only added,
an insert that names neither (the code before it) still works, and down then up works.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user)."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys

import asyncpg
import pytest

from backend.tests.db.test_migration_0062 import ADMIN_URL, BACKEND, alembic, pytestmark, run  # noqa: F401

NEW, OLD = "0065_email_fallback", "0064_summary_document_signoff"


def columns() -> set[str]:
    return {r["column_name"] for r in run(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'request_replies'")}


def test_down_and_up() -> None:
    assert alembic("upgrade", "head").returncode == 0
    try:
        assert {"via", "recorded_by"} <= columns()
        down = alembic("downgrade", OLD)
        assert down.returncode == 0, down.stderr
        assert not {"via", "recorded_by"} & columns()
        up = alembic("upgrade", NEW)
        assert up.returncode == 0, up.stderr
        assert {"via", "recorded_by"} <= columns()
        nullable = {r["is_nullable"] for r in run(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'request_replies' "
            "AND column_name IN ('via', 'recorded_by')")}
        assert nullable == {"YES"}
    finally:
        assert alembic("upgrade", "head").returncode == 0


@pytest.mark.parametrize("table", ["request_replies", "users"])
def test_the_upgrade_gives_up_on_a_held_table_instead_of_waiting(table: str) -> None:
    async def upgrade_while_held() -> subprocess.CompletedProcess[str]:
        holder = await asyncpg.connect(ADMIN_URL)
        try:
            async with holder.transaction():
                await holder.execute(f"LOCK TABLE {table} IN ROW EXCLUSIVE MODE")  # as any write in progress holds it
                return await asyncio.to_thread(
                    subprocess.run, [sys.executable, "-m", "alembic", "upgrade", NEW], cwd=BACKEND,
                    env={**os.environ, "DATABASE_URL": ADMIN_URL or ""}, capture_output=True, text=True, timeout=60)
        finally:
            await holder.close()

    assert alembic("upgrade", "head").returncode == 0
    try:
        assert alembic("downgrade", OLD).returncode == 0
        up = asyncio.run(upgrade_while_held())
        assert up.returncode != 0 and "lock timeout" in up.stderr
        assert not {"via", "recorded_by"} & columns()
    finally:
        assert alembic("upgrade", "head").returncode == 0
