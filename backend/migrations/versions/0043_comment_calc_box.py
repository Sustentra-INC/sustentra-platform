"""engagement_comments: a new target type, ``calc_box``, for a note on one box of a calculation line's panel (BE-11j).

- ``target_key`` is ``<sha1 hex of the line key>:<box id>`` (the line key can be up to 200 characters on its own, the
  column holds 200 in all), so the CHECK on ``target_type`` gains ``calc_box``. Nothing else changes: edits stay
  versions, deletes stay tombstones, RLS and grants are as 0031.
- The downgrade deletes the ``calc_box`` comments and their versions (as the owner; the app role cannot) before it
  puts the old CHECK back.

Revision ID: 0043_comment_calc_box
Revises: 0041_ai_read_progress
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0043_comment_calc_box"
down_revision: str | None = "0041_ai_read_progress"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COMMENTS = "engagement_comments"
CHECK = f"ck_{COMMENTS}_target_type"
OLD = ("methodology_field", "methodology_section", "calc_line", "verification_block", "document", "data_point", "page")
NEW = (*OLD, "calc_box")


def _check(kinds: tuple[str, ...]) -> str:
    return f"target_type IN ({', '.join(repr(k) for k in kinds)})"


def upgrade() -> None:
    op.drop_constraint(CHECK, COMMENTS, type_="check")
    op.create_check_constraint(CHECK, COMMENTS, _check(NEW))


def downgrade() -> None:
    op.execute(
        "DELETE FROM engagement_comment_versions WHERE comment_id IN "
        f"(SELECT id FROM {COMMENTS} WHERE target_type = 'calc_box')"
    )
    op.execute(f"DELETE FROM {COMMENTS} WHERE target_type = 'calc_box'")
    op.drop_constraint(CHECK, COMMENTS, type_="check")
    op.create_check_constraint(CHECK, COMMENTS, _check(OLD))
