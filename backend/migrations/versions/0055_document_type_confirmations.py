"""A person's confirmation of a document's type, when Sustentra's AI double-check disagreed with the rules (DB-5).

With the double-check on (``S1_AI_ROUTING_SHADOW``), a document the rules placed confidently is also read by
Sustentra's AI. When the AI reads another type, the document's values carry the flag ``type_unconfirmed`` (bulk accept
leaves them) until a person confirms the type. This table keeps that confirmation: one row per
(organization, document, canonical type), with who confirmed and when. A re-read of the document as the same type
stays confirmed; a re-read as another type does not (the key holds the type).

The type itself is never changed here, and nothing is deleted by the app. RLS and grants as ``s1_ai_reads``
(migration 0041). ``document_id`` and ``engagement_id`` have no foreign keys, as the other s1 tables.

Revision ID: 0055_document_type_confirmations
Revises: 0054_exam_notes_to_comments
Create Date: 2026-12-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0055_document_type_confirmations"
# Re-point when another PR lands first: the head of staging when this was merged.
down_revision: str | None = "0054_exam_notes_to_comments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "s1_document_type_confirmations"
TENANT_PREDICATE = (
    "org_id::text = current_setting('app.tenant_id', true) "
    "OR current_setting('app.is_provider', true) = 'true'"
)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("org_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("organizations.id", ondelete="RESTRICT", name=f"fk_{TABLE}_org_id"), nullable=False),
        sa.Column("engagement_id", sa.Text(), nullable=False),
        sa.Column("document_id", sa.Text(), nullable=False),
        sa.Column("canonical_type_id", sa.Text(), nullable=False),
        sa.Column("confirmed_by", sa.Text(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("org_id", "document_id", "canonical_type_id", name=f"pk_{TABLE}"),
        sa.CheckConstraint("document_id <> '' AND canonical_type_id <> '' AND engagement_id <> ''",
                           name=f"ck_{TABLE}_ids"),
    )
    op.execute(f"CREATE INDEX ix_{TABLE}_engagement ON {TABLE} (org_id, engagement_id)")
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY {TABLE}_tenant_isolation ON {TABLE} FOR ALL "
               f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"GRANT SELECT, INSERT ON {TABLE} TO app_user")
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {TABLE} FROM app_user")


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {TABLE}_tenant_isolation ON {TABLE}")
    op.drop_table(TABLE)
