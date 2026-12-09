"""A document made from an email attachment names which attachment it is (B7).

Reading an email makes each readable attachment a document of its own (``parent_document_id``). A re-read, or two reads
at once, must never make the same attachment twice, and a file name cannot say which attachment it is (names are
rewritten on storage, two attachments may share one). This adds the identity the children are told apart by:

* ``s1_documents.parent_attachment_key``: nullable, ``<position in the email>:<sha256 of the bytes>``. Like the other
  filter columns it must equal the record's own ``parent_attachment_key`` (a CHECK).
* a UNIQUE partial index on (``parent_document_id``, ``parent_attachment_key``): the database refuses a second child for
  the same attachment of the same email, whatever runs at the same time.

Every existing document has no key (NULL). The downgrade drops the index, the check and the column; the records keep
their key, and a re-upgrade fills the column from them.

Revision ID: 0058_email_attachment_key
Revises: 0057_exam_notes_rerun
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0058_email_attachment_key"
down_revision: str | None = "0057_exam_notes_rerun"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOCUMENTS = "s1_documents"


def upgrade() -> None:
    op.add_column(DOCUMENTS, sa.Column("parent_attachment_key", sa.Text(), nullable=True))
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    op.execute(f"UPDATE {DOCUMENTS} SET parent_attachment_key = record->>'parent_attachment_key' "
               "WHERE record ? 'parent_attachment_key'")
    op.create_check_constraint(
        f"ck_{DOCUMENTS}_parent_attachment_key_matches", DOCUMENTS,
        "parent_attachment_key IS NOT DISTINCT FROM (record->>'parent_attachment_key')")
    op.execute(f"CREATE UNIQUE INDEX ux_{DOCUMENTS}_parent_attachment ON {DOCUMENTS} "
               "(parent_document_id, parent_attachment_key) WHERE parent_attachment_key IS NOT NULL")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS ux_{DOCUMENTS}_parent_attachment")
    op.drop_constraint(f"ck_{DOCUMENTS}_parent_attachment_key_matches", DOCUMENTS, type_="check")
    op.drop_column(DOCUMENTS, "parent_attachment_key")
