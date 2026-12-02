"""request_replies.opening: the files a request is created with (DA-2).

A request raised with attachments keeps them as its *opening message*: one ``request_replies`` row per request with
``opening = true`` (team author, empty text), whose files live in ``request_reply_files`` like any reply's, so the
existing reply-file routes (download, preview, page images) serve them. The opening row is not a reply: the activity
counts leave it out. While the request is a draft the client portal's gate hides it (a draft is a 404 there); once the
request is sent it is the first line of the thread.

At most one opening row per request (partial unique index); only a team author can have one.

Downgrade refuses while any opening row exists: it never deletes a person's files.

Revision ID: 0053_request_opening_files
Revises: 0043_comment_calc_box
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0053_request_opening_files"
down_revision: str | None = "0043_comment_calc_box"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE request_replies ADD COLUMN opening boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE request_replies ADD CONSTRAINT ck_request_replies_opening_team "
               "CHECK (NOT opening OR author_kind = 'team')")
    op.execute("CREATE UNIQUE INDEX uq_request_replies_opening ON request_replies (engagement_id, ask_id) "
               "WHERE opening")


def downgrade() -> None:
    # FORCE RLS hides every row from the migration role (no tenant is set): lift it to count, then restore it.
    op.execute("ALTER TABLE request_replies NO FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM request_replies WHERE opening) THEN
            RAISE EXCEPTION 'cannot downgrade: requests were created with files (request_replies.opening); '
                            'nothing is deleted' USING ERRCODE = 'check_violation';
          END IF;
        END $$
        """
    )
    op.execute("ALTER TABLE request_replies FORCE ROW LEVEL SECURITY")
    op.execute("DROP INDEX uq_request_replies_opening")
    op.execute("ALTER TABLE request_replies DROP CONSTRAINT ck_request_replies_opening_team")
    op.execute("ALTER TABLE request_replies DROP COLUMN opening")
