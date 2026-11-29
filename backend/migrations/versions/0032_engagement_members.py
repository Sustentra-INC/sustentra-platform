"""engagement_members: who may see which engagement (BE-9).

- One row per person per engagement. ``access`` is 'member' today; the check allows room for
  'client' (the client role, a later ticket) so it can reuse this table.
- Add-only: removing a person sets ``removed_at`` / ``removed_by``; adding them again inserts a new
  row. A partial unique index allows one live row per (engagement, user). The app role may INSERT,
  SELECT, and UPDATE only the two removal columns; it can never DELETE a row.
- org_admins need no rows: they see every engagement of their org. Org members see only the
  engagements where they have a live row (enforced in the API, 404 otherwise).
- Back-fill: every active, invited or suspended org_member (so a reactivated person has their access back) gets a row on every existing engagement of their
  org, so nobody loses access on deploy.
- RLS enabled and forced with the same predicate as the other org tables.

Revision ID: 0032_engagement_members
Revises: 0031_engagement_comments
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032_engagement_members"
down_revision: str | None = "0031_engagement_comments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "engagement_members"
ACCESS_LEVELS = ("member", "client")

TENANT_PREDICATE = (
    "org_id::text = current_setting('app.tenant_id', true) "
    "OR current_setting('app.is_provider', true) = 'true'"
)


def upgrade() -> None:
    # engagements and users have FORCE ROW LEVEL SECURITY, which applies to the table owner too: the
    # back-fill would see no rows without provider scope. Transaction-local.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    op.create_table(
        TABLE,
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "org_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="RESTRICT", name="fk_engagement_members_org_id"),
            nullable=False,
        ),
        sa.Column(
            "engagement_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("engagements.id", ondelete="RESTRICT", name="fk_engagement_members_engagement_id"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT", name="fk_engagement_members_user_id"),
            nullable=False,
        ),
        sa.Column("access", sa.Text(), nullable=False, server_default=sa.text("'member'")),
        # Plain ids, no FK: who did it survives user erasure (COMP-001), like engagements.created_by.
        sa.Column("added_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "access IN (" + ", ".join(f"'{a}'" for a in ACCESS_LEVELS) + ")", name="ck_engagement_members_access"
        ),
        sa.CheckConstraint(
            "removed_at IS NOT NULL OR removed_by IS NULL",
            name="ck_engagement_members_removal_pair",
        ),
    )
    # One live row per person per engagement; also the membership lookup (one indexed read).
    op.execute(
        f"CREATE UNIQUE INDEX uq_{TABLE}_live ON {TABLE} (engagement_id, user_id) WHERE removed_at IS NULL"
    )
    # The list of engagements a person may see.
    op.execute(f"CREATE INDEX ix_{TABLE}_user_live ON {TABLE} (user_id, engagement_id) WHERE removed_at IS NULL")
    op.execute(f"CREATE INDEX ix_{TABLE}_org_id ON {TABLE} (org_id)")

    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {TABLE}_tenant_isolation ON {TABLE}
          FOR ALL
          USING ({TENANT_PREDICATE})
          WITH CHECK ({TENANT_PREDICATE})
        """
    )
    # Default privileges (migration 0001) give app_user every right on a new table: take them back first.
    op.execute(f"REVOKE ALL ON {TABLE} FROM app_user")
    op.execute(f"GRANT SELECT, INSERT ON {TABLE} TO app_user")
    op.execute(f"GRANT UPDATE (removed_at, removed_by) ON {TABLE} TO app_user")

    # Nobody loses access on deploy.
    op.execute(
        f"""
        INSERT INTO {TABLE} (org_id, engagement_id, user_id, access)
        SELECT e.org_id, e.id, u.id, 'member'
          FROM engagements e
          JOIN users u ON u.org_id = e.org_id
         WHERE u.role = 'org_member' AND u.status IN ('active', 'invited', 'suspended')
        """
    )


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {TABLE}_tenant_isolation ON {TABLE}")
    op.drop_table(TABLE)
