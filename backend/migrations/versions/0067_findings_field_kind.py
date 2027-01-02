"""workpaper_items: a new kind, ``findings_field`` (PRO-198): what a person typed in one field of the Findings and
conclusions page (its notes, observations and conclusions, and the corrected and uncorrected misstatement), one row per
engagement and field, with who saved it and when.

Only the kind CHECK changes: no new table, and row level security on ``workpaper_items`` stays as it is. The previous app
version never reads or writes this kind. The downgrade is refused while any ``findings_field`` row exists (a migration
never deletes what people typed): remove them deliberately first, then downgrade. Deploy order is migrate, then swap
containers.

Revision ID: 0067_findings_field_kind
Revises: 0064_summary_document_signoff
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0067_findings_field_kind"
# PRE-MERGE: 0065_email_fallback (thanishque/client-upload-staging) and 0066_request_client_response
# (thanishque/requests-1jan) merge first. Re-point this to "0066_request_client_response" (and "Revises" above) once they
# are on staging, or alembic has two heads. Neither of them touches ck_workpaper_items_kind (checked 1 Jan).
down_revision: str | None = "0064_summary_document_signoff"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("ask", "finding", "examination", "document", "methodology", "calc_line", "consolidation_map",
             "quality_resolution", "line_plan")  # 0062's set
NEW_KINDS = (*OLD_KINDS, "findings_field")
NAME = "ck_workpaper_items_kind"


def _replace(kinds: Sequence[str]) -> None:
    # One statement, so there is never a moment without the check. NOT VALID + VALIDATE would shorten the exclusive lock
    # only across two transactions (measured on 100,000 rows: 24 ms here against under 1 ms, then 24 ms of VALIDATE that
    # blocks nobody), and two transactions can leave half an upgrade behind. 24 ms is not worth that.
    listed = ", ".join(f"'{k}'" for k in kinds)
    op.execute(f"ALTER TABLE workpaper_items DROP CONSTRAINT IF EXISTS {NAME}, "
               f"ADD CONSTRAINT {NAME} CHECK (kind IN ({listed}))")


def upgrade() -> None:
    # The change needs a brief exclusive lock on workpaper_items: give up rather than queue every save behind a long
    # transaction.
    op.execute("SET LOCAL lock_timeout = '10s'")
    _replace(NEW_KINDS)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    # FORCE ROW LEVEL SECURITY applies to the owner too: without the provider flag this count would see no rows.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    found = op.get_bind().exec_driver_sql(
        "SELECT count(*) FROM workpaper_items WHERE kind = 'findings_field'").scalar_one()
    op.execute("SELECT set_config('app.is_provider', '', true)")
    if found:
        raise RuntimeError(
            f"Refusing to downgrade 0067_findings_field_kind: {found} findings_field row(s) exist in workpaper_items "
            "and the older schema cannot hold them. They are text people typed on Findings and conclusions, which a "
            "migration never deletes; export or remove them deliberately first.")
    _replace(OLD_KINDS)
