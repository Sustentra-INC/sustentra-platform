"""Ask Sustentra: every fuel of the product is recognised, a month and a side are checked, and no refusal sentence of
the server reaches the screen. No database and no AI call."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.app.reference.emission_factor_loader import (
    emission_factor_source,
    emission_factor_source_ids,
    fuel_key_map,
)
from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.app.services import calculation_lines as cl
from backend.app.services.ask_sustentra import Contacts, Evidence
from backend.tests.services.test_ask_faults import answers
from backend.tests.services.test_ask_review import point, read, work
from backend.tests.services.test_ask_subjects import SITES
from backend.tests.services.test_ask_sustentra import LOOKUP, Script, never_limited, step


def _product_fuels() -> list[str]:
    names = [f["canonical_name"] for f in fuel_key_map()["fuels"]]
    for source in emission_factor_source_ids():
        try:
            names += [r["fuel_type"] for r in emission_factor_source(source).data.get("mobile_co2") or []]
        except Exception:  # noqa: BLE001 - a listed source whose values are not loaded
            continue
    return list(dict.fromkeys(names))


def _line(level2: str, total: float, site: str = "F1", category: str = "stationary") -> dict[str, Any]:
    return {"key": f"s1:{category}:{level2}:{site}", "label": "Kent Cannery" if site == "F1" else "Tacoma Works",
            "level2": level2, "level2_key": level2, "scope": "s1", "counts_toward": category,
            "results": {"total_co2e_t": total}}


def lines(monkeypatch: pytest.MonkeyPatch, *found: dict[str, Any]) -> Evidence:
    answers(monkeypatch, recalculation_api, "get_recalculation", {"calculation_lines": list(found)})
    held = Evidence()
    read(monkeypatch, held, "get_recalculation", engagement=SITES)
    return held


def check(held: Evidence, answer: str) -> list[str]:
    return ask.check_answer(step(answer=answer), held, looked_up=True)[1]


# --- 2. every fuel the product has -------------------------------------------------------------------------------

@pytest.mark.parametrize("fuel", _product_fuels())
def test_every_fuel_of_the_product_is_recognised(monkeypatch: pytest.MonkeyPatch, fuel: str) -> None:
    held = lines(monkeypatch, _line(cl.slug(fuel), 7.3))
    ref = f"[line:s1:stationary:{cl.slug(fuel)}:F1]"
    assert check(held, f"{fuel} at Kent is 7.3 t CO2e {ref}.") == []
    other = "Natural gas" if fuel != "Natural Gas" else "Propane"
    assert check(held, f"{other} at Kent is 7.3 t CO2e {ref}."), other


SHORT = [
    ("distillate-fuel-oil-no-2", ["diesel", "fuel oil", "No. 2 fuel oil", "heating oil", "distillate fuel oil",
                                  "Diesel Fuel", "#2 fuel oil"]),
    ("diesel-fuel", ["diesel", "Diesel Fuel"]), ("motor-gasoline", ["gasoline", "Motor Gasoline", "petrol"]),
    ("residual-fuel-oil-no-6", ["Residual No. 6", "residual fuel oil", "fuel oil", "No. 6 fuel oil"]),
    ("kerosene-type-jet-fuel", ["jet fuel", "Kerosene-Type Jet Fuel"]),
    ("liquefied-petroleum-gases-lpg", ["LPG", "propane"]), ("propane", ["propane", "LPG"]),
    ("bituminous", ["Bituminous Coal", "coal"]),
    ("compressed-natural-gas-cng", ["CNG", "Compressed Natural Gas"]),
    ("diesel", ["diesel"]), ("fuel-oil", ["fuel oil"]),
]
DIFFERENT = [
    ("distillate-fuel-oil-no-2", ["gasoline", "Residual No. 6", "No. 1 fuel oil", "natural gas", "propane", "coal"]),
    ("diesel-fuel", ["gasoline", "biodiesel", "fuel oil No. 6"]),
    ("motor-gasoline", ["diesel", "aviation gasoline", "natural gasoline", "natural gas"]),
    ("natural-gas", ["compressed natural gas", "natural gasoline", "propane"]),
    ("compressed-natural-gas-cng", ["natural gas", "LNG"]), ("kerosene-type-jet-fuel", ["diesel", "gasoline"]),
    ("bituminous", ["sub-bituminous coal", "anthracite", "coal coke"]), ("kerosene", ["jet fuel"]),
]


@pytest.mark.parametrize(("level2", "words"), SHORT)
def test_the_ordinary_words_for_a_fuel(monkeypatch: pytest.MonkeyPatch, level2: str, words: list[str]) -> None:
    held = lines(monkeypatch, _line(level2, 7.3))
    for word in words:
        assert check(held, f"The {word} line at Kent is 7.3 t CO2e [line:s1:stationary:{level2}:F1].") == [], word


@pytest.mark.parametrize(("level2", "words"), DIFFERENT)
def test_different_fuels_are_not_confused(monkeypatch: pytest.MonkeyPatch, level2: str, words: list[str]) -> None:
    held = lines(monkeypatch, _line(level2, 7.3))
    for word in words:
        assert check(held, f"The {word} line at Kent is 7.3 t CO2e [line:s1:stationary:{level2}:F1]."), word


def test_two_fuels_swapped_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    held = lines(monkeypatch, _line("natural-gas", 56.0), _line("distillate-fuel-oil-no-2", 5.0))
    g, o = "[line:s1:stationary:natural-gas:F1]", "[line:s1:stationary:distillate-fuel-oil-no-2:F1]"
    assert check(held, f"Natural gas makes up 56 t and fuel oil 5 t {g}{o}.") == []
    assert check(held, f"Natural gas is 5 t CO2e and fuel oil is 56 t CO2e {g}{o}.")
    assert check(held, f"Fuel oil is 56 t CO2e {g}.")


# --- 3 and 4: totals, comparisons, shares, sides -------------------------------------------------------------------

def inventory(monkeypatch: pytest.MonkeyPatch, status: str = "exceeds_tolerance") -> Evidence:
    answers(monkeypatch, recalculation_api, "get_recalculation", {
        "scope_totals": {"scope1": {"total_co2e": 61.0}, "scope2_location": {"total_co2e": 46.0}},
        "comparisons": [
            point("scope1_total", "Total Scope 1", 50.0, 61.0, difference=11.0, difference_pct=21.2, status=status),
            point("scope2_location_total", "Total Scope 2 (location-based)", 52.0, 46.0, difference=-6.0,
                  difference_pct=-11.3, status=status)],
        "calculation_lines": [_line("natural-gas", 56.0), _line("distillate-fuel-oil-no-2", 5.0)]})
    held = Evidence()
    read(monkeypatch, held, "get_recalculation", engagement=SITES)
    return held


S1, S2 = "[calc:scope1_total]", "[calc:scope2_location_total]"


@pytest.mark.parametrize("answer", [
    f"Neither scope is within tolerance {S1}{S2}.",
    f"Both scopes are outside tolerance: Scope 1 by 21.2% and Scope 2 by 11.3% {S1}{S2}.",
    f"Both scopes are outside tolerance: Scope 1 by 21.2% {S1} and Scope 2 by 11.3% {S2}.",
    f"The engagement is up to date {S1}.",
    f"The company's Scope 1 figure is 50 t CO2e and Sustentra's is 61 t CO2e {S1}.",
    f"The company's recalculated Scope 1 is 61 t CO2e {S1}.",
])
def test_true_statements_about_the_comparisons_pass(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert check(inventory(monkeypatch), answer) == []


@pytest.mark.parametrize("answer", [
    f"The company's Scope 1 is 61 t CO2e {S1}.", f"The company's Scope 1 is 61 t {S1}.",
    f"The company put Scope 1 at 61 t CO2e {S1}.", f"Sustentra's Scope 1 is 50 t CO2e {S1}.",
    f"Neither scope is outside tolerance {S1}{S2}.", f"Scope 1 is 21.2% {S1}.",
])
def test_wrong_statements_about_the_comparisons_are_refused(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert check(inventory(monkeypatch), answer)


def test_neither_within_is_refused_when_one_is_within(monkeypatch: pytest.MonkeyPatch) -> None:
    held = inventory(monkeypatch, status="within_tolerance")
    assert check(held, f"Neither scope is within tolerance {S1}{S2}.")


def test_a_total_of_both_scopes_may_name_the_basis(monkeypatch: pytest.MonkeyPatch) -> None:
    held = inventory(monkeypatch)
    work(monkeypatch, held, "sum", "calc:scope1|total_co2e_t", "calc:scope2_location|total_co2e_t")
    ref = "[calc:worked:1]"
    assert check(held, f"Total emissions are 107 t CO2e, with Scope 2 on a location basis {ref}.") == []
    assert check(held, f"Total emissions are 107 t CO2e, with Scope 2 on a market basis {ref}.")
    assert check(held, f"Total emissions are 107 t CO2e, with Scope 2 market-based {ref}.")
    assert check(held, f"Scope 2 is 107 t CO2e {ref}.")


def test_a_share_is_of_its_part_in_its_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    held = inventory(monkeypatch)
    work(monkeypatch, held, "share", "line:s1:stationary:natural-gas:F1|total_co2e_t", "calc:scope1|total_co2e_t")
    ref = "[calc:worked:1]"
    assert check(held, f"Natural gas is 92% of Scope 1 {ref}.") == []
    assert check(held, f"Natural gas makes up 92% of Scope 1 emissions {ref}.") == []
    for wrong in ("Fuel oil is 92% of Scope 1", "Natural gas is 92% of Scope 2", "Scope 1 is 92% of natural gas"):
        assert check(held, f"{wrong} {ref}."), wrong


# --- 4. the month of a bill ----------------------------------------------------------------------------------------

def bills(monkeypatch: pytest.MonkeyPatch) -> Evidence:
    from backend.tests.services.ask_months_support import evidence

    return evidence(monkeypatch, [("JAN", "2025-01-01", "2025-01-31", 310), ("FEB", "2025-02-01", "2025-02-28", 500),
                                  ("MID", "2025-03-16", "2025-04-15", 44)])


J, F, M = "[doc:JAN]", "[doc:FEB]", "[doc:MID]"


@pytest.mark.parametrize("answer", [
    f"Kent's January bill is 310 MMBtu {J}.", f"Kent used 500 MMBtu in February {F}.",
    f"Kent used 310 MMBtu in January and 500 MMBtu in February {J}{F}.",
    f"Kent's gas went from 310 MMBtu in January to 500 MMBtu in February {J}{F}.",
    f"In January Kent used 310 MMBtu, and 500 MMBtu in February {J}{F}.",
    f"January: 310 MMBtu; February: 500 MMBtu {J}{F}.", f"Kent used 44 MMBtu in March {M}.",
    f"Kent's April bill is 44 MMBtu {M}.", f"The bill from March to April shows 44 MMBtu {M}.",
])
def test_a_bill_under_its_own_month_passes(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert check(bills(monkeypatch), answer) == []


@pytest.mark.parametrize("answer", [
    f"Kent's January bill is 500 MMBtu {J}{F}.", f"Kent used 310 MMBtu in February {J}.",
    f"Kent used 500 MMBtu in January and 310 MMBtu in February {J}{F}.",
    f"Kent's Feb bill is 310 MMBtu {J}{F}.", f"In March Kent used 500 MMBtu {F}.",
])
def test_a_bill_under_another_month_is_refused(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert check(bills(monkeypatch), answer)


# --- 1. no refusal sentence reaches the screen -----------------------------------------------------------------------

def _run(answer: str, answerable: bool, *, said: str) -> ask.Outcome:
    async def look(c: ask.ToolCall, held: Evidence) -> str:
        held.add_ref(ask.Ref("doc:D1", "document", "gas.pdf", document_id="D1"))
        return json.dumps({"ref": "doc:D1", "error": said}, separators=(",", ":"))

    script = Script(LOOKUP, step(answer=answer, answerable=answerable))
    return asyncio.run(ask.run("q", [], ask=script, look=look, check_limit=never_limited, contacts=Contacts({}),
                               category_ok=lambda k: False, own_sentences=ask_tools.OWN_SENTENCES))


@pytest.mark.parametrize("said", [ask_tools.SUMMARY_REFUSAL, ask_tools.OVERLAP_REFUSAL, ask_tools.UNCOUNTED_REFUSAL,
                                  ask_tools.FLAGGED_REFUSAL, ask_tools.ZERO_REFUSAL])
def test_a_refusal_sentence_is_never_shown(said: str) -> None:
    no_data = _run(said, False, said=said)
    assert (no_data.status, no_data.answer) == ("no_data", ask.NO_DATA_NOTE)
    mixed = _run(f"The file is gas.pdf [doc:D1]. {said}", True, said=said)
    assert mixed.answer == "The file is gas.pdf [doc:D1]."
    marked = _run(f"{said[:-1]} [doc:D1]. The file is gas.pdf [doc:D1].", True, said=said)
    assert marked.answer == "The file is gas.pdf [doc:D1]."
    only = _run(f"{said[:-1]} [doc:D1].", True, said=said)
    assert (only.status, only.answer, only.citations) == ("no_data", ask.NO_DATA_NOTE, [])


def test_a_share_does_not_take_another_side_or_a_reversed_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    held = inventory(monkeypatch)
    work(monkeypatch, held, "share", "line:s1:stationary:natural-gas:F1|total_co2e_t", "calc:scope1|total_co2e_t")
    ref = "[calc:worked:1]"
    for right in ("Of Scope 1, natural gas is 92%", "The natural gas share of Scope 1 is 92%",
                  "Scope 1 is 92% natural gas", "Natural gas is 92% of recalculated Scope 1"):
        assert check(held, f"{right} {ref}.") == [], right
    for wrong in ("Natural gas is 92% of reported Scope 1", "Scope 1 as a share of natural gas is 92%",
                  "92% of Scope 1 is fuel oil", "Kent's natural gas is 92% of Scope 2"):
        assert check(held, f"{wrong} {ref}."), wrong


def test_a_tolerance_breach_does_not_swap_the_two_percentages(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = f"Both scopes are outside tolerance: Scope 1 by 11.3% and Scope 2 by 21.2% {S1}{S2}."
    assert check(inventory(monkeypatch), answer)
