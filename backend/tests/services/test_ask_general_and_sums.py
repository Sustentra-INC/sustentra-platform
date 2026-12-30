"""Ask Sustentra (PRO-165): general questions about greenhouse-gas accounting. No AI call."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.tests.services.test_ask_sustentra import Script, go, step

GENERAL = "Location-based uses the grid's average. Market-based uses what the company bought. Both are Scope 2."


# --- general questions ----------------------------------------------------------------------------------------

def test_a_general_question_gets_an_answer_that_says_it_is_general() -> None:
    out = go(Script(step(general=True, answer=GENERAL)))
    assert out.status == "general" and out.citations == [] and out.model_calls == 1
    assert out.answer == f"{ask.GENERAL_NOTE}\n\n{GENERAL}"


@pytest.mark.parametrize("sneaky", [
    "Kent used 310 MMBtu.",  # an engagement figure from memory
    "The GWP of methane is 27.9.",  # a GWP value from memory
    "Your Scope 1 total is higher than last year.",  # a claim about the engagement
    "Market-based [doc:D1#p1] differs.",
])
def test_a_general_answer_holds_no_figure_and_nothing_about_the_engagement(sneaky: str) -> None:
    bad = step(general=True, answer=sneaky)
    out = go(Script(bad, bad, bad), history=[{"role": "assistant", "text": "Kent used 310 MMBtu."}])
    assert out.status == "unverified" and "310" not in out.answer and "27.9" not in out.answer


def test_an_off_topic_question_is_still_declined() -> None:
    out = go(Script(step(answerable=False, answer="I cannot help with that; I only answer about emissions.")))
    assert out.status == "no_data" and ask.GENERAL_NOTE not in out.answer


def test_the_glossary_lookup_is_the_glossary_pages_own_text() -> None:
    page = Path(__file__).parents[3] / "frontend/features/s1/components/GlossaryPage.tsx"
    block = page.read_text().split("const VOCABULARY_ROWS", 1)[1].split("const STATE_ENUMERATION_ROWS", 1)[0]
    terms = re.findall(r'term:\s*"([^"]+)",\s*means:\s*"([^"]+)"', block)
    assert terms == list(ask_tools.GLOSSARY)
