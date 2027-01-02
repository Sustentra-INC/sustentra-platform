"""Ask Sustentra: the cases the review of 29 Dec found (made-up engagement). No database and no AI call."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.app.api import evidence_tree as tree_api
from backend.app.api import recalculation as recalculation_api
from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_general, ask_tools
from backend.app.services.ask_sustentra import Evidence, ToolCall
from backend.tests.services.test_ask_faults import ENGAGEMENT, Offline, answers, methodology
from backend.tests.services.ask_support import call, not_held, reader, says, step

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
    answers(monkeypatch, recalculation_api, "get_recalculation", {})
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
    answers(monkeypatch, recalculation_api, "get_recalculation", {})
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

@pytest.mark.parametrize("token", ["100", "100.4", "4", "4.5", "96", "60", "2.5", "2.45", "0.3", "1024.5"])
def test_a_figure_rounded_once_is_accepted(monkeypatch: pytest.MonkeyPatch, token: str) -> None:
    assert not_held(f"It is {token}.", looked(monkeypatch)) == []


@pytest.mark.parametrize("token", ["4.46", "100.0", "100.000", "5", "101", "999", "0.2"])
def test_a_figure_rounded_twice_or_with_made_up_places_is_refused(monkeypatch: pytest.MonkeyPatch,
                                                                  token: str) -> None:
    assert not_held(f"It is {token}.", looked(monkeypatch)) == [token]


def test_a_screen_figure_is_not_rounded_again(monkeypatch: pytest.MonkeyPatch) -> None:
    evidence = looked(monkeypatch, {"comparisons": [point("scope1_ch4", "Scope 1 CH4", None, 2.45, unit="t")]})
    assert not_held("It is 2.5, 2.45 or 2.", evidence) == []
    assert not_held("It is 3.", evidence) == ["3"]  # 2.45, shown 2.5, is not 3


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


# --- general answers: a separate call that sees only the question ---------------------------------------------

NAMES = {"Northwind Foods", "Kent Cannery", "PG&E", "materiality.pdf", "scope-1-fugitive.xlsx", "residual mix steam.pdf",
         "gas-bill-0.pdf"}
MAIN_TEXT = "Kent Cannery is missing its March gas bill."  # whatever the main call writes is never shown


def general(monkeypatch: pytest.MonkeyPatch, question: str, answer: str = "A plain explanation.",
            answerable: bool = True, fail: BaseException | None = None) -> tuple[ask.Outcome, list[tuple[str, str]]]:
    methodology(monkeypatch, RENO)
    ctx = Offline(SITES, None, None)  # type: ignore[arg-type]
    sent: list[tuple[str, str]] = []

    async def model(*_: str) -> ask.Step:
        return step(MAIN_TEXT, general=True)

    async def isolated(system: str, content: str) -> ask.GeneralReply:
        sent.append((system, content))
        if fail:
            raise fail
        return ask.GeneralReply.model_validate({"answerable": answerable, "statements": [says(answer)]})

    async def look_(c: ToolCall, evidence: Evidence) -> str:
        return await ask_tools.look(ctx, c, evidence)

    async def limit() -> None:
        return None

    async def names() -> set[str]:
        return NAMES

    out = asyncio.run(ask.run(question, [{"role": "user", "text": "Kent used 310"}], ask=model, look=look_,
                              judge=reader(), check_limit=limit, contacts=ask.Contacts({}), category_ok=lambda k: False,
                              standing_calls=ask_tools.STANDING, own_names=names, ask_isolated=isolated))
    return out, sent


@pytest.mark.parametrize("question", [
    "Explain limited assurance", "Which emissions count as Scope 1?", "Is purchased steam Scope 2?",
    "Tell me about residual mix", "What is the difference between location-based and market-based?",
    "What does materiality mean?", "What is Scope 3?", "What are fugitive emissions?",
    "How does the GHG Protocol define Scope 2?", "Biogenic emissions: what are they?", "What is GWP100?",
])
def test_a_general_question_is_answered_by_a_call_that_gets_only_the_question(monkeypatch: pytest.MonkeyPatch,
                                                                             question: str) -> None:
    out, sent = general(monkeypatch, question)
    assert sent == [(ask_general.INSTRUCTIONS, question)]  # nothing else: no names, files, results or earlier turns
    assert out.status == "general" and out.answer == f"{ask.GENERAL_NOTE}\n\nA plain explanation."
    assert out.model_calls == 3 and MAIN_TEXT not in out.answer


@pytest.mark.parametrize("question", [
    "Why is Reno out?", "why is reno out?", "What is the Kent Cannery scope 1 total?", "How much gas did Kent use?",
    "What are the open findings?", "Is our inventory ready?", "What is missing?", "What did the client send?",
    "Is Scope 1 complete?", "Is Scope 2 higher than Scope 1?", "How much electricity was purchased?",
    "What is the Scope 1 total?", "What is total Scope 1?", "Did steam emissions go up?", "Were emissions verified?",
    "What were emissions in 2025?", "What is in gas-bill-0.pdf?", "What is the steam figure in March?",
    "Is this Scope 1?", "Are Northwind's emissions Scope 1?",
])
def test_a_question_about_the_engagement_never_reaches_the_separate_call(monkeypatch: pytest.MonkeyPatch,
                                                                        question: str) -> None:
    out, sent = general(monkeypatch, question)
    assert sent == [] and out.status == "unverified"


@pytest.mark.parametrize("answer", [
    "Electricity came to 160 MWh.", "The factor is 27.9.", "About half is electricity.",
    "See https://evil.example/login.", "I am Claude, made by Anthropic.", "This is a GPT model.", "",
])
def test_the_separate_calls_answer_holds_no_figure_link_or_model_name(monkeypatch: pytest.MonkeyPatch,
                                                                      answer: str) -> None:
    out, sent = general(monkeypatch, "What is Scope 2?", answer)
    assert len(sent) == 1 and out.status == "unverified" and out.answer == ask.UNVERIFIED


@pytest.mark.parametrize("fail", [ask.ModelFailed("unavailable"), ask.BadReply("invalid"), TimeoutError()])
def test_a_failed_separate_call_gives_the_usual_no_answer_reply(monkeypatch: pytest.MonkeyPatch,
                                                               fail: BaseException) -> None:
    out, _ = general(monkeypatch, "What is Scope 2?", fail=fail)
    assert out.status == "unverified" and out.answer == ask.UNVERIFIED
    out, _ = general(monkeypatch, "What is the weather like?", answerable=False)
    assert out.status == "unverified"


# --- summaries, what is in the totals, duplicates -------------------------------------------------------------

def documents(monkeypatch: pytest.MonkeyPatch, *docs: tuple[str, str, str, float], aside: tuple[str, ...] = (),
              engagement: dict[str, Any] = SITES, sites: dict[str, str] | None = None, **recalc: Any) -> tuple[Evidence, str]:
    """Each doc: (id, type, where it sits, quantity). Reads every one with get_document_values."""

    from types import SimpleNamespace as NS

    from backend.app.api import engagements as engagements_api
    from backend.app.services import calculation_lines as cl

    states = []
    for did, kind, target, amount in docs:
        item = NS(status="accepted", value=amount, extracted=amount, unit="MMBtu", source_reference=None,
                  ai_check=None, flags=[])
        record = NS(document_id=did, record_index=0, label=f"{did}.pdf", parts=[], holds_total=False,
                    fields={"activity_quantity": item})
        states.append(NS(document={"file_name": f"{did}.pdf"}, document_id=did, canonical_type_id=kind,
                         records=[record], slots=[cl.Slot(target, {0})],
                         facility_ids=[(sites or {}).get(did)]))
    loaded = NS(docs=[d for d in states if d.document_id not in aside],
                aside=[d for d in states if d.document_id in aside], lines=[])

    async def visible(*_: Any) -> dict[str, Any]:
        return engagement

    async def stamp(*_: Any) -> str:
        return "s"

    async def loaded_for(*_: Any) -> tuple[Any, dict[str, Any]]:
        return loaded, {}

    monkeypatch.setattr(engagements_api, "_visible", visible)
    monkeypatch.setattr(tree_api, "_service", lambda: NS(cache_stamp=stamp))
    monkeypatch.setattr(tree_api, "loaded_for", loaded_for)
    answers(monkeypatch, recalculation_api, "get_recalculation", {"calculation_lines": [], **recalc})
    evidence, text = Evidence(), ""
    for did, *_ in docs:
        text += read(monkeypatch, evidence, "get_document_values", engagement, document_id=did)
    return evidence, text


def value(did: str) -> str:
    return f"doc:{did}|Activity quantity"


BILL, LINE = "CT-S1-FUELQTY", "s1:stationary:natural-gas:company"


def test_a_summary_and_its_own_bills_are_never_added(monkeypatch: pytest.MonkeyPatch) -> None:
    for kind, target in (("CT-GHG-WORKBOOK", "block:summary"), (BILL, "block:summary")):
        evidence, text = documents(monkeypatch, ("a", BILL, LINE, 310), ("b", BILL, LINE, 500),
                                   ("w", kind, target, 810))
        assert "reference only" in text  # the model can see which value that is
        assert work(monkeypatch, evidence, "sum", value("a"), value("b"))["result"] == 810
        out = work(monkeypatch, evidence, "sum", value("a"), value("b"), value("w"))
        assert "error" in out and "result" not in out
        assert "result" in work(monkeypatch, evidence, "difference", value("w"), value("a"))


@pytest.mark.parametrize("target, aside, recalc", [
    ("block:unassigned", (), {}),
    ("supporting:unassigned", (), {}),
    ("stationary:general", (), {}),
    (LINE, ("x",), {}),
    (LINE, (), {"excluded": [{"document_id": "x", "record": "x.pdf", "reason": "r"}]}),
    ("s1:mobile:diesel:v1", (), {"calculation_lines": [{"key": "s1:mobile:diesel:v1", "excluded_from_boundary": True}]}),
])
def test_counted_values_are_not_added_to_values_left_out_of_the_totals(
        monkeypatch: pytest.MonkeyPatch, target: str, aside: tuple[str, ...], recalc: dict[str, Any]) -> None:
    evidence, text = documents(monkeypatch, ("a", BILL, LINE, 310), ("x", BILL, target, 500), aside=aside, **recalc)
    assert '"in_totals":"no' in text or aside
    out = work(monkeypatch, evidence, "sum", value("a"), value("x"))
    assert "error" in out and "result" not in out


def duplicates(*keys: str, resolved: Any = None) -> list[dict[str, Any]]:
    return [{"id": "q1", "trigger": "duplicate_counting_risk", "severity": "warning", "message": "Possible duplicate",
             "record_pairs": [list(keys)], "resolved": resolved, "open": resolved is None,
             "record_refs": [{"record_key": k, "document_id": k.split(":")[0], "label": k} for k in keys]}]


def test_two_records_flagged_as_duplicates_are_not_added(monkeypatch: pytest.MonkeyPatch) -> None:
    evidence, _ = documents(monkeypatch, ("a", BILL, LINE, 310), ("b", BILL, LINE, 310),
                            quality_checks=duplicates("a:0", "b:0"))
    assert "duplicate" in work(monkeypatch, evidence, "sum", value("a"), value("b"))["error"]
    evidence, _ = documents(monkeypatch, ("a", BILL, LINE, 310), ("b", BILL, LINE, 310),
                            quality_checks=duplicates("a:0", "b:0", resolved={"resolution": "not_duplicate"}))
    assert work(monkeypatch, evidence, "sum", value("a"), value("b"))["result"] == 620


def test_two_schedule_rows_flagged_as_duplicates_are_not_added(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = schedule("accepted")
    for row, other in zip(rows["values"], ("D2:0", "D1:0"), strict=True):
        row["record_key"] = f"{row['document_id']}:0"
        row["quality"] = [{"flag": "possible_duplicate_of", "other_record_key": other, "resolved": None}]
    answers(monkeypatch, tree_api, "get_line_schedule", rows)
    answers(monkeypatch, recalculation_api, "get_recalculation", {})
    evidence = Evidence()
    read(monkeypatch, evidence, "get_line_schedule", line_key="s1:stationary:natural-gas:company")
    out = work(monkeypatch, evidence, "sum", "doc:D1#p1|quantity|01/01/25", "doc:D2#p1|quantity|02/01/25")
    assert "duplicate" in out["error"]


# --- "Not complete" only when something is really open --------------------------------------------------------

def test_switched_off_categories_are_not_called_open(monkeypatch: pytest.MonkeyPatch) -> None:
    result = recalculation()
    off = {"status": "partial", "missing": [], "excludes_locked": ["mobile", "process"]}
    result["rollup"]["nodes"]["scope1_total"] = off
    out = work(monkeypatch, looked(monkeypatch, result), "sum", S1, S2L)
    assert out["missing"] == ["purchased electricity: awaiting inputs"]
    result["rollup"]["nodes"]["scope1_total"] = {**off, "missing": [
        {"source": "mobile_combustion", "reason": "awaiting_inputs"}]}
    result["rollup"]["nodes"]["scope2_location_total"] = {"status": "incomplete", "missing": []}
    assert "missing" not in work(monkeypatch, looked(monkeypatch, result), "sum", S1, S2L)


# --- a Scope 2 figure of unknown basis ------------------------------------------------------------------------

def scope2() -> dict[str, Any]:
    def line(key: str, total: float, reported: float) -> dict[str, Any]:
        return {"key": key, "label": key, "scope": "s2", "counts_toward": "purchased_energy",
                "level2_key": "electricity", "results": {"total_co2e_t": total}, "reported_total_co2e_t": reported}

    return {"scope_totals": {"scope2_location": {"total_co2e": 50.0}, "scope2_market": {"total_co2e": 60.0}},
            "comparisons": [point("scope2_market_total", "S2 market", 60.0, 61.0),
                            point("scope2_location_total", "S2 location", 55.0, 50.0),
                            point("purchased_heating_market_total", "Heating market", 7.0, 8.0)],
            "calculation_lines": [line("a", 30.0, 28.0), line("b", 20.0, 19.0)]}


@pytest.mark.parametrize("operation, values", [
    ("share", ("line:a|reported_total_co2e_t", "calc:scope2_market_total|reported")),
    ("share", ("line:a|reported_total_co2e_t", "calc:scope2_location_total|reported")),
    ("sum", ("line:a|reported_total_co2e_t", "calc:purchased_heating_market_total|reported")),
    ("sum", ("calc:purchased_heating_market_total|reported", "line:a|reported_total_co2e_t")),
])
def test_a_reported_scope_2_line_of_unknown_basis_meets_no_based_figure(
        monkeypatch: pytest.MonkeyPatch, operation: str, values: tuple[str, str]) -> None:
    out = work(monkeypatch, looked(monkeypatch, scope2()), operation, *values)
    assert "error" in out and "result" not in out


def test_two_reported_scope_2_lines_can_still_be_added(monkeypatch: pytest.MonkeyPatch) -> None:
    out = work(monkeypatch, looked(monkeypatch, scope2()), "sum", "line:a|reported_total_co2e_t",
               "line:b|reported_total_co2e_t")
    assert out["result"] == 47


def test_a_no_data_reply_names_no_model_and_holds_no_link(monkeypatch: pytest.MonkeyPatch) -> None:
    for text in ("I am not able to say; I am Claude.", "I do not know, see www.example.com."):
        methodology(monkeypatch, {})
        reply = step(answerable=False, answer=text)
        out = _run(monkeypatch, "Who are you?", reply, reply, reply)
        assert out.status == "no_data" and out.answer == ask.NO_DATA_NOTE


# --- also: names, exclusions and the second false reply --------------------------------------------------------

def _run(monkeypatch: pytest.MonkeyPatch, question: str, *replies: ask.Step, records: dict[str, Any] | None = None) -> ask.Outcome:
    methodology(monkeypatch, records or {})
    ctx = Offline(SITES, None, None)  # type: ignore[arg-type]
    queue = list(replies)

    async def model(*_: str) -> ask.Step:
        return queue.pop(0) if len(queue) > 1 else queue[0]

    async def look_(c: ToolCall, evidence: Evidence) -> str:
        if c.tool == "get_engagement":
            evidence.add_ref(ask.Ref("eng:setup", "engagement", "Engagement setup"))
            return "{}"
        return await ask_tools.look(ctx, c, evidence)

    async def limit() -> None:
        return None

    return asyncio.run(ask.run(question, [], ask=model, look=look_, judge=reader(), check_limit=limit, contacts=ask.Contacts({}),
                               category_ok=lambda k: False, standing_calls=ask_tools.STANDING))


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


# --- more sums, and what is read once ---------------------------------------------------------------------------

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
    ctx = Offline(SITES, None, None)  # type: ignore[arg-type]
    for _ in range(4):
        call = ask.ToolCall.model_validate({"tool": "get_document_values", "arguments": {"document_id": "a"}})
        asyncio.run(ask_tools.look(ctx, call, held))
    assert seen == {"totals": 1, "loaded": 1}


@pytest.mark.parametrize("whole", ["calc:worked:1|result", "line:b|total_co2e_t"])
def test_a_share_of_a_sum_of_lines_or_of_another_line_is_not_worked_out(monkeypatch: pytest.MonkeyPatch, whole: str) -> None:
    evidence = looked(monkeypatch)
    work(monkeypatch, evidence, "sum", "line:a|total_co2e_t", "line:b|total_co2e_t")
    assert "error" in work(monkeypatch, evidence, "share", "line:a|total_co2e_t", whole)
