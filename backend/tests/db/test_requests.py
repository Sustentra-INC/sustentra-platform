"""MVP-86: evidence requests through their action endpoints, the real app and Postgres RLS.
The server checks each move, numbers sent requests, names who acted and audits each
action. Reuses the engagement test harness, like test_workpaper_items.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_ADMIN,
    A_MEMBER,
    BASE,
    _admin,
    _call,
    call,
    create,
    pytestmark,
    seeded,
)

SOURCE = {"origin": "expected_item", "itemLabel": "Kent electricity Jan", "facilityName": "Kent Cannery",
          "period": "Jan 2024"}


def raise_request(engagement_id: str, ask_id: str = "ASK-1", token: str = "a_member", **fields: Any) -> Any:
    body = {"id": ask_id, "type": "missing_document", "whatIsNeeded": "The January bill", "source": SOURCE,
            **fields}
    return call("POST", f"{BASE}/{engagement_id}/requests", token, body)


def send(engagement_id: str, ask_ids: list[str], token: str = "a_member", **fields: Any) -> Any:
    return call("POST", f"{BASE}/{engagement_id}/requests/send", token, {"askIds": ask_ids, **fields})


def act(engagement_id: str, ask_id: str, action: str, body: Any = None, token: str = "a_member") -> Any:
    if action == "edit":
        return call("PATCH", f"{BASE}/{engagement_id}/requests/{ask_id}", token, body)
    return call("POST", f"{BASE}/{engagement_id}/requests/{ask_id}/{action}", token, body)


def stored(ask_id: str) -> tuple[str, Any]:
    """The row exactly as saved: payload text and update time."""

    rows = asyncio.run(_admin(
        "SELECT payload::text AS payload, updated_at FROM workpaper_items WHERE kind = 'ask' AND item_key = $1",
        ask_id))
    return rows[0]["payload"], rows[0]["updated_at"]


def events() -> list[Any]:
    return asyncio.run(_admin(
        "SELECT event_type, actor_user_id, target_id, metadata::text AS metadata FROM audit_logs "
        "WHERE event_type LIKE 'request_%' ORDER BY created_at, id"))


def test_raising_a_request_records_the_signed_in_raiser_and_reads_back_unchanged() -> None:
    engagement = create()
    created = raise_request(engagement["id"])
    assert created.status_code == 201, created.text
    ask = created.json()
    assert ask["state"] == "not_yet_sent" and ask["requestNumber"] is None
    assert (ask["raisedByName"], ask["raisedByLogin"]) == ("member@acme.test", "member@acme.test")
    assert [(e["kind"], e["actorUserId"]) for e in ask["history"]] == [("raised", str(A_MEMBER))]
    listed = call("GET", f"{BASE}/{engagement['id']}/workpaper-items?kind=ask").json()["items"]
    assert [(i["item_key"], i["payload"]) for i in listed] == [("ASK-1", ask)]

    before = stored("ASK-1")
    duplicate = raise_request(engagement["id"], whatIsNeeded="Something else")
    assert duplicate.status_code == 409 and duplicate.json()["detail"] == "A request with this id already exists."
    assert stored("ASK-1") == before


def test_text_can_change_until_the_request_is_sent() -> None:
    engagement = create()
    raise_request(engagement["id"])
    edited = act(engagement["id"], "ASK-1", "edit", {"whatIsNeeded": "  The January and February bills "})
    assert edited.status_code == 200, edited.text
    assert edited.json()["whatIsNeeded"] == "The January and February bills"
    assert [e["kind"] for e in edited.json()["history"]] == ["raised", "edited"]
    same = act(engagement["id"], "ASK-1", "edit", {"whatIsNeeded": "The January and February bills"})
    assert same.status_code == 200 and len(same.json()["history"]) == 2  # nothing changed, nothing recorded

    assert send(engagement["id"], ["ASK-1"]).status_code == 200
    before = stored("ASK-1")
    refused = act(engagement["id"], "ASK-1", "edit", {"whatIsNeeded": "Anything"})
    assert refused.status_code == 409
    assert refused.json()["detail"] == ("Request 1 was already sent, so its text can't change. "
                                        "Withdraw it and add a new request instead.")
    assert stored("ASK-1") == before


def test_sending_numbers_the_request_and_a_second_send_is_refused() -> None:
    engagement = create()
    for ask_id in ("ASK-1", "ASK-2", "ASK-3"):
        raise_request(engagement["id"], ask_id)
    sent = send(engagement["id"], ["ASK-2", "ASK-1"], lineNumbers={"ASK-1": 1})
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert (body["requestNumber"], body["askIds"]) == (1, ["ASK-2", "ASK-1"])
    assert [(a["id"], a["state"], a["requestNumber"], a["lineNumber"]) for a in body["asks"]] == [
        ("ASK-2", "requested", 1, 1), ("ASK-1", "requested", 1, 1)]
    assert body["asks"][0]["history"][-1]["detail"] == "request 1"

    before = stored("ASK-3")
    again = send(engagement["id"], ["ASK-3", "ASK-1"])
    assert again.status_code == 409
    assert again.json()["detail"] == "'Kent electricity Jan' was already sent in request 1, so nothing was sent."
    assert stored("ASK-3") == before  # all or nothing
    assert send(engagement["id"], ["ASK-3", "ASK-9"]).status_code == 404
    assert send(engagement["id"], ["ASK-3"], lineNumbers={"ASK-3": 2}).status_code == 422
    assert send(engagement["id"], ["ASK-3"]).json()["requestNumber"] == 2


def test_two_sends_at_once_get_different_numbers() -> None:
    engagement = create()
    for n in range(1, 8):
        raise_request(engagement["id"], f"ASK-{n}")
    path = f"{BASE}/{engagement['id']}/requests/send"

    async def together(first: list[str], second: list[str]) -> list[Any]:
        return list(await asyncio.gather(_call("POST", path, "a_member", {"askIds": first}),
                                         _call("POST", path, "a_admin", {"askIds": second})))

    apart = asyncio.run(together(["ASK-1", "ASK-2"], ["ASK-3", "ASK-4"]))
    assert [r.status_code for r in apart] == [200, 200]
    assert sorted(r.json()["requestNumber"] for r in apart) == [1, 2]

    overlapping = asyncio.run(together(["ASK-5", "ASK-6"], ["ASK-6", "ASK-7"]))
    assert sorted(r.status_code for r in overlapping) == [200, 409]
    assert [r.json()["requestNumber"] for r in overlapping if r.status_code == 200] == [3]
    assert send(engagement["id"], ["ASK-7" if overlapping[0].status_code == 200 else "ASK-5"]).json()[
        "requestNumber"] == 4  # the refused send left no gap


def test_numbering_continues_after_requests_numbered_in_the_browser() -> None:
    engagement = create()
    legacy = {"id": "ASK-old", "type": "clarify", "whatIsNeeded": "Confirm the unit", "state": "requested",
              "requestNumber": 7, "lineNumber": 1, "source": SOURCE, "raisedByName": "Ann",
              "raisedByLogin": "ann", "raisedAt": "2026-10-12T22:00:00.000Z", "history": []}
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by) "
        "VALUES ($1, $2, 'ask', 'ASK-old', $3::jsonb, $4, $4)",
        engagement["org_id"], engagement["id"], json.dumps(legacy), A_MEMBER))
    raise_request(engagement["id"])
    assert send(engagement["id"], ["ASK-1"]).json()["requestNumber"] == 8
    resolved = act(engagement["id"], "ASK-old", "resolve", {})
    assert resolved.status_code == 200 and resolved.json()["requestNumber"] == 7  # legacy rows still work


def test_refused_moves_change_nothing_and_say_why() -> None:
    engagement = create()
    for ask_id in ("ASK-1", "ASK-2"):
        raise_request(engagement["id"], ask_id)
    not_sent = act(engagement["id"], "ASK-1", "resolve", {})
    assert not_sent.status_code == 409
    assert not_sent.json()["detail"] == ("The request for 'Kent electricity Jan' hasn't been sent yet, so it can't "
                                         "be closed. Send it first, or withdraw it.")

    send(engagement["id"], ["ASK-1", "ASK-2"])
    assert act(engagement["id"], "ASK-1", "withdraw", {"reason": "   "}).status_code == 422
    assert act(engagement["id"], "ASK-1", "withdraw", {"reason": "Sent twice"}).status_code == 200
    assert act(engagement["id"], "ASK-2", "resolve").status_code == 200  # no body at all is fine
    count = len(events())

    for ask_id, action, body, detail in [
        ("ASK-1", "resolve", {}, "Request 1 is withdrawn and can't be closed."),
        ("ASK-1", "withdraw", {"reason": "Again"}, "Request 1 is already withdrawn."),
        ("ASK-2", "resolve", {}, "Request 1 is already closed. Reopen it if the problem came back."),
        ("ASK-2", "withdraw", {"reason": "No"}, "Request 1 is closed and can't be withdrawn. "
                                                "Reopen it if the problem came back."),
    ]:
        before = stored(ask_id)
        refused = act(engagement["id"], ask_id, action, body)
        assert (refused.status_code, refused.json()["detail"]) == (409, detail)
        assert stored(ask_id) == before
    assert len(events()) == count  # a refused move is not audited
    assert act(engagement["id"], "ASK-9", "resolve", {}).status_code == 404


def test_history_and_audit_name_whoever_acted() -> None:
    asyncio.run(_admin("UPDATE users SET full_name = 'Ada Admin' WHERE id = $1", A_ADMIN))
    engagement = create()
    raise_request(engagement["id"])
    send(engagement["id"], ["ASK-1"], token="a_member")
    resolved = act(engagement["id"], "ASK-1", "resolve", {"link": "https://share.test/jan.pdf", "note": "Got it"},
                   token="a_admin").json()
    assert [(e["kind"], e["actorName"], e["actorUserId"]) for e in resolved["history"]] == [
        ("raised", "member@acme.test", str(A_MEMBER)),
        ("sent", "member@acme.test", str(A_MEMBER)),
        ("resolved", "Ada Admin", str(A_ADMIN)),
    ]
    assert resolved["resolution"]["by"] == "Ada Admin" and resolved["raisedByName"] == "member@acme.test"
    assert [(r["event_type"], r["actor_user_id"]) for r in events()] == [
        ("request_created", A_MEMBER), ("request_sent", A_MEMBER), ("request_resolved", A_ADMIN)]


def test_each_action_is_audited_once_with_the_request_number_and_no_content() -> None:
    engagement = create()
    raise_request(engagement["id"], "ASK-1")
    raise_request(engagement["id"], "ASK-2")
    act(engagement["id"], "ASK-1", "edit", {"whatIsNeeded": "The January bill, both pages"})
    send(engagement["id"], ["ASK-1", "ASK-2"])
    act(engagement["id"], "ASK-1", "resolve", {"link": "https://share.test/secret-link", "note": "Private note"})
    act(engagement["id"], "ASK-2", "withdraw", {"reason": "Confidential reason"})
    raise_request(engagement["id"], "ASK-3")
    act(engagement["id"], "ASK-3", "withdraw", {"reason": "Not needed"})

    rows = events()
    assert all(r["target_id"] == engagement["id"] for r in rows)
    assert [(r["event_type"], json.loads(r["metadata"])) for r in rows] == [
        ("request_created", {"ask_id": "ASK-1", "type": "missing_document", "origin": "expected_item",
                             "follow_up_of": None}),
        ("request_created", {"ask_id": "ASK-2", "type": "missing_document", "origin": "expected_item",
                             "follow_up_of": None}),
        ("request_edited", {"ask_id": "ASK-1"}),
        ("request_sent", {"request_number": 1, "ask_ids": ["ASK-1", "ASK-2"], "count": 2}),
        ("request_resolved", {"ask_id": "ASK-1", "request_number": 1}),
        ("request_withdrawn", {"ask_id": "ASK-2", "request_number": 1}),
        ("request_created", {"ask_id": "ASK-3", "type": "missing_document", "origin": "expected_item",
                             "follow_up_of": None}),
        ("request_withdrawn", {"ask_id": "ASK-3", "request_number": None}),
    ]
    text = " ".join(r["metadata"] for r in rows)
    for secret in ("January", "secret-link", "Private note", "Confidential", "Not needed"):
        assert secret not in text


def test_a_follow_up_needs_a_resolved_request_in_the_same_engagement() -> None:
    engagement = create()
    other = create(name="Another engagement")
    raise_request(engagement["id"], "ASK-1")
    raise_request(other["id"], "ASK-elsewhere")
    assert raise_request(engagement["id"], "ASK-2", linkedFromAskId="ASK-missing").status_code == 422
    assert raise_request(engagement["id"], "ASK-2", linkedFromAskId="ASK-elsewhere").status_code == 422
    open_one = raise_request(engagement["id"], "ASK-2", linkedFromAskId="ASK-1")
    assert open_one.status_code == 409 and "isn't resolved" in open_one.json()["detail"]

    send(engagement["id"], ["ASK-1"])
    act(engagement["id"], "ASK-1", "resolve", {})
    follow_up = raise_request(engagement["id"], "ASK-2", linkedFromAskId="ASK-1")
    assert follow_up.status_code == 201 and follow_up.json()["linkedFromAskId"] == "ASK-1"
    assert json.loads(events()[-1]["metadata"])["follow_up_of"] == "ASK-1"


def test_other_orgs_provider_admins_and_archived_engagements_cannot_write() -> None:
    engagement = create()
    raise_request(engagement["id"])
    assert raise_request(engagement["id"], "ASK-2", token="b_member").status_code == 404
    assert send(engagement["id"], ["ASK-1"], token="b_member").status_code == 404
    assert act(engagement["id"], "ASK-1", "withdraw", {"reason": "x"}, token="b_member").status_code == 404
    assert raise_request(engagement["id"], "ASK-2", token="provider").status_code == 403
    assert act(engagement["id"], "ASK-1", "resolve", {}, token="provider").status_code == 403

    call("PATCH", f"{BASE}/{engagement['id']}", body={"status": "archived"})
    assert raise_request(engagement["id"], "ASK-2").status_code == 409
    assert send(engagement["id"], ["ASK-1"]).status_code == 409
    rows = asyncio.run(_admin("SELECT payload->>'state' AS state FROM workpaper_items"))
    assert [r["state"] for r in rows] == ["not_yet_sent"]


def test_a_client_cannot_set_the_state_numbers_history_or_raiser() -> None:
    engagement = create()
    for extra in ({"state": "resolved"}, {"requestNumber": 5}, {"history": []}, {"raisedByName": "Someone"}):
        assert raise_request(engagement["id"], **extra).status_code == 422, extra
    assert raise_request(engagement["id"], "has space").status_code == 422
    assert raise_request(engagement["id"], type="other").status_code == 422
    assert raise_request(engagement["id"], whatIsNeeded="  ").status_code == 422
    raise_request(engagement["id"])
    assert act(engagement["id"], "ASK-1", "edit", {"whatIsNeeded": "x", "state": "requested"}).status_code == 422
    assert send(engagement["id"], ["ASK-1"], requestNumber=9).status_code == 422
    assert send(engagement["id"], ["ASK-1", "ASK-1"]).status_code == 422
    assert act(engagement["id"], "ASK-1", "withdraw", {"reason": "x", "state": "resolved"}).status_code == 422
    saved = json.loads(stored("ASK-1")[0])
    assert (saved["state"], saved["requestNumber"], len(saved["history"])) == ("not_yet_sent", None, 1)


# --- "Mark for client follow-up" on a Methodology row (Claire C-M4) -----------------------------------

def mark(engagement_id: str, field_id: str = "consolidation_approach", token: str = "a_member", **fields: Any) -> Any:
    body = {"id": "ASK-whatever", "type": "clarify", "whatIsNeeded": "Please confirm: Konsolidierung é纸",
            "source": {"origin": "methodology_row", "fieldKey": field_id, "itemLabel": "Consolidation approach",
                       "facilityName": None, "period": "FY 2025"}, **fields}
    return call("POST", f"{BASE}/{engagement_id}/requests", token, body)


def asks(engagement_id: str) -> list[dict[str, Any]]:
    return [i["payload"] for i in call("GET", f"{BASE}/{engagement_id}/workpaper-items?kind=ask").json()["items"]]


def test_marking_a_methodology_row_creates_a_request_in_the_same_store_as_add_to_requests() -> None:
    eid = create()["id"]
    plain = raise_request(eid, "ASK-1")  # an Add to requests on another page
    created = mark(eid)
    assert created.status_code == 201, created.text
    ask = created.json()
    assert ask["state"] == "not_yet_sent" and ask["source"]["origin"] == "methodology_row"
    assert ask["source"]["fieldKey"] == "consolidation_approach" and ask["whatIsNeeded"].endswith("é纸")
    assert (ask["raisedByName"], ask["raisedByLogin"]) == ("member@acme.test", "member@acme.test")
    assert [a["id"] for a in asks(eid)] == [plain.json()["id"], ask["id"]]  # listed with the others, so Coverage & requests shows it
    sent = send(eid, [ask["id"]])  # and it goes through the same send as any request
    assert sent.status_code == 200 and sent.json()["requestNumber"] == 1


def test_asking_twice_returns_the_open_request_and_never_creates_a_duplicate() -> None:
    eid = create()["id"]
    first = mark(eid)
    second = mark(eid, id="ASK-another-id", whatIsNeeded="Asked again")
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["id"] == first.json()["id"] and second.json()["whatIsNeeded"] == first.json()["whatIsNeeded"]
    assert len(asks(eid)) == 1
    assert len([e for e in events() if json.loads(e["metadata"]).get("origin") == "methodology_row"]) == 1  # one audit event
    assert send(eid, [first.json()["id"]]).status_code == 200
    third = mark(eid)  # sent, still open: still the same request
    assert third.status_code == 200 and third.json()["id"] == first.json()["id"] and len(asks(eid)) == 1
    other_row = mark(eid, "reporting_period")  # another row has its own
    assert other_row.status_code == 201 and len(asks(eid)) == 2


def test_two_clicks_at_once_make_one_request() -> None:
    eid = create()["id"]
    path = f"{BASE}/{eid}/requests"
    body = {"id": "ASK-x", "type": "clarify", "whatIsNeeded": "Please confirm",
            "source": {"origin": "methodology_row", "fieldKey": "gwp", "itemLabel": "GWP", "facilityName": None, "period": None}}

    async def together() -> list[Any]:
        return list(await asyncio.gather(*[_call("POST", path, "a_member", {**body, "id": f"ASK-{n}"}) for n in range(5)]))

    results = asyncio.run(together())
    assert sorted(r.status_code for r in results).count(201) == 1 and all(r.status_code in (200, 201) for r in results)
    assert len({r.json()["id"] for r in results}) == 1 and len(asks(eid)) == 1


def test_a_resolved_or_withdrawn_follow_up_is_closed_so_asking_again_starts_a_new_one() -> None:
    eid = create()["id"]
    first = mark(eid).json()
    assert act(eid, first["id"], "withdraw", {"reason": "Asked by mistake é"}).status_code == 200
    second = mark(eid)
    assert second.status_code == 201 and second.json()["id"] != first["id"] and second.json()["state"] == "not_yet_sent"
    assert send(eid, [second.json()["id"]]).status_code == 200
    assert act(eid, second.json()["id"], "resolve", {"note": "Confirmed 纸"}).status_code == 200
    third = mark(eid)
    assert third.status_code == 201 and len({first["id"], second.json()["id"], third.json()["id"]}) == 3
    assert mark(eid).json()["id"] == third.json()["id"]  # the new one is open again
    assert [a["state"] for a in asks(eid)] == ["withdrawn", "resolved", "not_yet_sent"]


def _rows_foo(monkeypatch: Any) -> None:
    """Two catalog rows whose ids make the numbered keys meet: ``foo``'s 2nd request is ``ASK-METH-foo-2``."""

    from backend.app.api import requests as requests_api

    real = requests_api.methodology_review.catalog_field
    monkeypatch.setattr(requests_api.methodology_review, "catalog_field",
                        lambda field_id: {"id": field_id} if field_id in ("foo", "foo-2") else real(field_id))


def test_a_rows_second_request_never_takes_the_key_of_another_row(monkeypatch: Any) -> None:
    _rows_foo(monkeypatch)
    eid = create()["id"]
    foo1 = mark(eid, "foo").json()
    assert foo1["id"] == "ASK-METH-foo"
    assert act(eid, foo1["id"], "withdraw", {"reason": "Asked by mistake"}).status_code == 200
    foo2 = mark(eid, "foo")
    assert foo2.status_code == 201 and foo2.json()["id"] == "ASK-METH-foo-2"  # unchanged: the next key of the same row
    other = mark(eid, "foo-2")  # its own first key is foo's request: skipped, so its first is ASK-METH-foo-2-2
    assert other.status_code == 201 and other.json()["id"] == "ASK-METH-foo-2-2"
    assert other.json()["source"]["fieldKey"] == "foo-2" and foo2.json()["source"]["fieldKey"] == "foo"
    # each row meets only its own open request on a repeat
    again_other, again_foo = mark(eid, "foo-2"), mark(eid, "foo")
    assert (again_other.status_code, again_other.json()["id"]) == (200, "ASK-METH-foo-2-2")
    assert (again_foo.status_code, again_foo.json()["id"]) == (200, "ASK-METH-foo-2")
    assert sorted(a["id"] for a in asks(eid)) == ["ASK-METH-foo", "ASK-METH-foo-2", "ASK-METH-foo-2-2"]


def test_the_row_asked_first_keeps_the_key_it_has(monkeypatch: Any) -> None:
    _rows_foo(monkeypatch)
    eid = create()["id"]
    assert mark(eid, "foo-2").json()["id"] == "ASK-METH-foo-2"
    last = mark(eid, "foo")
    assert last.status_code == 201 and last.json()["id"] == "ASK-METH-foo"


def test_a_third_row_named_foo_2_2_skips_again_and_the_generic_route_cannot_take_a_row_key(monkeypatch: Any) -> None:
    from backend.app.api import requests as requests_api

    real = requests_api.methodology_review.catalog_field
    monkeypatch.setattr(requests_api.methodology_review, "catalog_field",
                        lambda field_id: {"id": field_id} if field_id in ("foo", "foo-2", "foo-2-2") else real(field_id))
    eid = create()["id"]
    foo = mark(eid, "foo").json()
    assert act(eid, foo["id"], "withdraw", {"reason": "Asked by mistake"}).status_code == 200
    assert mark(eid, "foo").json()["id"] == "ASK-METH-foo-2"
    assert mark(eid, "foo-2").json()["id"] == "ASK-METH-foo-2-2"
    third = mark(eid, "foo-2-2")
    assert third.status_code == 201 and third.json()["id"] == "ASK-METH-foo-2-2-2"
    assert third.json()["source"]["fieldKey"] == "foo-2-2"
    # a client may not pick one of the server's keys on the generic route
    refused = raise_request(eid, "ASK-METH-foo-3")
    assert refused.status_code == 422 and refused.json()["detail"] == "reserved_request_id"
    assert raise_request(eid, "ASK-METHOD-1").status_code == 201  # only the exact prefix is reserved
    assert len(asks(eid)) == 5


def test_existing_follow_up_ids_stay_exactly_as_they_are(monkeypatch: Any) -> None:
    _rows_foo(monkeypatch)
    eid = create()["id"]
    ids = []
    for _ in range(3):  # one row asked, closed and asked again: foo, foo-2, foo-3 as before
        made = mark(eid, "foo").json()
        ids.append(made["id"])
        assert act(eid, made["id"], "withdraw", {"reason": "Asked by mistake"}).status_code == 200
    assert ids == ["ASK-METH-foo", "ASK-METH-foo-2", "ASK-METH-foo-3"]
    assert mark(eid).json()["id"] == "ASK-METH-consolidation_approach"  # a catalog row is unaffected


def test_only_a_methodology_row_on_this_engagement_can_be_followed_up_and_hostile_keys_are_refused() -> None:
    eid = create()["id"]
    for bad in ("", "../../etc/passwd", "reporting_period; DROP TABLE x", "\u7eb8" * 20, "x" * 600):
        assert mark(eid, bad).status_code == 422, bad  # not even the shape of a row id
    for missing in ("nonsense", "entity:", "entity:abcd1234", "gwp:zzzz9999", "factor:scope1:abcd1234"):
        assert mark(eid, missing).status_code == 404, missing  # well formed, but no such row here
    assert asks(eid) == []
    row = call("POST", f"{BASE}/{eid}/methodology-review/rows", "a_member", {"group": "entities"}).json()["field"]["field_id"]
    made = mark(eid, row)  # a row the reviewer added is a real row
    assert made.status_code == 201 and made.json()["source"]["fieldKey"] == row and made.json()["id"].startswith("ASK-METH-entity:")
    assert len(asks(eid)) == 1


def test_a_removed_row_and_another_engagements_row_cannot_be_followed_up() -> None:
    eid, other = create()["id"], create()["id"]
    row = call("POST", f"{BASE}/{eid}/methodology-review/rows", "a_member", {"group": "factor:scope1"}).json()["field"]["field_id"]
    assert mark(other, row).status_code == 404  # the row belongs to the first engagement only
    assert call("DELETE", f"{BASE}/{eid}/methodology-review/{row}").status_code == 200
    assert mark(eid, row).status_code == 404  # removed rows stay in the store, marked, but are gone from the page
    assert asks(eid) == [] and asks(other) == []
    assert mark(eid, "consolidation_approach").status_code == 201  # the fixed rows are always there


def test_methodology_follow_ups_follow_the_same_access_rules_as_every_request() -> None:
    eid = create()["id"]
    assert mark(eid, token="b_member").status_code == 404  # another org's engagement
    assert mark(eid, token="provider").status_code == 403
    call("PATCH", f"{BASE}/{eid}", body={"status": "archived"})
    assert mark(eid).status_code == 409
    assert asks(eid) == []


# --- reopen a resolved request ---------------------------------------------------------------------------------------
def _client_reply(engagement_id: str, ask_id: str, seconds_from_now: int = 0) -> None:
    asyncio.run(_admin(
        "INSERT INTO request_replies (org_id, engagement_id, ask_id, author_user_id, author_name, author_kind, body, "
        "created_at) SELECT org_id, id, $2, NULL, 'Dana Ortiz', 'client', 'Here it is.', "
        "now() + make_interval(secs => $3) FROM engagements WHERE id = $1::uuid",
        engagement_id, ask_id, float(seconds_from_now)))


def _status(engagement_id: str, ask_id: str) -> str:
    tree = call("GET", f"{BASE}/{engagement_id}/requests/tree?tab=documents", "a_member").json()
    nodes = [*tree["nodes"], tree["uncategorised"]]
    for node in nodes:  # walked as it grows: every node and sub-node
        nodes.extend(node["children"])
    return next(r["status"] for node in nodes for r in node["requests"] if r["id"] == ask_id)


def _resolved(engagement_id: str, ask_id: str = "ASK-1") -> None:
    raise_request(engagement_id, ask_id)
    send(engagement_id, [ask_id])
    assert act(engagement_id, ask_id, "resolve", {"note": "Got it"}).status_code == 200


def test_reopen_returns_a_resolved_request_to_the_client_and_it_can_be_resolved_again() -> None:
    engagement = create()["id"]
    _resolved(engagement)
    assert _status(engagement, "ASK-1") == "closed"
    reopened = act(engagement, "ASK-1", "reopen")
    assert reopened.status_code == 200, reopened.text
    ask = reopened.json()
    assert ask["state"] == "requested" and ask["resolution"] is None and ask["requestNumber"] == 1
    assert [e["kind"] for e in ask["history"]] == ["raised", "sent", "resolved", "reopened"]
    assert _status(engagement, "ASK-1") == "awaiting_client"
    assert act(engagement, "ASK-1", "reopen").status_code == 409  # a repeat: already open
    again = act(engagement, "ASK-1", "resolve", {})
    assert again.status_code == 200 and again.json()["state"] == "resolved"
    assert act(engagement, "ASK-1", "reopen").status_code == 200  # and again


def test_reopen_shows_awaiting_review_when_the_client_replied_last() -> None:
    engagement = create()["id"]
    _resolved(engagement)
    _client_reply(engagement, "ASK-1", seconds_from_now=30)
    assert act(engagement, "ASK-1", "reopen").status_code == 200
    assert _status(engagement, "ASK-1") == "awaiting_review"


def test_reopen_is_refused_unless_the_request_is_closed_or_withdrawn() -> None:
    engagement = create()["id"]
    raise_request(engagement, "ASK-1")
    draft = act(engagement, "ASK-1", "reopen")
    assert draft.status_code == 409 and "nothing to reopen" in draft.json()["detail"]
    send(engagement, ["ASK-1"])
    open_ = act(engagement, "ASK-1", "reopen")
    assert (open_.status_code, open_.json()["detail"]) == (409, "Request 1 is already open.")
    assert act(engagement, "ASK-9", "reopen").status_code == 404
    assert act(engagement, "bad key!", "reopen").status_code in (404, 422)
    assert not [e for e in events() if e["event_type"] == "request_reopened"]


def test_a_withdrawn_request_reopens_to_what_it_was() -> None:
    engagement = create()["id"]
    raise_request(engagement, "ASK-1")
    raise_request(engagement, "ASK-2")
    send(engagement, ["ASK-1"])
    for ask_id in ("ASK-1", "ASK-2"):
        assert act(engagement, ask_id, "withdraw", {"reason": "No"}).status_code == 200
        assert _status(engagement, ask_id) == "withdrawn"
    assert act(engagement, "ASK-1", "reopen").json()["state"] == "requested"
    assert _status(engagement, "ASK-1") == "awaiting_client"
    assert act(engagement, "ASK-2", "reopen").json()["state"] == "not_yet_sent"
    assert _status(engagement, "ASK-2") == "draft"


def test_reopen_follows_the_same_access_rules_as_resolve() -> None:
    engagement = create()["id"]
    _resolved(engagement)
    asyncio.run(_admin("INSERT INTO users (id, org_id, email, role) VALUES ('aaaaaaaa-3333-0000-0000-0000000000e1', "
                       "'aaaaaaaa-0000-0000-0000-0000000000e1', 'dana@client.test', 'client')"))
    from datetime import UTC, datetime, timedelta

    from backend.app.core.security_primitives import hash_token
    now = datetime.now(UTC)
    asyncio.run(_admin(
        "INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
        "VALUES ('aaaaaaaa-3333-0000-0000-0000000000e1', 'aaaaaaaa-0000-0000-0000-0000000000e1', $1, $2, $3, $2)",
        hash_token("a_client"), now, now + timedelta(days=1)))
    assert act(engagement, "ASK-1", "reopen", token="b_member").status_code == 404  # another org
    assert act(engagement, "ASK-1", "reopen", token="provider").status_code == 403
    # a client on a team route is refused like a stranger: 404 (refuse_client), the platform rule for every team route
    assert act(engagement, "ASK-1", "reopen", token="a_client").status_code == 404
    assert act(engagement, "ASK-1", "reopen", token=None).status_code == 401
    call("PATCH", f"{BASE}/{engagement}", body={"status": "archived"})
    assert act(engagement, "ASK-1", "reopen").status_code == 409
    state = asyncio.run(_admin("SELECT payload->>'state' AS s FROM workpaper_items WHERE item_key = 'ASK-1'"))
    assert state[0]["s"] == "resolved"


def test_reopen_is_audited_once_without_content_and_shows_in_the_activity_feed() -> None:
    engagement = create()["id"]
    _resolved(engagement)
    act(engagement, "ASK-1", "reopen")
    rows = [r for r in events() if r["event_type"] == "request_reopened"]
    assert len(rows) == 1 and rows[0]["actor_user_id"] == A_MEMBER
    assert json.loads(rows[0]["metadata"]) == {"ask_id": "ASK-1", "request_number": 1}
    feed = call("GET", f"{BASE}/{engagement}/activity?types=request_reopened", "a_member")
    assert feed.status_code == 200, feed.text
    items = feed.json()["items"]
    assert [i["summary"] for i in items] == [f"{items[0]['summary'].split(' reopened')[0]} reopened the request "
                                             "for 'Kent electricity Jan'"]
    assert items[0]["target"]["id"] == "ASK-1"


def test_two_reopens_at_once_make_one_change() -> None:
    engagement = create()["id"]
    _resolved(engagement)

    async def together() -> list[Any]:
        return list(await asyncio.gather(*[_call("POST", f"{BASE}/{engagement}/requests/ASK-1/reopen", "a_member")
                                           for _ in range(2)]))

    codes = sorted(r.status_code for r in asyncio.run(together()))
    assert codes == [200, 409]
    assert len([e for e in events() if e["event_type"] == "request_reopened"]) == 1


def test_a_methodology_request_cannot_be_reopened_beside_a_newer_open_one_for_the_same_row() -> None:
    engagement = create()["id"]
    first = mark(engagement).json()
    send(engagement, [first["id"]])
    assert act(engagement, first["id"], "resolve", {}).status_code == 200
    second = mark(engagement).json()  # resolved is closed: a new request for the row
    assert second["id"] != first["id"]
    refused = act(engagement, first["id"], "reopen")
    assert refused.status_code == 409 and refused.json()["detail"].endswith(
        "can't be reopened: this Methodology row already has an open request. Close or withdraw that one first.")
    assert act(engagement, second["id"], "withdraw", {"reason": "x"}).status_code == 200
    assert act(engagement, first["id"], "reopen").status_code == 200


def test_a_reopen_restores_the_status_from_before_the_close() -> None:
    engagement = create()["id"]
    raise_request(engagement, "ASK-1")
    send(engagement, ["ASK-1"])
    _client_reply(engagement, "ASK-1")  # the client answered, then the team resolved it
    assert _status(engagement, "ASK-1") == "awaiting_review"
    act(engagement, "ASK-1", "resolve", {})
    assert act(engagement, "ASK-1", "reopen").status_code == 200
    assert _status(engagement, "ASK-1") == "awaiting_review"  # what it was before it was closed


def test_reopening_a_request_of_a_removed_methodology_row_is_404() -> None:
    engagement = create()["id"]
    row = call("POST", f"{BASE}/{engagement}/methodology-review/rows", "a_member",
               {"group": "factor:scope1"}).json()["field"]["field_id"]
    made = mark(engagement, row).json()
    send(engagement, [made["id"]])
    assert act(engagement, made["id"], "resolve", {}).status_code == 200
    assert call("DELETE", f"{BASE}/{engagement}/methodology-review/{row}").status_code == 200
    gone = act(engagement, made["id"], "reopen")
    assert (gone.status_code, gone.json()["detail"]) == (404, "That Methodology row is not on this engagement.")
    assert asks(engagement)[0]["state"] == "resolved"


def _open_count(engagement: str) -> int:
    return len([a for a in asks(engagement) if a["state"] in ("not_yet_sent", "requested")])


def test_two_reopens_for_one_methodology_row_at_once_leave_one_open_request() -> None:
    engagement = create()["id"]
    ids = []
    for _ in range(2):  # a resolved request, then a newer one for the same row, also resolved
        made = mark(engagement).json()
        send(engagement, [made["id"]])
        assert act(engagement, made["id"], "resolve", {}).status_code == 200
        ids.append(made["id"])
    assert ids[0] != ids[1]

    async def together() -> list[Any]:
        return list(await asyncio.gather(*[_call("POST", f"{BASE}/{engagement}/requests/{i}/reopen", "a_member")
                                           for i in ids]))

    assert sorted(r.status_code for r in asyncio.run(together())) == [200, 409]
    assert _open_count(engagement) == 1


def test_a_reopen_racing_mark_for_follow_up_leaves_one_open_request() -> None:
    for _ in range(3):  # the race is timing: try a few times
        engagement = create()["id"]
        made = mark(engagement).json()
        send(engagement, [made["id"]])
        assert act(engagement, made["id"], "resolve", {}).status_code == 200

        async def together() -> list[Any]:
            body = {"id": "ASK-whatever", "type": "clarify", "whatIsNeeded": "Please confirm",
                    "source": {"origin": "methodology_row", "fieldKey": "consolidation_approach",
                               "itemLabel": "Consolidation approach", "facilityName": None, "period": "FY 2025"}}
            return list(await asyncio.gather(
                _call("POST", f"{BASE}/{engagement}/requests/{made['id']}/reopen", "a_member"),
                _call("POST", f"{BASE}/{engagement}/requests", "a_member", body)))

        asyncio.run(together())
        assert _open_count(engagement) == 1


# --- PRO-109: a request raised from a calculation line ---------------------------------------------

LINE = "scope1:stationary:natural-gas:kent"


def test_a_request_can_be_raised_from_a_calculation_line_and_input() -> None:
    engagement = create()
    source = {"origin": "calculation_line", "itemLabel": "Kent natural gas", "lineKey": LINE, "inputId": "doc::1:p2"}
    created = raise_request(engagement["id"], source=source)
    assert created.status_code == 201, created.text
    ask = created.json()
    assert ask["state"] == "not_yet_sent"
    assert ask["source"]["origin"] == "calculation_line"
    assert (ask["source"]["lineKey"], ask["source"]["inputId"]) == (LINE, "doc::1:p2")
    audit = [json.loads(e["metadata"]) for e in events() if e["event_type"] == "request_created"][-1]
    assert audit["line_key"] == LINE and audit["input_id"] == "doc::1:p2"
    assert "Kent natural gas" not in json.dumps(audit)  # ids only
    # it is a draft like any other: it can be sent together with another one
    other = raise_request(engagement["id"], "ASK-2")
    assert other.status_code == 201
    assert send(engagement["id"], ["ASK-1", "ASK-2"]).status_code == 200


def test_a_calculation_line_request_needs_a_valid_line_key() -> None:
    engagement = create()
    for source in ({"origin": "calculation_line", "itemLabel": "x"},
                   {"origin": "calculation_line", "itemLabel": "x", "lineKey": "bad key/"},
                   {"origin": "requests_tab", "itemLabel": "x", "lineKey": LINE}):
        assert raise_request(engagement["id"], source=source).status_code == 422


def test_a_calculation_line_request_follows_the_normal_guards() -> None:
    engagement = create()
    source = {"origin": "calculation_line", "itemLabel": "x", "lineKey": LINE}
    assert raise_request(engagement["id"], source=source, token="provider").status_code == 403


def test_send_again_keeps_the_number_and_records_the_new_contacts_without_emailing() -> None:
    engagement = create()["id"]
    raise_request(engagement, "ASK-1")
    raise_request(engagement, "ASK-2")
    url = f"{BASE}/{engagement}/requests/send"
    draft = call("POST", url, "a_member", {"askIds": ["ASK-2"], "again": True})
    assert draft.status_code == 409, draft.text
    send(engagement, ["ASK-1"])
    two = call("POST", url, "a_member", {"askIds": ["ASK-1", "ASK-2"], "again": True})
    assert (two.status_code, two.json()["detail"]) == (422, "one_request_at_a_time")
    again = call("POST", url, "a_member", {"askIds": ["ASK-1"], "again": True})
    assert again.status_code == 200, again.text
    payload = json.loads(stored("ASK-1")[0])
    assert payload["requestNumber"] == 1
    assert [e["kind"] for e in payload["history"]] == ["raised", "sent", "sent"]

