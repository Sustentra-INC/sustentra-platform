"""PRO-62: Accept and the reviewer sign-off on a document of "Summary documents and workbook", through the real app
and Postgres: the Accept records that the preparer checked the document and decides nothing; the sign-off needs it.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user).
"""

# ruff: noqa: F811 (tests take the imported ``store`` fixture as an argument)
from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from backend.app.services import calculation_lines as cl
from backend.tests.db.test_document_record_db import (  # noqa: F401 - `seeded` is an autouse fixture, `store` a fixture
    ORG_A,
    add_document,
    co2,
    seeded,
    store,
)
from backend.tests.db.test_engagements import APP_URL, BASE, _admin, asyncpg, call, create, pytestmark  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore

SUMMARY = "doc-summary"
TYPE = sorted(cl.SUMMARY_TYPES)[0]


def engagement(store: FakeStore) -> str:
    engagement_id = create()["id"]
    add_document(store, engagement_id, 100, document_id=SUMMARY, canonical=TYPE)
    return engagement_id


def post(engagement_id: str, action: str = "sign", role: str = "reviewer", key: str = SUMMARY,
         token: str = "a_member") -> Any:
    return call("POST", f"{BASE}/{engagement_id}/signoffs", token,
                {"target_type": "summary_document", "target_key": key, "action": action, "role": role})


def accept(engagement_id: str, **kwargs: Any) -> Any:
    return post(engagement_id, "sign", "preparer", **kwargs)


def rows(engagement_id: str) -> dict[str, dict[str, Any]]:
    response = call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member")
    assert response.status_code == 200, response.text
    return {r["document_id"]: r for r in response.json()["blocks"]["summary"]}


def tree(engagement_id: str) -> dict[str, Any]:
    return call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member").json()


def states(engagement_id: str) -> list[dict[str, Any]]:
    return call("GET", f"{BASE}/{engagement_id}/signoffs", "a_member").json()["items"]


def item(engagement_id: str, payload: dict[str, Any]) -> None:
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "VALUES ($1, $2::uuid, 'document', $3, $4::jsonb) ON CONFLICT (engagement_id, kind, item_key) "
        "DO UPDATE SET payload = EXCLUDED.payload, updated_at = now()",
        ORG_A, engagement_id, SUMMARY, json.dumps({"documentId": SUMMARY, **payload})))


def read_again(store: FakeStore, quantity: int) -> None:
    for one in store.results[SUMMARY][-1]["items"]:
        if one["field_name"] == "activity_quantity":
            one["normalized_value"] = quantity
    store.changed = getattr(store, "changed", 0) + 1


def test_accept_records_who_and_when_and_decides_nothing(store: FakeStore) -> None:
    engagement_id = engagement(store)
    before = tree(engagement_id)
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"] is None

    response = accept(engagement_id)
    assert response.status_code == 201, response.text
    assert response.json()["role"] == "preparer" and response.json()["signed"] is True
    stamp = rows(engagement_id)[SUMMARY]["accepted_by_preparer"]
    assert stamp["by"] == "member@acme.test" and stamp["initials"] == "M" and stamp["at"]

    after = tree(engagement_id)
    for block in ("summary_counts", "unassigned_counts"):
        assert after["blocks"].get(block) == before["blocks"].get(block)
    assert after["blocks"]["supporting"] == before["blocks"]["supporting"]
    assert store.reviews[SUMMARY] == [] and co2(store, engagement_id) == 0
    assert asyncio.run(_admin("SELECT count(*) AS n FROM s1_review_decisions"))[0]["n"] == 0
    assert states(engagement_id) == []  # an Accept is not a sign-off

    assert accept(engagement_id).json()["detail"] == "already_signed"
    assert post(engagement_id, "cancel", "preparer").status_code == 201  # Undo accept
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"] is None
    assert post(engagement_id, "cancel", "preparer").json()["detail"] == "not_signed"


def test_the_sign_off_needs_the_accept_and_goes_stale_when_it_changes(store: FakeStore) -> None:
    engagement_id = engagement(store)
    assert post(engagement_id).json()["detail"] == "document_not_accepted"
    accept(engagement_id)
    signed = post(engagement_id)
    assert signed.status_code == 201 and signed.json()["stale"] is False
    [state] = states(engagement_id)
    assert (state["target_type"], state["target_key"], state["stale"]) == ("summary_document", SUMMARY, False)

    post(engagement_id, "cancel", "preparer")
    assert states(engagement_id)[0]["stale_parts"] == ["accept"]
    accept(engagement_id)  # a new Accept is not the one that was signed
    assert states(engagement_id)[0]["stale_parts"] == ["accept"]
    post(engagement_id, "cancel")
    assert post(engagement_id).json()["stale"] is False


def fact(engagement_id: str, field_id: str, decision: dict[str, Any] | None, *documents: str) -> None:
    """A Methodology fact quoted from the documents, with the reviewer's decision on it."""

    suggestion = {"value": "AR5", "quote": "AR5", "documents": [{"document_id": d} for d in documents]}
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "VALUES ($1, $2::uuid, 'methodology', $3, $4::jsonb) ON CONFLICT (engagement_id, kind, item_key) "
        "DO UPDATE SET payload = EXCLUDED.payload, updated_at = now()",
        ORG_A, engagement_id, field_id,
        json.dumps({"field_id": field_id, "suggestion": suggestion, "decision": decision, "history": []})))


def test_an_edit_takes_the_accept_back_and_marks_the_sign_off(store: FakeStore) -> None:
    engagement_id = engagement(store)
    fact(engagement_id, "gwp:set", None, SUMMARY)
    accept(engagement_id)
    post(engagement_id)

    for untouched in ({"status": "accepted", "value": "AR5"}, None):
        fact(engagement_id, "gwp:set", untouched, SUMMARY)
        assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"] and states(engagement_id)[0]["stale"] is False
    fact(engagement_id, "gwp:other", {"status": "edited", "value": "AR6"}, "another-document")
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"]

    for changed in ({"status": "edited", "value": "AR6"}, {"status": "rejected", "value": None}):
        fact(engagement_id, "gwp:set", changed, SUMMARY)
        assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"] is None
        assert states(engagement_id)[0]["stale_parts"] == ["accept"]
        assert post(engagement_id, token="a_admin").json()["detail"] == "document_not_accepted"

    assert accept(engagement_id).status_code == 201  # accepted as it now reads; the earlier review is not current
    assert states(engagement_id)[0]["stale_parts"] == ["accept"]
    assert post(engagement_id, "cancel").status_code == 201
    assert post(engagement_id).json()["stale"] is False


def test_read_again_takes_the_accept_back_and_marks_the_sign_off(store: FakeStore) -> None:
    engagement_id = engagement(store)
    accept(engagement_id)
    post(engagement_id)
    read_again(store, 250)
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"] is None
    assert states(engagement_id)[0]["stale_parts"] == ["reading", "accept"]
    assert post(engagement_id, "cancel", "preparer").json()["detail"] == "not_signed"
    assert accept(engagement_id).status_code == 201
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"]["initials"] == "M"


def test_moved_out_and_back_withdrawn_and_restored_keep_both(store: FakeStore) -> None:
    engagement_id = engagement(store)
    accept(engagement_id)
    post(engagement_id)
    for payload in ({"placements": [{"from": "block:summary", "to": "block:unassigned"}]}, {"disposition": "withdrawn"}):
        item(engagement_id, payload)
        assert SUMMARY not in rows(engagement_id)
        assert states(engagement_id)[0]["stale"] is True
        assert accept(engagement_id).json()["detail"] == "document_not_found"
        item(engagement_id, {})
        assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"]["initials"] == "M"
        assert states(engagement_id)[0]["stale"] is False


def test_an_edited_value_takes_the_accept_back_and_accepting_one_does_not(store: FakeStore) -> None:
    engagement_id = engagement(store)
    accept(engagement_id)
    [one] = [i for i in store.results[SUMMARY][-1]["items"] if i["field_name"] == "activity_quantity"]
    decided = {"candidate_id": one.get("candidate_id"), "org_id": str(ORG_A), "decision": "accepted",
               "reviewed_value": one["normalized_value"], "reviewed_unit": None, "reviewer": "a", "reviewed_at": "2026-12-28"}
    for decision, value, held in (("accepted", one["normalized_value"], True), ("edited", 250, False)):
        store.reviews[SUMMARY] = [{**decided, "decision": decision, "reviewed_value": value}]
        store.changed = getattr(store, "changed", 0) + 1
        assert bool(rows(engagement_id)[SUMMARY]["accepted_by_preparer"]) is held


def test_a_replacement_starts_with_neither(store: FakeStore) -> None:
    engagement_id = engagement(store)
    accept(engagement_id)
    post(engagement_id)
    add_document(store, engagement_id, 100, document_id="doc-new", canonical=TYPE)
    item(engagement_id, {"disposition": "superseded", "supersededBy": "doc-new"})
    assert rows(engagement_id)["doc-new"]["accepted_by_preparer"] is None
    assert [s["target_key"] for s in states(engagement_id)] == [SUMMARY]


def test_only_a_summary_document_has_an_accept_and_an_archived_engagement_takes_none(store: FakeStore) -> None:
    engagement_id = engagement(store)
    add_document(store, engagement_id, 100, document_id="doc-bill")
    assert accept(engagement_id, key="doc-bill").json()["detail"] == "document_not_found"
    assert post(engagement_id, "sign", "owner").json()["detail"] == "invalid_role"
    assert call("POST", f"{BASE}/{engagement_id}/signoffs", "a_member",
                {"target_type": "page", "target_key": "verification", "action": "sign", "role": "preparer"}
                ).json()["detail"] == "invalid_role"
    assert accept(engagement_id, token="b_member").status_code == 404
    asyncio.run(_admin("UPDATE engagements SET status = 'archived' WHERE id = $1::uuid", engagement_id))
    assert accept(engagement_id).json()["detail"] == "engagement_archived"


def test_the_workbook_names_the_signed_document(store: FakeStore) -> None:
    engagement_id = engagement(store)
    accept(engagement_id)
    post(engagement_id)
    response = call("GET", f"{BASE}/{engagement_id}/export", "a_member")
    assert response.status_code == 200, response.text
    sheet = load_workbook(io.BytesIO(response.content))["Sign-offs"]
    listed = [[c.value for c in r] for r in sheet.iter_rows(min_row=3)]
    assert [(r[0], r[1], r[4], r[8]) for r in listed] == [("bill.pdf", "Summary document", "Reviewer", "the document, its Accept")]


def test_the_migration_goes_down_and_up() -> None:
    backend = Path(__file__).resolve().parents[2]
    env = {**os.environ, "DATABASE_URL": os.environ["TEST_DATABASE_URL"]}

    def alembic(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=backend, env=env, capture_output=True, text=True)

    asyncio.run(_admin("TRUNCATE engagement_signoffs"))
    down = alembic("downgrade", "0062_company_wide_lines")
    assert down.returncode == 0, down.stderr
    up = alembic("upgrade", "head")
    assert up.returncode == 0, up.stderr


def test_the_activity_log_says_accept_and_sign_off_and_names_the_file(store: FakeStore) -> None:
    engagement_id = engagement(store)
    accept(engagement_id)
    post(engagement_id)
    post(engagement_id, "cancel")
    post(engagement_id, "cancel", "preparer")
    url = f"{BASE}/{engagement_id}/activity?target_type=summary_document"
    response = call("GET", url, "a_member")
    assert response.status_code == 200, response.text
    got = response.json()["items"][::-1]
    ends = ("accepted bill.pdf", "signed off bill.pdf", "cancelled the sign-off of bill.pdf", "undid the accept of bill.pdf")
    assert len(got) == 4 and all(i["summary"].endswith(end) for i, end in zip(got, ends, strict=True)), [i["summary"] for i in got]
    assert [i["label"] for i in got] == ["Document accepted", "Signed off", "Sign-off cancelled", "Document Accept undone"]
    assert all(i["target"] == {"type": "summary_document", "id": SUMMARY, "name": "bill.pdf"} for i in got)
    assert len(call("GET", f"{url}&target_id={SUMMARY}", "a_member").json()["items"]) == 4
    # an audit event outlives the document: it carries ids, never the file name
    written = asyncio.run(_admin("SELECT metadata::text AS m FROM audit_logs WHERE target_type = 'engagement_signoff'"))
    assert len(written) == 4 and not any("bill.pdf" in r["m"] for r in written)
