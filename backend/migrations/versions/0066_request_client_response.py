"""Requests (PRO-196): a client response added by the team, and which arrived documents each user has opened.

``request_replies.client_response``: a response the client gave outside the portal, added by the team.

The row is still the team member's (``author_kind`` ``team``: who added it); the flag makes it count as the client's
answer and keeps it from ever reading as a message the client wrote. The system line about saving one of its files
carries the flag too, so the portal can leave it out. Existing rows are ``false``, and code that does not
know the column keeps working (it has a default).

``evidence_arrival_opens``: a user opened a document that came in from a request, so it leaves their banner and loses
their red dot. One row per (engagement, document, user). A new table: nothing that exists reads or changes differently.
Documents that arrived before it have no row, so they count as not opened until someone opens them.

Revision ID: 0066_request_client_response
Revises: 0064_summary_document_signoff
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0066_request_client_response"
# PRE-MERGE: thanishque/client-upload-staging brings 0065_email_fallback and merges first. Once it is on staging, change
# this to "0065_email_fallback"'s revision id (and "Revises" above), or alembic has two heads.
down_revision: str | None = "0064_summary_document_signoff"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_PREDICATE = (
    "org_id::text = current_setting('app.tenant_id', true) "
    "OR current_setting('app.is_provider', true) = 'true'"
)
OPENS = "evidence_arrival_opens"


def upgrade() -> None:
    # Adding the column and the check needs a brief exclusive lock on request_replies: give up rather than queue every
    # reply behind a long transaction.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.add_column("request_replies",
                  sa.Column("client_response", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.create_check_constraint("ck_request_replies_client_response", "request_replies",
                               "NOT client_response OR author_kind IN ('team', 'system')")
    op.create_table(
        OPENS,
        sa.Column("org_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("organizations.id", ondelete="RESTRICT", name=f"fk_{OPENS}_org_id"), nullable=False),
        sa.Column("engagement_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("engagements.id", ondelete="CASCADE", name=f"fk_{OPENS}_engagement_id"),
                  nullable=False),
        sa.Column("document_id", sa.Text(), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE", name=f"fk_{OPENS}_user_id"), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("engagement_id", "user_id", "document_id", name=f"pk_{OPENS}"),
    )
    op.execute(f"ALTER TABLE {OPENS} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {OPENS} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY {OPENS}_tenant_isolation ON {OPENS} FOR ALL "
               f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"GRANT SELECT, INSERT ON {OPENS} TO app_user")
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {OPENS} FROM app_user")


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {OPENS}_tenant_isolation ON {OPENS}")
    op.drop_table(OPENS)
    op.drop_constraint("ck_request_replies_client_response", "request_replies", type_="check")
    op.drop_column("request_replies", "client_response")
