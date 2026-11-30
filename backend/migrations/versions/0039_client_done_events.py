"""client_done_events: the client's "Done" button (BE-8b).

One row each time a client presses Done on an engagement and it is recorded (a repeat within 10 minutes with nothing
new is not a new row: see ``client_portal_service.mark_done``). The row keeps the counts of the files and replies the
client sent since their previous Done, and the optional note (kept here only: never in the audit log).

- RLS like the other org tables: ENABLE + FORCE, org-scoped (``app.tenant_id``) or provider scope.
- Add-only for the app role (SELECT, INSERT): a Done is a fact about what the client said and when.
- ``user_id`` keeps no cascade (SET NULL on erasure), so removing a user never erases that the engagement was marked done.

Revision ID: 0039_client_done_events
Revises: 0037_client_portal
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0039_client_done_events"
# Re-point when it merges after the login-throttle migration (PR #408, numbered 0038): down_revision becomes that one.
down_revision: str | None = "0037_client_portal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "client_done_events"
TENANT_PREDICATE = (
    "org_id::text = current_setting('app.tenant_id', true) "
    "OR current_setting('app.is_provider', true) = 'true'"
)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("org_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("organizations.id", ondelete="RESTRICT", name=f"fk_{TABLE}_org_id"), nullable=False),
        sa.Column("engagement_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("engagements.id", ondelete="RESTRICT", name=f"fk_{TABLE}_engagement_id"),
                  nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL", name=f"fk_{TABLE}_user_id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("upload_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reply_count", sa.Integer(), nullable=False, server_default="0"),
        # The client's running totals (files, replies) at this Done. The next Done reports the difference, so what
        # it counts does not depend on timestamps (an upload that began before a Done and committed after it is
        # still counted by the next one).
        sa.Column("upload_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reply_total", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("note IS NULL OR char_length(note) BETWEEN 1 AND 2000", name=f"ck_{TABLE}_note_length"),
        sa.CheckConstraint("upload_count >= 0 AND reply_count >= 0 AND upload_total >= 0 AND reply_total >= 0",
                           name=f"ck_{TABLE}_counts"),
    )
    op.execute(f"CREATE INDEX ix_{TABLE}_engagement_user ON {TABLE} (engagement_id, user_id, created_at DESC)")
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY {TABLE}_select ON {TABLE} FOR SELECT USING ({TENANT_PREDICATE})")
    op.execute(f"CREATE POLICY {TABLE}_insert ON {TABLE} FOR INSERT WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"GRANT SELECT, INSERT ON {TABLE} TO app_user")
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {TABLE} FROM app_user")


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {TABLE}_select ON {TABLE}")
    op.execute(f"DROP POLICY IF EXISTS {TABLE}_insert ON {TABLE}")
    op.drop_table(TABLE)
