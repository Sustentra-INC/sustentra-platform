"""PRO-199: the Activity log page through the real app, Postgres and RLS: one row per action, server-side filters and
counts, the summary, old and new values of an edit, paging, the export, and who may not see any of it.
"""

from __future__ import annotations

import asyncio
import copy
import csv
import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.app.core.security_primitives import hash_token
from backend.tests.db.test_calc_line_review_db import LINE, TRACE
from backend.tests.db.test_document_record_db import (  # noqa: F401 - the fixtures
    DOC,
    accept,
    add_document,
    make_engagement,
    record_of,
    seeded,
    store,
    undo,
    url,
)
from backend.tests.db.test_engagements import A_ADMIN, A_MEMBER, BASE, ORG_A, _admin, call, create, pytestmark  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore

T0 = datetime(2030, 8, 20, 12, 0, tzinfo=UTC)


def ev(engagement_id: str, event_type: str, meta: dict[str, Any] | None = None, *, actor: uuid.UUID | None = A_MEMBER,
       role: str | None = "org_member", at: datetime = T0, request_id: str | None = None) -> None:
    asyncio.run(_admin(
        "INSERT INTO audit_logs (org_id, actor_user_id, actor_role, event_type, target_type, target_id, metadata, "
        "created_at, request_id) VALUES ($1, $2, $3, $4, 'engagement', $5, $6::jsonb, $7, $8)",
        ORG_A, actor, role, event_type, engagement_id, json.dumps(meta or {}), at, request_id))


def page(engagement_id: str, query: str = "", token: str = "a_member") -> dict[str, Any]:
    response = call("GET", f"{BASE}/{engagement_id}/activity-log{query}", token)
    assert response.status_code == 200, response.text
    return response.json()


def every_row(engagement_id: str, query: str = "", limit: int = 2) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = ""
    while True:
        answer = page(engagement_id, f"?limit={limit}{query}{cursor}")
        out += answer["items"]
        if not answer.get("next_cursor"):
            return out
        cursor = f"&cursor={answer['next_cursor']}"


def actions(engagement_id: str, query: str = "") -> list[str]:
    return [r["action"] for r in page(engagement_id, f"?limit=200{query}")["items"]]


def exported(engagement_id: str, query: str = "") -> list[list[str]]:
    response = call("GET", f"{BASE}/{engagement_id}/activity-log/export.csv{query}", "a_member")
    assert response.status_code == 200, response.text
    return list(csv.reader(io.StringIO(response.text)))


def stored(engagement_id: str) -> int:
    return asyncio.run(_admin("SELECT count(*) AS n FROM audit_logs WHERE engagement_id = $1::uuid",
                              engagement_id))[0]["n"]


# --- the two faults ------------------------------------------------------------------------------------------------
def test_one_accept_and_its_undo_are_one_row_each_and_nothing_stored_changes(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    before = stored(engagement_id)
    accept(engagement_id)
    written = stored(engagement_id) - before
    assert written > 5  # one event per value, and the Accept's own
    answer = page(engagement_id)
    top = answer["items"][0]
    assert top["action"] == f"Accepted {written - 1} values" and top["step"] == "Supporting documents"
    assert top["detail"] == "bill.pdf" and top["count"] == written
    assert answer["summary"] == {"accepted": written - 1, "after_edit": 0}
    assert answer["shown"] == answer["total"] == len(answer["items"]) == 3  # the Accept, created, member added
    undo(engagement_id)
    answer = page(engagement_id)
    assert [r["action"] for r in answer["items"]][:2] == ["Undid the Accept of the record",
                                                         f"Accepted {written - 1} values"]
    assert answer["total"] == 4 and answer["summary"] == {"accepted": 0, "after_edit": 0}
    assert stored(engagement_id) == before + 2 * written  # every event is still there
    assert every_row(engagement_id, limit=1) == answer["items"]  # the same rows, paged one at a time
    rows = exported(engagement_id)
    assert rows[0] == ["time_utc", "who", "action", "detail", "step"]
    # every event but the values the Undo took back: its own line says that
    assert len(rows) - 1 == stored(engagement_id) - (written - 1)
    assert not any(r[2] == "Removed 1 added value" for r in rows)


def test_accepting_again_over_a_standing_accept_writes_no_removed_rows(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    accept(engagement_id)
    record = record_of(engagement_id)["record"]
    record["quantity"]["number"] = 120
    assert call("PUT", url(engagement_id), "a_member", record).status_code == 200  # takes the Accept back
    accept(engagement_id)
    answer = page(engagement_id)
    said = [r["action"] for r in answer["items"]]
    assert not any("added value" in a for a in said), said
    assert said[0].startswith("Accepted ") and "1 after an edit" in answer["items"][0]["detail"]
    assert answer["summary"]["after_edit"] == 1
    accept_rows = [r for r in exported(engagement_id)[1:] if r[2].startswith("Removed")]
    assert accept_rows == []


def test_an_edit_shows_the_old_and_new_value_without_the_audit_log_holding_either(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id, quantity=1240)
    added = call("POST", f"/api/v1/documents/{DOC}/added-values", "a_member",
                 {"field_name": "activity_quantity", "value": 1420,
                  "unit": "MMBtu", "note": "checked"})
    assert added.status_code == 201, added.text
    top = page(engagement_id)["items"][0]
    assert (top["action"], top["detail"]) == ("Edited activity quantity", "bill.pdf · 1,240 → 1,420 MMBtu")
    kept = asyncio.run(_admin("SELECT string_agg(metadata::text, ' ') AS m FROM audit_logs"))[0]["m"]
    assert "1420" not in kept and "1240" not in kept
    assert "bill.pdf · 1,240 → 1,420 MMBtu" in [r[3] for r in exported(engagement_id)]


# --- every kind of row, hostile data ---------------------------------------------------------------------------------
def test_an_empty_log_a_deleted_document_a_removed_member_a_client_and_html(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    asyncio.run(_admin("DELETE FROM audit_logs"))
    empty = page(engagement_id)
    assert (empty["items"], empty["total"], empty["shown"], empty["summary"]) == (
        [], 0, 0, {"accepted": 0, "after_edit": 0})
    assert empty.get("next_cursor") is None
    assert exported(engagement_id) == [["time_utc", "who", "action", "detail", "step"]]

    html = "<img src=x onerror=alert(1)>"
    ev(engagement_id, "review_values_bulk_accepted", {"document_id": "gone", "count": 13}, at=T0)
    ev(engagement_id, "evidence_folder_created", {"folder_id": "f", "folder_name": html}, at=T0 - timedelta(minutes=1),
       actor=A_ADMIN, role="org_admin")  # never a member of the engagement: still in the Who list
    ev(engagement_id, "evidence_folder_created", {"folder_id": "g", "folder_name": "=1+1"}, at=T0 - timedelta(minutes=2))
    client = uuid.uuid4()
    asyncio.run(_admin("INSERT INTO users (id, org_id, email, role, full_name) VALUES ($1, $2, 'rm@kent.test', "
                       "'client', 'Rosa Marin')", client, ORG_A))
    ev(engagement_id, "client_reply_added", {"ask_id": "a1", "reply_id": "r1", "file_count": 2}, actor=client,
       role="client", at=T0 - timedelta(minutes=3))
    ev(engagement_id, "request_reply_added", {"ask_id": "a1", "reply_id": "r1", "file_count": 2}, actor=client,
       role="client", at=T0 - timedelta(minutes=3))
    ev(engagement_id, "company_workbook_located", {"written": 14, "automatic": True, "document_id": "gone"},
       actor=None, role=None, at=T0 - timedelta(minutes=4))
    asyncio.run(_admin("UPDATE users SET status = 'deleted', full_name = NULL, email = 'x@deleted.invalid' "
                       "WHERE id = $1", A_ADMIN))
    answer = page(engagement_id, "?limit=50")
    got = answer["items"]
    assert [(r["who"]["kind"], r["action"]) for r in got] == [
        ("team", "Accepted 13 values"), ("team", "Created a folder"), ("team", "Created a folder"),
        ("client", "Replied to a request"), ("system", "Read 14 values")]
    assert got[0]["detail"] == "(deleted)" and got[1]["detail"] == html
    assert got[3]["who"]["name"] == "Rosa Marin" and got[3]["detail"] == "(deleted) · 2 files"
    assert got[4]["who"]["name"] == "Sustentra's AI" and got[4]["step"] == "Verification"
    assert str(client) not in [p["user_id"] for p in answer["people"]]
    assert str(A_ADMIN) in [p["user_id"] for p in answer["people"]]
    assert actions(engagement_id, "&who=client") == ["Replied to a request"]
    assert actions(engagement_id, "&who=ai") == ["Read 14 values"]
    assert actions(engagement_id, f"&who={A_ADMIN}") == ["Created a folder"]
    rows = exported(engagement_id)
    assert [r[1] for r in rows if r[2] == "Read 14 values"] == ["AI"]
    assert "'=1+1" in [r[3] for r in rows]  # a spreadsheet does not run it


def test_filters_count_over_the_whole_log_and_combine(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    asyncio.run(_admin("DELETE FROM audit_logs"))
    ev(engagement_id, "request_created", {"ask_id": "a"}, at=T0 - timedelta(days=9))
    ev(engagement_id, "signoff_signed", {"engagement_id": engagement_id, "target_type": "page",
                                         "target_key": "verification", "role": "reviewer"}, at=T0 - timedelta(days=5))
    ev(engagement_id, "signoff_signed", {"engagement_id": engagement_id, "target_type": "summary_document",
                                         "target_key": "d", "role": "preparer"}, at=T0 - timedelta(days=1))
    for n in range(3):  # saves a few minutes apart: one row, though the facility-only one is another step
        ev(engagement_id, "engagement_updated", {"fields": ["settings"], "changedKeys": ["assuranceLevel"]},
           at=T0 - timedelta(minutes=10 + n))
    ev(engagement_id, "engagement_updated", {"fields": ["settings"], "changedKeys": ["facilities"]},
       at=T0 - timedelta(minutes=13))
    ev(engagement_id, "comment_added", {"engagement_id": engagement_id, "target_type": "calc_line",
                                        "target_key": "k"}, at=T0)
    everything = page(engagement_id, "?limit=200")
    assert everything["total"] == everything["shown"] == len(everything["items"]) == 6
    assert [r["step"] for r in everything["items"]] == [
        "Verification", "Setup", "Methodology review", "Supporting documents", "Verification", "Requests"]
    assert everything["items"][1]["action"] == "Changed Setup (3 saves)" and everything["items"][1]["count"] == 3
    for step, n in (("setup", 1), ("methodology", 1), ("verification", 2), ("documents", 1), ("requests", 1),
                    ("findings", 0)):
        got = page(engagement_id, f"?limit=1&step={step}")
        assert (got["shown"], got["total"]) == (n, 6), step
        assert len(every_row(engagement_id, f"&step={step}", limit=1)) == n
    assert actions(engagement_id, "&since_signoff=true") == [r["action"] for r in everything["items"]][:4]
    assert every_row(engagement_id, limit=2) == everything["items"]  # a run of saves is never split
    assert [r[2] for r in exported(engagement_id, "?step=requests")[1:]] == ["Created 1 request"]
    assert page(engagement_id, f"?step=verification&who={A_MEMBER}")["shown"] == 2
    assert page(engagement_id, "?step=verification&who=client")["shown"] == 0


def test_no_sign_off_yet_means_nothing_is_since_the_last_one(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    assert page(engagement_id, "?since_signoff=true")["shown"] == 0


def test_a_day_is_the_readers_day(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    asyncio.run(_admin("DELETE FROM audit_logs"))
    for name, at in (("before", "2030-08-19T18:29:59+00:00"), ("first", "2030-08-19T18:30:00+00:00"),
                     ("last", "2030-08-20T18:29:59+00:00"), ("after", "2030-08-20T18:30:00+00:00")):
        ev(engagement_id, "evidence_folder_created", {"folder_name": name}, at=datetime.fromisoformat(at))
    # 20 August in India, sent as the browser sends it: its local midnights
    got = page(engagement_id, "?from=2030-08-20T00:00:00%2B05:30&to=2030-08-21T00:00:00%2B05:30")
    assert [r["detail"] for r in got["items"]] == ["last", "first"] and (got["shown"], got["total"]) == (2, 4)


def test_events_that_arrive_while_paging_move_nothing(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    asyncio.run(_admin("DELETE FROM audit_logs"))
    for n in range(5):
        ev(engagement_id, "evidence_folder_created", {"folder_name": f"F{n}"}, at=T0 - timedelta(minutes=n))
    first = page(engagement_id, "?limit=2")
    ev(engagement_id, "evidence_folder_created", {"folder_name": "new"}, at=T0 + timedelta(minutes=1))
    rest = page(engagement_id, f"?limit=10&cursor={first['next_cursor']}")
    assert [r["detail"] for r in first["items"] + rest["items"]] == ["F0", "F1", "F2", "F3", "F4"]
    assert "total" not in rest  # counted with the first page only


def test_emails_of_one_send_and_typed_values_of_one_record_are_one_row(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    asyncio.run(_admin("DELETE FROM audit_logs"))
    for n in range(3):  # each email is recorded on its own, after it goes out
        ev(engagement_id, "request_message_sent", {"request_number": 4, "contact_id": f"c{n}"},
           at=T0 + timedelta(seconds=n), request_id="req-1")
    for field in ("a_field", "b_field"):
        ev(engagement_id, "review_value_added", {"document_id": "d", "field_name": field, "phase": 2},
           at=T0 - timedelta(minutes=1), request_id="req-2")
    got = page(engagement_id)
    assert [(r["action"], r["count"]) for r in got["items"]] == [("Emailed request 4", 3), ("Typed 2 values", 2)]
    assert got["items"][0]["detail"] == "3 client contacts" and got["total"] == 2


def test_who_may_not_see_the_log(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    client = uuid.uuid4()
    asyncio.run(_admin("INSERT INTO users (id, org_id, email, role) VALUES ($1, $2, 'c@kent.test', 'client')",
                       client, ORG_A))
    now = datetime.now(UTC)
    asyncio.run(_admin("INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
                       "VALUES ($1, $2, $3, $4, $5, $4)", client, ORG_A, hash_token("a_client"), now,
                       now + timedelta(days=1)))
    asyncio.run(_admin("INSERT INTO engagement_members (org_id, engagement_id, user_id, access, added_by) "
                       "VALUES ($1, $2::uuid, $3, 'client', $4)", ORG_A, engagement_id, client, A_MEMBER))
    for tail in ("activity-log", "activity-log/export.csv"):
        assert call("GET", f"{BASE}/{engagement_id}/{tail}", "a_client").status_code == 404, tail
        assert call("GET", f"{BASE}/{engagement_id}/{tail}", "b_member").json() == {"detail": "engagement_not_found"}
        assert call("GET", f"{BASE}/{engagement_id}/{tail}", None).status_code == 401
    assert call("GET", f"{BASE}/{engagement_id}/activity-log", "provider").status_code in (200, 401)
    for query, code in (("?who=x", "invalid_who"), ("?step=x", "invalid_step"), ("?from=x", "invalid_date"),
                        ("?limit=0", "invalid_limit"), ("?cursor=x", "invalid_cursor")):
        assert call("GET", f"{BASE}/{engagement_id}/activity-log{query}", "a_member").json() == {"detail": code}, query


def test_a_calculation_line_edit_and_a_methodology_edit_show_old_and_new(monkeypatch: pytest.MonkeyPatch) -> None:
    async def traced(db: Any, engagement: dict, user: Any, **kw: Any) -> dict:
        if kw.get("proposal") is not None:
            kw["proposal"].offer(LINE, copy.deepcopy(TRACE))
        return {"calculation_lines": [{"key": LINE, "trace": copy.deepcopy(TRACE)}]}

    monkeypatch.setattr(recalculation_api, "traced_recalculation", traced)
    monkeypatch.setattr(recalculation_api, "run_recalculation", traced)
    engagement_id = create()["id"]
    side = f"{BASE}/{engagement_id}/calculation-lines/{LINE}/inputs/activity.total/recomputed"
    for value in (640000, 641000):
        answer = call("POST", side, "a_member", {"action": "edit", "value": value, "unit": "therm", "reason": "r"})
        assert answer.status_code == 200, answer.text
    details = [r["detail"] for r in page(engagement_id)["items"]]
    assert "640,000 → 641,000 therm" in details[0], details
    assert "650,000 → 640,000 therm" in details[1], details  # the first edit: what the automatic value was

    field = f"{BASE}/{engagement_id}/methodology-review/boundary:acquisitions/edit"
    for value in ("None this year", "One plant sold"):
        answer = call("POST", field, "a_member", {"value": value})
        assert answer.status_code == 200, answer.text
    details = [r["detail"] for r in page(engagement_id)["items"]]
    assert "None this year → One plant sold" in details[0], details
