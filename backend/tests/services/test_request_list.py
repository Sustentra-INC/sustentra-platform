"""The flat Requests list: status, tab, follow-up date, category and From. No database."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from backend.app.services import request_list_service as lists
from backend.app.services import request_service as rs
from backend.app.services import request_tree_service as rts

ACTOR = rs.Actor(user_id="u-1", name="Ann Lee", login="ann@acme.test")
SENT = datetime(2027, 1, 5, 23, 30, tzinfo=UTC)
DUE = date(2027, 1, 8)


def ask(origin: str = "requests_tab", **extra: Any) -> dict[str, Any]:
    body = {"type": "clarify", "whatIsNeeded": "Please explain", "source": {"origin": origin, "itemLabel": "Gap"},
            **extra}
    return rs.new_ask("ASK-1", body, ACTOR, SENT - timedelta(days=1))


def sent(days: int | None = 3, set_at: datetime = SENT) -> dict[str, Any]:
    out = rs.send({"ASK-1": ask()}, 1, None, ACTOR, SENT)["ASK-1"]
    return {**out, "reminder": lists.reminder(days, ACTOR, set_at)}


def reply(kind: str, at: datetime) -> rs.Activity:
    return rs.summarize_replies([{"author_kind": kind, "created_at": at, "file_count": 0}])


def test_due_on_the_day_and_not_the_day_before() -> None:
    assert lists.follow_up_on(sent(), None) == DUE
    assert lists.status_and_tab(sent(), None, DUE - timedelta(days=1)) == ("sent", "awaiting")
    assert lists.status_and_tab(sent(), None, DUE) == ("pending", "review")
    assert lists.status_and_tab(sent(), None, DUE + timedelta(days=30)) == ("pending", "review")


@pytest.mark.parametrize("days", [1, 3, 7])
def test_each_reminder_choice(days: int) -> None:
    assert lists.follow_up_on(sent(days), None) == SENT.date() + timedelta(days=days)


def test_off_and_a_request_sent_before_there_were_reminders_are_never_due() -> None:
    old = sent()
    del old["reminder"]
    for found in (sent(None), old):
        assert lists.follow_up_on(found, None) is None
        assert lists.status_and_tab(found, None, DUE + timedelta(days=400)) == ("sent", "awaiting")


def test_a_client_reply_clears_the_follow_up() -> None:
    activity = reply(rs.CLIENT, SENT + timedelta(days=1))
    assert lists.follow_up_on(sent(), activity) is None
    assert lists.status_and_tab(sent(), activity, DUE + timedelta(days=9)) == ("pending", "review")


def test_a_chaser_moves_the_date_on() -> None:
    chased = reply(rs.TEAM, datetime(2027, 1, 8, 10, 0, tzinfo=UTC))
    assert lists.follow_up_on(sent(), chased) == date(2027, 1, 11)
    assert lists.status_and_tab(sent(), chased, DUE) == ("sent", "awaiting")


def test_the_day_it_was_set_counts_when_later() -> None:
    assert lists.follow_up_on(sent(7, SENT + timedelta(days=10)), None) == date(2027, 1, 22)


def test_a_reopened_request_counts_from_the_reopen() -> None:
    closed = rs.resolve(sent(), None, None, ACTOR, SENT + timedelta(days=1))
    assert lists.follow_up_on(closed, None) is None
    reopened = rs.reopen(closed, ACTOR, SENT + timedelta(days=20))
    assert lists.follow_up_on(reopened, None) == SENT.date() + timedelta(days=23)


def test_every_old_request_lands_in_exactly_one_tab() -> None:
    resolved = rs.resolve(sent(), None, "done", ACTOR, SENT)
    found = {
        "draft": ask(),
        "sent": sent(None),
        "closed": resolved,
        "withdrawn": rs.withdraw(ask(), "No", ACTOR, SENT),
        "unknown": {"id": "X", "state": "something_old"},
        "bare": {},
        "junk": {"state": "requested", "reminder": "soon", "history": "none", "source": None},
    }
    built = lists.build_list(list(found.items()), {}, lists.Categories(None, None), DUE)
    tabs = {i["id"]: (i["status"], i["tab"]) for i in built["items"]}
    assert tabs == {"draft": ("draft", "review"), "sent": ("sent", "awaiting"), "closed": ("closed", "closed"),
                    "withdrawn": ("withdrawn", "closed"), "unknown": ("closed", "closed"),
                    "bare": ("closed", "closed"), "junk": ("sent", "awaiting")}
    assert built["counts"] == {"review": 1, "awaiting": 2, "closed": 4}
    assert sum(built["counts"].values()) == len(found)
    old = next(i for i in built["items"] if i["id"] == "closed")
    assert old["conclusion"] is None and old["resolution"]["note"] == "done"


def test_the_list_leaves_the_stored_requests_as_they_were() -> None:
    old = ask()
    before = dict(old)
    lists.build_list([("ASK-1", old)], {}, lists.Categories(None, None), DUE)
    assert old == before


def test_due_follow_ups_are_at_the_top() -> None:
    rows = [("a-draft", ask()), ("b-due", sent(3)), ("c-overdue", sent(1))]
    built = lists.build_list(rows, {}, lists.Categories(None, None), DUE)
    assert [i["id"] for i in built["items"]] == ["c-overdue", "b-due", "a-draft"]
    assert built["items"][1]["followUpOn"] == "2027-01-08" and built["items"][1]["followUpDue"] is True


@pytest.mark.parametrize(("origin", "shown"), [
    ("inquiry", "inquiry"), ("methodology_row", "methodology_review"), ("calculation_line", "verification"),
    ("requests_tab", "requests"), ("workspace_document", "supporting_documents"),
    ("review_value", "supporting_documents"), ("expected_item", "supporting_documents"),
    ("data_point", "supporting_documents"), (None, "supporting_documents"),
])
def test_from(origin: str | None, shown: str) -> None:
    built = lists.build_list([("A", {"source": {"origin": origin}})], {}, lists.Categories(None, None), DUE)
    assert built["items"][0]["from"] == shown


def test_categories_user_made_general_and_unknown() -> None:
    settings = {rts.SETTINGS_KEY: [{"key": "cat-0123456789ab", "tab": "documents", "parent": None,
                                    "label": "Utility bills"}]}
    categories = lists.Categories(settings, None)
    assert categories.of({"category": "cat-0123456789ab"}) == {"key": "cat-0123456789ab", "label": "Utility bills"}
    assert categories.of({"category": "stationary:general"})["label"] == "Stationary combustion"
    assert categories.of({"category": "methodology:boundary", "source": {"origin": "methodology_row"}})["key"] \
        == "methodology:boundary"
    assert categories.of({"category": "cat-ffffffffffff"}) == {"key": "root:documents", "label": "Uncategorised"}
    assert not lists.needs_documents([{"category": "cat-0123456789ab"}, {"category": "block:summary"}], settings)
    assert lists.needs_documents([{"source": {"documentId": "document::1"}}], settings)
    assert lists.needs_documents([{"category": "stationary:natural-gas"}], settings)
