"""What the Ask Sustentra tests share: one made-up bill, a scripted model, and a second reading that says yes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from typing import Any

from backend.app.services import ask_records, ask_tools
from backend.app.services import ask_sustentra as ask
from backend.app.services.ask_sustentra import Contacts, Evidence, Ref, Step, ToolCall

CONTACTS = Contacts.of({"clientContacts": [
    {"id": "c1", "name": "Dana Ortiz", "email": "dana@example.test"},
    {"id": "c2", "name": "Lee Park", "email": "lee@example.test"}]})
GAS = "doc:D1#p1"
LINE = "line:s1:stationary:gas:f1"
BILL = ask_records.Value(Decimal(310), "MMBtu", True, True, "2025-02-01", "2025-02-28", "Kent", "natural gas",
                         tags=frozenset({("fuel", "natural gas")}))
RECORDS = ask_records.Records(
    documents={"doc:D1": ask_records.DocState("gas-jan.pdf", (BILL,), (True,), tags=BILL.tags, sites=frozenset({"Kent"}), reviewers=("Ana Vale",)),
               "doc:D2": ask_records.DocState("scan.pdf", read="halted")},
    gaps=(ask_records.Gap("calc:check:g", "Kent", BILL.tags, ask_records.months_between("2025-01", "2025-12") - {"2025-02"}),),
    sites=("Kent", "Tacoma"), months=ask_records.months_between("2025-01", "2025-12"),
    setup={"client": ("Northwind Foods",), "approach": ()})
READ = replace(RECORDS, documents={"doc:D1": RECORDS.documents["doc:D1"]})  # without the file that may be the bill
SHOWN = "“gas-jan.pdf” shows 310 MMBtu of natural gas for “Kent”, February 2025. It is accepted, and it counts toward the totals."


def says(text: str, *refs: str, needs: tuple[int, ...] = ()) -> dict[str, Any]:
    return {"text": text, "refs": list(refs), "needs": list(needs)}


def call(tool: str, **arguments: str) -> dict[str, Any]:
    return {"tool": tool, "arguments": arguments}


def fact(ref: str = GAS, show: str = "record", name: str = "") -> dict[str, Any]:
    return {"refs": [ref], "show": show, "field": name}


def step(*facts: dict[str, Any], **fields: Any) -> Step:
    if facts:
        fields["facts"] = list(facts)
    return Step.model_validate(fields)


def draft(**fields: Any) -> dict[str, Any]:
    return {"ask": "missing_bill", "facility": "Kent", "fuel": "natural gas", "start": "2025-03", "category": "root:documents",
            "recipients": ["c1"], **fields}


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
    ask_tools._by_ref(result, evidence.rows)
    return ask.fit(result)[0]


async def fake_look(asked: ToolCall, evidence: Evidence) -> str:
    """One lookup over a made-up bill: its quantity and its dates, a line, and a list of one."""

    found = ask_records.listing(RECORDS, "documents", fuel="natural gas")
    assert not isinstance(found, str)
    evidence.lists["calc:list:1"] = found[1]
    return show(evidence, {"ref": "calc:list:1", "count": 1, "out_of": 1, "documents": [
        {"ref": GAS, "file_name": "gas-jan.pdf", "quantity": 310, "unit": "MMBtu", "site": "Kent", "period_end": "2025-02-15"}],
        "line": {"ref": LINE, "line_key": "s1:stationary:gas:f1", "label": "Natural Gas, Kent", "total_co2e_t": 16}},
        Ref(GAS, "document", "gas-jan.pdf, p. 1", document_id="D1", page=1), Ref("calc:list:1", "document", "Documents"),
        Ref(LINE, "line", "Natural Gas, Kent", line_key="s1:stationary:gas:f1"))


async def never_limited() -> None:
    return None


async def records() -> ask_records.Records:
    return RECORDS


def reader(says_no: Callable[[dict[str, Any]], bool] = lambda row: False, misleads: bool = False, answers: bool = True,
           draft_fine: bool = True, seen: list[dict[str, Any]] | None = None) -> ask.Judge:
    """A second reading: of the facts of an answer, or of each statement of a general one (yes unless ``says_no``)."""

    async def judge(prompt: str, content: str, output_type: type[Any]) -> Any:
        given = json.loads(content)
        if seen is not None:
            seen.append({"prompt": prompt, **given})
        if output_type is ask.Reading:
            return ask.Reading(answers=answers, misleads=misleads, draft_fine=draft_fine)
        return ask.Judgement.model_validate({"rest_misleads": misleads, "verdicts": [
            {"statement": row["statement"], "follows": not says_no(row)} for row in given["statements"]]})

    return judge


async def all_read() -> ask_records.Records:
    return READ


def go(script: Any, *, question: str = "How much gas did Kent use?", look: Any = fake_look, limit: Any = never_limited,
       history: list[dict[str, str]] | None = None, judge: ask.Judge | None = None, held: Any = records, isolated: Any = None,
       **more: Any) -> ask.Outcome:
    more.setdefault("category_ok", lambda key: key == "root:documents")
    return asyncio.run(ask.run(question, history or [], ask=script, look=look, judge=judge or reader(), check_limit=limit,
                               contacts=CONTACTS, records=held, ask_isolated=isolated, **more))
