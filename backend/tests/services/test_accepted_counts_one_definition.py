"""PRO-72, PRO-94, PRO-73, PRO-92: the Evidence tree, the document review and Accept all count the same values.

Sky's reports, each reproduced on a Halvorsen Boise Depot natural gas bill:

* PRO-72  the tree says a document is all accepted, but opening it still offers Accept on its values;
* PRO-94  the tree says "120/135 accepted", but opening the document shows nothing left to accept;
* PRO-73  the review's header counts ("54 total", "33 values") do not reconcile;
* PRO-92  Accept all accepts only some of the values.

The root cause was three definitions of "a value": the tree counted one value per field (a field Sustentra's AI also
read counted once, whatever was left on it) and left a blank field the reviewer must enter out unless it carried
``field_not_found``; the review screen listed every candidate and a card for each must-enter field; Accept all counted
every blank item and held its values back for reasons nobody was told. Now ``reviewed_evidence.value_counts`` is the one
definition, and ``Plan.values`` equals the tree's ``values`` with every one either accepted or held, with a reason.
"""

from __future__ import annotations

from typing import Any

from backend.app.services import calculation_lines as cl
from backend.app.services import review_bulk_service as bulk
from backend.app.services.reviewed_evidence import MUST_ENTER_FIELDS, group_reviewed_records

DOC = "halvorsen-boise-gas-jan"
EVIDENCE = "ev-halvorsen"
TYPE = "CT-S1-FUELQTY"


def _item(field: str, value: Any, *, record: int = 1, flags: list[str] | None = None, suffix: str = "") -> dict[str, Any]:
    candidate = f"candidate::{EVIDENCE}::{DOC}::{field}{suffix}"
    return {"candidate_id": candidate, "evidence_id": EVIDENCE, "document_id": DOC, "field_name": field,
            "display_label": field, "record_index": record, "normalized_value": value, "unit": None,
            "validation_flags": flags or [], "source_reference": {"page_number": 1}}


def _decision(item: dict[str, Any], decision: str = "accepted") -> dict[str, Any]:
    return {"candidate_id": item["candidate_id"], "document_id": DOC, "field_name": item["field_name"],
            "decision": decision, "reviewed_value": item["normalized_value"], "reviewed_unit": None,
            "reviewer_id": "sky@sustentra.com", "reviewed_at": "2026-12-10T10:00:00+00:00",
            "candidate_snapshot": dict(item)}


def _bill(extra: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """One Halvorsen Boise Depot natural gas bill: the read, then what it missed."""
    return [
        _item("fuel_type", "natural_gas"), _item("activity_quantity", "1200"), _item("activity_unit", "therm"),
        _item("service_period_start", "2025-01-01"), _item("service_period_end", "2025-01-31"),
        _item("facility_name", "Halvorsen Boise Depot"),
        *(extra or []),
    ]


def _both(items: list[dict[str, Any]], reviews: list[dict[str, Any]] | None = None) -> tuple[dict[str, int], bulk.Plan]:
    """What the Evidence tree counts for the document, and what Accept all does with it."""
    reviews = reviews or []
    records = group_reviewed_records({"document_id": DOC}, TYPE, items, reviews)
    results = [{"canonical_type_id": TYPE, "items": items}]
    plan = bulk.plan_accept_all(results, reviews, document_id=DOC, evidence_id=EVIDENCE)
    return cl.tally(records), plan


def _waiting(plan: bulk.Plan) -> int:
    """The values with no decision: what Accept all takes and what it leaves for a person."""
    decided = (bulk.ALREADY_DECIDED, bulk.AWAITING_EVIDENCE)
    return plan.count + sum(1 for s in plan.skipped if s["reason"] not in decided)


def _reconciles(tally: dict[str, int], plan: bulk.Plan) -> None:
    assert plan.values == tally["values"]
    assert plan.values == plan.count + len(plan.skipped)  # every value is accepted or held, with a reason
    assert _waiting(plan) == tally["to_review"]


def test_pro72_a_field_sustentras_ai_also_read_is_not_all_accepted_after_one_accept() -> None:
    """The tree counted the field once: accepting the rules' reading made it "accepted" while the AI's reading of the
    same field still sat on the document with an Accept on it."""
    rules = _item("activity_quantity", "1200")
    ai = _item("activity_quantity", "1250", flags=["ai_suggested", "ai_conflict"], suffix="::ai")
    items = [*[i for i in _bill() if i["field_name"] != "activity_quantity"], rules, ai]
    reviews = [_decision(i) for i in items if i is not ai]  # everything but the AI's reading is accepted
    tally, plan = _both(items, reviews)
    assert tally["values"] == 7 and tally["accepted"] == 6 and tally["to_review"] == 1
    assert tally["accepted"] < tally["values"]  # not "all accepted"
    _reconciles(tally, plan)
    assert [s["reason"] for s in plan.skipped if s["reason"] != bulk.ALREADY_DECIDED] == [bulk.AI_READING]


def test_pro94_a_field_the_reviewer_must_enter_is_counted_by_the_tree_and_listed_by_the_review() -> None:
    """The review screen shows a card for a must-enter field the read missed (``missing``); the tree left it out of
    "n/m accepted" unless it carried ``field_not_found``, so the counts and the cards disagreed."""
    items = _bill([_item("service_address", None)])  # missed, no flag
    tally, plan = _both(items, [_decision(i) for i in items if i["normalized_value"] is not None])
    assert "service_address" in MUST_ENTER_FIELDS
    assert tally == {"values": 7, "accepted": 6, "to_review": 1, "issues": 0}
    _reconciles(tally, plan)
    assert [s for s in plan.skipped if s["reason"] != bulk.ALREADY_DECIDED] == [
        {"field": items[-1]["candidate_id"], "reason": bulk.EMPTY}]


def test_pro94_a_blank_field_nobody_can_decide_is_in_no_count_and_holds_nothing_back() -> None:
    """A blank optional field is no card, so it is no value in the tree and no "needs a look" in Accept all."""
    items = _bill([_item("meter_number", ""), _item("rate_schedule", None)])
    tally, plan = _both(items)
    assert tally["values"] == 6
    _reconciles(tally, plan)
    assert plan.skipped == [] and plan.count == 6


def test_pro73_the_header_counts_reconcile_values_accepted_waiting_and_held() -> None:
    """One bill with every kind of value: what is accepted, what Accept all takes, what it holds and why."""
    flagged = _item("activity_unit", "therm", flags=["unit_unclear"])
    ai_only = _item("account_number", "44-1234", flags=["ai_suggested"])
    disagrees = _item("service_period_end", "2025-01-31", flags=["ai_disagrees"])
    missing = _item("service_address", None)
    plain = [_item("fuel_type", "natural_gas"), _item("activity_quantity", "1200"),
             _item("service_period_start", "2025-01-01"), _item("facility_name", "Halvorsen Boise Depot")]
    items = [*plain, flagged, ai_only, disagrees, missing]
    reviews = [_decision(plain[0])]
    tally, plan = _both(items, reviews)
    assert tally == {"values": 8, "accepted": 1, "to_review": 7, "issues": 0}
    _reconciles(tally, plan)
    held = {s["reason"] for s in plan.skipped if s["reason"] != bulk.ALREADY_DECIDED}
    assert plan.count == 3 and held == {bulk.FLAGGED, bulk.AI_READING, bulk.AI_DISAGREES_REASON, bulk.EMPTY}
    # accepted so far + taken now + held back = every value of the document
    assert 1 + plan.count + sum(1 for s in plan.skipped if s["reason"] != bulk.ALREADY_DECIDED) == tally["values"]


def test_pro92_accept_all_names_every_value_it_leaves_and_the_reason() -> None:
    """A bill whose record has no accepted date: Accept all took only some values and the rest were left with no
    word on the screen. Every held value now carries a reason the screen words."""
    items = [_item("fuel_type", "natural_gas"), _item("activity_quantity", "1200"), _item("activity_unit", "therm"),
             _item("facility_name", "Halvorsen Boise Depot")]
    # the read found no service period at all: the record has no date, so its values are left (BE-15d)
    tally, plan = _both(items)
    _reconciles(tally, plan)
    assert plan.count == 0
    assert {s["reason"] for s in plan.skipped} == {bulk.DATE_MISSING} and len(plan.skipped) == 4
