"""Let the AI-first read keep its progress in ``s1_ai_reads`` (feature ``ai_first``).

An AI-first read that stops part-way (the time budget, the monthly limit, a failed call) used to throw away the parts
it had read. It now saves each part with the run, like the other AI reads, so the values from the parts already read
are used and the next reader pass goes on from the first unread part. Only the allowed ``feature`` values change.

Revision ID: 0061_ai_read_progress_ai_first
Revises: 0060_methodology_edit_reaccept
Create Date: 2026-12-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0061_ai_read_progress_ai_first"
# Re-point when another PR lands first: the head of staging when this was written.
down_revision: str | None = "0060_methodology_edit_reaccept"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "s1_ai_reads"
CONSTRAINT = f"ck_{TABLE}_feature"


def upgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, "feature IN ('routing', 'facility', 'extraction', 'ai_first')")


def downgrade() -> None:
    op.execute(sa.text(f"DELETE FROM {TABLE} WHERE feature = 'ai_first'"))
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, "feature IN ('routing', 'facility', 'extraction')")
