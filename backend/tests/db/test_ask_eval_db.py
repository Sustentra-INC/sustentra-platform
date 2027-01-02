"""The script that asks the real model, run whole with a scripted model in its place. No AI call is made."""

from __future__ import annotations

import pytest

from backend.app.api import assistant
from backend.scripts import ask_eval
from backend.tests.db.test_ask_sustentra_db import FakeModel, says, tools, use
from backend.tests.db.test_engagements import pytestmark  # noqa: F401


def test_it_prints_each_question_its_answer_and_why_something_was_left_out(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    final = {"statements": [says("The engagement's documents were listed.", "eng:setup"), says("Scope 1 is 999,999 t CO2e.", "eng:setup")]}
    use(monkeypatch, FakeModel(tools(("get_engagement", {}), ("list_documents", {})), final, final, final))
    limits = assistant.MAX_PER_MINUTE
    outcomes = ask_eval.run(["How many bills does {a} have?"], 1, 5.0)
    out = capsys.readouterr().out
    assert sum(outcomes.values()) == 1 and "{a}" not in out and "1. How many bills does" in out
    for part in ("outcome: ", "not shown because: ", "figure_not_in_source", "tokens: ", " s\n", "lookups: get_engagement, list_documents"):
        assert part in out, out
    assert "999,999" not in out and assistant.MAX_PER_MINUTE == limits  # put back after the run
