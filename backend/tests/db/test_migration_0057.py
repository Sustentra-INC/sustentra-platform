"""Migration 0057: runs 0054's examination-note mover again, for notes written after 0054 ran.

Runs alembic against TEST_DATABASE_URL (down to 0056, seeds, up again) and always leaves the database at head.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import pytest

asyncpg = pytest.importorskip("asyncpg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set")

BACKEND = Path(__file__).resolve().parents[2]
NEW, OLD = "0057_exam_notes_rerun", "0056_document_parent_link"
ORG = uuid.UUID("dddddddd-0000-0000-0000-000000005701")
ENG = uuid.UUID("dddddddd-0000-0000-0000-000000005711")
USER = uuid.UUID("dddddddd-0000-0000-0000-000000005721")
T1 = datetime(2026, 12, 3, 10, 30, tzinfo=UTC)
T2 = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
PREFIX = "[Moved from the examination note]"
LINE = "s1:stationary:natural-gas:fac-kc01"


def alembic(*args: str, url: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": url or ADMIN_URL or ""}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True,
                          text=True)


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


def item(key: str, payload: Any, *, created_by: uuid.UUID | None = None, at: datetime = T1) -> uuid.UUID:
    return run("INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by, "
               "created_at, updated_at) VALUES ($1, $2, 'examination', $3, $4::jsonb, $5, $5, $6, $6) RETURNING id",
               ORG, ENG, key, json.dumps(payload), created_by, at)[0]["id"]


def comments() -> list[Any]:
    return run("SELECT * FROM engagement_comments WHERE engagement_id = $1 ORDER BY target_key, body", ENG)


def audits() -> list[Any]:
    return run("SELECT * FROM audit_logs WHERE event_type = 'examination_note_moved' AND org_id = $1", ORG)


def _wipe() -> None:
    run("ALTER TABLE engagement_comment_versions NO FORCE ROW LEVEL SECURITY")  # no DELETE policy: lift for cleanup
    try:
        for sql in ("DELETE FROM engagement_comment_versions WHERE org_id = $1",
                    "DELETE FROM engagement_comments WHERE org_id = $1",
                    "DELETE FROM workpaper_items WHERE org_id = $1",
                    "DELETE FROM audit_logs WHERE org_id = $1",
                    "DELETE FROM engagements WHERE org_id = $1",
                    "DELETE FROM users WHERE org_id = $1",
                    "DELETE FROM organizations WHERE id = $1"):
            run(sql, ORG)
    finally:
        run("ALTER TABLE engagement_comment_versions FORCE ROW LEVEL SECURITY")


@pytest.fixture
def at_0056() -> Iterator[None]:
    assert alembic("upgrade", "head").returncode == 0
    ok = alembic("downgrade", OLD)
    assert ok.returncode == 0, ok.stderr
    _wipe()
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mig-0057-a')", ORG)
    run("INSERT INTO engagements (id, org_id, name) VALUES ($1, $2, 'A')", ENG, ORG)
    run("INSERT INTO users (id, org_id, email, role, full_name) VALUES ($1, $2, 'ann@a.test', 'org_member', 'Ann A')",
        USER, ORG)
    try:
        yield
    finally:
        _wipe()
        assert alembic("upgrade", "head").returncode == 0


def up(url: str | None = None) -> None:
    result = alembic("upgrade", NEW, url=url)
    assert result.returncode == 0, result.stderr


def move_first_two() -> None:
    """Run 0054 as it did on staging: the notes present now are moved; later ones are not."""

    assert alembic("stamp", "0050_request_reopened_notif").returncode == 0
    assert alembic("upgrade", "0054_exam_notes_to_comments").returncode == 0
    assert alembic("stamp", OLD).returncode == 0


def test_only_the_note_written_after_the_first_move_becomes_a_comment(at_0056: None) -> None:
    item("vr:old-facility", {"note": "old facility note"}, created_by=USER)
    item(f"vr:calc:{LINE}", {"notes": [{"text": "old line note", "by": "Dee", "at": "2026-12-01T09:00:00Z"}]})
    move_first_two()  # 0054 runs as it did on staging
    assert len(comments()) == 2 and len(audits()) == 2
    before_ids = {r["id"] for r in comments()}
    late = item("vr:late-facility", {"note": "  late note  "}, created_by=USER, at=T2)
    up()
    rows = comments()
    assert len(rows) == 3
    [new] = [r for r in rows if r["id"] not in before_ids]
    assert (new["target_type"], new["target_key"]) == ("data_point", "vr:late-facility")
    assert (new["org_id"], new["engagement_id"]) == (ORG, ENG)
    assert (new["author_user_id"], new["author_name"]) == (USER, "Ann A")
    assert new["created_at"] == T2 and new["deleted_at"] is None and new["edited_at"] is None
    assert new["body"] == f"{PREFIX}\n\nlate note"
    [version] = run("SELECT * FROM engagement_comment_versions WHERE comment_id = $1", new["id"])
    assert (version["version"], version["body"]) == (1, new["body"])
    assert len(audits()) == 3
    [audit] = [a for a in audits() if a["target_id"] == str(new["id"])]
    meta = json.loads(audit["metadata"]) if isinstance(audit["metadata"], str) else audit["metadata"]
    assert meta["workpaper_item_id"] == str(late) and meta["target_key"] == "vr:late-facility"


def test_a_late_note_on_a_calculation_line_goes_to_calc_line(at_0056: None) -> None:
    wid = item(f"vr:calc:{LINE}", {"notes": [{"text": "first", "at": "2026-12-01T09:00:00Z"}]})
    move_first_two()
    run("UPDATE workpaper_items SET payload = $2::jsonb WHERE id = $1", wid, json.dumps({"notes": [
        {"text": "first", "at": "2026-12-01T09:00:00Z"},
        {"text": "second", "by": "Dee", "at": "2026-12-04T09:00:00Z"}]}))
    up()
    rows = comments()
    assert sorted(r["body"].rsplit("\n", 1)[1] for r in rows) == ["first", "second"]
    second = next(r for r in rows if r["body"].endswith("second"))
    assert (second["target_type"], second["target_key"]) == ("calc_line", LINE)
    assert second["author_name"] == "Dee" and second["created_at"] == datetime(2026, 12, 4, 9, tzinfo=UTC)


def test_running_it_again_inserts_nothing(at_0056: None) -> None:
    item("vr:a", {"note": "n", "notes": [{"text": "m", "at": "2026-12-02T00:00:00Z"}]}, created_by=USER)
    up()
    first = [(r["id"], r["body"]) for r in comments()]
    assert len(first) == 2 and len(audits()) == 2
    assert alembic("stamp", OLD).returncode == 0  # run 0057 a second time
    up()
    assert [(r["id"], r["body"]) for r in comments()] == first
    assert len(audits()) == 2
    assert run("SELECT count(*) AS n FROM engagement_comment_versions WHERE org_id = $1", ORG)[0]["n"] == 2


def test_the_downgrade_changes_nothing_and_a_single_head(at_0056: None) -> None:
    item("vr:a", {"note": "n"}, created_by=USER)
    up()
    before = [r["id"] for r in comments()]
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    assert [r["id"] for r in comments()] == before
    up()
    assert [r["id"] for r in comments()] == before
    heads = alembic("heads")
    assert heads.returncode == 0 and heads.stdout.count("(head)") == 1


def _owner_url(role: str) -> str:
    parts = urlsplit(ADMIN_URL or "")
    return urlunsplit(parts._replace(netloc=f"{role}:pw@{parts.hostname}:{parts.port}"))


def test_runs_as_a_plain_owner_without_bypassrls_like_rds(at_0056: None) -> None:
    """Upgrade as a role that owns the tables but is neither superuser nor BYPASSRLS."""

    role = "mig57_owner"
    tables = ["engagement_comments", "engagement_comment_versions", "audit_logs", "workpaper_items", "engagements",
              "users", "alembic_version"]
    owners = {r["tablename"]: r["tableowner"] for r in run(
        "SELECT tablename, tableowner FROM pg_tables WHERE tablename = ANY($1)", tables)}
    run(f"DROP ROLE IF EXISTS {role}")
    run(f"CREATE ROLE {role} LOGIN PASSWORD 'pw' NOSUPERUSER NOBYPASSRLS")
    item("vr:rds", {"note": "n", "notes": [{"text": "m"}]}, created_by=USER)
    try:
        for t in tables:
            run(f"ALTER TABLE {t} OWNER TO {role}")
        up(_owner_url(role))
        assert len(comments()) == 2 and len(audits()) == 2
    finally:
        for t, owner in owners.items():
            run(f"ALTER TABLE {t} OWNER TO {owner}")
        run(f"DROP ROLE {role}")
