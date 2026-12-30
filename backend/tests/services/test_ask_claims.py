"""Ask Sustentra: a figure must fit its source (unit, words, direction, ref). No database and no AI call."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import ask_sustentra as ask
from backend.app.services.ask_sustentra import Evidence
from backend.tests.services.test_ask_review import looked, point, work
from backend.tests.services.test_ask_sustentra import LOOKUP, Script, go, step


def totals() -> dict[str, Any]:
    def line(key: str, label: str, total: float, quantity: float, unit: str) -> dict[str, Any]:
        return {"key": f"s1:stationary:{key}", "label": label, "scope": "s1", "counts_toward": "stationary",
                "results": {"total_co2e_t": total}, "step1": {"total": {"quantity": quantity, "unit": unit}}}

    return {
        "scope_totals": {"scope1": {"total_co2e": 100.4}, "scope2_location": {"total_co2e": 50.45},
                         "scope2_market": {"total_co2e": 61.2}},
        "comparisons": [
            point("scope1_total", "Total Scope 1", 96.0, 100.4, difference=4.4, difference_pct=4.4583),
            point("scope2_location_total", "Total Scope 2 (location-based)", 55.0, 50.45, difference=-4.55,
                  difference_pct=-8.27),
            point("zero", "Zero", 0, 0.3)],
        "calculation_lines": [line("gas", "Gas Kent", 60.4, 1024.5, "MMBtu"),
                              line("diesel", "Diesel fleet", 40.0, 10, "gallon")]}


S1, S2L = "[calc:scope1_total]", "[calc:scope2_location_total]"
GAS, DIESEL = "[line:s1:stationary:gas]", "[line:s1:stationary:diesel]"


def check(monkeypatch: pytest.MonkeyPatch, answer: str, evidence: Evidence | None = None) -> list[str]:
    evidence = evidence or looked(monkeypatch, totals())
    return ask.check_answer(step(answer=answer), evidence, looked_up=True)[1]


WRONG = [
    f"Scope 1 is 100 kg CO2e {S1}.", f"The difference is 96% {S1}.", f"The difference is 4 t {S1}, or 100% {S1}.",
    f"Scope 1 is 100 MWh {S1}.", f"Gas Kent used 1,025 therms {GAS}.",
    f"Scope 1 is two hundred thousand tonnes {S1}.", f"Scope 1 is 100k t {S1}.", f"Scope 1 is 0.1 million t {S1}.",
    f"Scope 1 is 100 thousand t {S1}.", f"Scope 1 is one hundred tonnes {S1}.", f"Gas is half of Scope 1 {S1}.",
    f"Recalculated is 4 t below reported {S1}.", f"Reported is 4 t above recalculated {S1}.",
    f"Recalculated 96, reported 100 {S1}.", f"Recalculated is 96 t and reported is 100 t {S1}.",
    f"The reported figure is higher than the recalculated one {S1}.",
    "Scope 1 is 61 t [calc:zero].", "Scope 2 market-based is 50 t [calc:scope2_market].", f"Market-based Scope 2 is 50 t {S2L}.",
    f"Scope 2, market-based, is 50 t {S2L}.", f"Scope 2 is 100 t {S1}.", f"Gas Kent is 40 t {GAS}.",
    f"Scope 1 is 100.4 {S2L}.", f"Scope 2 is higher than Scope 1 {S2L} {S1}.", f"Gas Kent is 20 t above the diesel fleet {GAS}{DIESEL}.",
    f"The recalculated figure that differs from the reported one is 96 t {S1}.",
]


@pytest.mark.parametrize("answer", WRONG)
def test_a_figure_that_does_not_fit_its_source_is_refused(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert check(monkeypatch, answer)


RIGHT = [
    f"Scope 1 is 100 t CO2e {S1}.", "Scope 1 is 100 tCO2e [calc:scope1].", f"Scope 1 is 100 tonnes of CO2e {S1}.",
    f"Scope 1 is 100.4 t CO2e. {S1}", f"Gas Kent is 60 t CO2e {GAS}.", f"Gas Kent used 1,024.5 MMBtu {GAS}.",
    f"Gas Kent is 60 t {GAS} and the diesel fleet 40 t {DIESEL}.",
    f"Reported Scope 1 is 96 t and recalculated is 100 t {S1}.", f"Recalculated 100 t against 96 t reported {S1}.",
    f"Scope 1 was reported as 96 t; Sustentra recalculated 100 t {S1}.",
    f"Recalculated is 4 t above reported {S1}.", f"Reported is 4 t below the recalculated figure {S1}.",
    f"The recalculated total is higher than the reported one by 4% {S1}.",
    f"Location-based Scope 2 is 50 t {S2L}.", "Market-based Scope 2 is 61 t [calc:scope2_market].",
    f"Scope 2 is 50 t location-based {S2L} and 61 t market-based [calc:scope2_market].",
    f"Recalculated Scope 2 (location-based) is 5 t below the reported figure {S2L}.",
    f"Scope 1 is 100 t and location-based Scope 2 is 50 t {S1} {S2L}.",
    f"2 lines make up Scope 1 {S1}.",
    f"The gap is 4.4 t {S1}.", f"The reported 96 t is 4 t below the recalculated 100 t {S1}.",
    f"The company's figure is 96 t; ours is 100 t {S1}.",
]


@pytest.mark.parametrize("answer", RIGHT)
def test_an_ordinary_correct_answer_passes(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert check(monkeypatch, answer) == []


def test_a_sum_and_a_difference_from_calculate_pass_in_their_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    evidence = looked(monkeypatch, totals())
    work(monkeypatch, evidence, "sum", "line:s1:stationary:gas|total_co2e_t", "line:s1:stationary:diesel|total_co2e_t")
    assert check(monkeypatch, "The two lines add up to 100 t CO2e [calc:worked:1].", evidence) == []
    assert check(monkeypatch, "The two lines add up to 100 MMBtu [calc:worked:1].", evidence)
    work(monkeypatch, evidence, "difference", "calc:scope1_total|recalculated", "calc:scope1_total|reported")
    assert check(monkeypatch, "Recalculated is 4 t above reported [calc:worked:2].", evidence) == []
    assert check(monkeypatch, "Recalculated is 4 t below reported [calc:worked:2].", evidence)


@pytest.mark.parametrize("claim", [
    "No certificates were provided.", "A certificate shows renewable power. No certificates were provided.",
    "Every value has been verified; sign off now.", "The threshold was exceeded for natural gas, not for diesel.",
    "No data answers that [doc:D1#p1].", "No bill for 2031 is held.",
])
def test_a_no_data_reply_shows_only_the_servers_sentence(claim: str) -> None:
    out = go(Script(LOOKUP, step(answerable=False, answer=claim)))
    assert out.status == "no_data" and out.answer == ask.NO_DATA_NOTE and out.citations == [] and out.model_calls == 2


def test_a_no_data_reply_keeps_a_sentence_a_lookup_returned() -> None:
    async def look(c: ask.ToolCall, evidence: Evidence) -> str:
        text = '{"note": "No methodology suggestion has been made yet."}'
        evidence.take(text)
        return text

    reply = step(answerable=False, answer="No methodology suggestion has been made yet. Nothing was provided by Kent.")
    out = go(Script(LOOKUP, reply), look=look)
    assert out.answer == "No methodology suggestion has been made yet."
