"""BE-12: the engagement activity log through the real app and Postgres RLS: the feed, its sentences, pagination,
filters, the CSV, isolation, hostile data, what must never leak, and the generated engagement_id column.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event

from backend.app.api import documents as documents_api
from backend.app.core import db as core_db
from backend.app.core.security_primitives import hash_token
from backend.app.services import activity_log as log
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_ADMIN,
    A_MEMBER,
    APP_URL,
    BASE,
    B_MEMBER,
    ORG_A,
    PROVIDER,
    _admin,
    asyncpg,
    call,
    create,
    pytestmark,
    seeded,
)

T0 = datetime(2030, 8, 20, 12, 0, tzinfo=UTC)
SECRETS = ("4242.5 kWh", "the reviewer note text", "comment body text", "claude-opus-4", "because of the reason")


@pytest.fixture(autouse=True)
def names(seeded: None) -> None:  # noqa: F811
    asyncio.run(_admin("UPDATE users SET full_name = 'Claire Quinn' WHERE id = $1", A_MEMBER))


@pytest.fixture
def documents(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    store: dict[str, dict[str, Any]] = {}

    class Stub:
        def list_documents(self, engagement_id: str) -> list[dict[str, Any]]:
            return [d for d in store.values() if d["engagement_id"] == engagement_id]

    monkeypatch.setattr(documents_api, "current_upload_service", lambda: Stub())
    return store


def put_document(store: dict[str, dict[str, Any]], engagement_id: str, name: str) -> str:
    ident = f"doc-{uuid.uuid4().hex[:8]}"
    store[ident] = {"document_id": ident, "engagement_id": engagement_id, "file_name": name}
    return ident


def ev(engagement_id: str, event_type: str, meta: dict[str, Any] | None = None, *, actor: uuid.UUID | None = A_MEMBER,
       role: str | None = "org_member", at: datetime = T0, org: uuid.UUID = ORG_A, target: str | None = None,
       target_type: str | None = "engagement") -> None:
    asyncio.run(_admin(
        "INSERT INTO audit_logs (org_id, actor_user_id, actor_role, event_type, target_type, target_id, metadata, "
        "created_at) VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8)",
        org, actor, role, event_type, target_type, target if target is not None else engagement_id,
        json.dumps(meta or {}), at))


def feed(engagement_id: str, query: str = "", token: str = "a_member") -> Any:
    return call("GET", f"{BASE}/{engagement_id}/activity{query}", token)


def items(engagement_id: str, query: str = "", token: str = "a_member") -> list[dict[str, Any]]:
    response = feed(engagement_id, query, token)
    assert response.status_code == 200, response.text
    return response.json()["items"]


# --- the feed and its sentences ----------------------------------------------------

def test_the_feed_is_newest_first_with_plain_english_items(documents: dict[str, dict[str, Any]]) -> None:
    eng = create()["id"]
    doc = put_document(documents, eng, "modesto_gas_aug_2025.pdf")
    ev(eng, "review_values_bulk_accepted", {"document_id": doc, "engagement_id": eng, "count": 14}, at=T0)
    ev(eng, "document_uploaded", {"document_id": doc}, at=T0 - timedelta(hours=1))
    ev(eng, "evidence_line_created", {"line_key": "s1:stationary:diesel:company", "label": "Diesel generators"},
       at=T0 + timedelta(hours=1))
    got = items(eng)
    assert [i["event_type"] for i in got][:3] == ["evidence_line_created", "review_values_bulk_accepted",
                                                  "document_uploaded"]
    # written by the real create: the engagement, and its creator joining it as a member (same instant)
    assert {got[-1]["event_type"], got[-2]["event_type"]} == {"engagement_created", "engagement_member_added"}
    bulk = got[1]
    assert bulk["summary"] == "Claire Q. accepted 14 values on modesto_gas_aug_2025.pdf"
    assert bulk["label"] == "Values accepted in bulk"
    assert bulk["actor"] == {"name": "Claire Quinn", "initials": "CQ", "role": "org_member", "kind": "team",
                              "user_id": str(A_MEMBER)}
    assert bulk["target"] == {"type": "document", "id": doc, "name": "modesto_gas_aug_2025.pdf"}
    assert set(bulk) == {"id", "at", "actor", "event_type", "label", "target", "summary"}
    assert bulk["at"].startswith("2030-08-20T12:00:00")
    assert got[0]["summary"] == "Claire Q. added the evidence line 'Diesel generators'"
    created = next(i for i in got if i["event_type"] == "engagement_created")
    assert created["target"]["type"] == "engagement" and created["target"]["name"] == "FY2024 GHG verification"


def test_only_what_the_same_undo_wrote_is_folded_into_its_line(documents: dict[str, dict[str, Any]]) -> None:
    """Events as already stored: nothing marks them but the transaction time, request, actor and document."""

    eng = create()["id"]
    doc, other = put_document(documents, eng, "ticket.pdf"), put_document(documents, eng, "other.pdf")
    removed = {"field_name": "activity_quantity", "document_id": doc}
    ev(eng, "document_record_accept_undone", {"document_id": doc})
    ev(eng, "review_value_removed", removed)  # the Undo's own: folded
    ev(eng, "review_value_removed", {**removed, "document_id": other})  # another document
    ev(eng, "review_value_removed", removed, actor=A_ADMIN, role="org_admin")  # another person
    ev(eng, "review_value_removed", removed, at=T0 + timedelta(microseconds=1))  # only a close time
    ev(eng, "review_value_edited", removed)  # not a removal
    ids = [i["id"] for i in items(eng) if i["event_type"] == "review_value_removed"]
    assert len(ids) == 3


def test_a_deleted_document_is_shown_as_deleted(documents: dict[str, dict[str, Any]]) -> None:
    eng = create()["id"]
    ev(eng, "review_values_bulk_accepted", {"document_id": "gone-1", "engagement_id": eng, "count": 1})
    ev(eng, "review_value_accepted", {"document_id": "gone-1", "field_name": "total_kwh"}, at=T0 - timedelta(minutes=1))
    got = [i for i in items(eng) if i["event_type"] != "engagement_created"]
    assert got[0]["summary"] == "Claire Q. accepted 1 value on (deleted)"
    assert got[0]["target"] == {"type": "document", "id": "gone-1", "name": "(deleted)"}
    assert got[1]["summary"] == "Claire Q. accepted total kwh on (deleted)"


def test_requests_fields_lines_comments_and_setup_are_named(documents: dict[str, dict[str, Any]]) -> None:
    eng = create()["id"]
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by) "
        "VALUES ($1, $2::uuid, 'ask', 'ask-1', $3::jsonb, $4, $4)", ORG_A, eng,
        json.dumps({"id": "ask-1", "whatIsNeeded": "the reviewer note text",
                    "source": {"itemLabel": "Kent Cannery electricity Aug 2025"}}), A_MEMBER))
    ev(eng, "request_resolved", {"ask_id": "ask-1", "request_number": 2}, at=T0)
    ev(eng, "request_withdrawn", {"ask_id": "ask-gone"}, at=T0 - timedelta(minutes=1))
    ev(eng, "methodology_decision", {"field_id": "boundary:approach", "action": "accept", "status": "accepted"},
       at=T0 - timedelta(minutes=2))
    ev(eng, "calc_line_decision", {"line_key": "s1:stationary:natural-gas:fac-kc01", "target": "line", "id": "x",
                                   "action": "reject", "status": "rejected"}, at=T0 - timedelta(minutes=3))
    ev(eng, "comment_added", {"engagement_id": eng, "comment_id": "c1", "target_type": "calc_line",
                              "target_key": "s1:stationary:natural-gas:fac-kc01"},
       target_type="engagement_comment", target="c1", at=T0 - timedelta(minutes=4))
    ev(eng, "engagement_updated", {"fields": ["settings"], "changedKeys": ["assuranceLevel", "facilities"]},
       at=T0 - timedelta(minutes=5))
    ev(eng, "workpaper_exported", {"format": "xlsx", "copy_id": "copy-1", "sha256": "ab"}, at=T0 - timedelta(minutes=6))
    got = {i["event_type"]: i for i in items(eng)}
    assert got["request_resolved"]["summary"] == "Claire Q. closed the request for 'Kent Cannery electricity Aug 2025'"
    assert got["request_resolved"]["target"] == {"type": "request", "id": "ask-1",
                                                 "name": "Kent Cannery electricity Aug 2025"}
    assert got["request_withdrawn"]["summary"] == "Claire Q. withdrew (deleted)"
    assert got["request_withdrawn"]["target"]["name"] == "(deleted)"
    assert got["methodology_decision"]["summary"].startswith("Claire Q. accepted ")
    assert got["methodology_decision"]["summary"].endswith(" in Methodology")
    assert got["calc_line_decision"]["summary"] == "Claire Q. rejected Natural gas"
    assert got["comment_added"]["summary"] == "Claire Q. added a comment on Natural gas"
    assert got["comment_added"]["target"]["type"] == "calc_line"
    assert got["engagement_updated"]["summary"] == "Claire Q. changed Setup: assurance level, and the facilities in Methodology review"
    assert got["workpaper_exported"]["target"] == {"type": "workpaper", "id": "copy-1"}


def test_a_note_on_a_request_is_named_by_the_request_and_found_by_the_request_filter() -> None:
    eng = create()["id"]
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by) "
        "VALUES ($1, $2::uuid, 'ask', 'ask-1', $3::jsonb, $4, $4)", ORG_A, eng,
        json.dumps({"id": "ask-1", "source": {"itemLabel": "Kent Cannery electricity Aug 2025"}}), A_MEMBER))
    for key, minutes in (("ask-1", 0), ("ask-gone", 1)):
        ev(eng, "comment_added", {"engagement_id": eng, "comment_id": "c" + key, "target_type": "request",
                                  "target_key": key}, target_type="engagement_comment", target="c" + key,
           at=T0 - timedelta(minutes=minutes))
    ev(eng, "comment_added", {"engagement_id": eng, "comment_id": "cx", "target_type": "calc_line",
                              "target_key": "s1:stationary:natural-gas:fac-kc01"},
       target_type="engagement_comment", target="cx", at=T0 - timedelta(minutes=2))
    found = items(eng, "?target_type=request")
    assert [i["summary"] for i in found] == [
        "Claire Q. added a comment on the request for 'Kent Cannery electricity Aug 2025'",
        "Claire Q. added a comment on (deleted)"]
    assert found[0]["target"] == {"type": "request", "id": "ask-1", "name": "Kent Cannery electricity Aug 2025"}
    one = items(eng, "?target_type=request&target_id=ask-1")
    assert [i["target"]["id"] for i in one] == ["ask-1"]


def test_automatic_events_name_sustentras_ai_never_a_model() -> None:
    eng = create()["id"]
    ev(eng, "methodology_prefill", {"outcome": "ok", "suggested": 7, "documents": 3, "cost_usd": 0.4,
                                    "automatic": True, "actor": "Sustentra's AI (automatic)",
                                    "model": "claude-opus-4"})
    ev(eng, "methodology_prefill", {"outcome": "ok", "suggested": 2}, at=T0 - timedelta(minutes=1))
    got = [i for i in items(eng) if i["event_type"] == "methodology_prefill"]
    assert got[0]["actor"] == {"name": "Sustentra's AI", "initials": "AI", "role": "system", "kind": "system",
                              "user_id": None}
    assert got[0]["summary"] == "Sustentra's AI suggested methodology answers automatically: 7 suggestions"
    assert got[1]["summary"] == "Claire Q. asked Sustentra's AI to suggest methodology answers: 2 suggestions"
    assert "claude" not in json.dumps(got).lower()


def test_nothing_secret_reaches_the_feed_or_the_csv(documents: dict[str, dict[str, Any]]) -> None:
    eng = create()["id"]
    doc = put_document(documents, eng, "bill.pdf")
    hostile = {"document_id": doc, "field_name": "total_kwh", "value": "4242.5 kWh", "reviewed_value": "4242.5 kWh",
               "note": "the reviewer note text", "reviewer_note": "the reviewer note text",
               "body": "comment body text", "reason": "because of the reason", "model": "claude-opus-4",
               "target_type": "document", "target_key": doc, "action": "accept", "kind": "ask",
               "line_key": "s1:x:y:z", "label": "claude-opus-4", "changedKeys": ["claude-opus-4"]}
    for kind in log.EVENT_LABELS:
        ev(eng, kind, hostile)
    page = feed(eng, "?limit=200")
    assert page.status_code == 200
    dump = page.text
    exported = call("GET", f"{BASE}/{eng}/activity/export.csv", "a_member").text
    for secret in SECRETS:
        if secret == "claude-opus-4":
            continue  # Setup key names and line labels are the reviewers' own words; see below
        assert secret not in dump and secret not in exported, secret
    # A model id is not rendered by any event except where it was written as a reviewer-chosen name.
    only_models = [i for i in page.json()["items"] if "claude" in json.dumps(i).lower()]
    assert only_models  # the probe does reach the events that print a reviewer's own name
    assert all(i["event_type"] in {"evidence_line_created", "evidence_line_deleted", "evidence_level2_deleted", "request_category_created",
                                   "request_category_deleted", "evidence_folder_created", "evidence_folder_deleted",
                                   "engagement_updated"} for i in only_models)


def test_an_unknown_future_event_still_shows_without_failing() -> None:
    eng = create()["id"]
    ev(eng, "something_new_happened", {"document_id": "d"})
    got = items(eng)[0]
    assert got["label"] == "Something new happened" and got["summary"] == "Claire Q. something new happened"


# --- scope -------------------------------------------------------------------------

def test_only_this_engagements_events_appear_and_events_without_one_do_not() -> None:
    one, two = create()["id"], create(name="Other job")["id"]
    ev(two, "evidence_folder_created", {"folder_id": "f2", "folder_name": "Two only"})
    ev(one, "evidence_folder_created", {"folder_id": "f1", "folder_name": "One only"})
    ev(one, "task_created", {"engagement_id": one}, target_type="task", target=str(uuid.uuid4()))
    ev(one, "login_success", {}, target_type=None, target="")  # no engagement
    got = {i["event_type"] for i in items(one)}
    assert {"evidence_folder_created", "task_created", "engagement_created"} <= got
    assert "login_success" not in got
    assert "Two only" not in json.dumps(items(one)) and "One only" not in json.dumps(items(two))


def test_another_org_a_missing_id_and_a_bad_id_are_404() -> None:
    eng = create()["id"]
    ev(eng, "evidence_folder_created", {"folder_name": "x"})
    for token in ("b_member",):
        assert feed(eng, token=token).json() == {"detail": "engagement_not_found"}
        assert call("GET", f"{BASE}/{eng}/activity/export.csv", token).status_code == 404
    assert feed(str(uuid.uuid4())).status_code == 404
    assert feed("not-a-uuid").json() == {"detail": "engagement_not_found"}
    assert feed(eng, token=None).status_code == 401
    assert feed(eng, token="provider").status_code == 200  # support may read


def test_an_archived_engagement_keeps_its_log() -> None:
    eng = create()["id"]
    assert call("PATCH", f"{BASE}/{eng}", "a_member", {"status": "archived"}).status_code == 200
    got = items(eng)
    assert got[0]["event_type"] == "engagement_archived" and got[0]["summary"] == "Claire Q. archived the engagement"


def test_a_client_gets_404_without_touching_the_database() -> None:
    from backend.app.api.engagement_activity import activity_reader
    from backend.tests.api.conftest import make_user

    with pytest.raises(Exception) as caught:
        asyncio.run(activity_reader(make_user("client")))
    assert getattr(caught.value, "status_code", None) == 404
    assert getattr(caught.value, "detail", None) == "not_found"  # the client role's central denial
    assert asyncio.run(activity_reader(make_user("org_member"))).role == "org_member"


# --- pagination --------------------------------------------------------------------

def test_pages_walk_the_log_without_skipping_or_repeating_even_at_one_timestamp() -> None:
    eng = create()["id"]
    for n in range(7):
        ev(eng, "evidence_folder_created", {"folder_id": f"f{n}", "folder_name": f"F{n}"}, at=T0)
    for n in range(3):
        ev(eng, "evidence_folder_deleted", {"folder_id": f"g{n}", "folder_name": f"G{n}"}, at=T0 - timedelta(days=1))
    seen: list[str] = []
    cursor = ""
    pages = 0
    while True:
        page = feed(eng, f"?limit=3{cursor}").json()
        seen += [i["id"] for i in page["items"]]
        pages += 1
        if not page["next_cursor"]:
            break
        cursor = f"&cursor={page['next_cursor']}"
    assert pages == 4 and len(seen) == len(set(seen)) == 12  # 10 seeded + engagement_created + creator joined
    everything = [i["id"] for i in items(eng, "?limit=200")]
    assert seen == everything


def test_limit_is_clamped_to_200_and_zero_is_refused() -> None:
    eng = create()["id"]
    assert feed(eng, "?limit=100000").status_code == 200
    assert feed(eng, "?limit=0").json() == {"detail": "invalid_limit"}
    assert feed(eng, "?limit=-3").json() == {"detail": "invalid_limit"}
    assert feed(eng, "?limit=abc").status_code == 422


def test_a_cursor_is_refused_when_garbled_or_used_with_other_filters() -> None:
    eng = create()["id"]
    for n in range(4):
        ev(eng, "evidence_folder_created", {"folder_id": f"f{n}"}, at=T0 - timedelta(minutes=n))
    cursor = feed(eng, "?limit=2").json()["next_cursor"]
    assert cursor
    assert feed(eng, f"?cursor={cursor}&types=evidence_folder_created").json() == {"detail": "cursor_mismatch"}
    assert feed(eng, "?cursor=garbage!!").json() == {"detail": "invalid_cursor"}
    assert feed(eng, "?cursor=" + "A" * 600).status_code == 422  # over the length cap
    other = create(name="Other")["id"]
    assert feed(other, f"?cursor={cursor}").json() == {"detail": "cursor_mismatch"}


# --- filters -----------------------------------------------------------------------

def test_filters_by_type_user_and_dates(documents: dict[str, dict[str, Any]]) -> None:
    eng = create()["id"]
    ev(eng, "evidence_folder_created", {"folder_name": "A"}, at=T0)
    ev(eng, "evidence_folder_deleted", {"folder_name": "B"}, at=T0 + timedelta(days=1), actor=A_ADMIN, role="org_admin")
    ev(eng, "request_sent", {"count": 2}, at=T0 + timedelta(days=2))
    kinds = lambda q: [i["event_type"] for i in items(eng, q)  # noqa: E731
                       if i["event_type"] not in ("engagement_created", "engagement_member_added")]
    assert kinds("?types=request_sent") == ["request_sent"]
    assert sorted(kinds("?types=request_sent,evidence_folder_created")) == ["evidence_folder_created", "request_sent"]
    assert kinds(f"?user_id={A_ADMIN}") == ["evidence_folder_deleted"]
    assert kinds("?from=2030-08-21&to=2030-08-21") == ["evidence_folder_deleted"]  # a whole UTC day
    assert kinds("?from=2030-08-21") == ["request_sent", "evidence_folder_deleted"]
    assert kinds("?to=2030-08-20") == ["evidence_folder_created"]
    assert kinds("?from=2030-08-20T12:00:01Z&to=2030-08-23T00:00:00Z") == ["request_sent", "evidence_folder_deleted"]
    assert kinds("?types=nothing_like_this") == []
    assert kinds(f"?user_id={uuid.uuid4()}") == []


def test_filters_by_target(documents: dict[str, dict[str, Any]]) -> None:
    eng = create()["id"]
    doc = put_document(documents, eng, "a.pdf")
    other = put_document(documents, eng, "b.pdf")
    ev(eng, "document_uploaded", {"document_id": doc}, at=T0)
    ev(eng, "document_uploaded", {"document_id": other}, at=T0 - timedelta(minutes=1))
    ev(eng, "comment_added", {"engagement_id": eng, "target_type": "document", "target_key": doc},
       target_type="engagement_comment", target="c", at=T0 - timedelta(minutes=2))
    ev(eng, "methodology_decision", {"field_id": "boundary:approach", "action": "accept"}, at=T0 - timedelta(minutes=3))
    ev(eng, "request_category_created", {"key": "cat-1", "label": "Fuel bills"}, at=T0 - timedelta(minutes=4))
    ev(eng, "request_moved", {"ask_id": "a1", "from": "cat-1", "to": "cat-2"}, at=T0 - timedelta(minutes=5))

    def kinds(q: str) -> list[str]:
        return [i["event_type"] for i in items(eng, q)]

    assert kinds(f"?target_type=document&target_id={doc}") == ["document_uploaded", "comment_added"]
    assert kinds("?target_type=document") == ["document_uploaded", "document_uploaded", "comment_added"]
    assert kinds("?target_type=methodology_field&target_id=boundary:approach") == ["methodology_decision"]
    assert kinds("?target_type=category&target_id=cat-1") == ["request_category_created"]
    assert kinds("?target_type=request&target_id=a1") == ["request_moved"]
    assert kinds("?target_type=document&target_id=nope") == []
    only_engagement = kinds("?target_type=engagement")
    assert only_engagement == ["engagement_created"]
    # every item a target filter returns reports that target
    for i in items(eng, f"?target_type=document&target_id={doc}"):
        assert i["target"]["type"] == "document" and i["target"]["id"] == doc


def test_bad_filters_are_structured_422s() -> None:
    eng = create()["id"]
    bad = {
        "?user_id=nope": "invalid_user_id",
        "?from=yesterday": "invalid_date",
        "?to=2025-13-45": "invalid_date",
        "?from=2030-08-21&to=2030-08-01": "invalid_date_range",
        "?to=9999-12-31": "invalid_date",
        "?from=9999-12-31&to=9999-12-31": "invalid_date",
        "?to=9999-12-31T23:59:59-05:00": "invalid_date",
        "?from=0001-01-01T00:00:00%2B14:00": "invalid_date",
        "?target_type=spaceship": "invalid_target_type",
        "?target_id=x": "invalid_target_type",
        "?types=" + ",".join(f"t{n}" for n in range(60)): "invalid_types",
    }
    for query, code in bad.items():
        response = feed(eng, query)
        assert response.status_code == 422 and response.json() == {"detail": code}, query
    assert feed(eng, "?from=0001-01-01&to=9999-12-30").status_code == 200  # the widest range that is valid
    # hostile text is data, not SQL, and unicode is fine
    assert feed(eng, "?types=%27%3B%20DROP%20TABLE%20audit_logs%3B--").json()["items"] == []
    assert feed(eng, "?target_type=document&target_id=%E2%80%AE%F0%9F%92%A5%27").json()["items"] == []
    assert feed(eng, "?types=" + "x" * 3000).status_code == 422  # over the length cap


# --- unicode and huge names --------------------------------------------------------

def test_unicode_and_huge_names_are_safe(documents: dict[str, dict[str, Any]]) -> None:
    eng = create()["id"]
    doc = put_document(documents, eng, "Résumé 排放 \U0001F4A5 " + "x" * 2000 + ".pdf")
    ev(eng, "document_uploaded", {"document_id": doc})
    ev(eng, "evidence_line_created", {"label": "Ünïcode\n\tline " + "y" * 1000})
    got = items(eng)
    assert "排放" in got[1]["summary"] or "排放" in got[0]["summary"]
    line = next(i for i in got if i["event_type"] == "evidence_line_created")
    assert "\n" not in line["summary"] and len(line["summary"]) < 300


# --- the engagement_id column ------------------------------------------------------

def test_engagement_id_is_read_from_the_target_or_the_metadata_and_never_fails_an_insert() -> None:
    eng = str(uuid.uuid4())
    other = str(uuid.uuid4())

    def column(target_type: str | None, target_id: str | None, meta: dict[str, Any]) -> Any:
        ev(eng, "probe_event", meta, target_type=target_type, target=target_id if target_id is not None else "")
        row = asyncio.run(_admin("SELECT engagement_id::text AS e FROM audit_logs WHERE event_type = 'probe_event' "
                                 "ORDER BY created_at DESC, id DESC LIMIT 1"))
        asyncio.run(_admin("DELETE FROM audit_logs WHERE event_type = 'probe_event'"))
        return row[0]["e"]

    assert column("engagement", eng, {}) == eng
    assert column("engagement_comment", "c", {"engagement_id": other}) == other
    assert column("engagement", "not-a-uuid", {}) is None
    assert column("engagement", "", {"engagement_id": "nonsense"}) is None
    assert column("engagement", "", {"engagement_id": 5}) is None
    assert column("engagement", "", {"engagement_id": None}) is None
    assert column("user", eng, {}) is None  # a user id is not an engagement
    assert column(None, None, {}) is None
    assert column("engagement", eng.upper(), {}) == eng  # the id in any case


def test_the_engagement_index_serves_one_page() -> None:
    eng = create()["id"]
    plan = asyncio.run(_admin(
        "EXPLAIN SELECT id FROM audit_logs WHERE engagement_id = $1::uuid AND engagement_id IS NOT NULL "
        "ORDER BY created_at DESC, id DESC LIMIT 51", eng))
    text_plan = "\n".join(r[0] for r in plan)
    assert "ix_audit_logs_engagement" in text_plan and "Sort" not in text_plan


# --- one query per page ------------------------------------------------------------

def test_a_page_costs_a_fixed_number_of_queries_however_many_names_it_holds(
        documents: dict[str, dict[str, Any]]) -> None:
    eng_row = create()
    eng = eng_row["id"]
    docs = [put_document(documents, eng, f"bill_{n}.pdf") for n in range(40)]
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by) "
        "SELECT $1, $2::uuid, 'ask', 'ask-' || n, jsonb_build_object('source', jsonb_build_object('itemLabel', "
        "'Item ' || n)), $3, $3 FROM generate_series(1, 40) n", ORG_A, eng, A_MEMBER))
    for n, doc in enumerate(docs):
        ev(eng, "review_value_accepted", {"document_id": doc, "field_name": "total_kwh"}, at=T0 - timedelta(seconds=n))
        ev(eng, "request_resolved", {"ask_id": f"ask-{n + 1}"}, at=T0 - timedelta(seconds=n, milliseconds=1),
           actor=A_ADMIN if n % 2 else A_MEMBER, role="org_admin")

    async def run() -> tuple[int, list[dict[str, Any]]]:
        engine = core_db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
        counted: list[str] = []
        event.listen(engine.sync_engine, "before_cursor_execute", lambda *a: counted.append(a[2]))
        try:
            async with core_db.build_sessionmaker(engine)() as session, session.begin():
                await core_db.set_tenant(session, ORG_A)
                counted.clear()
                engagement = {"id": uuid.UUID(eng), "org_id": ORG_A, "name": "X", "settings": {}}
                rows, _more = await log.fetch_rows(session, engagement, log.Filters(), cursor=None, after=None,
                                                   limit=80)
                ctx = await log.build_context(session, engagement, rows, {d: f"bill_{i}.pdf"
                                                                          for i, d in enumerate(docs)})
                built = log.build_items(rows, ctx, eng)
                return len(counted), built
        finally:
            await engine.dispose()

    queries, built = asyncio.run(run())
    assert len(built) == 80 and queries <= 2  # the page itself, and one read of every request name
    assert any(i["summary"].endswith("'Item 5'") for i in built)


# --- the CSV -----------------------------------------------------------------------

def test_csv_streams_every_event_in_chunks_with_the_same_filters(
        documents: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(log, "EXPORT_PAGE", 2)
    eng = create()["id"]
    doc = put_document(documents, eng, "=HYPERLINK(\"http://evil\").pdf")
    for n in range(5):
        ev(eng, "document_uploaded", {"document_id": doc}, at=T0 - timedelta(minutes=n))
    ev(eng, "request_sent", {"count": 1}, at=T0 + timedelta(minutes=1))
    response = call("GET", f"{BASE}/{eng}/activity/export.csv", "a_member")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"].startswith('attachment; filename="activity-')
    assert response.headers["cache-control"] == "private, no-store"
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert list(rows[0]) == list(log.CSV_COLUMNS)
    assert len(rows) == 8 and len({r["event_id"] for r in rows}) == 8  # 5 + sent + created + creator joined, 4 chunks
    assert rows[0]["event"] == "request_sent" and rows[-1]["event"].startswith("engagement_")
    assert rows[1]["actor"] == "Claire Quinn" and rows[1]["target_type"] == "document"
    assert all(not r["target_name"].startswith("=") for r in rows)  # no formula injection from a file name
    assert rows[1]["target_name"].startswith("'=HYPERLINK")
    only = list(csv.DictReader(io.StringIO(call("GET", f"{BASE}/{eng}/activity/export.csv?types=request_sent",
                                                "a_member").text)))
    assert [r["event"] for r in only] == ["request_sent"]
    assert call("GET", f"{BASE}/{eng}/activity/export.csv?from=bad", "a_member").json() == {"detail": "invalid_date"}
    assert call("GET", f"{BASE}/{eng}/activity/export.csv", "provider").status_code == 200
    assert B_MEMBER and PROVIDER  # tokens seeded for the isolation tests above


# --- members: BE-9 membership, and the events the other BE tickets write --------------

A_MEMBER_2 = uuid.UUID("aaaaaaaa-4444-0000-0000-0000000000e1")


@pytest.fixture
def second_member(seeded: None) -> None:  # noqa: F811
    """A second org-A member (not an admin) with a session, who is on no engagement yet."""

    async def seed() -> None:
        await _admin("INSERT INTO users (id, org_id, email, role, full_name) VALUES ($1, $2, 'two@acme.test', "
                     "'org_member', 'Dev Two')", A_MEMBER_2, ORG_A)
        now = datetime.now(UTC)
        await _admin("INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
                     "VALUES ($1, $2, $3, $4, $5, $4)", A_MEMBER_2, ORG_A, hash_token("a_member_2"), now,
                     now + timedelta(days=1))

    asyncio.run(seed())


@pytest.mark.usefixtures("second_member")
def test_a_member_not_on_the_engagement_gets_404_until_added_and_an_admin_always_reads() -> None:
    eng = create()["id"]  # created by a_member, who is added as its creator
    assert feed(eng, token="a_member_2").json() == {"detail": "engagement_not_found"}
    assert call("GET", f"{BASE}/{eng}/activity/export.csv", "a_member_2").json() == {"detail": "engagement_not_found"}
    assert feed(eng, token="a_admin").status_code == 200
    asyncio.run(_admin("INSERT INTO engagement_members (org_id, engagement_id, user_id) VALUES ($1, $2, $3)",
                       ORG_A, uuid.UUID(eng), A_MEMBER_2))
    assert feed(eng, token="a_member_2").status_code == 200


@pytest.mark.usefixtures("second_member")
def test_events_from_signoffs_replies_members_and_request_files_resolve(documents: dict[str, dict[str, Any]]) -> None:
    eng = create()["id"]
    new_doc = put_document(documents, eng, "reply_bill.pdf")
    old_doc = put_document(documents, eng, "old_bill.pdf")
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by) "
        "VALUES ($1, $2::uuid, 'ask', 'ask-9', $3::jsonb, $4, $4)", ORG_A, eng,
        json.dumps({"source": {"itemLabel": "Boiler fuel invoices"}}), A_MEMBER))
    n = iter(range(100))
    at = lambda: T0 - timedelta(seconds=next(n))  # noqa: E731
    ev(eng, "signoff_signed", {"engagement_id": eng, "target_type": "verification_block", "target_key": "b1",
                               "role": "reviewer"}, target_type="engagement_signoff", target=str(uuid.uuid4()), at=at())
    ev(eng, "signoff_cancelled", {"engagement_id": eng, "target_type": "calc_line",
                                  "target_key": "s1:stationary:diesel:company"},
       target_type="engagement_signoff", target=str(uuid.uuid4()), at=at())
    ev(eng, "request_reply_added", {"ask_id": "ask-9", "reply_id": "r1", "author_kind": "team", "file_count": 1}, at=at())
    ev(eng, "request_reply_deleted", {"ask_id": "ask-9", "reply_id": "r1", "author_kind": "team"}, at=at())
    ev(eng, "request_file_downloaded", {"ask_id": "ask-9", "reply_id": "r1", "file_id": "f1"}, at=at())
    ev(eng, "engagement_member_added", {"user_id": str(A_MEMBER_2), "access": "member", "reason": "invite"}, at=at())
    ev(eng, "engagement_member_removed", {"user_id": str(A_MEMBER_2), "access": "member"}, at=at())
    ev(eng, "engagement_member_added", {"user_id": str(uuid.uuid4()), "access": "member"}, at=at())
    ev(eng, "request_file_saved", {"ask_id": "ask-9", "reply_id": "r1", "file_id": "f1", "document_id": new_doc,
                                   "folder_key": "k"}, at=at())
    ev(eng, "request_file_replaced", {"ask_id": "ask-9", "reply_id": "r1", "file_id": "f1", "document_id": new_doc,
                                      "replaced_document_id": old_doc, "folder_key": "k"}, at=at())
    ev(eng, "evidence_arrivals_dismissed", {}, at=at())
    got = [i for i in items(eng, "?limit=200") if i["event_type"] != "engagement_created"]
    summaries = [i["summary"] for i in got if not i["event_type"].startswith("engagement_member")]
    assert summaries == [
        "Claire Q. signed off a verification block",
        "Claire Q. cancelled the sign-off of Diesel",
        "Claire Q. replied to the request for 'Boiler fuel invoices'",
        "Claire Q. deleted a reply on the request for 'Boiler fuel invoices'",
        "Claire Q. downloaded a file from the request for 'Boiler fuel invoices'",
        "Claire Q. saved a file from the request for 'Boiler fuel invoices' to Supporting documents as reply_bill.pdf",
        "Claire Q. replaced old_bill.pdf with reply_bill.pdf from the request for 'Boiler fuel invoices'",
        "Claire Q. dismissed the new-arrival notices in Supporting documents"]
    members = [i for i in got if i["event_type"].startswith("engagement_member")]
    assert [i["summary"] for i in members][:3] == [
        "Claire Q. added Dev Two to the engagement", "Claire Q. removed Dev Two from the engagement",
        "Claire Q. added (deleted) to the engagement"]
    assert members[0]["target"] == {"type": "user", "id": str(A_MEMBER_2), "name": "Dev Two"}
    assert members[2]["target"]["name"] == "(deleted)"
    by_type = {i["event_type"]: i for i in got}
    assert by_type["signoff_signed"]["label"] == "Signed off" and by_type["signoff_signed"]["target"]["type"] == "verification_block"
    assert by_type["request_file_saved"]["label"] == "File saved to Supporting documents"
    assert by_type["request_file_replaced"]["label"] == "Document replaced"
    assert by_type["request_reply_added"]["target"] == {"type": "request", "id": "ask-9", "name": "Boiler fuel invoices"}
    # the creator's own membership event (written by the real create) reads as such
    creator = [i for i in items(eng, "?types=engagement_member_added") if i["actor"]["name"] == "Claire Quinn"]
    assert creator
    # filters find them
    assert [i["event_type"] for i in items(eng, f"?target_type=user&target_id={A_MEMBER_2}")] == [
        "engagement_member_added", "engagement_member_removed"]
    assert [i["event_type"] for i in items(eng, "?target_type=verification_block&target_id=b1")] == ["signoff_signed"]


def test_every_actor_carries_a_user_id_that_the_user_filter_accepts() -> None:
    """DA-3: ``actor.user_id`` is the id ``?user_id=`` filters by; an automatic event has none; it outlives a name."""

    eng = create()["id"]
    ev(eng, "evidence_folder_deleted", {"folder_name": "B"}, at=T0, actor=A_ADMIN, role="org_admin")
    ev(eng, "methodology_prefill", {"automatic": True}, actor=None, role=None, at=T0 + timedelta(hours=1))
    got = items(eng)
    by_type = {i["event_type"]: i for i in got}
    assert by_type["evidence_folder_deleted"]["actor"]["user_id"] == str(A_ADMIN)
    assert by_type["methodology_prefill"]["actor"]["user_id"] is None
    only = items(eng, f"?user_id={by_type['evidence_folder_deleted']['actor']['user_id']}")
    assert [i["event_type"] for i in only] == ["evidence_folder_deleted"]
    asyncio.run(_admin("UPDATE users SET full_name = NULL, first_name = NULL, last_name = NULL, email = 'x@y.test' "
                       "WHERE id = $1", A_ADMIN))
    assert items(eng, "?types=evidence_folder_deleted")[0]["actor"]["user_id"] == str(A_ADMIN)
    assert feed(eng, token="b_member").status_code == 404  # another org still gets nothing


def test_user_filter_agrees_with_actor_user_id_for_automatic_and_masked_actors() -> None:
    """An automatic event with a stored actor shows user_id null, so ?user_id= must not return it either; a provider
    admin with no stored name is masked as "Sustentra support" with no user id."""

    eng = create()["id"]
    ev(eng, "methodology_prefill", {"automatic": True}, actor=A_MEMBER, role="org_member", at=T0)
    ev(eng, "evidence_folder_deleted", {"folder_name": "B"}, actor=A_MEMBER, role="org_member", at=T0 + timedelta(hours=1))
    got = items(eng, f"?user_id={A_MEMBER}&types=methodology_prefill,evidence_folder_deleted")
    assert [i["event_type"] for i in got] == ["evidence_folder_deleted"]
    assert items(eng, "?types=methodology_prefill")[0]["actor"]["user_id"] is None
    asyncio.run(_admin("UPDATE users SET full_name = NULL, first_name = NULL, last_name = NULL WHERE id = $1", PROVIDER))
    ev(eng, "evidence_folder_deleted", {"folder_name": "C"}, actor=PROVIDER, role="provider_admin", at=T0 + timedelta(hours=2))
    masked = items(eng, "?types=evidence_folder_deleted")[0]
    assert masked["actor"]["name"] == "Sustentra support" and masked["actor"]["user_id"] is None
