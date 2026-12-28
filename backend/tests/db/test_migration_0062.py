"""Migration 0062 on the real database (PRO-97): saved document moves that name an old facility line name the company
line, in every organization; the downgrade puts them back and is refused while a ``line_plan`` row exists.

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
NEW, OLD = "0062_company_wide_lines", "0061_ai_read_progress_ai_first"
ORG = uuid.UUID("dddddddd-0000-0000-0000-000000006201")
ORG_B = uuid.UUID("dddddddd-0000-0000-0000-000000006203")
ENG = uuid.UUID("dddddddd-0000-0000-0000-000000006202")
ENG_B = uuid.UUID("dddddddd-0000-0000-0000-000000006204")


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
    run("DELETE FROM engagement_signoffs WHERE org_id = ANY($1)", [ORG, ORG_B])
    run("DELETE FROM workpaper_items WHERE org_id = ANY($1)", [ORG, ORG_B])
    run("DELETE FROM engagements WHERE org_id = ANY($1)", [ORG, ORG_B])
    run("DELETE FROM organizations WHERE id = ANY($1)", [ORG, ORG_B])


@pytest.fixture
def seeded() -> Iterator[None]:
    assert alembic("upgrade", "head").returncode == 0
    _wipe()
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mig-0062-a'), ($2, 'B', 'mig-0062-b')", ORG, ORG_B)
    run("INSERT INTO engagements (id, org_id, name) VALUES ($1, $2, 'A'), ($3, $4, 'B')", ENG, ORG, ENG_B, ORG_B)
    try:
        yield
    finally:
        _wipe()
        assert alembic("upgrade", "head").returncode == 0


def _put(engagement: uuid.UUID, org: uuid.UUID, kind: str, key: str, payload: dict[str, Any]) -> None:
    run("INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) VALUES ($1, $2, $3, $4, $5::jsonb)",
        org, engagement, kind, key, json.dumps(payload))


def _payload(engagement: uuid.UUID, key: str) -> dict[str, Any]:
    row = run("SELECT payload FROM workpaper_items WHERE engagement_id = $1 AND kind = 'document' AND item_key = $2",
              engagement, key)[0]
    return json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]


def test_0062_rewrites_saved_moves_in_every_organization_and_the_downgrade_puts_them_back(seeded: None) -> None:
    assert alembic("downgrade", OLD).returncode == 0
    old = {"documentId": "D", "placements": [{"from": "s1:stationary:natural-gas:fac-kc01",
                                             "to": "s1:stationary:natural-gas:fac-stl2"}]}
    company = "s1:stationary:natural-gas:company"
    for engagement, org in ((ENG, ORG), (ENG_B, ORG_B)):
        _put(engagement, org, "document", "D", old)
    up = alembic("upgrade", NEW)
    assert up.returncode == 0, up.stderr
    for engagement in (ENG, ENG_B):
        assert _payload(engagement, "D")["placements"] == [{"from": company, "to": company}]
    _put(ENG, ORG, "line_plan", "plan", {})
    refused = alembic("downgrade", OLD)
    assert refused.returncode != 0 and "line_plan" in refused.stderr
    run("DELETE FROM workpaper_items WHERE engagement_id = $1 AND kind = 'line_plan'", ENG)
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    for engagement in (ENG, ENG_B):
        back = _payload(engagement, "D")
        assert back["placements"] == old["placements"] and "placedOn" not in back and "before0062" not in back
