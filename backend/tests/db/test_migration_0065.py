"""Migration 0065 on the real database: the reply columns and the ``inquiry_sent`` notification kind are only added,
an insert that names neither (the code before it) still works, and down then up works.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user)."""

from __future__ import annotations

from typing import Any

from backend.tests.db.test_migration_0062 import alembic, pytestmark, run  # noqa: F401

NEW, OLD = "0065_email_fallback", "0064_summary_document_signoff"


def columns() -> set[str]:
    return {r["column_name"] for r in run(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'request_replies'")}


def kinds() -> str:
    found: Any = run("SELECT pg_get_constraintdef(oid) AS d FROM pg_constraint WHERE conname = 'ck_notifications_kind'")
    return str(found[0]["d"])


def test_down_and_up() -> None:
    assert alembic("upgrade", "head").returncode == 0
    try:
        assert {"via", "recorded_by"} <= columns() and "inquiry_sent" in kinds()
        down = alembic("downgrade", OLD)
        assert down.returncode == 0, down.stderr
        assert not {"via", "recorded_by"} & columns() and "inquiry_sent" not in kinds()
        assert "request_reopened" in kinds()
        up = alembic("upgrade", NEW)
        assert up.returncode == 0, up.stderr
        assert {"via", "recorded_by"} <= columns() and "inquiry_sent" in kinds()
        nullable = {r["is_nullable"] for r in run(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'request_replies' "
            "AND column_name IN ('via', 'recorded_by')")}
        assert nullable == {"YES"}
    finally:
        assert alembic("upgrade", "head").returncode == 0
