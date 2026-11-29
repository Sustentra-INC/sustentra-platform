"""engagement_comments: team-internal notes on any box, block or line of an engagement (BE-2).

- One row per comment. ``target_type`` + ``target_key`` say what it is about (the API allow-lists the type
  and checks the key's shape; the frontend owns the keys). ``body`` is 1-5000 characters.
- A delete is a tombstone: ``deleted_at`` / ``deleted_by`` are set, the row and its body stay. The API hides
  the body of a deleted comment.
- Edits are add-only: ``engagement_comment_versions`` holds every body a comment ever had (version 1 is the
  original, written with the comment). A separate table rather than a JSONB array on the row, because the
  table can be INSERT-only for the application role (like ``audit_logs`` and 0025): the history cannot be
  rewritten even by a bug, while the comment row itself must stay updatable (edited_at, body, tombstone).
- RLS like the other org tables. The app may select, insert and update comments but never delete them;
  versions are select and insert only. ``author_user_id`` / ``deleted_by`` keep the person's name on the row
  (``author_name``), so removing a user never erases a comment (ON DELETE SET NULL).

Revision ID: 0031_engagement_comments
Revises: 0030_ai_usage_document_id
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0031_engagement_comments"
down_revision: str | None = "0030_ai_usage_document_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COMMENTS = "engagement_comments"
VERSIONS = "engagement_comment_versions"
TARGET_TYPES = (
    "methodology_field",
    "methodology_section",
    "calc_line",
    "verification_block",
    "document",
    "data_point",
    "page",
)

TENANT_PREDICATE = (
    "org_id::text = current_setting('app.tenant_id', true) "
    "OR current_setting('app.is_provider', true) = 'true'"
)


def _uuid_pk() -> sa.Column:
    return sa.Column(
        "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
    )


def _org_fk(table: str) -> sa.Column:
    return sa.Column(
        "org_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("organizations.id", ondelete="RESTRICT", name=f"fk_{table}_org_id"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        COMMENTS,
        _uuid_pk(),
        _org_fk(COMMENTS),
        sa.Column(
            "engagement_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("engagements.id", ondelete="RESTRICT", name=f"fk_{COMMENTS}_engagement_id"),
            nullable=False,
        ),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_key", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "author_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL", name=f"fk_{COMMENTS}_author_user_id"),
            nullable=True,
        ),
        sa.Column("author_name", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "deleted_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL", name=f"fk_{COMMENTS}_deleted_by"),
            nullable=True,
        ),
        sa.CheckConstraint(
            "target_type IN (" + ", ".join(f"'{t}'" for t in TARGET_TYPES) + ")",
            name=f"ck_{COMMENTS}_target_type",
        ),
        sa.CheckConstraint(
            "char_length(target_key) BETWEEN 1 AND 200", name=f"ck_{COMMENTS}_target_key_length"
        ),
        sa.CheckConstraint("char_length(body) BETWEEN 1 AND 5000", name=f"ck_{COMMENTS}_body_length"),
        sa.CheckConstraint(
            "deleted_at IS NOT NULL OR deleted_by IS NULL",
            name=f"ck_{COMMENTS}_tombstone",
        ),
    )
    op.execute(
        f"CREATE INDEX ix_{COMMENTS}_target ON {COMMENTS} (engagement_id, target_type, target_key)"
    )
    op.execute(f"CREATE INDEX ix_{COMMENTS}_engagement_created_at ON {COMMENTS} (engagement_id, created_at, id)")

    op.create_table(
        VERSIONS,
        _uuid_pk(),
        _org_fk(VERSIONS),
        sa.Column(
            "comment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("engagement_comments.id", ondelete="RESTRICT", name=f"fk_{VERSIONS}_comment_id"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL", name=f"fk_{VERSIONS}_created_by"),
            nullable=True,
        ),
        sa.CheckConstraint("version >= 1", name=f"ck_{VERSIONS}_version"),
        sa.CheckConstraint("char_length(body) BETWEEN 1 AND 5000", name=f"ck_{VERSIONS}_body_length"),
        sa.UniqueConstraint("comment_id", "version", name=f"uq_{VERSIONS}_comment_version"),
    )

    for table in (COMMENTS, VERSIONS):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {COMMENTS}_tenant_isolation ON {COMMENTS}
          FOR ALL
          USING ({TENANT_PREDICATE})
          WITH CHECK ({TENANT_PREDICATE})
        """
    )
    op.execute(f"CREATE POLICY {VERSIONS}_select ON {VERSIONS} FOR SELECT USING ({TENANT_PREDICATE})")
    op.execute(f"CREATE POLICY {VERSIONS}_insert ON {VERSIONS} FOR INSERT WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {COMMENTS} TO app_user")
    op.execute(f"REVOKE DELETE, TRUNCATE ON {COMMENTS} FROM app_user")
    op.execute(f"GRANT SELECT, INSERT ON {VERSIONS} TO app_user")
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {VERSIONS} FROM app_user")


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {VERSIONS}_select ON {VERSIONS}")
    op.execute(f"DROP POLICY IF EXISTS {VERSIONS}_insert ON {VERSIONS}")
    op.drop_table(VERSIONS)
    op.execute(f"DROP POLICY IF EXISTS {COMMENTS}_tenant_isolation ON {COMMENTS}")
    op.drop_table(COMMENTS)
