"""notifications: a new kind, ``request_reopened`` (the team reopened a resolved request).

Only the ``ck_notifications_kind`` CHECK changes. The downgrade deletes the ``request_reopened`` notifications (they are
transient inbox rows, not records) so the older, narrower CHECK can be put back. Deploy order is migrate, then swap
containers: the previous app version never writes this kind.

Revision ID: 0050_request_reopened_notif
Revises: 0049_quality_resolution_kind
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0050_request_reopened_notif"
down_revision: str | None = "0049_quality_resolution_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("task_assigned", "task_completed", "request_assigned", "request_sent", "request_reply",
             "request_follow_up", "client_upload", "client_done")
NEW_KINDS = (*OLD_KINDS, "request_reopened")


def _in(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{k}'" for k in kinds) + ")"


def upgrade() -> None:
    op.drop_constraint("ck_notifications_kind", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_kind", "notifications", _in(NEW_KINDS))


def downgrade() -> None:
    # FORCE ROW LEVEL SECURITY applies to the owner too: look across orgs, transaction-local.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    op.execute("DELETE FROM notifications WHERE kind = 'request_reopened'")
    op.drop_constraint("ck_notifications_kind", "notifications", type_="check")
    op.create_check_constraint("ck_notifications_kind", "notifications", _in(OLD_KINDS))
