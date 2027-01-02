"""PRO-199: the faults an independent review reproduced. An audit trail must never say something that did not happen.
Fictional data only.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from backend.app.api import engagement_activity as activity_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import recalculation as recalculation_api
from backend.app.services import activity_rows as rows_service
from backend.tests.db.test_calc_line_review_db import LINE
from backend.tests.db.test_activity_log_page import T0, actions, ev, every_row, exported, page
from backend.tests.db.test_document_record_db import (  # noqa: F401 - the fixtures
    DOC,
    accept,
    accept_all,
    add_document,
    make_engagement,
    record_of,
    seeded,
    store,
    two_meters,
    undo,
    url,
)
from backend.tests.db.test_engagements import A_ADMIN, A_MEMBER, BASE, ORG_A, _admin, call, create, pytestmark  # noqa: F401
from backend.tests.db.test_facility_shares_db import FACILITIES, approach
from backend.tests.db.test_facility_shares_db import accept as accept_shares
from backend.tests.db.test_methodology_box_actions_db import accept_box, sug
from backend.tests.db.test_methodology_review import act, suggest
from backend.tests.services.test_engagement_recalculation_service import FakeStore

MOBILE = "category:scope1:mobile"


@pytest.fixture(autouse=True)
def names(seeded: None) -> None:  # noqa: F811
    asyncio.run(_admin("UPDATE users SET first_name = 'Mia', last_name = 'Member' WHERE id = $1", A_MEMBER))
    asyncio.run(_admin("UPDATE users SET first_name = 'Al', last_name = 'Admin' WHERE id = $1", A_ADMIN))


def save_quantity(engagement_id: str, number: float, token: str = "a_member") -> None:
    record = record_of(engagement_id)["record"]
    record["quantity"]["number"] = number
    response = call("PUT", url(engagement_id), token, record)
    assert response.status_code == 200, response.text


def rows(engagement_id: str) -> list[dict[str, Any]]:
    return page(engagement_id, "?limit=200")["items"]


def accepted(engagement_id: str) -> int:
    return page(engagement_id)["summary"]["accepted"]


def supporting_documents_accepted(engagement_id: str) -> int:
    response = call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member")
    assert response.status_code == 200, response.text
    return response.json()["value_totals"]["accepted"]


# --- B3: "# Accepted" is the count Supporting documents shows -----------------------------------------------------
def test_accepted_is_zero_once_the_document_is_withdrawn_or_deleted(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    accept(engagement_id)
    assert accepted(engagement_id) == supporting_documents_accepted(engagement_id) > 0
    response = call("PUT", f"{BASE}/{engagement_id}/workpaper-items/document/{DOC}", "a_member",
                    {"payload": {"documentId": DOC, "disposition": "withdrawn", "reason": "r"}})
    assert response.status_code == 200, response.text
    assert accepted(engagement_id) == supporting_documents_accepted(engagement_id) == 0
    store.documents.clear()
    assert accepted(engagement_id) == 0


def test_accept_all_then_the_documents_total_counts_each_value_once(store: FakeStore) -> None:  # noqa: F811
    engagement_id = two_meters(store)
    accept_all(engagement_id)
    assert accepted(engagement_id) == supporting_documents_accepted(engagement_id)
    accept(engagement_id)
    assert accepted(engagement_id) == supporting_documents_accepted(engagement_id)


# --- B3 and B7: a value typed where none was read ------------------------------------------------------------------
def test_a_typed_value_is_counted_in_the_accept_row_and_the_summary(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    items = add_document(store, engagement_id)
    store.results[DOC][-1]["items"] = [i for i in items if i["field_name"] != "service_period_end"]
    record = record_of(engagement_id)["record"]
    record["period_end"] = "2025-08-31"
    assert call("PUT", url(engagement_id), "a_member", record).status_code == 200
    accept(engagement_id)
    total = supporting_documents_accepted(engagement_id)
    top = rows(engagement_id)[0]
    assert top["action"] == f"Accepted {total} values" and "after an edit" not in top["detail"]
    assert page(engagement_id)["summary"] == {"accepted": total, "after_edit": 0}


# --- B6: who edited, and who only accepted -------------------------------------------------------------------------
def test_an_edit_is_its_editors_and_the_accepter_is_never_named_as_the_editor(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id, quantity=1240)
    save_quantity(engagement_id, 1420, "a_member")
    top = rows(engagement_id)[0]
    assert (top["who"]["name"], top["action"], top["detail"], top["step"]) == (
        "Mia Member", "Edited activity quantity", "bill.pdf", "Supporting documents")
    assert call("POST", url(engagement_id, "/accept"), "a_admin").status_code == 200
    got = rows(engagement_id)
    assert got[0]["who"]["name"] == "Al Admin" and "1 after an edit" in got[0]["detail"]
    lines = exported(engagement_id)[1:]
    assert [(r[1], r[3]) for r in lines if r[2] == "Edited activity quantity"] == [("Mia Member", "bill.pdf")]
    assert not any(r[1] == "Al Admin" and r[2].startswith(("Edited", "Typed")) for r in lines)
    assert [r[3] for r in lines if r[1] == "Al Admin" and "after an edit" in r[3]] == [
        "bill.pdf · activity quantity · 1,240 → 1,420 MMBtu · 1 after an edit"]
    assert page(engagement_id)["summary"]["after_edit"] == 1


def test_history_with_no_edit_event_names_no_editor(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id, quantity=1240)
    save_quantity(engagement_id, 1420)
    asyncio.run(_admin("DELETE FROM audit_logs WHERE event_type = 'document_values_edited'"))  # saved before it existed
    assert call("POST", url(engagement_id, "/accept"), "a_admin").status_code == 200
    lines = exported(engagement_id)[1:]
    assert not any(r[2].startswith("Edited") for r in lines)
    assert [r[2] for r in lines if "after an edit" in r[3]] == ["Accepted 1 value"]


def test_the_edit_event_changes_neither_todays_log_nor_the_admins(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    save_quantity(engagement_id, 120)
    kept = asyncio.run(_admin("SELECT metadata::text AS m FROM audit_logs WHERE event_type = 'document_values_edited'"))
    assert len(kept) == 1 and "120" not in kept[0]["m"]  # field names, never a value
    for path in (f"{BASE}/{engagement_id}/activity?limit=200", f"/api/v1/orgs/{ORG_A}/audit-logs?limit=100"):
        answer = call("GET", path, "a_admin")
        assert answer.status_code == 200 and "document_values_edited" not in answer.text, path
    assert "document_values_edited" not in call("GET", f"{BASE}/{engagement_id}/activity/export.csv", "a_admin").text


def test_editing_an_accepted_record_says_what_was_edited_as_well_as_the_undo(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    accept(engagement_id)
    save_quantity(engagement_id, 120)
    assert {"Edited activity quantity", "Undid the Accept of the record"} <= {r["action"] for r in rows(engagement_id)[:2]}


# --- one undo, one line --------------------------------------------------------------------------------------------
def test_one_undo_exports_one_line(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    accept(engagement_id)
    before = len(exported(engagement_id))
    undo(engagement_id)
    after = exported(engagement_id)
    assert len(after) == before + 1 and after[1][2:4] == ["Undid the Accept of the record", "bill.pdf"]


# --- B2: an old value only where the history holds it --------------------------------------------------------------
def edits(engagement_id: str) -> list[str]:
    return [r["detail"] for r in rows(engagement_id) if r["action"].startswith("Edited")]


def test_an_old_row_does_not_change_when_a_later_read_suggests_something_else() -> None:
    engagement_id = make_engagement()
    field = "boundary:acquisitions"
    suggest(engagement_id, field, sug("Alpha"))
    answer = act(engagement_id, field, "edit", {"value": "Beta"})
    assert answer.status_code == 200 and "from" not in answer.json()["history"][-1]  # the answer is as it was
    assert edits(engagement_id) == ["Alpha → Beta"]
    asyncio.run(_admin("UPDATE workpaper_items SET payload = jsonb_set(payload, '{suggestion,value}', '\"Gamma\"') "
                       "WHERE item_key = $1 AND engagement_id = $2::uuid", field, engagement_id))
    assert edits(engagement_id) == ["Alpha → Beta"]
    # an edit stored before its old value was kept: the first one's is not known, the next one's is the first's value
    assert act(engagement_id, field, "edit", {"value": "Delta"}).status_code == 200
    asyncio.run(_admin("UPDATE workpaper_items SET payload = jsonb_set(payload, '{history}', (SELECT jsonb_agg(e - 'from') "
                       "FROM jsonb_array_elements(payload -> 'history') e)) WHERE item_key = $1", field))
    assert edits(engagement_id) == ["Beta → Delta", ""]


def test_an_edit_of_the_reporting_period_shows_old_and_new() -> None:
    engagement_id = make_engagement()
    for end in ("2025-11-30", "2025-10-31"):
        answer = act(engagement_id, "reporting_period", "edit", {"value": {"start": "2025-01-01", "end": end}})
        assert answer.status_code == 200, answer.text
    assert edits(engagement_id)[0] == "2025-01-01 to 2025-11-30 → 2025-01-01 to 2025-10-31"


# --- B4: "after an edit" counts what is edited now -----------------------------------------------------------------
@pytest.mark.parametrize("how", ["revert", "accept_as_read"])
def test_after_an_edit_is_gone_once_nothing_is_edited(how: str) -> None:
    engagement_id = make_engagement()
    suggest(engagement_id, MOBILE, sug("No"))
    assert act(engagement_id, MOBILE, "edit", {"value": "Yes"}).status_code == 200
    assert accept_box(engagement_id, "scope1").status_code == 200
    assert page(engagement_id)["summary"] == {"accepted": 1, "after_edit": 1}
    assert act(engagement_id, MOBILE, "revert").status_code == 200  # back to waiting, as edited
    assert act(engagement_id, MOBILE, "revert").status_code == 200  # back to what was read
    assert accept_box(engagement_id, "scope1").status_code == 200
    assert page(engagement_id)["summary"] == {"accepted": 1, "after_edit": 0}


def test_a_value_accepted_as_read_after_an_edit_is_not_after_an_edit(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    save_quantity(engagement_id, 120)
    accept(engagement_id)
    assert page(engagement_id)["summary"]["after_edit"] == 1
    undo(engagement_id)
    record = record_of(engagement_id)["record"]
    record["quantity"]["number"] = 100
    assert call("PUT", url(engagement_id), "a_member", record).status_code == 200
    accept(engagement_id)
    assert page(engagement_id)["summary"]["after_edit"] == 0


# --- B5: signing again writes "cancelled" and "signed" at one moment -----------------------------------------------
def signature(engagement_id: str, event_type: str, at: datetime, ident: str, actor: uuid.UUID = A_MEMBER) -> None:
    asyncio.run(_admin(
        "INSERT INTO audit_logs (id, org_id, actor_user_id, actor_role, event_type, target_type, target_id, metadata, "
        "created_at) VALUES ($1, $2, $3, 'org_member', $4, 'engagement_signoff', 'x', jsonb_build_object("
        "'engagement_id', $5::text, 'target_type', 'page', 'target_key', 'verification', 'role', 'reviewer'), $6)",
        uuid.UUID(ident), ORG_A, actor, event_type, engagement_id, at))


def test_signed_is_above_cancelled_of_the_same_moment_in_order_paging_and_count(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    asyncio.run(_admin("DELETE FROM audit_logs"))
    signature(engagement_id, "signoff_signed", T0 - timedelta(hours=1), "00000000-0000-4000-8000-000000000001")
    # the ids that used to put "cancelled" on top
    signature(engagement_id, "signoff_cancelled", T0, "ffffffff-ffff-4fff-8fff-ffffffffffff")
    signature(engagement_id, "signoff_signed", T0, "00000000-0000-4000-8000-000000000002")
    want = ["Signed off", "Cancelled", "Signed off"]
    assert [a.split(" ")[0] if a.startswith("Cancelled") else a[:10] for a in actions(engagement_id)] == want
    assert every_row(engagement_id, limit=1) == rows(engagement_id)
    assert page(engagement_id)["total"] == page(engagement_id)["shown"] == 3
    assert [r[2][:9] for r in exported(engagement_id)[1:]] == ["Signed of", "Cancelled", "Signed of"]


def test_since_the_last_sign_off_ignores_one_that_was_cancelled(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    asyncio.run(_admin("DELETE FROM audit_logs"))
    signature(engagement_id, "signoff_signed", T0, "00000000-0000-4000-8000-000000000001", A_ADMIN)
    ev(engagement_id, "evidence_folder_created", {"folder_name": "between"}, at=T0 + timedelta(minutes=1))
    signature(engagement_id, "signoff_signed", T0 + timedelta(minutes=2), "00000000-0000-4000-8000-000000000002")
    signature(engagement_id, "signoff_cancelled", T0 + timedelta(minutes=3), "00000000-0000-4000-8000-000000000003")
    got = page(engagement_id, "?since_signoff=true")["items"]
    assert len(got) == 3 and got[-1]["detail"] == "between"  # since the admin's, which stands
    signature(engagement_id, "signoff_cancelled", T0 + timedelta(minutes=4), "00000000-0000-4000-8000-000000000004",
              A_ADMIN)
    assert page(engagement_id, "?since_signoff=true")["shown"] == 0  # none stands


# --- a date filter that cuts a run of emails -----------------------------------------------------------------------
def test_a_to_date_inside_a_run_of_emails_keeps_the_earlier_ones(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    asyncio.run(_admin("DELETE FROM audit_logs"))
    for n in range(3):
        ev(engagement_id, "request_message_sent", {"request_number": 4, "contact_id": f"c{n}"},
           at=T0 + timedelta(seconds=n), request_id="req")
    for query, count in ((f"to={(T0 + timedelta(seconds=2)).isoformat()}", 2),
                         (f"from={(T0 + timedelta(seconds=1)).isoformat()}", 2),
                         (f"from={T0.isoformat()}&to={(T0 + timedelta(seconds=1)).isoformat()}", 1)):
        query = "?" + query.replace("+", "%2B")
        got = page(engagement_id, query)
        assert [(r["action"], r["count"]) for r in got["items"]] == [("Emailed request 4", count)], query
        assert got["shown"] == 1 and len(exported(engagement_id, query)) - 1 == count


# --- the second review ----------------------------------------------------------------------------------------------
def test_an_accepted_row_that_was_removed_is_not_accepted() -> None:
    engagement_id = make_engagement()
    base = f"{BASE}/{engagement_id}/methodology-review"
    added = call("POST", f"{base}/rows", "a_member", {"group": "factor:scope2"})
    assert added.status_code == 201, added.text
    row = added.json()["field_id"]
    value = {"database": "EPA eGRID", "edition": "eGRID2023"}
    assert act(engagement_id, row, "edit", {"value": value}).status_code == 200
    assert act(engagement_id, row, "accept").status_code == 200
    assert page(engagement_id)["summary"] == {"accepted": 1, "after_edit": 1}
    assert call("DELETE", f"{base}/{row}", "a_member").status_code == 200
    assert page(engagement_id)["summary"] == {"accepted": 0, "after_edit": 0}


def test_accepted_facility_shares_count_without_a_company_list() -> None:
    engagement_id = create(settings={"facilities": FACILITIES})["id"]
    approach(engagement_id, "Operational Control")
    before = page(engagement_id)["summary"]["accepted"]
    assert accept_shares(engagement_id).status_code == 200
    assert page(engagement_id)["summary"]["accepted"] == before + 1


def test_a_value_on_a_line_that_is_gone_is_not_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = [{"key": LINE}]

    async def recalculated(db: Any, engagement: dict, user: Any, **kw: Any) -> dict:
        return {"calculation_lines": lines}

    monkeypatch.setattr(recalculation_api, "run_recalculation", recalculated)
    engagement_id = create()["id"]
    asyncio.run(_admin("DELETE FROM audit_logs"))
    ev(engagement_id, "calc_line_decision",
       {"line_key": LINE, "target": "input", "id": "activity.total", "side": "recomputed", "status": "accepted"})
    ev(engagement_id, "company_value_decision", {"line_key": None, "id": "gwp.ch4", "status": "accepted"},
       at=T0 + timedelta(seconds=1))
    assert page(engagement_id)["summary"]["accepted"] == 2
    lines.clear()
    assert page(engagement_id)["summary"]["accepted"] == 1  # the company-wide value has no line to lose


def test_a_client_reply_exports_one_line() -> None:
    engagement_id = make_engagement()
    asyncio.run(_admin("DELETE FROM audit_logs"))
    for event_type in ("request_reply_added", "client_reply_added"):
        ev(engagement_id, event_type, {"request_number": 1, "reply_id": "one", "file_count": 0}, request_id="req")
    ev(engagement_id, "request_reply_added", {"request_number": 1, "reply_id": "two", "file_count": 0},
       at=T0 - timedelta(minutes=1), request_id="req-2")  # the team's own reply keeps its line
    assert len(exported(engagement_id)[1:]) == len(rows(engagement_id)) == 2


def test_accept_all_exports_lines_that_add_up_to_the_values(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    count = accept_all(engagement_id)["accepted"]
    said = [r[2] for r in exported(engagement_id)[1:] if r[2].startswith("Accepted")]
    assert count > 1 and said == ["Accepted 1 value"] * count, said


@pytest.mark.parametrize("change, names", [({"unit": "therms"}, ["activity_unit"]),
                                           ({"number": 120}, ["activity_quantity"]),
                                           ({"number": 120, "unit": "therms"}, ["activity_quantity", "activity_unit"])])
def test_a_unit_and_a_number_are_counted_apart(store: FakeStore, change: dict, names: list[str]) -> None:  # noqa: F811
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    record["quantity"].update(change)
    response = call("PUT", url(engagement_id), "a_member", record)
    assert response.status_code == 200, response.text
    sent = asyncio.run(_admin("SELECT metadata -> 'field_names' AS names FROM audit_logs "
                              "WHERE event_type = 'document_values_edited' AND target_id = $1", engagement_id))
    assert [json.loads(r["names"]) for r in sent] == [names]


def test_emails_of_one_long_send_are_one_row_with_all_of_them(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement()
    asyncio.run(_admin("DELETE FROM audit_logs"))
    for n in range(4):  # each within 10 minutes of the next, 24 minutes in all
        ev(engagement_id, "request_message_sent", {"request_number": 4, "contact_id": f"c{n}"},
           at=T0 + timedelta(minutes=8 * n), request_id="req")
    ev(engagement_id, "request_message_sent", {"request_number": 4, "contact_id": "c9"},
       at=T0 - timedelta(minutes=11), request_id="req")  # another send
    got = rows(engagement_id)
    assert [r["count"] for r in got] == [4, 1] and got[0]["detail"] == "4 client contacts"
    assert page(engagement_id)["total"] == 2


def test_saving_the_same_answer_again_says_no_change() -> None:
    engagement_id = make_engagement()
    suggest(engagement_id, MOBILE, sug("No"))
    assert act(engagement_id, MOBILE, "edit", {"value": "No"}).status_code == 200
    assert act(engagement_id, MOBILE, "edit", {"value": "Yes"}).status_code == 200
    assert edits(engagement_id) == ["No → Yes", ""]


# --- a part beside the list that cannot be read does not close the page ---------------------------------------------
def accepted_on_a_line() -> str:
    engagement_id = create()["id"]
    asyncio.run(_admin("DELETE FROM audit_logs"))
    ev(engagement_id, "calc_line_decision",
       {"line_key": LINE, "target": "input", "id": "activity.total", "side": "recomputed", "status": "accepted"})
    return engagement_id


async def raises(db: Any, *args: Any, **kw: Any) -> Any:
    raise RuntimeError("made up")


async def bad_query(db: Any, *args: Any, **kw: Any) -> Any:
    await db.execute(text("SELECT 1 / 0"))


@pytest.mark.parametrize("failure", [raises, bad_query])
def test_the_page_opens_when_the_recalculation_fails(monkeypatch: pytest.MonkeyPatch, failure: Any) -> None:
    logged: list[str] = []
    monkeypatch.setattr(activity_api.logger, "warning", lambda message, **kw: logged.append(message))
    engagement_id = accepted_on_a_line()
    monkeypatch.setattr(recalculation_api, "run_recalculation", failure)
    got = page(engagement_id)
    assert got["summary"]["accepted"] == 1 and got["people"] and len(got["items"]) == 1
    assert "activity_log_lines_unchecked" in logged


@pytest.mark.parametrize("failure", [raises, bad_query])
@pytest.mark.parametrize("part, where, name", [("summary", tree_api, "loaded_for"),
                                               ("people", rows_service, "actor_ids")])
def test_the_page_opens_without_a_part_it_cannot_read(monkeypatch: pytest.MonkeyPatch, failure: Any, part: str,
                                                      where: Any, name: str) -> None:
    engagement_id = accepted_on_a_line()
    monkeypatch.setattr(where, name, failure)
    got = page(engagement_id)
    assert part not in got and ({"summary", "people"} - {part}).pop() in got
    assert len(got["items"]) == 1 and got["total"] == got["shown"] == 1
