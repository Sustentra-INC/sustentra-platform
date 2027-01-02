"""AI-first extraction: the review of PR 611 (double counts, records that move, facility and meter holds, units checked
against the page, the rules' highlight kept, a later part of another kind, the hold seen as partly read).

Fake AI replies only (several adapted from the reviewer's adversarial probes): no network, no paid call. Fictional data."""

from __future__ import annotations

import copy
from typing import Any

from backend.app.services import ai_first_extraction as af
from backend.app.services import partly_read
from backend.app.services import review_bulk_service as bulk
from backend.app.services.ai_extraction import AI_DISAGREES, AiExtraction, AssistOutcome
from backend.app.services.ai_locator import row_lines
from backend.app.services.extraction_service import ExtractionService
from backend.tests.services.test_ai_first_extraction import (
    ELEC,
    ELEC_BILL,
    GAS,
    ORG,
    THERMS,
    FakeAI,
    FakeLedger,
    aliases,
    by,
    elec_reply,
    gas_reply,
    gas_statement,
    rd,
    run,
    settings,
    targets,
)


def plan(result: dict[str, Any], *, include_flagged: bool = False, canonical: str = GAS) -> bulk.Plan:
    return bulk.plan_accept_all([{**result, "canonical_type_id": canonical}], [], document_id="DOC-1",
                                evidence_id="EV-1", include_flagged=include_flagged)


def accepted_quantity_total(result: dict[str, Any], **kw: Any) -> float:
    return sum(float(c["normalized_value"]) for c in plan(result, **kw).accept if c["field_name"] == "activity_quantity")


def quantities(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [i for i in result["items"] if i["field_name"] == "activity_quantity" and i["normalized_value"] is not None]


# --- B1: never two records for the same usage that Accept all would both take ---------------------------------------

def test_period_end_read_as_next_months_start_still_pairs_by_start() -> None:
    rows = gas_statement()
    reply = gas_reply(rows)
    at = aliases(rows)
    for i, record in enumerate(reply["records"][:11]):
        nxt = f"{i + 2:02d}/01/2025"
        record["readings"][1] = rd("service_period_end", nxt, nxt, at[nxt])
    outcome, _ = run(GAS, rows, FakeAI(reply))
    result = outcome.outcome.result
    assert result["record_count"] == 12 and len(quantities(result)) == 12
    assert sum(float(q["normalized_value"]) for q in quantities(result)) == sum(THERMS) / 10
    end = by(result["items"], "service_period_end")[1]
    assert AI_DISAGREES in end["validation_flags"]  # the end date is a person's call; the record is one record


def test_unpaired_overlapping_records_are_possible_double_counts_never_in_bulk() -> None:
    rows = gas_statement()
    reply = gas_reply(rows)
    for i, record in enumerate(reply["records"]):  # periods a day off at both ends, quotes not on the page
        start, end = f"{i + 1:02d}/02/2025", f"{i + 2 if i < 11 else 1:02d}/01/{2025 if i < 11 else 2026}"
        record["readings"][0] = rd("service_period_start", start, f"from {start}", "L999")
        record["readings"][1] = rd("service_period_end", end, f"to {end}", "L999")
        record["readings"][2] = rd("activity_quantity", f"{THERMS[i]:,}", f"used {THERMS[i]:,} therms", "L999",
                                   "therm")
    outcome, _ = run(GAS, rows, FakeAI(reply))
    result = outcome.outcome.result
    assert result["record_count"] == 24  # neither side's records pair
    assert all(af.POSSIBLE_DOUBLE_COUNT in q["validation_flags"] for q in quantities(result))
    assert accepted_quantity_total(result) == 0
    assert accepted_quantity_total(result, include_flagged=True) == 0  # never in bulk, flagged values included or not


def test_ai_duplicate_of_a_record_on_the_same_cell_is_a_possible_double_count() -> None:
    rows = gas_statement() + [(1, "Meter 55-AB")]
    reply = gas_reply(rows)
    duplicate = copy.deepcopy(reply["records"][0])
    duplicate["readings"].append(rd("meter_number", "55-AB", "Meter 55-AB", aliases(rows)["Meter 55-AB"]))
    reply["records"].append(duplicate)
    outcome, _ = run(GAS, rows, FakeAI(reply))
    january = [q for q in quantities(outcome.outcome.result) if q["raw_value"] == "1,840"]
    assert len(january) == 2
    assert sum(af.POSSIBLE_DOUBLE_COUNT in q["validation_flags"] for q in january) == 1
    assert accepted_quantity_total(outcome.outcome.result, include_flagged=True) == sum(THERMS) / 10


def test_rules_only_values_are_never_accepted_in_bulk() -> None:
    rows = gas_statement()
    outcome, _ = run(GAS, rows, FakeAI(gas_reply(rows, months=range(11))))
    december = next(q for q in quantities(outcome.outcome.result) if q["raw_value"] == "1,760")
    assert af.AI_DID_NOT_READ in december["validation_flags"]
    ids = {c["candidate_id"] for c in plan(outcome.outcome.result, include_flagged=True).accept}
    assert december["candidate_id"] not in ids


# --- B2: the rules' items that are no target field follow their record --------------------------------------------

def _e7() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    from backend.tests.services.test_stationary_combustion_extractor import _measured_output
    from backend.tests.services.test_two_quantities_on_a_bill import HEAD, USAGE, _row

    last_year = "Last year Feb 1, 2024 to Feb 29, 2024 you used 990 CCF"
    output = _measured_output(HEAD + USAGE + _row("Billed Therms", "1,037") + [(last_year, 0.077, 0.45, 0.5, 0.013)])
    output.setdefault("document_id", "DOC-1")
    rule_result = ExtractionService().extract({"parser_output": output, "extraction_targets": targets(GAS),
                                               "evidence_id": "EV-1"})
    at = {line.text: line.alias for line in row_lines(output)}
    period = "Jan 1, 2025 to Jan 31, 2025"
    reply = {"document_kind": "natural_gas_bill", "kind_quote": "Natural Gas Statement",
             "kind_line": at["Natural Gas Statement"], "document_values": [], "records": [
                 {"readings": [rd("service_period_start", "Jan 1, 2025", period, at[period]),
                               rd("service_period_end", "Jan 31, 2025", period, at[period]),
                               rd("activity_quantity", "1,000", "1,000 CCF", at["1,000 CCF"], "ccf")]},
                 {"readings": [rd("service_period_start", "Feb 1, 2024", last_year, at[last_year]),
                               rd("service_period_end", "Feb 29, 2024", last_year, at[last_year]),
                               rd("activity_quantity", "990", last_year, at[last_year], "ccf")]}]}
    return output, rule_result, reply


def _run_on(output: dict[str, Any], rule_result: dict[str, Any], reply: dict[str, Any]) -> af.AiFirstOutcome:
    extraction = AiExtraction(settings=settings(), client_factory=lambda s: FakeAI(reply), ledger=FakeLedger())
    return af.AiFirstExtraction(extraction).run(
        parser_output=output, rule_result=rule_result, targets=targets(GAS), canonical_type_id=GAS,
        file_name="bill.pdf", org_id=ORG, engagement_id="ENG-1", started=None, fallback=lambda: AssistOutcome(rule_result))


def test_alternate_quantity_and_its_basis_move_with_their_record() -> None:
    output, rule_result, reply = _e7()
    assert any(i["field_name"] == "quantity_basis" for i in rule_result["items"])
    outcome = _run_on(output, rule_result, reply)
    items = outcome.outcome.result["items"]
    real = next(i for i in items if i["field_name"] == "activity_quantity" and i["raw_value"] == "1,000")
    for name in ("alternate_quantity", "quantity_basis"):
        moved = next(i for i in items if i["field_name"] == name)
        assert moved["record_index"] == real["record_index"] == 2
        assert moved["record_key"] == real["record_key"]
        assert moved["candidate_id"].endswith("::r2")
        assert moved["source_reference"].get("record_key") == real["record_key"]
    basis = next(i for i in items if i["field_name"] == "quantity_basis")
    assert "two_quantities" in basis["validation_flags"]
    # Accept all treats the bill's own record as it does today (the same fields taken and left)
    today = {c["field_name"] for c in plan(rule_result).accept}
    ai_first = {c["field_name"] for c in plan(outcome.outcome.result).accept if c["candidate_id"].endswith("::r2")}
    assert "quantity_basis" not in today and "quantity_basis" not in ai_first
    assert ai_first == {f for f in today if f in ai_first}  # nothing on the bill's record is taken that today leaves


def test_a_rules_item_whose_record_is_gone_holds_the_document() -> None:
    rows = gas_statement()

    def orphan(result: dict[str, Any]) -> None:
        result["items"].append({"candidate_id": "candidate::EV-1::DOC-1::alternate_quantity::r40", "evidence_id": "EV-1",
                                "document_id": "DOC-1", "field_name": "alternate_quantity", "display_label": "x",
                                "raw_value": "5", "normalized_value": 5, "unit": "MMBtu", "confidence": 0.9,
                                "source_reference": {}, "validation_flags": [], "record_index": 40})

    outcome, _ = run(GAS, rows, FakeAI(gas_reply(rows)), rules_edit=orphan)
    assert outcome.held and "has no place" in outcome.held


# --- S1: facility and meter ------------------------------------------------------------------------------------------

def _one_site_bill(site: str, ai_site: str, ai_meter: str = "M-1001") -> af.AiFirstOutcome:
    bill = [(1, "Harborview Electric Cooperative - Electricity Bill"), (1, "Account Number HEC-77120"),
            (1, "Billing Period 03/01/2025 - 03/31/2025"), (1, "Site | Meter Number | kWh Used"),
            (1, f"{site} | M-1001 | 12,450"), (1, f"Also serving {ai_site}"), (1, f"Spare meter {ai_meter}")]
    at = aliases(bill)
    reply = {"document_kind": "electricity_bill", "kind_quote": "Electricity Bill", "kind_line": "L1",
             "document_values": [], "records": [{"readings": [
                 rd("facility_name", ai_site, f"Also serving {ai_site}", at[f"Also serving {ai_site}"]),
                 rd("meter_number", ai_meter, f"Spare meter {ai_meter}", at[f"Spare meter {ai_meter}"]),
                 rd("activity_quantity", "12,450", "12,450", at["12,450"], "kWh"),
                 rd("service_period_start", "03/01/2025", "Billing Period 03/01/2025 - 03/31/2025", "L3"),
                 rd("service_period_end", "03/31/2025", "Billing Period 03/01/2025 - 03/31/2025", "L3")]}]}
    outcome, _ = run(ELEC, bill, FakeAI(reply))
    return outcome


def test_a_longer_name_is_another_facility() -> None:
    for site, other in (("Kent", "Kent Plant 2"), ("Plant 1", "Plant 12"), ("Building A", "Building AB")):
        outcome = _one_site_bill(site, other)
        assert outcome.held and "different facility" in outcome.held, (site, other)
        assert plan(outcome.outcome.result, canonical=ELEC).accept == []


def test_a_different_meter_on_paired_records_holds() -> None:
    outcome = _one_site_bill("North Depot", "North Depot", ai_meter="M-1009")
    assert outcome.held and "different meter" in outcome.held


# --- S2: the unit must be the one printed ---------------------------------------------------------------------------

def test_unit_not_printed_on_the_quoted_line_is_dropped() -> None:
    reply = elec_reply()
    line = "North Depot total 12,450 kWh"
    rows = ELEC_BILL + [(1, line)]
    reply["records"][0]["readings"][2] = rd("activity_quantity", "12,450", line, aliases(rows)[line], "MWh")
    outcome, _ = run(ELEC, rows, FakeAI(reply))
    assert outcome.outcome.dropped.get("unit_not_as_printed") == 1
    north = by(outcome.outcome.result["items"], "activity_quantity")[1]
    assert north["normalized_value"] == 12.45 and af.AI_DID_NOT_READ in north["validation_flags"]  # the rules' value


def test_a_thousands_unit_on_another_line_leaves_the_plain_readings_alone() -> None:
    rows = gas_statement() + [(1, "Prior year usage ('000 therms) | 21")]
    plain, _ = run(GAS, gas_statement(), FakeAI(gas_reply(gas_statement())))
    outcome, _ = run(GAS, rows, FakeAI(gas_reply(rows)))
    assert "unit_scale_unclear" not in outcome.outcome.dropped

    def figures(read: af.AiFirstOutcome) -> list[Any]:
        found = by(read.outcome.result["items"], "activity_quantity")
        return [found[i]["normalized_value"] for i in range(1, 13)]

    assert figures(outcome) == figures(plain)


# --- S3: an agreeing value keeps the rules' highlight ----------------------------------------------------------------

def test_agreeing_value_with_an_unfound_quote_keeps_the_rules_place() -> None:
    rows = gas_statement()
    reply = gas_reply(rows)
    reply["records"][0]["readings"][0] = rd("service_period_start", "01/01/2025", "starting 01/01/2025", "L999")
    outcome, ctx = run(GAS, rows, FakeAI(reply))
    start = by(outcome.outcome.result["items"], "service_period_start")[1]
    rule_start = by(ctx["rules"]["items"], "service_period_start")[1]
    assert start["source_reference"]["source_reference_id"] == rule_start["source_reference"]["source_reference_id"]
    assert start["source_reference"]["bounding_box"] is not None
    assert af.AI_QUOTE_NOT_FOUND not in start["validation_flags"]


# --- nits ----------------------------------------------------------------------------------------------------------

def test_a_later_part_read_as_another_kind_holds() -> None:
    rows = gas_statement(pages=12)
    parts = (gas_reply(rows, months=range(0, 5)), gas_reply(rows, months=range(5, 10), doc_values=False),
             gas_reply(rows, months=range(10, 12), doc_values=False, kind="other"))
    outcome, _ = run(GAS, rows, FakeAI(*parts), ai_window_pages=5)
    assert outcome.held and "did not read all of this document" in outcome.held


def test_the_hold_is_partly_read_for_export_and_sign_off() -> None:
    held = {"warnings": [f"{af.HELD}: Held for a person: the two readers read a different facility. Nothing ..."]}
    assert partly_read.is_partly_read(held)
    assert not partly_read.is_partly_read({"warnings": ["ai_first: counts"]})

