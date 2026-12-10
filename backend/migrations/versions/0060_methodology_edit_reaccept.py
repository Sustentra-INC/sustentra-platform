"""Methodology: an edited value counts only once it is accepted again (MVP-436).

Until now an ``edited`` Methodology decision was in force. From this release only ``accepted`` reaches the calculation
and the Verification page, and an edited field is "waiting for Accept"; Accept turns it into ``accepted`` and the
decision keeps ``edited: true`` (the marker that stays).

So that no existing engagement's numbers change, every Methodology decision that is ``edited`` today becomes
``accepted`` with ``edited: true``: same value, same reviewer, same time, and it is in force exactly as before. Only the
decision of the field itself moves (``workpaper_items`` rows of kind ``methodology``); earlier decisions kept in
``value_history`` for Revert are left as they are.

The downgrade turns an ``accepted`` Methodology decision that carries ``edited: true`` back into ``edited`` and drops
the marker. A value edited and accepted again after this migration cannot be told from a migrated one, so it also goes
back to ``edited`` (in force again, as the previous release treats it); nothing is deleted.

Revision ID: 0060_methodology_edit_reaccept
Revises: 0059_document_exact_duplicate
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0060_methodology_edit_reaccept"
# Re-point when another PR lands first: the head of staging when this was written.
down_revision: str | None = "0059_document_exact_duplicate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Provider scope, so the forced RLS on workpaper_items sees every organization's rows.
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    op.execute(
        """
        UPDATE workpaper_items
           SET payload = jsonb_set(payload, '{decision}',
                                   (payload -> 'decision') || '{"status": "accepted", "edited": true}'::jsonb)
         WHERE kind = 'methodology'
           AND jsonb_typeof(payload -> 'decision') = 'object'
           AND payload -> 'decision' ->> 'status' = 'edited'
        """
    )


def downgrade() -> None:
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    op.execute(
        """
        UPDATE workpaper_items
           SET payload = jsonb_set(payload, '{decision}',
                                   ((payload -> 'decision') - 'edited') || '{"status": "edited"}'::jsonb)
         WHERE kind = 'methodology'
           AND jsonb_typeof(payload -> 'decision') = 'object'
           AND payload -> 'decision' ->> 'status' = 'accepted'
           AND payload -> 'decision' -> 'edited' = 'true'::jsonb
        """
    )
