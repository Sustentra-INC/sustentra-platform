"""The flat Requests list: status, tab, follow-up date, category and From. No database."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, tzinfo
from types import SimpleNamespace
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
    assert categories.of({"category": "cat-ffffffffffff"}) == {
        "key": "supporting:unassigned", "label": "Unassigned supporting evidence"}
    assert not lists.needs_documents([{"category": "cat-0123456789ab"}, {"category": "block:summary"}], settings)
    assert lists.needs_documents([{"source": {"documentId": "document::1"}}], settings)
    assert lists.needs_documents([{"category": "stationary:natural-gas"}], settings)


CHICAGO = lists.zone_of("America/Chicago")


def due_on(sent_at: datetime, days: int = 3, zone: tzinfo = CHICAGO) -> date | None:
    body = rs.send({"ASK-1": ask()}, 1, None, ACTOR, sent_at)["ASK-1"]
    return lists.follow_up_on({**body, "reminder": lists.reminder(days, ACTOR, sent_at)}, None, zone)


def status_at(sent_at: datetime, now: datetime, zone: tzinfo = CHICAGO) -> str:
    body = rs.send({"ASK-1": ask()}, 1, None, ACTOR, sent_at)["ASK-1"]
    body = {**body, "reminder": lists.reminder(3, ACTOR, sent_at)}
    return lists.status_and_tab(body, None, now.astimezone(zone).date(), zone)[0]


def local(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=CHICAGO).astimezone(UTC)  # type: ignore[misc, arg-type]


def test_an_evening_send_counts_from_the_senders_own_day() -> None:
    sent_at = local(2026, 12, 31, 20, 32)
    assert sent_at.date() == date(2027, 1, 1)  # already next year in UTC
    assert due_on(sent_at) == date(2027, 1, 3) and due_on(sent_at, zone=UTC) == date(2027, 1, 4)
    assert status_at(sent_at, local(2027, 1, 2, 23, 59)) == "sent"
    assert status_at(sent_at, local(2027, 1, 3, 0, 0)) == "pending"


@pytest.mark.parametrize(("sent_at", "due"), [
    (local(2027, 1, 5, 23, 59), date(2027, 1, 8)),
    (local(2027, 1, 6, 0, 0), date(2027, 1, 9)),
    (local(2027, 1, 30, 21, 0), date(2027, 2, 2)),   # month end
    (local(2027, 2, 27, 21, 0), date(2027, 3, 2)),
    (local(2028, 2, 27, 21, 0), date(2028, 3, 1)),   # leap year
    (local(2027, 3, 12, 23, 30), date(2027, 3, 15)),  # clocks go forward on 14 March
    (local(2027, 11, 5, 23, 30), date(2027, 11, 8)),  # clocks go back on 7 November
])
def test_midnight_month_end_and_clock_changes(sent_at: datetime, due: date) -> None:
    assert due_on(sent_at) == due
    midnight = local(due.year, due.month, due.day, 0, 0)
    assert status_at(sent_at, midnight - timedelta(minutes=1)) == "sent"
    assert status_at(sent_at, midnight) == "pending"


@pytest.mark.parametrize("name", [None, "", "Mars/Olympus", "America", "../etc/passwd", "/etc/localtime", "a\x00b",
                                  "x" * 5000, "zone.tab"])
def test_a_missing_or_unknown_zone_is_utc(name: str | None) -> None:
    assert lists.zone_of(name) is UTC


def test_the_list_uses_the_viewers_zone() -> None:
    body = rs.send({"ASK-1": ask()}, 1, None, ACTOR, local(2026, 12, 31, 20, 32))["ASK-1"]
    body = {**body, "reminder": lists.reminder(3, ACTOR, local(2026, 12, 31, 20, 32))}
    built = lists.build_list([("ASK-1", body)], {}, lists.Categories(None, None), date(2027, 1, 3), CHICAGO)
    assert (built["items"][0]["followUpOn"], built["items"][0]["followUpDue"]) == ("2027-01-03", True)
    assert built["counts"]["review"] == 1


@pytest.mark.parametrize("extra", [
    {"category": "verification:stationary:natural_gas"},  # raised on a calculation line in Verification
    {},  # raised on the line's page: no stored category, no document
])
def test_a_calculation_line_request_reads_the_evidence_data_for_its_category(extra: dict[str, Any]) -> None:
    one = {**ask("calculation_line"), "source": {"origin": "calculation_line", "lineKey": "line-1"}, **extra}
    assert lists.needs_documents([one], {}) is True
    line = SimpleNamespace(key="line-1", category="stationary", level2="natural_gas", level2_label="Natural gas")
    found = lists.Categories({}, rts.DocumentContext(lines=[line], docs={})).of(one)  # type: ignore[list-item]
    assert found == {"key": extra.get("category", "stationary:natural_gas"), "label": "Natural gas"}
