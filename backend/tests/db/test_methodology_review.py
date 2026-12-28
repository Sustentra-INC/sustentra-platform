"""Methodology review through the real app and Postgres RLS: the GET, each action, the audit
trail, access by org and engagement state, and migration 0016 up and down.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.app.services import methodology_boxes
from backend.app.services import methodology_review as rules
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_ADMIN,
    A_MEMBER,
    BASE,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)

SUGGESTION = {"value": "Yes", "quote": "We report stationary combustion.", "document_id": "doc-1",
              "file_name": "report.pdf", "source_reference": "p. 4", "origin": "ai", "model": "claude-x",
              "request_id": "req-1", "suggested_at": "2026-11-11T09:00:00.000Z"}


@pytest.fixture(autouse=True)
def no_known_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about the reviewer's actions and the AI read, on engagements that have a period and facilities:
    the values the page now suggests from Setup and the documents (``methodology_known``, tested in
    ``test_methodology_known_db.py``) are switched off here so each test starts from an empty page."""

    from backend.app.api import methodology_review as api

    async def nothing(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(api, "_refresh_known", nothing)


def review(engagement_id: str, token: str = "a_member") -> Any:
    return call("GET", f"{BASE}/{engagement_id}/methodology-review", token)


def act(engagement_id: str, field_id: str, action: str, body: Any = None, token: str = "a_member") -> Any:
    if action == "accept":
        return accept_line(engagement_id, field_id, token)
    return call("POST", f"{BASE}/{engagement_id}/methodology-review/{field_id}/{action}", token, body)


def accept_line(engagement_id: str, field_id: str, token: str = "a_member") -> Any:
    """Put one line in the accepted state through the box Accept, the only Accept there is, with its plan narrowed to
    this line so the box's other waiting lines stay as they are. Answers for the line: 200 with its record, 409 or 422
    with the reason the box left it, else the box's own refusal (an open issue anywhere in the box, say)."""

    box = rules.box_of_field(field_id)
    if box is None:
        return httpx.Response(404, json={"detail": "not a field of a box"})
    plan = methodology_boxes.plan_accept

    def only_this(*args: Any) -> Any:
        accepted, skipped = plan(*args)
        return [a for a in accepted if a[0] == field_id], skipped

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(methodology_boxes, "plan_accept", only_this)
        response = call("POST", f"{BASE}/{engagement_id}/methodology-review/boxes/{box}/accept", token)
    body = response.json()
    if response.status_code == 200 and field_id in body["accepted"]:
        return httpx.Response(200, json=record(engagement_id, field_id))
    detail = body.get("detail")
    skipped = body.get("skipped") or (detail.get("skipped") if isinstance(detail, dict) else None) or []
    mine = next((s for s in skipped if s["field_id"] == field_id), None)
    if mine:
        return httpx.Response(422 if mine["code"] == "cannot_accept" else 409, json={"detail": mine["reason"]})
    assert response.status_code != 200, body  # accepted nothing of this line and gave no reason
    return response


def add_row(engagement_id: str, group: str = "entities", token: str = "a_member") -> Any:
    return call("POST", f"{BASE}/{engagement_id}/methodology-review/rows", token, {"group": group})


def record(engagement_id: str, field_id: str) -> dict[str, Any]:
    fields = review(engagement_id).json()["fields"]
    return next(f for f in fields if f["field_id"] == field_id)


def events() -> list[Any]:
    return asyncio.run(_admin(
        "SELECT event_type, actor_user_id, target_id, metadata::text AS metadata FROM audit_logs "
        "WHERE event_type = 'methodology_decision' ORDER BY created_at, id"))


def suggest(engagement_id: str, field_id: str, suggestion: dict[str, Any] = SUGGESTION) -> None:
    """What the AI task does later: put a proposal on the field's stored record."""

    payload = {"field_id": field_id, "suggestion": suggestion, "decision": None, "history": []}
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "SELECT org_id, id, 'methodology', $2, $3::jsonb FROM engagements WHERE id = $1::uuid "
        "ON CONFLICT (engagement_id, kind, item_key) DO UPDATE SET payload = EXCLUDED.payload",
        engagement_id, field_id, json.dumps(payload)))


def test_get_lists_every_field_pending_with_the_catalog_and_ai_off() -> None:
    engagement = create()
    body = review(engagement["id"]).json()
    assert len(body["fields"]) == len(body["catalog"]) == 39  # 34 + scopes:covered + boundary:entities + the three base year fields
    assert [f["field_id"] for f in body["fields"]] == [c["field_id"] for c in body["catalog"]]
    assert all(f["suggestion"] is None and f["decision"] is None and f["history"] == [] for f in body["fields"])
    assert body["ai"]["enabled"] is False and body["ai"]["reason_code"] == "off" and body["ai"]["reason"]
    assert all(f["user_added"] is False for f in body["fields"])
    gwp = next(c for c in body["catalog"] if c["field_id"] == "gwp")
    assert gwp["group"] == "gwp" and gwp["group_label"] == "GWP source"
    assert [p["key"] for p in gwp["parts"]] == ["set", "horizon", "applies_to"] and gwp["parts"][0]["allowed"] == ["AR4", "AR5", "AR6"]
    assert "parts" not in next(c for c in body["catalog"] if c["field_id"] == "exclusion:boundary")
    assert body["row_groups"] == ["entities", "factor:scope1", "factor:scope2", "gwp"]
    assert {"group": "boundary", "label": "Organizational boundary"} in body["groups"]
    assert next(c for c in body["catalog"] if c["field_id"] == "gwp")["allowed"]["set"] == ["AR4", "AR5", "AR6"]
    assert asyncio.run(_admin("SELECT count(*) AS n FROM workpaper_items"))[0]["n"] == 0  # reading writes nothing


def test_edit_accept_reject_and_revert_record_the_session_user_and_audit_each() -> None:
    engagement = create()
    eid = engagement["id"]
    edited = act(eid, "consolidation_approach", "edit", {"value": "Financial Control"})
    assert edited.status_code == 200, edited.text
    decision = edited.json()["decision"]
    assert (decision["status"], decision["value"]) == ("edited", "Financial Control")
    assert decision["by"] == {"name": "member@acme.test", "login": "member@acme.test"}
    assert decision["at"].endswith("Z")
    assert record(eid, "consolidation_approach")["decision"] == decision

    suggest(eid, "category:scope1:stationary")
    accepted = act(eid, "category:scope1:stationary", "accept", token="a_admin")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["decision"]["value"] == "Yes" and accepted.json()["decision"]["status"] == "accepted"
    assert accepted.json()["suggestion"] == {k: v for k, v in SUGGESTION.items() if k != "model"}  # the model id is not shown
    assert accepted.json()["history"][0]["by"]["login"] == "admin@acme.test"

    suggest(eid, "category:scope1:mobile", {**SUGGESTION, "value": "No"})
    rejected = act(eid, "category:scope1:mobile", "reject", {"reason": "  The report says otherwise  "})
    assert rejected.status_code == 200
    assert rejected.json()["decision"]["reason"] == "The report says otherwise"
    assert rejected.json()["decision"]["value"] is None
    reverted = act(eid, "category:scope1:mobile", "revert")
    assert reverted.json()["decision"]["status"] == "pending"
    assert [h["action"] for h in reverted.json()["history"]] == ["reject", "revert"]
    assert record(eid, "category:scope1:mobile")["suggestion"]["value"] == "No"  # still there to decide again

    rows = events()
    assert [(r["event_type"], r["actor_user_id"]) for r in rows] == [("methodology_decision", A_MEMBER),
                                                                       ("methodology_decision", A_MEMBER),
                                                                       ("methodology_decision", A_MEMBER)]
    accepts = asyncio.run(_admin("SELECT actor_user_id FROM audit_logs WHERE event_type = 'methodology_box_accepted'"))
    assert [r["actor_user_id"] for r in accepts] == [A_ADMIN]
    metadata = [json.loads(r["metadata"]) for r in rows]
    assert metadata[0] == {"field_id": "consolidation_approach", "action": "edit", "status": "edited"}
    assert metadata[1] == {"field_id": "category:scope1:mobile", "action": "reject", "status": "rejected"}
    assert metadata[2]["status"] == "pending"
    blob = " ".join(r["metadata"] for r in rows)
    assert "Financial Control" not in blob and "otherwise" not in blob and "stationary combustion" not in blob


def test_refused_moves_answer_with_a_sentence_and_write_nothing() -> None:
    engagement = create()
    eid = engagement["id"]
    assert act(eid, "exclusion:inventory", "edit", {"value": "2025"}).status_code == 200
    assert act(eid, "exclusion:inventory", "accept").status_code == 200  # an edit waits for Accept, which is allowed
    before = events()

    again = act(eid, "exclusion:inventory", "accept")
    assert again.status_code == 409 and "already accepted" in again.json()["detail"]
    assert act(eid, "exclusion:inventory", "reject", {"reason": "x"}).status_code == 409
    assert act(eid, "gwp", "revert").status_code == 409
    nothing = act(eid, "exclusion:boundary", "accept")
    assert nothing.status_code == 409 and "nothing to accept" in nothing.json()["detail"]
    assert act(eid, "gwp", "edit", {"value": {"set": "AR9", "horizon": "20-year"}}).status_code == 422
    assert act(eid, "category:scope1:fugitive", "edit", {"value": "Maybe"}).status_code == 422
    assert act(eid, "category:scope1:fugitive", "reject", {"reason": "   "}).status_code == 422
    assert act(eid, "category:scope1:fugitive", "reject", {"reason": "x" * 501}).status_code == 422
    assert act(eid, "category:scope1:fugitive", "reject", {}).status_code == 422
    assert act(eid, "no_such_field", "accept").status_code == 404
    assert act(eid, "entity:abcd1234", "edit", {"value": {}}).status_code == 404
    assert len(events()) == len(before)
    assert record(eid, "exclusion:inventory")["decision"]["value"] == "2025"
    assert record(eid, "category:scope1:fugitive")["decision"] is None
    stored = asyncio.run(_admin("SELECT item_key FROM workpaper_items WHERE kind = 'methodology'"))
    assert [r["item_key"] for r in stored] == ["exclusion:inventory"]  # refused moves leave no rows behind


def test_a_client_cannot_name_the_actor_or_set_the_status() -> None:
    engagement = create()
    eid = engagement["id"]
    assert act(eid, "exclusion:boundary", "edit", {"value": "2025", "by": "Someone"}).status_code == 422
    assert act(eid, "exclusion:boundary", "edit", {"value": "2025", "status": "accepted"}).status_code == 422
    assert act(eid, "exclusion:boundary", "reject", {"reason": "r", "by": {"name": "x"}}).status_code == 422
    assert act(eid, "exclusion:boundary", "edit", {}).status_code == 422
    put = call("PUT", f"{BASE}/{eid}/workpaper-items/methodology/reporting_period", body={"payload": {"a": 1}})
    assert put.status_code == 422  # decisions are not saved around the actions
    assert call("GET", f"{BASE}/{eid}/workpaper-items?kind=methodology").json() == {"items": []}


def test_rows_can_be_added_edited_and_removed_when_the_reviewer_added_them() -> None:
    engagement = create()
    eid = engagement["id"]
    added = add_row(eid, "entities")
    assert added.status_code == 201, added.text
    field_id = added.json()["field"]["field_id"]
    assert field_id.startswith("entity:") and added.json()["field"]["user_added"] is True
    assert added.json()["user_added"] is True
    assert [p["key"] for p in added.json()["field"]["parts"]] == [
        "name", "facilities", "equity_share_pct", "financial_control", "included", "control_quoted"]
    assert added.json()["decision"]["status"] == "pending"
    assert added.json()["decision"]["by"]["login"] == "member@acme.test"

    listed = review(eid).json()
    assert listed["fields"][-1]["field_id"] == field_id and listed["catalog"][-1]["kind"] == "entity"
    assert len(listed["fields"]) == 40  # 34 fixed + scopes:covered + boundary:entities + 3 base year + 1 row

    refused = act(eid, field_id, "accept")  # PRO-4: an entity row is not on the page, so nothing accepts it
    assert refused.status_code == 409
    assert record(eid, field_id)["decision"]["status"] == "pending"
    entity = {"name": "Stockton JV", "facilities": ["Cold storage"], "equity_share_pct": 50,
              "financial_control": 50, "included": "No"}
    assert act(eid, field_id, "edit", {"value": entity}).json()["decision"]["value"] == entity
    assert act(eid, field_id, "edit", {"value": {**entity, "equity_share_pct": 150}}).status_code == 422

    factor = add_row(eid, "factor:scope2").json()["field"]["field_id"]
    assert factor.startswith("factor:scope2:")
    assert act(eid, factor, "edit", {"value": {"database": "EPA eGRID", "edition": "eGRID2023"}}).status_code == 200
    assert add_row(eid, "categories").status_code == 422

    removed = call("DELETE", f"{BASE}/{eid}/methodology-review/{field_id}")
    assert removed.status_code == 200 and removed.json()["removed"] is True and removed.json()["field_id"] == field_id
    assert field_id not in [f["field_id"] for f in review(eid).json()["fields"]]
    assert act(eid, field_id, "edit", {"value": entity}).status_code == 404
    assert call("DELETE", f"{BASE}/{eid}/methodology-review/{field_id}").status_code == 404
    kept = asyncio.run(_admin("SELECT payload->>'removed' AS removed FROM workpaper_items WHERE item_key = $1",
                              field_id))
    assert kept[0]["removed"] == "true"  # marked, not deleted

    actions = [json.loads(r["metadata"])["action"] for r in events()]
    assert actions == ["add_row", "edit", "add_row", "edit", "remove_row"]
    assert json.loads(events()[-1]["metadata"])["status"] is None


def test_rows_from_the_report_cannot_be_removed_only_rejected() -> None:
    engagement = create()
    eid = engagement["id"]
    refused = call("DELETE", f"{BASE}/{eid}/methodology-review/reporting_period")
    assert refused.status_code == 409 and "Reject it instead" in refused.json()["detail"]
    assert call("DELETE", f"{BASE}/{eid}/methodology-review/not_a_field").status_code == 404
    assert [r for r in events()] == []


def test_other_orgs_provider_admins_and_archived_engagements() -> None:
    engagement = create()
    eid = engagement["id"]
    field_id = add_row(eid).json()["field"]["field_id"]
    assert act(eid, "exclusion:boundary", "edit", {"value": "2025"}).status_code == 200

    assert review(eid, "b_member").status_code == 404
    assert act(eid, "exclusion:boundary", "edit", {"value": "x"}, token="b_member").status_code == 404
    assert act(eid, "exclusion:boundary", "revert", token="b_member").status_code == 404
    assert add_row(eid, token="b_member").status_code == 404
    assert call("DELETE", f"{BASE}/{eid}/methodology-review/{field_id}", "b_member").status_code == 404
    assert review(eid, "provider").status_code == 200  # read-only
    assert act(eid, "exclusion:boundary", "revert", token="provider").status_code == 403
    assert add_row(eid, token="provider").status_code == 403
    assert call("GET", f"{BASE}/{eid}/methodology-review", None).status_code == 401

    call("PATCH", f"{BASE}/{eid}", body={"status": "archived"})
    assert act(eid, "exclusion:boundary", "revert").status_code == 409
    assert act(eid, "gwp", "edit", {"value": {"set": "AR5", "horizon": "100-year"}}).status_code == 409
    assert add_row(eid).status_code == 409
    assert call("DELETE", f"{BASE}/{eid}/methodology-review/{field_id}").status_code == 409
    assert review(eid).status_code == 200  # still readable
    assert record(eid, "exclusion:boundary")["decision"]["status"] == "edited"


def test_one_engagements_decisions_are_not_another_s() -> None:
    first, second = create(), create(name="Second")
    act(first["id"], "exclusion:boundary", "edit", {"value": "2025"})
    assert record(second["id"], "exclusion:boundary")["decision"] is None


# --- optional rows: hidden until there is a value or the reviewer adds them ----------------------

OPTIONAL_FIELDS = ("boundary:acquisitions", "boundary:leased_space", "calculation:estimation", "calculation:source_records", "scope2:instruments",
                   "base_year:restatement", *(f"gas:{g}" for g in ("co2", "ch4", "n2o", "hfcs", "pfcs", "sf6", "nf3")))  # the optional rows of the sheet (column F: only if the company has a value)
OPTIONAL = "optional:test-row"  # the catalog has no optional field yet; the rules are tested with one


@pytest.fixture
def optional_field(monkeypatch: pytest.MonkeyPatch) -> str:
    field = rules._field(OPTIONAL, "boundary", "Acquisitions und Veräußerungen – 买卖", "text", required=False)
    monkeypatch.setattr(rules, "CATALOG", (*rules.CATALOG, field))
    monkeypatch.setattr(rules, "_BY_ID", {**rules._BY_ID, OPTIONAL: field})
    return OPTIONAL


def shown(engagement_id: str, field_id: str) -> bool:
    return bool(record(engagement_id, field_id)["shown"])


def test_an_optional_row_is_hidden_until_a_suggestion_a_decision_or_add_an_item(optional_field: str) -> None:
    eid = create()["id"]
    catalog = {c["field_id"]: c for c in review(eid).json()["catalog"]}
    assert not shown(eid, optional_field) and catalog[optional_field]["required"] is False
    assert record(eid, optional_field)["display_state"] == "not_checked"
    assert all(shown(eid, f["field_id"]) for f in review(eid).json()["fields"]
               if f["field_id"] not in (optional_field, *OPTIONAL_FIELDS))

    suggest(eid, optional_field)  # a suggestion arrives
    assert shown(eid, optional_field) and record(eid, optional_field)["display_state"] == "has_value"

    other = create(name="Second")["id"]  # a reviewer adds it: it shows as not checked, and stays after a reload
    assert not shown(other, optional_field)
    added = act(other, optional_field, "reveal")
    assert added.status_code == 200 and added.json() == {"field_id": optional_field, "shown": True}
    assert act(other, optional_field, "reveal").status_code == 200  # twice is the same as once
    assert shown(other, optional_field) and record(other, optional_field)["display_state"] == "not_checked"
    assert asyncio.run(_admin(
        "SELECT payload FROM workpaper_items WHERE kind = 'methodology' AND item_key = 'meta:state' "
        "AND engagement_id = $1::uuid", other))[0]["payload"] is not None

    third = create(name="Third")["id"]  # an edit also brings a hidden row onto the page
    assert not shown(third, optional_field)
    assert act(third, optional_field, "edit", {"value": "Sold the Kent plant in March – Müller Käserei"}).status_code == 200
    assert shown(third, optional_field)
    assert events()[-1]["metadata"] and "Müller" not in events()[-1]["metadata"]


def test_reveal_refuses_a_required_row_an_unknown_row_and_other_orgs(optional_field: str) -> None:
    eid = create()["id"]
    refused = act(eid, "exclusion:boundary", "reveal")
    assert refused.status_code == 422 and "always shown" in refused.json()["detail"]
    assert act(eid, "nope", "reveal").status_code == 404
    assert act(eid, "entity:abc123", "reveal").status_code == 404
    assert act(eid, optional_field, "reveal", token="b_member").status_code == 404
    assert act(eid, optional_field, "reveal", token="provider").status_code == 403
    assert not shown(eid, optional_field)
    call("PATCH", f"{BASE}/{eid}", body={"status": "archived"})
    assert act(eid, optional_field, "reveal").status_code == 409


def test_a_hidden_row_after_a_prefill_that_found_nothing_stays_hidden(optional_field: str) -> None:
    eid = create()["id"]
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "SELECT org_id, id, 'methodology', 'meta:state', $2::jsonb FROM engagements WHERE id = $1::uuid",
        eid, json.dumps({"prefill_ran_at": "2026-11-18T10:00:00.000Z", "prefill_covered": [optional_field, "gwp"], "revealed": []})))
    row = record(eid, optional_field)
    assert row["display_state"] == "not_detected" and row["shown"] is False
    assert record(eid, "gwp")["display_state"] == "not_detected" and record(eid, "gwp")["shown"] is True
    # a field the run did not cover says nothing: it was not looked at
    assert record(eid, "reporting_period")["display_state"] == "not_checked"


def test_an_engagement_prefilled_before_the_newer_rows_existed_shows_them_as_not_checked_yet() -> None:
    eid = create()["id"]
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "SELECT org_id, id, 'methodology', 'meta:state', $2::jsonb FROM engagements WHERE id = $1::uuid",
        eid, json.dumps({"prefill_ran_at": "2026-11-18T10:00:00.000Z", "revealed": []})))  # no covered list: an older run
    states = {f["field_id"]: f["display_state"] for f in review(eid).json()["fields"]}
    assert states["gwp"] == states["reporting_period"] == states["category:market:steam"] == "not_detected"
    newer = [f for f in states if f not in rules.LEGACY_PREFILL_COVERED]
    assert newer and all(states[f] == "not_checked" for f in newer)
    assert "calculation:estimation" in newer and "boundary:acquisitions" in newer


# --- migration 0016 ----------------------------------------------------------------------

BACKEND = Path(__file__).resolve().parents[2]


def alembic(*args: str) -> None:
    env = {**os.environ, "DATABASE_URL": os.environ.get("TEST_DATABASE_URL", "")}
    result = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def allowed_kinds() -> set[str]:
    rows = asyncio.run(_admin(
        "SELECT pg_get_constraintdef(oid) AS def FROM pg_constraint WHERE conname = 'ck_workpaper_items_kind'"))
    return {k for k in ("ask", "finding", "examination", "document", "methodology") if f"'{k}'" in rows[0]["def"]}


def test_migration_0016_widens_the_kind_check_and_downgrade_restores_it() -> None:
    engagement = create()
    try:
        assert "methodology" in allowed_kinds()
        act(engagement["id"], "exclusion:boundary", "edit", {"value": "2025"})
        alembic("downgrade", "0015")
        assert allowed_kinds() == {"ask", "finding", "examination", "document"}
        assert asyncio.run(_admin("SELECT count(*) AS n FROM workpaper_items WHERE kind = 'methodology'"))[0]["n"] == 0
        alembic("upgrade", "head")
        assert "methodology" in allowed_kinds()
    finally:
        alembic("upgrade", "head")


# --- reporting period: two dates ----------------------------------------------------------

def test_the_reporting_period_takes_two_real_dates_and_refuses_the_rest_with_a_sentence() -> None:
    eid = create()["id"]
    good = act(eid, "reporting_period", "edit", {"value": {"start": "2025-01-01", "end": "2025-12-31"}})
    assert good.status_code == 200 and good.json()["decision"]["value"] == {"start": "2025-01-01", "end": "2025-12-31", "basis": "Calendar year"}
    for bad, words in (({"start": "2025-12-31", "end": "2025-01-01"}, "can't be before"),
                       ({"start": "2025-13-45", "end": "2025-12-31"}, "not a real date"),
                       ({"start": "2025-01-01"}, "both a start date and an end date"),
                       ("January 1 to December 31, 2025", "both a start date and an end date")):
        refused = act(eid, "reporting_period", "edit", {"value": bad})
        assert refused.status_code == 422 and words in refused.json()["detail"]
    assert record(eid, "reporting_period")["decision"]["value"] == {
        "start": "2025-01-01", "end": "2025-12-31", "basis": "Calendar year"}


def test_an_old_text_period_is_kept_shown_as_a_value_and_replaced_only_by_two_dates() -> None:
    eid = create()["id"]
    old = {"field_id": "reporting_period", "suggestion": None, "history": [],
           "decision": {"status": "edited", "value": "Fiscal 2024 – Zürich 排放", "by": {"name": "A", "login": "a"},
                        "at": "2026-11-01T10:00:00.000Z"}}
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "SELECT org_id, id, 'methodology', 'reporting_period', $2::jsonb FROM engagements WHERE id = $1::uuid",
        eid, json.dumps(old)))
    row = record(eid, "reporting_period")
    assert row["decision"]["value"] == "Fiscal 2024 – Zürich 排放" and row["display_state"] == "has_value"
    assert act(eid, "reporting_period", "edit", {"value": "2025"}).status_code == 422
    assert record(eid, "reporting_period")["decision"]["value"] == "Fiscal 2024 – Zürich 排放"
    assert act(eid, "reporting_period", "edit", {"value": {"start": "2024-01-01", "end": "2024-12-31"}}).status_code == 200


@pytest.mark.methodology_gate  # as production: nothing attached for an engagement with nothing accepted
def test_the_gwp_set_chosen_in_methodology_drives_the_recalculation_and_the_workpaper() -> None:
    """Claire C-M6: editing the set recalculates on the next read; a pending field names no set."""

    eid = create()["id"]
    results = lambda: call("GET", f"{BASE}/{eid}/recalculation", "a_member").json()  # noqa: E731
    basis = lambda: _workpaper_basis(call("GET", f"{BASE}/{eid}/export", "a_member").content)  # noqa: E731
    default = "GWP set not accepted in Methodology review"
    assert (results()["gwp_set"], results()["gwp_label"], basis()) == (None, default, default)

    suggest(eid, "gwp", {**SUGGESTION, "value": {"set": "AR6", "horizon": "100-year"}})
    assert results()["gwp_label"] == default  # a suggestion is not a choice

    assert act(eid, "gwp", "edit", {"value": {"set": "AR6", "horizon": "100-year"}}).status_code == 200
    assert results()["gwp_label"] == default  # an edit waits for Accept: the default applies until then
    assert act(eid, "gwp", "accept").status_code == 200
    now = results()
    assert now["gwp_set"] == "AR6" and now["gwp_label"] == "AR6 · 100-year (Methodology review)"
    assert basis() == now["gwp_label"]

    settle_resolving(eid, "gwp", {"set": "AR5", "horizon": "500-year"})
    blocked = results()
    assert blocked["gwp_label"] == "AR5 500-year — not supported for calculation" and blocked["gwp_blocked"]
    assert call("GET", f"{BASE}/{eid}/export", "a_member").status_code == 409

    assert act(eid, "gwp", "revert").status_code == 200  # back to the PREVIOUS decision: the 500-year edit, waiting
    assert results()["gwp_label"] == default and not results()["gwp_blocked"]
    assert act(eid, "gwp", "revert").status_code == 200  # the accepted AR6 choice (C-M3)
    assert results()["gwp_label"] == "AR6 · 100-year (Methodology review)" and not results()["gwp_blocked"]
    assert act(eid, "gwp", "revert").status_code == 200  # its edit, waiting
    assert results()["gwp_label"] == default
    assert act(eid, "gwp", "revert").status_code == 200  # nothing before that: the detected value, pending
    assert results()["gwp_label"] == default


def test_several_gwp_rows_one_source_of_truth_and_the_retired_input_is_refused() -> None:
    eid = create()["id"]
    results = lambda: call("GET", f"{BASE}/{eid}/recalculation", "a_member").json()  # noqa: E731
    value = lambda s: {"value": {"set": s, "horizon": "100-year"}}  # noqa: E731

    # the report named AR6 first (the fixed field); the reviewer rejects it and accepts the AR5 row
    suggest(eid, "gwp", {**SUGGESTION, "value": {"set": "AR6", "horizon": "100-year"}})
    assert act(eid, "gwp", "reject", {"reason": "the report's default is AR5"}).status_code == 200
    row = add_row(eid, "gwp").json()["field"]["field_id"]
    assert act(eid, row, "edit", value("AR5")).status_code == 200
    assert results()["gwp_row"] is None  # waiting for Accept: nothing counts yet
    assert act(eid, row, "accept").status_code == 200
    now = results()
    assert now["gwp_set"] == "AR5" and now["gwp_source"] == "methodology" and now["gwp_row"] == row
    assert "default" not in now["gwp_label"]

    # a second confirmed, different set blocks: Results and the workpaper say so
    assert act(eid, "gwp", "edit", value("AR6")).status_code == 200
    assert act(eid, "gwp", "accept").status_code == 200
    blocked = results()
    assert blocked["gwp_set"] is None
    assert blocked["gwp_blocked"] == "Two GWP sets confirmed in Methodology review — keep one"
    assert call("GET", f"{BASE}/{eid}/export", "a_member").status_code == 409

    # the old input is gone: PATCH refuses it and points to Methodology review
    refused = call("PATCH", f"{BASE}/{eid}", body={"settings": {"recalculation": {"gwp_set": "AR6"}}})
    assert refused.status_code == 422 and "Methodology review" in refused.text


def settle(eid: str, field_id: str, value: object) -> None:
    """Edit a field and accept the edit again: only an accepted value counts (Claire, 9 Dec)."""

    assert act(eid, field_id, "edit", {"value": value}).status_code == 200
    assert act(eid, field_id, "accept").status_code == 200


def settle_resolving(eid: str, field_id: str, value: object) -> None:
    """A 20 or 500 year GWP: edit, Resolve its issue, then Accept (B1: Accept is refused while the issue is open)."""

    assert act(eid, field_id, "edit", {"value": value}).status_code == 200
    assert act(eid, field_id, "accept").status_code == 409
    assert act(eid, field_id, "resolve").status_code == 200
    assert act(eid, field_id, "accept").status_code == 200


def _workpaper_basis(content: bytes) -> str:
    import io

    from openpyxl import load_workbook

    summary = dict(load_workbook(io.BytesIO(content))["Summary"].iter_rows(min_row=2, values_only=True))
    return str(summary["GWP basis"])


# --- Revert goes back to the PREVIOUS value (Claire C-M3) ---------------------------------------------

def revert_events() -> list[dict[str, Any]]:
    return [json.loads(r["metadata"]) for r in events() if json.loads(r["metadata"])["action"] == "revert"]


def test_revert_goes_back_one_value_at_a_time_then_to_the_detected_value_then_to_empty_and_each_is_audited() -> None:
    eid = create()["id"]
    f = "calculation:approach"
    suggest(eid, f, {**SUGGESTION, "value": "Detected: fuel \u00d7 factor"})
    assert act(eid, f, "edit", {"value": "Edit one \u2014 caf\u00e9"}).status_code == 200
    assert act(eid, f, "edit", {"value": "Edit two \u7eb8"}).status_code == 200
    assert [d["value"] for d in record(eid, f)["value_history"]] == ["Edit one \u2014 caf\u00e9"]
    first = act(eid, f, "revert").json()
    assert (first["decision"]["status"], first["decision"]["value"]) == ("edited", "Edit one \u2014 caf\u00e9")
    assert record(eid, f)["decision"]["value"] == "Edit one \u2014 caf\u00e9"  # stored, not just answered
    second = act(eid, f, "revert").json()  # nothing before the first edit: the detected value comes back to decide
    assert second["decision"]["status"] == "pending" and second["decision"]["value"] is None
    assert second["suggestion"]["value"] == "Detected: fuel \u00d7 factor"
    assert act(eid, f, "revert").status_code == 409  # pending: nothing to revert
    assert act(eid, f, "accept").json()["decision"]["value"] == "Detected: fuel \u00d7 factor"  # the detected value is back
    empty = create()["id"]
    assert act(empty, f, "edit", {"value": "only one"}).status_code == 200
    gone = act(empty, f, "revert").json()  # no previous value and nothing detected
    assert gone["decision"]["status"] == "pending" and gone["decision"]["value"] is None and gone["suggestion"] is None
    assert [e["restored"] for e in revert_events()] == ["previous", "detected", "empty"]
    assert all(set(e) == {"field_id", "action", "status", "restored"} for e in revert_events())  # no value in the audit log


def test_revert_restores_a_previous_rejection_and_an_accepted_value_with_their_own_status() -> None:
    eid = create()["id"]
    suggest(eid, "category:scope1:mobile", {**SUGGESTION, "value": "No"})
    assert act(eid, "category:scope1:mobile", "reject", {"reason": "R\u00e9sum\u00e9 says yes"}).status_code == 200
    assert act(eid, "category:scope1:mobile", "edit", {"value": "Yes"}).status_code == 200
    back = act(eid, "category:scope1:mobile", "revert").json()
    assert back["decision"]["status"] == "rejected" and back["decision"]["value"] is None
    assert back["decision"]["reason"] == "R\u00e9sum\u00e9 says yes"
    suggest(eid, "category:scope1:stationary")
    assert act(eid, "category:scope1:stationary", "accept").status_code == 200
    assert act(eid, "category:scope1:stationary", "edit", {"value": "No"}).status_code == 200
    again = act(eid, "category:scope1:stationary", "revert").json()
    assert (again["decision"]["status"], again["decision"]["value"]) == ("accepted", "Yes")


def test_a_reviewer_added_row_reverts_to_its_previous_value_then_to_blank() -> None:
    eid = create()["id"]
    row = add_row(eid, "factor:scope1").json()["field"]["field_id"]
    one = {"database": "EPA Hub 2024"}
    two = {"database": "DEFRA \u00e9 2025"}
    assert act(eid, row, "edit", {"value": one}).status_code == 200
    assert act(eid, row, "edit", {"value": two}).status_code == 200
    assert act(eid, row, "revert").json()["decision"]["value"] == one
    assert act(eid, row, "revert").json()["decision"]["value"] == {"database": ""}


def test_the_value_history_is_per_field_bounded_and_cannot_be_written_or_forged_through_the_api() -> None:
    eid = create()["id"]
    f = "exclusion:boundary"
    for i in range(14):
        assert act(eid, f, "edit", {"value": f"v{i}"}).status_code == 200
    stored = record(eid, f)
    assert len(stored["value_history"]) == 10 and stored["value_history"][-1]["value"] == "v12"
    assert record(eid, "exclusion:inventory")["value_history"] == []  # another field's history is its own
    for body in ({"value": "x", "value_history": [{"status": "edited", "value": "forged"}]},):
        assert act(eid, f, "edit", body).status_code == 422  # bodies forbid unknown fields
    put = call("PUT", f"{BASE}/{eid}/workpaper-items/methodology/{f}", body={"payload": {"value_history": []}})
    assert put.status_code == 422  # decisions change only through the actions
    assert act(eid, f, "revert").json()["decision"]["value"] == "v12"


def stored_payload(eid: str, field_id: str, payload: dict[str, Any]) -> None:
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "SELECT org_id, id, 'methodology', $3, $2::jsonb FROM engagements WHERE id = $1::uuid "
        "ON CONFLICT (engagement_id, kind, item_key) DO UPDATE SET payload = EXCLUDED.payload",
        eid, json.dumps(payload), field_id))


def test_a_previous_value_that_no_longer_validates_refuses_the_revert_with_a_409_and_changes_nothing() -> None:
    eid = create()["id"]
    f = "category:scope1:fugitive"
    assert act(eid, f, "edit", {"value": "Yes"}).status_code == 200
    assert act(eid, f, "edit", {"value": "No"}).status_code == 200
    before = record(eid, f)
    payload = {k: before[k] for k in ("field_id", "suggestion", "decision", "history", "value_history")}
    payload["value_history"] = [{"status": "edited", "value": "Maybe <script> \u202e\u7eb8", "by": {"name": "x", "login": "y"}, "at": "t"}]
    stored_payload(eid, f, payload)
    refused = act(eid, f, "revert")
    assert refused.status_code == 409
    assert refused.json()["detail"].startswith("The previous value can no longer be restored (")
    assert refused.json()["detail"].endswith("). Edit the value instead.")
    after = record(eid, f)
    assert after["decision"]["value"] == "No" and after["history"] == payload["history"]  # nothing changed
    assert revert_events() == []  # and no revert was logged
    payload["value_history"] = "not even a list"
    stored_payload(eid, f, payload)
    assert act(eid, f, "revert").status_code == 409 and record(eid, f)["decision"]["value"] == "No"


def test_a_previous_value_too_large_to_keep_refuses_the_revert_and_the_audit_says_what_a_revert_restored() -> None:
    eid = create()["id"]
    f = "calculation:approach"
    big = "\U0001F600" * 2000  # 8 KB of text, four bytes per character
    alt = big[:-1] + "!"
    suggest(eid, f, {**SUGGESTION, "value": big, "quote": "q" * 900})
    assert act(eid, f, "edit", {"value": big}).status_code == 200  # from pending: nothing replaced, nothing to keep
    assert act(eid, f, "edit", {"value": alt}).status_code == 200  # replaces a decision too large to keep with room left
    stored = record(eid, f)
    assert stored["value_history"] == [] and stored["decision"]["value"] == alt
    refused = act(eid, f, "revert")
    assert refused.status_code == 409
    assert refused.json()["detail"] == ("The previous value can no longer be restored (it was too large to keep). "
                                        "Edit the value instead.")
    assert record(eid, f)["decision"]["value"] == alt and revert_events() == []  # nothing changed, nothing logged
    assert act(eid, f, "edit", {"value": "short"}).status_code == 200  # the way out the sentence names
    assert act(eid, f, "revert").json()["decision"]["value"] == alt  # now the previous one fits, so it is restored
    # what a revert did is what the audit says
    other = create()["id"]
    suggest(other, f, {**SUGGESTION, "value": "Detected"})
    act(other, f, "edit", {"value": "One"})
    act(other, f, "edit", {"value": "Two"})
    assert [act(other, f, "revert").json()["decision"]["value"], act(other, f, "revert").json()["decision"]["value"]] == ["One", None]
    assert [e["restored"] for e in revert_events()][-2:] == ["previous", "detected"]


@pytest.mark.methodology_gate  # as production: nothing attached for an engagement with nothing accepted
def test_reverting_a_reviewer_added_gwp_row_to_blank_leaves_results_on_the_default_label() -> None:
    eid = create()["id"]
    results = lambda: call("GET", f"{BASE}/{eid}/recalculation", "a_member").json()  # noqa: E731
    default = "GWP set not accepted in Methodology review"
    row = add_row(eid, "gwp").json()["field"]["field_id"]
    settle(eid, row, {"set": "AR6", "horizon": "100-year"})
    assert results()["gwp_label"] == "AR6 \u00b7 100-year (Methodology review)"
    assert act(eid, row, "revert").status_code == 200  # the edit before the accept: waiting, so the default
    assert results()["gwp_label"] == default and results()["gwp_set"] is None and not results()["gwp_blocked"]
    assert act(eid, row, "revert").status_code == 200  # no previous value: the row goes back to blank, pending
    assert results()["gwp_label"] == default and results()["gwp_set"] is None and not results()["gwp_blocked"]
    assert [e["restored"] for e in revert_events()] == ["previous", "empty"]
    # and the fixed field: edit and accept twice, then revert back through every step to pending and the default again
    settle(eid, "gwp", {"set": "AR6", "horizon": "100-year"})
    settle_resolving(eid, "gwp", {"set": "AR4", "horizon": "20-year"})
    assert act(eid, "gwp", "revert").status_code == 200 and results()["gwp_label"] == default  # the AR4 edit, waiting
    assert act(eid, "gwp", "revert").status_code == 200 and results()["gwp_set"] == "AR6"
    assert act(eid, "gwp", "revert").status_code == 200 and results()["gwp_label"] == default  # the AR6 edit, waiting
    assert act(eid, "gwp", "revert").status_code == 200 and results()["gwp_label"] == default
    assert [e["restored"] for e in revert_events()] == ["previous", "empty", "previous", "previous", "previous", "empty"]


def test_an_entity_stored_before_included_had_its_own_key_reads_as_quoted_control_never_included_no() -> None:
    eid = create()["id"]
    key = "entity:legacy0001"
    legacy = {"name": "St\u00e4dtische Werke \u7eb8", "facilities": ["Kent"], "equity_share_pct": 50, "financial_control": None,
              "operational_control": "No"}
    stored_payload(eid, key, {"field_id": key, "user_added": True, "suggestion": {"value": legacy, "quote": "q" * 10},
                              "decision": {"status": "edited", "value": legacy, "by": {"name": "A", "login": "a"}, "at": "t"},
                              "history": [], "value_history": [{"status": "accepted", "value": {**legacy, "operational_control": "Yes"},
                                                                 "by": {}, "at": "t"}]})
    row = record(eid, key)
    for value in (row["suggestion"]["value"], row["decision"]["value"]):
        assert value["included"] is None and value["control_quoted"] == "No" and "operational_control" not in value
    assert row["value_history"][0]["value"]["control_quoted"] == "Yes"
    listed = call("GET", f"{BASE}/{eid}/workpaper-items?kind=methodology").json()["items"]
    assert next(i for i in listed if i["item_key"] == key)["payload"]["decision"]["value"]["included"] is None
    reverted = act(eid, key, "revert")  # restores the previous value, read in the new shape
    assert reverted.status_code == 200 and reverted.json()["decision"]["value"]["control_quoted"] == "Yes"
    assert reverted.json()["decision"]["value"]["included"] is None
    ok = act(eid, key, "edit", {"value": {**legacy, "operational_control": "Yes"}})  # an old client still sends the old key
    assert ok.status_code == 200 and ok.json()["decision"]["value"]["control_quoted"] == "Yes" and ok.json()["decision"]["value"]["included"] is None
    confirmed = act(eid, key, "edit", {"value": {**ok.json()["decision"]["value"], "included": "Yes"}})
    assert confirmed.status_code == 200 and confirmed.json()["decision"]["value"]["included"] == "Yes"


def test_an_old_record_with_no_value_history_still_reverts_and_the_api_lists_an_empty_history() -> None:
    eid = create()["id"]
    old = {"field_id": "category:scope1:process", "suggestion": None, "history": [],
           "decision": {"status": "edited", "value": "Yes", "by": {"name": "A", "login": "a"}, "at": "2026-11-01T10:00:00.000Z"}}
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "SELECT org_id, id, 'methodology', 'category:scope1:process', $2::jsonb FROM engagements WHERE id = $1::uuid",
        eid, json.dumps(old)))
    assert record(eid, "category:scope1:process")["value_history"] == []
    back = act(eid, "category:scope1:process", "revert").json()
    assert back["decision"]["status"] == "pending" and back["decision"]["value"] is None


def test_an_emission_factor_row_names_the_source_each_scope_calculates_with() -> None:
    """BE-11e: the company's words stay readable; the row may also hold a structured ``source_id``; the scope's
    source reaches the Methodology GET and the recalculation, and with no confirmed row it is Hub 2025."""

    eid = create()["id"]
    assert review(eid).json()["ef_sources"]["s1"]["flag"] == "no_decision"
    factor = next(c for c in review(eid).json()["catalog"] if c["field_id"] == "gwp")  # a catalog is always listed
    assert factor
    row = add_row(eid, "factor:scope1").json()["field"]["field_id"]
    parts = next(c for c in review(eid).json()["catalog"] if c["field_id"] == row)["parts"]
    assert [p["key"] for p in parts] == ["database", "source_id"] and parts[1]["optional"] is True  # no Year column
    assert parts[1]["allowed"] == list(__import__("backend.app.services.ef_source", fromlist=["x"]).OFFERED_IDS)
    words = {"database": "U.S. EPA GHG Emission Factors Hub 2024"}
    assert act(eid, row, "edit", {"value": words}).status_code == 200
    assert review(eid).json()["ef_sources"]["s1"]["flag"] == "no_decision"  # waiting for Accept: the default applies
    assert act(eid, row, "accept").status_code == 200
    found = review(eid).json()["ef_sources"]["s1"]
    assert found["source_id"] == "epa_ghg_hub_2024" and found["origin"] == "methodology" and found["text"]
    assert record(eid, row)["decision"]["value"] == words  # the free text is exactly as the reviewer left it
    structured = {**words, "source_id": "epa_40cfr98_subpart_c"}
    assert act(eid, row, "edit", {"value": structured}).status_code == 200
    assert act(eid, row, "accept").status_code == 200
    assert review(eid).json()["ef_sources"]["s1"]["source_id"] == "epa_40cfr98_subpart_c"
    assert record(eid, row)["decision"]["value"] == structured
    refused = act(eid, row, "edit", {"value": {**words, "source_id": "ipcc_2006"}})
    assert refused.status_code == 422 and "source" in refused.json()["detail"]
    assert act(eid, row, "edit", {"value": {**words, "source_id": None}}).status_code == 200  # blank: the words map
    assert act(eid, row, "accept").status_code == 200
    assert review(eid).json()["ef_sources"]["s1"]["source_id"] == "epa_ghg_hub_2024"
    recalculation = call("GET", f"{BASE}/{eid}/recalculation", "a_member").json()
    assert recalculation["ef_sources"]["scopes"]["s1"]["source_id"] == "epa_ghg_hub_2024"
    assert recalculation["ef_sources"]["scopes"]["s2"]["flag"] == "no_decision"
