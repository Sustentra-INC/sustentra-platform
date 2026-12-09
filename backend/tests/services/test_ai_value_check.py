"""The agreement check (ai_value_check): a second, independent AI read that labels the rules' values.

A fake AI client and a fake ledger: no network, no paid call, no database. The documents are built here."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from backend.app.core import config
from backend.app.core.config import Settings
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.services import ai_value_check as avc
from backend.app.services import partly_read
from backend.app.services.ai_extraction import AI_DISAGREES, AiExtraction
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.review_bulk_service import plan_accept_all
from backend.tests.services import test_ai_record_fill as rf
from backend.tests.services.test_ai_extraction import (
    BILL,
    ORG,
    TARGETS,
    TYPE,
    FakeClaude,
    TargetsWithGap,
    candidate,
    parsed,
    read,
    result,
    run_pipeline,
    settings,
    target,
)
from backend.tests.services.test_ai_routing import FakeLedger
from backend.tests.services.test_pipeline_orchestration_service import (
    FakeClassificationService,
    FakeExtractionService,
    FakeParserService,
)

CAP_USD = 1.0
CHECK_CAP = int(CAP_USD * 0.8 * 1_000_000)  # micro-USD at which the check stops: 80% of the monthly limit
FULL_CAP = int(CAP_USD * 1_000_000)


def on(**over: Any) -> Settings:
    return settings(ai_agreement_check_enabled=True, ai_monthly_cap_usd=CAP_USD, **over)


def check(claude: FakeClaude | None, items: list[dict[str, Any]], *, lines: list[tuple[int, str]] = BILL,
          targets: list[dict[str, Any]] = TARGETS, ledger: FakeLedger | None = None, **over: Any
          ) -> tuple[dict[str, Any], FakeLedger]:
    """The check on a bill (``test_ai_extraction`` helpers): the result with the states written in."""

    ledger = ledger or FakeLedger()
    ai = AiExtraction(settings=on(**over), client_factory=lambda s: claude, ledger=ledger)
    rule = result(*items)
    out = avc.run(ai, settings=ai.settings, parser_output=parsed(lines), rule_result=rule, result=rule,
                  targets=targets, canonical_type_id=TYPE, file_name="march-bill.pdf", org_id=ORG,
                  engagement_id="ENG-1", started=None)
    return out, ledger


def states(out: dict[str, Any]) -> dict[str, str]:
    return {i["field_name"]: avc.state_of(i) for i in out["items"]}


def item_of(out: dict[str, Any], field: str, record: int | None = None) -> dict[str, Any]:
    return next(i for i in out["items"] if i["field_name"] == field and i.get("record_index") == record)


# --- the comparison: production's normalisation and tolerances ------------------------------------------------------

def _rule(value: Any, unit: str | None = None, raw: Any = None, field: str = "activity_quantity") -> dict[str, Any]:
    return {"field_name": field, "normalized_value": value, "raw_value": value if raw is None else raw, "unit": unit}


def _ai(value: Any, unit: str | None = None, raw: Any = None) -> dict[str, Any]:
    return {"normalized_value": value, "raw_value": value if raw is None else raw, "unit": unit}


@pytest.mark.parametrize(("rule", "ai", "expected"), [
    (_rule(12400, "kWh"), _ai(12400, "kWh", "12,400"), "agree"),
    (_rule(9011.3, "kWh"), _ai(9011.30, "kWh"), "agree"),
    (_rule(12400, "kWh"), _ai(12400.5, "kWh"), "disagree"),  # exact: a printed token is the token, no relative tolerance
    (_rule(9011, "kWh"), _ai(9011.3, "kWh"), "disagree"),
    (_rule(100, "gal"), _ai(100, "L"), "disagree"),  # the same printed 100, but 100 L is 26.4 gal
    (_rule(26.417205235814845, "gal", raw="100"), _ai(100, "L"), "agree"),  # converted by the same normaliser
    (_rule(6692, "ccf", raw="6,692"), _ai(6939.6, "therm", "6,939.6"), "disagree"),  # no fixed-factor conversion
    (_rule(6692, "ccf", raw="6,692"), _ai(6692, "therm", "6,692"), "disagree"),  # same number, unconvertible units
    (_rule(6692, "ccf"), _ai(6692, "ccf"), "agree"),  # same number, same unit
    (_rule(693.96, "MMBtu", raw="6939.6"), _ai(6939.6, "therm", "6,939.6"), "agree"),  # units convert and match
    (_rule(12400, "kWh"), _ai(12400, None), "agree"),  # a unit on one side only is not a difference
])
def test_numbers_and_units_compare_as_production_reads_them(rule: dict[str, Any], ai: dict[str, Any],
                                                              expected: str) -> None:
    assert avc.compare(rule, [ai], "quantity")["state"] == expected


def test_the_same_printed_number_in_unconvertible_units_is_a_unit_disagreement() -> None:
    label = avc.compare(_rule(6692, "ccf", raw="6,692"), [_ai(6692, "therm", "6,692")], "quantity")
    assert (label["state"], label["kind"]) == ("disagree", "unit")


@pytest.mark.parametrize(("field", "rule", "ai", "state"), [
    ("account_number", "4410", "4410 2231", "disagree"),
    ("meter_number", "MTR-4471", "mtr 4471", "agree"),
    ("invoice_number", "INV-100", "INV-1001", "disagree"),
    ("vehicle_or_equipment_id", "GEN-1", "GEN-1 North", "disagree"),
    ("supplier_name", "POLAR RIDGE", "POLAR RIDGE Inc.", "agree"),  # only a legal suffix may be added
    ("facility_name", "Kent Cannery", "Kent Cannery Plant 2", "disagree"),
])
def test_the_name_prefix_rule_is_for_names_only_ids_match_exactly(field: str, rule: str, ai: str, state: str) -> None:
    label = avc.compare({"field_name": field, "normalized_value": rule, "raw_value": rule, "unit": None},
                        [{"normalized_value": ai, "raw_value": ai, "unit": None}], "string")
    assert label["state"] == state


def test_an_unconvertible_quantity_pair_that_differs_is_another_quantity() -> None:
    label = avc.compare(_rule(6692, "ccf", raw="6,692"), [_ai(6939.6, "therm", "6,939.6")], "quantity")
    assert (label["state"], label["kind"], label["ai_value"], label["ai_unit"]) == ("disagree", "other_quantity",
                                                                                      6939.6, "therm")


@pytest.mark.parametrize(("rule", "ai", "state", "reason"), [
    ("2025-10-01", "2025-10-01", "agree", None),
    ("2025-10-01", "2025-10-02", "disagree", None),
    ("2025-10-01", "October 1", "ai_silent", "unparseable"),  # no year: not a date
    ("POLAR RIDGE", "POLAR RIDGE Refrigeration", "disagree", None),  # a longer name is another name
    ("polar  ridge", "Polar Ridge", "agree", None),
    ("POLAR RIDGE", "POLAR RIDGEWAY", "disagree", None),  # not a whole token
    ("Meridian Power", "Acme Energy", "disagree", None),
    ("5521-4410", "****4410", "ai_silent", "unparseable"),  # a masked number is never a disagreement
    ("5521-4410", "5521-4410", "agree", None),
])
def test_dates_names_and_ids(rule: str, ai: str, state: str, reason: str | None) -> None:
    value_type = "date" if rule[:2] == "20" and rule[4] == "-" and len(rule) == 10 else "string"
    label = avc.compare({"field_name": "supplier_name", "normalized_value": rule, "raw_value": rule, "unit": None},
                        [{"normalized_value": ai, "raw_value": ai, "unit": None}], value_type)
    assert label["state"] == state and label.get("reason") == reason


def test_any_ai_value_that_equals_the_rules_is_an_agreement() -> None:
    """A two-quantity bill the AI read both quantities of agrees (E7 chooses between them elsewhere)."""

    label = avc.compare(_rule(12400, "kWh"), [_ai(13100, "kWh"), _ai(12400, "kWh")], "quantity")
    assert label["state"] == "agree"


def test_no_ai_value_is_silent() -> None:
    assert avc.compare(_rule(1, "kWh"), [], "quantity") == {"v": 1, "state": "ai_silent"}


# --- one bill, each state --------------------------------------------------------------------------------------------

GAS_LINES = [(1, "Riverside Gas - Monthly Statement"), (1, "Gas used 6,692 ccf this period"),
             (1, "Billed 6,939.6 therm for the period")]
GAS_TARGETS = [target("activity_quantity", "Activity quantity", "quantity", ("ccf", "therm", "MMBtu"))]


def test_the_hand_checked_gas_bill_is_a_disagreement_that_changes_no_value() -> None:
    """AI-T1's gas bill: the rules read 6,692 ccf; the AI read 6,939.6 therm and quoted the printed line."""

    rule = candidate("activity_quantity", 6692, "ccf")
    claude = FakeClaude([read("activity_quantity", "6939.6", "Billed 6,939.6 therm", "L3", "therm")])
    out, _ = check(claude, [rule], lines=GAS_LINES, targets=GAS_TARGETS)
    (item,) = out["items"]
    assert (item["normalized_value"], item["unit"], item["raw_value"]) == (6692, "ccf", 6692)  # the rule's value, untouched
    assert item["ai_check"]["state"] == "disagree" and item["ai_check"]["kind"] == "other_quantity"
    assert item["ai_check"]["ai_value"] == 6939.6 and item["ai_check"]["ai_unit"] == "therm"
    assert item["validation_flags"] == [AI_DISAGREES]  # the existing flag: Accept all leaves it for a person
    alt = item["ai_alternative"]
    assert (alt["value"], alt["unit"]) == (6939.6, "therm") and alt["source_reference"]["text_snippet"] == \
        "Billed 6,939.6 therm for the period"
    assert out["ai_check_summary"] == {"v": 1, "agree": 0, "disagree": 1, "ai_silent": 0, "not_checked": 0,
                                       "records_total": 1, "records_checked": 1, "stopped": None}


def _elec_items() -> list[dict[str, Any]]:
    return [candidate("account_number", "5521-8890"), candidate("supplier_name", "Meridian Power & Light"),
            candidate("activity_quantity", 12400, "kWh"), candidate("activity_unit", "kWh"),
            candidate("meter_number", "MTR-4471")]


ELEC_TARGETS = [*TARGETS, target("meter_number", "Meter number"),
                target("service_period_start", "Period start", "date")]


def test_each_state_on_an_electricity_bill() -> None:
    claude = FakeClaude([
        read("activity_quantity", "12,400", "Total usage 12,400 kWh this period", "L5", "kWh"),
        read("supplier_name", "Meridian Power & Light", "Supplier Meridian Power & Light", "L3"),
        read("account_number", "5521-8890", "Account Number 5521-8890", "L2"),
        read("activity_unit", "kWh", "Total usage 12,400 kWh this period", "L5"),
    ])  # nothing for the meter number
    out, _ = check(claude, _elec_items(), targets=ELEC_TARGETS)
    assert states(out) == {"account_number": "agree", "supplier_name": "agree", "activity_quantity": "agree",
                           "activity_unit": "agree", "meter_number": "ai_silent"}
    assert all(AI_DISAGREES not in i["validation_flags"] for i in out["items"])
    assert out["ai_check_summary"]["agree"] == 4 and out["ai_check_summary"]["ai_silent"] == 1


def test_a_date_without_a_year_is_silent_unparseable() -> None:
    lines = [*BILL, (1, "Period start October 1")]
    rule = [candidate("service_period_start", "2025-10-01")]
    claude = FakeClaude([read("service_period_start", "October 1", "Period start October 1", "L8")])
    out, _ = check(claude, rule, lines=lines, targets=ELEC_TARGETS)
    assert item_of(out, "service_period_start")["ai_check"] == {"v": 1, "state": "ai_silent", "reason": "unparseable"}


def test_a_masked_account_number_is_silent_never_a_disagreement() -> None:
    lines = [*BILL, (1, "Card ****4410 statement")]
    rule = [candidate("account_number", "5521-4410")]
    claude = FakeClaude([read("account_number", "****4410", "Card ****4410 statement", "L8")])
    out, _ = check(claude, rule, lines=lines)
    assert states(out) == {"account_number": "ai_silent"} and AI_DISAGREES not in out["items"][0]["validation_flags"]


def test_a_supplier_name_that_adds_a_legal_suffix_agrees() -> None:
    lines = [(1, "Supplier POLAR RIDGE Inc.")]
    claude = FakeClaude([read("supplier_name", "POLAR RIDGE Inc.", "Supplier POLAR RIDGE Inc.", "L1")])
    out, _ = check(claude, [candidate("supplier_name", "POLAR RIDGE")], lines=lines)
    assert states(out) == {"supplier_name": "agree"}


def test_the_ai_is_shown_none_of_the_rules_values_and_asks_only_the_rules_fields() -> None:
    claude = FakeClaude([])
    check(claude, _elec_items(), targets=[*ELEC_TARGETS, target("heat_content", "Heat content", ai_only=True)],
          )
    (call,) = claude.calls
    assert "Already read by the rules" not in call["content"] and "5521-8890" in call["content"]  # the document, not hints
    assert "heat_content" not in call["system"]  # an AI-only field is not part of a check


def test_an_empty_rule_value_gets_no_state_and_the_ai_value_is_never_added() -> None:
    claude = FakeClaude([read("account_number", "5521-8890", "Account Number 5521-8890", "L2")])
    out, _ = check(claude, [candidate("account_number"), candidate("supplier_name", "Meridian Power & Light")])
    empty = item_of(out, "account_number")
    assert "ai_check" not in empty and empty["normalized_value"] is None and empty["validation_flags"] == ["field_not_found"]
    assert len(out["items"]) == 2


# --- a log with several records -------------------------------------------------------------------------------------

def test_a_log_where_the_ai_reads_one_record_labels_only_that_one_and_compares_no_total() -> None:
    parser_output, items = rf.fuel_log(3, empty_quantity=())
    claude = FakeClaude([rf.quantity_reading(parser_output, 1)])  # only record 1's quantity
    ledger = FakeLedger()
    ai = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=ledger)
    rule = {"evidence_id": "EV-1", "document_id": "DOC-1", "candidate_count": len(items), "items": items}
    out = avc.run(ai, settings=ai.settings, parser_output=parser_output, rule_result=rule, result=rule,
                  targets=rf.TARGETS, canonical_type_id=rf.TYPE, file_name="fuel-log.xlsx", org_id=ORG,
                  engagement_id="ENG-1", started=None)
    quantity = {i["record_index"]: avc.state_of(i) for i in out["items"] if i["field_name"] == "activity_quantity"}
    assert quantity == {1: "agree", 2: "ai_silent", 3: "ai_silent"}  # records the AI read but said nothing for: silent
    assert len(claude.calls) == 1
    assert not any(i["field_name"] == "activity_total" for i in out["items"])
    assert all(AI_DISAGREES not in i["validation_flags"] for i in out["items"])
    placement = [i for i in out["items"] if i["field_name"] == "transaction_date"]
    assert all(avc.state_of(i) == "not_checked" and i["ai_check"]["reason"] == "not_asked" for i in placement)


def test_records_are_aligned_by_candidate_id_so_one_wrong_rule_value_is_a_disagreement_on_that_record_only() -> None:
    parser_output, items = rf.fuel_log(3, empty_quantity=())
    for entry in items:
        if entry["field_name"] == "activity_quantity" and entry["record_index"] == 2:
            entry["normalized_value"] = entry["raw_value"] = 55.0  # the rules got record 2 wrong; the row prints 102.5
    claude = FakeClaude([rf.quantity_reading(parser_output, 3), rf.quantity_reading(parser_output, 2)])
    ai = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=FakeLedger())
    rule = {"evidence_id": "EV-1", "document_id": "DOC-1", "candidate_count": len(items), "items": items}
    out = avc.run(ai, settings=ai.settings, parser_output=parser_output, rule_result=rule, result=rule,
                  targets=rf.TARGETS, canonical_type_id=rf.TYPE, file_name="fuel-log.xlsx", org_id=ORG,
                  engagement_id="ENG-1", started=None)
    quantity = {i["record_index"]: i for i in out["items"] if i["field_name"] == "activity_quantity"}
    assert [avc.state_of(quantity[r]) for r in (1, 2, 3)] == ["ai_silent", "disagree", "agree"]
    assert quantity[2]["ai_alternative"]["value"] == 102.5 and quantity[2]["normalized_value"] == 55.0  # unchanged
    assert quantity[2]["validation_flags"] == [AI_DISAGREES] and quantity[1]["validation_flags"] == []
    assert quantity[2]["ai_alternative"]["source_reference"]["record_key"] == "r2"  # the record's own row
    assert [i["candidate_id"] for i in out["items"]] == [i["candidate_id"] for i in items]  # no id, record or key moved


def test_a_five_hundred_record_log_costs_at_most_ten_calls_and_samples_evenly() -> None:
    parser_output, items = rf.fuel_log(500, empty_quantity=())
    claude = FakeClaude([])
    ai = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=FakeLedger())
    rule = {"evidence_id": "EV-1", "document_id": "DOC-1", "candidate_count": len(items), "items": items}
    out = avc.run(ai, settings=ai.settings, parser_output=parser_output, rule_result=rule, result=rule,
                  targets=rf.TARGETS, canonical_type_id=rf.TYPE, file_name="fuel-log.xlsx", org_id=ORG,
                  engagement_id="ENG-1", started=None)
    assert len(claude.calls) == 10
    quantity = {i["record_index"]: i["ai_check"] for i in out["items"] if i["field_name"] == "activity_quantity"}
    read_records = sorted(r for r, label in quantity.items() if label["state"] == "ai_silent")
    unread = {r: label for r, label in quantity.items() if label["state"] == "not_checked"}
    assert len(read_records) == 200 and len(unread) == 300  # 10 calls of 20 records
    assert all(label["reason"] == "check_limit" for label in unread.values())
    assert 1 in read_records and 500 in read_records  # the sample spans the log
    assert any(250 - 40 < r < 250 + 40 for r in read_records)  # and its middle
    assert out["ai_check_summary"]["records_checked"] == 200 and out["ai_check_summary"]["records_total"] == 500
    assert out["ai_check_summary"]["stopped"] == "check_limit"


def test_the_call_limit_is_a_setting() -> None:
    parser_output, items = rf.fuel_log(100, empty_quantity=())
    claude = FakeClaude([])
    ai = AiExtraction(settings=on(ai_agreement_check_max_calls=2), client_factory=lambda s: claude, ledger=FakeLedger())
    rule = {"evidence_id": "EV-1", "document_id": "DOC-1", "candidate_count": len(items), "items": items}
    avc.run(ai, settings=ai.settings, parser_output=parser_output, rule_result=rule, result=rule, targets=rf.TARGETS,
            canonical_type_id=rf.TYPE, file_name="fuel-log.xlsx", org_id=ORG, engagement_id="ENG-1", started=None)
    assert len(claude.calls) == 2


def test_the_stop_at_eighty_percent_of_the_cap_stops_a_log_midway() -> None:
    parser_output, items = rf.fuel_log(100, empty_quantity=())
    claude = FakeClaude([])  # each call costs 4,000 micro-USD
    ledger = FakeLedger(spent=CHECK_CAP - 5_000)  # room for two calls (the second ends over the line)
    ai = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=ledger)
    rule = {"evidence_id": "EV-1", "document_id": "DOC-1", "candidate_count": len(items), "items": items}
    out = avc.run(ai, settings=ai.settings, parser_output=parser_output, rule_result=rule, result=rule,
                  targets=rf.TARGETS, canonical_type_id=rf.TYPE, file_name="fuel-log.xlsx", org_id=ORG,
                  engagement_id="ENG-1", started=None)
    assert len(claude.calls) == 2
    reasons = {i["ai_check"].get("reason") for i in out["items"] if i["field_name"] == "activity_quantity"
               and avc.state_of(i) == "not_checked"}
    assert reasons == {"cap_reached"} and out["ai_check_summary"]["stopped"] == "cap_reached"


# --- the spend stop and failures never make a document partly read ---------------------------------------------------

class PlainTargets(TargetsWithGap):
    """The type's rule fields and no AI-only field: a bill with nothing missing makes no usual read."""

    def get_targets_for_canonical_type(self, canonical_type_id: str, include_optional: bool = True,
                                       include_deprecated: bool = False, include_ai_only: bool = False) -> list[dict]:
        return copy.deepcopy([*TARGETS, target("service_period_start", "Period start", "date"),
                              target("service_period_end", "Period end", "date")])


def _pipeline(extraction: AiExtraction, items: list[dict[str, Any]]) -> PipelineOrchestrationService:
    classified = {"status": "classified", "primary_canonical_type_id": TYPE, "candidate_matches": [],
                  "confidence": 0.9, "threshold": 0.5}
    return PipelineOrchestrationService(
        parser_service=FakeParserService(parsed()), classification_service=FakeClassificationService(classified),
        target_service=PlainTargets(), extraction_service=FakeExtractionService(result(*items)),
        pipeline_repository=InMemoryPipelineRunRepository(), clock=lambda: "2026-01-01T00:00:00+00:00",
        id_factory=lambda prefix, seed: f"{prefix}::{seed}", ai_extraction=extraction)


CLEAN = [candidate("account_number", "5521-8890"), candidate("supplier_name", "Meridian Power & Light"),
         candidate("activity_quantity", 12400, "kWh"), candidate("activity_unit", "kWh"),
         candidate("service_period_start", "2025-01-01"), candidate("service_period_end", "2025-01-31")]


def _plan(out: dict[str, Any], strip: bool) -> tuple[list[str], list[dict[str, Any]]]:
    items = copy.deepcopy(out["extraction_result"]["items"])
    if strip:
        for item in items:
            item.pop("ai_check", None)
    plan = plan_accept_all([{"document_id": "DOC-1", "evidence_id": "EV-1", "canonical_type_id": TYPE,
                             "items": items}], [], document_id="DOC-1", evidence_id="EV-1")
    return [str(c["candidate_id"]) for c in plan.accept], plan.skipped


def _partly(out: dict[str, Any]) -> bool:
    return partly_read.is_partly_read(out["pipeline_run"])


def test_the_cap_reached_before_the_first_call_on_a_clean_bill_is_not_checked_and_not_partly_read(tmp_path: Any) -> None:
    claude = FakeClaude([])
    extraction = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=FakeLedger(spent=CHECK_CAP))
    out = run_pipeline(_pipeline(extraction, copy.deepcopy(CLEAN)), tmp_path)
    labelled = out["extraction_result"]["items"]
    assert claude.calls == []
    assert {i["ai_check"]["state"] for i in labelled} == {"not_checked"}
    assert {i["ai_check"]["reason"] for i in labelled} == {"cap_reached"}
    assert not any("ai_read_in_part" in str(w) for w in out["pipeline_run"]["warnings"])
    assert _partly(out) is False and out["pipeline_run"]["status"] == "completed"
    accepted, skipped = _plan(out, strip=False)
    assert (accepted, skipped) == _plan(out, strip=True) and len(accepted) == 6  # Accept all is what it was


def test_the_same_on_a_bill_with_a_missing_allowed_field_keeps_todays_partly_read_mark(tmp_path: Any) -> None:
    """The usual read is untouched: at the full cap it still stops with ``ai_read_in_part``, as today."""

    claude = FakeClaude([])
    items = [candidate("account_number"), *CLEAN[1:]]
    extraction = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=FakeLedger(spent=FULL_CAP))
    out = run_pipeline(_pipeline(extraction, items), tmp_path)
    assert any(str(w).startswith("ai_read_in_part") for w in out["pipeline_run"]["warnings"])
    assert _partly(out) is True and claude.calls == []
    assert {i["ai_check"]["reason"] for i in out["extraction_result"]["items"] if "ai_check" in i} == {"cap_reached"}


def test_between_eighty_percent_and_the_cap_the_usual_read_goes_on_and_the_check_stops_quietly(tmp_path: Any) -> None:
    claude = FakeClaude([read("account_number", "5521-8890", "Account Number 5521-8890", "L2")])
    items = [candidate("account_number"), *CLEAN[1:]]
    extraction = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=FakeLedger(spent=CHECK_CAP + 10_000))
    out = run_pipeline(_pipeline(extraction, items), tmp_path)
    assert len(claude.calls) == 1  # the usual read filled the missing field; the check made no call
    account = item_of(out["extraction_result"], "account_number")
    assert account["validation_flags"] == ["ai_suggested"] and "ai_check" not in account  # an AI value is not labelled
    assert {i["ai_check"]["reason"] for i in out["extraction_result"]["items"] if "ai_check" in i} == {"cap_reached"}
    assert _partly(out) is False


def test_a_failed_check_call_marks_nothing_partly_read_and_blocks_nothing(tmp_path: Any) -> None:
    claude = FakeClaude([], fail_at=0)  # the clean bill: the only call is the check, and it fails
    extraction = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=FakeLedger())
    out = run_pipeline(_pipeline(extraction, copy.deepcopy(CLEAN)), tmp_path)
    assert {(i["ai_check"]["state"], i["ai_check"]["reason"]) for i in out["extraction_result"]["items"]} == {
        ("not_checked", "read_stopped")}
    assert _partly(out) is False and out["pipeline_run"]["status"] == "completed"
    assert not any(str(w).startswith(("ai_read_in_part", "ai_unavailable")) for w in out["pipeline_run"]["warnings"])
    assert _plan(out, strip=False) == _plan(out, strip=True)


def test_a_check_that_answers_unusably_marks_nothing_partly_read(tmp_path: Any) -> None:
    claude = FakeClaude([], outcome="refusal")
    extraction = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=FakeLedger())
    out = run_pipeline(_pipeline(extraction, copy.deepcopy(CLEAN)), tmp_path)
    assert _partly(out) is False and not any("ai_read_in_part" in str(w) for w in out["pipeline_run"]["warnings"])
    assert {avc.state_of(i) for i in out["extraction_result"]["items"]} == {"not_checked"}


def test_a_check_that_raises_leaves_the_document_as_without_it(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(avc, "labels_for", boom)
    out, _ = check(FakeClaude([]), copy.deepcopy(CLEAN))
    assert out == result(*CLEAN)  # unchanged: no state, no summary, no flag


def test_a_disagreement_never_blocks_accept_all_beyond_its_own_value(tmp_path: Any) -> None:
    claude = FakeClaude([read("activity_quantity", "13,100", "Total usage 13,100 kWh this period", "L7", "kWh")])
    extraction = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=FakeLedger())
    out = run_pipeline(_pipeline(extraction, copy.deepcopy(CLEAN)), tmp_path)
    labelled = {i["field_name"]: i for i in out["extraction_result"]["items"]}
    assert labelled["activity_quantity"]["ai_check"]["state"] == "disagree"
    assert labelled["activity_quantity"]["validation_flags"] == [AI_DISAGREES]
    assert labelled["account_number"]["ai_check"]["state"] == "ai_silent"
    assert _partly(out) is False


# --- a re-read re-runs the check --------------------------------------------------------------------------------------

def test_a_second_check_replaces_the_states_and_the_flag_the_first_raised() -> None:
    rule = result(candidate("activity_quantity", 12400, "kWh"))
    first = avc.apply(rule, {"candidate::EV-1::DOC-1::activity_quantity": {"v": 1, "state": "disagree", "kind": "value",
                                                                          "ai_value": 13100, "ai_unit": "kWh"}},
                      {"agree": 0}, {"candidate::EV-1::DOC-1::activity_quantity": {"source_reference": {"p": 1}}})
    (raised,) = first["items"]
    assert raised["validation_flags"] == [AI_DISAGREES] and raised["ai_alternative"]["value"] == 13100
    second = avc.apply(first, {"candidate::EV-1::DOC-1::activity_quantity": {"v": 1, "state": "agree"}}, {"agree": 1})
    (item,) = second["items"]
    assert item["ai_check"] == {"v": 1, "state": "agree"}
    assert item["validation_flags"] == [] and "ai_alternative" not in item  # replaced, never merged
    assert second["ai_check_summary"] == {"agree": 1}
    third = avc.apply(second, {}, {"agree": 0})  # a check that labels nothing leaves no old state behind
    assert "ai_check" not in third["items"][0]
    assert first["items"][0]["ai_check"]["state"] == "disagree"  # the input is never changed


def test_a_reread_pipeline_run_starts_from_a_fresh_result_and_labels_it_afresh(tmp_path: Any) -> None:
    answers = iter([[read("activity_quantity", "13,100", "Total usage 13,100 kWh this period", "L7", "kWh")],
                    [read("activity_quantity", "12,400", "Total usage 12,400 kWh this period", "L5", "kWh")]])

    class Two(FakeClaude):
        def structured(self, **kw: Any) -> Any:  # type: ignore[override]
            self.answers = [next(answers)]
            self.calls = []
            return super().structured(**kw)

    claude = Two()
    extraction = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=FakeLedger())
    first = run_pipeline(_pipeline(extraction, copy.deepcopy(CLEAN)), tmp_path)
    again = run_pipeline(_pipeline(extraction, copy.deepcopy(CLEAN)), tmp_path)
    assert item_of(first["extraction_result"], "activity_quantity")["ai_check"]["state"] == "disagree"
    quantity = item_of(again["extraction_result"], "activity_quantity")
    assert quantity["ai_check"]["state"] == "agree" and quantity["validation_flags"] == []


# --- the setting off: byte-identical -----------------------------------------------------------------------------------

def test_with_the_setting_off_the_pipeline_result_is_byte_identical_and_the_check_never_runs(
        tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the agreement check ran with the setting off")

    items = [candidate("account_number"), *CLEAN[1:]]
    answer = [read("account_number", "5521-8890", "Account Number 5521-8890", "L2")]
    monkeypatch.setattr(avc, "run", never)
    off = FakeClaude(answer)
    out_off = run_pipeline(_pipeline(
        AiExtraction(settings=settings(), client_factory=lambda s: off, ledger=FakeLedger()), copy.deepcopy(items)),
        tmp_path)
    assert settings().ai_agreement_check_enabled is False  # the default
    usual = FakeClaude(answer)  # what staging does today: the usual read only
    expected = AiExtraction(settings=settings(), client_factory=lambda s: usual, ledger=FakeLedger()).assist(
        parser_output=parsed(), extraction_result=result(*copy.deepcopy(items)), extraction_targets=TARGETS,
        canonical_type_id=TYPE, file_name="x", org_id=ORG, engagement_id="ENG-1")
    assert len(off.calls) == len(usual.calls) == 1
    assert json.dumps(out_off["extraction_result"]["items"], sort_keys=True) == \
        json.dumps(expected.result["items"], sort_keys=True)
    dumped = json.dumps(out_off, sort_keys=True, default=str)
    assert "ai_check" not in dumped and "ai_check_summary" not in dumped
    assert set(out_off["extraction_result"]) == set(result()) | {"number_convention"}


def test_the_check_needs_the_usual_ai_gate_too(tmp_path: Any) -> None:
    claude = FakeClaude([])
    extraction = AiExtraction(settings=on(ai_suggestions_enabled=False), client_factory=lambda s: claude,
                              ledger=FakeLedger())
    out = run_pipeline(_pipeline(extraction, copy.deepcopy(CLEAN)), tmp_path)
    assert claude.calls == [] and "ai_check" not in json.dumps(out, default=str)


def test_the_default_is_off_and_the_switch_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings(environment="test", git_sha="t", ALLOWED_ORIGINS="https://a.test").ai_agreement_check_enabled is False  # type: ignore[call-arg]
    monkeypatch.setenv("AI_AGREEMENT_CHECK_ENABLED", "true")
    config.get_settings.cache_clear()
    try:
        assert avc.enabled() is True
    finally:
        monkeypatch.delenv("AI_AGREEMENT_CHECK_ENABLED")
        config.get_settings.cache_clear()
    assert avc.enabled() is False


def test_an_unreadable_value_for_the_switch_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings(environment="test", git_sha="t", ALLOWED_ORIGINS="https://a.test",  # type: ignore[call-arg]
                    AI_AGREEMENT_CHECK_ENABLED="maybe").ai_agreement_check_enabled is False


# --- nothing in the customer's words names a vendor or a model --------------------------------------------------------

VENDORS = ("claude", "anthropic", "sonnet", "opus", "haiku", "bedrock", "openai")


def test_no_state_summary_or_log_line_names_a_vendor_or_model(tmp_path: Any, caplog: pytest.LogCaptureFixture) -> None:
    claude = FakeClaude([read("activity_quantity", "13,100", "Total usage 13,100 kWh this period", "L7", "kWh")])
    extraction = AiExtraction(settings=on(), client_factory=lambda s: claude, ledger=FakeLedger())
    with caplog.at_level("INFO"):
        out = run_pipeline(_pipeline(extraction, copy.deepcopy(CLEAN)), tmp_path)
    text = json.dumps([[i.get("ai_check"), i.get("ai_alternative")] for i in out["extraction_result"]["items"]]
                      + [out["extraction_result"]["ai_check_summary"]], default=str).lower()
    logged = " ".join(r.getMessage() for r in caplog.records if "value check" in r.getMessage()).lower()
    assert logged and not any(v in text + logged for v in VENDORS)
    assert "march-bill" not in logged and "12,400" not in logged  # counts and codes only
    assert any("agree=" in r.getMessage() for r in caplog.records)
