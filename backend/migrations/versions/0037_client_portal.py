"""The `client` user role (BE-8): client contacts sign in to a portal that shows only their own requests.

- ``users.role`` accepts ``client`` next to provider_admin / org_admin / org_member. One column, so one person
  is one role: a client can never be an org_admin or org_member at the same time.
- A client user belongs to the auditor's org (``org_id`` set, so RLS applies as for everyone else) and has
  ``engagement_members`` rows with ``access = 'client'`` (the table already allows it, migration 0032).
- ``engagement_members.contact_id`` (nullable text): the Setup client contact (``settings.clientContacts[].id``) a
  client membership was made for. It is how the contact's portal status is derived (not stored in settings) and
  how access is revoked even after the contact's email was edited or the contact was removed.
- Nothing else changes: the route-level refusal of the role is in the API (``core.auth`` / ``engagement_access``).

Down: refuses to run while any client user exists (their memberships, sessions and audit trail would be left
pointing at a role the old schema forbids); remove or convert them first.
Limit: deleting a client user is a soft delete that keeps ``role = 'client'``, so once any client user has existed
(even a deleted one) the downgrade refuses to run. A rollback then needs a manual step first: change the role of
the deleted client users (for example to ``org_member``), after removing the live ones. Put this in the runbook.

Revision ID: 0037_client_portal
Revises: 0036_audit_logs_engagement_id
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037_client_portal"
# Follows 0036 (activity log, #396).
down_revision: str | None = "0036_audit_logs_engagement_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_ROLES = ("provider_admin", "org_admin", "org_member", "client")
OLD_ROLES = ("provider_admin", "org_admin", "org_member")


def _in(roles: Sequence[str]) -> str:
    return "role IN (" + ", ".join(f"'{r}'" for r in roles) + ")"


def upgrade() -> None:
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.create_check_constraint("ck_users_role", "users", _in(NEW_ROLES))
    op.add_column("engagement_members", sa.Column("contact_id", sa.Text(), nullable=True))
    op.execute("CREATE INDEX ix_engagement_members_contact ON engagement_members (engagement_id, contact_id) "
               "WHERE contact_id IS NOT NULL")


def downgrade() -> None:
    # FORCE ROW LEVEL SECURITY applies to the owner too: look across orgs, transaction-local.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    left = op.get_bind().exec_driver_sql("SELECT count(*) FROM users WHERE role = 'client'").scalar()
    if left:
        raise RuntimeError(f"{left} client user(s) exist: remove them before downgrading 0037_client_portal")
    op.execute("DROP INDEX IF EXISTS ix_engagement_members_contact")
    op.drop_column("engagement_members", "contact_id")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.create_check_constraint("ck_users_role", "users", _in(OLD_ROLES))
