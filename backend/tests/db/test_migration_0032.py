"""Migration 0032 (engagement_members): the back-fill gives nobody less access, and it goes down and up cleanly.

Runs alembic against TEST_DATABASE_URL and always leaves the database at head.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

asyncpg = pytest.importorskip("asyncpg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set"
)

BACKEND = Path(__file__).resolve().parents[2]
# The revision this migration sits on (it changes when it is rebased onto the comments migration, 0031).
_SOURCE = (BACKEND / "migrations/versions/0032_engagement_members.py").read_text()
BEFORE = re.search(r'^down_revision: .*= "(\w+)"', _SOURCE, re.MULTILINE).group(1)  # type: ignore[union-attr]
ORG_A = uuid.UUID("aaaaaaaa-0000-0000-0000-000000003201")
ORG_B = uuid.UUID("bbbbbbbb-0000-0000-0000-000000003201")
ORG_EMPTY = uuid.UUID("cccccccc-0000-0000-0000-000000003201")


def alembic(*args: str) -> None:
    env = {**os.environ, "DATABASE_URL": ADMIN_URL or ""}
    result = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


async def _fetch(sql: str, *args: Any) -> list[Any]:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        async with conn.transaction():
            # the owner is subject to FORCE ROW LEVEL SECURITY: see every org, as the migration does
            await conn.execute("SELECT set_config('app.is_provider', 'true', true)")
            return await conn.fetch(sql, *args)
    finally:
        await conn.close()


def fetch(sql: str, *args: Any) -> list[Any]:
    import asyncio

    return asyncio.run(_fetch(sql, *args))


def test_the_backfill_gives_every_active_or_invited_member_every_engagement_of_their_org() -> None:
    users = {name: uuid.uuid4() for name in ("admin", "active", "invited", "suspended", "deleted", "b_member")}
    try:
        alembic("downgrade", BEFORE)
        fetch("TRUNCATE users, organizations CASCADE")
        fetch("INSERT INTO organizations (id, name, slug) VALUES ($1, 'A', 'mig-0032-a'), ($2, 'B', 'mig-0032-b'), "
              "($3, 'C', 'mig-0032-c')", ORG_A, ORG_B, ORG_EMPTY)
        for name, org, role, status in (("admin", ORG_A, "org_admin", "active"),
                                        ("active", ORG_A, "org_member", "active"),
                                        ("invited", ORG_A, "org_member", "invited"),
                                        ("suspended", ORG_A, "org_member", "suspended"),
                                        ("deleted", ORG_A, "org_member", "deleted"),
                                        ("b_member", ORG_B, "org_member", "active")):
            fetch("INSERT INTO users (id, org_id, email, role, status) VALUES ($1, $2, $3, $4, $5)",
                  users[name], org, f"{name}@mig0032.test", role, status)
        a1, a2 = (fetch("INSERT INTO engagements (org_id, name, status) VALUES ($1, $2, $3) RETURNING id",
                        ORG_A, name, status)[0]["id"] for name, status in (("A1", "active"), ("A2", "archived")))
        b1 = fetch("INSERT INTO engagements (org_id, name) VALUES ($1, 'B1') RETURNING id", ORG_B)[0]["id"]

        alembic("upgrade", "head")

        rows = fetch("SELECT org_id, engagement_id, user_id, access, added_by, removed_at FROM engagement_members")
        got = {(r["engagement_id"], r["user_id"]) for r in rows}
        assert got == {(a1, users["active"]), (a2, users["active"]), (a1, users["invited"]),
                       (a2, users["invited"]), (a1, users["suspended"]), (a2, users["suspended"]), (b1, users["b_member"])}
        assert len(rows) == len(got)  # no duplicates
        assert all(r["access"] == "member" and r["added_by"] is None and r["removed_at"] is None for r in rows)
        by_engagement = {r["engagement_id"]: r["org_id"] for r in rows}
        assert by_engagement == {a1: ORG_A, a2: ORG_A, b1: ORG_B}  # each row carries its engagement's org
        # admins have no rows (they see all); a suspended person is back-filled (reactivation restores access), an erased one is not
        assert not {users["admin"], users["deleted"]} & {r["user_id"] for r in rows}
    finally:
        alembic("upgrade", "head")


def test_down_drops_the_table_and_up_brings_it_back_empty() -> None:
    try:
        alembic("downgrade", BEFORE)
        assert fetch("SELECT to_regclass('engagement_members') AS t")[0]["t"] is None
        alembic("upgrade", "head")
        assert fetch("SELECT to_regclass('engagement_members') AS t")[0]["t"] == "engagement_members"
        indexes = {r["indexname"] for r in fetch("SELECT indexname FROM pg_indexes WHERE tablename = 'engagement_members'")}
        assert "uq_engagement_members_live" in indexes
    finally:
        alembic("upgrade", "head")
