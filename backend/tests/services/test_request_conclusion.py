"""Closing a request with a result (Requests sheet 29 Dec, B21 and A35 rules 11 to 16). No database."""

from __future__ import annotations

import copy
import itertools
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.api.request_conclusion import ConcludeBody
from backend.app.api.request_list import ReminderBody
from backend.app.api.requests import RequestResolve, RequestSend
from backend.app.services import request_conclusion as rc
from backend.app.services import request_service as rs

ACTOR = rs.Actor(user_id="u-1", name="Ann Lee", login="ann@acme.test")
AT = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)
BODY = {"type": "clarify", "whatIsNeeded": "Please explain the gap",
        "source": {"origin": "requests_tab", "itemLabel": "August gap"}}

# The sheet's seven, word for word: (answers) -> (result, export wording, goes to Findings)
SHEET = [
    (("no_issue", None, None), "No issue", "Clarification resolved", False),
    (("misstatement", True, None), "Corrected misstatement", "Misstatement, corrected", False),
    (("misstatement", False, False), "Immaterial misstatement", "Misstatement, not corrected, not material", False),
    (("misstatement", False, True), "Material misstatement", "Material misstatement, not corrected", True),
    (("nonconformity", True, None), "Corrected nonconformity", "Nonconformity, corrected", False),
    (("nonconformity", False, None), "Open nonconformity", "Nonconformity, not corrected", True),
    (("no_evidence", None, None), "No evidence", "Evidence not obtained", True),
]


def draft() -> dict[str, Any]:
    return rs.new_ask("ASK-1", BODY, ACTOR, AT)


def sent() -> dict[str, Any]:
    return rs.send({"ASK-1": draft()}, 1, None, ACTOR, AT)["ASK-1"]


def close(ask: dict[str, Any], answers: tuple[Any, ...] = ("no_issue", None, None), reason: str = "Bill received",
          at: datetime = AT) -> dict[str, Any]:
    outcome, corrected, material = answers
    return rc.conclude(ask, outcome=outcome, corrected=corrected, material=material, reason=reason,
                       drafted_by_ai=False, actor=ACTOR, at=at)


@pytest.mark.parametrize(("answers", "label", "prints_as", "findings"), SHEET)
def test_each_of_the_seven_results(answers: tuple[Any, ...], label: str, prints_as: str, findings: bool) -> None:
    closed = close(sent(), answers, reason="  The client explained it.  ")
    assert closed["state"] == rs.RESOLVED and closed["resolution"]["note"] is None
    assert closed["conclusion"]["reason"] == "The client explained it." and closed["conclusion"]["by"] == "Ann Lee"
    shown = rc.public(closed)
    assert shown is not None
    assert (shown["label"], shown["printsAs"], shown["toFindings"]) == (label, prints_as, findings)
    assert closed["history"][-1]["kind"] == "resolved"


def test_there_are_exactly_seven_results() -> None:
    assert len(rc.RESULTS) == 7 and {r.label for r in rc.RESULTS.values()} == {row[1] for row in SHEET}


def test_every_other_mix_of_answers_is_refused() -> None:
    allowed = {row[0] for row in SHEET}
    every = set(itertools.product(rc.OUTCOMES, (None, True, False), (None, True, False)))
    assert len(every - allowed) == 36 - 7
    for answers in every - allowed:
        ask = sent()
        with pytest.raises(rs.RequestInvalid, match="invalid_conclusion"):
            close(ask, answers)
        assert ask["state"] == rs.REQUESTED and "conclusion" not in ask


def test_the_reason_is_required() -> None:
    with pytest.raises(rs.RequestInvalid, match="reason_required"):
        close(sent(), reason="   ")


def test_a_draft_a_closed_and_a_withdrawn_request_cannot_be_closed() -> None:
    with pytest.raises(rs.RequestConflict, match="hasn't been sent yet"):
        close(draft())
    with pytest.raises(rs.RequestConflict, match="already closed"):
        close(close(sent()))
    with pytest.raises(rs.RequestConflict, match="withdrawn"):
        close(rs.withdraw(sent(), "Not needed", ACTOR, AT))


def test_a_reopen_takes_the_conclusion_off_and_keeps_it_in_the_history() -> None:
    closed = close(sent())
    before = copy.deepcopy(closed)
    reopened = rs.reopen(closed, ACTOR, AT + timedelta(days=1))
    assert "conclusion" not in reopened and rc.public(reopened) is None
    assert reopened["history"][-1]["conclusion"] == before["conclusion"] and closed == before
    again = rs.resolve(reopened, None, "closed on the old screen", ACTOR, AT + timedelta(days=2))
    assert rc.public(again) is None  # no result is carried over or made up


def test_an_old_closed_request_has_no_result() -> None:
    old = rs.resolve(sent(), None, "Uploaded", ACTOR, AT)
    assert "conclusion" not in old and rc.public(old) is None
    assert rc.public({**old, "conclusion": {"result": "something_else"}}) is None


INVISIBLE = ["\u200b", "\u200b\u200d\ufeff", "\u2060 \u00a0", "\u3164\u2800", "\u202e", "\ufe0f", "\x07"]


@pytest.mark.parametrize("reason", INVISIBLE)
def test_a_reason_of_invisible_characters_is_empty(reason: str) -> None:
    with pytest.raises(rs.RequestInvalid, match="reason_required"):
        close(sent(), reason=reason)
    with pytest.raises(ValidationError):
        ConcludeBody(outcome="no_issue", reason=reason)
    assert RequestResolve(note=reason).note is None


@pytest.mark.parametrize("reason", ["ok", "\U0001f44d", "\U0001f469\u200d\U0001f4bb", "3", "?", "\u6771"])
def test_anything_a_person_can_see_is_a_reason(reason: str) -> None:
    assert ConcludeBody(outcome="no_issue", reason=reason).reason == reason
    assert RequestResolve(note=reason).note == reason


@pytest.mark.parametrize("days", [True, False, 1.0, 3.0, "3", 2])
def test_the_reminder_takes_whole_numbers_only(days: Any) -> None:
    with pytest.raises(ValidationError):
        ReminderBody(days=days)
    with pytest.raises(ValidationError):
        RequestSend(askIds=["A"], reminderDays=days)


def test_the_reminder_choices() -> None:
    for days in (1, 3, 7, None):
        assert ReminderBody(days=days).days == days and RequestSend(askIds=["A"], reminderDays=days).reminderDays == days
    assert RequestSend(askIds=["A"]).reminderDays == 3
