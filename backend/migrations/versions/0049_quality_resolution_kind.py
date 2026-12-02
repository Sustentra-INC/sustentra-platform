"""workpaper_items: a new kind, ``quality_resolution``, for the user's resolution of a possible duplicate or overlap
(BE-15c): one row per finding, keyed by the finding's id, holding the resolution (``not_duplicate``,
``separate_meters`` or ``reopen``), who and when, the reason, and a signature of the records it was made on (a
resolution made on records that have since changed no longer applies).

Only the kind CHECK changes. Rows are replaced in place (the latest resolution wins; each one is also an audit
event). The downgrade is refused while any ``quality_resolution`` row exists (a migration never deletes the user's
decisions): remove them deliberately first, then downgrade. Deploy order is migrate, then swap containers: the previous app version never reads or writes this kind.

Revision ID: 0049_quality_resolution_kind
Revises: 0043_comment_calc_box
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0049_quality_resolution_kind"
down_revision: str | None = "0043_comment_calc_box"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("ask", "finding", "examination", "document", "methodology", "calc_line")
NEW_KINDS = (*OLD_KINDS, "quality_resolution")


def _check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{k}'" for k in kinds) + ")"


def upgrade() -> None:
    op.drop_constraint("ck_workpaper_items_kind", "workpaper_items", type_="check")
    op.create_check_constraint("ck_workpaper_items_kind", "workpaper_items", _check(NEW_KINDS))


def downgrade() -> None:
    # FORCE ROW LEVEL SECURITY applies to the owner too: without the provider flag this count would see no rows.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    found = op.get_bind().exec_driver_sql(
        "SELECT count(*) FROM workpaper_items WHERE kind = 'quality_resolution'").scalar_one()
    op.execute("SELECT set_config('app.is_provider', '', true)")
    if found:
        raise RuntimeError(
            f"Refusing to downgrade 0049_quality_resolution_kind: {found} quality_resolution row(s) exist in "
            "workpaper_items and the older schema cannot hold them. Resolutions are never deleted by a migration; "
            "export or remove them deliberately first.")
    op.drop_constraint("ck_workpaper_items_kind", "workpaper_items", type_="check")
    op.create_check_constraint("ck_workpaper_items_kind", "workpaper_items", _check(OLD_KINDS))
