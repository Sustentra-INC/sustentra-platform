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
    run("DELETE FROM engagement_signoffs WHERE org_id = ANY($1)", [ORG, ORG_B])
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
    _put(ENG, ORG, "methodology", "meta:state", {"prefill_ran_at": "2026-12-01"})  # no decision at all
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
    assert "decision" not in _payload(ENG, "methodology", "meta:state")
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


# --- sign-offs stay valid ---------------------------------------------------------------------------------------------

async def _app_fingerprint(engagement: uuid.UUID) -> dict[str, str]:
    """The fingerprint exactly as the app computes it for a sign-off (signoff_service._BASIS)."""

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from backend.app.services import signoff_service

    engine = create_async_engine((ADMIN_URL or "").replace("postgresql://", "postgresql+asyncpg://"))
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT set_config('app.is_provider', 'true', true)"))
            row = (await conn.execute(signoff_service._BASIS, {"eid": engagement, "meta": signoff_service.META_KEY})).mappings().one()
            return dict(row)
    finally:
        await engine.dispose()


def _methodology_part(engagement: uuid.UUID) -> str:
    return asyncio.run(_app_fingerprint(engagement))["methodology"]


def _sign(engagement: uuid.UUID, org: uuid.UUID, target: str, seq: int, methodology: str) -> None:
    run("INSERT INTO engagement_signoffs (org_id, engagement_id, target_type, target_key, action, role, seq_no, name, "
        "initials, basis) VALUES ($1, $2, 'page', $3, 'signed', 'reviewer', $4, 'Ann', 'AA', $5::jsonb)",
        org, engagement, target, seq, json.dumps({"methodology": methodology, "values": "0:0"}))


def _basis(engagement: uuid.UUID, target: str) -> dict[str, Any]:
    row = run("SELECT basis FROM engagement_signoffs WHERE engagement_id = $1 AND target_key = $2", engagement, target)[0]
    return json.loads(row["basis"]) if isinstance(row["basis"], str) else row["basis"]


def test_a_current_sign_off_stays_current_and_a_stale_one_stays_stale(seeded: None) -> None:
    assert alembic("downgrade", OLD).returncode == 0
    _seed_rows()
    before = _methodology_part(ENG)
    _sign(ENG, ORG, "methodology_review", 1, before)  # signed at today's methodology: current
    _sign(ENG, ORG, "verification", 1, "3:stale-before-the-migration")  # already stale for a real reason
    other_before = _methodology_part(ENG_B)
    _sign(ENG_B, ORG_B, "methodology_review", 1, other_before)
    assert alembic("upgrade", NEW).returncode == 0
    after = _methodology_part(ENG)
    assert after != before  # the rewrite does change the fingerprint ...
    assert _basis(ENG, "methodology_review")["methodology"] == after  # ... so the current sign-off follows it
    assert _basis(ENG, "methodology_review")["values"] == "0:0"  # the other parts are untouched
    assert _basis(ENG, "verification")["methodology"] == "3:stale-before-the-migration"  # a stale one stays stale
    assert _methodology_part(ENG_B) != other_before
    assert _basis(ENG_B, "methodology_review")["methodology"] == _methodology_part(ENG_B)
    # a real change after the migration still moves the fingerprint
    run("UPDATE workpaper_items SET payload = jsonb_set(payload, '{decision,value}', '\"2030\"') "
        "WHERE engagement_id = $1 AND item_key = 'exclusion:inventory'", ENG)
    assert _methodology_part(ENG) != _basis(ENG, "methodology_review")["methodology"]
    run("UPDATE workpaper_items SET payload = jsonb_set(payload, '{decision,value}', '\"2023\"') "
        "WHERE engagement_id = $1 AND item_key = 'exclusion:inventory'", ENG)
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    assert _basis(ENG, "methodology_review")["methodology"] == before  # and back again on the way down
    assert _basis(ENG, "verification")["methodology"] == "3:stale-before-the-migration"


def test_an_engagement_with_no_edited_field_keeps_its_sign_off_untouched(seeded: None) -> None:
    assert alembic("downgrade", OLD).returncode == 0
    _put(ENG, ORG, "methodology", "category:scope1:mobile", {"field_id": "x", "decision": _decision("accepted", "Yes")})
    part = _methodology_part(ENG)
    _sign(ENG, ORG, "methodology_review", 1, part)
    assert alembic("upgrade", NEW).returncode == 0
    assert _basis(ENG, "methodology_review")["methodology"] == part == _methodology_part(ENG)


def test_the_migrations_fingerprint_is_the_apps(seeded: None) -> None:
    """The copy in the migration must equal signoff_service._BASIS, or a rebased sign-off would read stale."""

    import importlib.util

    path = BACKEND / "migrations" / "versions" / "0060_methodology_edit_reaccept.py"
    spec = importlib.util.spec_from_file_location("m0060", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert alembic("downgrade", OLD).returncode == 0
    _seed_rows()
    ours = run("SELECT (" + module._FINGERPRINT.format(eid="$1::uuid") + ") AS fp", ENG)[0]["fp"]
    assert ours == _methodology_part(ENG)
