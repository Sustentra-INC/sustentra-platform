"""Saving or replacing a request reply's file into Supporting documents (BE-7).

* ``request_reply_files.read_result`` / ``read_at``: the one cheap read of the file made for the placement suggestion
  (type, facility, period; Sustentra's AI only when it is on and under its cap), kept per file so it is read once.
  ``read_started_at`` is the claim a worker takes before it reads (one worker pays, the others answer without the read;
  a claim older than 2 minutes is free), ``read_error`` / ``read_failed_at`` a failed read, not retried for 10 minutes.
  The app role may update only these columns of a file (the file itself stays immutable).
* ``ai_read_cache``: what Sustentra's AI answered while a reply file was read for the suggestion (type, facility, values),
  by a digest of what it was shown, tied to the file (``request_reply_file_id``) and to the upload id of the document the
  save or replace makes of it (``upload_id``). Only that document's first read takes it (``consumed_at``), within an hour.
* ``request_replies.author_kind`` also allows ``system``: the line the thread shows when a file is saved or replaces
  a document ("Saved to <path> by <name>"). A system line has no author user and is never deleted by anyone.
* ``evidence_arrival_dismissals``: when a user dismissed the "documents arrived from requests" banner on an engagement,
  one row per (engagement, user). A per-user setting, not an engagement one; it hides the banner only.

Revision ID: 0036_request_file_placement
Revises: 0034_request_replies
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036_request_file_placement"
down_revision: str | None = "0034_request_replies"  # rebase onto 0035 once the in-flight PRs have merged
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_PREDICATE = (
    "org_id::text = current_setting('app.tenant_id', true) "
    "OR current_setting('app.is_provider', true) = 'true'"
)
DISMISSALS = "evidence_arrival_dismissals"
CACHE = "ai_read_cache"


def upgrade() -> None:
    op.add_column("request_reply_files", sa.Column("read_result", postgresql.JSONB(), nullable=True))
    op.add_column("request_reply_files", sa.Column("read_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("request_reply_files", sa.Column("read_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("request_reply_files", sa.Column("read_failed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("request_reply_files", sa.Column("read_error", sa.Text(), nullable=True))
    op.execute("CREATE POLICY request_reply_files_update ON request_reply_files FOR UPDATE "
               f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})")
    op.execute("GRANT UPDATE (read_result, read_at, read_started_at, read_failed_at, read_error) "
               "ON request_reply_files TO app_user")

    op.execute("ALTER TABLE request_replies DROP CONSTRAINT ck_request_replies_author_kind")
    op.execute("ALTER TABLE request_replies ADD CONSTRAINT ck_request_replies_author_kind "
               "CHECK (author_kind IN ('team', 'client', 'system'))")

    op.create_table(
        DISMISSALS,
        sa.Column("org_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("organizations.id", ondelete="RESTRICT", name=f"fk_{DISMISSALS}_org_id"),
                  nullable=False),
        sa.Column("engagement_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("engagements.id", ondelete="CASCADE", name=f"fk_{DISMISSALS}_engagement_id"),
                  nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE", name=f"fk_{DISMISSALS}_user_id"), nullable=False),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("engagement_id", "user_id", name=f"pk_{DISMISSALS}"),
    )
    op.execute(f"ALTER TABLE {DISMISSALS} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {DISMISSALS} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY {DISMISSALS}_tenant_isolation ON {DISMISSALS} FOR ALL "
               f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {DISMISSALS} TO app_user")
    op.execute(f"REVOKE DELETE, TRUNCATE ON {DISMISSALS} FROM app_user")

    op.create_table(
        CACHE,
        sa.Column("org_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("organizations.id", ondelete="RESTRICT", name=f"fk_{CACHE}_org_id"), nullable=False),
        sa.Column("request_reply_file_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("request_reply_files.id", ondelete="RESTRICT", name=f"fk_{CACHE}_file_id"),
                  nullable=False),
        sa.Column("upload_id", sa.Text(), nullable=False),
        sa.Column("feature", sa.Text(), nullable=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("org_id", "upload_id", "feature", "digest", name=f"pk_{CACHE}"),
        sa.CheckConstraint("feature IN ('routing', 'facility', 'extraction')", name=f"ck_{CACHE}_feature"),
    )
    op.execute(f"ALTER TABLE {CACHE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {CACHE} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY {CACHE}_tenant_isolation ON {CACHE} FOR ALL "
               f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"GRANT SELECT, INSERT ON {CACHE} TO app_user")
    op.execute(f"GRANT UPDATE (consumed_at) ON {CACHE} TO app_user")
    op.execute(f"REVOKE DELETE, TRUNCATE ON {CACHE} FROM app_user")


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {CACHE}_tenant_isolation ON {CACHE}")
    op.drop_table(CACHE)
    op.execute(f"DROP POLICY IF EXISTS {DISMISSALS}_tenant_isolation ON {DISMISSALS}")
    op.drop_table(DISMISSALS)
    op.execute("DELETE FROM request_replies WHERE author_kind = 'system'")
    op.execute("ALTER TABLE request_replies DROP CONSTRAINT ck_request_replies_author_kind")
    op.execute("ALTER TABLE request_replies ADD CONSTRAINT ck_request_replies_author_kind "
               "CHECK (author_kind IN ('team', 'client'))")
    op.execute("DROP POLICY IF EXISTS request_reply_files_update ON request_reply_files")
    op.execute("REVOKE UPDATE (read_result, read_at, read_started_at, read_failed_at, read_error) "
               "ON request_reply_files FROM app_user")
    op.drop_column("request_reply_files", "read_error")
    op.drop_column("request_reply_files", "read_failed_at")
    op.drop_column("request_reply_files", "read_started_at")
    op.drop_column("request_reply_files", "read_at")
    op.drop_column("request_reply_files", "read_result")
