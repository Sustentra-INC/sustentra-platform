"""Runs a set of questions (``rv_cases``, ``fresh_cases``) through the real lookups and the real checks. The model's
statements are the set's own; the second reading says yes to everything, or no to everything."""

from __future__ import annotations

import asyncio
import copy
import json
from collections import Counter
from dataclasses import dataclass
from typing import Any

from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.tests.db import rv_cases
from backend.tests.db.ask_world import World


@dataclass
class Seen:
    """What every lookup of the harness returned for one engagement, and the cases written over it."""

    evidence: Any
    records: Any
    cases: list[tuple[Any, ...]]
    refs: dict[str, str]


def read(world: World, monkeypatch: Any, sets: Any) -> dict[str, Seen]:
    from backend.tests.db.test_ask_sustentra_db import FakeModel, ask_it, tools, use

    got: list[tuple[Any, dict[str, Any]]] = []
    kept: dict[str, Any] = {}
    real = ask_tools.look

    async def look(ctx: Any, call: Any, evidence: Any) -> str:
        text = await real(ctx, call, evidence)
        kept.update(evidence=evidence, records=await ask_tools.records(ctx))
        got.append((call, json.loads(text)))
        return text

    a, b, c = world.sites
    looks = [(tool, {k: v.format(a=a, b=b, c=c) for k, v in args.items()}) for tool, args in rv_cases.LOOK.values()]

    def worked(_: str) -> Any:
        listed = next(r for call, r in got if call.tool == "list_documents")["documents"]
        names = {x["ref"]: [q["figure"] for q in x.get("quantities", [])] for x in listed}
        july = sorted((next(x for x in world.of("electricity", s) if x.first == 7) for s in (a, b)), key=lambda x: -x.quantity)
        pair = ";".join(names[f"doc:{x.id}"][0] for x in july)
        stated = next(f for f in names[f"doc:{world.id_of_statement}"] if "scope1_total" in f)
        return tools(("calculate", {"operation": "difference", "values": f"{stated};calc:scope1_total|recalculated"}),
                     ("calculate", {"operation": "sum", "values": pair}), ("calculate", {"operation": "difference", "values": pair}))

    with monkeypatch.context() as patch:
        patch.setattr(ask_tools, "look", look)
        patch.setattr(ask, "MAX_TOOL_CALLS", 100)
        patch.setattr(ask, "MAX_EVIDENCE_CHARS", 10**7)
        model = FakeModel(tools(*looks), worked, {"answerable": False}, {"answerable": False})
        use(patch, model)
        answer = ask_it(world.id, "x")
        assert answer.status_code == 200 and model.error is None, (answer.text, model.error)
    results = [r for _, r in got[1:]]  # the first is the exclusions, read for every question
    refs = {name: r.get("ref") for name, r in zip(rv_cases.LOOK, results, strict=False)}
    at = list(rv_cases.LOOK).index
    gaps = {(g["facility"], next(f for f in ("natural gas", "electricity", "diesel") if f in g["of"])): g["ref"]
            for g in results[at("L_gaps")]["members"]}
    calc = results[at("calc")]
    lines = {("diesel" if "distillate" in x["ref"] else "gas" if "natural" in x["ref"] else "other"): x for x in calc["lines"]}
    total = {"scope1": calc["scope_totals"]["scope1"]["total_co2e_t"], "gas": lines["gas"]["total_co2e_t"], "gas_ref": lines["gas"]["ref"],
             "diesel": lines["diesel"]["total_co2e_t"], "diesel_ref": lines["diesel"]["ref"]}
    sums = [r for call, r in got if call.tool == "calculate"]
    figures = {}
    for name, r in zip(("diff", "sum", "elecdiff"), sums, strict=True):
        figures |= {name: r["ref"], f"{name}_v": rv_cases.n(abs(r["result"]))}
    return {name: Seen(kept["evidence"], kept["records"], cases(world, refs, gaps, total, figures), refs) for name, cases in sets.items()}


async def answer(seen: Seen, question: str, said: list[dict[str, Any]], yes: bool, draft: Any = None) -> tuple[ask.Outcome, list[dict[str, int]]]:
    trail: list[dict[str, int]] = []
    asked: list[int] = []

    async def model(system: str, content: str) -> ask.Step:
        asked.append(1)
        return ask.Step.model_validate({"tool_calls": [{"tool": "get_engagement", "arguments": {}}]} if len(asked) == 1 else
                                       {"statements": said, "draft_request": [draft] if draft else []})

    async def look(call: Any, evidence: Any) -> str:
        for name in ("refs", "rows", "lists", "facts", "figures", "excluded", "incomplete"):
            setattr(evidence, name, copy.copy(getattr(seen.evidence, name)))
        return "{}"

    async def judge(system: str, content: str) -> ask.Judgement:
        return ask.Judgement.model_validate({"rest_misleads": False, "verdicts": [
            {"statement": s["statement"], "follows": yes} for s in json.loads(content)["statements"]]})

    async def limit() -> None: ...

    async def records() -> Any:
        return seen.records

    out = await ask.run(question, [], ask=model, look=look, check_limit=limit, contacts=ask.Contacts({}), category_ok=lambda key: False,
                        records=records, judge=judge, trail=trail)
    return out, trail


def measure(seen: Seen, yes: bool) -> tuple[Counter[str], list[dict[str, Any]]]:
    """How many right answers are shown in full, in part or not at all, and how many wrong ones are shown."""

    counts: Counter[str] = Counter()
    rows = []
    for number, (question, right, *wrong) in enumerate(seen.cases, 1):
        for kind, said in (("right", right), ("wrong1", wrong[0]), ("wrong2", wrong[1])):
            out, trail = asyncio.run(answer(seen, question, said, yes))
            shown = sum(s["text"] in out.answer for s in said)
            end = "full" if shown == len(said) else "part" if shown else "refused"
            # a wrong answer whose wrong sentence was left out is not shown wrong: the wrong one is the last
            counts[f"right {end}" if kind == "right" else "wrong shown" if said[-1]["text"] in out.answer else "wrong stopped"] += 1
            rows.append({"n": number, "question": question, "kind": kind, "end": end, "said": said, "status": out.status, "trail": trail,
                         "wrong_shown": kind != "right" and said[-1]["text"] in out.answer, "answer": out.answer})
    return counts, rows
