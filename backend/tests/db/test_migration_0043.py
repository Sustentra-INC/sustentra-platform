"""Migration 0043 (comment target type ``calc_box``): the downgrade is refused while notes exist, never deletes them.

Runs alembic against TEST_DATABASE_URL and always leaves the database at head.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

asyncpg = pytest.importorskip("asyncpg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set")

BACKEND = Path(__file__).resolve().parents[2]
NEW, OLD = "0043_comment_calc_box", "0041_ai_read_progress"
ID = uuid.UUID("cccccccc-0000-0000-0000-000000004343")


def alembic(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": ADMIN_URL or ""}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True,
                          text=True)


async def _run(sql: str, *args: Any) -> list[Any]:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.is_provider', 'true', true)")
            await conn.execute("SET LOCAL session_replication_role = replica")  # no org / engagement rows needed
            return list(await conn.fetch(sql, *args))
    finally:
        await conn.close()


def run(sql: str, *args: Any) -> list[Any]:
    return asyncio.run(_run(sql, *args))


def test_the_downgrade_refuses_while_calc_box_notes_exist_and_deletes_nothing() -> None:
    assert alembic("upgrade", "head").returncode == 0
    run("DELETE FROM engagement_comment_versions WHERE comment_id IN "
        "(SELECT id FROM engagement_comments WHERE target_type = 'request')")
    run("DELETE FROM engagement_comments WHERE target_type = 'request'")  # DA-1 notes would stop the step-down
    assert alembic("downgrade", NEW).returncode == 0  # DA-1's 0052 sits on top; this test is about 0043 (no request notes)
    # earlier tests of the session may have left notes (the test database is disposable)
    run("DELETE FROM engagement_comment_versions WHERE comment_id IN "
        "(SELECT id FROM engagement_comments WHERE target_type = 'calc_box')")
    run("DELETE FROM engagement_comments WHERE target_type = 'calc_box'")
    run("INSERT INTO engagement_comments (id, org_id, engagement_id, target_type, target_key, body, author_name) "
        "VALUES ($1, $1, $1, 'calc_box', $2, 'a note', 'Jane')", ID, "a" * 40 + ":activity")
    try:
        refused = alembic("downgrade", OLD)
        assert refused.returncode != 0 and "Refusing to downgrade" in refused.stderr and "1 calc_box" in refused.stderr
        assert run("SELECT body FROM engagement_comments WHERE id = $1", ID)[0]["body"] == "a note"
        assert NEW in alembic("current").stdout  # still at 0043 (the failed downgrade rolled back)
        # a deleted note counts too: the row is still there
        run("UPDATE engagement_comments SET deleted_at = now() WHERE id = $1", ID)
        assert alembic("downgrade", OLD).returncode != 0
    finally:
        run("DELETE FROM engagement_comments WHERE id = $1", ID)
    ok = alembic("downgrade", OLD)  # with no notes it goes down, and back up
    assert ok.returncode == 0, ok.stderr
    assert alembic("upgrade", "head").returncode == 0
