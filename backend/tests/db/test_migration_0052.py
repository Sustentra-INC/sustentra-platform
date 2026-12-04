"""Migration 0052 (comment target type ``request``): the downgrade is refused while request notes exist, never deletes them.

Runs alembic against TEST_DATABASE_URL and always leaves the database at head.
"""

from __future__ import annotations

import uuid

from backend.tests.db.test_migration_0043 import alembic, pytestmark, run  # noqa: F401 - pytestmark skips without a DB

NEW, OLD = "0052_comment_request", "0043_comment_calc_box"
ID = uuid.UUID("cccccccc-0000-0000-0000-000000005252")


def test_the_downgrade_refuses_while_request_notes_exist_and_deletes_nothing() -> None:
    assert alembic("upgrade", "head").returncode == 0
    run("DELETE FROM engagement_comment_versions WHERE comment_id IN "
        "(SELECT id FROM engagement_comments WHERE target_type = 'request')")
    run("DELETE FROM engagement_comments WHERE target_type = 'request'")
    run("INSERT INTO engagement_comments (id, org_id, engagement_id, target_type, target_key, body, author_name) "
        "VALUES ($1, $1, $1, 'request', 'ASK-1', 'a note', 'Jane')", ID)
    try:
        refused = alembic("downgrade", OLD)
        assert refused.returncode != 0 and "Refusing to downgrade" in refused.stderr and "1 request" in refused.stderr
        assert run("SELECT body FROM engagement_comments WHERE id = $1", ID)[0]["body"] == "a note"
        assert NEW in alembic("current").stdout  # the failed downgrade rolled back
        run("UPDATE engagement_comments SET deleted_at = now() WHERE id = $1", ID)  # a deleted note counts too
        assert alembic("downgrade", OLD).returncode != 0
    finally:
        run("DELETE FROM engagement_comments WHERE id = $1", ID)
    ok = alembic("downgrade", OLD)
    assert ok.returncode == 0, ok.stderr
    assert alembic("upgrade", "head").returncode == 0
