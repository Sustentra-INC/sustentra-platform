"""Migration 0060 on the real database (MVP-436): every Methodology decision that is ``edited`` becomes ``accepted`` with
``edited: true`` (same value, reviewer and time), so no engagement's numbers change when an edit stops counting on its
own. Accepted, pending and rejected decisions, other kinds of workpaper item and ``value_history`` are left alone, and
the downgrade puts the edited ones back.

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
NEW, OLD = "0060_methodology_edit_reaccept", "0059_document_exact_duplicate"
ORG = uuid.UUID("dddddddd-0000-0000-0000-000000006001")
ORG_B = uuid.UUID("dddddddd-0000-0000-0000-000000006003")
ENG = uuid.UUID("dddddddd-0000-0000-0000-000000006002")
ENG_B = uuid.UUID("dddddddd-0000-0000-0000-000000006004")
BY = {"name": "Ann", "login": "ann@a.test"}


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
    run("DELETE FROM workpaper_items WHERE org_id = ANY($1)", [ORG, ORG_B])
    run("DELETE FROM engagements WHERE org_id = ANY($1)", [ORG, ORG_B])
    run("DELETE FROM organizations WHERE id = ANY($1)", [ORG, ORG_B])


@pytest.fixture
def seeded() -> Iterator[None]:
    assert alembic("upgrade", "head").returncode == 0
    _wipe()
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mig-0060-a'), ($2, 'B', 'mig-0060-b')", ORG, ORG_B)
    run("INSERT INTO engagements (id, org_id, name) VALUES ($1, $2, 'A'), ($3, $4, 'B')", ENG, ORG, ENG_B, ORG_B)
    try:
        yield
    finally:
        _wipe()
        assert alembic("upgrade", "head").returncode == 0


def _decision(status: str, value: Any, **more: Any) -> dict[str, Any]:
    return {"status": status, "value": value, "by": BY, "at": "2026-12-01T10:00:00.000Z", **more}


def _put(engagement: uuid.UUID, org: uuid.UUID, kind: str, key: str, payload: dict[str, Any]) -> None:
    run("INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) VALUES ($1, $2, $3, $4, $5::jsonb)",
        org, engagement, kind, key, json.dumps(payload))


def _payload(engagement: uuid.UUID, kind: str, key: str) -> dict[str, Any]:
    row = run("SELECT payload FROM workpaper_items WHERE engagement_id = $1 AND kind = $2 AND item_key = $3", engagement, kind, key)[0]
    return json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]


def _seed_rows() -> None:
    history = [_decision("accepted", "Yes")]
    for engagement, org in ((ENG, ORG), (ENG_B, ORG_B)):  # two organizations: the migration reaches every tenant
        _put(engagement, org, "methodology", "exclusion:inventory",
             {"field_id": "exclusion:inventory", "suggestion": None, "history": [], "value_history": history,
              "decision": _decision("edited", "2023", reason="Report is wrong")})
    _put(ENG, ORG, "methodology", "gwp", {"field_id": "gwp", "suggestion": None, "history": [],
                                         "decision": _decision("edited", {"set": "AR6", "horizon": "100-year"})})
    _put(ENG, ORG, "methodology", "category:scope1:mobile", {"field_id": "x", "decision": _decision("accepted", "Yes")})
    _put(ENG, ORG, "methodology", "category:scope1:process", {"field_id": "x", "decision": _decision("pending", None)})
    _put(ENG, ORG, "methodology", "category:scope1:fugitive", {"field_id": "x", "decision": _decision("rejected", None, reason="r")})
    _put(ENG, ORG, "methodology", "category:scope1:stationary", {"field_id": "x", "suggestion": {"value": "Yes"}, "decision": None})
    _put(ENG, ORG, "methodology", "__meta__", {"prefill_ran_at": "2026-12-01"})  # no decision at all
    _put(ENG, ORG, "ask", "ask-1", {"decision": _decision("edited", "line decision of another kind")})


def test_edited_methodology_decisions_become_accepted_with_the_marker_and_nothing_else_changes(seeded: None) -> None:
    assert alembic("downgrade", OLD).returncode == 0
    _seed_rows()
    up = alembic("upgrade", NEW)
    assert up.returncode == 0, up.stderr
    for engagement in (ENG, ENG_B):
        moved = _payload(engagement, "methodology", "exclusion:inventory")
        assert moved["decision"] == _decision("accepted", "2023", reason="Report is wrong", edited=True)  # value, who, when, reason kept
        assert moved["value_history"] == [_decision("accepted", "Yes")]  # earlier decisions are left as they are
    assert _payload(ENG, "methodology", "gwp")["decision"] == _decision("accepted", {"set": "AR6", "horizon": "100-year"}, edited=True)
    assert _payload(ENG, "methodology", "category:scope1:mobile")["decision"] == _decision("accepted", "Yes")  # no marker invented
    assert _payload(ENG, "methodology", "category:scope1:process")["decision"] == _decision("pending", None)
    assert _payload(ENG, "methodology", "category:scope1:fugitive")["decision"] == _decision("rejected", None, reason="r")
    assert _payload(ENG, "methodology", "category:scope1:stationary")["decision"] is None
    assert "decision" not in _payload(ENG, "methodology", "__meta__")
    assert _payload(ENG, "ask", "ask-1")["decision"]["status"] == "edited"  # not a Methodology item: untouched


def test_the_migration_is_safe_to_run_again_and_goes_down_and_back(seeded: None) -> None:
    assert alembic("downgrade", OLD).returncode == 0
    _seed_rows()
    assert alembic("upgrade", NEW).returncode == 0
    assert alembic("upgrade", NEW).returncode == 0  # nothing left to change
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    back = _payload(ENG, "methodology", "exclusion:inventory")["decision"]
    assert back == _decision("edited", "2023", reason="Report is wrong")  # as before: edited, no marker
    assert _payload(ENG, "methodology", "category:scope1:mobile")["decision"] == _decision("accepted", "Yes")
    assert _payload(ENG, "ask", "ask-1")["decision"]["status"] == "edited"
    assert alembic("upgrade", NEW).returncode == 0
    assert _payload(ENG, "methodology", "exclusion:inventory")["decision"]["status"] == "accepted"
