"""PRO-97: the default calculation line of a fuel or energy type becomes one Company-wide line.

1. An existing engagement keeps the lines of every Level 2 that holds reviewer work: its Level 2s are written to the new
   column ``engagements.lines_before_0062`` (``services/lines_before_0062`` says what counts as work). Nothing a
   reviewer saved is rewritten, so no key, figure or sign-off moves. Level 2s with no work have the Company-wide line.
   A column, not a setting: code from before this migration (during the deploy, or after a rollback) neither refuses
   nor drops it. An engagement that cannot be read keeps all its lines and is named in the log.
2. ``workpaper_items`` takes a new kind, ``line_plan`` (what Sustentra's AI read about the company's split: locations,
   stated totals and the check; settings are returned by GET engagement, so they cannot hold it). Last, so its table is
   locked for the shortest time.

The downgrade drops the column and the kind, and is refused while any ``line_plan`` row exists. Running the upgrade
again writes nothing where the list is already there. Deploy order is migrate, then swap containers.

Revision ID: 0062_company_wide_lines
Revises: 0061_ai_read_progress_ai_first
Create Date: 2026-12-27
"""

from __future__ import annotations

import json
import logging
import sys
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0062_company_wide_lines"
# Re-point when another PR lands first: the head of staging when this was written.
down_revision: str | None = "0061_ai_read_progress_ai_first"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("ask", "finding", "examination", "document", "methodology", "calc_line", "consolidation_map",
             "quality_resolution")
NEW_KINDS = (*OLD_KINDS, "line_plan")
COLUMN = "lines_before_0062"
logger = logging.getLogger("alembic.runtime.migration")


def _check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{k}'" for k in kinds) + ")"


def _query(sql: str, **params: Any) -> list[Any]:
    return list(op.get_bind().execute(sa.text(sql), params).all())


def _by_document(table: str, ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for document_id, record in _query(
            f"SELECT document_id, record FROM {table} WHERE document_id = ANY(:ids) ORDER BY seq", ids=ids):
        found[document_id].append(record)
    return found


def _kept(engagement_id: Any, settings: dict[str, Any], company: str | None, ref: Any) -> list[str]:
    # imported here so that a database with no engagement never loads the app
    from backend.app.services import lines_before_0062

    eid = str(engagement_id)
    items = _query("SELECT kind, item_key, payload FROM workpaper_items WHERE engagement_id = CAST(:e AS uuid)", e=eid)
    work: list[Any] = [[key, payload] for kind, key, payload in items
                       if lines_before_0062.counts_as_work(kind, payload)]
    for table in ("engagement_comments", "engagement_signoffs"):
        work += [row[0] for row in _query(f"SELECT target_key FROM {table} WHERE engagement_id = CAST(:e AS uuid)", e=eid)]
    work += lines_before_0062.task_links(
        row[0] for row in _query("SELECT link FROM tasks WHERE engagement_id = CAST(:e AS uuid)", e=eid))
    decisions = {key: payload for kind, key, payload in items if kind == "document"}
    documents = [(row[0], row[1]) for row in _query(
        "SELECT document_id, record FROM s1_documents WHERE engagement_id = :e ORDER BY seq", e=eid)]
    ids = [document_id for document_id, _ in documents]
    results, reviews = _by_document("s1_extraction_results", ids), _by_document("s1_review_decisions", ids)
    return lines_before_0062.levels_of_work(
        settings, work, [(record, results[i], reviews[i], decisions.get(i)) for i, record in documents], ref, company)


def _has_column() -> bool:
    return bool(_query("SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
                       "AND table_name = 'engagements' AND column_name = :c", c=COLUMN))


def upgrade() -> None:
    # FORCE ROW LEVEL SECURITY applies to the owner too: without the provider flag no row would be seen.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    there = _has_column()
    engagements = _query("SELECT id, settings, client_name FROM engagements"
                         + (f" WHERE {COLUMN} IS NULL" if there else ""))
    found: list[dict[str, Any]] = []
    if engagements:
        # the deploy runs alembic from backend/, so the directory holding the ``backend`` package is not on the path
        root = str(Path(__file__).resolve().parents[3])
        if root not in sys.path:
            sys.path.append(root)
        from backend.app.reference.emission_factor_loader import default_emission_factor_reference
        from backend.app.services.lines_before_0062 import ALL

        ref = default_emission_factor_reference()
        for engagement_id, settings, company in engagements:
            try:
                with op.get_bind().begin_nested():  # a failed statement must not end the whole migration
                    kept = _kept(engagement_id, settings or {}, company, ref)
            except Exception:  # one engagement must not stop the deploy; its id only, never what it holds
                logger.error("0062: engagement %s could not be read, so it keeps all its lines", engagement_id)
                kept = [ALL]
            if kept:
                found.append({"kept": json.dumps(kept), "id": engagement_id})
    if not there:
        op.add_column("engagements", sa.Column(COLUMN, JSONB(), nullable=True))
    for row in found:
        op.get_bind().execute(sa.text(
            f"UPDATE engagements SET {COLUMN} = CAST(:kept AS jsonb) WHERE id = :id"), row)
    op.execute("SELECT set_config('app.is_provider', '', true)")
    op.drop_constraint("ck_workpaper_items_kind", "workpaper_items", type_="check")
    op.create_check_constraint("ck_workpaper_items_kind", "workpaper_items", _check(NEW_KINDS))


def downgrade() -> None:
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    found = op.get_bind().exec_driver_sql("SELECT count(*) FROM workpaper_items WHERE kind = 'line_plan'").scalar_one()
    if found:
        raise RuntimeError(
            f"Refusing to downgrade 0062_company_wide_lines: {found} line_plan row(s) exist in workpaper_items and the "
            "older schema cannot hold them. Export or remove them deliberately first.")
    op.execute("SELECT set_config('app.is_provider', '', true)")
    op.drop_column("engagements", COLUMN)
    op.drop_constraint("ck_workpaper_items_kind", "workpaper_items", type_="check")
    op.create_check_constraint("ck_workpaper_items_kind", "workpaper_items", _check(OLD_KINDS))
