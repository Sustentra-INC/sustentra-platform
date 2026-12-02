"""workpaper_items: a new kind, ``consolidation_map``, for the reviewer's mapping of a facility to a consolidation
entity (BE-11b), add-only like ``calc_line`` (0028).

When a consolidation approach is confirmed and a facility's name does not tie it to exactly one entity, a reviewer
decides which entity it belongs to. The decision is evidence of what was reviewed and by whom, so each one is a NEW
row ({facility_id, entity_field, seq}); the highest ``seq`` of a facility is its current mapping. A row trigger refuses
UPDATE and DELETE of this kind for every role, as for ``calc_line``. The downgrade refuses, naming the count, while any
row of this kind exists (a reviewer's decision is never deleted by a migration); with none it drops the trigger and
restores the narrower CHECK.

Revision ID: 0042_consolidation_map_kind
Revises: 0049_quality_resolution_kind
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0042_consolidation_map_kind"
down_revision: str | None = "0049_quality_resolution_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("ask", "finding", "examination", "document", "methodology", "calc_line", "quality_resolution")  # 0049's set
NEW_KINDS = (*OLD_KINDS, "consolidation_map")
FUNCTION = "workpaper_items_consolidation_map_add_only"
INDEX = "ix_workpaper_items_consolidation_map_facility"


def _check(kinds: Sequence[str]) -> str:
    return "kind IN (" + ", ".join(f"'{k}'" for k in kinds) + ")"


def upgrade() -> None:
    op.drop_constraint("ck_workpaper_items_kind", "workpaper_items", type_="check")
    op.create_check_constraint("ck_workpaper_items_kind", "workpaper_items", _check(NEW_KINDS))
    op.execute(
        f"""
        CREATE FUNCTION {FUNCTION}() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'consolidation_map decisions are add-only: % is not allowed', TG_OP
            USING ERRCODE = 'insufficient_privilege';
        END
        $$
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER workpaper_items_consolidation_map_no_update
          BEFORE UPDATE ON workpaper_items FOR EACH ROW
          WHEN (OLD.kind = 'consolidation_map' OR NEW.kind = 'consolidation_map')
          EXECUTE FUNCTION {FUNCTION}()
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER workpaper_items_consolidation_map_no_delete
          BEFORE DELETE ON workpaper_items FOR EACH ROW
          WHEN (OLD.kind = 'consolidation_map')
          EXECUTE FUNCTION {FUNCTION}()
        """
    )
    op.execute(
        f"""
        CREATE INDEX {INDEX} ON workpaper_items (engagement_id, (payload ->> 'facility_id'))
         WHERE kind = 'consolidation_map'
        """
    )


def downgrade() -> None:
    # FORCE ROW LEVEL SECURITY applies to the owner too: without the provider flag this count would see no rows.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    found = op.get_bind().exec_driver_sql("SELECT count(*) FROM workpaper_items WHERE kind = 'consolidation_map'").scalar_one()
    op.execute("SELECT set_config('app.is_provider', '', true)")
    if found:
        raise RuntimeError(
            f"Refusing to downgrade 0042_consolidation_map_kind: {found} consolidation_map decision(s) exist in "
            "workpaper_items and the older schema cannot hold them. Decisions are never deleted by a migration; "
            "export or remove them deliberately first.")
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
    op.execute("DROP TRIGGER IF EXISTS workpaper_items_consolidation_map_no_delete ON workpaper_items")
    op.execute("DROP TRIGGER IF EXISTS workpaper_items_consolidation_map_no_update ON workpaper_items")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}()")
    op.drop_constraint("ck_workpaper_items_kind", "workpaper_items", type_="check")
    op.create_check_constraint("ck_workpaper_items_kind", "workpaper_items", _check(OLD_KINDS))
