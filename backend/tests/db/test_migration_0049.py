"""Migration 0049 (``workpaper_items`` kind ``quality_resolution``): the downgrade is refused while resolutions exist
and deletes nothing. Runs alembic against TEST_DATABASE_URL and always leaves the database at head."""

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
NEW, OLD = "0049_quality_resolution_kind", "0043_comment_calc_box"
ID = uuid.UUID("cccccccc-0000-0000-0000-000000004949")
KEY = "abcdefabcdefabcdefab"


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


def test_the_downgrade_refuses_while_resolutions_exist_and_deletes_nothing() -> None:
    assert alembic("upgrade", "head").returncode == 0
    run("DELETE FROM workpaper_items WHERE kind = 'quality_resolution'")
    run("INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "VALUES ($1, $1, 'quality_resolution', $2, '{\"resolution\": \"not_duplicate\"}'::jsonb)", ID, KEY)
    try:
        refused = alembic("downgrade", OLD)
        assert refused.returncode != 0 and "Refusing to downgrade" in refused.stderr and "1 quality_resolution" in refused.stderr
        assert run("SELECT payload->>'resolution' AS r FROM workpaper_items WHERE item_key = $1", KEY)[0]["r"] == "not_duplicate"
        assert NEW in alembic("current").stdout  # still at 0049
    finally:
        run("DELETE FROM workpaper_items WHERE item_key = $1 AND kind = 'quality_resolution'", KEY)
    ok = alembic("downgrade", OLD)
    assert ok.returncode == 0, ok.stderr
    assert alembic("upgrade", "head").returncode == 0
