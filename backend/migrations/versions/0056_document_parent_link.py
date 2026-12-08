"""A document split off a mixed PDF names its parent file (DB-10).

With ``S1_SPLIT_MIXED_PDFS`` on, one PDF that holds several document types is split into child documents, each its own
document with its own type. This adds the column the children are found by:

* ``s1_documents.parent_document_id``: nullable, the document the file was split from. Like the other filter columns of
  0013 and 0019 it must equal the record's own ``parent_document_id`` (a CHECK), so a query on the column and the record
  the API returns can never disagree. ``parent_pages`` (``{"from", "to"}``) is kept in the record only.
* a partial index on it, so a re-read of the parent finds its children without scanning the engagement's documents.

Every existing document has no parent (NULL). Nothing is deleted by the app. The downgrade drops the column and its
check and index; the children stay as documents, and their records keep ``parent_document_id`` and ``parent_pages``.

Revision ID: 0056_document_parent_link
Revises: 0055_document_type_confirmations
Create Date: 2026-12-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0056_document_parent_link"
# Re-point when another PR lands first: the head of staging when this was merged.
down_revision: str | None = "0055_document_type_confirmations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOCUMENTS = "s1_documents"


def upgrade() -> None:
    op.add_column(DOCUMENTS, sa.Column("parent_document_id", sa.Text(), nullable=True))
    # A downgrade keeps ``parent_document_id`` in each record, so the column is filled from the record before the CHECK
    # that ties them: a re-upgrade with children on file must not fail. Provider scope, so the forced RLS sees every row.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    op.execute(f"UPDATE {DOCUMENTS} SET parent_document_id = record->>'parent_document_id' "
               "WHERE record ? 'parent_document_id'")
    op.create_check_constraint(
        f"ck_{DOCUMENTS}_parent_document_id_matches", DOCUMENTS,
        "parent_document_id IS NOT DISTINCT FROM (record->>'parent_document_id')")
    op.execute(f"CREATE INDEX ix_{DOCUMENTS}_parent_document_id_seq ON {DOCUMENTS} (parent_document_id, seq) "
               "WHERE parent_document_id IS NOT NULL")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS ix_{DOCUMENTS}_parent_document_id_seq")
    op.drop_constraint(f"ck_{DOCUMENTS}_parent_document_id_matches", DOCUMENTS, type_="check")
    op.drop_column(DOCUMENTS, "parent_document_id")
