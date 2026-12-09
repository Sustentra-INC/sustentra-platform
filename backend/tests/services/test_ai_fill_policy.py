"""Where Sustentra's AI may fill a field the rules left empty, per document type and shape (reference-data
``ai_fill_policy.json``). A fake AI client and a fake ledger: no network, no paid call, no database.

The rule only narrows what is offered. A suggestion is pending until a person accepts it, so no calculated number
moves (the recalculation tests below)."""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from backend.app.reference import ai_fill_policy_loader as loader
from backend.app.reference.ai_fill_policy_loader import AiFillPolicyError
from backend.app.services import ai_fill_policy
from backend.app.services.ai_extraction import AI_SUGGESTED, AiExtraction, AssistOutcome
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.reviewed_evidence import effective_decision
from backend.tests.services.test_ai_extraction import ORG, FakeClaude, settings, target
from backend.tests.services.test_ai_record_fill import TARGETS, alias_of, fuel_log, item, reading
from backend.tests.services.test_ai_routing import FakeLedger
from backend.tests.services.test_engagement_recalculation_service import (
    FakeStore,
    _by_key,
    _engagement,
    _gas,
    _own,
    _service,
)

HEADER_FIELDS = ["supplier_name", "merchant_or_supplier", "service_provider", "account_number", "facility_name",
                 "service_address", "statement_date"]
ROW_FIELDS = ["activity_quantity", "activity_unit", "fuel_type", "transaction_date", "vehicle_or_equipment_id",
              "refrigerant_added", "heat_content", "vehicle_type", "meter_number", "service_period_start"]


# --- the table ---------------------------------------------------------------------------------------------------

def _rule(type_id: str, multi: bool) -> loader.ShapeRule:
    found = ai_fill_policy.shape_rule(type_id, multi)
    assert found is not None
    return found


def test_the_shipped_table_says_where_it_comes_from() -> None:
    policy = loader.default_policy()
    assert policy.source == "AI-T1 run 8 Dec 2026, 72 fictional documents"
    assert set(policy.types) == {"CT-S2-ELEC", "CT-S2-THERMAL", "CT-S1-FUELQTY", "CT-S1-MOBFUEL", "CT-S1-REFRSVC"}


@pytest.mark.parametrize("type_id,multi", [("CT-S2-ELEC", False), ("CT-S2-ELEC", True), ("CT-S2-THERMAL", False),
                                           ("CT-S2-THERMAL", True), ("CT-S1-FUELQTY", False)])
def test_a_bill_may_be_filled_in_any_targeted_field(type_id: str, multi: bool) -> None:
    rule = _rule(type_id, multi)
    assert rule.everything and all(rule.allows(f) for f in [*HEADER_FIELDS, *ROW_FIELDS])


@pytest.mark.parametrize("type_id,multi", [("CT-S1-FUELQTY", True), ("CT-S1-MOBFUEL", False), ("CT-S1-MOBFUEL", True),
                                           ("CT-S1-REFRSVC", False), ("CT-S1-REFRSVC", True)])
def test_a_log_may_be_filled_in_its_header_fields_only(type_id: str, multi: bool) -> None:
    rule = _rule(type_id, multi)
    assert not rule.everything
    assert all(rule.allows(f) for f in HEADER_FIELDS)
    assert not any(rule.allows(f) for f in ROW_FIELDS)


def test_an_unlisted_type_is_not_narrowed_and_is_logged_once_per_run(caplog: pytest.LogCaptureFixture) -> None:
    assert ai_fill_policy.shape_rule("CT-GHG-WORKBOOK", False) is None
    with caplog.at_level(logging.INFO, logger="backend.app.services.ai_fill_policy"):
        rule = ai_fill_policy.rule_for_run("CT-GHG-WORKBOOK", True)
    assert rule.everything and rule.allows("activity_quantity")
    assert len([r for r in caplog.records if "CT-GHG-WORKBOOK" in r.getMessage()]) == 1


# --- a malformed table is refused --------------------------------------------------------------------------------

def _good() -> dict[str, Any]:
    return json.loads(loader.default_path().read_text())


def _broken(mutate: Any) -> dict[str, Any]:
    data = _good()
    mutate(data)
    return data


@pytest.mark.parametrize("data,words", [
    (["not", "an", "object"], "top level"),
    (_broken(lambda d: d.pop("source")), "source"),
    (_broken(lambda d: d.update(source="  ")), "source"),
    (_broken(lambda d: d.pop("version")), "version"),
    (_broken(lambda d: d.update(extra=1)), "unknown keys"),
    (_broken(lambda d: d.update(families={})), "families"),
    (_broken(lambda d: d["families"].update(account=["supplier_name"])), "is in families"),
    (_broken(lambda d: d["types"].update({"ELEC": {"single": "all", "multi": "all"}})), "canonical type id"),
    (_broken(lambda d: d["types"].update({"CT-NOT-A-TYPE": {"single": "all", "multi": "all"}})), "extraction config"),
    (_broken(lambda d: d["types"]["CT-S2-ELEC"].pop("multi")), "single"),
    (_broken(lambda d: d["types"]["CT-S2-ELEC"].update(multi="everything")), "all"),
    (_broken(lambda d: d["types"]["CT-S2-ELEC"].update(multi=[])), "non-empty"),
    (_broken(lambda d: d["types"]["CT-S2-ELEC"].update(multi=["nope"])), "unknown families"),
    (_broken(lambda d: d.update(types={})), "types"),
])
def test_a_malformed_table_is_refused_with_a_clear_error(data: Any, words: str) -> None:
    known = frozenset(_good()["types"]) | {"ELEC"}
    with pytest.raises(AiFillPolicyError, match=words):
        loader.parse(data, known - {"CT-NOT-A-TYPE"})


def test_a_malformed_file_fails_to_load_and_so_fails_the_app_at_startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bad = tmp_path / "ai_fill_policy.json"
    bad.write_text("{ not json")
    with pytest.raises(AiFillPolicyError, match="not JSON"):
        loader.load(bad)
    with pytest.raises(AiFillPolicyError, match="could not be read"):
        loader.load(tmp_path / "missing.json")
    from backend.app import main

    def refuse() -> None:
        raise AiFillPolicyError("ai_fill_policy.json is not valid: test")

    monkeypatch.setattr(main, "default_ai_fill_policy", refuse)
    with pytest.raises(AiFillPolicyError):
        main.create_app()


# --- the rule in the reads ---------------------------------------------------------------------------------------

def run(type_id: str, claude: FakeClaude | None, parser_output: dict[str, Any], items: list[dict[str, Any]], *,
        targets: list[dict[str, Any]] = TARGETS, grandfather: ai_fill_policy.Grandfather = ai_fill_policy.NONE,
        ) -> tuple[AssistOutcome, FakeLedger]:
    ledger = FakeLedger()
    service = AiExtraction(settings=settings(), client_factory=lambda s: claude, ledger=ledger)
    outcome = service.assist(
        parser_output=parser_output, extraction_result={"evidence_id": "EV-1", "document_id": "DOC-1",
                                                        "candidate_count": len(items), "items": copy.deepcopy(items)},
        extraction_targets=targets, canonical_type_id=type_id, file_name="log.xlsx", org_id=ORG,
        engagement_id="ENG-1", grandfather=grandfather)
    return outcome, ledger


def quantity(parser_output: dict[str, Any], record: int) -> dict[str, str]:
    value = f"{100 + record}.5"
    return reading(f"R{record}", "activity_quantity", value, f"Diesel | {value}", alias_of(parser_output, record + 1), "gal")


def test_a_header_field_on_a_log_is_asked_and_a_row_value_is_not() -> None:
    parser_output, items = fuel_log()  # quantities empty on records 3, 7, 11; every account number empty
    claude = FakeClaude([])
    run("CT-S1-MOBFUEL", claude, parser_output, items)
    content = claude.calls[0]["content"]
    assert "Record R3. Fields to read: account_number" in content and "activity_quantity" not in content
    assert set(claude.calls[0]["output_type"].model_fields["readings"].annotation.__args__[0]
               .model_fields["field_name"].annotation.__args__) == {"account_number"}


def test_a_row_value_the_ai_returns_anyway_is_never_kept_on_a_log() -> None:
    """The reply schema lets only the asked fields through, so a quantity can not come back at all."""

    parser_output, items = fuel_log()
    claude = FakeClaude([quantity(parser_output, 3)])
    outcome, _ = run("CT-S1-MOBFUEL", claude, parser_output, items)
    assert outcome.suggested == 0 and not any(
        i["field_name"] == "activity_quantity" and i["normalized_value"] is not None and i["record_index"] == 3
        for i in outcome.result["items"])


def test_hand_checked_a_log_record_missing_a_quantity_and_a_supplier_asks_for_the_supplier_only() -> None:
    parser_output, items = fuel_log(3, empty_quantity=(2,))
    items = [i for i in items if i["field_name"] != "account_number"]  # every account read
    items += [item("account_number", r, f"ACC-{r}", f"xlsx-Fuel Log-B{r + 1}") for r in (1, 2, 3)]
    items.append(item("merchant_or_supplier", 2))  # record 2: the supplier is empty too
    targets = [*TARGETS, target("merchant_or_supplier", "Supplier")]
    supplier = reading("R2", "merchant_or_supplier", "tank 2", "102.5 | tank 2", alias_of(parser_output, 3))
    claude = FakeClaude([supplier])
    outcome, ledger = run("CT-S1-MOBFUEL", claude, parser_output, items, targets=targets)
    assert len(claude.calls) == 1 and len(ledger.rows) == 1
    asks = [line for line in claude.calls[0]["content"].splitlines() if line.startswith("Record R")]
    assert asks == ["Record R2. Fields to read: merchant_or_supplier"]  # exactly one ask, for the supplier
    found = {(i["record_index"], i["field_name"]): i for i in outcome.result["items"]}
    assert AI_SUGGESTED in found[(2, "merchant_or_supplier")]["validation_flags"]
    quantity_2 = found[(2, "activity_quantity")]
    assert quantity_2["normalized_value"] is None and "field_not_found" in quantity_2["validation_flags"]
    assert outcome.suggested == 1


def test_a_log_whose_only_blanks_are_row_values_makes_no_call() -> None:
    parser_output, items = fuel_log(3, empty_quantity=(2,))
    items = [i for i in items if i["field_name"] != "account_number"]
    items += [item("account_number", r, f"ACC-{r}", f"xlsx-Fuel Log-B{r + 1}") for r in (1, 2, 3)]
    claude = FakeClaude([quantity(parser_output, 2)])
    outcome, ledger = run("CT-S1-MOBFUEL", claude, parser_output, items)
    assert claude.calls == [] and ledger.rows == [] and outcome.suggested == 0


def test_a_utility_bundle_counts_as_a_bill_and_a_generator_log_does_not() -> None:
    """Several records of CT-S2-ELEC (a bundle) are filled in row values like a bill; several records of CT-S1-FUELQTY
    (a generator log) are not."""

    parser_output, items = fuel_log(3, empty_quantity=(2,))
    items = [i for i in items if i["field_name"] != "account_number"]
    items += [item("account_number", r, f"ACC-{r}", f"xlsx-Fuel Log-B{r + 1}") for r in (1, 2, 3)]
    bundle = FakeClaude([quantity(parser_output, 2)])
    outcome, _ = run("CT-S2-ELEC", bundle, parser_output, items)
    filled = {(i["record_index"], i["field_name"]): i for i in outcome.result["items"]}
    assert filled[(2, "activity_quantity")]["normalized_value"] == 102.5 and outcome.suggested == 1
    assert AI_SUGGESTED in filled[(2, "activity_quantity")]["validation_flags"]  # pending until a person accepts it
    log = FakeClaude([quantity(parser_output, 2)])
    outcome, _ = run("CT-S1-FUELQTY", log, parser_output, items)
    assert log.calls == [] and outcome.suggested == 0


def test_a_single_bill_of_a_listed_type_is_asked_for_its_missing_meter_and_quantity() -> None:
    from backend.tests.services import test_ai_extraction as base

    for type_id in ("CT-S2-ELEC", "CT-S2-THERMAL", "CT-S1-FUELQTY"):
        claude = base.FakeClaude([base.read("account_number", "5521-8890", "Account Number 5521-8890", "L2"),
                                  base.read("meter_number", "MTR-4471", "Meter Number MTR-4471", "L4")])
        service = AiExtraction(settings=settings(), client_factory=lambda s, c=claude: c, ledger=FakeLedger())
        outcome = service.assist(
            parser_output=base.parsed(), extraction_result=base.result(base.candidate("account_number")),
            extraction_targets=base.TARGETS, canonical_type_id=type_id, file_name="bill.pdf", org_id=ORG,
            engagement_id="ENG-1", gap_targets=lambda: [base.METER])
        names = {i["field_name"] for i in outcome.result["items"] if AI_SUGGESTED in i["validation_flags"]}
        assert names == {"account_number", "meter_number"}, type_id


def test_a_single_document_of_a_log_type_is_filled_in_its_header_only() -> None:
    from backend.tests.services import test_ai_extraction as base

    claude = base.FakeClaude([base.read("account_number", "5521-8890", "Account Number 5521-8890", "L2")])
    service = AiExtraction(settings=settings(), client_factory=lambda s: claude, ledger=FakeLedger())
    outcome = service.assist(
        parser_output=base.parsed(), extraction_result=base.result(base.candidate("account_number"),
                                                                  base.candidate("activity_quantity")),
        extraction_targets=base.TARGETS, canonical_type_id="CT-S1-MOBFUEL", file_name="receipt.pdf", org_id=ORG,
        engagement_id="ENG-1", gap_targets=lambda: [base.METER])
    asked = claude.calls[0]["system"]
    assert "- account_number:" in asked and "activity_quantity" not in asked and "meter_number" not in asked
    assert outcome.suggested == 1


def test_an_unlisted_type_behaves_exactly_as_today(caplog: pytest.LogCaptureFixture) -> None:
    parser_output, items = fuel_log()
    claude = FakeClaude([quantity(parser_output, r) for r in (3, 7, 11)])
    with caplog.at_level(logging.INFO, logger="backend.app.services.ai_fill_policy"):
        outcome, ledger = run("CT-GHG-WORKBOOK", claude, parser_output, items)
    filled = {(i["record_index"], i["field_name"]): i for i in outcome.result["items"]}
    for record in (3, 7, 11):
        assert filled[(record, "activity_quantity")]["normalized_value"] == 100 + record + 0.5
        assert AI_SUGGESTED in filled[(record, "activity_quantity")]["validation_flags"]
    assert "Record R3. Fields to read: activity_quantity, account_number" in claude.calls[0]["content"]
    assert outcome.suggested == 3 and len(ledger.rows) == 1
    assert len([r for r in caplog.records if "CT-GHG-WORKBOOK" in r.getMessage()]) == 1


def test_an_unlisted_type_with_the_table_removed_gives_the_same_result() -> None:
    """The result for an unlisted type equals the result with no table at all."""

    parser_output, items = fuel_log()
    first, _ = run("CT-GHG-WORKBOOK", FakeClaude([quantity(parser_output, r) for r in (3, 7, 11)]), parser_output, items)
    second, _ = run("CT-GHG-WORKBOOK", FakeClaude([quantity(parser_output, r) for r in (3, 7, 11)]), parser_output, items,
                    grandfather=ai_fill_policy.UNREADABLE)
    assert first.result == second.result


# --- a re-read keeps offering what a person accepted ---------------------------------------------------------------

def _decision(decision: str, record: int, field: str, value: Any, flags: list[str], key: str | None = None) -> dict[str, Any]:
    snapshot = {"candidate_id": f"candidate::EV-1::DOC-1::{field}::r{record}", "field_name": field,
                "normalized_value": value, "unit": "gal", "record_index": record, "record_key": key or f"r{record}",
                "validation_flags": flags}
    return {"review_decision_id": f"D-{decision}-{record}", "candidate_id": snapshot["candidate_id"],
            "document_id": "DOC-1", "field_name": field, "decision": decision, "candidate_snapshot": snapshot}


def test_the_re_read_keeps_the_accepted_suggestion() -> None:
    """Record 7's quantity was suggested by Sustentra's AI and accepted. After the rule, the re-read still asks for it,
    offers the same value, and the person's accept still applies to it (an accept needs the value unchanged)."""

    accepted = _decision("accepted", 7, "activity_quantity", 107.5, [AI_SUGGESTED])
    grandfather = ai_fill_policy.grandfathered([accepted])
    parser_output, items = fuel_log()
    items = [i for i in items if i["field_name"] != "account_number"]  # nothing else is missing
    items += [item("account_number", r, f"ACC-{r}", f"xlsx-Fuel Log-B{r + 1}") for r in range(1, 13)]
    # without the grandfather clause the rule offers none of the three quantities (no call)
    nothing = FakeClaude([quantity(parser_output, 7)])
    outcome, _ = run("CT-S1-MOBFUEL", nothing, parser_output, items)
    assert nothing.calls == [] and outcome.suggested == 0
    # with it, only record 7's quantity is asked, and it is offered again
    claude = FakeClaude([quantity(parser_output, 7)])
    outcome, _ = run("CT-S1-MOBFUEL", claude, parser_output, items, grandfather=grandfather)
    asks = [line for line in claude.calls[0]["content"].splitlines() if line.startswith("Record R")]
    assert asks == ["Record R7. Fields to read: activity_quantity"]
    found = {(i["record_index"], i["field_name"]): i for i in outcome.result["items"]}
    again = found[(7, "activity_quantity")]
    assert again["normalized_value"] == 107.5 and AI_SUGGESTED in again["validation_flags"] and outcome.suggested == 1
    assert found[(3, "activity_quantity")]["normalized_value"] is None  # the other blanks stay blank
    assert effective_decision(again, accepted).applies  # the accepted value is not voided


def test_the_accept_would_be_voided_without_the_grandfather_clause() -> None:
    """The reason for the clause: an empty candidate does not match an accepted value."""

    accepted = _decision("accepted", 7, "activity_quantity", 107.5, [AI_SUGGESTED])
    empty = item("activity_quantity", 7)
    assert not effective_decision(empty, accepted).applies


@pytest.mark.parametrize("decisions,kept", [
    ([_decision("accepted", 7, "activity_quantity", 1.0, [AI_SUGGESTED])], True),
    ([_decision("edited", 7, "activity_quantity", 1.0, [AI_SUGGESTED])], True),
    ([_decision("accepted", 7, "activity_quantity", 1.0, [])], False),  # a rule value, not an AI suggestion
    ([_decision("rejected", 7, "activity_quantity", 1.0, [AI_SUGGESTED])], False),
    ([_decision("accepted", 7, "activity_quantity", 1.0, [AI_SUGGESTED]),
      _decision("rejected", 7, "activity_quantity", 1.0, [AI_SUGGESTED])], False),  # the latest decision wins
])
def test_only_a_latest_accept_or_edit_of_an_ai_suggestion_is_kept(decisions: list[dict[str, Any]], kept: bool) -> None:
    assert ai_fill_policy.grandfathered(decisions).has("activity_quantity", "r7", 7) is kept


def test_a_renumbered_record_is_matched_by_its_key_and_another_field_is_not_kept() -> None:
    grandfather = ai_fill_policy.grandfathered([
        _decision("accepted", 7, "activity_quantity", 1.0, [AI_SUGGESTED], key="r7::GEN-7::2025-01-08")])
    assert grandfather.has("activity_quantity", "r9::GEN-7::2025-01-08", 9)  # same record, new number
    assert not grandfather.has("activity_quantity", "r7::GEN-8::2025-01-08", 7)  # another record
    assert not grandfather.has("fuel_type", "r7::GEN-7::2025-01-08", 7)  # another field


def test_the_carry_over_falls_back_to_the_record_number_when_a_side_has_no_usable_key() -> None:
    keyed = ai_fill_policy.grandfathered([
        _decision("accepted", 7, "activity_quantity", 1.0, [AI_SUGGESTED], key="r7::GEN-7::2025-01-08")])
    assert keyed.has("activity_quantity", None, 7)  # the re-read's record has no key
    assert keyed.has("activity_quantity", "r7", 7)  # only an r7-style key
    assert not keyed.has("activity_quantity", None, 8)
    bare = ai_fill_policy.grandfathered([_decision("accepted", 7, "activity_quantity", 1.0, [AI_SUGGESTED], key="r7")])
    assert bare.has("activity_quantity", "r7::GEN-7::2025-01-08", 7)  # the decision had only r7
    assert bare.has("activity_quantity", None, 7) and not bare.has("activity_quantity", None, 9)


def test_a_re_read_with_no_record_keys_still_asks_again_for_the_accepted_quantity() -> None:
    accepted = _decision("accepted", 7, "activity_quantity", 107.5, [AI_SUGGESTED], key="r7::GEN-7::2025-01-08")
    grandfather = ai_fill_policy.grandfathered([accepted])
    parser_output, items = fuel_log()
    items = [i for i in items if i["field_name"] != "account_number"]
    items += [item("account_number", r, f"ACC-{r}", f"xlsx-Fuel Log-B{r + 1}") for r in range(1, 13)]
    for entry in items:  # this read made no record keys
        entry.pop("record_key", None)
        entry["source_reference"].pop("record_key", None)
    claude = FakeClaude([quantity(parser_output, 7)])
    outcome, _ = run("CT-S1-MOBFUEL", claude, parser_output, items, grandfather=grandfather)
    asks = [line for line in claude.calls[0]["content"].splitlines() if line.startswith("Record R")]
    assert asks == ["Record R7. Fields to read: activity_quantity"] and outcome.suggested == 1


class _Reviews:
    def __init__(self, decisions: list[dict[str, Any]] | None, fail: bool = False) -> None:
        self.decisions, self.fail = decisions or [], fail

    def list_by_document(self, document_id: str) -> list[dict[str, Any]]:
        if self.fail:
            raise RuntimeError("database down")
        return self.decisions


def _pipeline(reviews: _Reviews) -> PipelineOrchestrationService:
    service = PipelineOrchestrationService.__new__(PipelineOrchestrationService)
    service._review_service = reviews  # type: ignore[assignment]
    return service


def test_the_pipeline_reads_the_documents_decisions_and_an_unreadable_lookup_narrows_nothing() -> None:
    accepted = _decision("accepted", 7, "activity_quantity", 107.5, [AI_SUGGESTED])
    assert _pipeline(_Reviews([accepted]))._grandfathered("DOC-1").has("activity_quantity", "r7", 7)
    assert _pipeline(_Reviews([]))._grandfathered("DOC-1") == ai_fill_policy.NONE
    broken = _pipeline(_Reviews(None, fail=True))._grandfathered("DOC-1")
    assert broken.everything and broken.has("anything", None, None)  # never void an accepted value on a failed lookup


# --- no calculated number moves ------------------------------------------------------------------------------------

def _log_store(record_2: str) -> FakeStore:
    """A two-record log. Record 1 (1,000 MMBtu) is reviewed. Record 2's quantity (2,000) is: ``"suggested"`` an AI
    suggestion nobody has accepted (what is offered today), or ``"not_offered"`` left empty (what the rule does)."""

    store = FakeStore()
    store.add_document("LOG", "CT-S1-FUELQTY", [_gas(1000), _gas(2000)])
    for entry in store.results["LOG"][0]["items"]:
        if entry["record_index"] == 2 and entry["field_name"] == "activity_quantity":
            if record_2 == "suggested":
                entry["validation_flags"] = [AI_SUGGESTED]
            else:
                entry.update(normalized_value=None, unit=None, validation_flags=["field_not_found"])
    store.reviews["LOG"] = [r for r in store.reviews["LOG"]
                            if not r["candidate_id"].endswith("2:activity_quantity")]  # nobody decided it
    return store


def _numbers(result: dict[str, Any]) -> Any:
    keep = {k: result[k] for k in ("categories", "comparisons", "documents_reviewed") if k in result}
    return json.loads(json.dumps(keep, sort_keys=True, default=str))


def test_hand_checked_a_pending_suggestion_on_a_log_row_that_is_no_longer_offered_leaves_the_total_unchanged() -> None:
    today = _service(_log_store("suggested")).recalculate(_engagement(), _own)
    ruled = _service(_log_store("not_offered")).recalculate(_engagement(), _own)
    expected_t = 1000 * 53.06 / 1000  # record 1 only: 53.06 t CO2, record 2's 2,000 MMBtu never counted
    for result in (today, ruled):
        line = result["categories"]["stationary_combustion"]["lines"][0]
        assert line["mass_t"]["CO2"] == pytest.approx(expected_t)
    assert _numbers(today) == _numbers(ruled)
    assert _by_key(today)["scope1_total"] == _by_key(ruled)["scope1_total"]


@pytest.mark.parametrize("first,second", [(1000, 2000), (1.5, 99999), (250.25, 3)])
def test_the_recalculation_is_identical_with_and_without_the_rule_on_fixtures(first: float, second: float) -> None:
    def store(record_2: str) -> FakeStore:
        built = FakeStore()
        built.add_document("LOG", "CT-S1-FUELQTY", [_gas(first), _gas(second)])
        built.add_document("OK", "CT-S1-FUELQTY", [_gas(500)])
        for entry in built.results["LOG"][0]["items"]:
            if entry["record_index"] == 2 and entry["field_name"] == "activity_quantity":
                if record_2 == "suggested":
                    entry["validation_flags"] = [AI_SUGGESTED]
                else:
                    entry.update(normalized_value=None, unit=None, validation_flags=["field_not_found"])
        built.reviews["LOG"] = [r for r in built.reviews["LOG"] if not r["candidate_id"].endswith("2:activity_quantity")]
        return built

    without_rule = _service(store("suggested")).recalculate(_engagement(), _own)
    with_rule = _service(store("not_offered")).recalculate(_engagement(), _own)
    assert _numbers(with_rule) == _numbers(without_rule)


def test_an_accepted_suggestion_still_counts_after_the_re_read_re_offers_it() -> None:
    """Accepted, then re-read under the rule: the value is back as a suggestion, the accept applies, the number is the
    same as before the re-read."""

    store = FakeStore()
    store.add_document("LOG", "CT-S1-FUELQTY", [_gas(1000), _gas(2000)])
    before = _service(store).recalculate(_engagement(), _own)
    for entry in store.results["LOG"][0]["items"]:
        if entry["record_index"] == 2 and entry["field_name"] == "activity_quantity":
            entry["validation_flags"] = [AI_SUGGESTED]  # re-offered by the AI with the same value
    after = _service(store).recalculate(_engagement(), _own)
    assert _numbers(after) == _numbers(before)
    assert after["categories"]["stationary_combustion"]["lines"][0]["mass_t"]["CO2"] == pytest.approx(
        (1000 + 2000) * 53.06 / 1000)
