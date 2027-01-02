"""The script that asks the real model: where it may not run, and its limits. Nothing is asked here."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from backend.scripts import ask_eval

LOCAL = {"TEST_DATABASE_URL": "postgresql+asyncpg://o@127.0.0.1:5/x", "TEST_APP_DATABASE_URL": "postgresql+asyncpg://a@localhost:5/x",
         "TEST_DB_DISPOSABLE": "1", "ANTHROPIC_API_KEY": "not-a-key"}


def test_it_may_run_on_a_throwaway_database_of_this_machine() -> None:
    assert ask_eval.refusal(LOCAL) == ""
    assert ask_eval.refusal({**LOCAL, "TEST_DATABASE_URL": "postgresql://o:p%40ss@127.0.0.1:5/x?ssl=disable"}) == ""


@pytest.mark.parametrize("change", [
    {"ENVIRONMENT": "production"}, {"ENVIRONMENT": "staging"}, {"ENVIRONMENT": " Production "}, {"ENVIRONMENT": "prod"},
    {"TEST_DATABASE_URL": "postgresql+asyncpg://o@db.example.com/x"}, {"TEST_APP_DATABASE_URL": ""}, {"TEST_DATABASE_URL": "postgresql+asyncpg://o@127.0.0.1:5/x?host=db.example.com"},
    {"TEST_DATABASE_URL": "postgresql+asyncpg://o@127.0.0.1:5/x?ssl=disable&HOST=db.example.com"}, {"TEST_APP_DATABASE_URL": "postgresql://a@localhost/x?hostaddr=10.0.0.1"},
    {"TEST_DATABASE_URL": "postgresql://o@db.example.com,127.0.0.1/x"}, {"TEST_DATABASE_URL": "postgresql://o@127.0.0.1:5,db.example.com:5/x"},
    {"TEST_DATABASE_URL": "postgresql://o@%2Fvar%2Frun/x"}, {"TEST_DATABASE_URL": "postgresql://o@127.0.0.1:port/x"}, {"TEST_DATABASE_URL": "postgresql://o@/x?service=prod"},
    {"TEST_DB_DISPOSABLE": "0"},
    {"ANTHROPIC_API_KEY": " "}])
def test_it_refuses_to_run_anywhere_else(change: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    env = {**LOCAL, **change}
    assert ask_eval.refusal(env)
    for name in ("ENVIRONMENT", *LOCAL):
        monkeypatch.setenv(name, env.get(name, ""))
    monkeypatch.setattr(ask_eval, "run", lambda *_: pytest.fail("it ran"))
    assert ask_eval.main([]) == 2


def test_the_number_of_questions_is_limited(tmp_path: Path) -> None:
    path = tmp_path / "q.txt"
    path.write_text("# a remark\n\n" + "\n".join(f"Question {n}?" for n in range(100)))
    assert ask_eval.questions(path, 3) == ["Question 0?", "Question 1?", "Question 2?"]
    assert len(ask_eval.questions(path, 1000)) == ask_eval.MAX_QUESTIONS and ask_eval.questions(path, -1) == []
    assert len(ask_eval.questions(ask_eval.QUESTIONS, 1000)) == 25


@pytest.mark.parametrize("given", [[], ["--max-usd", "0"], ["--max-usd", "5.01"], ["--max-usd", "nan"]])
def test_the_cap_is_always_given_and_at_most_five_dollars(given: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for name in ("ENVIRONMENT", *LOCAL):
        monkeypatch.setenv(name, LOCAL.get(name, ""))
    monkeypatch.setattr(ask_eval, "run", lambda *_: pytest.fail("it ran"))
    assert ask_eval.main(given) == 2 and "--max-usd" in capsys.readouterr().err


@pytest.mark.parametrize(("outcomes", "code"), [({"answered": 2}, 0), ({"answered": 1, ask_eval.CAPPED: 1}, 1), ({"stopped early": 1}, 1), ({"answered": 3, ask_eval.FAILED: 1}, 1), (None, 2)])
def test_a_run_that_is_cut_short_says_so_in_its_exit_code(outcomes: dict[str, int] | None, code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ENVIRONMENT", *LOCAL):
        monkeypatch.setenv(name, LOCAL.get(name, ""))
    monkeypatch.setattr(ask_eval, "run", lambda *_: None if outcomes is None else Counter(outcomes))
    assert ask_eval.main(["--max-usd", "2"]) == code
