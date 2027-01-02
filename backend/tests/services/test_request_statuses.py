"""PRO-196: the five statuses, reopen, the Dates column, Sent to, and no request ever vanishing."""

import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from backend.app.services import client_portal_service as portal
from backend.app.services import request_service as rs
from backend.app.services import request_tree_service as rts

ACTOR = rs.Actor(user_id="u1", name="Made Up Person", login="made.up@example.test")


def at(day: int) -> datetime:
    return datetime(2026, 11, day, 10, tzinfo=UTC)


def draft() -> dict[str, Any]:
    return {"id": "A", "state": "not_yet_sent", "raisedAt": rs.stamp(at(1)), "history": [],
            "source": {"origin": "requests_tab", "itemLabel": "A"}}


def sent(day: int = 2, number: int = 1) -> dict[str, Any]:
    return rs.send({"A": draft()}, number, None, ACTOR, at(day))["A"]


def act(*replies: tuple[str, int] | tuple[str, int, bool]) -> rs.Activity:
    return rs.summarize_replies([
        {"author_kind": r[0], "created_at": at(r[1]), "file_count": 0, "client_response": len(r) > 2 and r[2]}
        for r in replies])


def shown(ask: dict[str, Any], activity: rs.Activity | None = None) -> tuple[str, dict[str, str | None]]:
    return rs.status_of(ask, activity), rs.dates_of(ask, activity)


def test_the_five_statuses_in_order() -> None:
    assert [rs.STATUS_LABEL[s] for s in rs.STATUSES] == ["Draft", "Sent", "Response received", "Closed", "Withdrawn"]


def test_dates_follow_the_request_round_by_round() -> None:
    status, dates = shown(draft())
    assert status == "draft" and set(dates.values()) == {None}
    ask = sent(2)
    assert shown(ask) == ("awaiting_client", {"sentOn": rs.stamp(at(2)), "pendingSince": rs.stamp(at(2)),
                                              "closedOn": None, "withdrawnOn": None})
    assert shown(ask, act(("client", 3)))[1]["pendingSince"] is None
    # the team's reply moves it back to Sent: pending counts from then, the first send date stays
    status, dates = shown(ask, act(("client", 3), ("team", 5), ("team", 8)))
    assert (status, dates["sentOn"], dates["pendingSince"]) == ("awaiting_client", rs.stamp(at(2)), rs.stamp(at(5)))
    # a team reply while already Sent does not move it
    assert shown(ask, act(("team", 6)))[1]["pendingSince"] == rs.stamp(at(2))


def test_a_client_response_the_team_added_counts_as_the_clients() -> None:
    activity = act(("team", 4, True))
    assert rs.status_of(sent(), activity) == "awaiting_review"


def test_a_client_reply_while_closed_is_waiting_after_a_reopen_and_a_team_note_is_not() -> None:
    closed = rs.resolve(sent(2), None, None, ACTOR, at(3))
    for replies, status in (((("client", 4),), "awaiting_review"), ((("team", 4),), "awaiting_client")):
        activity = act(*replies)
        assert rs.status_of(closed, activity) == "closed"
        assert rs.status_of(rs.reopen(closed, ACTOR, at(5)), activity) == status


def test_sending_again_keeps_the_numbers_and_moves_it_back_to_sent() -> None:
    again = rs.send_again(sent(2, 7), ACTOR, at(9))
    assert again["requestNumber"] == 7
    status, dates = shown(again, act(("client", 4)))
    assert (status, dates["sentOn"], dates["pendingSince"]) == ("awaiting_client", rs.stamp(at(2)), rs.stamp(at(9)))
    with pytest.raises(rs.RequestConflict):
        rs.send_again(draft(), ACTOR, at(9))


@pytest.mark.parametrize("replies", [(), (("client", 3),)])
@pytest.mark.parametrize("step", ["resolve", "withdraw"])
def test_reopen_goes_back_to_the_status_before(step: str, replies: tuple[tuple[str, int], ...]) -> None:
    ask = sent()
    before = rs.status_of(ask, act(*replies))
    ended = rs.resolve(ask, None, None, ACTOR, at(5)) if step == "resolve" else rs.withdraw(ask, "x", ACTOR, at(5))
    status, dates = shown(ended, act(*replies))
    assert status == ("closed" if step == "resolve" else "withdrawn")
    assert dates["closedOn" if step == "resolve" else "withdrawnOn"] == rs.stamp(at(5))
    assert dates["sentOn"] == rs.stamp(at(2)) and dates["pendingSince"] is None
    again = rs.reopen(ended, ACTOR, at(9))
    # a team note written while it was closed changes nothing about where it goes back to (a client's answer does)
    status, dates = shown(again, act(*replies, ("team", 7)))
    assert status == before and dates["closedOn"] is None and dates["withdrawnOn"] is None
    assert dates["pendingSince"] == (rs.stamp(at(9)) if before == "awaiting_client" else None)
    assert again["history"][-1]["kind"] == "reopened" and again["history"][-1]["actorName"] == "Made Up Person"


def test_a_draft_withdrawn_then_reopened_is_a_draft_again() -> None:
    ended = rs.withdraw(draft(), "x", ACTOR, at(3))
    assert shown(ended)[1] == {"sentOn": None, "pendingSince": None, "closedOn": None, "withdrawnOn": rs.stamp(at(3))}
    again = rs.reopen(ended, ACTOR, at(4))
    assert again["state"] == "not_yet_sent" and rs.status_of(again, None) == "draft"
    assert "withdrawReason" not in again or again["withdrawReason"] is None


def test_old_records_without_history_leave_dates_blank() -> None:
    old = {"id": "A", "state": "requested", "history": []}
    assert shown(old) == ("awaiting_client", {"sentOn": None, "pendingSince": None, "closedOn": None,
                                              "withdrawnOn": None})
    closed = {"id": "A", "state": "resolved", "history": [], "resolution": {"at": rs.stamp(at(5))}}
    assert shown(closed)[1]["closedOn"] == rs.stamp(at(5))
    assert rs.reopen(closed, ACTOR, at(6))["state"] == "requested"
    # withdrawn before this change, sent once: the request number says so
    gone = {"id": "A", "state": "withdrawn", "requestNumber": 3, "history": []}
    assert rs.reopen(gone, ACTOR, at(6))["state"] == "requested"


def test_sent_to_is_never_guessed() -> None:
    ask = sent()
    assert rs.sent_to(ask) == []
    assert rs.sent_to({**ask, "client_contacts": ["c1"]}) == []  # tagged is not sent to
    old = {**ask, "sentMessage": {"recipients": [{"contactId": "c1", "name": "Old Name", "email": None}]}}
    assert rs.sent_to(old) == ["Old Name"]
    assert rs.sent_to(old, {"c1": "New Name"}) == ["New Name"]
    assert rs.sent_to({**old, "sentTo": [{"contactId": "c2", "name": "Second"}]}) == ["Second"]
    assert rs.sent_to({**old, "state": "not_yet_sent"}) == []


ODD = [
    {},
    {"category": "cat-ffffffffffff"},  # a category since deleted
    {"category": "stationary:gone-fuel"},
    {"category": "verification:stationary:gone-fuel"},
    {"category": "root:documents"},
    {"category": "methodology:scope2"},
    {"category": "methodology:factors"},
    {"category": 7},
    {"source": {"origin": "calculation_line", "lineKey": "deleted|line"}},
    {"source": {"origin": "workspace_document", "documentId": "document::gone"}},
    {"source": {"origin": "methodology_row", "fieldKey": "ghost"}},
    {"source": None},
]


@pytest.mark.parametrize("odd", ODD)
def test_no_request_vanishes(odd: dict[str, Any]) -> None:
    ask = {"id": "A", "state": "requested", "history": [], **odd}
    context = rts.DocumentContext(lines=[], docs={})
    found = []
    for tab in rts.TABS:
        tree = rts.build_tree(tab, None, [ask], context)
        found += [(tab, n["key"]) for n in [*rts.walk(tree["nodes"]), tree["uncategorised"]]
                  for _ in n["requests"]]
    assert len(found) == 1, found
    assert found[0][1] != "root:documents"
    assert sum(c["statusCounts"]["all"] for c in rts.tab_counts([ask], {}, {}).values()) == 1


def test_the_documents_sub_tab_ends_with_the_unassigned_folders_in_the_supporting_tabs_order() -> None:
    keys = [n["key"] for n in rts.documents_nodes([])]
    assert keys[0] == "block:summary" and keys[-2:] == ["supporting:unassigned", "block:unassigned"]


def test_the_portal_names_verification_fuels_and_older_keys() -> None:
    labels = portal._category_labels({})
    assert portal._category_of({"category": "verification:stationary:natural-gas"}, labels)[1] == "Natural gas"
    for old in ("root:documents", "methodology:scope2", "methodology:factors"):
        assert portal._category_of({"category": old}, labels)[1] != "Other requests", old


def test_the_migration_gives_up_on_a_lock_instead_of_queueing(monkeypatch: pytest.MonkeyPatch) -> None:
    path = Path(__file__).parents[2] / "migrations" / "versions" / "0066_request_client_response.py"
    spec = importlib.util.spec_from_file_location("m0066", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    op = MagicMock()
    monkeypatch.setattr(module, "op", op)
    module.upgrade()
    assert "SET LOCAL lock_timeout" in str(op.mock_calls[0])
