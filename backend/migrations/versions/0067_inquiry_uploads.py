"""Which Inquiry line a client's upload was made for.

Adds one table, ``inquiry_uploads``: line, document, the file's name and the client who sent it. The document itself is
filed as every client upload is; nothing here accepts or counts it. Rows are only added. Row security is the same as the
other tables'. Downgrade drops the table.

Revision ID: 0067_inquiry_uploads
Revises: 0066_inquiry_lines
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0067_inquiry_uploads"
down_revision = "0066_inquiry_lines"
branch_labels = None
depends_on = None

TABLE = "inquiry_uploads"
TENANT_PREDICATE = (
    "org_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid "
    "OR current_setting('app.is_provider', true) = 'true'"
)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("org_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("engagement_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("engagements.id"), nullable=False),
        sa.Column("line_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("inquiry_lines.id"), primary_key=True),
        sa.Column("document_id", sa.Text(), primary_key=True),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("client_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(f"ix_{TABLE}_engagement", TABLE, ["engagement_id"])
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY {TABLE}_select ON {TABLE} FOR SELECT USING ({TENANT_PREDICATE})")
    op.execute(f"CREATE POLICY {TABLE}_insert ON {TABLE} FOR INSERT WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"GRANT SELECT, INSERT ON {TABLE} TO app_user")
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {TABLE} FROM app_user")


def downgrade() -> None:
    for action in ("select", "insert"):
        op.execute(f"DROP POLICY IF EXISTS {TABLE}_{action} ON {TABLE}")
    op.drop_table(TABLE)
