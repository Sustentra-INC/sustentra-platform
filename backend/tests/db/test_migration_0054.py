"""Migration 0054: examination notes (``payload.note`` and ``payload.notes[]``) become ``data_point`` comments.

Runs alembic against TEST_DATABASE_URL (down to 0049, seeds, up again) and always leaves the database at head.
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

import pytest

asyncpg = pytest.importorskip("asyncpg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set")

BACKEND = Path(__file__).resolve().parents[2]
NEW, OLD = "0054_exam_notes_to_comments", "0049_quality_resolution_kind"
ORG_A = uuid.UUID("dddddddd-0000-0000-0000-000000005401")
ORG_B = uuid.UUID("dddddddd-0000-0000-0000-000000005402")
ENG_A = uuid.UUID("dddddddd-0000-0000-0000-000000005411")
ENG_B = uuid.UUID("dddddddd-0000-0000-0000-000000005412")
USER_A = uuid.UUID("dddddddd-0000-0000-0000-000000005421")
USER_B = uuid.UUID("dddddddd-0000-0000-0000-000000005422")
T1 = datetime(2026, 11, 3, 10, 30, tzinfo=UTC)
PREFIX = "[Moved from the examination note]"


def alembic(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": ADMIN_URL or ""}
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


def item(eng: uuid.UUID, org: uuid.UUID, key: str, payload: Any, *, created_by: uuid.UUID | None = None,
         updated_by: uuid.UUID | None = None, kind: str = "examination") -> uuid.UUID:
    return run("INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by, "
               "created_at, updated_at) VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7, $8, $8) RETURNING id",
               org, eng, kind, key, json.dumps(payload), created_by, updated_by, T1)[0]["id"]


def moved() -> list[Any]:
    return run("SELECT * FROM engagement_comments WHERE engagement_id = ANY($1) ORDER BY target_key, created_at, id",
               [ENG_A, ENG_B])


def snapshot() -> list[Any]:
    return [dict(r) for r in run("SELECT id, payload, created_by, updated_by, created_at, updated_at, org_id "
                                 "FROM workpaper_items WHERE engagement_id = ANY($1) ORDER BY id", [ENG_A, ENG_B])]


def wipe() -> None:
    for sql in ("DELETE FROM engagement_comment_versions WHERE org_id = ANY($1)",
                "DELETE FROM engagement_comments WHERE org_id = ANY($1)",
                "DELETE FROM workpaper_items WHERE org_id = ANY($1)",
                "DELETE FROM audit_logs WHERE org_id = ANY($1)",
                "DELETE FROM engagements WHERE org_id = ANY($1)",
                "DELETE FROM users WHERE org_id = ANY($1)",
                "DELETE FROM organizations WHERE id = ANY($1)"):
        run(sql, [ORG_A, ORG_B])


@pytest.fixture
def at_0049() -> Iterator[None]:
    assert alembic("upgrade", "head").returncode == 0
    ok = alembic("downgrade", OLD)
    assert ok.returncode == 0, ok.stderr
    wipe()
    run("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mig-0054-a'), ($2, 'B', 'mig-0054-b')",
        ORG_A, ORG_B)
    run("INSERT INTO engagements (id, org_id, name) VALUES ($1, $2, 'A'), ($3, $4, 'B')", ENG_A, ORG_A, ENG_B, ORG_B)
    run("INSERT INTO users (id, org_id, email, role, full_name) VALUES ($1, $2, 'ann@a.test', 'org_member', 'Ann A'), "
        "($3, $4, 'bob@b.test', 'org_member', NULL)", USER_A, ORG_A, USER_B, ORG_B)
    try:
        yield
    finally:
        wipe()
        assert alembic("upgrade", "head").returncode == 0


def up() -> None:
    result = alembic("upgrade", "head")
    assert result.returncode == 0, result.stderr


def test_a_note_moves_with_its_target_author_time_and_flag(at_0049: None) -> None:
    wid = item(ENG_A, ORG_A, "vr:s1:stationary:natural-gas:fac-kc01:F1",
               {"dataPointId": "vr:s1:stationary:natural-gas:fac-kc01:F1", "examinationState": "examined_no_exceptions",
                "nextActionWith": "none", "note": "  Checked the bill, matches.  ", "examinedBy": "Someone Else"},
               created_by=USER_A)
    before = snapshot()
    up()
    [row] = moved()
    assert (row["target_type"], row["target_key"]) == ("data_point", "vr:s1:stationary:natural-gas:fac-kc01:F1")
    assert (row["org_id"], row["engagement_id"]) == (ORG_A, ENG_A)
    assert (row["author_user_id"], row["author_name"]) == (USER_A, "Ann A")
    assert row["created_at"] == T1 and row["deleted_at"] is None and row["edited_at"] is None
    assert row["body"] == f"{PREFIX}\n\nChecked the bill, matches."
    [version] = run("SELECT * FROM engagement_comment_versions WHERE comment_id = $1", row["id"])
    assert (version["version"], version["body"], version["org_id"]) == (1, row["body"], ORG_A)
    [audit] = run("SELECT * FROM audit_logs WHERE event_type = 'examination_note_moved' AND org_id = $1", ORG_A)
    meta = json.loads(audit["metadata"]) if isinstance(audit["metadata"], str) else audit["metadata"]
    assert audit["target_id"] == str(row["id"]) and meta["workpaper_item_id"] == str(wid)
    assert "Checked the bill" not in json.dumps(meta)
    assert snapshot() == before  # the examination item is untouched


def test_added_notes_keep_their_own_time_and_name_and_other_orgs_stay_apart(at_0049: None) -> None:
    item(ENG_A, ORG_A, "vr:calc:L1", {"examinationState": "not_examined", "notes": [
        {"text": "first", "by": "Dee", "at": "2026-11-01T09:00:00.000Z"},
        {"text": "second", "at": "not a date"}, {"text": "   "}, {"by": "x"}, "junk", {"text": 7}]})
    item(ENG_B, ORG_B, "vr:calc:L1", {"note": "other org"}, created_by=USER_A)  # a user of ANOTHER org: not used
    up()
    rows = moved()
    a = [r for r in rows if r["engagement_id"] == ENG_A]
    assert sorted(r["body"].split("\n\n", 1)[1] for r in a) == ["first", "second"]
    first = next(r for r in a if r["body"].endswith("first"))
    second = next(r for r in a if r["body"].endswith("second"))
    assert (first["author_name"], first["author_user_id"], first["created_at"]) == (
        "Dee", None, datetime(2026, 11, 1, 9, 0, tzinfo=UTC))
    assert (second["author_name"], second["created_at"]) == ("Unknown author", T1)
    [b] = [r for r in rows if r["engagement_id"] == ENG_B]
    assert b["org_id"] == ORG_B and b["author_user_id"] is None and b["author_name"] == "Unknown author"


def test_blank_missing_and_odd_notes_are_skipped(at_0049: None) -> None:
    item(ENG_A, ORG_A, "k1", {"examinationState": "not_examined"})
    item(ENG_A, ORG_A, "k2", {"note": "   \n "})
    item(ENG_A, ORG_A, "k3", {"note": None, "notes": None})
    item(ENG_A, ORG_A, "k4", {"note": 42, "notes": "text"})
    item(ENG_A, ORG_A, "k5", {"note": ["a"], "notes": {"text": "x"}})
    item(ENG_A, ORG_A, "k6", {"note": "a finding's note"}, kind="finding")  # not an examination
    up()
    assert moved() == []


def test_key_mapping_long_odd_and_unicode_text(at_0049: None) -> None:
    odd, long_key = "vr:a b#c..d é", "vr:" + "k" * 197
    item(ENG_A, ORG_A, odd, {"note": "n1"})
    item(ENG_A, ORG_A, long_key, {"note": "é" * 6000 + "🌍"})
    up()
    rows = {r["target_key"]: r for r in moved()}
    assert "vr:a-20b-23c.-2ed-20-c3-a9" in rows  # escaped one-to-one, the second dot too
    key200 = next(k for k in rows if k.startswith("vr:kkk"))
    assert len(key200) == 200
    body = rows[key200]["body"]
    assert len(body) <= 5000 and body.endswith("…(truncated)") and body.startswith(PREFIX)


def test_running_twice_does_not_duplicate_and_the_downgrade_removes_only_these(at_0049: None) -> None:
    item(ENG_A, ORG_A, "vr:x", {"note": "n", "notes": [{"text": "m", "at": "2026-11-02T00:00:00Z"}]}, created_by=USER_A)
    up()
    assert len(moved()) == 2
    assert alembic("stamp", OLD).returncode == 0  # pretend it never ran: the second run must find them
    up()
    assert len(moved()) == 2
    assert len(run("SELECT 1 FROM audit_logs WHERE event_type = 'examination_note_moved' AND org_id = $1", ORG_A)) == 2
    # a person's own comment on the same data point, and one on another target, stay through the downgrade
    run("INSERT INTO engagement_comments (org_id, engagement_id, target_type, target_key, body, author_name) "
        "VALUES ($1, $2, 'data_point', 'vr:x', 'mine', 'Me'), ($1, $2, 'calc_line', 'L', 'other', 'Me')", ORG_A, ENG_A)
    before = snapshot()
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    assert sorted(r["body"] for r in moved()) == ["mine", "other"]
    assert run("SELECT count(*) AS n FROM engagement_comment_versions WHERE org_id = $1", ORG_A)[0]["n"] == 0
    assert snapshot() == before
    up()  # and up again moves them back
    assert len(moved()) == 4
