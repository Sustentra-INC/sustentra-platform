"""The reviewer's mapping of a facility to a consolidation entity (BE-11b, migration 0042) through the real app and
Postgres: add-only rows, the audit trail, org isolation, validation, and the mapping reaching the basis the
recalculation reads. The migration up and down is exercised by CI's upgrade -> downgrade -> upgrade step.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user); skipped locally without them.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import pytest

from backend.app.services import consolidation_mapping
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_MEMBER,
    BASE,
    ORG_A,
    _admin,
    _as_app,
    asyncpg,
    call,
    create,
    pytestmark,
    seeded,
)

SETUP = {"facilities": [{"facilityId": "F1", "name": "Kent Cannery"},
                        {"facilityId": "F2", "name": "Kent Plant", "sharePct": 100}],
         "assuranceLevel": "Limited"}


def seed_methodology(eid: str, approach: str = "Equity Share") -> None:
    def row(key: str, value: Any) -> str:
        return json.dumps({"decision": {"status": "accepted", "value": value}})

    items = {"consolidation_approach": approach,
             "entity:aa11": {"name": "Cannery Co", "facilities": ["Kent Cannery, WA"], "equity_share_pct": 50.0,
                             "financial_control": None, "included": None},
             "entity:bb22": {"name": "Plant Co", "facilities": ["Kent Plant"], "equity_share_pct": 100.0,
                             "financial_control": None, "included": None}}
    for key, value in items.items():
        asyncio.run(_admin("INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
                           "SELECT org_id, id, 'methodology', $2, CAST($3 AS jsonb) FROM engagements WHERE id = $1::uuid",
                           eid, key, row(key, value)))


def url(eid: str, tail: str = "") -> str:
    return f"{BASE}/{eid}/consolidation-mapping{tail}"


def rows() -> list[Any]:
    return asyncio.run(_admin("SELECT item_key, payload FROM workpaper_items WHERE kind = 'consolidation_map' "
                              "ORDER BY created_at, item_key"))


def test_the_listing_reads_each_facilitys_entered_share_and_a_mapping_carries_its_entitys_equity() -> None:
    """PRO-20: under Equity Share a facility's share is the one entered on its row; with none entered, the equity % of
    the entity it is mapped to carries over (read time), else it has no share."""

    eid = create(settings=SETUP)["id"]
    assert call("GET", url(eid), "a_member").json()["approach"] is None  # nothing confirmed yet
    seed_methodology(eid)
    listing = call("GET", url(eid), "a_member").json()
    by_id = {f["facility_id"]: f for f in listing["facilities"]}
    assert listing["approach"] == "Equity Share"
    assert by_id["F2"]["state"] == "facility_share" and by_id["F2"]["share_pct"] == 100.0
    assert by_id["F1"]["state"] == "unmapped" and by_id["F1"]["share_pct"] is None  # no share entered on its row
    assert by_id["F1"]["reason"] == "facility_has_no_share" and by_id["F1"]["candidates"] == []

    done = call("PUT", url(eid, "/F1"), "a_member", {"entity_field": "entity:aa11"})
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "facility_share" and done.json()["share_pct"] == 50.0 and done.json()["seq"] == 1
    again = {f["facility_id"]: f for f in call("GET", url(eid), "a_member").json()["facilities"]}
    assert again["F1"]["state"] == "facility_share" and again["F1"]["share_pct"] == 50.0


def test_under_a_control_approach_every_facility_is_100_with_no_entity() -> None:
    eid = create(settings=SETUP)["id"]
    seed_methodology(eid, "Operational Control")
    listing = {f["facility_id"]: f for f in call("GET", url(eid), "a_member").json()["facilities"]}
    assert {k: (v["state"], v["share_pct"]) for k, v in listing.items()} == {
        "F1": ("facility_share", 100.0), "F2": ("facility_share", 100.0)}


def test_each_decision_is_a_new_row_is_audited_and_the_latest_wins() -> None:
    eid = create(settings=SETUP)["id"]
    seed_methodology(eid)
    assert call("PUT", url(eid, "/F1"), "a_member", {"entity_field": "entity:aa11"}).json()["seq"] == 1
    assert call("PUT", url(eid, "/F1"), "a_admin", {"entity_field": "entity:bb22"}).json()["seq"] == 2
    taken_back = call("PUT", url(eid, "/F1"), "a_member", {"entity_field": None})
    assert taken_back.json()["seq"] == 3 and taken_back.json()["state"] == "unmapped"
    stored = [json.loads(r["payload"]) for r in rows()]
    assert [(p["seq"], p["entity_field"]) for p in stored] == [(1, "entity:aa11"), (2, "entity:bb22"), (3, None)]
    events = asyncio.run(_admin("SELECT actor_user_id, target_id, metadata::text AS m FROM audit_logs "
                                "WHERE event_type = 'consolidation_mapping_decision' ORDER BY created_at, id"))
    assert len(events) == 3 and all(e["target_id"] == eid for e in events) and events[0]["actor_user_id"] == A_MEMBER
    assert json.loads(events[1]["m"])["entity_field"] == "entity:bb22"


def test_the_rows_are_add_only_for_every_role() -> None:
    eid = create(settings=SETUP)["id"]
    seed_methodology(eid)
    call("PUT", url(eid, "/F1"), "a_member", {"entity_field": "entity:aa11"})
    denied = asyncpg.exceptions.InsufficientPrivilegeError
    with pytest.raises(denied, match="add-only"):
        asyncio.run(_as_app(ORG_A, "UPDATE workpaper_items SET payload = '{}' WHERE kind = 'consolidation_map'"))
    with pytest.raises(denied, match="add-only"):
        asyncio.run(_admin("DELETE FROM workpaper_items WHERE kind = 'consolidation_map'"))
    assert len(rows()) == 1
    # the generic endpoint never writes this kind
    assert call("PUT", f"{BASE}/{eid}/workpaper-items/consolidation_map/x", "a_member", {"payload": {}}).status_code == 422


def test_refusals_have_codes_and_store_nothing() -> None:
    eid = create(settings=SETUP)["id"]
    no_approach = call("PUT", url(eid, "/F1"), "a_member", {"entity_field": "entity:aa11"})
    assert no_approach.status_code == 409 and no_approach.json()["detail"] == "no_approach_confirmed"
    seed_methodology(eid)
    assert call("PUT", url(eid, "/NOPE"), "a_member", {"entity_field": "entity:aa11"}).json()["detail"] == (
        "unknown_facility")
    assert call("PUT", url(eid, "/F1"), "a_member", {"entity_field": "entity:zz99"}).status_code == 422
    assert call("PUT", url(eid, "/F1"), "a_member", {"entity_field": "x" * 500}).status_code == 422
    assert call("PUT", url(eid, "/F1"), "a_member", {"entity_field": "entity:aa11", "extra": 1}).status_code == 422
    assert call("PUT", url(eid, "/F1"), "a_member", {"entity_field": None}).json()["detail"] == "nothing_to_change"
    call("PUT", url(eid, "/F1"), "a_member", {"entity_field": "entity:aa11"})
    assert call("PUT", url(eid, "/F1"), "a_member", {"entity_field": "entity:aa11"}).json()["detail"] == (
        "nothing_to_change")  # a double submit
    assert len(rows()) == 1


def test_another_orgs_engagement_is_404_and_a_signed_out_caller_401() -> None:
    eid = create(settings=SETUP)["id"]
    seed_methodology(eid)
    assert call("GET", url(eid), "b_member").status_code == 404
    assert call("PUT", url(eid, "/F1"), "b_member", {"entity_field": "entity:aa11"}).status_code == 404
    assert call("GET", url(eid), None).status_code == 401
    assert rows() == []


def test_the_service_reads_only_the_latest_event_of_each_facility() -> None:
    eid = create(settings=SETUP)["id"]
    seed_methodology(eid)
    call("PUT", url(eid, "/F1"), "a_member", {"entity_field": "entity:aa11"})
    call("PUT", url(eid, "/F2"), "a_member", {"entity_field": "entity:aa11"})
    call("PUT", url(eid, "/F2"), "a_member", {"entity_field": None})
    assert consolidation_mapping.item_key("F1", 1) != consolidation_mapping.item_key("F1", 2)
    listing = {f["facility_id"]: f["state"] for f in call("GET", url(eid), "a_member").json()["facilities"]}
    assert listing == {"F1": "facility_share", "F2": "facility_share"}  # F1 carries its mapped entity's 50%


# --- an engagement with no Methodology at all (the e2e core path) -------------------------------------------------------
def test_an_engagement_with_no_methodology_reads_its_engagement_tree_and_recalculation_in_full() -> None:
    """Facility added in Setup, a natural gas bill filed on its line, no Methodology answers: every read is 200 and the
    line is there, counted in full (no consolidation approach accepted yet), labelled as the default."""

    from backend.app.services import evidence_cache
    from backend.tests.db import _evidence_scale as scale

    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    engagement = scale.seed(os.environ["TEST_DATABASE_URL"], 60)
    with scale.wired_app(os.environ["TEST_APP_DATABASE_URL"]) as get:
        base = f"/api/v1/engagements/{engagement}"
        got = get(base, scale.TOKEN)
        assert got.status_code == 200, got.text[:300]
        tree = get(f"{base}/evidence-tree", scale.TOKEN)
        assert tree.status_code == 200, tree.text[:300]
        recalculation = get(f"{base}/recalculation", scale.TOKEN)
        assert recalculation.status_code == 200, recalculation.text[:300]
    body = recalculation.json()
    line = next(ln for ln in body["calculation_lines"] if ln["key"] == scale.GAS_LINE)
    assert line["consolidated_share_pct"] == 100.0 and line["consolidated_share_source"]["kind"] == "default"
    assert line["share_unmapped"] is False and body["consolidation_approach"] is None
    assert not [i for i in body["needs_input"] if str(i["kind"]).startswith(("consolidated_share", "moved_"))]
