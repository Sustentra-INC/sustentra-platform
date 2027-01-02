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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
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


def fact(engagement_id: str, field_id: str, decision: dict[str, Any] | None, *documents: str,
         history: list[dict[str, Any]] | None = None) -> None:
    """A Methodology fact quoted from the documents, with the reviewer's decision on it."""

    suggestion = {"value": "AR5", "quote": "AR5", "documents": [{"document_id": d} for d in documents]}
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "VALUES ($1, $2::uuid, 'methodology', $3, $4::jsonb) ON CONFLICT (engagement_id, kind, item_key) "
        "DO UPDATE SET payload = EXCLUDED.payload, updated_at = now()",
        ORG_A, engagement_id, field_id,
        json.dumps({"field_id": field_id, "suggestion": suggestion, "decision": decision, "history": history or []})))


def value_decision(store: FakeStore, decision: str, value: Any, *, unit: str | None = None,
                   at: str = "2026-12-28T00:00:00+00:00") -> None:
    """The reviewer's decision on the document's quantity; ``value`` None keeps the value as read."""

    [one] = [i for i in store.results[SUMMARY][-1]["items"] if i["field_name"] == "activity_quantity"]
    store.reviews[SUMMARY] = [{
        "candidate_id": one.get("candidate_id"), "org_id": str(ORG_A), "decision": decision, "reviewer_id": "a",
        "reviewed_value": one["normalized_value"] if value is None else value, "reviewed_unit": unit,
        "reviewed_at": at}]
    store.changed = getattr(store, "changed", 0) + 1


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
    value_decision(store, "accepted", None)
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"]
    value_decision(store, "edited", 250)
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"] is None


def later(seconds: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def forget_edits(engagement_id: str) -> None:
    """The Accept as one given before edits were recorded with it."""

    asyncio.run(_admin("UPDATE engagement_signoffs SET basis = basis - 'edits' WHERE engagement_id = $1::uuid "
                       "AND role = 'preparer'", engagement_id))


def dated_fact(engagement_id: str, status: str, value: Any, *history: tuple[str, str], edited: bool = True) -> None:
    decision = {"status": status, "value": value, "at": history[-1][1], "edited": edited}
    fact(engagement_id, "gwp:set", decision, SUMMARY,
         history=[{"action": action, "at": at} for action, at in history])


def test_an_accept_given_before_edits_were_recorded(store: FakeStore) -> None:
    engagement_id = engagement(store)
    before = later(-3600)
    dated_fact(engagement_id, "edited", "AR6", ("edit", before))
    accept(engagement_id)
    post(engagement_id)
    forget_edits(engagement_id)

    def held() -> bool:
        return bool(rows(engagement_id)[SUMMARY]["accepted_by_preparer"])

    assert held()  # edited before the Accept
    dated_fact(engagement_id, "accepted", "AR6", ("edit", before), ("accept", later(60)))
    assert held()  # accepted again after it: no new edit
    dated_fact(engagement_id, "edited", "AR4", ("edit", later(60)))
    assert not held() and states(engagement_id)[0]["stale"] is True
    assert post(engagement_id, token="a_admin").json()["detail"] == "document_not_accepted"
    dated_fact(engagement_id, "pending", None, ("edit", later(60)), ("revert", later(90)), edited=False)
    assert held()  # that edit undone


def legacy_accept(engagement_id: str) -> None:
    assert accept(engagement_id).status_code == 201
    forget_edits(engagement_id)


def assert_lapsed(engagement_id: str) -> None:
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"] is None
    assert post(engagement_id, token="a_admin").json()["detail"] == "document_not_accepted"


def value_decisions(store: FakeStore, *made: tuple[str, Any, str]) -> None:
    """Every decision on the quantity, oldest first: (decision, value or None for as read, when)."""

    all_made: list[dict] = []
    for decision, value, at in made:
        value_decision(store, decision, value, at=at)
        all_made += store.reviews[SUMMARY]
    store.reviews[SUMMARY] = all_made


def test_a_value_edit_made_before_an_earlier_accept_and_taken_back_after_it(store: FakeStore) -> None:
    engagement_id = engagement(store)
    before = ("edited", 250, later(-3600))
    value_decisions(store, before)
    legacy_accept(engagement_id)
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"]  # untouched since
    value_decisions(store, before, ("accepted", None, later(60)))
    assert_lapsed(engagement_id)


@pytest.mark.parametrize("action,status,value", [("edit", "edited", "AR6"), ("reject", "rejected", None)])
def test_a_fact_changed_before_an_earlier_accept_and_taken_back_after_it(store: FakeStore, action: str, status: str,
                                                                          value: str | None) -> None:
    engagement_id = engagement(store)
    before = later(-3600)
    dated_fact(engagement_id, status, value, (action, before))
    legacy_accept(engagement_id)
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"]  # untouched since
    dated_fact(engagement_id, "pending", None, (action, before), ("revert", later(60)), edited=False)
    assert_lapsed(engagement_id)


def test_odd_history_is_no_event(store: FakeStore) -> None:
    engagement_id = engagement(store)
    fact(engagement_id, "gwp:set", None, SUMMARY,
         history=["edit", None, {"action": "edit"}, {"action": "reject", "at": "yesterday"}, {"at": later(-60)}])
    legacy_accept(engagement_id)
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"]
    fact(engagement_id, "gwp:set", None, SUMMARY, history={"action": "edit"})  # type: ignore[arg-type]
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"]


def test_a_value_edited_after_an_earlier_accept(store: FakeStore) -> None:
    engagement_id = engagement(store)
    accept(engagement_id)
    forget_edits(engagement_id)
    value_decision(store, "edited", 250, at=later(60))
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"] is None
    assert post(engagement_id).json()["detail"] == "document_not_accepted"


def test_a_changed_unit_takes_the_accept_back(store: FakeStore) -> None:
    engagement_id = engagement(store)
    accept(engagement_id)
    value_decision(store, "accepted", None, unit="MWh")
    assert rows(engagement_id)[SUMMARY]["accepted_by_preparer"] is None


def test_a_stale_review_is_given_again_in_one_step(store: FakeStore) -> None:
    engagement_id = engagement(store)
    accept(engagement_id)
    post(engagement_id)
    post(engagement_id, "cancel", "preparer")
    assert post(engagement_id).json()["detail"] == "document_not_accepted"  # the earlier review is still there
    assert len(states(engagement_id)[0]["signatures"]) == 1
    accept(engagement_id)
    again = post(engagement_id)
    assert again.status_code == 201 and again.json()["stale"] is False and len(again.json()["signatures"]) == 1
    assert post(engagement_id).json()["detail"] == "already_signed"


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


def test_the_review_trail_lists_the_summary_documents_accept_and_review(store: FakeStore) -> None:
    engagement_id = engagement(store)
    accept(engagement_id)
    post(engagement_id)

    def page() -> dict[str, Any]:
        items = call("GET", f"{BASE}/{engagement_id}/review-trail", "a_member").json()["items"]
        return next(p for p in items if p["page"] == "supporting_documents")

    assert [p["name"] for p in page()["accepted"]] == ["member@acme.test"]
    assert [p["stale"] for p in page()["reviewed"]] == [False]
    read_again(store, 500)  # the Accept lapses and the review needs doing again
    assert page()["accepted"] == []
    assert [p["stale"] for p in page()["reviewed"]] == [True]
