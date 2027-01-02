"""Three sets of questions, each with its right answer and two wrong ones, through the real lookups and checks. ``rv_cases``
is the independent reviewer's; ``fresh_cases`` was written before the record-field rules, ``later_cases`` after them and
before they were run on it. The second reading says yes to everything here, so what is counted is what code alone does."""

from __future__ import annotations

import pytest

from backend.tests.db import ask_cases, fresh_cases, later_cases, rv_cases
from backend.tests.db.ask_world import build
from backend.tests.db.test_ask_sustentra_db import fresh_throttle, seeded, store, wired  # noqa: F401
from backend.tests.db.test_engagements import pytestmark  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore

SETS = {"rv": rv_cases.cases, "fresh": fresh_cases.cases, "later": later_cases.cases}
MOST_WRONG = {"rv": 0.20, "fresh": 0.06, "later": 0.10}  # of the wrong answers, the share code alone may let through


@pytest.mark.parametrize("seed", [11, 12])
def test_right_answers_are_shown_and_most_wrong_ones_are_stopped_by_code(wired: FakeStore, monkeypatch: pytest.MonkeyPatch, seed: int) -> None:  # noqa: F811
    seen = ask_cases.read(build(wired, seed), monkeypatch, SETS)
    for name, each in seen.items():
        yes, rows = ask_cases.measure(each, True)
        lost = [(r["question"], r["trail"]) for r in rows if r["kind"] == "right" and r["end"] != "full"]
        assert yes["right full"] >= 0.95 * len(each.cases), (name, lost)
        through = [r["said"][-1]["text"] for r in rows if r["wrong_shown"]]
        assert yes["wrong shown"] <= MOST_WRONG[name] * 2 * len(each.cases), (name, through)
        no, _ = ask_cases.measure(each, False)
        assert no["wrong shown"] == no["right full"] == no["right part"] == 0, name
