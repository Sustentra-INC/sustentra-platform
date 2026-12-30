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
    ("liquefied-petroleum-gases-lpg", ["LPG", "propane"]),
    ("propane", ["propane", "LPG", "liquefied petroleum gas", "Liquefied Petroleum Gases (LPG)"]),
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

REFUSALS = [ask_tools.SUMMARY_REFUSAL, ask_tools.UNCOUNTED_REFUSAL, ask_tools.FLAGGED_REFUSAL,
            ask_tools.MEASURE_REFUSAL, ask_tools.SIDE_REFUSAL, ask_tools.BASIS_REFUSAL, ask_tools.ZERO_REFUSAL,
            ask_tools.PART_REFUSAL, ask_tools.OVERLAP_REFUSAL]
FINE = "The file is gas.pdf [doc:D1]."


def _run(*replies: str, answerable: bool = True, error: str = "") -> ask.Outcome:
    async def look(c: ask.ToolCall, held: Evidence) -> str:
        held.add_ref(ask.Ref("doc:D1", "document", "gas.pdf", document_id="D1"))
        return json.dumps({"ref": "doc:D1", **({"error": error} if error else {})}, separators=(",", ":"))

    script = Script(LOOKUP, *[step(answer=r, answerable=answerable) for r in replies])
    return asyncio.run(ask.run("q", [], ask=script, look=look, check_limit=never_limited, contacts=Contacts({}),
                               category_ok=lambda k: False, own_sentences=ask_tools.OWN_SENTENCES))


def _changed(said: str) -> list[str]:
    bare, low = said[:-1], said[0].lower() + said[1:-1]
    return [said, bare, said.upper(), f"- {said}", f"**{said}**", f'"{said}"', f"{bare}!", said.replace(",", ""),
            said.replace(" and ", " & "), f"{bare} [doc:D1].", f"I did not add them, because {low} [doc:D1].",
            f"gas.pdf is a bill [doc:D1]; {low}.", f"{bare} - gas.pdf is one [doc:D1].", f"`{bare}` [doc:D1].",
            said.replace(" ", "\u00a0", 2), f"gas.pdf is one bill [doc:D1]. {low}."]


@pytest.mark.parametrize("said", REFUSALS)
def test_a_refusal_sentence_is_sent_back_however_it_is_dressed(said: str) -> None:
    for reply in _changed(said):
        text = reply if "[doc:D1]" in reply else f"{FINE} {reply}"
        out = _run(text, FINE)  # whatever the lookups returned
        assert (out.status, out.answer, out.model_calls) == ("answered", FINE, 3), reply


@pytest.mark.parametrize("said", REFUSALS)
def test_when_the_retries_run_out_the_fallback_is_shown(said: str) -> None:
    reply = f"Both files were checked [doc:D1]. {said}"
    out = _run(reply, reply, reply, reply, reply)
    assert (out.status, out.answer) == ("unverified", ask.UNVERIFIED)
    no_data = _run(reply, answerable=False)
    assert (no_data.status, no_data.answer) == ("no_data", ask.NO_DATA_NOTE)


def test_a_lookup_error_in_the_replys_own_words_stays_whole() -> None:
    reply = "Both files were checked [doc:D1]. No such document on this engagement."
    assert _run(reply, error="No such document on this engagement.").answer == reply


# --- 2. a fuel word goes to the line that fits it best ---------------------------------------------------------------

PAIRS = [
    ("Distillate Fuel Oil No. 2", "Diesel Fuel", "Distillate Fuel Oil No. 2", "Diesel Fuel"),
    ("Distillate Fuel Oil No. 2", "Diesel Fuel", "fuel oil", "diesel"),
    ("Distillate Fuel Oil No. 2", "Diesel Fuel", "Heating oil", "Diesel fuel"),
    ("Distillate Fuel Oil No. 2", "diesel", "Fuel oil", "Diesel"),
    ("Propane", "Liquefied Petroleum Gases (LPG)", "Propane", "LPG"),
    ("Propane", "Liquefied Petroleum Gases (LPG)", "Propane", "Liquefied Petroleum Gases (LPG)"),
    ("Propane", "LPG", "Propane", "LPG"), ("Propane", "Propane Gas", "Propane", "Propane Gas"),
    ("Propane Gas", "Liquefied Petroleum Gases (LPG)", "Propane", "LPG"),
    ("Natural Gas", "Compressed Natural Gas (CNG)", "Natural gas", "CNG"),
    ("Motor Gasoline", "Aviation Gasoline", "Gasoline", "Avgas"),
    ("Distillate Fuel Oil No. 1", "Distillate Fuel Oil No. 2", "No. 1 fuel oil", "No. 2 fuel oil"),
    ("Distillate Fuel Oil No. 2", "Residual Fuel Oil No. 6", "Distillate oil", "Residual oil"),
    ("Residual Fuel Oil No. 5", "Residual Fuel Oil No. 6", "Residual No. 5", "Residual No. 6"),
    ("Kerosene", "Kerosene-Type Jet Fuel", "Kerosene", "Jet fuel"), ("Diesel Fuel", "Biodiesel (100%)", "Diesel",
                                                                  "Biodiesel"),
    ("Liquefied Natural Gas (LNG)", "Natural Gas", "LNG", "Natural gas"),
]


def _ref(fuel: str, site: str = "F1") -> str:
    return f"[line:s1:stationary:{cl.slug(fuel)}:{site}]"


@pytest.mark.parametrize(("one", "other", "word", "second"), PAIRS)
def test_two_confusable_lines_correct_and_swapped(monkeypatch: pytest.MonkeyPatch, one: str, other: str, word: str,
                                                   second: str) -> None:
    held = lines(monkeypatch, _line(cl.slug(one), 5.1), _line(cl.slug(other), 7.3))
    refs = _ref(one) + _ref(other)
    assert check(held, f"{word} is 5.1 t CO2e and {second} is 7.3 t CO2e {refs}.") == []
    assert check(held, f"{word} is 7.3 t CO2e and {second} is 5.1 t CO2e {refs}.")
    assert check(held, f"{word} is 7.3 t CO2e {_ref(other)}.")
    assert check(held, f"{second} is 5.1 t CO2e {_ref(one)}.")


@pytest.mark.parametrize(("one", "other", "word"), [
    ("Distillate Fuel Oil No. 1", "Distillate Fuel Oil No. 2", "Diesel"),
    ("Distillate Fuel Oil No. 2", "Residual Fuel Oil No. 6", "Fuel oil")])
def test_a_word_that_fits_two_lines_equally_is_refused(monkeypatch: pytest.MonkeyPatch, one: str, other: str,
                                                        word: str) -> None:
    held = lines(monkeypatch, _line(cl.slug(one), 5.1), _line(cl.slug(other), 7.3))
    assert check(held, f"{word} is 5.1 t CO2e {_ref(one)}.")


def test_a_named_site_leaves_out_the_other_sites_fuels(monkeypatch: pytest.MonkeyPatch) -> None:
    held = lines(monkeypatch, _line("distillate-fuel-oil-no-2", 5.1), _line("diesel-fuel", 7.3, "F2", "mobile"))
    ref = _ref("Distillate Fuel Oil No. 2")
    assert check(held, f"Kent's diesel line is 5.1 t CO2e {ref}.") == []
    assert check(held, f"The diesel line is 5.1 t CO2e {ref}.")


# --- 3. a share of Scope 1 is not a share of everything --------------------------------------------------------------

EVERYTHING = ["Natural gas is 92% of all emissions", "Natural gas is 92% of total emissions",
              "Natural gas makes up 92% of the company's emissions", "Natural gas is 92% of the inventory",
              "Natural gas is 92% of Scope 1 and 2", "Natural gas is 92% of Scope 1 and Scope 2 emissions",
              "It is 92% of all emissions", "The share of all emissions is 92%", "Natural gas is 92% of emissions",
              "Natural gas is 92% of the total", "Natural gas is 92% of both scopes",
              "Natural gas is 92% of the carbon footprint"]


@pytest.mark.parametrize("answer", EVERYTHING)
def test_a_share_of_scope_1_is_not_a_share_of_everything(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    held = inventory(monkeypatch)
    work(monkeypatch, held, "share", "line:s1:stationary:natural-gas:F1|total_co2e_t", "calc:scope1|total_co2e_t")
    assert check(held, f"{answer} [calc:worked:1].")


def test_a_share_of_both_scopes_may_be_said_of_all_emissions(monkeypatch: pytest.MonkeyPatch) -> None:
    held = inventory(monkeypatch)
    work(monkeypatch, held, "sum", "calc:scope1|total_co2e_t", "calc:scope2_location|total_co2e_t")
    work(monkeypatch, held, "share", "line:s1:stationary:natural-gas:F1|total_co2e_t", "calc:worked:1|result")
    shares = [r for r in held.refs if r.startswith("calc:worked")]
    assert len(shares) == 2, held.figures.keys()
    assert check(held, "Natural gas is 52.3% of all emissions [calc:worked:2].") == []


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


# --- a worked share names its own whole ----------------------------------------------------------------------------

UNNAMED_WHOLE = [
    "Natural gas is 92% of all emissions",
    "Natural gas is responsible for 92% of everything the company emits",
    "Across the whole company, natural gas makes up 92%",
    "Natural gas is 92% of company-wide emissions",
    "Natural gas is 92% of the client's emissions",
    "Natural gas is 92% of the reported year's emissions",
    "Natural gas causes 92% of the emissions in this engagement",
    "Natural gas is 92% of the combined total",
    "Natural gas is 92% of Scopes 1 & 2",
    "Natural gas is 92% of Scope 1+2",
    "Overall, natural gas is 92% of what the company emits",
    "Natural gas is 92% of the grand total",
    "Natural gas is 92% of total GHG emissions",
    "Natural gas is 92% of the company's CO2e",
    "Of all the company's emissions, 92% come from natural gas",
    "92% of emissions come from natural gas",
    "Nearly all emissions, 92%, are from natural gas",
    "Natural gas dominates the footprint at 92%",
    "Natural gas is 92% of the two scopes together",
    "Natural gas is 92% of the greenhouse gas total",
    "Natural gas is 92%",
    "Natural gas is 92% of Scope 2",
    "Scope 1 as a share of natural gas is 92%",
    "92% of Scope 1 is fuel oil",
    "Natural gas is 92% of reported Scope 1",
]


def share(monkeypatch: pytest.MonkeyPatch, part: str, whole: str) -> Evidence:
    held = inventory(monkeypatch)
    work(monkeypatch, held, "share", part, whole)
    return held


GAS_LINE, OIL_LINE = ("line:s1:stationary:natural-gas:F1|total_co2e_t",
                      "line:s1:stationary:distillate-fuel-oil-no-2:F1|total_co2e_t")


@pytest.mark.parametrize("answer", [*UNNAMED_WHOLE, "Natural gas is 92% of company-wide emissions",
                                    "Natural gas is 92% of the footprint", "Kent's natural gas share is 92%",
                                    "Natural gas is 92% of Scope 1 and of all emissions",
                                    "Natural gas is 92% of all emissions in Scope 1 and 2"])
def test_a_share_that_does_not_name_its_whole_is_refused(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    held = share(monkeypatch, GAS_LINE, "calc:scope1|total_co2e_t")
    assert check(held, f"{answer} [calc:worked:1].")


@pytest.mark.parametrize("answer", [
    "Natural gas is 92% of Scope 1", "Natural gas is 92% of the company's Scope 1 emissions",
    "Natural gas is 92% of emissions in Scope 1", "Natural gas is 92% of all emissions in Scope 1",
    "Natural gas is 92% of Scope 1, not of all emissions",
    "Natural gas makes up 92% of Scope 1 rather than of total emissions", "In Scope 1, natural gas makes up 92%",
])
def test_a_share_that_names_its_whole_passes(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    held = share(monkeypatch, GAS_LINE, "calc:scope1|total_co2e_t")
    assert check(held, f"{answer} [calc:worked:1].") == []


def test_a_share_of_a_category_or_a_line_names_it(monkeypatch: pytest.MonkeyPatch) -> None:
    answers(monkeypatch, recalculation_api, "get_recalculation", {
        "comparisons": [point("stationary_combustion_total", "Stationary combustion", 60.0, 61.0)],
        "calculation_lines": [_line("natural-gas", 56.0)]})
    held = Evidence()
    read(monkeypatch, held, "get_recalculation", engagement=SITES)
    work(monkeypatch, held, "share", GAS_LINE, "calc:stationary_combustion_total|recalculated")
    ref = "[calc:worked:1]"
    assert check(held, f"Natural gas is 91.8% of stationary combustion {ref}.") == []
    for wrong in ("Natural gas is 91.8% of Scope 1", "Natural gas is 91.8%"):
        assert check(held, f"{wrong} {ref}."), wrong


@pytest.mark.parametrize("answer", [
    "Natural gas is 52.3% of all emissions", "Natural gas is 52.3% of everything the company emits",
    "Of the two scopes together, natural gas is 52.3%", "Natural gas is 52.3% of the grand total",
    "Natural gas is 52.3% of Scope 1 and 2 emissions",
])
def test_a_true_share_of_both_scopes_passes(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    held = inventory(monkeypatch)
    work(monkeypatch, held, "sum", "calc:scope1|total_co2e_t", "calc:scope2_location|total_co2e_t")
    work(monkeypatch, held, "share", GAS_LINE, "calc:worked:1|result")
    assert check(held, f"{answer} [calc:worked:2].") == []
    for wrong in ("Natural gas is 52.3% of Scope 1", "Of Scope 1, natural gas is 52.3%"):
        assert check(held, f"{wrong} [calc:worked:2]."), wrong


def test_a_whole_that_says_nothing_of_itself_is_named_by_its_label(monkeypatch: pytest.MonkeyPatch) -> None:
    held = Evidence()
    held.figures.update({
        "calc:a|x": ask.Figure(ask.Decimal(1), "t CO2e", "Sample A", measure="co2e", covers=ask_tools.emissions("1", "mobile")),
        "calc:b|x": ask.Figure(ask.Decimal(4), "t CO2e", "Sample B", measure="co2e", covers=ask_tools.emissions("1"))})
    held.take(ask.dump(ask_tools.calculate(ask.ToolArgs(operation="share", values="calc:a|x; calc:b|x"), held)))
    assert check(held, "Sample A is 25% of Sample B [calc:worked:1].") == []
    for wrong in ("Sample A is 25%", "Sample A is 25% of everything"):
        assert check(held, f"{wrong} [calc:worked:1]."), wrong


# --- a share is of a line, a category or a scope; sums and differences keep their sides and dates --------------------

KENT_JAN = ("JAN", "2025-01-01", "2025-01-31", 310)
KENT_FEB = ("FEB", "2025-02-01", "2025-02-28", 500)


def bills_held(monkeypatch: pytest.MonkeyPatch, *bills: tuple[Any, ...],
               lines_held: dict[tuple[str, str], float] | None = None) -> Evidence:
    from backend.tests.services.ask_months_support import evidence

    held = evidence(monkeypatch, list(bills), lines_held)
    held.sites = ("Kent Cannery", "Tacoma Works")
    return held


def of_docs(monkeypatch: pytest.MonkeyPatch, held: Evidence, operation: str, *docs: str) -> dict[str, Any]:
    out = work(monkeypatch, held, operation, *[d if "|" in d else f"doc:{d}|Activity quantity|0" for d in docs])
    held.sites = ("Kent Cannery", "Tacoma Works")  # ``work`` reads with a one-site engagement
    return out


def test_a_share_of_a_sum_of_bills_or_of_one_bill_is_not_worked_out(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import ask_claims

    held = bills_held(monkeypatch, KENT_JAN, KENT_FEB)
    of_docs(monkeypatch, held, "sum", "JAN", "FEB")
    for whole in ("calc:worked:1|result", "doc:FEB|Activity quantity|0"):
        out = of_docs(monkeypatch, held, "share", "JAN", whole)
        assert out == {"error": ask_claims.WHOLE_REFUSAL} if "worked" in whole else "error" in out, whole
    assert ask_claims.WHOLE_REFUSAL in ask_claims.REFUSALS


def test_a_share_of_a_sum_of_lines_is_not_worked_out(monkeypatch: pytest.MonkeyPatch) -> None:
    held = inventory(monkeypatch)
    work(monkeypatch, held, "sum", GAS_LINE, OIL_LINE)
    assert "error" in work(monkeypatch, held, "share", GAS_LINE, "calc:worked:1|result")


@pytest.mark.parametrize("answer", [
    "Kent's January bill is 38.3% of all natural gas", "Kent's January bill is 38.3% of Tacoma's natural gas",
    "Of all natural gas, Kent's January bill is 38.3%", "Kent's January bill is 38.3% of natural gas",
])
def test_the_site_named_after_of_is_the_wholes(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    held = bills_held(monkeypatch, KENT_JAN, lines_held={("F1", "natural-gas"): 810, ("F2", "natural-gas"): 500})
    key = "s1:stationary:natural-gas:F1"  # January on the Kent line's schedule
    held.figures["doc:JAN|quantity|2025-01"] = ask.Figure(
        ask.Decimal(310), "MMBtu", "JAN.pdf 2025-01", measure="activity",
        covers=ask_tools.bill(key, "JAN", "s:2025-01:1"),
        about=ask_tools.ask_claims.row_tags({"line_key": key, "site": "Kent Cannery", "month": "2025-01"}))
    out = of_docs(monkeypatch, held, "share", "doc:JAN|quantity|2025-01", f"line:{key}|activity_total")
    assert out["result"] == 38.3
    assert check(held, f"{answer} [calc:worked:1].")
    for right in ("Kent's January bill is 38.3% of Kent's natural gas", "Kent's January bill is 38.3% of its natural gas",
                  "Kent's January bill is 38.3% of the natural gas at Kent"):
        assert check(held, f"{right} [calc:worked:1].") == [], right


def differs(monkeypatch: pytest.MonkeyPatch, answer: str) -> list[str]:
    held = bills_held(monkeypatch, KENT_JAN, KENT_FEB)
    of_docs(monkeypatch, held, "difference", "JAN", "FEB")
    return check(held, f"{answer} [calc:worked:1].")


@pytest.mark.parametrize("answer", [
    "Kent used 190 MMBtu more gas in January than in February", "January used 190 MMBtu more than February",
    "January used 190 MMBtu more", "February used 190 MMBtu less gas than January",
    "Kent used 190 MMBtu less gas in February than in January", "February used 190 fewer MMBtu",
    "Compared with February, January used 190 MMBtu more", "January exceeded February by 190 MMBtu",
    "January is 190 MMBtu above February", "January minus February is 190 MMBtu",
    "February was 190 MMBtu lower than January", "January's gas use was 190 MMBtu higher than February's",
])
def test_a_difference_said_the_wrong_way_round_is_refused(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert differs(monkeypatch, answer)


@pytest.mark.parametrize("answer", [
    "Kent used 190 MMBtu more gas in February than in January", "February used 190 MMBtu more than January",
    "February used 190 MMBtu more", "January used 190 MMBtu less gas than February",
    "Kent used 190 MMBtu less gas in January than in February", "January used 190 fewer MMBtu",
    "Compared with February, January used 190 MMBtu less", "February exceeded January by 190 MMBtu",
    "February is 190 MMBtu above January", "February minus January is 190 MMBtu",
    "January was 190 MMBtu lower than February", "The difference between January and February is 190 MMBtu",
])
def test_a_true_difference_passes(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert differs(monkeypatch, answer) == []


def summed(monkeypatch: pytest.MonkeyPatch, answer: str, *bills: tuple[Any, ...]) -> list[str]:
    held = bills_held(monkeypatch, *bills)
    of_docs(monkeypatch, held, "sum", *[b[0] for b in bills])
    return check(held, f"{answer} [calc:worked:1].")


TWO_IN_JANUARY = (("J1", "2025-01-01", "2025-01-15", 100), ("J2", "2025-01-16", "2025-01-31", 310))


@pytest.mark.parametrize("answer", [
    "The company used 410 MMBtu in the quarter", "The company used 410 MMBtu in Q1",
    "The company used 410 MMBtu in the first quarter", "The quarterly total is 410 MMBtu",
    "The company used 410 MMBtu in 2025", "The company used 410 MMBtu this year", "Annual use was 410 MMBtu",
    "The company used 410 MMBtu in February", "The company used 410 MMBtu in January and February",
    "The company used 410 MMBtu from January to March", "The company used 410 MMBtu in January 2024",
    "In the first half, the company used 410 MMBtu", "The company used 410 MMBtu over the reporting period",
])
def test_a_sum_given_another_period_is_refused(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert summed(monkeypatch, answer, *TWO_IN_JANUARY)


@pytest.mark.parametrize("answer", [
    "The company used 410 MMBtu in January", "The company used 410 MMBtu in January 2025",
    "The company used 410 MMBtu", "January's two bills add up to 410 MMBtu", "In January the company used 410 MMBtu",
])
def test_a_sum_with_its_own_period_or_none_passes(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert summed(monkeypatch, answer, *TWO_IN_JANUARY) == []


@pytest.mark.parametrize("answer", [
    "Kent used 810 MMBtu in January and February", "Kent used 810 MMBtu from January to February",
    "Kent's January and February bills total 810 MMBtu", "Kent's January bill and February bill total 810 MMBtu",
    "Kent used 810 MMBtu, with January at 310 MMBtu [doc:JAN]",
])
def test_a_two_month_sum_passes(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert summed(monkeypatch, answer, KENT_JAN, KENT_FEB) == []


def test_a_quarter_of_bills_is_the_quarter(monkeypatch: pytest.MonkeyPatch) -> None:
    bills = (KENT_JAN, KENT_FEB, ("MAR", "2025-03-01", "2025-03-31", 200))
    for right in ("Kent used 1,010 MMBtu in the first quarter", "Kent used 1,010 MMBtu in Q1 2025",
                  "Kent used 1,010 MMBtu in January, February and March", "Kent used 1,010 MMBtu in the quarter"):
        assert summed(monkeypatch, right, *bills) == [], right
    for wrong in ("Kent used 1,010 MMBtu in January", "Kent used 1,010 MMBtu in the second quarter",
                  "Kent used 1,010 MMBtu in January and February", "Kent used 1,010 MMBtu in 2025"):
        assert summed(monkeypatch, wrong, *bills), wrong
