"""Ask Sustentra (PRO-165): general questions about greenhouse-gas accounting, and sums worked out by code. No AI call."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.app.services.ask_sustentra import Evidence, Figure, ToolCall
from backend.tests.services.test_ask_faults import ENGAGEMENT, Offline, answers
from backend.tests.services.test_ask_sustentra import Script, call, go, step
from backend.tests.services.ask_stated import stated

GENERAL = "Location-based uses the grid's average. Market-based uses what a company bought. Both are Scope 2."
ASKED = "How do location-based and market-based differ?"


# --- general questions ----------------------------------------------------------------------------------------

def separate(answer: str) -> Any:
    async def reply(system: str, content: str) -> ask.GeneralReply:
        return ask.GeneralReply(answerable=True, answer=answer)

    return reply


def test_a_general_question_gets_an_answer_that_says_it_is_general() -> None:
    out = go(Script(step(general=True)), question=ASKED, isolated=separate(GENERAL))
    assert out.status == "general" and out.citations == [] and out.model_calls == 2
    assert out.answer == f"{ask.GENERAL_NOTE}\n\n{GENERAL}"


@pytest.mark.parametrize("sneaky", [
    "Kent used 310 MMBtu.",  # a figure from memory
    "Its factor is 53.06 kg CO2 per MMBtu.",  # an emission factor from memory
    "Market-based [doc:D1#p1] differs.",
])
def test_a_general_answer_holds_no_quantity(sneaky: str) -> None:
    out = go(Script(step(general=True)), question=ASKED, isolated=separate(sneaky),
             history=[{"role": "assistant", "text": "Kent used 310 MMBtu."}])
    assert out.status == "unverified" and "310" not in out.answer and "53.06" not in out.answer


def test_an_off_topic_question_is_still_declined() -> None:
    out = go(Script(step(answerable=False, answer="I cannot help with that; I only answer about emissions.")))
    assert out.status == "no_data" and ask.GENERAL_NOTE not in out.answer


def test_the_glossary_lookup_is_the_glossary_pages_own_text() -> None:
    page = Path(__file__).parents[3] / "frontend/features/s1/components/GlossaryPage.tsx"
    block = page.read_text().split("const VOCABULARY_ROWS", 1)[1].split("const STATE_ENUMERATION_ROWS", 1)[0]
    terms = re.findall(r'term:\s*"([^"]+)",\s*means:\s*"([^"]+)"', block)
    assert terms == list(ask_tools.GLOSSARY)


# --- sums, differences and shares ------------------------------------------------------------------------------

def totals() -> dict[str, Any]:
    return {"scope_totals": {"scope1": {"total_co2e": 100.4}, "scope2_location": {"total_co2e": 50.4}},
            "calculation_lines": [{"key": "a", "label": "Gas", "scope": "s1", "counts_toward": "stationary",
                                   "step1": {"total": {"quantity": 10, "unit": "MMBtu"}},
                                   "results": {"total_co2e_t": 100.4}}]}


def work(evidence: Evidence, operation: str, *values: str) -> dict[str, Any]:
    ctx = Offline(ENGAGEMENT, None, None)  # type: ignore[arg-type]
    asked = ToolCall.model_validate(call("calculate", operation=operation, values="; ".join(values)))
    return json.loads(asyncio.run(ask_tools.look(ctx, asked, evidence)))


def looked(monkeypatch: pytest.MonkeyPatch, result: dict[str, Any]) -> Evidence:
    answers(monkeypatch, recalculation_api, "get_recalculation", result)
    evidence = Evidence()
    ctx = Offline(ENGAGEMENT, None, None)  # type: ignore[arg-type]
    asyncio.run(ask_tools.look(ctx, ToolCall.model_validate(call("get_recalculation")), evidence))
    return evidence


def test_a_sum_is_worked_from_the_unrounded_figures_and_is_grounded(monkeypatch: pytest.MonkeyPatch) -> None:
    evidence = looked(monkeypatch, totals())
    assert ask.ungrounded_numbers("151", evidence.numbers) == ["151"]
    out = work(evidence, "sum", "calc:scope1|total_co2e_t", "calc:scope2_location|total_co2e_t")
    assert out["result"] == 151 and out["unit"] == "t CO2e" and "missing" not in out  # 100.4 + 50.4, not 100 + 50
    assert out["ref"] in evidence.refs and ask.ungrounded_numbers("151", evidence.numbers) == []
    assert ask.ungrounded_numbers("152", evidence.numbers) == ["152"]  # an invented total is still refused


def test_a_sum_of_different_units_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    evidence = looked(monkeypatch, totals())
    out = work(evidence, "sum", "calc:scope1|total_co2e_t", "line:a|activity_total")
    assert "Different units" in out["error"] and "result" not in out


@pytest.mark.parametrize("values", [("100", "50"), ("calc:scope1|total_co2e_t", "calc:scope3|total_co2e_t")])
def test_typed_or_unknown_figures_are_refused(monkeypatch: pytest.MonkeyPatch, values: tuple[str, str]) -> None:
    out = work(looked(monkeypatch, totals()), "sum", *values)
    assert "not figures a lookup" in out["error"]


def test_a_share_of_an_incomplete_total_says_what_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    result = {**totals(), "rollup": {"nodes": {"scope1_total": {"status": "partial", "missing": [
        {"source": "mobile_combustion", "reason": "awaiting_inputs"}]}}}}
    evidence = looked(monkeypatch, result)
    out = work(evidence, "share", "line:a|total_co2e_t", "calc:scope1|total_co2e_t")
    assert out["result"] == 100.0 and out["unit"] == "%" and out["missing"] == ["mobile combustion: awaiting inputs"]


def test_the_answer_itself_says_what_is_missing() -> None:
    async def fake(c: ToolCall, evidence: Evidence) -> str:
        evidence.figures.update({
            "calc:a|x": Figure(ask.Decimal(1), "t CO2e", "A", ("1 item needs input",), "co2e",
                               covers=ask_tools.emissions("1", "mobile")),
            "calc:b|x": Figure(ask.Decimal(4), "t CO2e", "B", measure="co2e", covers=ask_tools.emissions("1"))})
        text = ask.dump(ask_tools.calculate(c.arguments, evidence))
        evidence.take(text)
        return text

    script = Script(step(tool_calls=[call("calculate", operation="share", values="calc:a|x; calc:b|x")]),
                    step(answer="A is 25% of B [calc:worked:1].",
                         facts=[stated("A is 25% of B", ("calc:worked:1", "25", "%"))]))
    out = go(script, look=fake)
    assert out.status == "answered"
    assert out.answer == "A is 25% of B [calc:worked:1].\n\nNot complete: 1 item needs input."


def test_an_invented_total_in_an_answer_is_refused() -> None:
    bad = step(answer="Together that is 999 [doc:D1#p1].", cited=["doc:D1#p1"])
    assert go(Script(step(tool_calls=[call("list_documents")]), bad, bad, bad)).status == "unverified"
