"""The script that asks the real model: where it may not run, and its limits. Nothing is asked here."""

from __future__ import annotations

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
