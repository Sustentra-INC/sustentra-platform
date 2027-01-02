"""What the Ask Sustentra tests share: one made-up bill, a scripted model, and a second reading that says yes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from backend.app.services import ask_check, ask_claims, ask_records, ask_tools, ask_rules
from backend.app.services import ask_sustentra as ask
from backend.app.services.ask_sustentra import Contacts, Evidence, Ref, Step, ToolCall

CONTACTS = Contacts.of({"clientContacts": [
    {"id": "c1", "name": "Dana Ortiz", "email": "dana@example.test"},
    {"id": "c2", "name": "Lee Park", "email": "lee@example.test"}]})
GAS = "doc:D1#p1"
LINE = "line:s1:stationary:gas:f1"
RECORDS = ask_records.Records(
    documents={"doc:D1": ask_records.DocState("gas-jan.pdf", (ask_records.Value(
        Decimal(310), "MMBtu", True, True, frozenset({"2025-02"}), "Kent"),), (True,), sites=frozenset({"Kent"}))},
    sites=("Kent", "Tacoma"), months=ask_records.months_between("2025-01", "2025-12"))


def says(text: str, *refs: str, needs: tuple[int, ...] = ()) -> dict[str, Any]:
    return {"text": text, "refs": list(refs), "needs": list(needs)}


def call(tool: str, **arguments: str) -> dict[str, Any]:
    return {"tool": tool, "arguments": arguments}


def step(answer: str = "", cited: list[str] | None = None, **fields: Any) -> Step:
    """A reply; ``answer`` and ``cited`` are short for one statement."""

    if answer:
        fields["statements"] = [says(answer, *(cited or []))]
    return Step.model_validate(fields)


def draft(**fields: Any) -> dict[str, Any]:
    return {"title": "September gas bill", "body": "Please send the gas bill for the period ending 2025-02-15.",
            "type": "missing_document", "category": "root:documents", "recipients": ["c1"], **fields}


LOOKUP = step(tool_calls=[call("list_documents")])


class Script:
    """The model, as a list of replies (or functions of the request's content). It ends by saying the last one again."""

    def __init__(self, *replies: Step | Callable[[str], Step]) -> None:
        self.replies = list(replies)
        self.contents: list[str] = []

    async def __call__(self, system: str, content: str) -> Step:
        self.contents.append(content)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return reply(content) if callable(reply) else reply.model_copy(deep=True)


def show(evidence: Evidence, result: dict[str, Any], *refs: Ref) -> str:
    """Put a lookup's result where ``ask_tools.look`` would put it."""

    for ref in refs:
        evidence.add_ref(ref)
    evidence.facts += ask_claims.facts_of(result)
    ask_tools._by_ref(result, evidence.rows)
    return ask.fit(result)[0]


async def fake_look(asked: ToolCall, evidence: Evidence) -> str:
    """One lookup over a made-up bill: its quantity and its dates, a line, and a list of one."""

    evidence.lists["calc:list:1"] = ask_records.Listed("documents", 1, 1, ("doc:D1",))
    return show(evidence, {"ref": "calc:list:1", "count": 1, "out_of": 1, "documents": [
        {"ref": GAS, "file_name": "gas-jan.pdf", "quantity": 310, "unit": "MMBtu", "site": "Kent", "period_end": "2025-02-15"}],
        "line": {"ref": LINE, "label": "Natural Gas, Kent", "total_co2e_t": 16.465495}},
        Ref(GAS, "document", "gas-jan.pdf, p. 1", document_id="D1", page=1), Ref("calc:list:1", "document", "Documents"),
        Ref(LINE, "line", "Natural Gas, Kent", line_key="s1:stationary:gas:f1"))


async def never_limited() -> None:
    return None


async def records() -> ask_records.Records:
    return RECORDS


def not_held(text: str, evidence: Evidence) -> list[str]:
    """The figures in ``text`` that no record of this question's lookups has, each record being named."""

    sources = ask_check.Sources(ask_records.Records(), [*evidence.facts, *ask_claims.facts_of_figures(evidence.figures)],
                                evidence.rows, evidence.lists)
    wrong, _ = ask_rules.check(text, list({f.ref for f in sources.facts if f.ref}), sources)
    return [p.split(" ", 1)[0] for p in wrong if p.rule == "figure_not_in_source"]


def reader(says_no: Callable[[dict[str, Any]], bool] = lambda row: False, misleads: bool = False,
           seen: list[dict[str, Any]] | None = None) -> ask.Judge:
    """A second reading: yes to each statement ``says_no`` does not pick."""

    async def judge(prompt: str, content: str) -> ask.Judgement:
        given = json.loads(content)
        if seen is not None:
            seen.append({"prompt": prompt, **given})
        return ask.Judgement.model_validate({"rest_misleads": misleads, "verdicts": [
            {"statement": row["statement"], "follows": not says_no(row)} for row in given["statements"]]})

    return judge


def go(script: Any, *, question: str = "How much gas did Kent use?", look: Any = fake_look, limit: Any = never_limited,
       history: list[dict[str, str]] | None = None, judge: ask.Judge | None = None, held: Any = records, isolated: Any = None,
       **more: Any) -> ask.Outcome:
    more.setdefault("category_ok", lambda key: key == "root:documents")
    return asyncio.run(ask.run(question, history or [], ask=script, look=look, judge=judge or reader(), check_limit=limit,
                               contacts=CONTACTS, records=held, ask_isolated=isolated, **more))
