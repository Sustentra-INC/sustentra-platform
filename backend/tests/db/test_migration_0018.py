"""Migration 0018 (s1_document_chunks, the waiting_on_chunks run status) up and down.

Runs alembic against TEST_DATABASE_URL and always leaves the database at head.
"""

from __future__ import annotations

import asyncio
import os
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
ORG = uuid.UUID("aaaaaaaa-0000-0000-0000-000000001817")
NEW = "0018_s1_document_chunks"


def alembic(*args: str) -> None:
    env = {**os.environ, "DATABASE_URL": ADMIN_URL or ""}
    result = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


async def _fetch(sql: str, *args: Any) -> list[Any]:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        return list(await conn.fetch(sql, *args))
    finally:
        await conn.close()


def fetch(sql: str, *args: Any) -> list[Any]:
    return asyncio.run(_fetch(sql, *args))


def _state() -> tuple[bool, int]:
    table = bool(fetch("SELECT 1 FROM pg_class WHERE relname = 's1_document_chunks'"))
    functions = fetch("SELECT count(*) AS n FROM pg_proc WHERE proname IN "
                      "('claim_s1_document_chunk', 'requeue_expired_s1_document_chunks', 's1_wake_parent_run')")
    return table, int(functions[0]["n"])


def _active_index() -> str:
    return fetch("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_s1_processing_runs_active'")[0]["indexdef"]


def test_0018_down_and_up_returns_a_parked_run_to_the_queue() -> None:
    try:
        assert _state() == (True, 3)
        # At or past 0018: later migrations (0019 batches, 0020 audit index, 0021 vehicle group ids, 0022/0023 tasks and notifications) sit on top of it.
        assert fetch("SELECT version_num FROM alembic_version")[0]["version_num"] in (
            NEW,
            "0019_s1_document_batches",
            "0020_audit_logs_target_index",
            "0021_vehicle_group_ids",
            "0022_tasks",
            "0023_notifications",
            "0024_org_auto_read_summaries",
            "0025_review_decisions_add_only",
            "0026_workpaper_copies",
            "0027_s1_parsed_texts",
            "0028_workpaper_calc_line_kind",
            "0029_textract_usage",
            "0030_ai_usage_document_id",
            "0031_engagement_comments",
            "0032_engagement_members",
            "0033_engagement_signoffs",
            "0034_request_replies",
            "0035_request_file_placement",
            "0036_audit_logs_engagement_id",
            "0037_client_portal",
            "0038_login_throttle",
            "0039_client_done_events",
            "0040_request_notifications",
            "0041_ai_read_progress",
            "0043_comment_calc_box",
            "0053_request_opening_files",
            "0052_comment_request",
            "0042_consolidation_map_kind",
            "0049_quality_resolution_kind",
            "0050_request_reopened_notif",
            "0054_exam_notes_to_comments",
            "0055_document_type_confirmations",
            "0056_document_parent_link",
            "0057_exam_notes_rerun",
            "0058_email_attachment_key",
            "0059_document_exact_duplicate",
            "0060_methodology_edit_reaccept", "0061_ai_read_progress_ai_first", "0063_evidence_line_signoff", "0062_company_wide_lines", "0064_summary_document_signoff", "0065_email_fallback", "0066_inquiry_lines", "0067_inquiry_uploads",
        )
        fetch("TRUNCATE s1_processing_runs")
        fetch("TRUNCATE users, organizations CASCADE")
        fetch("INSERT INTO organizations (id, name, slug) VALUES ($1, 'Org', 'mig-0018')", ORG)
        fetch("INSERT INTO s1_processing_runs (run_id, org_id, engagement_id, document_id, requested_by, status) "
              "VALUES ('parked', $1, 'E', 'D', 'r', 'waiting_on_chunks')", ORG)

        alembic("downgrade", "0017")

        assert _state() == (False, 0)
        assert fetch("SELECT status FROM s1_processing_runs WHERE run_id = 'parked'")[0]["status"] == "queued"
        with pytest.raises(asyncpg.exceptions.CheckViolationError):  # the old status list is back
            fetch("UPDATE s1_processing_runs SET status = 'waiting_on_chunks'")
        assert "waiting_on_chunks" not in _active_index()

        alembic("upgrade", "head")

        assert _state() == (True, 3)
        fetch("UPDATE s1_processing_runs SET status = 'waiting_on_chunks'")  # the new status is allowed again
        assert "waiting_on_chunks" in _active_index()
    finally:
        alembic("upgrade", "head")
        fetch("TRUNCATE s1_processing_runs")
