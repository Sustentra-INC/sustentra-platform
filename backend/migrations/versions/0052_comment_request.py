"""engagement_comments: a new target type, ``request``, for a team-only note on a request (DA-1).

- ``target_key`` is the request's (ask's) id, so the CHECK on ``target_type`` gains ``request``. Nothing else
  changes: edits stay versions, deletes stay tombstones, RLS and grants are as 0031. Clients still never see notes.
- The downgrade never deletes notes: the old CHECK cannot hold ``request`` rows, so while any exist (live or
  deleted; counted across every organization, past FORCE row level security) it stops with an error and changes
  nothing. Remove or export them by hand first if the downgrade is really wanted.

Revision ID: 0052_comment_request
Revises: 0043_comment_calc_box
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0052_comment_request"
down_revision: str | None = "0042_consolidation_map_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COMMENTS = "engagement_comments"
CHECK = f"ck_{COMMENTS}_target_type"
OLD = ("methodology_field", "methodology_section", "calc_line", "verification_block", "document", "data_point", "page",
       "calc_box")
NEW = (*OLD, "request")


def _check(kinds: tuple[str, ...]) -> str:
    return f"target_type IN ({', '.join(repr(k) for k in kinds)})"


def upgrade() -> None:
    op.drop_constraint(CHECK, COMMENTS, type_="check")
    op.create_check_constraint(CHECK, COMMENTS, _check(NEW))


def downgrade() -> None:
    # FORCE ROW LEVEL SECURITY applies to the owner too: without the provider flag this count would see no rows.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    found = op.get_bind().exec_driver_sql(
        f"SELECT count(*) FROM {COMMENTS} WHERE target_type = 'request'").scalar_one()
    op.execute("SELECT set_config('app.is_provider', '', true)")
    if found:
        raise RuntimeError(
            f"Refusing to downgrade 0052_comment_request: {found} request note(s) exist in {COMMENTS} and the older "
            "schema cannot hold them. Notes are never deleted by a migration; export or remove them deliberately first.")
    op.drop_constraint(CHECK, COMMENTS, type_="check")
    op.create_check_constraint(CHECK, COMMENTS, _check(OLD))
