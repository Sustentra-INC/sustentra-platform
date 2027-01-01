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
from backend.app.services import ask_facts
from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.app.services import calculation_lines as cl
from backend.app.services.ask_sustentra import Contacts, Evidence
from backend.tests.services.test_ask_faults import answers
from backend.tests.services.test_ask_review import point, read, work
from backend.tests.services.test_ask_subjects import SITES
from backend.tests.services.test_ask_sustentra import LOOKUP, Script, never_limited, step
from backend.tests.services.ask_stated import agrees, stated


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












# --- 4. the month of a bill ----------------------------------------------------------------------------------------

def bills(monkeypatch: pytest.MonkeyPatch) -> Evidence:
    from backend.tests.services.ask_months_support import evidence

    return evidence(monkeypatch, [("JAN", "2025-01-01", "2025-01-31", 310), ("FEB", "2025-02-01", "2025-02-28", 500),
                                  ("MID", "2025-03-16", "2025-04-15", 44)])


J, F, M = "[doc:JAN]", "[doc:FEB]", "[doc:MID]"






# --- 1. no refusal sentence reaches the screen -----------------------------------------------------------------------

REFUSALS = [ask_tools.SUMMARY_REFUSAL, ask_tools.UNCOUNTED_REFUSAL, ask_tools.FLAGGED_REFUSAL,
            ask_tools.MEASURE_REFUSAL, ask_tools.SIDE_REFUSAL, ask_tools.BASIS_REFUSAL, ask_tools.ZERO_REFUSAL,
            ask_tools.PART_REFUSAL, ask_tools.OVERLAP_REFUSAL]
FINE = "The file is gas.pdf [doc:D1]."


def _run(*replies: str, answerable: bool = True, error: str = "") -> ask.Outcome:
    async def look(c: ask.ToolCall, held: Evidence) -> str:
        held.add_ref(ask.Ref("doc:D1", "document", "gas.pdf", document_id="D1"))
        return json.dumps({"ref": "doc:D1", **({"error": error} if error else {})}, separators=(",", ":"))

    named = stated(FINE.rstrip("."), ("doc:D1",))
    script = Script(LOOKUP, *[step(answer=r, answerable=answerable, facts=[named] if FINE[:-10] in r else [])
                              for r in replies])

    async def records() -> ask_facts.Records:
        return ask_facts.Records(documents={"doc:D1": ask_facts.DocState("gas.pdf")})

    return asyncio.run(ask.run("q", [], ask=script, look=look, judge=agrees, check_limit=never_limited, contacts=Contacts({}),
                               category_ok=lambda k: False, own_sentences=ask_tools.OWN_SENTENCES,
                               records=records))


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
        assert (out.status, out.answer, out.model_calls) == ("answered", FINE, 4), reply


@pytest.mark.parametrize("said", REFUSALS)
def test_when_the_retries_run_out_the_fallback_is_shown(said: str) -> None:
    reply = f"Both files were checked [doc:D1]. {said}"
    out = _run(reply, reply, reply, reply, reply)
    assert (out.status, out.answer) == ("unverified", ask.UNVERIFIED)
    no_data = _run(reply, answerable=False)
    assert (no_data.status, no_data.answer) == ("no_data", ask.NO_DATA_NOTE)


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








# --- 3. a share of Scope 1 is not a share of everything --------------------------------------------------------------

EVERYTHING = ["Natural gas is 92% of all emissions", "Natural gas is 92% of total emissions",
              "Natural gas makes up 92% of the company's emissions", "Natural gas is 92% of the inventory",
              "Natural gas is 92% of Scope 1 and 2", "Natural gas is 92% of Scope 1 and Scope 2 emissions",
              "It is 92% of all emissions", "The share of all emissions is 92%", "Natural gas is 92% of emissions",
              "Natural gas is 92% of the total", "Natural gas is 92% of both scopes",
              "Natural gas is 92% of the carbon footprint"]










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




def differs(monkeypatch: pytest.MonkeyPatch, answer: str) -> list[str]:
    held = bills_held(monkeypatch, KENT_JAN, KENT_FEB)
    of_docs(monkeypatch, held, "difference", "JAN", "FEB")
    return check(held, f"{answer} [calc:worked:1].")






def summed(monkeypatch: pytest.MonkeyPatch, answer: str, *bills: tuple[Any, ...]) -> list[str]:
    held = bills_held(monkeypatch, *bills)
    of_docs(monkeypatch, held, "sum", *[b[0] for b in bills])
    return check(held, f"{answer} [calc:worked:1].")


TWO_IN_JANUARY = (("J1", "2025-01-01", "2025-01-15", 100), ("J2", "2025-01-16", "2025-01-31", 310))








