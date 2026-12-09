"""An exact copy of a file already in the engagement is recognised at upload (B6).

Two filter columns on ``s1_documents``, each equal to the record's own value (a CHECK, like 0013, 0019 and 0056):

* ``content_sha256``: the SHA-256 of the uploaded bytes. Set on a file uploaded after this migration; older documents
  keep NULL (they are never matched, so nothing already counted changes).
* ``exact_duplicate_of``: the ``document_id`` of the document this file is a byte-identical copy of, or NULL for the
  original.

``uq_s1_documents_one_original_per_content`` is the guarantee: within one organization's engagement a given content
hash can belong to at most ONE document that is not marked a copy. Two identical files uploaded at the same moment both
try to be the original; the database lets one in and the other is re-saved as its copy, so the first file stored is
always the original, whatever order the requests are handled in. The index starts with ``org_id``, so another
organization's (or another engagement's) identical file is never a match and the index never crosses a tenant.

The downgrade drops the index, the checks and the columns; the records keep ``content_sha256`` and
``exact_duplicate_of``, and a re-upgrade fills the columns from them. Nothing is deleted.

Revision ID: 0059_document_exact_duplicate
Revises: 0058_email_attachment_key
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0059_document_exact_duplicate"
# Re-point when another PR lands first: the head of staging when this was written.
down_revision: str | None = "0058_email_attachment_key"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOCUMENTS = "s1_documents"
COLUMNS = ("content_sha256", "exact_duplicate_of")
INDEX = "uq_s1_documents_one_original_per_content"


def upgrade() -> None:
    for name in COLUMNS:
        op.add_column(DOCUMENTS, sa.Column(name, sa.Text(), nullable=True))
    # Provider scope, so the forced RLS sees every row: a re-upgrade fills the columns from the records first.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    for name in COLUMNS:
        op.execute(f"UPDATE {DOCUMENTS} SET {name} = record->>'{name}' WHERE record ? '{name}'")
        op.create_check_constraint(f"ck_{DOCUMENTS}_{name}_matches", DOCUMENTS,
                                   f"{name} IS NOT DISTINCT FROM (record->>'{name}')")
    op.execute(f"CREATE UNIQUE INDEX {INDEX} ON {DOCUMENTS} (org_id, engagement_id, content_sha256) "
               "WHERE content_sha256 IS NOT NULL AND exact_duplicate_of IS NULL")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
    for name in COLUMNS:
        op.drop_constraint(f"ck_{DOCUMENTS}_{name}_matches", DOCUMENTS, type_="check")
        op.drop_column(DOCUMENTS, name)
