"""206 questions, each with the facts a good answer picks, and thousands of picks made at random, through the real lookups and
the real loop. The second reading says yes to everything, so what is counted is what the server's own sentences do."""

from __future__ import annotations

import json
import os
import random

import pytest

from backend.app.services import ask_sentences
from backend.app.services import ask_sustentra as ask
from backend.tests.db import ask_cases
from backend.tests.db.ask_questions import questions
from backend.tests.db.ask_world import build
from backend.tests.db.test_ask_sustentra_db import fresh_throttle, seeded, store, wired  # noqa: F401
from backend.tests.db.test_engagements import pytestmark  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore

QUOTES = str.maketrans("", "", "“”")
FIELDS = ["", "reason", "Cost", "contacts", "period", "approach", "client", "gwp", "materiality", "nothing"]


def shows_of(ref: str, seen: ask_cases.Seen) -> list[str]:
    try:
        return list(ask_sentences._WRITERS[ask_sentences._kind(ref, seen.evidence, seen.records)])
    except ask_sentences.Unfit:
        return []


@pytest.mark.parametrize("seed", [11, 12])
def test_the_questions_are_answered_and_no_pick_gives_an_untrue_sentence(wired: FakeStore, monkeypatch: pytest.MonkeyPatch, seed: int) -> None:  # noqa: F811
    seen = ask_cases.read(build(wired, seed), monkeypatch)
    sets = questions(seen.world, seen.R)
    faults: list[dict[str, object]] = []
    log: list[dict[str, object]] = []
    scores: dict[str, tuple[int, int, int]] = {}
    for name, cases in sets.items():
        right = 0
        for question, picks, wanted in cases:
            if picks is None:
                continue
            out, trail = ask_cases.shown(seen, question, picks)
            bare = out.answer.translate(QUOTES)  # where a name must be in quotation marks, ``untrue`` looks
            assert "could not be shown" not in out.answer, out.answer
            lacks = [x for x in wanted if x.translate(QUOTES) not in bare]
            wrong = ask_cases.untrue(seen, out.answer)
            log.append({"set": name, "question": question, "status": out.status, "answer": out.answer, "lacks": lacks, "untrue": wrong, "trail": trail})
            right += out.status == "answered" and not lacks
            if lacks or wrong or out.status != "answered":
                faults.append(log[-1])
            # the second reading says no: nothing is shown
            assert ask_cases.shown(seen, question, picks, reading={"answers": False, "misleads": True, "draft_fine": False})[0].status == "unverified"
        scores[name] = (right, sum(1 for c in cases if c[1]), len(cases))
    rng, refs, told = random.Random(seed), sorted(seen.evidence.refs), 0
    lists = sorted(seen.evidence.lists)
    for _ in range(int(os.environ.get("ASK_PICKS", "1500"))):
        picks = []
        for _ in range(rng.choice((1, 1, 2))):  # mostly a fact the record has
            ref = rng.choice(rng.choice((refs, lists)))
            fit = shows_of(ref, seen)
            picks.append(([ref], rng.choice(fit if fit and rng.random() < 0.8 else ask_sentences.SHOWS), rng.choice(FIELDS)))
        if rng.random() < 0.3:  # two of a kind, which a comparison can take
            kind = rng.choice(("doc:", "calc:", "line:"))
            picks.append((rng.sample([r for r in refs if r.startswith(kind)], 2), "compare", ""))
        out, trail = ask_cases.shown(seen, "What is so?", picks)
        told += out.status == "answered"
        if wrong := ask_cases.untrue(seen, out.answer) if out.status == "answered" else []:
            faults.append({"picks": picks, "answer": out.answer, "untrue": wrong})
        assert out.status in ("answered", "unverified") and len(out.answer) <= ask.MAX_ANSWER + 400
    if path := os.environ.get("ASK_CASES_OUT"):
        with open(f"{path}.{seed}", "w", encoding="utf-8") as file:
            file.write("\n".join(json.dumps(x, ensure_ascii=False) for x in (*log, {"told": told}, *faults)))
    assert all(right >= 0.95 * with_picks and right >= 0.85 * every for right, with_picks, every in scores.values()), (scores, faults[:5])
    assert told > 0.2 * int(os.environ.get("ASK_PICKS", "1500")) and not faults, faults[:5]
