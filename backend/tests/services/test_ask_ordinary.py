"""Ask Sustentra: ordinary right answers go out (and their wrong twins do not). No database and no AI call."""

from __future__ import annotations

import subprocess
import sys

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.app.services import ask_general
from backend.app.services.ask_sustentra import Evidence
from backend.tests.services.test_ask_faults import answers
from backend.tests.services.test_ask_fuels_months import _line, check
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


@pytest.mark.parametrize("answer", [
    f"Scope 1: 61 t CO2e (reported: 50 t CO2e) [calc:scope1]{S1}",
    f"Scope 2 location-based: 46 t CO2e (reported: 52 t CO2e) {S2}",
    f"Scope 1 is 61 t CO2e recalculated against a reported 50 t CO2e, a difference of 11 t CO2e (22%), which "
    f"exceeds the 5% tolerance {S1}",
    f"Scope 2 location-based is 46 t CO2e recalculated versus 52 t CO2e reported, 6 t CO2e lower {S2}",
    f"Recalculated Scope 1 is 61 t CO2e compared with 50 t CO2e reported, 11 t CO2e higher {S1}",
    f"Scope 1 is 61 t CO2e [calc:scope1]: natural gas 56 t CO2e {GAS} and distillate fuel oil 5 t CO2e {OIL}",
    f"Scope 1 is 61 t CO2e: natural gas 56 t CO2e {GAS} and distillate fuel oil 5 t CO2e {OIL}",
    "Tacoma Works' gas bills cover 65.6% of the period; March 2025 is missing [calc:check:gas]",
    "Kent Cannery's electricity bills cover only 34.4% of the period [calc:check:power]",
    "The electricity bills cover 34.4% of the period at Kent [calc:check:power]",
    f"Natural gas (56 t CO2e) and fuel oil (5 t CO2e) are both in Scope 1 {GAS}{OIL}",
])
def test_a_right_answer_goes_out(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert check(looked(monkeypatch), answer + ".") == []


@pytest.mark.parametrize("answer", [
    f"Scope 1: 50 t CO2e (reported: 61 t CO2e) {S1}",
    f"Scope 2 location-based: 52 t CO2e (reported: 46 t CO2e) {S2}",
    "Emissions are 61 t CO2e (Scope 2) [calc:scope1]",
    f"Scope 2 location-based is 46 t CO2e recalculated versus 52 t CO2e reported, 6 t CO2e higher {S2}",
    f"Scope 2 location-based is 52 t CO2e reported versus 46 t CO2e recalculated, 6 t CO2e lower {S2}",
    f"Recalculated Scope 1 is 61 t CO2e compared with 50 t CO2e reported, 11 t CO2e lower {S1}",
    f"Scope 1 is 61 t CO2e recalculated against 50 t CO2e reported, which is within the 5% tolerance {S1}",
    f"The difference is 5% {S1}",
    f"Scope 2 is 61 t CO2e: natural gas 56 t CO2e {GAS} and distillate fuel oil 5 t CO2e {OIL}",
    f"Natural gas is 61 t CO2e {GAS}",
    f"Scope 1 is 46 t CO2e: natural gas 56 t CO2e {GAS}",
    "Kent Cannery's gas bills cover 65.6% of the period [calc:check:gas]",
    "Tacoma Works' electricity bills cover 65.6% of the period [calc:check:gas]",
    "Tacoma Works' gas bills cover 34.4% of the period [calc:check:gas]",
    "Scope 1 is 61 t CO2e: all of it from Tacoma Works [calc:scope1]",
    f"Scope 1 is 61 t CO2e (reported: 50 t CO2e) for Tacoma Works {S1}",
    f"Scope 1 is 61 t CO2e (reported: 50 t CO2e) from the electricity line {S1}",
])
def test_its_wrong_twin_does_not(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert check(looked(monkeypatch), answer + "."), answer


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


@pytest.mark.parametrize("module", ["ask_sustentra", "ask_claims"])
def test_an_ask_module_can_be_imported_first(module: str) -> None:
    code = (f"from backend.app.services import {module}, ask_claims\n"
            "assert ask_claims._Sentence('natural gas', ()).found['fuel']")
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True)
