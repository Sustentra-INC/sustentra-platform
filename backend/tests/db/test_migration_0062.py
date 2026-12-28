"""Migration 0062 on the real database (PRO-97): each existing engagement's Level 2s with reviewer work, read from
every place work is saved, are written to ``engagements.lines_before_0062`` in every organization. Settings and saved
work are unchanged and no sign-off's basis moves; an engagement that cannot be read keeps all its lines and does not
stop the others; running up twice writes nothing more; the downgrade restores and is refused while a ``line_plan`` row
exists.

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
from urllib.parse import quote

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from backend.app.services import engagement_service, signoff_service
from backend.app.services.comment_service import box_prefix
from backend.tests.services.test_calculation_lines import KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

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
    # TRUNCATE: the calculation-line, sign-off and review rows are add-only, so they cannot be deleted
    run("TRUNCATE workpaper_items, engagement_signoffs, engagement_comments, s1_review_decisions, "
        "s1_extraction_results, s1_documents CASCADE")
    run("TRUNCATE users, organizations CASCADE")


@pytest.fixture
def seeded() -> Iterator[None]:
    assert alembic("upgrade", "head").returncode == 0
    _wipe()
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mig-0062-a'), ($2, 'B', 'mig-0062-b')", ORG, ORG_B)
    try:
        yield
    finally:
        _wipe()
        assert alembic("upgrade", "head").returncode == 0


def _engagement(engagement: uuid.UUID, org: uuid.UUID, settings: dict[str, Any]) -> None:
    run("INSERT INTO engagements (id, org_id, name, settings) VALUES ($1, $2, 'E', $3::jsonb)",
        engagement, org, json.dumps(settings))


def _put(engagement: uuid.UUID, org: uuid.UUID, kind: str, key: str, payload: dict[str, Any]) -> None:
    run("INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) VALUES ($1, $2, $3, $4, $5::jsonb)",
        org, engagement, kind, key, json.dumps(payload))


def _document(engagement: uuid.UUID, org: uuid.UUID, document_id: str, decision: str | None) -> None:
    store = FakeStore()
    store.add_document(document_id, "CT-S1-FUELQTY", [_gas(100)], engagement_id=str(engagement), org_id=str(org),
                       decision=decision)
    records = {"s1_documents": [{**store.documents[0], "processing_status": "processed", "evidence_id": document_id}],
               "s1_extraction_results": store.results[document_id], "s1_review_decisions": store.reviews[document_id]}
    for table, rows in records.items():
        for number, record in enumerate(rows):
            filters = {"document_id": document_id}
            if table == "s1_documents":
                filters.update(engagement_id=str(engagement), evidence_id=document_id, processing_status="processed")
            if table == "s1_review_decisions":
                record = {**record, "review_decision_id": f"{document_id}-{number}"}
                filters.update(review_decision_id=record["review_decision_id"], candidate_id=record["candidate_id"],
                               field_name=record["field_name"], evidence_id=document_id)
            if table == "s1_extraction_results":
                filters.update(pipeline_run_id=f"run-{document_id}", evidence_id=document_id)
            record = {**record, **filters, "org_id": str(org)}  # the columns must match the record
            names = ["org_id", "record", *filters]
            values = ", ".join(f"${i}" + ("::jsonb" if name == "record" else "") for i, name in enumerate(names, 1))
            run(f"INSERT INTO {table} ({', '.join(names)}) VALUES ({values})", org, json.dumps(record),
                *filters.values())


def _settings(engagement: uuid.UUID) -> dict[str, Any]:
    value = run("SELECT settings FROM engagements WHERE id = $1", engagement)[0]["settings"]
    return json.loads(value) if isinstance(value, str) else value


def _kept(engagement: uuid.UUID) -> list[str] | None:
    value = run("SELECT lines_before_0062 AS k FROM engagements WHERE id = $1", engagement)[0]["k"]
    return json.loads(value) if value else None


def _saved() -> list[str]:
    """Every row of reviewer work, as text."""

    out: list[str] = []
    for table in ("workpaper_items", "engagement_comments", "engagement_signoffs", "s1_review_decisions"):
        out += sorted(str(dict(r)) for r in run(f"SELECT * FROM {table} WHERE org_id = ANY($1)", [ORG, ORG_B]))
    return out


def _bases() -> dict[uuid.UUID, dict[str, str]]:
    async def read() -> dict[uuid.UUID, dict[str, str]]:
        engine = create_async_engine((ADMIN_URL or "").replace("postgresql://", "postgresql+asyncpg://", 1))
        try:
            async with AsyncSession(engine) as db:
                await db.execute(text("SELECT set_config('app.is_provider', 'true', true)"))
                rows = (await db.execute(text("SELECT * FROM engagements WHERE org_id = ANY(:o)"),
                                         {"o": [ORG, ORG_B]})).mappings().all()
                # read as the app reads it, with the kept lines when the schema has them
                return {row["id"]: await signoff_service.compute_basis(db, engagement_service._row(row))
                        for row in rows}
        finally:
            await engine.dispose()

    return asyncio.run(read())


GAS_KC = "s1:stationary:natural-gas:fac-kc01"


def test_0062_keeps_the_level_2s_with_work_in_every_organization_and_the_downgrade_restores(seeded: None) -> None:
    assert alembic("downgrade", OLD).returncode == 0
    base = {"facilities": [KC, STL]}
    # one engagement per place work is saved, each with that work alone
    cases = ["company_figure", "decision", "suggestion", "sign_off", "note", "box_note", "task", "request", "move",
             "accepted", "none"]
    user = uuid.UUID(int=ENG.int + 1000)
    run("INSERT INTO users (id, org_id, email, role) VALUES ($1, $2, 'mig62@acme.test', 'org_member')", user, ORG)
    engagements = {name: uuid.UUID(int=ENG.int + 10 + i) for i, name in enumerate(cases)}
    for i, (name, engagement) in enumerate(engagements.items()):
        org = ORG if i % 2 else ORG_B
        extra = {"recalculation": {"reported_lines": {GAS_KC: 5}}} if name == "company_figure" else {}
        _engagement(engagement, org, {**base, **extra})
        _document(engagement, org, f"mig62-{name}", "accepted" if name == "accepted" else None)
        event = {"line_key": GAS_KC, "stream": "choice|ef_source|", "target": "choice", "target_id": "ef_source"}
        if name in ("decision", "suggestion"):
            decision = {"status": "edited", "value": "x"} if name == "decision" else None
            _put(engagement, org, "calc_line", "k:1", {**event, "record": {"decision": decision, "history": []}})
        if name == "sign_off":
            run("INSERT INTO engagement_signoffs (org_id, engagement_id, target_type, target_key, action, seq_no, name,"
                " initials) VALUES ($1, $2, 'calc_line', $3, 'signed', 1, 'R', 'R')", org, engagement, GAS_KC)
        if name == "note":
            run("INSERT INTO engagement_comments (org_id, engagement_id, target_type, target_key, body, author_name)"
                " VALUES ($1, $2, 'calc_line', $3, 'Checked', 'R')", org, engagement, GAS_KC)
        if name == "box_note":
            run("INSERT INTO engagement_comments (org_id, engagement_id, target_type, target_key, body, author_name)"
                " VALUES ($1, $2, 'calc_box', $3, 'Checked', 'R')", org, engagement,
                f"{box_prefix(GAS_KC)}:total.CO2")
        if name == "task":
            run("INSERT INTO tasks (org_id, engagement_id, title, link, assignee_user_id, requested_by_user_id)"
                " VALUES ($1, $2, 'Check', $3, $4, $4)", org, engagement,
                f"/?view=schedule&line={quote(GAS_KC, safe='')}", user)
        if name == "request":
            _put(engagement, org, "ask", "ask-1", {"source": {"itemLabel": "Gas", "lineKey": GAS_KC}})
        if name == "move":
            _put(engagement, org, "document", f"mig62-{name}", {"documentId": f"mig62-{name}", "placements": [
                {"from": "general:stationary", "to": GAS_KC}]})
    before_settings = {n: _settings(e) for n, e in engagements.items()}
    saved, bases = _saved(), _bases()

    up = alembic("upgrade", NEW)
    assert up.returncode == 0, up.stderr
    with_work = {n for n in cases if n not in ("suggestion", "none")}
    for name, engagement in engagements.items():
        assert _kept(engagement) == (["stationary:natural-gas"] if name in with_work else None), name
    assert {n: _settings(e) for n, e in engagements.items()} == before_settings
    assert _saved() == saved and _bases() == bases

    assert alembic("downgrade", OLD).returncode == 0
    assert {n: _settings(e) for n, e in engagements.items()} == before_settings and _saved() == saved
    for _ in range(2):  # up twice changes nothing
        assert alembic("upgrade", NEW).returncode == 0
    first = {n: _kept(e) for n, e in engagements.items()}
    assert alembic("stamp", OLD).returncode == 0
    again = alembic("upgrade", NEW)
    assert again.returncode == 0, again.stderr
    assert {n: _kept(e) for n, e in engagements.items()} == first

    _put(engagements["none"], ORG_B, "line_plan", "plan", {})
    refused = alembic("downgrade", OLD)
    assert refused.returncode != 0 and "line_plan" in refused.stderr
    run("DELETE FROM workpaper_items WHERE kind = 'line_plan' AND org_id = ANY($1)", [ORG, ORG_B])


def test_0062_an_engagement_that_cannot_be_read_keeps_all_its_lines_and_stops_nothing(seeded: None) -> None:
    assert alembic("downgrade", OLD).returncode == 0
    broken, fine = uuid.UUID(int=ENG.int + 40), uuid.UUID(int=ENG.int + 41)
    for engagement, org in ((broken, ORG), (fine, ORG_B)):
        _engagement(engagement, org, {"facilities": [KC, STL]})
        _document(engagement, org, f"mig62-{engagement.int % 100}", "accepted")
    run("UPDATE s1_extraction_results SET record = jsonb_set(record, '{items}', '\"secret words\"') "
        "WHERE document_id = $1", f"mig62-{broken.int % 100}")

    up = alembic("upgrade", NEW)

    assert up.returncode == 0, up.stderr
    assert _kept(broken) == ["*"] and _kept(fine) == ["stationary:natural-gas"]
    said = up.stdout + up.stderr
    assert str(broken) in said and "secret words" not in said
