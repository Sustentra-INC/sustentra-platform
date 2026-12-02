"""Migration 0054: examination notes (``payload.note`` and ``payload.notes[]``) become ``data_point`` comments.

Runs alembic against TEST_DATABASE_URL (down to 0049, seeds, up again) and always leaves the database at head.
"""

from __future__ import annotations

import asyncio
import hashlib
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
NEW, OLD = "0054_exam_notes_to_comments", "0050_request_reopened_notif"
ORG_A = uuid.UUID("dddddddd-0000-0000-0000-000000005401")
ORG_B = uuid.UUID("dddddddd-0000-0000-0000-000000005402")
ENG_A = uuid.UUID("dddddddd-0000-0000-0000-000000005411")
ENG_B = uuid.UUID("dddddddd-0000-0000-0000-000000005412")
USER_A = uuid.UUID("dddddddd-0000-0000-0000-000000005421")
USER_B = uuid.UUID("dddddddd-0000-0000-0000-000000005422")
USER_A2 = uuid.UUID("dddddddd-0000-0000-0000-000000005423")
USER_A3 = uuid.UUID("dddddddd-0000-0000-0000-000000005424")
USER_A4 = uuid.UUID("dddddddd-0000-0000-0000-000000005425")
T1 = datetime(2026, 11, 3, 10, 30, tzinfo=UTC)
PREFIX = "[Moved from the examination note]"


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
    run("ALTER TABLE engagement_comment_versions NO FORCE ROW LEVEL SECURITY")  # no DELETE policy: lift for cleanup
    try:
        _wipe()
    finally:
        run("ALTER TABLE engagement_comment_versions FORCE ROW LEVEL SECURITY")


def _wipe() -> None:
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
    result = alembic("upgrade", NEW)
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
    odd, long_key = "vr:a b#c..d é", "vr:" + "é" * 197
    item(ENG_A, ORG_A, odd, {"note": "n1"})
    item(ENG_A, ORG_A, long_key, {"note": "é" * 6000 + "🌍"})
    item(ENG_A, ORG_A, "vr:fine/1.2-x", {"note": "n3"})
    up()
    rows = {r["target_key"]: r for r in moved()}
    sha = lambda k: "dp:" + hashlib.sha1(k.encode()).hexdigest()  # noqa: E731
    assert set(rows) == {sha(odd), sha(long_key), "vr:fine/1.2-x"}  # verbatim only when already valid
    body = rows[sha(long_key)]["body"]
    assert len(body) <= 5000 and body.endswith("…(truncated)") and body.startswith(PREFIX)


def test_out_of_range_and_odd_times_fall_back_to_the_saved_time(at_0049: None) -> None:
    times = ["0001-01-01T00:00:00+05:00", "9999-12-31T23:00:00-05:00", "9999-12-31T23:59:59Z", "0000-01-01", "",
             "2026-13-45T00:00:00Z", "2026-11-02T00:00:00+14:00", 5]
    item(ENG_A, ORG_A, "vr:t", {"notes": [{"text": f"t{i}", "at": t} for i, t in enumerate(times)]})
    up()  # must not fail the deploy
    by = {r["body"].rsplit("\n", 1)[1]: r["created_at"] for r in moved()}
    assert [by[f"t{i}"] for i in (0, 1, 2, 3, 4, 5, 7)] == [T1] * 7
    assert by["t6"] == datetime(2026, 11, 1, 10, 0, tzinfo=UTC)  # a valid offset is converted to UTC


def test_author_fallbacks_and_a_deleted_user(at_0049: None) -> None:
    run("INSERT INTO users (id, org_id, email, role, first_name, last_name) VALUES "
        "($1, $2, 'upd@a.test', 'org_member', 'Una', 'Updater'), ($3, $2, 'login@a.test', 'org_member', NULL, NULL)",
        USER_A2, ORG_A, USER_A3)
    run("INSERT INTO users (id, org_id, email, role, full_name, deleted_at) VALUES ($1, $2, 'gone@a.test', "
        "'org_member', 'Gone', now())", USER_A4, ORG_A)
    item(ENG_A, ORG_A, "u1", {"note": "by updater"}, created_by=None, updated_by=USER_A2)
    item(ENG_A, ORG_A, "u2", {"note": "by login", "examinedByLogin": "LOGIN@a.test", "examinedBy": "Typed"})
    item(ENG_A, ORG_A, "u3", {"note": "deleted creator", "examinedBy": "Typed Name"}, created_by=USER_A4)
    item(ENG_A, ORG_A, "u4", {"note": "erased creator"}, created_by=uuid.uuid4())
    up()
    by = {r["target_key"]: r for r in moved()}
    assert (by["u1"]["author_user_id"], by["u1"]["author_name"]) == (USER_A2, "Una Updater")
    assert (by["u2"]["author_user_id"], by["u2"]["author_name"]) == (USER_A3, "login@a.test")
    assert (by["u3"]["author_user_id"], by["u3"]["author_name"]) == (None, "Typed Name")
    assert (by["u4"]["author_user_id"], by["u4"]["author_name"]) == (None, "Unknown author")


def test_non_object_payloads_are_skipped_without_failing(at_0049: None) -> None:
    # the table's CHECK keeps payloads objects; non-object NOTE values are the cases that can occur
    item(ENG_A, ORG_A, "p1", {"note": "ok", "notes": [None, 3, "s", [], {"text": ["x"]}, {"text": "kept"}]})
    up()
    assert sorted(r["body"].rsplit("\n", 1)[1] for r in moved()) == ["kept", "ok"]


def test_a_note_added_later_is_moved_by_a_re_run_and_content_not_position_decides(at_0049: None) -> None:
    wid = item(ENG_A, ORG_A, "vr:y", {"notes": [{"text": "a", "at": "2026-11-02T00:00:00Z"}]})
    up()
    assert len(moved()) == 1
    # a note typed later, put FIRST in the list: the old one must not be skipped or doubled
    run("UPDATE workpaper_items SET payload = $2::jsonb WHERE id = $1", wid, json.dumps({"notes": [
        {"text": "new", "at": "2026-11-05T00:00:00Z"}, {"text": "a", "at": "2026-11-02T00:00:00Z"},
        {"text": "a", "at": "2026-11-02T00:00:00Z"}]}))
    assert alembic("stamp", OLD).returncode == 0
    up()
    assert sorted(r["body"].rsplit("\n", 1)[1] for r in moved()) == ["a", "a", "new"]
    assert len(run("SELECT 1 FROM audit_logs WHERE event_type = 'examination_note_moved' AND org_id = $1", ORG_A)) == 3


def test_a_comment_edited_or_deleted_after_the_move_survives_the_downgrade(at_0049: None) -> None:
    item(ENG_A, ORG_A, "vr:e", {"notes": [{"text": "keep edited"}, {"text": "keep deleted"}, {"text": "drop"}]})
    up()
    rows = {r["body"].rsplit("\n", 1)[1]: r["id"] for r in moved()}
    run("UPDATE engagement_comments SET body = 'edited', edited_at = now() WHERE id = $1", rows["keep edited"])
    run("INSERT INTO engagement_comment_versions (org_id, comment_id, version, body) VALUES ($1, $2, 2, 'edited')",
        ORG_A, rows["keep edited"])
    run("UPDATE engagement_comments SET deleted_at = now() WHERE id = $1", rows["keep deleted"])
    down = alembic("downgrade", OLD)
    assert down.returncode == 0, down.stderr
    assert sorted(r["id"] for r in moved()) == sorted([rows["keep edited"], rows["keep deleted"]])
    assert len(run("SELECT 1 FROM engagement_comment_versions WHERE comment_id = $1", rows["keep edited"])) == 2


def _owner_url(role: str) -> str:
    parts = urlsplit(ADMIN_URL or "")
    return urlunsplit(parts._replace(netloc=f"{role}:pw@{parts.hostname}:{parts.port}"))


def test_runs_as_a_plain_owner_without_bypassrls_like_rds(at_0049: None) -> None:
    """Upgrade and downgrade as a role that owns the tables but is neither superuser nor BYPASSRLS."""

    role = "mig54_owner"
    tables = ["engagement_comments", "engagement_comment_versions", "audit_logs", "workpaper_items", "engagements",
              "users", "alembic_version"]
    owners = {r["tablename"]: r["tableowner"] for r in run(
        "SELECT tablename, tableowner FROM pg_tables WHERE tablename = ANY($1)", tables)}
    run(f"DROP ROLE IF EXISTS {role}")
    run(f"CREATE ROLE {role} LOGIN PASSWORD 'pw' NOSUPERUSER NOBYPASSRLS")
    item(ENG_A, ORG_A, "vr:rds", {"note": "n", "notes": [{"text": "m"}]}, created_by=USER_A)
    try:
        for t in tables:
            run(f"ALTER TABLE {t} OWNER TO {role}")
        url = _owner_url(role)
        up_ = alembic("upgrade", NEW, url=url)
        assert up_.returncode == 0, up_.stderr
        assert len(moved()) == 2
        down = alembic("downgrade", OLD, url=url)
        assert down.returncode == 0, down.stderr
        assert moved() == []
        assert run("SELECT count(*) AS n FROM engagement_comment_versions WHERE org_id = $1", ORG_A)[0]["n"] == 0
    finally:
        for t, owner in owners.items():
            run(f"ALTER TABLE {t} OWNER TO {owner}")
        run(f"DROP ROLE {role}")


def test_a_moved_note_is_listed_by_the_comments_service_as_the_app_role(at_0049: None) -> None:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from backend.app.services import comment_service

    item(ENG_A, ORG_A, "vr:s1:x:F1", {"note": "see bill"}, created_by=USER_A)
    item(ENG_B, ORG_B, "vr:s1:x:F1", {"note": "other org"})
    up()

    async def read(org: uuid.UUID, eng: uuid.UUID) -> dict[str, Any]:
        engine = create_async_engine((APP_URL or "").replace("postgresql://", "postgresql+asyncpg://", 1))
        try:
            async with engine.begin() as db:
                await db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(org)})
                return await comment_service.list_comments(
                    db, {"id": eng}, target_type="data_point", target_key="vr:s1:x:F1", limit=50)  # type: ignore[arg-type]
        finally:
            await engine.dispose()

    mine = asyncio.run(read(ORG_A, ENG_A))
    assert mine["total"] == 1 and mine["items"][0]["body"] == f"{PREFIX}\n\nsee bill"
    assert mine["items"][0]["author_name"] == "Ann A"
    assert asyncio.run(read(ORG_A, ENG_B))["items"] == []  # another org's engagement shows nothing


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


def test_a_whole_calculation_line_goes_to_calc_line_with_its_line_key_and_facilities_stay_data_points(
    at_0049: None,
) -> None:
    line = "s1:stationary:natural-gas:fac-kc01"
    item(ENG_A, ORG_A, f"vr:calc:{line}", {"note": "whole line", "notes": [{"text": "added", "by": "Dee",
                                                                         "at": "2026-11-01T09:00:00Z"}]})
    item(ENG_A, ORG_A, f"vr:{line}:F1", {"note": "facility"})
    item(ENG_A, ORG_A, "vr:s2l-electricity", {"note": "results row"})  # a results-table line id: no calc_line key
    item(ENG_A, ORG_A, "vr:calc:bad key", {"note": "unusable line key"})
    up()
    by = {r["body"].rsplit("\n", 1)[1]: r for r in moved()}
    for text in ("whole line", "added"):
        assert (by[text]["target_type"], by[text]["target_key"]) == ("calc_line", line)
    assert by["added"]["author_name"] == "Dee" and by["added"]["created_at"] == datetime(2026, 11, 1, 9, tzinfo=UTC)
    assert (by["facility"]["target_type"], by["facility"]["target_key"]) == ("data_point", f"vr:{line}:F1")
    assert (by["results row"]["target_type"], by["results row"]["target_key"]) == ("data_point", "vr:s2l-electricity")
    assert by["unusable line key"]["target_type"] == "data_point"
    meta = run("SELECT metadata FROM audit_logs WHERE target_id = $1", str(by["whole line"]["id"]))[0]["metadata"]
    assert json.loads(meta)["target_type"] == "calc_line"
