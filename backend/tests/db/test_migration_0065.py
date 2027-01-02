"""Migration 0065 on the real database: the reply columns are only added,
an insert that names neither (the code before it) still works, and down then up works.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user)."""

from __future__ import annotations

from backend.tests.db.test_migration_0062 import alembic, pytestmark, run  # noqa: F401

NEW, OLD = "0065_email_fallback", "0064_summary_document_signoff"


def columns() -> set[str]:
    return {r["column_name"] for r in run(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'request_replies'")}


def test_down_and_up() -> None:
    assert alembic("upgrade", "head").returncode == 0
    try:
        assert {"via", "recorded_by"} <= columns()
        down = alembic("downgrade", OLD)
        assert down.returncode == 0, down.stderr
        assert not {"via", "recorded_by"} & columns()
        up = alembic("upgrade", NEW)
        assert up.returncode == 0, up.stderr
        assert {"via", "recorded_by"} <= columns()
        nullable = {r["is_nullable"] for r in run(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'request_replies' "
            "AND column_name IN ('via', 'recorded_by')")}
        assert nullable == {"YES"}
    finally:
        assert alembic("upgrade", "head").returncode == 0
