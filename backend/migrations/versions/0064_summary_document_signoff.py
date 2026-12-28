"""engagement_signoffs: a summary document's Accept (role ``preparer``) and sign-off (PRO-62).

``target_type`` gains ``summary_document``, keyed by document id. Only the check constraint changes: the ``role``
check already allows ``preparer`` (0033).

The downgrade refuses while summary_document events exist: the log is add-only and nothing deletes from it.

Revision ID: 0064_summary_document_signoff
Revises: 0062_company_wide_lines
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0064_summary_document_signoff"
down_revision: str | None = "0062_company_wide_lines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "engagement_signoffs"
NAME = f"ck_{TABLE}_target_type"


def _check(types: str) -> None:
    op.drop_constraint(NAME, TABLE, type_="check")
    op.create_check_constraint(NAME, TABLE, f"target_type IN ({types})")


def upgrade() -> None:
    _check("'page', 'verification_block', 'calc_line', 'evidence_line', 'summary_document'")


def downgrade() -> None:
    _check("'page', 'verification_block', 'calc_line', 'evidence_line'")
