"""Migration 0042 (workpaper kind ``consolidation_map``): the downgrade is refused while a reviewer's mapping decision
exists, and never deletes it.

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
NEW, OLD = "0042_consolidation_map_kind", "0049_quality_resolution_kind"
ID = uuid.UUID("cccccccc-0000-0000-0000-000000004242")


def alembic(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": ADMIN_URL or ""}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True,
                          text=True)


async def _run(sql: str, *args: Any) -> list[Any]:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.is_provider', 'true', true)")
            await conn.execute("SET LOCAL session_replication_role = replica")  # no org rows needed; triggers off
            return list(await conn.fetch(sql, *args))
    finally:
        await conn.close()


def run(sql: str, *args: Any) -> list[Any]:
    return asyncio.run(_run(sql, *args))


def test_the_downgrade_refuses_while_mapping_decisions_exist_and_deletes_nothing() -> None:
    assert alembic("upgrade", "head").returncode == 0
    run("DELETE FROM workpaper_items WHERE kind = 'consolidation_map'")
    run("INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "VALUES ($1, $1, 'consolidation_map', 'k:1', CAST('{\"facility_id\": \"F1\", \"seq\": 1}' AS jsonb))", ID)
    try:
        refused = alembic("downgrade", OLD)
        assert refused.returncode != 0 and "Refusing to downgrade" in refused.stderr
        assert "1 consolidation_map" in refused.stderr
        assert len(run("SELECT 1 FROM workpaper_items WHERE kind = 'consolidation_map'")) == 1
        assert NEW in alembic("current").stdout  # still at 0042 (the failed downgrade rolled back)
    finally:
        run("DELETE FROM workpaper_items WHERE kind = 'consolidation_map'")
    ok = alembic("downgrade", OLD)  # with none it goes down, and back up
    assert ok.returncode == 0, ok.stderr
    assert alembic("upgrade", "head").returncode == 0
