"""engagement_signoffs: a calculation line's supporting documents can be signed off (PRO-77).

``target_type`` gains ``evidence_line``. It is its own type: the calculation panel's Accept signs ``calc_line``, and
evidence must not read as reviewed because someone accepted the calculation. Only the check constraint changes.

The downgrade refuses while evidence_line events exist: the log is add-only and nothing deletes from it.

Revision ID: 0063_evidence_line_signoff
Revises: 0061_ai_read_progress_ai_first
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0063_evidence_line_signoff"
down_revision: str | None = "0061_ai_read_progress_ai_first"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "engagement_signoffs"
NAME = f"ck_{TABLE}_target_type"


def _check(types: str) -> None:
    op.drop_constraint(NAME, TABLE, type_="check")
    op.create_check_constraint(NAME, TABLE, f"target_type IN ({types})")


def upgrade() -> None:
    _check("'page', 'verification_block', 'calc_line', 'evidence_line'")


def downgrade() -> None:
    _check("'page', 'verification_block', 'calc_line'")
