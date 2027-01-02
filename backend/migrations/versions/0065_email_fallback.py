"""Email as the fallback for a client contact without portal access.

``request_replies`` gains ``via`` (how a client's message arrived: ``portal``, ``email``, or empty for a team or
system line and for older rows) and ``recorded_by`` (the team member who recorded an answer that came by email).
Only additions: the code before this migration runs on the new schema. The downgrade drops the two columns (a recorded
answer keeps its author name, which says who recorded it, and its audit event).

Revision ID: 0065_email_fallback
Revises: 0064_summary_document_signoff
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0065_email_fallback"
down_revision: str | None = "0064_summary_document_signoff"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "request_replies"


def upgrade() -> None:
    # Adding the columns locks request_replies and, for the foreign key, users: fail fast instead of queueing every
    # sign-in and reply behind a wait for either.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.add_column(TABLE, sa.Column("via", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column(
        "recorded_by", postgresql.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL", name=f"fk_{TABLE}_recorded_by"), nullable=True))
    op.create_check_constraint(f"ck_{TABLE}_via", TABLE, "via IS NULL OR via IN ('portal', 'email')")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.drop_constraint(f"ck_{TABLE}_via", TABLE, type_="check")
    op.drop_column(TABLE, "recorded_by")
    op.drop_column(TABLE, "via")
