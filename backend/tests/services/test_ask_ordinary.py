"""Ask Sustentra: ordinary right answers go out (and their wrong twins do not). No database and no AI call."""

from __future__ import annotations

import subprocess
import sys
from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.app.services import ask_claims, ask_facts, ask_general
from backend.app.services.ask_sustentra import Evidence, Step, check_answer
from backend.tests.services.ask_stated import stated
from backend.tests.services.test_ask_faults import answers
from backend.tests.services.test_ask_fuels_months import _line
from backend.tests.services.test_ask_review import point, read
from backend.tests.services.test_ask_subjects import SITES

GAS, OIL = "[line:s1:stationary:natural-gas:F1]", "[line:s1:stationary:distillate-fuel-oil-no-2:F1]"
S1, S2 = "[calc:scope1_total]", "[calc:scope2_location_total]"


def looked(monkeypatch: pytest.MonkeyPatch) -> Evidence:
    checks = [{"id": "gas", "trigger": "missing_month", "severity": "warning", "category": "stationary_combustion",
               "facility": "Tacoma Works", "documents": ["T1"],
               "message": "Tacoma Works fuel (natural gas): no bill covers Mar 2025 (65.6% of the period is covered).",
               "detail": {"coverage_percent": 65.6}},
              {"id": "power", "trigger": "missing_month", "severity": "warning", "category": "purchased_electricity",
               "facility": "Kent Cannery", "documents": ["E1"],
               "message": "Kent Cannery electricity: no bill covers Feb 2025 (34.4% of the period is covered).",
               "detail": {"coverage_percent": 34.4}}]
    answers(monkeypatch, recalculation_api, "get_recalculation", {
        "scope_totals": {"scope1": {"total_co2e": 61.0}, "scope2_location": {"total_co2e": 46.0}},
        "comparisons": [point("scope1_total", "Scope 1 (Total)", 50.0, 61.0, difference=11.0, difference_pct=22.0,
                              status="exceeds_tolerance"),
                        point("scope2_location_total", "Scope 2 (Total), location-based", 52.0, 46.0, difference=-6.0,
                              status="exceeds_tolerance")],
        "calculation_lines": [_line("natural-gas", 56.0), _line("distillate-fuel-oil-no-2", 5.0)],
        "quality_checks": checks, "tolerance_pct": 5.0})
    held = Evidence()
    read(monkeypatch, held, "get_recalculation", engagement=SITES)
    return held


RECORDS = ask_facts.Records(
    sites=("Kent Cannery", "Tacoma Works"), months=ask_facts.period_of("2025"),
    line_sites={GAS[1:-1]: "kent cannery", OIL[1:-1]: "kent cannery"},
    gaps=tuple(ask_facts.Gap(f"calc:check:{ref}", site, ask_claims.check_tags({"category": category, "message": said}),
                             ask_facts.period_of(month)) for ref, site, category, said, month in (
        ("gas", "Tacoma Works", "stationary_combustion", "Tacoma Works fuel (natural gas)", "2025-03"),
        ("power", "Kent Cannery", "purchased_electricity", "Kent Cannery electricity", "2025-02"))))


def refused(held: Evidence, answer: str, facts: list[dict[str, Any]]) -> list[str]:
    reply = Step.model_validate({"answer": answer, "facts": facts})
    return check_answer(reply, held, RECORDS, looked_up=True)[1]


def one(words: str, ref: str, value: str, unit: str = "t CO2e", **fields: str) -> dict[str, Any]:
    return stated(words, (ref, value, unit), **fields)


T1, T2, G, OL = "calc:scope1_total", "calc:scope2_location_total", GAS[1:-1], OIL[1:-1]
LINES = [one("natural gas 56 t CO2e", G, "56"), one("distillate fuel oil 5 t CO2e", OL, "5")]
BOTH = ("Scope 1 is 61 t CO2e", [one("Scope 1 is 61 t CO2e", "calc:scope1", "61")] + LINES)


@pytest.mark.parametrize(("answer", "facts"), [
    (f"Scope 1: 61 t CO2e (reported: 50 t CO2e) [calc:scope1]{S1}",
     [one("Scope 1: 61 t CO2e", "calc:scope1", "61"), one("reported: 50 t CO2e", T1, "50")]),
    (f"Scope 2 location-based: 46 t CO2e (reported: 52 t CO2e) {S2}",
     [one("Scope 2 location-based: 46 t CO2e", T2, "46"), one("reported: 52 t CO2e", T2, "52")]),
    (f"Scope 1 is 61 t CO2e recalculated against a reported 50 t CO2e, a difference of 11 t CO2e (22%), which "
     f"exceeds the 5% tolerance {S1}",
     [one("Scope 1 is 61 t CO2e recalculated", T1, "61"), one("a reported 50 t CO2e", T1, "50"),
      one("a difference of 11 t CO2e (22%)", T1, "11"), one("(22%)", T1, "22", "%"),
      stated("which exceeds the 5% tolerance", (T1,), kind="state", state="exceeds_tolerance"),
      one("the 5% tolerance", "-", "5", "%")]),
    (f"Scope 2 location-based is 46 t CO2e recalculated versus 52 t CO2e reported, 6 t CO2e lower {S2}",
     [one("Scope 2 location-based is 46 t CO2e recalculated", T2, "46"), one("52 t CO2e reported", T2, "52"),
      stated("46 t CO2e recalculated versus 52 t CO2e reported, 6 t CO2e lower", (T2, "46", "t CO2e"),
             (T2, "52", "t CO2e"), kind="comparison", state="lower", value="6")]),
    (f"Recalculated Scope 1 is 61 t CO2e compared with 50 t CO2e reported, 11 t CO2e higher {S1}",
     [stated("Recalculated Scope 1 is 61 t CO2e compared with 50 t CO2e reported, 11 t CO2e higher",
             (T1, "61", "t CO2e"), (T1, "50", "t CO2e"), kind="comparison", state="higher", value="11")]),
    (f"{BOTH[0]} [calc:scope1]: natural gas 56 t CO2e {GAS} and distillate fuel oil 5 t CO2e {OIL}", BOTH[1]),
    (f"{BOTH[0]}: natural gas 56 t CO2e {GAS} and distillate fuel oil 5 t CO2e {OIL}", BOTH[1]),
    ("Tacoma Works' gas bills cover 65.6% of the period; March 2025 is missing [calc:check:gas]",
     [one("Tacoma Works' gas bills cover 65.6% of the period", "calc:check:gas", "65.6", "%"),
      stated("March 2025 is missing", ("calc:check:gas",), kind="missing", period="2025-03")]),
    ("Kent Cannery's electricity bills cover only 34.4% of the period [calc:check:power]",
     [one("Kent Cannery's electricity bills cover only 34.4% of the period", "calc:check:power", "34.4", "%")]),
    ("The electricity bills cover 34.4% of the period at Kent [calc:check:power]",
     [one("The electricity bills cover 34.4% of the period at Kent", "calc:check:power", "34.4", "%")]),
    (f"Natural gas (56 t CO2e) and fuel oil (5 t CO2e) are both in Scope 1 {GAS}{OIL}",
     [stated("Natural gas (56 t CO2e) and fuel oil (5 t CO2e) are both in Scope 1", (G, "56", "t CO2e"),
             (OL, "5", "t CO2e"))]),
])
def test_a_right_answer_goes_out(monkeypatch: pytest.MonkeyPatch, answer: str, facts: list[dict[str, Any]]) -> None:
    assert refused(looked(monkeypatch), answer + ".", facts) == []


@pytest.mark.parametrize(("answer", "facts"), [
    (f"Scope 1: 50 t CO2e (reported: 61 t CO2e) {S1}",  # the facts are right, the text has the two swapped
     [one("Scope 1: 50 t CO2e", T1, "61"), one("reported: 61 t CO2e", T1, "50")]),
    ("Emissions are 61 t CO2e (Scope 2) [calc:scope1]",
     [one("Emissions are 61 t CO2e (Scope 2)", "calc:scope1", "61")]),
    (f"Scope 2 location-based is 46 t CO2e recalculated versus 52 t CO2e reported, 6 t CO2e higher {S2}",
     [stated("46 t CO2e recalculated versus 52 t CO2e reported, 6 t CO2e higher", (T2, "46", "t CO2e"),
             (T2, "52", "t CO2e"), kind="comparison", state="higher", value="6")]),
    (f"Recalculated Scope 1 is 61 t CO2e compared with 50 t CO2e reported, 11 t CO2e lower {S1}",
     [stated("Recalculated Scope 1 is 61 t CO2e compared with 50 t CO2e reported, 11 t CO2e lower",
             (T1, "50", "t CO2e"), (T1, "61", "t CO2e"), kind="comparison", state="lower", value="11")]),
    (f"Scope 1 is 61 t CO2e recalculated against 50 t CO2e reported, which is within the 5% tolerance {S1}",
     [one("Scope 1 is 61 t CO2e recalculated", T1, "61"), one("50 t CO2e reported", T1, "50"),
      stated("which is within the 5% tolerance", (T1,), kind="state", state="within_tolerance"),
      one("the 5% tolerance", "-", "5", "%")]),
    (f"The difference is 5% {S1}", [one("The difference is 5%", T1, "5", "%")]),
    (f"Natural gas is 61 t CO2e {GAS}", [one("Natural gas is 61 t CO2e", G, "61")]),
    (f"Scope 1 is 46 t CO2e: natural gas 56 t CO2e {GAS}",
     [one("Scope 1 is 46 t CO2e", T2, "46"), one("natural gas 56 t CO2e", G, "56")]),
    ("Kent Cannery's gas bills cover 65.6% of the period [calc:check:gas]",
     [one("Kent Cannery's gas bills cover 65.6% of the period", "calc:check:gas", "65.6", "%")]),
    ("Tacoma Works' electricity bills cover 65.6% of the period [calc:check:gas]",
     [one("Tacoma Works' electricity bills cover 65.6% of the period", "calc:check:gas", "65.6", "%")]),
    ("Tacoma Works' gas bills cover 34.4% of the period [calc:check:gas]",
     [one("Tacoma Works' gas bills cover 34.4% of the period", "calc:check:power", "34.4", "%")]),
    ("Scope 1 is 61 t CO2e: all of it from Tacoma Works [calc:scope1]",
     [one("Scope 1 is 61 t CO2e: all of it from Tacoma Works", "calc:scope1", "61")]),
    (f"Scope 1 is 61 t CO2e (reported: 50 t CO2e) for Tacoma Works {S1}",
     [one("Scope 1 is 61 t CO2e", T1, "61"), one("reported: 50 t CO2e) for Tacoma Works", T1, "50")]),
    (f"Scope 1 is 61 t CO2e (reported: 50 t CO2e) from the electricity line {S1}",
     [one("Scope 1 is 61 t CO2e", T1, "61"), one("reported: 50 t CO2e) from the electricity line", T1, "50")]),
])
def test_its_wrong_twin_does_not(monkeypatch: pytest.MonkeyPatch, answer: str, facts: list[dict[str, Any]]) -> None:
    assert refused(looked(monkeypatch), answer + ".", facts), answer


@pytest.mark.parametrize("answer", [
    "Global warming potential is usually compared over 100 years.",
    "The GHG Protocol groups Scope 3 into 15 categories.",
    "Verifiers often use a materiality threshold of 5%.",
    "Location-based Scope 2 uses the average factor of the grid where the electricity is used; market-based uses the "
    "factors of the contracts and certificates the company bought.",
    "Methane has a higher warming effect than carbon dioxide, roughly twenty-eight times over 100 years.",
])
def test_a_general_answer_may_state_a_well_known_figure(answer: str) -> None:
    assert ask_general.answer_refusal(answer) is None


@pytest.mark.parametrize("answer", [
    "Kent used 310 MMBtu.", "Scope 1 was 61 t CO2e.", "The factor is 53.06 kg CO2 per MMBtu.", "A site used 100 MWh.",
])
def test_a_general_answer_states_no_quantity_or_factor(answer: str) -> None:
    assert ask_general.answer_refusal(answer)


@pytest.mark.parametrize("module", ["ask_sustentra", "ask_claims", "ask_facts"])
def test_an_ask_module_can_be_imported_first(module: str) -> None:
    code = f"from backend.app.services import {module}, ask_facts\nassert ask_facts.STATES"
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True)
