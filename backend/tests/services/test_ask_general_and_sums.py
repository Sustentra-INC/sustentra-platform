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
from backend.app.services import ask_general, ask_tools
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
    assert out.status == "general" and out.citations == [] and out.model_calls == 3  # with the second reading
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


@pytest.mark.parametrize("answer", [
    "Scope 3 has 15 categories.",
    "There are fifteen categories in the GHG Protocol's Scope 3 standard.",
    "Scope 3 covers 15 categories, 8 upstream and 7 downstream.",
    "The GHG Protocol groups Scope 3 into 15 categories.",
    "Emissions are split into three scopes: Scope 1, Scope 2, and Scope 3.",
    "Business travel falls under Scope 3, category 6.",
    "Business travel is Category 6 (Scope 3).",
    "Category 6 (business travel) covers flights and hotels.",
    "Employee commuting belongs to Scope 3 Category 7.",
    "Scope 2 has two methods: location-based and market-based.",
    "A company with operations in markets that offer supplier-specific data through contractual instruments must report both "
    "Scope 2 methods.",
    "Not every company must report both Scope 2 methods.",
    "A company must report both Scope 1 and Scope 2.",
    "Limited and reasonable are the two levels of assurance.",
    "GWP compares how much heat a gas traps with carbon dioxide over 100 years.",
    "Carbon dioxide has a GWP of 1.",
    "In AR5, methane's 100-year GWP is 28.",
    "In the Fifth Assessment Report, methane warms roughly twenty-eight times more than carbon dioxide over 100 years.",
    "The Fifth Assessment Report gives nitrous oxide a GWP of 265.",
    "For materiality, 5% is a rule of thumb, not a requirement.",
    "The seven greenhouse gases are CO2, CH4, N2O, HFCs, PFCs, SF6 and NF3.",
    "Verifiers often use a materiality threshold of 5%.",
    "R-410A is a refrigerant; its leaks are fugitive Scope 1 emissions.",
    "Scope 1 has four types of source: stationary, mobile, process and fugitive.",
    "Net zero means removing as much as is emitted.",
    "One of the main tests is whether the company controls the source.",
    "1. Scope 1 is fuel burned on site.",
    "Limited assurance under ISAE 3410 gives a negative conclusion.",
    "Scope 1, 2, and 3 cover direct and indirect emissions.",
])
def test_a_figure_on_the_checked_list_may_be_stated(answer: str) -> None:
    assert ask_general.answer_refusal(answer) is None


@pytest.mark.parametrize("answer", [
    "Scope 3 has 12 categories.",
    "Scope 3 has twelve categories.",
    "Scope 1 has 15 categories.",
    "Scope 1, unlike Scope 3, has 15 categories.",
    "Scope 3 has one category.",
    "There are four scopes.",
    "There are 3 levels of assurance.",
    "Scope 3 covers 7 upstream and 8 downstream categories.",
    "Business travel is Category 7.",
    "Category 7 (business travel) covers flights.",
    "Methane's GWP is 25.",
    "Methane's 100-year GWP is about 28.",
    "Nitrous oxide has a GWP of 265.",
    "AR5 is an IPCC report. Methane has a GWP of 28.",
    "In AR6, methane has a GWP of 28.",
    "In AR6, nitrous oxide has a GWP of 273.",
    "In AR5, nitrous oxide has a GWP of 273.",
    "In AR5, fossil methane has a GWP of 28.",
    "In AR5, methane has a GWP of 28 with climate-carbon feedback.",
    "In AR5, methane has a GWP of 28 over twenty years.",
    "In AR5, nitrous oxide has a GWP of 28.",
    "A material error is usually above 5%, which is a requirement.",
    "Every company must report both Scope 2 methods.",
    "Scope 2 has two methods. Companies must report both.",
    "A company reports a location-based and a market-based figure.",
    "Scope 2 is reported with both methods.",
    "Dual reporting of Scope 2 is mandatory.",
    "All companies calculate both Scope 2 methods.",
    "All companies must report both Scope 2 methods, whatever market they are in.",
    "Methane's GWP over 20 years is 28.",
    "Nitrous oxide has a GWP of 28.",
    "Methane has a GWP of 1.",
    "The six greenhouse gases are covered.",
    "The materiality threshold must be 5%.",
    "Auditors often use 10% for materiality.",
    "The standard was published in 2004.",
    "A base year is reset after 5 years.",
    "Scope 3 is usually 70% of emissions.",
    "Scope 3 is usually two-thirds of emissions.",
    "Scope 3 does not have 15 categories.",
    "Scope 3 has thirteen categories.",
    "Scope 3 has a dozen categories.",
    "GWP100 uses 500 years.",
    "Scope 2 has three methods.",
    "Scope 2 has zero categories.",
    "Methane warms 28% more than carbon dioxide.",
    "Scope 1, 2 and 4 are the scopes.",
    "CO2 has a GWP of 100 years and 15.",
])
def test_any_other_figure_in_a_general_answer_is_refused(answer: str) -> None:
    assert ask_general.answer_refusal(answer)
    trail: list[dict[str, int]] = []
    out = go(Script(step(general=True)), question=ASKED, isolated=separate(answer), trail=trail)
    assert out.status == "unverified" and out.answer == ask.UNVERIFIED
    assert len(trail) == 1 and all(rule.startswith("general_") for rule in trail[0])


_SPELLED = {"two": "2", "three": "3", "four": "4", "seven": "7"}


def _figures_of(text: str) -> set[str]:
    return {_SPELLED.get(n.lower(), n) for n in re.findall(
        r"(?<![A-Za-z\d])\d+(?:,\d{3})*|\b(?:two|three|four|five|six|seven|eight|nine|ten)\b",
        re.sub(r"Scope \d", "", text))}


def test_the_call_is_told_exactly_the_figures_the_check_lets_through(monkeypatch: pytest.MonkeyPatch) -> None:
    rules = next(line for line in ask.GENERAL_INSTRUCTIONS.splitlines() if line.startswith("Rules:"))
    told = rules.split("only in these senses: ", 1)[1].split(". Any other number", 1)[0]
    assert told == "; ".join(dict.fromkeys(f.told for f in ask_general.CHECKED))
    allowed = set()
    for at, (figure, compiled) in enumerate(zip(ask_general.CHECKED, ask_general._FIGURES, strict=True)):
        found = compiled[0].search(figure.example)
        assert found, figure.example
        stated = {_SPELLED.get(n.lower(), n) for n in found.groups() if n}
        assert stated <= _figures_of(figure.told), figure.example  # what passes is told
        allowed |= stated
        assert ask_general.answer_refusal(figure.example) is None, figure.example  # what is told passes
        with monkeypatch.context() as without:  # and only because of its own entry
            without.setattr(ask_general, "_FIGURES", ask_general._FIGURES[:at] + ask_general._FIGURES[at + 1:])
            assert ask_general.answer_refusal(figure.example), figure.example
    assert _figures_of(told) == allowed
    elsewhere = ask.GENERAL_INSTRUCTIONS.replace(told, "")  # the rest of the instructions offers no figure
    assert _figures_of(elsewhere) <= {"900", "1", "3", "2", "14064"}, _figures_of(elsewhere)  # its own length, and scopes and a standard by name


# --- why an answer was refused ------------------------------------------------------------------------------------

def test_the_trail_names_the_rules_broken_and_never_the_words(caplog: pytest.LogCaptureFixture) -> None:
    bad = step(answer="Zanzibar Mill used 999 MMBtu [doc:D1#p1].", cited=["doc:D1#p1"], facts=[
        stated("Zanzibar Mill used 999 MMBtu", ("doc:D1", "999", "MMBtu"))])
    trail: list[dict[str, int]] = []
    with caplog.at_level("WARNING"):
        out = go(Script(step(tool_calls=[call("list_documents")]), bad, bad), trail=trail)
    assert out.status == "unverified" and len(trail) == 2
    assert all(rules["number_in_no_lookup"] == 1 and rules["figure_not_at_source"] == 1 for rules in trail)
    assert "number_in_no_lookup=1" in caplog.text
    for hidden in ("Zanzibar", "999", "D1"):
        assert hidden not in caplog.text and hidden not in json.dumps(trail)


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
