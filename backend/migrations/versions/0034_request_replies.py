"""request_replies and request_reply_files: the thread under each request, with files (BE-6).

- A request is a ``workpaper_items`` row (kind ``ask``); its replies live here, keyed by ``ask_id`` (the item key). The
  item table has no single-column key to point a foreign key at, so the API checks that the ask belongs to the
  engagement (every route has the engagement in its path) and the rows carry ``engagement_id`` and ``org_id``.
- ``author_kind`` is ``team`` or ``client``: a reply can come from a client user once the client role exists (BE-8);
  today only team members post.
- Replies are immutable: no edits (``edited_at`` stays null, reserved), a delete is a tombstone (``deleted_at`` /
  ``deleted_by``; the row, its text and its files stay on record, the API hides them). An audit-grade thread: nobody
  can change what a client or a colleague already saw. The app role may select, insert and update replies (the
  tombstone) but never delete them; files are select and insert only.
- A reply's text is 0-10000 characters; empty only with a file (the API checks that, the files being another table).
- ``idempotency_key`` (the ``Idempotency-Key`` header): one reply per (engagement, author, key), so a double submit
  returns the first reply.
- A file's bytes are stored by the same byte store documents use; ``storage_key`` is its storage URI there. Those rows in
  ``s1_document_files`` carry ``kind = 'request_reply'`` (documents: ``'document'``), so nothing that handles documents'
  files mistakes them, and the app role may DELETE only those rows (the cleanup of bytes whose reply was never written);
  document files stay undeletable for it.

Revision ID: 0034_request_replies
Revises: 0033_engagement_signoffs
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0034_request_replies"
down_revision: str | None = "0033_engagement_signoffs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REPLIES = "request_replies"
FILES = "request_reply_files"
FILE_STORE = "s1_document_files"

TENANT_PREDICATE = (
    "org_id::text = current_setting('app.tenant_id', true) "
    "OR current_setting('app.is_provider', true) = 'true'"
)


def _uuid_pk() -> sa.Column:
    return sa.Column(
        "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
    )


def _fk(table: str, column: str, target: str, *, nullable: bool, ondelete: str) -> sa.Column:
    return sa.Column(
        column,
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey(target, ondelete=ondelete, name=f"fk_{table}_{column}"),
        nullable=nullable,
    )


def upgrade() -> None:
    op.execute("ALTER TABLE s1_document_files ADD COLUMN kind text NOT NULL DEFAULT 'document'")
    op.execute("ALTER TABLE s1_document_files ADD CONSTRAINT ck_s1_document_files_kind "
               "CHECK (kind IN ('document', 'request_reply'))")
    op.execute(f"DROP POLICY s1_document_files_tenant_isolation ON {FILE_STORE}")
    for command, clause in (("SELECT", f"USING ({TENANT_PREDICATE})"), ("INSERT", f"WITH CHECK ({TENANT_PREDICATE})"),
                            ("UPDATE", f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})")):
        op.execute(f"CREATE POLICY {FILE_STORE}_{command.lower()} ON {FILE_STORE} FOR {command} {clause}")
    op.execute(f"CREATE POLICY {FILE_STORE}_delete_reply_files ON {FILE_STORE} FOR DELETE "
               f"USING (kind = 'request_reply' AND ({TENANT_PREDICATE}))")
    op.execute(f"GRANT DELETE ON {FILE_STORE} TO app_user")
    # ``kind`` never changes: the app role has table-level UPDATE, which would otherwise let it relabel a document's
    # file as a reply file and then delete it. Kept whatever the grants are.
    op.execute(
        f"""
        CREATE FUNCTION {FILE_STORE}_kind_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'the kind of a stored file cannot change' USING ERRCODE = 'check_violation';
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER {FILE_STORE}_kind_immutable BEFORE UPDATE ON {FILE_STORE} FOR EACH ROW "
        f"WHEN (OLD.kind IS DISTINCT FROM NEW.kind) EXECUTE FUNCTION {FILE_STORE}_kind_immutable()"
    )

    op.create_table(
        REPLIES,
        _uuid_pk(),
        _fk(REPLIES, "org_id", "organizations.id", nullable=False, ondelete="RESTRICT"),
        _fk(REPLIES, "engagement_id", "engagements.id", nullable=False, ondelete="RESTRICT"),
        sa.Column("ask_id", sa.Text(), nullable=False),
        _fk(REPLIES, "author_user_id", "users.id", nullable=True, ondelete="SET NULL"),
        sa.Column("author_name", sa.Text(), nullable=False),
        sa.Column("author_kind", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        _fk(REPLIES, "deleted_by", "users.id", nullable=True, ondelete="SET NULL"),
        sa.CheckConstraint("author_kind IN ('team', 'client')", name=f"ck_{REPLIES}_author_kind"),
        sa.CheckConstraint("char_length(body) BETWEEN 0 AND 10000", name=f"ck_{REPLIES}_body_length"),
        sa.CheckConstraint("char_length(ask_id) BETWEEN 1 AND 200", name=f"ck_{REPLIES}_ask_id_length"),
        sa.CheckConstraint(
            "idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 1 AND 128",
            name=f"ck_{REPLIES}_idempotency_key_length",
        ),
        sa.CheckConstraint("deleted_at IS NOT NULL OR deleted_by IS NULL", name=f"ck_{REPLIES}_tombstone"),
    )
    op.execute(f"CREATE INDEX ix_{REPLIES}_ask ON {REPLIES} (engagement_id, ask_id, created_at, id)")
    op.execute(
        f"CREATE UNIQUE INDEX uq_{REPLIES}_idempotency ON {REPLIES} (engagement_id, author_user_id, idempotency_key) "
        "WHERE idempotency_key IS NOT NULL"
    )

    op.create_table(
        FILES,
        _uuid_pk(),
        _fk(FILES, "org_id", "organizations.id", nullable=False, ondelete="RESTRICT"),
        _fk(FILES, "engagement_id", "engagements.id", nullable=False, ondelete="RESTRICT"),
        _fk(FILES, "reply_id", f"{REPLIES}.id", nullable=False, ondelete="RESTRICT"),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("size_bytes > 0", name=f"ck_{FILES}_size"),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=f"ck_{FILES}_sha256"),
        sa.CheckConstraint("page_count IS NULL OR page_count >= 1", name=f"ck_{FILES}_page_count"),
        sa.CheckConstraint("char_length(file_name) BETWEEN 1 AND 255", name=f"ck_{FILES}_file_name_length"),
        sa.UniqueConstraint("reply_id", "position", name=f"uq_{FILES}_reply_position"),
    )
    op.execute(f"CREATE INDEX ix_{FILES}_engagement ON {FILES} (engagement_id, reply_id)")

    for table in (REPLIES, FILES):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {REPLIES}_tenant_isolation ON {REPLIES}
          FOR ALL
          USING ({TENANT_PREDICATE})
          WITH CHECK ({TENANT_PREDICATE})
        """
    )
    op.execute(f"CREATE POLICY {FILES}_select ON {FILES} FOR SELECT USING ({TENANT_PREDICATE})")
    op.execute(f"CREATE POLICY {FILES}_insert ON {FILES} FOR INSERT WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {REPLIES} TO app_user")
    op.execute(f"REVOKE DELETE, TRUNCATE ON {REPLIES} FROM app_user")
    op.execute(f"GRANT SELECT, INSERT ON {FILES} TO app_user")
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {FILES} FROM app_user")


def downgrade() -> None:
    op.execute(f"REVOKE DELETE ON {FILE_STORE} FROM app_user")
    op.execute(f"DROP TRIGGER {FILE_STORE}_kind_immutable ON {FILE_STORE}")
    op.execute(f"DROP FUNCTION {FILE_STORE}_kind_immutable()")
    # The reply files' bytes go with their table. The table is FORCE RLS and no tenant is set here, so the owner would
    # see no rows: lift FORCE for the delete (the migration role owns the table), then restore it.
    op.execute(f"ALTER TABLE {FILE_STORE} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {FILE_STORE} WHERE kind = 'request_reply'")
    op.execute(f"ALTER TABLE {FILE_STORE} FORCE ROW LEVEL SECURITY")
    for name in ("select", "insert", "update", "delete_reply_files"):
        op.execute(f"DROP POLICY {FILE_STORE}_{name} ON {FILE_STORE}")
    op.execute(f"CREATE POLICY {FILE_STORE}_tenant_isolation ON {FILE_STORE} FOR ALL "
               f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"ALTER TABLE {FILE_STORE} DROP CONSTRAINT ck_s1_document_files_kind")
    op.execute(f"ALTER TABLE {FILE_STORE} DROP COLUMN kind")
    op.execute(f"DROP POLICY IF EXISTS {FILES}_select ON {FILES}")
    op.execute(f"DROP POLICY IF EXISTS {FILES}_insert ON {FILES}")
    op.drop_table(FILES)
    op.execute(f"DROP POLICY IF EXISTS {REPLIES}_tenant_isolation ON {REPLIES}")
    op.drop_table(REPLIES)
