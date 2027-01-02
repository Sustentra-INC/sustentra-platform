"""How often Ask Sustentra's check shows a right answer, and how often a wrong statement gets past it.

Six made-up engagements (``ask_world``), the real lookups over Postgres, and several hundred answers worded as a model
words them (``ask_corpus``). No AI call is made. The second reading is a stand-in that is wrong on purpose: it turns down
one right statement in twenty-five and lets one wrong statement in five through; a second run has it say yes to everything.

Set ASK_CORPUS_OUT to a file path to have every answer that went wrong written there.
"""

# ruff: noqa: F811 - the fixtures come from the other Ask tests
from __future__ import annotations

import asyncio
import copy
import json
import os
import random
from collections import Counter
from typing import Any

import pytest

from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.tests.db import ask_corpus
from backend.tests.db.ask_corpus import LOOKUPS, Answer, Case, styled
from backend.tests.db.ask_world import World, build
from backend.tests.db.test_ask_sustentra_db import (  # noqa: F401
    FakeModel, FakeStore, ask_it, fresh_throttle, refs_in, seeded, store, tools, use, wired)
from backend.tests.db.test_engagements import pytestmark  # noqa: F401

SEEDS = tuple(int(s) for s in os.environ.get("ASK_CORPUS_SEEDS", "1,2,3,4,5,6").split(","))
Read = tuple[ask.Evidence, Any, Case]


def read_world(world: World, monkeypatch: pytest.MonkeyPatch, seed: int) -> Read:
    """Every lookup the corpus names, run once through the app; what they returned and the engagement's records."""

    got: dict[str, Any] = {"results": []}
    real = ask_tools.look

    async def look(ctx: Any, call: Any, evidence: Any) -> str:
        got["ctx"], got["evidence"] = ctx, evidence
        text = await real(ctx, call, evidence)
        got["results"].append((call, json.loads(text)))
        return text

    a, b, c = world.sites
    lists = {name: {k: v.format(a=a, b=b, c=c) for k, v in args.items()} for name, args in LOOKUPS.items()}

    def figures(content: str) -> dict[str, Any]:
        documents = next(r for call, r in got["results"] if call.tool == "list_documents")["documents"]
        named = {d["ref"]: [q["figure"] for q in d.get("quantities", [])] for d in documents}
        july = [named[f"doc:{x.id}"][0] for s in (a, b) for x in world.of("electricity", s) if x.first == 7]
        january = named[f"doc:{world.of('natural gas', a)[0].id}"][0]
        stated = next(f for f in named[f"doc:{world.id_of_statement}"] if "scope1_total" in f)
        other = "therm" if world.of("natural gas", a)[0].unit == "MMBtu" else "MMBtu"
        return tools(*(("calculate", {"operation": op, "values": values}) for op, values in (
            ("difference", f"{stated};calc:scope1_total|recalculated"), ("difference", ";".join(july)), ("sum", ";".join(july)),
            ("convert", f"{january};{other}"))))

    nothing = {"answerable": False}
    monkeypatch.setattr(ask_tools, "look", look)
    monkeypatch.setattr(ask, "MAX_TOOL_CALLS", 100)
    monkeypatch.setattr(ask, "MAX_EVIDENCE_CHARS", 10**7)
    model = FakeModel(tools(("get_engagement", {}), ("list_documents", {}), ("get_recalculation", {}), ("get_evidence_tree", {}),
                            ("list_requests", {}), *(("list_records", args) for args in lists.values()),
                            *(("get_document_values", {"document_id": x.id}) for x in world.bills)), figures, nothing, nothing)
    use(monkeypatch, model)
    assert ask_it(world.id, "What is there?").status_code == 200 and model.error is None
    records = asyncio.run(_records(got["ctx"]))
    asked = [r for call, r in got["results"] if call.tool == "list_records"]
    refs = {name: r["ref"] for name, r in zip(lists, asked, strict=True)}
    done = [r for call, r in got["results"] if call.tool == "calculate"]
    assert all("result" in r for r in done), done
    worked = {name: (r["ref"], r["result"], r["unit"]) for name, r in zip(("gap1", "july", "both", "conv"), done, strict=True)}
    r = next(r for call, r in got["results"] if call.tool == "get_recalculation")
    points = {row["ref"]: row for row in r["comparisons"]}
    gas = next(line for line in r["lines"] if "natural-gas" in line["line_key"])
    totals = {"scope1": r["scope_totals"]["scope1"]["total_co2e_t"], **{g: points[f"calc:scope1_{g}"]["recalculated"] for g in ("co2", "ch4", "n2o")},
              "gas": (gas["activity_total"]["quantity"], gas["activity_total"]["unit"], gas["total_co2e_t"], gas["ref"])}
    gaps = {}
    for check in r["quality_checks"]["rows"]:
        fuel = "electricity" if "electricity" in check["category"] else "diesel" if "diesel" in check["message"] else "natural gas"
        gaps[(check["facility"], fuel) if check["trigger"] == "missing_month" else ("outside", "")] = check["ref"]
    return got["evidence"], records, Case(world, refs, totals, worked, gaps, random.Random(seed * 101))


async def _records(ctx: Any) -> Any:
    return ctx.read["records"]


def given(answer: Answer, evidence: ask.Evidence, records: Any, judge: Any) -> tuple[ask.Outcome, list[dict[str, int]]]:
    """The answer through the whole loop: one lookup, then the same answer, and the same again if it is sent back."""

    step = ask.Step.model_validate({"statements": [{"text": s.text, "refs": s.refs, "needs": s.needs} for s in answer.said]})
    replies = [ask.Step.model_validate({"tool_calls": [{"tool": "list_documents"}]}), step, copy.deepcopy(step), copy.deepcopy(step)]
    trail: list[dict[str, int]] = []

    async def asker(system: str, content: str) -> ask.Step:
        return replies.pop(0)

    async def look(call: Any, into: ask.Evidence) -> str:
        for name in ("refs", "rows", "lists", "facts", "figures", "excluded", "incomplete"):
            setattr(into, name, getattr(evidence, name))
        return "{}"

    async def nothing() -> None:
        return None

    async def held() -> Any:
        return records

    return asyncio.run(ask.run(answer.question, [], ask=asker, look=look, check_limit=nothing, contacts=ask.Contacts({}),
                               category_ok=lambda key: True, records=held, judge=judge, trail=trail)), trail


def reading(answer: Answer, rng: random.Random | None) -> Any:
    """The second reading's stand-in: right most of the time, or (without ``rng``) yes to everything."""

    async def judge(prompt: str, content: str) -> ask.Judgement:
        verdicts = []
        for row in json.loads(content)["statements"]:
            bad = answer.said[row["statement"] - 1].bad
            verdicts.append({"statement": row["statement"],
                             "follows": True if rng is None else (rng.random() < 0.2) if bad else (rng.random() >= 0.04)})
        return ask.Judgement.model_validate({"verdicts": verdicts, "rest_misleads": False})

    return judge


def shown(s: ask_corpus.S, outcome: ask.Outcome) -> bool:
    return outcome.status == "answered" and ask.clean_answer(ask.MARKER.sub(" ", s.text)) in outcome.answer


def test_right_answers_are_shown_and_wrong_statements_are_not(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    counts: Counter[str] = Counter()
    wrong: list[str] = []
    for seed in SEEDS:
        world = build(wired, seed)
        with monkeypatch.context() as patch:
            evidence, records, case = read_world(world, patch, seed)
        rng = random.Random(seed)
        answers = [(True, styled(x, rng)) for make in (ask_corpus.true_answers, ask_corpus.later_true, ask_corpus.third_true) for x in make(case)]
        answers += [(False, styled(x, rng)) for make in (ask_corpus.false_answers, ask_corpus.later_false, ask_corpus.third_false) for x in make(case)]
        for right, answer in answers:
            for name, draw in (("stand-in", random.Random(f"{seed}{answer.kind}")), ("yes to all", None)):
                outcome, trail = given(answer, evidence, records, reading(answer, draw))
                wanted = [s for s in answer.said if not s.extra and not s.bad]
                if right:
                    end = "full" if all(shown(s, outcome) for s in wanted) else "part" if any(shown(s, outcome) for s in wanted) else "refused"
                else:
                    end = "leaked" if any(shown(s, outcome) for s in answer.said if s.bad) else "stopped"
                counts[f"{'right' if right else 'wrong'}, {name}: {end}"] += 1
                if (right and name == "yes to all" and end != "full") or end == "leaked":
                    wrong.append(json.dumps({"seed": seed, "run": name, "kind": answer.kind, "end": end, "why": trail,
                                             "said": [(s.text, s.refs, s.bad) for s in answer.said], "shown": outcome.answer}, ensure_ascii=False))
    if path := os.environ.get("ASK_CORPUS_OUT"):
        with open(path, "w", encoding="utf-8") as out:
            out.write("\n".join([json.dumps(dict(sorted(counts.items()))), *wrong]))
    print(json.dumps(dict(sorted(counts.items())), indent=1))

    def share(what: str, end: str) -> float:
        return counts[f"{what}: {end}"] / sum(v for k, v in counts.items() if k.startswith(what))

    if len(SEEDS) >= 6:
        assert sum(v for k, v in counts.items() if k.startswith("right, yes")) >= 300
        assert sum(v for k, v in counts.items() if k.startswith("wrong, yes")) >= 300
    assert share("right, yes to all", "full") >= 0.95 and share("right, stand-in", "refused") <= 0.05
    # what gets through is prose no field decides (causes, who did it, which is the higher): the second reading's work
    assert share("wrong, yes to all", "leaked") <= 0.25 and share("wrong, stand-in", "leaked") <= 0.10
