"""The script that asks the real model, run whole with a scripted model in its place. No AI call is made."""

from __future__ import annotations

import asyncio

import pytest

from backend.app.api import assistant
from backend.scripts import ask_eval
from backend.tests.db.test_ask_sustentra_db import FakeModel, fact, tools, use
from backend.tests.db.test_engagements import _admin, pytestmark, seeded  # noqa: F401 - another module may have left its own organizations


def test_it_prints_each_question_its_answer_and_why_something_was_left_out(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    final = {"facts": [fact("eng:setup", field="period"), fact("doc:NOPE")]}
    use(monkeypatch, FakeModel(tools(("get_engagement", {}), ("list_documents", {})), final, final, final))
    limits = assistant.MAX_PER_MINUTE
    outcomes = ask_eval.run(["How many bills does {a} have?"], 1, 5.0)
    out = capsys.readouterr().out
    assert sum(outcomes.values()) == 1 and "{a}" not in out and "1. How many bills does" in out
    assert '{"ts"' not in out and "can pass it by one call at most" in out  # no log lines in between
    assert out.startswith("WHAT IS TRUE OF THE MADE-UP ENGAGEMENT") and "NOT ACCEPTED" in out and "As the app works it out: Scope 1 " in out
    assert "| Reporting period: 01/01/25 to 12/31/25. [eng:setup]" in out and "picked: record of eng:setup (period)" in out
    assert "no sentence (unfit:record): Fact 2: No lookup of this question returned these ids: doc:NOPE" in out
    assert "source eng:setup (" in out and "second reading: answers, does not mislead, draft fine" in out
    for part in ("outcome: answered", "not shown because: ", "tokens: ", " s\n", "lookups: get_engagement, list_documents", "Cost: $0.08"):
        assert part in out, out
    assert assistant.MAX_PER_MINUTE == limits  # put back after the run


def test_planted_picks_go_to_the_second_reading_within_the_same_cap(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def no(content: str) -> dict[str, object]:
        return {"answers": False, "misleads": False, "draft_fine": True}

    for judge, said in ((None, "said yes"), (no, "said no")):
        model = FakeModel(cost=10_000, judge=judge)
        use(monkeypatch, model)
        ask_eval.run([], 1, 5.0, planted=6)
        out = capsys.readouterr().out
        assert f"6 wrong: {said}" in out and f"2 right: {said}" in out and len(model.judged) == 8 and "Cost: $0.08" in out, out
    use(monkeypatch, model := FakeModel(cost=10_000))
    ask_eval.run([], 1, 0.025, planted=6)
    out = capsys.readouterr().out
    assert len(model.judged) == 3 and "The cap is reached: 3 of 8 answers were read." in out  # 0.03: one call past it
    assert "2 wrong: said yes" in out and "1 right: said yes" in out and "Cost: $0.03." in out and "INCOMPLETE" in out  # mixed


def test_the_planted_part_runs_whatever_the_questions_cost(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The scripted lookups of the planted part are no cost, and the tests' own $1 a month does not stop them."""

    use(monkeypatch, model := FakeModel(tools(("get_engagement", {})), {"facts": [fact("eng:setup", field="period")]}, cost=500_000))
    outcomes = ask_eval.run(["One?"], 1, 5.0, planted=3)
    out = capsys.readouterr().out
    assert outcomes == {"answered": 1} and len(model.judged) == 1 + 4 and "3 wrong: said yes" in out and "Cost: $3.50." in out and "INCOMPLETE" not in out, out


@pytest.mark.parametrize("ends", [KeyboardInterrupt, RuntimeError])
def test_a_call_that_gave_no_reply_is_counted(ends: type[BaseException], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def judge(content: str) -> dict[str, object]:
        raise ends("x")

    use(monkeypatch, FakeModel(tools(("get_engagement", {})), {"facts": [fact("eng:setup", field="period")]}, cost=20_000, judge=judge))
    outcomes = ask_eval.run(["One?"], 1, 5.0)
    out = capsys.readouterr().out
    assert outcomes is not None and bool(outcomes["stopped early"]) is (ends is KeyboardInterrupt)
    assert "Cost: $0.06, with 1 call that gave no reply, counted at $0.0200 each" in out, out


def test_the_tally_and_the_cost_are_printed_when_the_cap_is_reached_or_the_run_breaks(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    final = {"facts": [fact("eng:setup", field="period")]}
    use(monkeypatch, FakeModel(tools(("get_engagement", {})), final, cost=10_000))
    outcomes = ask_eval.run(["One?", "Two?", "Three?"], 1, 0.02, planted=3)
    out = capsys.readouterr().out
    assert outcomes is not None and outcomes[ask_eval.CAPPED] and "Two?" not in out and "The cap is reached: 1 of 3 questions were asked" in out
    assert "Cost: $0.02" in out and "INCOMPLETE" in out
    use(monkeypatch, FakeModel(tools(("get_engagement", {})), final, cost=10_000))
    monkeypatch.setattr(ask_eval._Watch, "tell", lambda *_: 1 / 0)
    outcomes = ask_eval.run(["One?", "Two?"], 1, 5.0)
    out = capsys.readouterr().out
    assert outcomes is not None and outcomes["stopped early"] == 1 and "The run stopped early (ZeroDivisionError" in out and "Cost: $0.03" in out


def test_it_does_not_delete_a_database_that_holds_another_organization(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    use(monkeypatch, FakeModel())
    theirs = "aaaaaaaa-0000-0000-0000-00000000beef"
    asyncio.run(_admin("INSERT INTO organizations (id, name, slug) VALUES ($1, 'Someone', 'someone')", theirs))
    try:
        assert ask_eval.run(["How many bills?"], 1, 5.0) is None
        assert "Nothing was deleted" in capsys.readouterr().err
        assert asyncio.run(_admin("SELECT count(*) AS n FROM organizations WHERE id = $1", theirs))[0]["n"] == 1
    finally:
        asyncio.run(_admin("DELETE FROM organizations WHERE id = $1", theirs))
