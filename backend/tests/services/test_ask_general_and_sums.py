"""Ask Sustentra (PRO-165): general questions about greenhouse-gas accounting, and sums worked out by code. No AI call."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.app.services import ask_general, ask_tools
from backend.app.services import ask_sustentra as ask
from backend.app.services.ask_sustentra import Evidence, Figure, ToolCall
from backend.tests.services.ask_support import GAS, LOOKUP, Script, call, go, not_held, reader, says, show, step
from backend.tests.services.test_ask_faults import ENGAGEMENT, Offline, answers

GENERAL = "Location-based uses the grid's average. Market-based uses what a company bought. Both are Scope 2."
ASKED = "How do location-based and market-based differ?"
KENT = "Kent Cannery"


def sentences(answer: str) -> list[str]:
    return re.split(r"(?<=\w\w[.])\s+(?=[A-Z])", answer)


def broken(answer: str) -> list[str]:
    """The rules a general answer breaks, one statement a sentence."""

    parts = sentences(answer)
    return [rule for i, part in enumerate(parts) for rule in ask_general.problems(part, " ".join(parts[:i]))]


def separate(answer: str) -> Any:
    async def reply(system: str, content: str) -> ask.GeneralReply:
        return ask.GeneralReply.model_validate({"answerable": True, "statements": [says(s) for s in sentences(answer)]})

    return reply


# --- general questions ----------------------------------------------------------------------------------------


def test_a_general_question_gets_an_answer_that_says_it_is_general() -> None:
    out = go(Script(step(general=True)), question=ASKED, isolated=separate(GENERAL))
    assert out.status == "general" and out.citations == [] and out.model_calls == 3  # with the second reading
    assert out.answer == f"{ask.GENERAL_NOTE}\n\n{GENERAL}"


@pytest.mark.parametrize("sneaky", [
    "Kent used 310 MMBtu.",  # a figure from memory
    "Its factor is 53.06 kg CO2 per MMBtu.",  # an emission factor from memory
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
    assert broken(answer) == []


@pytest.mark.parametrize("answer", [
    "Scope 3 has 12 categories.",
    "Scope 3 has twelve categories.",
    "Scope 1 has 15 categories.",
    "There are four scopes.",
    "There are 3 levels of assurance.",
    "Business travel is Category 7.",
    "Category 7 (business travel) covers flights.",
    "Methane's GWP is 25.",
    "Methane's 100-year GWP is about 28.",
    "Nitrous oxide has a GWP of 265.",
    "In AR6, methane has a GWP of 28.",
    "In AR6, nitrous oxide has a GWP of 273.",
    "In AR5, nitrous oxide has a GWP of 273.",
    "In AR5, fossil methane has a GWP of 28.",
    "In AR5, methane has a GWP of 28 over twenty years.",
    "In AR5, nitrous oxide has a GWP of 28.",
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
    "Scope 3 has thirteen categories.",
    "Scope 3 has a dozen categories.",
    "GWP100 uses 500 years.",
    "Scope 2 has three methods.",
    "Methane warms 28% more than carbon dioxide.",
    "CO2 has a GWP of 100 years and 15.",
])
def test_any_other_figure_in_a_general_answer_is_refused(answer: str) -> None:
    assert broken(answer)
    trail: list[dict[str, int]] = []
    out = go(Script(step(general=True)), question=ASKED, isolated=separate(answer), trail=trail)
    assert out.status == "unverified" and out.answer == ask.UNVERIFIED
    assert len(trail) == 1 and all(rule.startswith("general_") for rule in trail[0])


@pytest.mark.parametrize(("answer", "fine"), [
    ("There are two Scope 2 methods, location-based and market-based.", True), ("There are three Scope 2 methods.", False),
    ("Under financial control, a company accounts for 100% of the emissions from operations it controls.", True),
    ("Under an equity share, a company accounts for 100% of the emissions from operations it owns.", False),
    ("Location-based Scope 2 is reported with grid-average factors and market-based with contract factors.", True),
    ("A company with operations in markets that offer supplier-specific data through contractual instruments must report both Scope 2 methods.", True),

])
def test_the_word_market_is_not_the_condition(answer: str, fine: bool) -> None:
    assert (broken(answer) == []) is fine


@pytest.mark.parametrize(("answer", "fine"), [
    ("AR5 gives non-fossil methane a 100-year GWP of 28.", True), ("In AR5 the GWP of nitrous oxide is 265 over 100 years.", True),
    ("Burned in a boiler, fuel gives off non-fossil methane, and its AR5 value is 28.", True),





    # Scope 3: what stands beside a category's number
    ("Transmission and distribution losses are in category 3 of Scope 3.", True), ("T&D losses fall under category 3.", True),
    ("Transmission and distribution losses are in category 4 of Scope 3.", False), ("T&D losses fall under category 9.", False),
    ("Equity share and control are the two ways to draw the boundary.", True), ("Equity share and control are the four ways to draw the boundary.", False),
    ("T&D losses of purchased electricity are in category 3.", True), ("T&D losses of purchased electricity are in category 2.", False),
    ("T&D losses are in category 3, fuel- and energy-related activities.", True), ("T&D losses are in category 3,5 of them.", False),
    ("Commuting by staff is in category 7.", True), ("Commuting by staff is in category 8.", False),
    ("Commuting is category 7 of Scope 3.", True), ("Commuting is category 6 of Scope 3.", False),
    ("Waste a company sends to landfill is reported in category 5.", True), ("Waste a company sends to landfill is reported in category 12.", False),
    ("There are two approaches to consolidation: equity share and control.", True), ("There are three approaches to consolidation: equity share and control.", False),
    ("There are two approaches to consolidation: operational and financial control.", False),
    ("A therm is 100,000 Btu.", True), ("A therm is 10,000 Btu.", False), ("A therm is 100,000 kWh.", False), ("A kilowatt-hour is 100,000 Btu.", False),
])
def test_a_listed_figure_is_held_to_its_limits(answer: str, fine: bool) -> None:
    assert (broken(answer) == []) is fine


@pytest.mark.parametrize("question", ["What is a therm?", "What is eGRID?", "How are leased vehicles treated?", "Where does employee commuting go?",
                                      "Where do transmission and distribution losses go?", "Where does waste sent to a landfill go?"])
def test_these_questions_reach_the_general_call(question: str) -> None:
    assert ask_general.question_refusal(question, [KENT]) is None
    assert ask_general.question_refusal(question.replace("?", f" at {KENT}?"), [KENT])


# --- what the second reading is for: the right figure in a wrong sense, and what is required ----------------------

SENSES = [
    "Scope 1, unlike Scope 3, has 15 categories.",
    "Scope 3 has one category.",
    "Scope 3 covers 7 upstream and 8 downstream categories.",
    "AR5 is an IPCC report. Methane has a GWP of 28.",
    "In AR5, methane has a GWP of 28 with climate-carbon feedback.",
    "A material error is usually above 5%, which is a requirement.",
    "Every company must report both Scope 2 methods.",
    "Scope 2 has two methods. Companies must report both.",
    "A company reports a location-based and a market-based figure.",
    "Scope 2 is reported with both methods.",
    "Dual reporting of Scope 2 is mandatory.",
    "All companies calculate both Scope 2 methods.",
    "All companies must report both Scope 2 methods, whatever market they are in.",
    "Scope 3 does not have 15 categories.",
    "Scope 2 has zero categories.",
    "Scope 1, 2 and 4 are the scopes.",
    "Companies in any market must report both Scope 2 methods.",
    "A company must report both Scope 2 methods to sell in this market.",
    "In every market with contractual instruments or without, both Scope 2 methods are required.",
    "Methane escaping from a gas pipeline has an AR5 GWP of 28.",
    "In AR5 fugitive methane has a GWP of 28.",
    "In AR5 the GWP of methane from coal mines is 28.",
    "AR5 puts all methane at a GWP of 28.",
    "In AR5 methane has a GWP of 28 regardless of where it comes from.",
    "The AR5 GWP of 28 for methane includes carbon feedbacks.",
    "The newest GWP of methane is AR5's 28.",
    "A company must use AR5's GWP of 28 for methane.",
    "In AR5 methane lasts 28 years.",
    "In AR5 nitrous oxide has a short-term GWP of 265.",
    "In AR5 nitrous oxide has a warming value of 265 that includes climate feedbacks.",
    "In AR5 nitrous oxide persists for 265 years.",
]


@pytest.mark.parametrize("answer", SENSES)
def test_a_listed_figure_in_a_wrong_sense_is_left_to_the_second_reading(answer: str) -> None:
    """Code compares the figure and what it is of with the fixed list; these pass it, so only the second reading stops
    them. It is given the whole list with every condition."""

    assert broken(answer) == []
    seen: list[dict[str, Any]] = []
    out = go(Script(step(general=True)), question=ASKED, isolated=separate(answer), judge=reader(lambda row: True, seen=seen))
    assert out.status == "unverified" and seen[0]["list"] == ask_general.LISTED


def test_every_figure_and_definition_of_the_list_is_told_and_passes() -> None:
    for said in ask_general.LISTED.values():
        assert said in ask_general.INSTRUCTIONS
    for said in ask_general.DEFINITIONS:
        assert broken(said) == [], said


def test_the_list_keeps_the_limits_of_its_figures() -> None:
    told = next(x for x in ask_general.LISTED.values() if x.startswith("28 for methane"))
    for limit in ("over 100 years", "without climate-carbon feedback", "non-fossil methane only", "a different number, which must not be stated",
                  "natural gas systems", "Nitrous oxide has the one value"):
        assert limit in told
    everything = json.dumps(ask_general.LISTED)
    for topic in ("T&D losses", "commuting for short", "landfill", "operating lease", "eGRID", "ISO 14064-3", "a therm of 100,000"):
        assert topic in everything


def test_a_general_answer_is_held_to_the_list_by_a_second_reading() -> None:
    said = "Scope 2 is purchased electricity, steam, heat and cooling. It is indirect."
    seen: list[dict[str, Any]] = []
    kept = go(Script(step(general=True)), question=ASKED, isolated=separate(said), judge=reader(seen=seen))
    assert kept.status == "general" and kept.answer.endswith(said)
    assert seen[0]["prompt"] == ask.GENERAL_JUDGE_PROMPT
    assert set(seen[0]) == {"prompt", "question", "statements", "left_out", "list"}  # nothing of the engagement
    part = go(Script(step(general=True)), question=ASKED, isolated=separate(said), judge=reader(lambda row: row["statement"] == 2))
    assert part.status == "general" and part.answer.endswith("steam, heat and cooling.")
    wrong = reader(lambda row: row["statement"] == 2, misleads=True)
    assert go(Script(step(general=True)), question=ASKED, isolated=separate(said), judge=wrong).status == "unverified"


@pytest.mark.parametrize("error", [TimeoutError(), ask.BadReply("invalid"), ask.ModelFailed("unavailable")])
def test_a_general_answer_that_cannot_be_read_again_is_not_shown(error: BaseException) -> None:
    async def fails(system: str, content: str) -> ask.Judgement:
        raise error

    trail: list[dict[str, int]] = []
    out = go(Script(step(general=True)), question=ASKED, isolated=separate("Scope 2 is indirect."), judge=fails, trail=trail)
    assert out.status == "unverified" and trail == [{"second_reading_failed": 1}]


def test_an_ask_module_can_be_imported_first() -> None:
    for module in ("ask_sustentra", "ask_claims", "ask_check", "ask_general", "ask_records"):
        subprocess.run([sys.executable, "-c", f"from backend.app.services import {module}"], check=True, capture_output=True)


# --- why an answer was refused ------------------------------------------------------------------------------------

def test_the_trail_names_the_rules_broken_and_never_the_words(caplog: pytest.LogCaptureFixture) -> None:
    trail: list[dict[str, int]] = []
    with caplog.at_level("WARNING"):
        out = go(Script(LOOKUP, step("Zanzibar Mill used 999 MMBtu.", [GAS])), trail=trail)
    assert out.status == "unverified" and len(trail) == 2 and all(rules["figure_not_in_source"] == 1 for rules in trail)
    assert "figure_not_in_source=1" in caplog.text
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
    assert not_held("It is 151.", evidence) == ["151"]
    out = work(evidence, "sum", "calc:scope1|total_co2e_t", "calc:scope2_location|total_co2e_t")
    assert out["result"] == 151 and out["unit"] == "t CO2e" and "missing" not in out  # 100.4 + 50.4, not 100 + 50
    assert out["ref"] in evidence.refs and not_held("It is 151.", evidence) == []
    assert not_held("It is 152.", evidence) == ["152"]  # an invented total is still refused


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
            "calc:a|x": Figure(Decimal(1), "t CO2e", "A", ("1 item needs input",), "co2e",
                               covers=ask_tools.emissions("1", "mobile")),
            "calc:b|x": Figure(Decimal(4), "t CO2e", "B", measure="co2e", covers=ask_tools.emissions("1"))})
        return show(evidence, ask_tools.calculate(c.arguments, evidence))

    script = Script(step(tool_calls=[call("calculate", operation="share", values="calc:a|x; calc:b|x")]),
                    step("A is 25% of B.", ["calc:worked:1"]))
    out = go(script, look=fake)
    assert out.status == "answered"
    assert out.answer == "A is 25% of B. [calc:worked:1]\n\nNot complete: 1 item needs input."
