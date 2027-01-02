"""The facts an answer states, checked against the records, and the answer's words against the facts. No AI call.

Each test gives the records of a small engagement, an answer and the facts a model would state beside it: true, wrong
in the same way as the text, or different from the text.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

import pytest

from backend.app.services import ask_claims, ask_facts
from backend.app.services import ask_sustentra as ask
from backend.tests.services.ask_stated import agrees, stated


def value(number: str, month: str, accepted: bool = True) -> ask_facts.Value:
    return ask_facts.Value(Decimal(number), "MMBtu", accepted, accepted, frozenset({month}), "Kent")


def bill(name: str, held: ask_facts.Value) -> ask_facts.DocState:
    return ask_facts.DocState(name, values=(held,), fields=(held.accepted,), sites=frozenset({"Kent"}),
                              tags=frozenset({("fuel", "natural gas")}))


RECORDS = ask_facts.Records(
    documents={"doc:J": bill("gas-jan.pdf", value("310", "2025-01")),
               "doc:F": bill("gas-feb.pdf", value("290", "2025-02", accepted=False)),
               "doc:X": bill("all-bills-accepted-999.pdf", value("275", "2025-03"))},
    gaps=(ask_facts.Gap("calc:check:gas", "Kent", frozenset({("fuel", "natural gas")}),
                        ask_facts.period_of("2025-05, 2025-07")),),
    sites=("Kent",), months=ask_facts.period_of("2025"))

FIGURES = [ask_claims.Fact(Decimal(n), "mmbtu", f"doc:{ref}", frozenset({("month", month), ("year", "2025")}))
           for ref, n, month in (("J", "310", "january"), ("F", "290", "february"), ("X", "275", "march"))]


def refused(answer: str, *facts: dict[str, Any], records: ask_facts.Records = RECORDS,
            figures: list[ask_claims.Fact] = FIGURES) -> list[str]:
    claims = [ask.Claim.model_validate(f) for f in facts]
    return ask_facts.problems([answer], claims, records, figures, ask.MARKER)


JAN = stated("gas-jan.pdf is accepted", ("doc:J",), kind="state", state="accepted")


def test_a_true_fact_covering_the_words_goes_out() -> None:
    assert refused("gas-jan.pdf is accepted.", JAN) == []
    assert refused("January's bill is 310 MMBtu.",
                   stated("January's bill is 310 MMBtu", ("doc:J", "310", "MMBtu"), period="2025-01")) == []
    assert refused("January and March add up to 585 MMBtu.", stated(
        "January and March add up to 585 MMBtu", ("doc:J", "310", "MMBtu"), ("doc:X", "275", "MMBtu"),
        kind="sum", value="585", period="2025-01, 2025-03")) == []
    assert refused("1 of the 3 documents is not accepted yet.", stated(
        "1 of the 3 documents is not accepted yet", ("documents",), ("doc:F",), kind="count", value="1",
        state="not_accepted")) == []
    assert refused("May and July are missing.",
                   stated("May and July are missing", ("calc:check:gas",), kind="missing", period="2025-05,2025-07")) == []


def test_an_answer_with_no_facts_is_refused() -> None:
    assert refused("gas-jan.pdf is accepted.")


@pytest.mark.parametrize(("answer", "fact"), [
    ("gas-feb.pdf is accepted.", stated("gas-feb.pdf is accepted", ("doc:F",), kind="state", state="accepted")),
    ("gas-jan.pdf is approved.", stated("gas-jan.pdf is approved", ("doc:J",), kind="state", state="signed_off")),
    ("All documents are accepted.", stated("All documents are accepted", ("documents",), kind="all",
                                           state="accepted")),
    ("No values are waiting.", stated("No values are waiting", ("values",), kind="none", state="waiting")),
    ("gas-jan.pdf is 290 MMBtu.", stated("gas-jan.pdf is 290 MMBtu", ("doc:J", "290", "MMBtu"))),
    ("Kent used 310 MMBtu in 2025.", stated("Kent used 310 MMBtu in 2025", ("doc:J", "310", "MMBtu"), period="2025")),
    ("Only July is missing.", stated("Only July is missing", ("calc:check:gas",), kind="missing", period="2025-07")),
    ("March is missing.", stated("March is missing", ("calc:check:gas",), kind="missing", period="2025-03")),
    ("February is higher than January.", stated("February is higher than January", ("doc:F", "290", "MMBtu"),
                                                ("doc:J", "310", "MMBtu"), kind="comparison", state="higher")),
])
def test_a_fact_that_is_not_so_is_refused(answer: str, fact: dict[str, Any]) -> None:
    assert refused(answer, fact)


@pytest.mark.parametrize(("answer", "facts"), [
    ("gas-feb.pdf is accepted.", [JAN | {"words": "gas-feb.pdf is accepted"}]),  # another record's state
    ("gas-jan.pdf and gas-feb.pdf are accepted.",
     [JAN | {"words": "gas-jan.pdf and gas-feb.pdf are accepted"}]),  # a list where only one is checked
    ("gas-jan.pdf is accepted, and so is the total of 999.", [JAN | {"words": "gas-jan.pdf is accepted"}]),
    ("gas-jan.pdf holds 310 MMBtu and gas-feb.pdf holds 275 MMBtu.", [stated(
        "gas-jan.pdf holds 310 MMBtu and gas-feb.pdf holds 275 MMBtu", ("doc:J", "310", "MMBtu"),
        ("doc:X", "275", "MMBtu"))]),
])
def test_text_that_differs_from_its_facts_is_refused(answer: str, facts: list[dict[str, Any]]) -> None:
    assert refused(answer, *facts)


def test_a_file_name_is_never_evidence_for_a_figure() -> None:
    assert ask_claims.facts_of({"ref": "doc:X", "file_name": "all-bills-accepted-999.pdf"}) == []
    assert ask.numbers_in(ask_claims.without_file_names('{"file_name":"bill-999.pdf"}', ["bill-999.pdf"])) == set()


def test_a_draft_may_ask_for_a_month_but_may_not_state_a_figure_or_a_state() -> None:
    claims = [ask.Claim.model_validate(JAN)]

    def held(draft: str) -> list[str]:
        reading = ask_facts.Reading()
        assert ask_facts.problems(["gas-jan.pdf is accepted."], claims, RECORDS, FIGURES, ask.MARKER, drafts=[draft],
                                  reading=reading) == []  # the answer is not refused for its draft
        return reading.draft

    assert held("Please send the gas bill for September 2025.") == []
    assert held("The February bill of 290 MMBtu is accepted.")


def test_one_more_try_is_told_why_and_an_invented_number_is_still_refused_after_rounding() -> None:
    asked: list[str] = []

    async def model(system: str, content: str) -> ask.Step:
        asked.append(content)
        if len(asked) == 1:
            return ask.Step.model_validate({"tool_calls": [{"tool": "list_documents"}]})
        words = "It was 311 MMBtu"  # 310 is the figure; no rounding of it is 311
        return ask.Step.model_validate({"answer": f"{words} [doc:J].", "facts": [stated(words, ("doc:J", "311"))]})

    async def look(call: ask.ToolCall, evidence: ask.Evidence) -> str:
        evidence.add_ref(ask.Ref("doc:J", "document", "gas-jan.pdf"))
        text = '{"ref":"doc:J","quantity":310,"unit":"MMBtu"}'
        evidence.take(text)
        return text

    async def records() -> ask_facts.Records:
        return RECORDS

    async def limit() -> None:
        return None

    out = asyncio.run(ask.run("How much?", [], ask=model, look=look, judge=agrees, check_limit=limit, contacts=ask.Contacts({}),
                              category_ok=lambda key: False, records=records))
    assert (out.status, out.answer, out.model_calls) == ("unverified", ask.UNVERIFIED, 3)
    assert "311" in asked[2] and "No lookup gives" in asked[2]


# --- an id alone backs a name; a number belongs to what is named beside it -------------------------------------

def test_an_id_alone_backs_a_name_and_nothing_said_of_it() -> None:
    assert refused("gas-jan.pdf [doc:J].", stated("gas-jan.pdf", ("doc:J",))) == []
    assert refused("gas-jan.pdf was altered by the supplier [doc:J].",
                   stated("gas-jan.pdf was altered by the supplier", ("doc:J",)))
    assert refused("gas-jan.pdf shows 310 MMBtu.", stated("gas-jan.pdf shows 310 MMBtu", ("doc:J",)))


def test_swapped_figures_are_refused() -> None:
    def said(first: str, second: str) -> list[str]:
        words = f"gas-jan.pdf shows {first} MMBtu and gas-feb.pdf shows {second} MMBtu"
        return refused(words + ".", stated(words, ("doc:J", "310", "MMBtu")), stated(words, ("doc:F", "290", "MMBtu")))

    assert said("310", "290") == []
    assert said("290", "310")


def test_a_request_title_in_a_sentence_about_a_document_is_no_claim_on_the_request() -> None:
    records = ask_facts.Records(documents=RECORDS.documents, gaps=RECORDS.gaps, sites=RECORDS.sites,
                                months=RECORDS.months, requests={"req:1": ("1", frozenset({"requested"}), "July gas bill")})
    words = "The July gas bill is missing"
    assert refused(words + ".", stated(words, ("calc:check:gas",), kind="missing", period="2025-07"),
                   records=records) == []


def test_every_month_covered_is_all_the_months_and_a_figure_may_be_over_another_by_both_amounts() -> None:
    records = ask_facts.Records(documents=RECORDS.documents, sites=("Kent",),
                                months=ask_facts.period_of("2025-01..2025-03"))
    words = "Kent has gas bills for all three months"
    assert refused(words + ".", stated(words, ("months",), ("site:Kent",), kind="all", state="covered"),
                   records=records) == []
    over = (("doc:J", "310", "MMBtu"), ("doc:F", "290", "MMBtu"))
    assert refused("January is over February by 20 MMBtu, or 6.9%.",
                   stated("January is over February by 20 MMBtu", *over, kind="comparison", state="higher", value="20"),
                   stated("or 6.9%", *over, kind="comparison", state="higher", value="6.9", unit="%")) == []
    assert refused("February is over January by 20 MMBtu.",
                   stated("February is over January by 20 MMBtu", *over, kind="comparison", state="higher", value="20"))
