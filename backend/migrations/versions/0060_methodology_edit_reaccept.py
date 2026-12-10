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

Sign-offs: a sign-off stores a fingerprint of the Methodology decisions (``signoff_service._BASIS``, part
``methodology``), and this rewrite changes it for an engagement with an edited field. So that a sign-off that was
current stays current, the migration computes that fingerprint for each affected engagement before and after the
rewrite and, for every sign-off whose stored ``methodology`` part equals the one from before, stores the one from
after. A sign-off that was already stale keeps a value that matches neither, so it stays stale; any later real change
moves the fingerprint as before. ``engagement_signoffs`` is append-only for the app (no UPDATE policy), so the
migration lifts FORCE ROW LEVEL SECURITY on it for this one statement, as the owner.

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

TABLE = "engagement_signoffs"
META_KEY = "meta:state"  # methodology_review.META_KEY: the page-state item is not part of the fingerprint

# The Methodology part of signoff_service._BASIS, frozen here (a migration must not change when the app does);
# tests/db/test_migration_0060.py checks that it equals the app's fingerprint.
_FINGERPRINT = f"""
    SELECT count(*) || ':' || md5(coalesce(string_agg(
             item_key || ':' || md5(jsonb_build_object('d', payload->'decision', 'v', payload->'value_history',
                    'h', payload->'history', 'u', payload->'user_added', 'r', payload->'removed')::text),
             '|' ORDER BY item_key), ''))
      FROM workpaper_items
     WHERE engagement_id = {{eid}} AND kind = 'methodology' AND item_key <> '{META_KEY}'
       AND (jsonb_typeof(payload->'decision') = 'object'
            OR jsonb_array_length(CASE WHEN jsonb_typeof(payload->'history') = 'array'
                                       THEN payload->'history' ELSE '[]'::jsonb END) > 0
            OR jsonb_array_length(CASE WHEN jsonb_typeof(payload->'value_history') = 'array'
                                       THEN payload->'value_history' ELSE '[]'::jsonb END) > 0
            OR payload->>'user_added' = 'true' OR payload->>'removed' = 'true')
"""


def _rewrite(match: str, rewrite_sql: str) -> None:
    """Run ``rewrite_sql`` (an UPDATE of the ``methodology`` rows that satisfy ``match``) and keep every sign-off
    that was current for an affected engagement current."""

    # No write to workpaper_items (an old app server saving a decision) can land between the fingerprint before and
    # the one after, which would hide a real change behind a rebased sign-off. Reads still run; held to commit.
    op.execute("LOCK TABLE workpaper_items IN EXCLUSIVE MODE")
    op.execute("SELECT set_config('app.is_provider', 'true', true)")
    op.execute(
        f"""
        CREATE TEMP TABLE _mig0060_fp ON COMMIT DROP AS
        SELECT e.engagement_id, ({_FINGERPRINT.format(eid="e.engagement_id")}) AS old_fp, NULL::text AS new_fp
          FROM (SELECT DISTINCT engagement_id FROM workpaper_items WHERE kind = 'methodology' AND {match}) e
        """
    )
    op.execute(rewrite_sql)
    op.execute(f"UPDATE _mig0060_fp t SET new_fp = ({_FINGERPRINT.format(eid='t.engagement_id')})")
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        UPDATE {TABLE} s SET basis = jsonb_set(s.basis, '{{methodology}}', to_jsonb(t.new_fp))
          FROM _mig0060_fp t
         WHERE s.engagement_id = t.engagement_id AND s.action = 'signed'
           AND s.basis ->> 'methodology' = t.old_fp AND t.new_fp <> t.old_fp
        """
    )
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    _rewrite(
        "jsonb_typeof(payload -> 'decision') = 'object' AND payload -> 'decision' ->> 'status' = 'edited'",
        """
        UPDATE workpaper_items
           SET payload = jsonb_set(payload, '{decision}',
                                   (payload -> 'decision') || '{"status": "accepted", "edited": true}'::jsonb)
         WHERE kind = 'methodology'
           AND jsonb_typeof(payload -> 'decision') = 'object'
           AND payload -> 'decision' ->> 'status' = 'edited'
        """,
    )


def downgrade() -> None:
    _rewrite(
        "jsonb_typeof(payload -> 'decision') = 'object' AND payload -> 'decision' ->> 'status' = 'accepted' "
        "AND payload -> 'decision' -> 'edited' = 'true'::jsonb",
        """
        UPDATE workpaper_items
           SET payload = jsonb_set(payload, '{decision}',
                                   ((payload -> 'decision') - 'edited') || '{"status": "edited"}'::jsonb)
         WHERE kind = 'methodology'
           AND jsonb_typeof(payload -> 'decision') = 'object'
           AND payload -> 'decision' ->> 'status' = 'accepted'
           AND payload -> 'decision' -> 'edited' = 'true'::jsonb
        """,
    )
