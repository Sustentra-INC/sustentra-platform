"""Ask Sustentra: the faults found on staging on 29 Dec (made-up engagement). No database and no AI call: the screens'
routes are replaced by fixed answers, and the model is a script."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import processing_runs as runs_api
from backend.app.api import recalculation as recalculation_api
from backend.app.api import request_categories as categories_api
from backend.app.services import ask_facts
from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools, workpaper_item_service
from backend.app.services.ask_sustentra import Evidence, ToolCall
from backend.tests.services.test_ask_sustentra import Script, call, go, step
from backend.tests.services.ask_stated import stated

ENGAGEMENT = {"id": "b339bc32-b18d-4c98-90c4-8aa645f80358", "org_id": "o1", "client_name": "Northwind Foods",
              "settings": {}, "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31"}


class Offline(ask_tools.Context):
    @asynccontextmanager
    async def db(self) -> AsyncIterator[Any]:
        yield None


def look(tool: str, **arguments: str) -> tuple[str, Evidence]:
    evidence = Evidence()
    ctx = Offline(ENGAGEMENT, None, None)  # type: ignore[arg-type]
    text = asyncio.run(ask_tools.look(ctx, ToolCall.model_validate(call(tool, **arguments)), evidence))
    return text, evidence


def answers(monkeypatch: pytest.MonkeyPatch, module: Any, name: str, value: Any) -> None:
    async def route(*_: Any, **__: Any) -> Any:
        return value

    monkeypatch.setattr(module, name, route)


def methodology(monkeypatch: pytest.MonkeyPatch, records: dict[str, Any]) -> None:
    async def items(*_: Any, **__: Any) -> list[dict[str, Any]]:
        return [{"item_key": k, "payload": v} for k, v in records.items()]

    monkeypatch.setattr(workpaper_item_service, "list_items", items)


EXCLUDED = {"exclusion:boundary": {"field_id": "exclusion:boundary", "suggestion": None, "decision": {
    "status": "accepted", "value": "Reno Depot (leased, outside operational control)"}}}


# --- 1. a site the Methodology leaves out is never "not in the data" ------------------------------------------

def test_the_exclusions_lookup_gives_what_the_reviewer_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    methodology(monkeypatch, EXCLUDED)
    text, evidence = look("get_methodology", field="exclusions")
    assert "Reno Depot (leased, outside operational control)" in text and '"review_status":"accepted"' in text
    assert "meth:exclusion:boundary" in evidence.refs and evidence.excluded


def _with_exclusions(script: Script, question: str) -> ask.Outcome:
    async def fake(c: ToolCall, evidence: Evidence) -> str:
        if c.arguments.field != "exclusions":
            return '{"documents":[],"count":0}'
        evidence.add_ref(ask.Ref("meth:exclusion:boundary", "methodology", "Exclusions"))
        evidence.excluded["meth:exclusion:boundary"] = "Reno Depot (leased)"
        return '{"exclusions":[{"ref":"meth:exclusion:boundary","excluded":"Reno Depot (leased)"}]}'

    async def limit() -> None:
        return None

    async def records() -> ask_facts.Records:
        return ask_facts.Records(exclusions={"meth:exclusion:boundary": "accepted"})

    return asyncio.run(ask.run(question, [], ask=script, look=fake, check_limit=limit, contacts=ask.Contacts({}),
                               category_ok=lambda k: False, standing=ask_tools.STANDING, records=records))


def test_the_exclusions_are_read_before_the_model_is_asked_and_not_data_about_an_excluded_site_is_sent_back() -> None:
    script = Script(step(tool_calls=[call("list_documents")]),
                    step(answerable=False, answer="The data does not list Reno."),
                    step(answer="Reno Depot is excluded as leased [meth:exclusion:boundary].", facts=[stated(
                        "Reno Depot is excluded as leased", ("meth:exclusion:boundary",), kind="state",
                        state="not_counted")]))
    out = _with_exclusions(script, "Why is the Reno site not counted?")
    assert "Reno Depot (leased)" in script.contents[0]  # read first, before any model call
    assert "exclusions name Reno" in script.contents[2]
    assert out.status == "answered" and out.citations[0]["ref"] == "meth:exclusion:boundary"
    assert out.tool_calls == 1 and out.tools_used == ["list_documents"]


def test_a_decline_about_something_else_still_goes_out() -> None:
    out = _with_exclusions(Script(step(answerable=False, answer="I only answer about this engagement.")), "Weather?")
    assert out.status == "no_data" and out.model_calls == 1


# --- 2. what needs attention: the Dashboard's facts, in its order ---------------------------------------------

def test_attention_lists_unreadable_and_untyped_documents_first_as_the_dashboard_does(
        monkeypatch: pytest.MonkeyPatch) -> None:
    answers(monkeypatch, documents_api, "list_documents", {"items": [
        {"document_id": "D1", "file_name": "scan.pdf", "processing_status": "failed"},
        {"document_id": "D2", "file_name": "mystery.pdf", "processing_status": "completed"},
        {"document_id": "D3", "file_name": "parts.pdf", "processing_status": "completed", "halted": True,
         "halt_code": "split_into_documents"}]})
    monkeypatch.setattr(runs_api, "list_processing_runs", lambda *a: {"items": []})
    answers(monkeypatch, tree_api, "get_evidence_tree", {"value_totals": {"to_review": 4, "accepted": 0}, "blocks": {
        "unassigned": [{"document_id": "D2", "file_name": "mystery.pdf"}], "supporting": {"scopes": []}}})
    answers(monkeypatch, recalculation_api, "get_recalculation", {"comparisons": [
        {"key": "scope1_total", "recalculated": 12.0, "reported": None, "status": "no_reported_value"}]})
    answers(monkeypatch, categories_api, "get_request_tree", {"tabCounts": {
        "documents": {"statusCounts": {"draft": 1, "awaiting_client": 2}}}})
    methodology(monkeypatch, {})
    text, evidence = look("get_attention")
    items = json.loads(text)["needs_attention"]
    assert [(i["what"], i.get("count")) for i in items] == [
        ("document can't be read", 1), ("document needs a type or facility", 1), ("values waiting for review", 4),
        ("request not sent yet", 1), ("Reported total not entered", 1), ("requests waiting on the client", 2)]
    assert items[0]["blocking"] is True and items[0]["documents"][0]["file_name"] == "scan.pdf"
    assert {"doc:D1", "doc:D2"} <= set(evidence.refs) and "could_not_read" not in json.loads(text)


# --- 3. the whole recalculation -------------------------------------------------------------------------------

def recalculation(lines: int = 8, inputs: int = 60, comparisons: int = 19) -> dict[str, Any]:
    return {
        "scope_totals": {"scope1": {"total_co2e": 435.523087183795, "categories": ["stationary_combustion"]}},
        "comparisons": [{"key": f"point_{i}", "data_point": f"Data point number {i}", "unit": "t CO2e",
                         "reported": 100.4, "recalculated": 435.523087183795, "difference": 335.123087183795,
                         "difference_pct": 333.78793, "status": "exceeds_tolerance"} for i in range(comparisons)],
        "calculation_lines": [{"key": f"s1:stationary:fuel{i}:f1", "label": f"Natural gas, site {i}", "scope": "scope1",
                               "status": "calculated", "results": {"total_co2e_t": 54.4403858979,
                                                                   "gas_co2e_t": {"CO2": 54.3861}},
                               "step1": {"total": {"quantity": 1024.5000000001, "unit": "MMBtu"}}}
                              for i in range(lines)],
        "needs_input": [{"kind": ("quantity", "mobile")[i % 2], "key": f"k{i}",
                         "message": f"Enter the value for bill {i}."} for i in range(inputs)],
        "quality_checks": [{"id": "a", "message": "No bill covers Mar 2025 for Kent."},
                           {"id": "b", "message": "No bill covers Apr 2025 for Kent."}],
    }


def test_every_line_and_comparison_is_returned_and_open_items_are_counted_by_kind(
        monkeypatch: pytest.MonkeyPatch) -> None:
    answers(monkeypatch, recalculation_api, "get_recalculation", recalculation())
    text, _ = look("get_recalculation")
    out = json.loads(text)
    assert len(out["lines"]) == 8 and len(out["comparisons"]) == 19 and "not_all_shown" not in out
    assert out["needs_input_total"] == 60 and [g["count"] for g in out["needs_input"]] == [30, 30]
    assert out["needs_input"][0]["rest"] == 'get_recalculation query="quantity"'
    rest = json.loads(look("get_recalculation", query="quantity")[0])
    assert rest["total"] == 30 and len(rest["rows"]) == 30 and "next_start" not in rest


def test_a_very_large_engagement_says_how_much_is_left_and_how_to_read_it(monkeypatch: pytest.MonkeyPatch) -> None:
    answers(monkeypatch, recalculation_api, "get_recalculation", recalculation(lines=900))
    text, _ = look("get_recalculation")
    out = json.loads(text)
    assert len(text) <= ask.MAX_RECALCULATION_CHARS and len(out["comparisons"]) == 19 and out["lines_total"] == 900
    shown = len(out["lines"])
    assert out["rest_of_lines"] == f'get_recalculation query="lines" start="{shown}"'
    page = json.loads(look("get_recalculation", query="lines", start=str(shown))[0])
    assert page["total"] == 900 and page["start"] == shown and page["rows"][0]["ref"].endswith(f"fuel{shown}:f1")


# --- 4. figures and dates as the screens show them ------------------------------------------------------------

def test_figures_are_rounded_as_on_screen_and_an_invented_one_is_still_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    answers(monkeypatch, recalculation_api, "get_recalculation", recalculation())
    text, evidence = look("get_recalculation")
    assert '"total_co2e_t":436' in text and "435.52" not in text and '"difference_pct":333.8' in text
    assert '"quantity":1024.5,' in text
    assert ask.ungrounded_numbers("Scope 1 is 436 t CO2e", evidence.numbers) == []
    assert ask.ungrounded_numbers("Scope 1 is 437 t CO2e", evidence.numbers) == ["437"]


def test_dates_are_shown_as_month_day_year(monkeypatch: pytest.MonkeyPatch) -> None:
    answers(monkeypatch, documents_api, "list_documents", {"items": [
        {"document_id": "D1", "file_name": "bill 2025-01-16.pdf", "uploaded_at": "2026-12-29T16:31:58.942478+00:00"}]})
    methodology(monkeypatch, {})
    text, _ = look("list_documents")
    # a time is left out (its day is the reader's, not the server's); a file name is left as written
    assert "uploaded_at" not in text and "bill 2025-01-16.pdf" in text


# --- 5 and 6. plain words, plain text -------------------------------------------------------------------------

def test_words_a_reviewer_cannot_use_are_sent_back_once() -> None:
    bad = step(answer="The lookup is truncated, see the evidence tree [doc:D1#p1].")
    script = Script(step(tool_calls=[call("list_documents")]), bad,
                    step(answer="Only part of the list was read [doc:D1#p1].", facts=[]))
    out = go(script)
    assert out.status == "answered" and "plain words" in script.contents[2] and "truncated" not in out.answer


def test_bold_and_heading_marks_are_removed_and_refs_are_left_alone() -> None:
    text = "## Résumé\n**Kent** a __manqué__ 310 [doc:D1#My__Sheet!B2]."
    assert ask.clean_answer(text) == "Résumé\nKent a manqué 310 [doc:D1#My__Sheet!B2]."


# --- 7. tags that say which item they open --------------------------------------------------------------------

def test_two_open_items_or_checks_never_share_a_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    answers(monkeypatch, recalculation_api, "get_recalculation", recalculation(inputs=2))
    _, evidence = look("get_recalculation")
    labels = [r.label for k, r in evidence.refs.items() if k.startswith(("calc:input", "calc:check"))]
    assert len(labels) == len(set(labels)) == 4
    assert "Needs input: Enter the value for bill 0." in labels
    assert "Quality check: No bill covers Mar 2025 for Kent." in labels
