# ruff: noqa: F811
"""A record accepted with a single date: the date the reviewer took out is gone from every reader; a re-read with another
end date leaves the Accept, one with another start date or quantity undoes it; and a period nobody decided is ignored
in matching a decision only where an Accept took it out."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

import pytest

from backend.tests.db.test_document_record_db import (  # noqa: F401
    DOC, _engagement, _service, add_document, co2, make_engagement, put, record_of, rows_of, seeded, split_document,
    store, total_co2, url,
)
from backend.tests.db.test_engagements import BASE, ORG_A, call, pytestmark  # noqa: F401
from backend.app.core.s1_scope import S1Scope, scoped


def accept_date(engagement_id: str, date: str, number: Any = None) -> None:
    page = record_of(engagement_id)
    quantity = page["record"]["quantity"]
    body = {**page["record"], "date_kind": "date", "date": date, "period_start": None, "period_end": None,
            "quantity": quantity if number is None else {**quantity, "number": number}}
    for _ in range(2):  # after a re-read the first Accept says what changed, and is pressed again
        saved = put(engagement_id, {**body, "version": record_of(engagement_id)["version"]})
        assert saved.status_code == 200, saved.text
        answer = call("POST", url(engagement_id, "/accept"), "a_member", {"version": saved.json()["version"]})
        if answer.status_code != 409:
            break
    assert answer.status_code == 200 and answer.json()["accepted"], answer.text


def reread(store: Any, **over: Any) -> None:
    """The one-record document is read again, with these values changed."""

    again = copy.deepcopy(store.results[DOC][-1])
    for item in again["items"]:
        if item["field_name"] in over:
            item["normalized_value"] = over[item["field_name"]]
    again["created_at"] = datetime.now(UTC).isoformat()
    store.results[DOC].append(again)


def recalculated(store: Any, engagement_id: str) -> dict[str, Any]:
    settings = call("GET", f"{BASE}/{engagement_id}", "a_member").json()["settings"]
    with scoped(S1Scope.tenant(ORG_A)):
        return _service(store).recalculate({**_engagement(), "id": engagement_id, "settings": settings},
                                           lambda record: True)


def shown_dates(engagement_id: str) -> tuple[list[tuple[Any, Any]], list[tuple[Any, Any]]]:
    """(the Evidence tree's rows, the line schedules' values): each one's period."""

    tree = call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member").json()
    found = [n for s in tree["blocks"]["supporting"]["scopes"] for c in s["categories"]
             for level2 in c["level2s"] for n in level2["lines"] if n["documents"]]
    rows = [(d["period_start"], d["period_end"]) for n in found for d in n["documents"]]
    values = []
    for n in found:
        schedule = call("GET", f"{BASE}/{engagement_id}/calculation-lines/{n['line']['key']}/schedule", "a_member")
        assert schedule.status_code == 200, schedule.text
        values += [(v["service_period_start"], v["service_period_end"]) for v in schedule.json()["values"]]
    return rows, values


@pytest.mark.parametrize("date", ["2025-01-15", "2025-03-10", "2024-12-15"])
def test_the_tree_the_schedule_and_the_checks_read_the_one_date(store: Any, date: str) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)  # read: 2025-01-01 to 2025-01-31
    accept_date(engagement_id, date)
    rows, values = shown_dates(engagement_id)
    assert rows == [(date, date)] and values == [(date, date)]
    found = recalculated(store, engagement_id)
    said = " ".join(n["message"] for n in [*found["needs_input"], *found["quality_checks"]])
    assert "2025-01-31" not in said, said  # no check knows the end that was taken out
    if date == "2024-12-15":
        assert any(f["trigger"] == "outside_period" for f in found["quality_checks"]), found["quality_checks"]


@pytest.mark.parametrize("new_end, shown", [
    ("2025-02-02", ("2025-01-01", "2025-02-02")),
    ("2024-12-01", ("2025-01-01", "2025-01-01")),  # the read's own end is before its start: the start alone
])
def test_after_a_reread_ends_an_accept_the_dates_are_the_reads(
        store: Any, new_end: str, shown: tuple[str, str]) -> None:
    """The quantity changed too, so the Accept ends. The reviewer's one date and the end the read now gives were never
    one period."""

    engagement_id = make_engagement()
    add_document(store, engagement_id)
    accept_date(engagement_id, "2025-03-10")
    reread(store, service_period_end=new_end, activity_quantity=140)
    assert co2(store, engagement_id) == 0  # the Accept no longer counts
    rows, values = shown_dates(engagement_id)
    assert rows == [shown] and values in ([shown], [])
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member", {}).status_code == 200  # as on staging
    accept_date(engagement_id, "2025-03-10")
    assert shown_dates(engagement_id)[0] == [("2025-03-10", "2025-03-10")] and co2(store, engagement_id) == total_co2(140)


@pytest.mark.parametrize("new_end", ["2025-02-02", "2024-12-01"])
def test_a_reread_with_another_end_date_leaves_the_accept(store: Any, new_end: str) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    accept_date(engagement_id, "2025-01-15")
    reread(store, service_period_end=new_end)
    assert record_of(engagement_id)["accepted"] and co2(store, engagement_id) == total_co2(100)
    assert shown_dates(engagement_id)[0] == [("2025-01-15", "2025-01-15")]


@pytest.mark.parametrize("lost", [("service_period_end",), ("service_period_start", "service_period_end")])
def test_a_reread_that_finds_no_date_leaves_the_accepted_date_shown(store: Any, lost: tuple[str, ...]) -> None:
    """A date the read no longer gives has not come back: the record stays accepted, counted and dated as accepted."""

    engagement_id = make_engagement()
    add_document(store, engagement_id)
    accept_date(engagement_id, "2025-03-10")
    reread(store, **dict.fromkeys(lost))
    assert co2(store, engagement_id) == total_co2(100)
    rows, values = shown_dates(engagement_id)
    assert rows == [("2025-03-10", "2025-03-10")] and values == rows
    found = recalculated(store, engagement_id)
    said = " ".join(n["message"] for n in [*found["needs_input"], *found["quality_checks"]])
    assert "no accepted service period" not in said, said


def test_a_mobile_record_with_no_transaction_date_read_is_dated_by_the_accepted_period(store: Any) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [{"fuel_type": "diesel", "activity_quantity": (100, "gal"), "activity_unit": "gal",
                                    "transaction_date": None, "facility_name": "Kent Cannery"}],
            canonical="CT-S1-MOBFUEL")
    page = record_of(engagement_id)
    saved = put(engagement_id, {**page["record"], "date_kind": "period", "date": None, "period_start": "2025-03-01",
                                "period_end": "2025-03-31", "version": page["version"]})
    assert saved.status_code == 200, saved.text
    assert call("POST", url(engagement_id, "/accept"), "a_member",
                {"version": saved.json()["version"]}).status_code == 200
    assert shown_dates(engagement_id)[0] == [("2025-03-01", "2025-03-31")]


def test_a_mobile_record_switched_between_a_date_and_a_period_shows_only_what_it_has(store: Any) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [{"fuel_type": "diesel", "activity_quantity": (100, "gal"), "activity_unit": "gal",
                                    "transaction_date": "2025-05-05", "facility_name": "Kent Cannery"}],
            canonical="CT-S1-MOBFUEL")
    page = record_of(engagement_id)
    saved = put(engagement_id, {**page["record"], "date_kind": "period", "date": None, "period_start": "2025-03-01",
                                "period_end": "2025-03-31", "version": page["version"]})
    assert saved.status_code == 200, saved.text
    assert call("POST", url(engagement_id, "/accept"), "a_member",
                {"version": saved.json()["version"]}).status_code == 200
    rows, values = shown_dates(engagement_id)
    assert rows == [("2025-03-01", "2025-03-31")] and values == rows
