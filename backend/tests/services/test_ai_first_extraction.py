"""AI-first extraction (natural gas and electricity bills): Sustentra's AI reads the values, the rule reader checks them.

Recorded-style fake replies only: no network, no paid call, no database. Every document here is fictional."""

from __future__ import annotations

import copy
import json
import uuid
from typing import Any

import pytest

from backend.app.adapters.llm.base import StructuredReply, TokenUsage
from backend.app.adapters.parsers.base import build_source_reference, build_text_block, to_reference_box
from backend.app.core.config import Settings
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.services import ai_first_extraction as af
from backend.app.services import review_bulk_service as bulk
from backend.app.services.ai_extraction import AI_DISAGREES, AI_SUGGESTED, AiExtraction, AssistOutcome
from backend.app.services.extraction_service import ExtractionService
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.services.test_ai_routing import FakeLedger

ORG = str(uuid.UUID("aaaaaaaa-0000-0000-0000-0000000000f1"))
GAS, ELEC = af.GAS_TYPE, af.ELECTRICITY_TYPE


# --- fictional documents -------------------------------------------------------------------------------------------

def pdf(rows: list[tuple[int, str]], document_id: str = "DOC-1") -> dict[str, Any]:
    """A PDF-like parser output: each " | "-separated cell is its own block on the row, with a box."""

    blocks, refs, n = [], [], 0
    for r, (page, text) in enumerate(rows, start=1):
        for c, cell in enumerate(text.split(" | ")):
            n += 1
            box = {"left": round(0.05 + 0.3 * c, 4), "top": round(0.03 * (r % 30 + 1), 4), "width": 0.25,
                   "height": 0.015}
            rid = f"SRC-p{page}-{n}"
            refs.append(build_source_reference(rid, document_id, page_number=page, text_snippet=cell,
                                               bounding_box=to_reference_box(box), parser_block_ids=[f"b{n}"],
                                               source_kind="line_text"))
            blocks.append(build_text_block(f"b{n}", cell, page_number=page, bounding_box=box, source_reference_id=rid))
    return {"document_id": document_id, "text_blocks": blocks, "source_references": refs, "status": "parsed",
            "pages": [], "tables": [], "key_value_pairs": [], "warnings": []}


MONTH_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
THERMS = [1840, 1620, 1410, 980, 620, 410, 380, 395, 520, 890, 1310, 1760]


def gas_statement(pages: int = 1) -> list[tuple[int, str]]:
    rows = [(1, "Northwind Gas Company - Natural Gas Annual Statement"), (1, "Account Number NW-4410-2291"),
            (1, "Service Address 12 Elm Street, Springfield"),
            (1, "Billing Period Start | Billing Period End | Usage (Therms)")]
    for i in range(12):
        page = 1 + (i * pages) // 12
        rows.append((page, f"{i + 1:02d}/01/2025 | {i + 1:02d}/{MONTH_DAYS[i]}/2025 | {THERMS[i]:,}"))
    return rows


ELEC_BILL = [(1, "Harborview Electric Cooperative - Electricity Bill"), (1, "Account Number HEC-77120"),
             (1, "Billing Period 03/01/2025 - 03/31/2025"),
             (1, "Site | Meter Number | kWh Used"),
             (1, "North Depot | M-1001 | 12,450"),
             (1, "South Depot | M-1002 | 8,300"),
             (1, "East Yard | M-1003 | 4,120")]


def aliases(rows: list[tuple[int, str]]) -> dict[str, str]:
    """Cell text -> its line alias (the AI is shown "L<n>: text", one parser block a line)."""

    out: dict[str, str] = {}
    n = 0
    for _, text in rows:
        for cell in text.split(" | "):
            n += 1
            out.setdefault(cell, f"L{n}")
    return out


def rd(field: str, value: str, quote: str, line: str, unit: str = "") -> dict[str, str]:
    return {"field_name": field, "value": value, "unit": unit, "quote": quote, "line": line}


def gas_reply(rows: list[tuple[int, str]], *, months: range = range(12), kind: str = "natural_gas_bill",
              quantity: dict[int, str] | None = None, extra: list[dict[str, Any]] | None = None,
              doc_values: bool = True) -> dict[str, Any]:
    at = aliases(rows)
    records = []
    for i in months:
        start, end = f"{i + 1:02d}/01/2025", f"{i + 1:02d}/{MONTH_DAYS[i]}/2025"
        printed = f"{THERMS[i]:,}"
        value = (quantity or {}).get(i, printed)
        records.append({"readings": [rd("service_period_start", start, start, at[start]),
                                     rd("service_period_end", end, end, at[end]),
                                     rd("activity_quantity", value, printed, at[printed], "therm")]})
    values = [rd("account_number", "NW-4410-2291", "Account Number NW-4410-2291", "L2"),
              rd("supplier_name", "Northwind Gas Company", "Northwind Gas Company - Natural Gas Annual Statement",
                 "L1")] if doc_values else []
    return {"document_kind": kind, "kind_quote": "Natural Gas Annual Statement", "kind_line": "L1",
            "document_values": values, "records": records + (extra or [])}


def elec_reply(*, facility_overrides: dict[int, str] | None = None) -> dict[str, Any]:
    at = aliases(ELEC_BILL)
    records = []
    for i, (site, meter, kwh) in enumerate((("North Depot", "M-1001", "12,450"), ("South Depot", "M-1002", "8,300"),
                                           ("East Yard", "M-1003", "4,120"))):
        records.append({"readings": [
            rd("facility_name", (facility_overrides or {}).get(i, site), site, at[site]),
            rd("meter_number", meter, meter, at[meter]),
            rd("activity_quantity", kwh, kwh, at[kwh], "kWh"),
            rd("service_period_start", "03/01/2025", "Billing Period 03/01/2025 - 03/31/2025", "L3"),
            rd("service_period_end", "03/31/2025", "Billing Period 03/01/2025 - 03/31/2025", "L3")]})
    return {"document_kind": "electricity_bill", "kind_quote": "Electricity Bill", "kind_line": "L1",
            "document_values": [rd("account_number", "HEC-77120", "Account Number HEC-77120", "L2")],
            "records": records}


class FakeAI:
    """Answers call by call from ``replies`` (the last repeats); ``fail_at`` raises at that call."""

    provider = "anthropic"
    model = "claude-sonnet-5-5"

    def __init__(self, *replies: dict[str, Any], fail_at: int | None = None) -> None:
        self.replies, self.fail_at, self.calls = list(replies), fail_at, []

    def structured(self, *, system: str, content: Any, output_type: Any, max_tokens: int) -> StructuredReply[Any]:
        index = len(self.calls)
        self.calls.append({"system": system, "content": content, "max_tokens": max_tokens})
        if self.fail_at == index:
            raise ConnectionError("the network is down")
        data = self.replies[min(index, len(self.replies) - 1)]
        return StructuredReply(outcome="ok", output=output_type.model_validate(data), model=self.model,
                               usage=TokenUsage(input_tokens=1200, output_tokens=400), cost_microusd=9_000,
                               request_id=f"req-{index}", stop_reason="end_turn")


def settings(**over: Any) -> Settings:
    values: dict[str, Any] = {"ai_suggestions_enabled": True, "ai_monthly_cap_usd": 5.0,
                              "ai_first_types": "CT-S1-FUELQTY,CT-S2-ELEC", **over}
    built = Settings(environment="test", git_sha="t", ALLOWED_ORIGINS="https://app.sustentra.test", **values)  # type: ignore[call-arg]
    return built.model_copy(update={"s1_processing": "queued"})


def targets(type_id: str) -> list[dict[str, Any]]:
    return ExtractionTargetService().get_targets_for_canonical_type(type_id)


def rules(type_id: str, parser_output: dict[str, Any]) -> dict[str, Any]:
    return ExtractionService().extract({"parser_output": parser_output, "extraction_targets": targets(type_id),
                                        "evidence_id": "EV-1"})


def run(type_id: str, rows: list[tuple[int, str]], ai: FakeAI | None, *, ledger: FakeLedger | None = None,
        rules_edit: Any = None, **over: Any) -> tuple[af.AiFirstOutcome, dict[str, Any]]:
    parser_output = pdf(rows)
    rule_result = rules(type_id, parser_output)
    if rules_edit is not None:
        rules_edit(rule_result)
    extraction = AiExtraction(settings=settings(**over), client_factory=lambda s: ai, ledger=ledger or FakeLedger())
    fallback_called: list[bool] = []

    def fallback() -> AssistOutcome:
        fallback_called.append(True)
        return AssistOutcome(rule_result)

    outcome = af.AiFirstExtraction(extraction).run(
        parser_output=parser_output, rule_result=rule_result, targets=targets(type_id), canonical_type_id=type_id,
        file_name="statement.pdf", org_id=ORG, engagement_id="ENG-1", started=None, fallback=fallback)
    return outcome, {"rules": rule_result, "fallback": bool(fallback_called), "parser_output": parser_output}


def by(items: list[dict[str, Any]], field: str) -> dict[Any, dict[str, Any]]:
    return {i.get("record_index"): i for i in items if i["field_name"] == field}


def accept_all(result: dict[str, Any]) -> bulk.Plan:
    stored = {**result, "canonical_type_id": result.get("canonical_type_id", GAS)}
    return bulk.plan_accept_all([stored], [], document_id="DOC-1", evidence_id="EV-1")


# --- the setting -------------------------------------------------------------------------------------------------

def test_setting_parses_ids_and_aliases_and_ignores_others() -> None:
    assert af.chosen_types(settings(ai_first_types="")) == frozenset()
    assert af.chosen_types(settings(ai_first_types="natural_gas, electricity")) == {GAS, ELEC}
    assert af.chosen_types(settings(ai_first_types="ct-s2-elec,CT-S1-MOBFUEL,nonsense")) == {ELEC}
    assert Settings(environment="test", git_sha="t", ALLOWED_ORIGINS="https://a.test").ai_first_types == ""  # type: ignore[call-arg]


def test_wanted_only_for_switched_on_types_and_gas_bills() -> None:
    gas_output = pdf(gas_statement())
    gas_rules = rules(GAS, gas_output)
    assert af.wanted(settings(), GAS, gas_rules, gas_output)
    assert not af.wanted(settings(ai_first_types=""), GAS, gas_rules, gas_output)
    assert not af.wanted(settings(ai_first_types="electricity"), GAS, gas_rules, gas_output)
    assert not af.wanted(settings(ai_suggestions_enabled=False), GAS, gas_rules, gas_output)
    halt = {**gas_rules, "halt_reason": {"code": "unsupported_document"}}
    assert not af.wanted(settings(), GAS, halt, gas_output)  # a halt not marked as an unknown layout stays closed
    assert af.wanted(settings(), GAS, {**halt, "halt_ai_may_read": True}, gas_output)
    assert not af.wanted(settings(ai_first_types=""), GAS, {**gas_rules, "halt_reason": {"code": "x"}, "halt_ai_may_read": True}, gas_output)
    propane = copy.deepcopy(gas_rules)
    for item in propane["items"]:
        if item["field_name"] == "fuel_type":
            item["normalized_value"] = "propane"
    assert not af.wanted(settings(), GAS, propane, gas_output)  # propane, diesel: today's reader


# --- a 12-month gas statement --------------------------------------------------------------------------------------

def test_twelve_month_gas_statement_agrees_and_is_placed_on_the_page() -> None:
    rows = gas_statement()
    ai = FakeAI(gas_reply(rows))
    outcome, ctx = run(GAS, rows, ai)
    assert outcome.ran and outcome.held is None and not ctx["fallback"]
    items = outcome.outcome.result["items"]
    quantities = by(items, "activity_quantity")
    assert sorted(quantities) == list(range(1, 13))
    rule_quantities = by(ctx["rules"]["items"], "activity_quantity")
    for index, item in quantities.items():
        assert item["normalized_value"] == rule_quantities[index]["normalized_value"]  # 1,840 therm = 184 MMBtu
        assert item["unit"] == "MMBtu" and item["raw_value"] == f"{THERMS[index - 1]:,}"
        assert item["validation_flags"] == ["unit_converted"]
        reference = item["source_reference"]
        assert reference["page_number"] == 1 and reference["bounding_box"] is not None
        assert reference["text_snippet"] == f"{THERMS[index - 1]:,}"
        assert reference["record_key"] == item["record_key"] and item["record_key"].startswith(f"r{index}:")
    assert by(items, "activity_unit")[1]["normalized_value"] == "MMBtu"
    assert by(items, "activity_unit")[1]["raw_value"] == "therm"
    assert by(items, "service_period_start")[3]["normalized_value"] == "2025-03-01"
    assert by(items, "fuel_type")[1]["normalized_value"] == "natural_gas"
    assert by(items, "account_number")[12]["normalized_value"] == "NW-4410-2291"
    assert len(ai.calls) == 1 and ai.calls[0]["max_tokens"] == af.MAX_OUTPUT_TOKENS
    assert "Already read by the rules" not in ai.calls[0]["content"]  # an independent read: no rule value shown
    assert outcome.outcome.cost_microusd == 9_000
    summary = next(w for w in outcome.outcome.warnings if w.startswith(af.SUMMARY))
    assert "read 12 record(s), the rule reader 12, matched 12" in summary
    plan = accept_all(outcome.outcome.result)
    accepted = {c["field_name"] for c in plan.accept}
    assert "activity_quantity" in accepted and len([c for c in plan.accept if c["field_name"] == "activity_quantity"]) == 12


# --- a multi-site electricity bill ---------------------------------------------------------------------------------

def test_multi_site_electricity_bill_reads_one_record_per_meter() -> None:
    ai = FakeAI(elec_reply())
    outcome, ctx = run(ELEC, ELEC_BILL, ai)
    assert outcome.ran and outcome.held is None
    items = outcome.outcome.result["items"]
    quantities = by(items, "activity_quantity")
    assert {i: q["normalized_value"] for i, q in quantities.items()} == {1: 12.45, 2: 8.3, 3: 4.12}
    assert all(q["unit"] == "MWh" for q in quantities.values())
    assert by(items, "meter_number")[2]["normalized_value"] == "M-1002"
    assert by(items, "energy_type")[1]["normalized_value"] == "electricity"
    assert by(items, "facility_name")[3]["normalized_value"] == "East Yard"
    assert not any(AI_DISAGREES in i["validation_flags"] for i in items if i["field_name"] == "activity_quantity")
    assert outcome.outcome.result["record_count"] == 3


# --- disagreement on the quantity -------------------------------------------------------------------------------

def test_disagreeing_quantity_is_flagged_with_the_rules_value_and_accept_all_skips_it() -> None:
    rows = gas_statement()
    # the AI quotes the printed cell but gives another number: dropped as not printed; so the disagreement here is a
    # value printed on its own line elsewhere: the AI reads a corrected figure from a note line
    rows = rows + [(1, "Corrected usage for March 1,401 therms")]
    reply = gas_reply(rows)
    reply["records"][2]["readings"][2] = rd("activity_quantity", "1,401", "Corrected usage for March 1,401 therms",
                                            f"L{len(aliases(rows))}", "therm")
    outcome, ctx = run(GAS, rows, FakeAI(reply))
    items = outcome.outcome.result["items"]
    march = by(items, "activity_quantity")[3]
    assert march["normalized_value"] == 140.1 and AI_DISAGREES in march["validation_flags"]
    assert march["ai_alternative"]["value"] == 141 and march["ai_alternative"]["read_by"] == "rules"
    plan = accept_all(outcome.outcome.result)
    held = [s for s in plan.skipped if s["field"] == march["candidate_id"]]
    assert held and held[0]["reason"] == bulk.AI_DISAGREES_REASON
    assert march["candidate_id"] not in {c["candidate_id"] for c in plan.accept}
    assert by(items, "activity_quantity")[4]["candidate_id"] in {c["candidate_id"] for c in plan.accept}


# --- the AI reads a figure the rules do not ------------------------------------------------------------------------

def test_ai_reading_a_last_year_figure_is_kept_flagged_for_a_person() -> None:
    rows = gas_statement() + [(1, "Last year you used 1,990 therms in December")]
    note = f"L{len(aliases(rows))}"
    extra = {"readings": [rd("activity_quantity", "1,990", "Last year you used 1,990 therms in December", note,
                             "therm")]}
    outcome, ctx = run(GAS, rows, FakeAI(gas_reply(rows, extra=[extra])))
    items = outcome.outcome.result["items"]
    extra_record = next(i for i in items if i["field_name"] == "activity_quantity" and i["raw_value"] == "1,990")
    assert AI_SUGGESTED in extra_record["validation_flags"]
    plan = accept_all(outcome.outcome.result)
    assert extra_record["candidate_id"] not in {c["candidate_id"] for c in plan.accept}
    assert next(s for s in plan.skipped if s["field"] == extra_record["candidate_id"])["reason"] == bulk.AI_READING


def test_rule_record_the_ai_did_not_read_is_kept_and_flagged() -> None:
    rows = gas_statement()
    outcome, ctx = run(GAS, rows, FakeAI(gas_reply(rows, months=range(11))))  # the AI missed December
    items = outcome.outcome.result["items"]
    december = next(i for i in items if i["field_name"] == "activity_quantity" and i["raw_value"] == "1,760")
    assert af.AI_DID_NOT_READ in december["validation_flags"]
    assert december["candidate_id"] not in {c["candidate_id"] for c in accept_all(outcome.outcome.result).accept}


# --- contradictions hold the document ----------------------------------------------------------------------------

def test_fuel_contradiction_holds_the_document() -> None:
    rows = gas_statement() + [(1, "Fuel Propane")]
    reply = gas_reply(rows)
    reply["document_values"].append(rd("fuel_type", "Propane", "Fuel Propane", f"L{len(aliases(rows))}"))

    def as_gas(result: dict[str, Any]) -> None:  # the rules read a gas bill (the "Fuel Propane" line is the AI's find)
        for item in result["items"]:
            if item["field_name"] == "fuel_type":
                item["normalized_value"] = "natural_gas"

    outcome, _ = run(GAS, rows, FakeAI(reply), rules_edit=as_gas)
    assert outcome.held and "fuel" in outcome.held and "Claude" not in outcome.held
    items = outcome.outcome.result["items"]
    assert all(af.AI_RULES_CONTRADICT in i["validation_flags"] for i in items)
    assert any(w.startswith(af.HELD) for w in outcome.outcome.warnings)
    plan = accept_all(outcome.outcome.result)
    assert plan.accept == []
    assert bulk.plan_accept_all([{**outcome.outcome.result, "canonical_type_id": GAS}], [], document_id="DOC-1",
                                evidence_id="EV-1", include_flagged=True).accept == []


def test_document_kind_contradiction_holds_the_document() -> None:
    rows = gas_statement()
    outcome, _ = run(GAS, rows, FakeAI(gas_reply(rows, kind="other")))
    assert outcome.held and "did not read all of this document as a natural gas bill" in outcome.held


def test_facility_contradiction_holds_the_document() -> None:
    # the rules read South Depot for meter M-1002; the AI places that meter at another site printed on the page
    rows = ELEC_BILL + [(1, "Harbor Point Warehouse")]
    reply = elec_reply()
    reply["records"][1]["readings"][0] = rd("facility_name", "Harbor Point Warehouse", "Harbor Point Warehouse",
                                            f"L{len(aliases(rows))}")
    outcome, _ = run(ELEC, rows, FakeAI(reply))
    assert outcome.held and "different facility" in outcome.held
    assert all(af.AI_RULES_CONTRADICT in i["validation_flags"] for i in outcome.outcome.result["items"])


# --- a quote that is not on the document ---------------------------------------------------------------------------

def test_quote_not_locatable_keeps_the_value_with_no_box_and_flags_it() -> None:
    rows = gas_statement()
    reply = gas_reply(rows)
    reply["document_values"].append(rd("service_address", "12 Elm St", "Service at 12 Elm St", "L99"))
    outcome, _ = run(GAS, rows, FakeAI(reply))
    address = by(outcome.outcome.result["items"], "service_address")[1]
    assert address["normalized_value"] == "12 Elm St"
    assert af.AI_QUOTE_NOT_FOUND in address["validation_flags"]
    assert address["source_reference"]["bounding_box"] is None and address["source_reference"]["page_number"] is None
    plan = accept_all(outcome.outcome.result)
    assert address["candidate_id"] not in {c["candidate_id"] for c in plan.accept}
    assert bulk.plan_accept_all([{**outcome.outcome.result, "canonical_type_id": GAS}], [], document_id="DOC-1",
                                evidence_id="EV-1", include_flagged=True).accept
    assert address["candidate_id"] not in {c["candidate_id"] for c in bulk.plan_accept_all(
        [{**outcome.outcome.result, "canonical_type_id": GAS}], [], document_id="DOC-1", evidence_id="EV-1",
        include_flagged=True).accept}


def test_value_that_is_not_its_field_is_dropped() -> None:
    rows = gas_statement()
    reply = gas_reply(rows)
    reply["records"][0]["readings"][2]["unit"] = "kW"  # demand is no usage unit
    outcome, _ = run(GAS, rows, FakeAI(reply))
    assert outcome.outcome.dropped.get("unit_not_allowed") == 1
    january = by(outcome.outcome.result["items"], "activity_quantity")[1]
    assert af.AI_DID_NOT_READ in january["validation_flags"]  # the rules' value is kept, flagged


# --- a large document in parts --------------------------------------------------------------------------------------

def test_large_document_is_read_in_parts_and_merged() -> None:
    rows = gas_statement(pages=12)  # one month a page; five pages a part
    first = gas_reply(rows, months=range(0, 5))
    second = gas_reply(rows, months=range(4, 10), doc_values=False)  # May again: an overlap, counted once
    third = gas_reply(rows, months=range(10, 12), doc_values=False)
    ai = FakeAI(first, second, third)
    outcome, _ = run(GAS, rows, ai, ai_window_pages=5)
    assert len(ai.calls) == 3 and outcome.outcome.windows_read == 3
    assert "Part 2 of 3" in ai.calls[1]["content"]
    quantities = by(outcome.outcome.result["items"], "activity_quantity")
    assert sorted(quantities) == list(range(1, 13))
    assert quantities[5]["raw_value"] == "620"  # May, read in two parts, is one record
    # the rule reader reads the first page's table only: January agrees; the rest only Sustentra's AI read, so each
    # is left for a person
    assert quantities[1]["validation_flags"] == ["unit_converted"]
    assert all(AI_SUGGESTED in quantities[i]["validation_flags"] for i in range(2, 13))
    assert by(outcome.outcome.result["items"], "account_number")[12]["normalized_value"] == "NW-4410-2291"
    assert outcome.outcome.cost_microusd == 27_000


def test_read_that_stops_keeps_the_parts_read_and_says_read_in_part() -> None:
    rows = gas_statement(pages=12)
    outcome, ctx = run(GAS, rows, FakeAI(gas_reply(rows, months=range(0, 5)), fail_at=1), ai_window_pages=5)
    assert outcome.ran and outcome.outcome.windows_read == 1
    assert any(w.startswith("ai_read_in_part") for w in outcome.outcome.warnings)
    assert sorted(by(outcome.outcome.result["items"], "activity_quantity")) == [1, 2, 3, 4, 5]  # part 1's five months; the rules read the first page


def test_monthly_limit_stops_before_the_first_call() -> None:
    rows = gas_statement()
    ai = FakeAI(gas_reply(rows))
    outcome, ctx = run(GAS, rows, ai, ledger=FakeLedger(spent=10_000_000), ai_monthly_cap_usd=5.0)
    assert ai.calls == [] and outcome.outcome.result == ctx["rules"]
    assert any("limit" in w for w in outcome.outcome.warnings)


def test_no_client_falls_back_to_todays_read() -> None:
    outcome, ctx = run(GAS, gas_statement(), None)
    assert not outcome.ran and ctx["fallback"]


def test_every_call_is_written_to_the_ledger() -> None:
    rows = gas_statement()
    ledger = FakeLedger()
    run(GAS, rows, FakeAI(gas_reply(rows)), ledger=ledger)
    assert len(ledger.rows) == 1 and ledger.rows[0]["cost"] == 9_000


# --- the setting off: byte-identical to today -----------------------------------------------------------------------

class _Exploding:
    def run(self, **kwargs: Any) -> Any:
        raise AssertionError("the AI-first path must not run with the setting off")


def _pipeline(tmp_path: Any, ai_settings: Settings, ai_first: Any | None, client: Any) -> dict[str, Any]:
    from backend.tests.services.test_pipeline_orchestration_service import (
        FakeClassificationService,
        FakeParserService,
        _write_temp_text_file,
    )

    classified = {"status": "classified", "primary_canonical_type_id": GAS, "candidate_matches": [],
                  "confidence": 0.9, "threshold": 0.5}
    service = PipelineOrchestrationService(
        parser_service=FakeParserService(pdf(gas_statement())),
        classification_service=FakeClassificationService(classified),
        pipeline_repository=InMemoryPipelineRunRepository(),
        ai_extraction=AiExtraction(settings=ai_settings, client_factory=lambda s: client, ledger=FakeLedger()),
        ai_first=ai_first,
        clock=lambda: "2026-12-15T00:00:00+00:00",
        id_factory=lambda prefix, seed: f"{prefix}::{seed}",
    )
    return service.process_local_document(local_file_path=_write_temp_text_file(tmp_path), engagement_id="ENG-1",
                                          org_id=ORG, persist_run=False)


def _total(result: dict[str, Any]) -> float:
    return sum(float(i["normalized_value"]) for i in result["items"]
               if i["field_name"] == "activity_quantity" and i["normalized_value"] is not None)


def test_setting_off_is_byte_identical_to_today(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    class SilentAI(FakeAI):
        def structured(self, **kwargs: Any) -> StructuredReply[Any]:
            output_type = kwargs["output_type"]
            return StructuredReply(outcome="ok", output=output_type.model_validate({"readings": []}),
                                   model=self.model, usage=TokenUsage(), cost_microusd=0, request_id=None,
                                   stop_reason="end_turn")

    off = settings(ai_first_types="")
    today = _pipeline(tmp_path, off, None, SilentAI())
    guarded = _pipeline(tmp_path, off, _Exploding(), SilentAI())  # would raise if the AI-first path ran
    assert json.dumps(today, sort_keys=True, default=str) == json.dumps(guarded, sort_keys=True, default=str)
    other_type_only = _pipeline(tmp_path, settings(ai_first_types="CT-S2-ELEC"), _Exploding(), SilentAI())
    assert json.dumps(today, sort_keys=True, default=str) == json.dumps(other_type_only, sort_keys=True, default=str)
    assert today["pipeline_run"]["canonical_type_id"] == GAS
    assert _total(today["extraction_result"]) == pytest.approx(sum(THERMS) / 10)  # the rules' 12 months, in MMBtu
    assert not any(str(w).startswith(af.SUMMARY) for w in today["pipeline_run"].get("warnings") or [])


def test_setting_on_runs_ai_first_in_the_pipeline(tmp_path: Any) -> None:
    rows = gas_statement()
    on = _pipeline(tmp_path, settings(), None, FakeAI(gas_reply(rows)))
    warnings = on["pipeline_run"].get("warnings") or []
    assert any(str(w).startswith(af.SUMMARY) for w in warnings)
    assert _total(on["extraction_result"]) == pytest.approx(sum(THERMS) / 10)
    held = _pipeline(tmp_path, settings(), None, FakeAI(gas_reply(rows, kind="electricity_bill")))
    assert held["pipeline_run"]["status"] == "partial"
    assert any(str(w).startswith(af.HELD) for w in held["pipeline_run"].get("warnings") or [])


# --- a document the rules halted on: the AI reads it too -------------------------------------------------------------

UNSEEN = [(1, "Northwind Statement"), (1, "Month | Dth used"), (1, "January 2025 | 1,840"),
          (1, "February 2025 | 1,620")]  # no fuel named, only a heat unit: the gas reader halts


def unseen_reply(*, quote: str = "1,840", kind: str = "natural_gas_bill") -> dict[str, Any]:
    at = aliases(UNSEEN)
    return {"document_kind": kind, "kind_quote": "Dth used", "kind_line": at["Dth used"], "document_values": [],
            "records": [{"readings": [rd("service_period_start", "01/01/2025", "January 2025", at["January 2025"]),
                                      rd("service_period_end", "01/31/2025", "January 2025", at["January 2025"]),
                                      rd("activity_quantity", "1,840", quote, at["1,840"], "dth")]}]}


def halted(rule_result: dict[str, Any]) -> None:
    rule_result["items"] = []
    rule_result["candidate_count"] = 0
    rule_result["halt_reason"] = {"code": "unsupported_document", "message": "No therm quantity was found."}


def test_halted_rules_and_ai_first_on_store_ai_suggested_records_and_drop_the_halt() -> None:
    ai = FakeAI(unseen_reply())
    outcome, _ = run(GAS, UNSEEN, ai, rules_edit=halted)
    result = outcome.outcome.result
    assert outcome.ran and len(ai.calls) == 1 and "halt_reason" not in result
    quantity = by(result["items"], "activity_quantity")[None]
    assert quantity["raw_value"] == "1,840" and quantity["validation_flags"].count(AI_SUGGESTED) == 1
    assert af.AI_QUOTE_NOT_FOUND not in quantity["validation_flags"]  # located on the page
    assert any(w.startswith(f"{af.SUMMARY}_halted_rules") for w in outcome.outcome.warnings)
    assert accept_all(result).count == 0  # Accept all never takes an AI-only value


def test_halted_rules_with_a_quote_not_on_the_page_is_flagged_and_never_bulk_accepted() -> None:
    outcome, _ = run(GAS, UNSEEN, FakeAI(unseen_reply(quote="1,840 Dth used in January")), rules_edit=halted)
    quantity = by(outcome.outcome.result["items"], "activity_quantity")[None]
    assert af.AI_QUOTE_NOT_FOUND in quantity["validation_flags"] and AI_SUGGESTED in quantity["validation_flags"]
    assert accept_all(outcome.outcome.result).count == 0


def test_halted_rules_and_ai_confirming_another_kind_keeps_the_halt() -> None:
    outcome, _ = run(GAS, UNSEEN, FakeAI(unseen_reply(kind="other")), rules_edit=halted)
    assert outcome.outcome.result["halt_reason"]["code"] == "unsupported_document"
    assert outcome.outcome.result["items"] == [] and outcome.held is None


def test_halted_rules_and_ai_that_fails_keeps_the_halt_with_its_warning() -> None:
    outcome, _ = run(GAS, UNSEEN, FakeAI(unseen_reply(), fail_at=0), rules_edit=halted)
    assert outcome.outcome.result["halt_reason"]["code"] == "unsupported_document"
    assert any(w.startswith(af.UNAVAILABLE) for w in outcome.outcome.warnings)


def _halted_pipeline(tmp_path: Any, ai_settings: Settings, client: Any, rows: list[tuple[int, str]] | None = None,
                     type_id: str = GAS) -> dict[str, Any]:
    from backend.tests.services.test_pipeline_orchestration_service import (
        FakeClassificationService,
        FakeParserService,
        _write_temp_text_file,
    )

    classified = {"status": "classified", "primary_canonical_type_id": type_id, "candidate_matches": [],
                  "confidence": 0.9, "threshold": 0.5}
    service = PipelineOrchestrationService(
        parser_service=FakeParserService(pdf(rows or UNSEEN)),
        classification_service=FakeClassificationService(classified),
        pipeline_repository=InMemoryPipelineRunRepository(),
        ai_extraction=AiExtraction(settings=ai_settings, client_factory=lambda s: client, ledger=FakeLedger()),
        clock=lambda: "2026-12-15T00:00:00+00:00",
        id_factory=lambda prefix, seed: f"{prefix}::{seed}",
    )
    return service.process_local_document(local_file_path=_write_temp_text_file(tmp_path), engagement_id="ENG-1",
                                          org_id=ORG, persist_run=False)


def test_pipeline_reads_a_halted_document_ai_first_and_leaves_it_halted_when_off(tmp_path: Any) -> None:
    assert rules(GAS, pdf(UNSEEN)).get("halt_reason"), "the fictional layout must halt the rules"
    on = _halted_pipeline(tmp_path, settings(), FakeAI(unseen_reply()))
    assert not on["pipeline_run"].get("halt_reason") and on["pipeline_run"]["status"] == "partial"
    assert any("No combusted fuel" in str(w) for w in on["pipeline_run"]["warnings"])  # the rules' own message stays
    assert any(str(w).startswith(f"{af.SUMMARY}_halted_rules") for w in on["pipeline_run"]["warnings"])
    assert "halt_ai_may_read" not in on["extraction_result"]
    assert AI_SUGGESTED in by(on["extraction_result"]["items"], "activity_quantity")[None]["validation_flags"]
    off = _halted_pipeline(tmp_path, settings(ai_first_types=""), FakeAI(unseen_reply()))
    assert off["pipeline_run"]["halt_reason"]["code"] == "unsupported_document"
    assert off["extraction_result"]["items"] == []
    failed = _halted_pipeline(tmp_path, settings(), FakeAI(unseen_reply(), fail_at=0))
    assert failed["pipeline_run"]["halt_reason"]["code"] == "unsupported_document"
    assert any(str(w).startswith(af.UNAVAILABLE) for w in failed["pipeline_run"]["warnings"])


# --- halts that stay closed: only "unknown layout / no quantity found" is reopened ---------------------------------------

CLOSED = {
    "plain_spaced_figure": (ELEC, [(1, "Harborview Electric Cooperative - Electricity Bill"), (1, "Usage | kWh"),
                                   (1, "March 2025 | 12 345 678 kWh")]),
    "forklift_title": (GAS, [(1, "Forklift propane log 2025"), (1, "Month | Gallons"), (1, "January 2025 | 120"),
                             (1, "February 2025 | 100"), (1, "March 2025 | 90")]),
    "mixed_fuel_columns": (GAS, [(1, "Fuel table"), (1, "Month | Diesel gal | Propane gal"),
                                 (1, "Jan 2025 | 100 gal | 200 gal")]),
    "steam": (GAS, [(1, "Metro District Steam Co purchased steam statement"), (1, "Month | Usage"),
                    (1, "January 2025 | 1,840 therms")]),
    "steam_no_unit": (GAS, [(1, "Metro District Steam Co purchased steam statement"), (1, "Month | Usage"),
                            (1, "January 2025 | 1,840 units")]),
}


@pytest.mark.parametrize("name", sorted(CLOSED))
def test_deliberate_holds_stay_halted_with_ai_first_on(tmp_path: Any, name: str) -> None:
    type_id, rows = CLOSED[name]
    halt = rules(type_id, pdf(rows))
    assert halt.get("halt_reason") and not halt.get("halt_ai_may_read")
    assert not af.wanted(settings(), type_id, halt, pdf(rows))
    if name == "forklift_title":
        return  # the pipeline re-types a forklift document as mobile fuel before this: no halt reaches AI-first
    ai = FakeAI(unseen_reply())
    result = _halted_pipeline(tmp_path, settings(), ai, rows, type_id)
    assert not [c for c in ai.calls if "A rule-based reader checks what you give" in c["system"]]  # no AI-first read
    assert result["pipeline_run"]["halt_reason"]["code"] == "unsupported_document"
    assert result["extraction_result"]["items"] == [] and "halt_ai_may_read" not in result["extraction_result"]


def test_only_unknown_layouts_are_marked_reopenable() -> None:
    assert rules(GAS, pdf(UNSEEN))["halt_ai_may_read"] is True
    no_quantity = rules(ELEC, pdf([(1, "Harborview Electric Bill"), (1, "Month | Consumed"),
                                   (1, "March 2025 | see attached")]))
    assert no_quantity["halt_ai_may_read"] is True
