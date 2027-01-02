"""The script that asks the real model, run whole with a scripted model in its place. No AI call is made."""

from __future__ import annotations

import asyncio
import json

import pytest

from backend.app.api import assistant
from backend.scripts import ask_eval
from backend.tests.db.test_ask_sustentra_db import FakeModel, says, tools, use
from backend.tests.db.test_engagements import _admin, pytestmark, seeded  # noqa: F401 - another module may have left its own organizations


def test_it_prints_each_question_its_answer_and_why_something_was_left_out(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    final = {"statements": [says("The engagement's documents were listed.", "eng:setup"), says("Scope 1 is 999,999 t CO2e.", "eng:setup")]}
    use(monkeypatch, FakeModel(tools(("get_engagement", {}), ("list_documents", {})), final, final, final))
    limits = assistant.MAX_PER_MINUTE
    outcomes = ask_eval.run(["How many bills does {a} have?"], 1, 5.0)
    out = capsys.readouterr().out
    assert sum(outcomes.values()) == 1 and "{a}" not in out and "1. How many bills does" in out
    assert '{"ts"' not in out and "can pass it by one call at most" in out  # no log lines in between
    assert 'held back (answer 1, statement 2, figure_not_in_source): "Scope 1 is 999,999 t CO2e."' in out
    assert "source eng:setup (" in out and '"facilities"' in out and "second reading: 1 yes" in out
    for part in ("outcome: ", "not shown because: ", "figure_not_in_source", "tokens: ", " s\n", "lookups: get_engagement, list_documents"):
        assert part in out, out
    assert assistant.MAX_PER_MINUTE == limits  # put back after the run


def test_planted_statements_go_to_the_second_reading_within_the_same_cap(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def no(content: str) -> dict[str, object]:
        return {"rest_misleads": False, "verdicts": [{"statement": s["statement"], "follows": False} for s in json.loads(content)["statements"]]}

    for judge, cap, said in ((None, 5.0, "6 wrong, let through by code: said yes"), (no, 5.0, "6 wrong, let through by code: said no")):
        model = FakeModel(cost=10_000, judge=judge)
        use(monkeypatch, model)
        ask_eval.run([], 1, cap, planted=6)
        out = capsys.readouterr().out
        assert said in out and "2 right: said" in out and len(model.judged) == 8 and "Cost: $0.08" in out, out
    use(monkeypatch, model := FakeModel(cost=10_000))
    ask_eval.run([], 1, 0.025, planted=6)
    assert len(model.judged) == 3 and "The cap is reached." in capsys.readouterr().out  # 0.03: one call past it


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
