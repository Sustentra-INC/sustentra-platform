"""audit_logs.engagement_id: which engagement an event belongs to, queryable (BE-12, the engagement activity log).

Most events name their engagement as the target (``target_type = 'engagement'``, ``target_id`` = its id); comment,
sign-off and task events carry ``metadata.engagement_id`` instead. ``engagement_id`` is a STORED generated column
that reads whichever one is there, so:

* existing rows are attributed too, with no UPDATE (``audit_logs`` is add-only, 0004);
* a future event that names its engagement in either place is found without anyone remembering to fill a column;
* the value is exact: a malformed or missing id gives NULL, never an error, so no insert can fail because of it.

The partial index serves one page of one engagement's feed: ``WHERE engagement_id = :e ORDER BY created_at DESC,
id DESC`` (an event_type or actor filter is a cheap residual filter on one engagement's rows). Adding a stored
generated column rewrites the table and rebuilds its indexes under ACCESS EXCLUSIVE for the duration (lock_timeout 10s); the index is built CONCURRENTLY
afterwards. Events that no engagement owns (logins, org and user changes) keep NULL.

Revision ID: 0036_audit_logs_engagement_id
Revises: 0035_request_file_placement
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0036_audit_logs_engagement_id"
down_revision: str | None = "0035_request_file_placement"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX = "ix_audit_logs_engagement"
UUID_RE = "'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'"


def upgrade() -> None:
    # Fail fast instead of queueing every audited request behind the table lock.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.execute(
        f"""
        ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS engagement_id uuid
          GENERATED ALWAYS AS (
            CASE
              WHEN target_type = 'engagement' AND target_id ~ {UUID_RE} THEN target_id::uuid
              WHEN jsonb_typeof(metadata -> 'engagement_id') = 'string'
                   AND (metadata ->> 'engagement_id') ~ {UUID_RE} THEN (metadata ->> 'engagement_id')::uuid
            END
          ) STORED
        """
    )
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX} "
            "ON audit_logs (engagement_id, created_at DESC, id DESC) WHERE engagement_id IS NOT NULL"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
    op.execute("ALTER TABLE audit_logs DROP COLUMN IF EXISTS engagement_id")
