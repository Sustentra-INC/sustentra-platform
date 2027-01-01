"""Email as the fallback for a client contact without portal access.

``request_replies`` gains ``via`` (how a client's message arrived: ``portal``, ``email``, or empty for a team or
system line and for older rows) and ``recorded_by`` (the team member who recorded an answer that came by email).
``ck_notifications_kind`` also accepts ``inquiry_sent``, for the Inquiry list's sends.

Only additions: the code before this migration runs on the new schema. The downgrade drops the two columns (a recorded
answer keeps its author name, which says who recorded it, and its audit event) and deletes any ``inquiry_sent``
notifications, which the old constraint does not allow.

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
OLD_KINDS = ("task_assigned", "task_completed", "request_assigned", "request_sent", "request_reply",
             "request_follow_up", "client_upload", "client_done", "request_reopened")
NEW_KINDS = (*OLD_KINDS, "inquiry_sent")


def _kinds(kinds: Sequence[str]) -> None:
    op.drop_constraint("ck_notifications_kind", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_kind", "notifications",
                               "kind IN (" + ", ".join(f"'{k}'" for k in kinds) + ")")


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("via", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column(
        "recorded_by", postgresql.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL", name=f"fk_{TABLE}_recorded_by"), nullable=True))
    op.create_check_constraint(f"ck_{TABLE}_via", TABLE, "via IS NULL OR via IN ('portal', 'email')")
    _kinds(NEW_KINDS)


def downgrade() -> None:
    # FORCE ROW LEVEL SECURITY applies to the owner too: look across orgs, transaction-local.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    op.execute("DELETE FROM notifications WHERE kind = 'inquiry_sent'")
    _kinds(OLD_KINDS)
    op.drop_constraint(f"ck_{TABLE}_via", TABLE, type_="check")
    op.drop_column(TABLE, "recorded_by")
    op.drop_column(TABLE, "via")
