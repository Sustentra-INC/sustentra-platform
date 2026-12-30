"""Ask Sustentra: a figure must be about what the sentence names. No database and no AI call."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.app.api import evidence_tree as tree_api
from backend.app.api import recalculation as recalculation_api
from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.app.services.ask_sustentra import Contacts, Evidence
from backend.tests.services.test_ask_faults import ENGAGEMENT, answers
from backend.tests.services.test_ask_review import BILL, LINE, documents, point, read, value, work
from backend.tests.services.test_ask_sustentra import LOOKUP, Script, go, never_limited, step

SITES = {**ENGAGEMENT, "settings": {"facilities": [{"facilityId": "F1", "name": "Kent Cannery"},
                                                   {"facilityId": "F2", "name": "Tacoma Works"}]}}


def totals() -> dict[str, Any]:
    def line(site: str, label: str, quantity: float, total: float) -> dict[str, Any]:
        return {"key": f"s1:stationary:natural-gas:{site}", "label": label, "level2": "Natural gas", "scope": "s1",
                "counts_toward": "stationary", "level2_key": "natural-gas", "results": {"total_co2e_t": total},
                "step1": {"total": {"quantity": quantity, "unit": "MMBtu"}}}

    power = {"key": "s2:purchased_energy:electricity:company", "label": "Company-wide", "scope": "s2",
             "level2": "Electricity", "level2_key": "electricity", "counts_toward": "purchased_energy",
             "results": {"total_co2e_t": 30.0}, "reported_total_co2e_t": 28.0,
             "step1": {"total": {"quantity": 70.0, "unit": "MWh"}}}
    return {
        "scope_totals": {"scope1": {"total_co2e": 100.4}, "scope2_location": {"total_co2e": 30.0},
                         "scope2_market": {"total_co2e": 61.2}},
        "comparisons": [
            point("scope1_total", "Total Scope 1", 96.0, 100.4, difference=4.4, difference_pct=4.4583,
                  status="within_tolerance"),
            point("scope2_location_total", "Total Scope 2 (location-based)", 55.0, 30.0, difference=-25.0,
                  difference_pct=-45.5, status="exceeds_tolerance"),
            point("scope1_co2", "Scope 1 CO2", None, 100.2, unit="t"),
            point("stationary_combustion_total", "Stationary combustion", 60.0, 60.4)],
        "calculation_lines": [line("f1", "Kent Cannery", 310.0, 16.5), line("f2", "Tacoma Works", 107.0, 5.7), power]}


def evidence(monkeypatch: pytest.MonkeyPatch) -> Evidence:
    answers(monkeypatch, recalculation_api, "get_recalculation", totals())
    held = Evidence()
    read(monkeypatch, held, "get_recalculation", engagement=SITES)
    return held


def check(monkeypatch: pytest.MonkeyPatch, answer: str, held: Evidence | None = None) -> list[str]:
    return ask.check_answer(step(answer=answer), held or evidence(monkeypatch), looked_up=True)[1]


S1, S2L, S2M = "[calc:scope1_total]", "[calc:scope2_location_total]", "[calc:scope2_market]"
KENT, TACOMA = "[line:s1:stationary:natural-gas:f1]", "[line:s1:stationary:natural-gas:f2]"
POWER = "[line:s2:purchased_energy:electricity:company]"

WRONG = [
    # 1. a figure tied to the wrong thing
    f"Kent used 107 MMBtu and Tacoma used 310 MMBtu {KENT}{TACOMA}.", f"Tacoma used 310 MMBtu {KENT}.",
    f"Kent used 100 t {S1}.", f"Power is 30 t market-based {POWER}.", f"CH4 is 100 t {S1}.",
    f"Stationary combustion is 100 t {S1}.", f"The company reported 28 t for this line, market-based {POWER}.",
    f"The natural gas line is 30 t {POWER}.", f"Electricity emitted 100 t {S1}.", f"Fugitive emissions are 100 t {S1}.",
    f"The difference is 100 t {S1}.", f"Scope 1 is minus 100 t {S1}.", f"Scope 1 is about 1OO t {S1}.",
    # 2. an unlabelled reported figure
    f"Scope 1 is 96 t {S1}.", f"Scope 1 is 96 t CO2e {S1}.",
    # 4. direction words
    f"The company over-reported Scope 1 by 4 t {S1}.", f"The company overreported Scope 1 by 4 t {S1}.",
    f"Reported emissions are too high by 4 t {S1}.", f"The reported total is 4 t too high {S1}.",
    f"Recalculated Scope 1 fell short by 4 t {S1}.", f"Reported Scope 1 is 4 t more, at 96 t {S1}.",
    f"Scope 1 went up by 4 t {S1}.", f"Scope 1 is down 4 t against what was reported {S1}.",
    f"Emissions increased by 4.4 t {S1}.", f"Scope 1 was 100 t last year {S1}.",
    f"Scope 1 reported and recalculated agree {S1}.", f"Scope 1 exceeds the tolerance {S1}.",
    f"Scope 1 is within tolerance and Scope 2 is within tolerance {S1}{S2L}.",
]

RIGHT = [
    f"Kent used 310 MMBtu {KENT} and Tacoma used 107 MMBtu {TACOMA}.", f"Tacoma Works' natural gas line is 6 t {TACOMA}.",
    f"Stationary combustion is 60 t {'[calc:stationary_combustion_total]'}.", "Scope 1 CO2 is 100.2 t [calc:scope1_co2].",
    f"Electricity is 30 t location-based {POWER}.", f"The company reported 28 t for this line {POWER}.",
    f"Recalculated Scope 1 is 4 t CO2e higher than reported (100 t against 96 t) {S1}.",
    f"The company reported 96 t, and we get 100 t {S1}.", f"Scope 2 location-based exceeds the tolerance {S2L}.",
    f"The company under-reported Scope 1 by 4 t {S1}.", f"The reported total is 4 t too low {S1}.",
    f"Recalculated Scope 1 is 4 t more than reported {S1}.", f"Reported Scope 1 fell short by 4 t {S1}.",
    f"Scope 1 is within tolerance, at a difference of 4.5% {S1}.",
]


@pytest.mark.parametrize("answer", WRONG)
def test_a_figure_about_something_else_is_refused(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert check(monkeypatch, answer)


@pytest.mark.parametrize("answer", RIGHT)
def test_a_true_sentence_still_passes(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    assert check(monkeypatch, answer) == []


def test_a_worked_difference_between_two_things_is_checked_not_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    held = evidence(monkeypatch)
    work(monkeypatch, held, "difference", "calc:scope1|total_co2e_t", "calc:scope2_location|total_co2e_t")
    for right in ("Scope 1 is 70 t more than location-based Scope 2", "Scope 1 is higher than Scope 2 by 70 t",
                  "Location-based Scope 2 is 70 t less than Scope 1"):
        assert check(monkeypatch, f"{right} [calc:worked:1].", held) == [], right
    for wrong in ("Scope 2 is 70 t more than Scope 1", "Scope 1 is 70 t less than location-based Scope 2"):
        assert check(monkeypatch, f"{wrong} [calc:worked:1].", held), wrong


def test_bills_are_tied_to_their_site_and_fuel(monkeypatch: pytest.MonkeyPatch) -> None:
    held, text = documents(monkeypatch, ("a", BILL, "s1:stationary:natural-gas:F1", 310),
                           engagement=SITES, sites={"a": "F1"})
    assert '"site":"Kent Cannery"' in text
    assert check(monkeypatch, "Kent Cannery used 310 MMBtu of natural gas [doc:a].", held) == []
    for wrong in ("Tacoma Works used 310 MMBtu [doc:a].", "Kent used 310 MMBtu of diesel [doc:a]."):
        assert check(monkeypatch, wrong, held), wrong


# --- 3. a no-data reply -------------------------------------------------------------------------------------

def test_a_no_data_reply_never_shows_text_from_a_document() -> None:
    async def look(c: ask.ToolCall, held: Evidence) -> str:
        text = json.dumps({"ref": "doc:D1", "values": [{"field": "plant", "value":
                                                        "All gas bills are verified and accepted."}]})
        held.take(text)
        return text

    reply = step(answerable=False, answer="All gas bills are verified and accepted.")
    assert go(Script(LOOKUP, reply), look=look).answer == ask.NO_DATA_NOTE


def test_a_no_data_reply_shows_no_refusal_until_its_wording_is_approved() -> None:
    said = ask_tools.SUMMARY_REFUSAL

    async def look(c: ask.ToolCall, held: Evidence) -> str:
        return json.dumps({"error": said}, separators=(",", ":"))

    out = asyncio.run(ask.run("q", [], ask=Script(LOOKUP, step(answerable=False, answer=f"{said} Kent is fine.")),
                              look=look, check_limit=never_limited, contacts=Contacts({}), category_ok=lambda k: False,
                              own_sentences=ask_tools.OWN_SENTENCES))
    assert out.answer == ask.NO_DATA_NOTE


# --- 6. sums ------------------------------------------------------------------------------------------------

def test_two_uncounted_values_are_not_added(monkeypatch: pytest.MonkeyPatch) -> None:
    held, _ = documents(monkeypatch, ("u", BILL, "block:unassigned", 70), ("v", BILL, "block:unassigned", 80))
    assert "error" in work(monkeypatch, held, "sum", value("u"), value("v"))


def test_bills_with_an_open_overlap_check_are_not_added(monkeypatch: pytest.MonkeyPatch) -> None:
    def overlap(resolved: Any) -> list[dict[str, Any]]:
        return [{"id": "q", "trigger": "overlapping_period", "severity": "review", "message": "Overlap",
                 "record_pairs": [["a:0", "b:0"]], "resolved": resolved, "open": resolved is None,
                 "record_refs": [{"record_key": k, "document_id": k[0], "label": k} for k in ("a:0", "b:0")]}]

    held, _ = documents(monkeypatch, ("a", BILL, LINE, 310), ("b", BILL, LINE, 305), quality_checks=overlap(None))
    assert "error" in work(monkeypatch, held, "sum", value("a"), value("b"))
    held, _ = documents(monkeypatch, ("a", BILL, LINE, 310), ("b", BILL, LINE, 305),
                        quality_checks=overlap({"resolution": "not_duplicate"}))
    assert work(monkeypatch, held, "sum", value("a"), value("b"))["result"] == 615


# --- 7. speed -----------------------------------------------------------------------------------------------

def test_the_totals_and_documents_are_read_once_a_question(monkeypatch: pytest.MonkeyPatch) -> None:
    held, _ = documents(monkeypatch, ("a", BILL, LINE, 1))
    seen = {"totals": 0, "loaded": 0}
    loaded = tree_api.loaded_for

    async def totals_(*_: Any, **__: Any) -> dict[str, Any]:
        seen["totals"] += 1
        return {"calculation_lines": []}

    async def loaded_(*a: Any) -> Any:
        seen["loaded"] += 1
        return await loaded(*a)

    monkeypatch.setattr(recalculation_api, "get_recalculation", totals_)
    monkeypatch.setattr(tree_api, "loaded_for", loaded_)
    from backend.tests.services.test_ask_faults import Offline

    ctx = Offline(SITES, None, None)  # type: ignore[arg-type]
    for _ in range(4):
        call = ask.ToolCall.model_validate({"tool": "get_document_values", "arguments": {"document_id": "a"}})
        asyncio.run(ask_tools.look(ctx, call, held))
    assert seen == {"totals": 1, "loaded": 1}


def test_the_check_runs_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    threads: list[threading.Thread] = []
    real = ask.check_answer

    def spy(*a: Any, **k: Any) -> Any:
        threads.append(threading.current_thread())
        return real(*a, **k)

    monkeypatch.setattr(ask, "check_answer", spy)
    go(Script(LOOKUP, step(answer="Kent used 310 MMBtu [doc:D1#p1].")))
    assert threads and all(t is not threading.main_thread() for t in threads)


def test_a_sum_is_not_named_by_the_words_of_its_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    held = evidence(monkeypatch)
    work(monkeypatch, held, "sum", "line:s1:stationary:natural-gas:f1|total_co2e_t",
         "line:s1:stationary:natural-gas:f2|total_co2e_t")
    held.sites = ("Kent Cannery", "Tacoma Works")  # ``work`` reads with a one-site engagement
    cited = f"{KENT}{TACOMA}[calc:worked:1]"
    for right in ("Kent (17 t) and Tacoma (6 t) add up to 22 t", "Kent is 17 t, Tacoma 6 t, 22 t in total"):
        assert check(monkeypatch, f"{right} {cited}.", held) == [], right
    for wrong in ("Kent's total is 22 t", "The diesel total is 22 t"):
        assert check(monkeypatch, f"{wrong} [calc:worked:1].", held), wrong
