"""request notifications (BE-10): notifications can point at an engagement and a request, and reach client users.

- ``notifications.engagement_id`` / ``ask_id`` (both nullable): which engagement and which request (``workpaper_items``
  kind ``ask`` key) a notification is about. Task notifications leave them empty. They give the engagement's request
  activity view and the notification's link.
- ``ck_notifications_kind`` accepts ``request_assigned``, ``request_sent``, ``request_reply``, ``request_follow_up``,
  ``client_upload`` and ``client_done`` next to ``task_assigned`` / ``task_completed``.
- ``ck_notifications_email_status`` accepts ``not_sent`` (no email was meant for this row: a burst of replies is one
  email, not ten).
- A notification can belong to a client user (``users.role = 'client'``, migration 0037): the row is in the auditor's
  org, so row-level security applies as for everyone else.

Down: removes the rows of the new kinds (they have no meaning to the old schema), then puts the old constraints back.

Revision ID: 0040_request_notifications
Revises: 0039_client_done_events
Create Date: 2026-11-30

Numbering note: follows 0038 (login throttle) and 0039 (client done events, #410).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0040_request_notifications"
down_revision: str | None = "0039_client_done_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("task_assigned", "task_completed")
NEW_KINDS = OLD_KINDS + (
    "request_assigned", "request_sent", "request_reply", "request_follow_up", "client_upload", "client_done")
OLD_EMAIL = ("pending", "sent", "failed")
NEW_EMAIL = OLD_EMAIL + ("not_sent",)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    op.add_column("notifications", sa.Column(
        "engagement_id", postgresql.UUID(as_uuid=True),
        sa.ForeignKey("engagements.id", ondelete="CASCADE", name="fk_notifications_engagement_id"), nullable=True))
    op.add_column("notifications", sa.Column("ask_id", sa.Text(), nullable=True))
    op.create_check_constraint("ck_notifications_ask_id_length", "notifications",
                               "ask_id IS NULL OR length(ask_id) <= 200")
    op.drop_constraint("ck_notifications_kind", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_kind", "notifications", _in("kind", NEW_KINDS))
    op.drop_constraint("ck_notifications_email_status", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_email_status", "notifications", _in("email_status", NEW_EMAIL))
    op.execute("CREATE INDEX ix_notifications_engagement_created ON notifications (engagement_id, created_at DESC) "
               "WHERE engagement_id IS NOT NULL")


def downgrade() -> None:
    # FORCE ROW LEVEL SECURITY applies to the owner too: look across orgs, transaction-local.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    op.execute("DELETE FROM notifications WHERE " + _in("kind", NEW_KINDS[len(OLD_KINDS):]))
    op.execute("UPDATE notifications SET email_status = 'failed' WHERE email_status = 'not_sent'")
    op.execute("DROP INDEX IF EXISTS ix_notifications_engagement_created")
    op.drop_constraint("ck_notifications_email_status", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_email_status", "notifications", _in("email_status", OLD_EMAIL))
    op.drop_constraint("ck_notifications_kind", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_kind", "notifications", _in("kind", OLD_KINDS))
    op.drop_constraint("ck_notifications_ask_id_length", "notifications", type_="check")
    op.drop_column("notifications", "ask_id")
    op.drop_column("notifications", "engagement_id")
