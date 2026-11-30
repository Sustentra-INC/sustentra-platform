"""Saved progress of Sustentra's AI reading a long document, across reader passes (RD-1).

A queued read stops starting AI calls after its time budget. Before this table a document that did not fit one
pass (over about 360 pages) was marked "Read in part" and its remaining parts were never read. Now each AI read of a
document (the type, the values, the facility) keeps its progress here, one row per (processing run, feature):

* ``parts_total`` / ``parts_done``: the parts the document was cut into and how many are read and committed;
* ``parts``: one small JSON entry per committed part, in order (what that part's answer verified to), so a later
  pass replays them without asking the AI again and merges them exactly as one pass would;
* ``header``: the document header the first pass showed with every part, carried so every part sees the same;
* ``cost_microusd``: what the committed parts cost (the ledger, ``ai_usage``, has the per-call rows);
* ``status``: ``reading`` while passes continue, ``complete`` when every part is read, ``stopped`` when the monthly
  limit, a failed call or the pass limit ended it, with ``stop_reason`` (``limit``, ``failed``, ``passes``);
* ``claim_index`` / ``claim_by`` / ``claim_expires_at``: the claim on the next part, taken before its AI call and
  cleared by its commit (a lease: a crashed reader's claim runs out), so two workers never read the same part;
* ``input_digest``: a digest of what the AI is shown. A pass whose digest differs (the text, the prompts, the model or
  the part size changed) starts the row again rather than mixing parts of two different reads.

Keyed by the processing run, so a new read of the document (a re-read, another type) starts clean. ``run_id`` has no
foreign key, as the other s1 tables. RLS and grants as ``s1_processing_runs``; nothing is ever deleted by the app.

Revision ID: 0041_ai_read_progress
Revises: 0040_request_notifications
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0041_ai_read_progress"
# Re-point when another PR lands first: the head of staging when this was merged.
down_revision: str | None = "0040_request_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "s1_ai_reads"
TENANT_PREDICATE = (
    "org_id::text = current_setting('app.tenant_id', true) "
    "OR current_setting('app.is_provider', true) = 'true'"
)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("feature", sa.Text(), nullable=False),
        sa.Column("org_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("organizations.id", ondelete="RESTRICT", name=f"fk_{TABLE}_org_id"), nullable=False),
        sa.Column("engagement_id", sa.Text(), nullable=False),
        sa.Column("document_id", sa.Text(), nullable=False),
        sa.Column("input_digest", sa.Text(), nullable=False),
        sa.Column("parts_total", sa.Integer(), nullable=False),
        sa.Column("parts_done", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'reading'")),
        sa.Column("stop_reason", sa.Text(), nullable=True),
        sa.Column("cost_microusd", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("passes", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("header", sa.Text(), nullable=True),
        sa.Column("parts", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("claim_index", sa.Integer(), nullable=True),
        sa.Column("claim_by", sa.Text(), nullable=True),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("run_id", "feature", name=f"pk_{TABLE}"),
        sa.CheckConstraint("run_id <> ''", name=f"ck_{TABLE}_run_id"),
        sa.CheckConstraint("feature IN ('routing', 'facility', 'extraction')", name=f"ck_{TABLE}_feature"),
        sa.CheckConstraint("status IN ('reading', 'complete', 'stopped')", name=f"ck_{TABLE}_status"),
        sa.CheckConstraint("parts_total >= 0 AND parts_done >= 0 AND parts_done <= parts_total",
                           name=f"ck_{TABLE}_parts"),
        sa.CheckConstraint("jsonb_typeof(parts) = 'array' AND jsonb_array_length(parts) = parts_done",
                           name=f"ck_{TABLE}_parts_match_done"),
        sa.CheckConstraint("status <> 'stopped' OR stop_reason IS NOT NULL", name=f"ck_{TABLE}_stopped_has_reason"),
        sa.CheckConstraint("cost_microusd >= 0 AND passes >= 0", name=f"ck_{TABLE}_counts"),
    )
    op.execute(f"CREATE INDEX ix_{TABLE}_document ON {TABLE} (document_id, created_at DESC)")
    # The document list asks for each document's newest run (ai_read_repository._BY_DOCUMENTS): no index of
    # s1_processing_runs starts with the document.
    op.execute("CREATE INDEX IF NOT EXISTS ix_s1_processing_runs_org_document "
               "ON s1_processing_runs (org_id, document_id, created_at DESC, run_id DESC)")
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY {TABLE}_tenant_isolation ON {TABLE} FOR ALL "
               f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {TABLE} TO app_user")
    op.execute(f"REVOKE DELETE, TRUNCATE ON {TABLE} FROM app_user")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_s1_processing_runs_org_document")
    op.execute(f"DROP POLICY IF EXISTS {TABLE}_tenant_isolation ON {TABLE}")
    op.drop_table(TABLE)
