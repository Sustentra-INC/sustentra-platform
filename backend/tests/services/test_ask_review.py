"""Ask Sustentra: the cases the review of 29 Dec found (made-up engagement). No database and no AI call."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.app.api import evidence_tree as tree_api
from backend.app.api import recalculation as recalculation_api
from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.app.services.ask_sustentra import Evidence, ToolCall
from backend.tests.services.test_ask_faults import ENGAGEMENT, Offline, answers, methodology
from backend.tests.services.test_ask_sustentra import call, step

SITES = {**ENGAGEMENT, "settings": {"facilities": [{"facilityId": "F1", "name": "Kent Cannery"}]}}
RENO = {"exclusion:boundary": {"field_id": "exclusion:boundary", "suggestion": None, "decision": {
    "status": "accepted", "value": "Reno Depot (leased, outside operational control under the GHG Protocol); "
                                   "Biogenic emissions excluded as Immaterial"}}}


def node(status: str, *missing: str) -> dict[str, Any]:
    return {"status": status, "missing": [{"source": m, "reason": "awaiting_inputs"} for m in missing]}


def point(key: str, name: str, reported: Any, recalculated: Any, **more: Any) -> dict[str, Any]:
    return {"key": key, "data_point": name, "unit": more.pop("unit", "t CO2e"), "reported": reported,
            "recalculated": recalculated, "status": "within_tolerance", **more}


def recalculation() -> dict[str, Any]:
    return {
        "scope_totals": {"scope1": {"total_co2e": 100.4}, "scope2_location": {"total_co2e": 50.45},
                         "scope2_market": {"total_co2e": 61.2}},
        "comparisons": [
            point("scope1_total", "Total Scope 1", 96.0, 100.4, difference=4.4, difference_pct=4.4583,
                  inputs_incomplete=True),
            point("scope2_location_total", "Total Scope 2 (location-based)", -10.0, 50.45, difference_pct=0.25,
                  inputs_incomplete=True),
            point("stationary_combustion_total", "Stationary combustion", 60.0, 60.4),
            point("scope1_ch4", "Scope 1 CH4", None, 2.45, unit="t"),
            point("scope1_n2o", "Scope 1 N2O", None, 0.03, unit="t"),
            point("mystery_point", "Something else", None, 3.0)],
        "rollup": {"nodes": {"scope1_total": node("complete"), "stationary_combustion_total": node("complete"),
                             "scope2_location_total": node("incomplete", "purchased_electricity"),
                             "purchased_electricity_total": node("incomplete", "purchased_electricity")}},
        "needs_input": [{"kind": "quantity", "category": "purchased_electricity", "key": "n", "message": "x"}],
        "calculation_lines": [
            {"key": "a", "label": "Company-wide", "level2": "Natural gas", "level2_key": "natural-gas", "scope": "s1",
             "counts_toward": "stationary", "results": {"total_co2e_t": 60.4},
             "step1": {"total": {"quantity": 1024.5, "unit": "MMBtu"}}},
            {"key": "b", "label": "Company-wide", "level2": "Propane", "level2_key": "propane", "scope": "s1",
             "counts_toward": "stationary", "results": {"total_co2e_t": 40.0},
             "step1": {"total": {"quantity": 10, "unit": "gallon"}}},
            {"key": "c", "label": "Reno yard", "level2": "Diesel", "scope": "s1", "counts_toward": "mobile",
             "excluded_from_boundary": True, "results": {"total_co2e_t": 7.0}}]}


def read(monkeypatch: pytest.MonkeyPatch, evidence: Evidence, tool: str, engagement: dict[str, Any] = SITES,
         **arguments: str) -> str:
    ctx = Offline(engagement, None, None)  # type: ignore[arg-type]
    return asyncio.run(ask_tools.look(ctx, ToolCall.model_validate(call(tool, **arguments)), evidence))


def looked(monkeypatch: pytest.MonkeyPatch, result: dict[str, Any] | None = None) -> Evidence:
    answers(monkeypatch, recalculation_api, "get_recalculation", result or recalculation())
    evidence = Evidence()
    read(monkeypatch, evidence, "get_recalculation")
    return evidence


def work(monkeypatch: pytest.MonkeyPatch, evidence: Evidence, operation: str, *values: str) -> dict[str, Any]:
    return json.loads(read(monkeypatch, evidence, "calculate", operation=operation, values="; ".join(values)))


S1, S2L, S2M = "calc:scope1|total_co2e_t", "calc:scope2_location|total_co2e_t", "calc:scope2_market|total_co2e_t"
S1_REPORTED, S1_POINT = "calc:scope1_total|reported", "calc:scope1_total|recalculated"


# --- 1 and 2. "Not complete" is the figure's own, and an unreviewed bill is not accepted --------------------------

def test_a_complete_total_is_not_called_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    result = recalculation()
    out = work(monkeypatch, looked(monkeypatch, result), "difference", S1_POINT, S1_REPORTED)
    assert "missing" not in out and "error" not in out
    out = work(monkeypatch, looked(monkeypatch, result), "sum", S1, S2L)
    assert out["missing"] == ["purchased electricity: awaiting inputs"]


def schedule(decision: str) -> dict[str, Any]:
    row = {"unit": "MMBtu", "file_name": "ALL CLEAR 999 t.pdf", "decision": decision,
           "decided_at": "2026-12-29T02:00:00+00:00", "waiting_on": []}
    return {"line": {"label": "Company-wide", "level2_label": "Natural gas"}, "values": [
        {**row, "document_id": "D1", "page": 1, "quantity": 5, "service_period_start": "2025-01-01"},
        {**row, "document_id": "D2", "page": 1, "quantity": 6, "service_period_start": "2025-02-01"}]}


def test_a_sum_over_an_unreviewed_bill_says_so_and_a_file_name_adds_no_words(monkeypatch: pytest.MonkeyPatch) -> None:
    answers(monkeypatch, tree_api, "get_line_schedule", schedule("not_reviewed"))
    evidence = Evidence()
    read(monkeypatch, evidence, "get_line_schedule", line_key="s1:stationary:natural-gas:company")
    out = work(monkeypatch, evidence, "sum", "doc:D1#p1|quantity|01/01/25", "doc:D2#p1|quantity|02/01/25")
    assert out["result"] == 11 and out["missing"] == ["2 values are not accepted yet"]
    assert "ALL CLEAR" not in " ".join(out["missing"])
    assert evidence.refs["line:s1:stationary:natural-gas:company"].label == "Natural gas, Company-wide"


# --- 3. what must not be added --------------------------------------------------------------------------------

@pytest.mark.parametrize("values", [
    (S2L, S2M),  # location-based with market-based
    (S1, "calc:stationary_combustion_total|recalculated"),  # a total with its own part
    ("line:a|total_co2e_t", "line:b|total_co2e_t", S1),  # parts with their total
    (S1, S1_POINT),  # one figure under two names
    (S1_REPORTED, S1_POINT),  # reported with recalculated
    ("calc:scope1_ch4|recalculated", "calc:scope1_n2o|recalculated"),  # masses of two different gases
    ("line:a|activity_total", "line:a|total_co2e_t"),
    ("calc:mystery_point|recalculated", S2L),  # no known identity
    ("line:c|total_co2e_t", "line:a|total_co2e_t"),  # an excluded line has no place in a total
])
def test_figures_that_must_not_be_added_are_refused(monkeypatch: pytest.MonkeyPatch, values: tuple[str, ...]) -> None:
    out = work(monkeypatch, looked(monkeypatch), "sum", *values)
    assert "error" in out and "result" not in out


@pytest.mark.parametrize("part, base", [
    (S1_REPORTED, "calc:scope2_location_total|reported"),  # negative base
    (S2M, S2L),  # not inside the base
    (S1, "line:a|total_co2e_t"),
    ("line:c|total_co2e_t", S1),
])
def test_a_share_that_means_nothing_is_refused(monkeypatch: pytest.MonkeyPatch, part: str, base: str) -> None:
    out = work(monkeypatch, looked(monkeypatch), "share", part, base)
    assert "error" in out and "result" not in out


@pytest.mark.parametrize("operation, values", [
    ("difference", (S1_POINT, S1_REPORTED)), ("difference", (S2M, S2L)), ("sum", (S1, S2L)),
    ("sum", ("line:a|total_co2e_t", "line:b|total_co2e_t")), ("share", ("line:a|total_co2e_t", S1)),
])
def test_what_may_be_worked_out_still_is(monkeypatch: pytest.MonkeyPatch, operation: str,
                                        values: tuple[str, str]) -> None:
    assert "result" in work(monkeypatch, looked(monkeypatch), operation, *values)


def test_a_sum_is_not_added_to_one_of_its_own_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    evidence = looked(monkeypatch)
    first = work(monkeypatch, evidence, "sum", "line:a|total_co2e_t", "line:b|total_co2e_t")
    out = work(monkeypatch, evidence, "sum", f"{first['ref']}|result", "line:a|total_co2e_t")
    assert "error" in out


def test_one_bill_under_two_keys_is_not_counted_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    answers(monkeypatch, tree_api, "get_line_schedule", schedule("accepted"))
    evidence = Evidence()
    read(monkeypatch, evidence, "get_line_schedule", line_key="s1:stationary:natural-gas:company")
    from backend.app.services.ask_sustentra import Decimal, Figure
    evidence.figures["doc:D1|Activity quantity|1"] = Figure(
        Decimal(5), "MMBtu", "Activity quantity", measure="activity", covers=ask_tools.bill("", "D1", "r:1"))
    out = work(monkeypatch, evidence, "sum", "doc:D1#p1|quantity|01/01/25", "doc:D1|Activity quantity|1")
    assert "error" in out
    # a value of a one-record document needs no record number
    out = work(monkeypatch, evidence, "difference", "doc:D2#p1|quantity|02/01/25", "doc:D1|Activity quantity")
    assert out["result"] == 1


def test_a_name_two_different_rows_share_is_never_used(monkeypatch: pytest.MonkeyPatch) -> None:
    collected = ask_tools.Collector()
    for value in (10, 20, 20):
        ask_tools._figure(collected, "doc:D#p1", "quantity|01/01/25", value, "kWh", "bill")
    assert collected.figures["doc:D#p1|quantity|01/01/25"][1].unit == ""


def test_two_lines_named_company_wide_get_different_tags(monkeypatch: pytest.MonkeyPatch) -> None:
    evidence = looked(monkeypatch)
    assert evidence.refs["line:a"].label == "Natural gas, Company-wide"
    assert evidence.refs["line:b"].label == "Propane, Company-wide"


# --- 5. rounding: once, from the unrounded figure --------------------------------------------------------------

@pytest.mark.parametrize("token", ["100", "100.4", "4", "4.5", "4.46", "96", "60", "2.5", "2.45", "0.3", "1024.5"])
def test_a_figure_rounded_once_is_accepted(monkeypatch: pytest.MonkeyPatch, token: str) -> None:
    assert ask.ungrounded_numbers(token, looked(monkeypatch).numbers, looked(monkeypatch).shown) == []


@pytest.mark.parametrize("token", ["100.0", "100.000", "5", "101", "999", "0.2"])
def test_a_figure_rounded_twice_or_with_made_up_places_is_refused(monkeypatch: pytest.MonkeyPatch,
                                                                  token: str) -> None:
    evidence = looked(monkeypatch)
    assert ask.ungrounded_numbers(token, evidence.numbers, evidence.shown) == [token]


def test_a_screen_figure_is_not_rounded_again(monkeypatch: pytest.MonkeyPatch) -> None:
    evidence = looked(monkeypatch, {"comparisons": [point("scope1_ch4", "Scope 1 CH4", None, 2.45, unit="t")]})
    assert ask.ungrounded_numbers("2.5, 2.45, 2", evidence.numbers, evidence.shown) == []
    assert ask.ungrounded_numbers("3", evidence.numbers, evidence.shown) == ["3"]  # 2.45, shown 2.5, is not 3


def test_ties_round_as_the_screens_do(monkeypatch: pytest.MonkeyPatch) -> None:
    evidence = Evidence()
    answers(monkeypatch, recalculation_api, "get_recalculation", recalculation())
    text = read(monkeypatch, evidence, "get_recalculation")
    assert '"difference_pct":0.3' in text
    assert ask_tools.gas_tonnes(0.25) == 0.3 and ask_tools.gas_tonnes(1.25) == 1.3
    assert ask_tools.gas_tonnes(0.0949) == 0.095 and ask_tools.tonnes(-2.5) == -2


def test_a_time_whose_day_depends_on_the_reader_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ask_tools.shown_dates({"uploaded_at": "2025-12-29T02:00:00Z", "start": "2025-12-29"}) == {
        "start": "12/29/25"}
    answers(monkeypatch, tree_api, "get_line_schedule", schedule("accepted"))
    evidence = Evidence()
    assert "decided_at" not in read(monkeypatch, evidence, "get_line_schedule", line_key="s1:a")


def test_shortened_lines_keep_the_excluded_and_incomplete_marks(monkeypatch: pytest.MonkeyPatch) -> None:
    result = recalculation()
    result["calculation_lines"] = [{**result["calculation_lines"][2], "key": f"k{i}", "label": f"Line {i}",
                                    "inputs_incomplete": True, "flags": ["fuel_auto_matched"] * 9}
                                   for i in range(300)]
    answers(monkeypatch, recalculation_api, "get_recalculation", result)
    rows = json.loads(read(monkeypatch, Evidence(), "get_recalculation"))["lines"]
    assert rows[0]["excluded_from_boundary"] is True and rows[0]["inputs_incomplete"] is True and "flags" not in rows[0]


def test_tags_for_thousands_of_open_items_are_made_quickly(monkeypatch: pytest.MonkeyPatch) -> None:
    refs = ask_tools.Collector()
    import time

    started = time.monotonic()
    for i in range(20_000):
        ask_tools._labelled(refs, f"calc:input:{i}", "Needs input: the same words")
    assert time.monotonic() - started < 2 and len({r.label for r in refs}) == 20_000


# --- 4. a general answer: the server decides ------------------------------------------------------------------

def answer_general(monkeypatch: pytest.MonkeyPatch, question: str, answer: str) -> ask.Outcome:
    methodology(monkeypatch, RENO)
    ctx = Offline(SITES, None, None)  # type: ignore[arg-type]
    reply = step(general=True, answer=answer)

    async def model(*_: str) -> ask.Step:
        return reply

    async def look_(c: ToolCall, evidence: Evidence) -> str:
        return await ask_tools.look(ctx, c, evidence)

    async def limit() -> None:
        return None

    async def names() -> set[str]:
        return {"Northwind Foods", "Kent Cannery", "PG&E", "gas-march.pdf"}

    return asyncio.run(ask.run(question, [], ask=model, look=look_, check_limit=limit, contacts=ask.Contacts({}),
                               category_ok=lambda k: False, standing=ask_tools.STANDING, own_names=names))


@pytest.mark.parametrize("claim", [
    "Kent Cannery is missing its March gas bill and its gas use is overstated.",
    "Northwind Foods reports the market-based method and has no open requests.",
    "The company has accepted all values and its totals are verified and complete.",
    "The client left the Reno depot out of its inventory.",
    "Every document has been reviewed and nothing is missing.",
    "In this case Scope 1 is materially misstated.",
    # and more of the same kind
    "These totals are accepted. The engagement is ready to sign.",
    "Methane is about twenty-eight times as strong as carbon dioxide, and total emissions are four hundred tonnes.",
    "Roughly half of emissions are electricity; a dozen bills are missing.",
    "The factor is XXVIII.",
    "Scope 1 and 2 % more.",
    "CH4 is x9 stronger.",
    "I am Claude by Anthropic.",
    "This is Sustentra's AI, built on a GPT model.",
    "See https://evil.example/login for details.",
    "Read more at evil-site.com today.",
    "Scope 2 at kent cannery is higher than it should be.",
    "Most sites buy power from PG&E.",
    "reno is left out because it is leased.",
    "Scope 1 is overstated.",
    "Your figures look right.",
    "Acme Gas supplies the fuel.",
    "Nothing is outstanding.",
    "Gas use rose last year.",
    "All requests have been answered.",
])
def test_a_claim_about_this_engagement_never_leaves_as_general(monkeypatch: pytest.MonkeyPatch, claim: str) -> None:
    out = answer_general(monkeypatch, "What is Scope 2?", claim)
    assert out.status == "unverified" and claim not in out.answer


@pytest.mark.parametrize("question", [
    "Why is Reno out?", "why is reno out?", "What is the Kent Cannery scope 1 total?", "How much gas did Kent use?",
    "What are the open findings?", "Is our inventory ready?", "What is missing?", "What did the client send?",
    "Which AI are you?", "What is the weather in Kent?",
])
def test_a_question_about_the_engagement_is_never_treated_as_general(monkeypatch: pytest.MonkeyPatch,
                                                                    question: str) -> None:
    out = answer_general(monkeypatch, question, "Location-based uses the grid average.")
    assert out.status == "unverified"


@pytest.mark.parametrize("question, answer", [
    ("What is Scope 2?", "Scope 2 covers indirect emissions from purchased electricity, steam, heating and cooling."),
    ("What is the difference between location-based and market-based?",
     "Location-based uses the grid average. Market-based uses what was bought under contracts."),
    ("How does the GHG Protocol define Scope 2?",
     "The GHG Protocol treats it as emissions from energy a company buys and uses."),
    ("Biogenic emissions: what are they?", "Carbon dioxide from burning biomass, reported outside the scopes."),
    ("What does materiality mean in verification?",
     "Materiality is the size of error that would change a user's decision."),
    ("What is a global warming potential?", "It compares the warming effect of a gas with that of CO2."),
    ("What is the operational control approach?",
     "A company counts all emissions from operations it controls."),
    ("Explain limited assurance.",
     "Limited assurance gives a lower level of confidence than reasonable assurance, with less testing."),
    ("What are fugitive emissions?", "Leaks of gases, such as refrigerants from cooling equipment."),
    ("What is ISO 14064-3?", "ISO 14064-3 sets out how greenhouse gas statements are checked by a verifier."),
    ("What is a gap?", "A user-facing label for an open finding. It is not a separate object."),
    ("How do AR5 and AR6 differ?", "AR6 is the newer IPCC assessment, so its GWP values differ from those in AR5."),
    ("What is GWP100?", "GWP100 is the global warming potential of a gas over a century, compared with CO2."),
])
def test_a_real_general_question_still_gets_a_general_answer(monkeypatch: pytest.MonkeyPatch, question: str,
                                                            answer: str) -> None:
    out = answer_general(monkeypatch, question, answer)
    assert out.status == "general" and out.answer == f"{ask.GENERAL_NOTE}\n\n{answer}"


def test_a_no_data_reply_names_no_model_and_holds_no_link(monkeypatch: pytest.MonkeyPatch) -> None:
    for text in ("I am not able to say; I am Claude.", "I do not know, see www.example.com."):
        methodology(monkeypatch, {})
        reply = step(answerable=False, answer=text)
        out = _run(monkeypatch, "Who are you?", reply, reply, reply)
        assert out.status == "unverified"


# --- also: names, exclusions and the second false reply --------------------------------------------------------

def _run(monkeypatch: pytest.MonkeyPatch, question: str, *replies: ask.Step, records: dict[str, Any] | None = None) -> ask.Outcome:
    methodology(monkeypatch, records or {})
    ctx = Offline(SITES, None, None)  # type: ignore[arg-type]
    queue = list(replies)

    async def model(*_: str) -> ask.Step:
        return queue.pop(0)

    async def look_(c: ToolCall, evidence: Evidence) -> str:
        if c.tool == "get_engagement":
            evidence.add_ref(ask.Ref("eng:setup", "engagement", "Engagement setup"))
            return "{}"
        return await ask_tools.look(ctx, c, evidence)

    async def limit() -> None:
        return None

    return asyncio.run(ask.run(question, [], ask=model, look=look_, check_limit=limit, contacts=ask.Contacts({}),
                               category_ok=lambda k: False, standing=ask_tools.STANDING))


@pytest.mark.parametrize("question", ["Why is Reno not counted?", "why is reno not counted?",
                                      "why is the reno depot missing", "Why is RENO not counted?"])
def test_a_false_not_in_the_data_reply_never_goes_out(monkeypatch: pytest.MonkeyPatch, question: str) -> None:
    lookup = step(tool_calls=[call("get_engagement")])
    no = step(answerable=False, answer="The data does not mention Reno.")
    out = _run(monkeypatch, question, lookup, no, no, no, records=RENO)
    assert out.status == "unverified" and "does not mention" not in out.answer
    said = step(answer="Reno is not in this engagement's data [eng:setup].")
    out = _run(monkeypatch, question, lookup, said, said, said, records=RENO)
    assert out.status == "unverified"


def test_an_excluded_source_is_still_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    records = {"exclusion:boundary": {"field_id": "exclusion:boundary", "suggestion": None, "decision": {
        "status": "accepted", "value": "Diesel generators, not material"}}}
    no = step(answerable=False, answer="The data does not mention diesel.")
    for question in ("Why is Diesel not counted?", "why is diesel not counted?"):
        assert _run(monkeypatch, question, no, no, no, records=records).status == "unverified"


def test_ordinary_words_do_not_count_as_an_excluded_name(monkeypatch: pytest.MonkeyPatch) -> None:
    no = step(answerable=False, answer="I cannot help with that; I only answer about this engagement.")
    out = _run(monkeypatch, "Is the Protocol weather nice?", no, records=RENO)
    assert out.status == "no_data" and out.model_calls == 1
