"""engagement_signoffs: the reviewer's sign-off on a page, a verification block or a calculation line (BE-3).

A sign-off is evidence of who reviewed what and when, so it is add-only: signing and cancelling each ADD a row,
the current state of a target is its latest row (highest ``seq_no``). A new table rather than ``workpaper_items``
rows of a new kind: the events have a fixed, queryable shape (no JSON payload, CHECKs on every field), the
table can be INSERT-only for the app role through plain grants (no trigger, no change to the kind CHECK of a
shared table), and it has its own RLS policies.

- ``role`` is ``reviewer`` only for now; the CHECK already allows ``preparer`` so a later ticket needs no
  migration of the data.
- ``seq_no`` numbers the events of one (engagement, target_type, target_key, role) from 1. Its UNIQUE index is the
  last line of defence for the double click: two requests cannot both write the same "next" event, whatever the
  application locks do.
- ``user_id`` keeps no cascade (SET NULL on erasure); ``name`` and ``initials`` stay on the row, so removing a
  user never erases who signed. ``initials`` may be "" (a name with no letter): the UI then shows the name.
- RLS like the other org tables; the app role may SELECT and INSERT, never UPDATE, DELETE or TRUNCATE.

Revision ID: 0033_engagement_signoffs
Revises: 0032_engagement_members
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0033_engagement_signoffs"
down_revision: str | None = "0032_engagement_members"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "engagement_signoffs"
TENANT_PREDICATE = (
    "org_id::text = current_setting('app.tenant_id', true) "
    "OR current_setting('app.is_provider', true) = 'true'"
)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "org_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="RESTRICT", name=f"fk_{TABLE}_org_id"),
            nullable=False,
        ),
        sa.Column(
            "engagement_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("engagements.id", ondelete="RESTRICT", name=f"fk_{TABLE}_engagement_id"),
            nullable=False,
        ),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_key", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False, server_default="reviewer"),
        sa.Column("seq_no", sa.Integer(), nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL", name=f"fk_{TABLE}_user_id"),
            nullable=True,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("initials", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        # The fingerprint of everything the target depended on when it was signed ({part: hash}); a sign-off is
        # stale when the current fingerprint differs. NULL on a cancel.
        sa.Column("basis", postgresql.JSONB(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("clock_timestamp()")),
        sa.CheckConstraint(
            "target_type IN ('page', 'verification_block', 'calc_line')", name=f"ck_{TABLE}_target_type"
        ),
        sa.CheckConstraint("char_length(target_key) BETWEEN 1 AND 200", name=f"ck_{TABLE}_target_key_length"),
        sa.CheckConstraint("action IN ('signed', 'cancelled')", name=f"ck_{TABLE}_action"),
        sa.CheckConstraint("role IN ('reviewer', 'preparer')", name=f"ck_{TABLE}_role"),
        sa.CheckConstraint("seq_no >= 1", name=f"ck_{TABLE}_seq_no"),
        sa.CheckConstraint("basis IS NULL OR jsonb_typeof(basis) = 'object'", name=f"ck_{TABLE}_basis_object"),
        sa.CheckConstraint("note IS NULL OR char_length(note) BETWEEN 1 AND 500", name=f"ck_{TABLE}_note_length"),
        sa.UniqueConstraint(
            "engagement_id", "target_type", "target_key", "role", "seq_no", name=f"uq_{TABLE}_stream_seq"
        ),
    )
    op.execute(f"CREATE INDEX ix_{TABLE}_engagement_at ON {TABLE} (engagement_id, at)")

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
