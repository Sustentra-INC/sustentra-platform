"""inquiry_lines: the documents an auditor asks a client for once, and then tracks (Requests, Inquiry).

Only adds the table. What has arrived is not stored: it is worked out from the documents when read.

- ``source_line_key`` is the calculation line a suggested row came from; UNIQUE per engagement (NULLs, a person's own
  rows, are not), so suggesting twice or at once adds no double and a removed suggestion does not come back.
- A row is never deleted (Remove sets ``removed_at``): the app role has no DELETE or TRUNCATE.
- RLS like the other org tables.

The downgrade drops the table, and every line with it.

Revision ID: 0066_inquiry_lines
Revises: 0064_summary_document_signoff
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0066_inquiry_lines"
# Re-point when another migration lands first (thanishque/email-fallback adds one): the chain must stay single.
down_revision: str | None = "0064_summary_document_signoff"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "inquiry_lines"
TENANT_PREDICATE = (
    "org_id::text = current_setting('app.tenant_id', true) "
    "OR current_setting('app.is_provider', true) = 'true'"
)


def _uuid(name: str, target: str, ondelete: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True),
                     sa.ForeignKey(target, ondelete=ondelete, name=f"fk_{TABLE}_{name}"), nullable=nullable)


def _text(name: str) -> sa.Column:
    return sa.Column(name, sa.Text(), nullable=False, server_default="")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _uuid("org_id", "organizations.id", "RESTRICT", nullable=False),
        _uuid("engagement_id", "engagements.id", "RESTRICT", nullable=False),
        _text("document"),
        _text("category"),
        _text("category_key"),
        _text("facility"),
        _text("period_text"),
        sa.Column("period_start", sa.Date()),
        sa.Column("period_end", sa.Date()),
        sa.Column("measure", sa.Text(), nullable=False, server_default="none"),
        sa.Column("contact_id", sa.Text()),
        sa.Column("due", sa.Date()),
        _text("message"),
        sa.Column("state", sa.Text(), nullable=False, server_default="draft"),
        sa.Column("suggested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("source_line_key", sa.Text()),
        _uuid("added_by", "users.id", "SET NULL"),
        sa.Column("added_by_initials", sa.Text()),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        _uuid("sent_by", "users.id", "SET NULL"),
        sa.Column("sent_by_initials", sa.Text()),
        sa.Column("email_result", sa.Text()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        _uuid("completed_by", "users.id", "SET NULL"),
        sa.Column("completed_by_initials", sa.Text()),
        # one entry each time Mark complete is taken off: who had marked it, who took it off, and when
        sa.Column("completion_history", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("removed_at", sa.DateTime(timezone=True)),
        _uuid("removed_by", "users.id", "SET NULL"),
        sa.Column("request_id", sa.Text()),  # the draft request made for a gap (a later piece)
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("clock_timestamp()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.CheckConstraint("state IN ('draft', 'sent')", name=f"ck_{TABLE}_state"),
        sa.CheckConstraint("(state = 'sent') = (sent_at IS NOT NULL)", name=f"ck_{TABLE}_sent_at"),
        sa.CheckConstraint("measure IN ('period', 'single_date', 'none')", name=f"ck_{TABLE}_measure"),
        sa.CheckConstraint("char_length(document) <= 200", name=f"ck_{TABLE}_document_length"),
        sa.CheckConstraint("char_length(message) <= 4000", name=f"ck_{TABLE}_message_length"),
        sa.UniqueConstraint("engagement_id", "source_line_key", name=f"uq_{TABLE}_source_line"),
    )
    op.execute(f"CREATE INDEX ix_{TABLE}_engagement ON {TABLE} (engagement_id, created_at)")

    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY {TABLE}_select ON {TABLE} FOR SELECT USING ({TENANT_PREDICATE})")
    op.execute(f"CREATE POLICY {TABLE}_insert ON {TABLE} FOR INSERT WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"CREATE POLICY {TABLE}_update ON {TABLE} FOR UPDATE USING ({TENANT_PREDICATE}) "
               f"WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {TABLE} TO app_user")
    op.execute(f"REVOKE DELETE, TRUNCATE ON {TABLE} FROM app_user")


def downgrade() -> None:
    for action in ("select", "insert", "update"):
        op.execute(f"DROP POLICY IF EXISTS {TABLE}_{action} ON {TABLE}")
    op.drop_table(TABLE)
