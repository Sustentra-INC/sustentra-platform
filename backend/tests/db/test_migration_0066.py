"""Migration 0066 on the real database: adds ``inquiry_lines`` with row security and no DELETE for the app role; the
downgrade drops it and the upgrade can run again.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user)."""

from __future__ import annotations

from backend.tests.db.test_migration_0062 import alembic, pytestmark, run  # noqa: F401 - the same skip and helpers

BEFORE = "0064_summary_document_signoff"


def _exists() -> bool:
    return run("SELECT to_regclass('inquiry_lines') AS t")[0]["t"] is not None


def test_up_adds_the_table_and_down_removes_only_it() -> None:
    assert alembic("upgrade", "head").returncode == 0
    try:
        [table] = run("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'inquiry_lines'")
        assert table["relrowsecurity"] and table["relforcerowsecurity"]
        granted = {r["privilege_type"] for r in run(
            "SELECT privilege_type FROM information_schema.role_table_grants "
            "WHERE table_name = 'inquiry_lines' AND grantee = 'app_user'")}
        assert granted == {"SELECT", "INSERT", "UPDATE"}
        down = alembic("downgrade", BEFORE)
        assert down.returncode == 0, down.stderr
        assert not _exists() and run("SELECT to_regclass('engagement_signoffs') AS t")[0]["t"] is not None
    finally:
        assert alembic("upgrade", "head").returncode == 0
    assert _exists()
