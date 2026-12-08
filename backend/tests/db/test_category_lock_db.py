# ruff: noqa: F811
"""BE-14: the emission category lock through the real app and Postgres (setting, trees, placements, line decisions).

Needs TEST_DATABASE_URL and TEST_APP_DATABASE_URL. Value review and accept-all are in tests/api/test_category_lock_api.py,
the totals in tests/services/test_category_lock.py.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest

from backend.tests.db.test_engagements import A_ADMIN, A_MEMBER, B_MEMBER, BASE, ORG_A, _admin, call, pytestmark  # noqa: F401
from backend.tests.db.test_evidence_actions import (  # noqa: F401 - fixtures and helpers
    GAS_KENT,
    KENT,
    add_gas,
    make_engagement,
    move,
    path,
    seeded,
    store,
    tree_lines,
)
from backend.tests.services.test_engagement_recalculation_service import FakeStore

ALL = ["stationary", "mobile", "fugitive", "process", "purchased_energy", "contractual", "biogenic"]
UNASSIGNED = "supporting:unassigned"


def patch(engagement_id: str, enabled: Any, token: str = "a_member", **settings: Any) -> Any:
    return call("PATCH", f"{BASE}/{engagement_id}", token, {"settings": {"facilities": [KENT],
                                                                         "enabledCategories": enabled, **settings}})


def enable(engagement_id: str, keys: list[str], token: str = "a_member") -> None:
    response = patch(engagement_id, keys, token)
    assert response.status_code == 200, response.text


def category_nodes(engagement_id: str, token: str = "a_member") -> dict[str, dict]:
    tree = call("GET", path(engagement_id, "evidence-tree"), token).json()
    return {c["category"]: c for s in tree["blocks"]["supporting"]["scopes"] for c in s["categories"]}


def audit(engagement_id: str) -> list[dict]:
    rows = asyncio.run(_admin(
        "SELECT metadata FROM audit_logs WHERE target_type = 'engagement' AND target_id = $1 "
        "AND event_type = 'engagement_updated' ORDER BY created_at, id", engagement_id))
    return [json.loads(r["metadata"]) if isinstance(r["metadata"], str) else r["metadata"] for r in rows]


# --- the setting -----------------------------------------------------------------------------------
def test_an_engagement_that_never_set_it_has_every_category_enabled(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    got = call("GET", f"{BASE}/{engagement_id}").json()
    assert got["enabledCategories"] is None
    assert [c["key"] for c in got["categories"]] == ALL and all(c["enabled"] for c in got["categories"])
    assert got["categories"][0] == {"key": "stationary", "label": "Stationary combustion", "enabled": True}
    assert "enabledCategories" not in got["settings"]
    nodes = category_nodes(engagement_id)
    assert set(nodes) == set(ALL) and all(n["locked"] is False for n in nodes.values())
    assert all(line["locked"] is False for line in call("GET", path(engagement_id, "evidence-tree")).json()["lines"])
    listed = call("GET", BASE).json()["items"][0]
    assert listed["enabledCategories"] is None and len(listed["categories"]) == 7  # the list says it too


def test_a_writer_locks_categories_and_every_surface_says_so(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    add_gas(store, "D0", engagement_id)
    saved = patch(engagement_id, ["mobile", "stationary"])
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["enabledCategories"] == ["stationary", "mobile"]  # the tree's order, no repeats
    assert body["settings"]["enabledCategories"] == ["stationary", "mobile"]
    assert {c["key"]: c["enabled"] for c in body["categories"]} == {k: k in ("stationary", "mobile") for k in ALL}
    assert call("GET", f"{BASE}/{engagement_id}").json()["enabledCategories"] == ["stationary", "mobile"]
    # Evidence tree: category nodes and lines
    nodes = category_nodes(engagement_id)
    assert {k: n["locked"] for k, n in nodes.items()} == {k: k not in ("stationary", "mobile") for k in ALL}
    # Requests trees: documents tab and verification tab
    for tab, prefix in (("documents", ""), ("verification", "verification:")):
        tree = call("GET", path(engagement_id, f"requests/tree?tab={tab}")).json()
        found = {n["key"]: n["locked"] for s in tree["nodes"] for n in s["children"] if "locked" in n}
        assert found == {f"{prefix}{k}": k not in ("stationary", "mobile") for k in ALL}
    # the audit event names the key, never the value
    last = audit(engagement_id)[-1]
    assert "enabledCategories" in last["changedKeys"] and "mobile" not in json.dumps(last)


def test_saving_the_page_back_unchanged_keeps_the_lock_and_null_unlocks(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    enable(engagement_id, ["stationary"])
    got = call("GET", f"{BASE}/{engagement_id}").json()["settings"]
    logged = len(audit(engagement_id))
    again = call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"settings": got})  # what the autosave does
    assert again.status_code == 200 and again.json()["enabledCategories"] == ["stationary"]
    assert len(audit(engagement_id)) == logged  # B-7: a save that changes nothing writes no event
    cleared = patch(engagement_id, None)
    assert cleared.status_code == 200 and cleared.json()["enabledCategories"] is None
    assert "enabledCategories" in audit(engagement_id)[-1]["changedKeys"]
    assert all(c["enabled"] for c in cleared.json()["categories"])


def test_a_save_that_omits_the_key_keeps_the_lock_and_only_null_clears_it(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    enable(engagement_id, ["stationary"])
    omitted = call("PATCH", f"{BASE}/{engagement_id}", "a_member",
                   {"settings": {"facilities": [KENT], "assuranceLevel": "Limited"}})  # an old Setup autosave
    assert omitted.status_code == 200
    assert omitted.json()["enabledCategories"] == ["stationary"]
    assert call("GET", f"{BASE}/{engagement_id}").json()["enabledCategories"] == ["stationary"]
    assert "enabledCategories" not in audit(engagement_id)[-1]["changedKeys"]
    cleared = patch(engagement_id, None)
    assert cleared.json()["enabledCategories"] is None
    again = call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"settings": {"facilities": [KENT]}})
    assert again.json()["enabledCategories"] is None  # nothing stored, nothing to keep


def test_org_admin_can_change_the_list_at_any_time(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    for keys in (["stationary"], ["stationary", "purchased_energy"], ALL, ["biogenic"]):
        response = patch(engagement_id, keys, "a_admin")
        assert response.status_code == 200, response.text
        # all seven keys are the same as no lock: stored (and returned) as null, so the sign-off hash is stable
        assert response.json()["enabledCategories"] == (None if keys == ALL else [k for k in ALL if k in keys])
        if keys == ALL:
            assert all(c["enabled"] for c in response.json()["categories"])


@pytest.mark.parametrize("value,code", [
    ([], "no_category_enabled"),
    (["stationary", "nope"], "unknown_category"),
    (["Stationary"], "unknown_category"),
    (["x" * 100_000], "unknown_category"),
    (["燃料"], "unknown_category"),
    ("stationary", "invalid_enabled_categories"),
    ({"stationary": True}, "invalid_enabled_categories"),
    (["stationary", None], "invalid_enabled_categories"),
    (["stationary"] * 9999, "invalid_enabled_categories"),
])
def test_validation_codes(store: FakeStore, value: Any, code: str) -> None:
    engagement_id = make_engagement(store)
    enable(engagement_id, ["stationary"])
    response = patch(engagement_id, value)
    assert response.status_code == 422 and response.json()["detail"] == code
    assert call("GET", f"{BASE}/{engagement_id}").json()["enabledCategories"] == ["stationary"]  # nothing changed
    created = call("POST", BASE, "a_member", {"name": "N", "settings": {"enabledCategories": value}})
    assert created.status_code == 422 and created.json()["detail"] == code


def test_it_can_be_set_when_the_engagement_is_created(store: FakeStore) -> None:
    created = call("POST", BASE, "a_member", {"name": "ECG trial", "settings": {"enabledCategories": ["stationary"]}})
    assert created.status_code == 201 and created.json()["enabledCategories"] == ["stationary"]


def test_another_org_and_an_unassigned_member_get_404(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    assert patch(engagement_id, ["stationary"], "b_member").status_code == 404
    assert call("GET", f"{BASE}/{engagement_id}", "b_member").status_code == 404
    assert call("GET", path(engagement_id, "evidence-tree"), "b_member").status_code == 404
    assert call("GET", path(engagement_id, "requests/tree?tab=documents"), "b_member").status_code == 404
    decide = call("POST", path(engagement_id, "calculation-lines/s1:mobile:diesel:vg-1/choices/x"), "b_member",
                  {"action": "accept"})
    assert decide.status_code == 404
    assert call("GET", f"{BASE}/{engagement_id}").json()["enabledCategories"] is None  # untouched
    assert patch(str(uuid.uuid4()), ["stationary"]).status_code == 404
    assert patch("not-an-id", ["stationary"]).status_code == 404


def test_a_provider_admin_cannot_write_it(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    assert patch(engagement_id, ["stationary"], "provider").status_code == 403


def test_an_archived_engagement_still_reads_its_lock(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    assert call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"status": "archived"}).status_code == 200
    got = call("GET", f"{BASE}/{engagement_id}").json()
    assert got["enabledCategories"] is None  # reading still works on an archived engagement


# --- what a lock refuses ---------------------------------------------------------------------------
def test_placing_a_document_into_a_locked_categorys_line_is_409(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    mobile_line = {"category": "mobile", "level2_label": "Diesel", "anchor_kind": "company", "anchor_id": "company",
                   "label": "Fleet"}
    from backend.tests.db.test_evidence_actions import create_line

    created = create_line(engagement_id, **{**mobile_line, "anchor_kind": "facility", "anchor_id": "F1"})
    assert created.status_code == 201, created.text
    line_key = created.json()["line"]["key"]
    assert tree_lines(engagement_id)[GAS_KENT] == ["D0"]
    enable(engagement_id, ["stationary"])  # mobile is now locked
    refused = move(engagement_id, "D0", GAS_KENT, line_key)
    assert refused.status_code == 409 and refused.json()["detail"] == "category_locked"
    assert tree_lines(engagement_id)[GAS_KENT] == ["D0"]  # nothing moved
    # an enabled category's line, Unassigned, and a locked category's General all still take it
    assert move(engagement_id, "D0", GAS_KENT, UNASSIGNED).status_code == 200
    assert move(engagement_id, "D0", UNASSIGNED, GAS_KENT).status_code == 200
    assert move(engagement_id, "D0", GAS_KENT, "mobile:general").status_code == 200
    # a document already in a locked category can be moved out of it
    assert move(engagement_id, "D0", "mobile:general", GAS_KENT).status_code == 200
    # unlocking brings the line back
    enable(engagement_id, ["stationary", "mobile"])
    assert move(engagement_id, "D0", GAS_KENT, line_key).status_code == 200


def test_the_lock_is_not_in_the_way_without_the_setting(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    assert move(engagement_id, "D0", GAS_KENT, "mobile:general").status_code == 200
    assert move(engagement_id, "D0", "mobile:general", UNASSIGNED).status_code == 200


def test_a_line_decision_in_a_locked_category_is_409_and_writes_nothing(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    enable(engagement_id, ["mobile"])  # stationary is locked
    base = path(engagement_id, f"calculation-lines/{GAS_KENT}")
    for tail, body in (("choices/any", {"action": "accept"}),
                       ("inputs/fuel/recomputed", {"action": "accept"}),
                       ("inputs/fuel/company", {"action": "reject", "reason": "no"})):
        response = call("POST", f"{base}/{tail}", "a_member", body)
        assert response.status_code == 409 and response.json()["detail"] == "category_locked", tail
    assert asyncio.run(_admin("SELECT count(*) AS n FROM workpaper_items WHERE kind = 'calc_line'"))[0]["n"] == 0
    assert asyncio.run(_admin("SELECT count(*) AS n FROM audit_logs WHERE event_type = 'calc_line_decision'"))[0]["n"] == 0
    # reading the decisions stays allowed
    assert call("GET", path(engagement_id, "calculation-lines/decisions")).status_code == 200
    # an enabled category's line is not refused for the lock (it may be refused for its own reasons: not 409 category_locked)
    response = call("POST", path(engagement_id, "calculation-lines/s1:mobile:diesel:vg-1/choices/any"), "a_member",
                    {"action": "accept"})
    assert response.json().get("detail") != "category_locked"


def test_a_malformed_line_key_is_still_422_and_an_unknown_category_is_not_a_lock(store: FakeStore) -> None:
    engagement_id = make_engagement(store)
    enable(engagement_id, ["stationary"])
    bad = call("POST", path(engagement_id, "calculation-lines/bad key!/choices/x"), "a_member", {"action": "accept"})
    assert bad.status_code == 422
    other = call("POST", path(engagement_id, "calculation-lines/s1:nope:x:y/choices/x"), "a_member",
                 {"action": "accept"})
    assert other.json().get("detail") != "category_locked"
