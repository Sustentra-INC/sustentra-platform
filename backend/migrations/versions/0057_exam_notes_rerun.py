"""Run 0054's examination-note mover again, for the notes written after 0054 ran.

0054 moved every examination note into Notes (``engagement_comments``) when it reached staging (3 Dec). The frontend
that stopped writing notes into examinations reached staging about 27 hours later; a note written in between stayed
inside its examination item, where no screen shows it. 0054's ``move_notes`` is idempotent (a comment's id comes from
the note's content, so a note already moved is skipped): this runs it once more and moves only the notes not yet moved.
Wording, targets and authorship are 0054's. Examination items are not touched.

The downgrade does nothing: the moved notes are people's text, and 0054's own downgrade removes the comments it made
(every one with its audit event, which this run writes too) that nobody changed.

Revision ID: 0057_exam_notes_rerun
Revises: 0056_document_parent_link
Create Date: 2026-12-06
"""

from __future__ import annotations

import importlib.util
from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0057_exam_notes_rerun"
down_revision: str | None = "0056_document_parent_link"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _mover():  # type: ignore[no-untyped-def]
    path = Path(__file__).with_name("0054_exam_notes_to_comments.py")
    spec = importlib.util.spec_from_file_location("_mig_0054_exam_notes_to_comments", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade() -> None:
    mover = _mover()
    # FORCE ROW LEVEL SECURITY applies to the owner too: without the provider flag no row would be seen or written.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    mover.move_notes(op.get_bind())
    op.execute("SELECT set_config('app.is_provider', '', true)")


def downgrade() -> None:
    pass
