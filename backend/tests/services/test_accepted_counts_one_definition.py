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
from backend.app.services.reviewed_evidence import MUST_ENTER_FIELDS, group_reviewed_records, mark_reread_items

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


def test_a_value_the_record_has_no_place_for_is_counted_nowhere() -> None:
    """The bill's statement date has no box in the document's record, so nobody can decide it: "10 of 11 accepted" after
    Accept. It is stored and is no value to review, before a decision and after one made before records."""
    items = _bill([_item("statement_date", "2025-02-03")])
    without, _ = _both(_bill())
    tally, plan = _both(items)
    assert tally == without and tally["to_review"] == 6
    assert plan.values == 6 and not [s for s in plan.skipped if "statement_date" in s["field"]]
    _reconciles(tally, plan)
    everything = [_decision(i) for i in items]
    tally, plan = _both(items, everything)
    assert (tally["values"], tally["accepted"], tally["to_review"]) == (6, 6, 0)
    _reconciles(tally, plan)
    marked = {i["field_name"]: i.get("outside_record") for i in mark_reread_items(items, [], TYPE)}
    assert marked.pop("statement_date") == "no_place" and set(marked.values()) == {None}


def test_a_type_with_no_record_still_counts_every_value() -> None:
    items = [_item("activity_quantity", "10"), _item("statement_date", "2025-02-03")]
    records = group_reviewed_records({"document_id": DOC}, "CT-S2-THERMAL", items, [])
    assert cl.tally(records)["values"] == 2
    assert mark_reread_items(items, [], "CT-S2-THERMAL") == items


def test_a_value_taken_out_of_the_accepted_record_is_counted_nowhere_while_the_accept_stands() -> None:
    items = _bill([_item("meter_number", "M-9"), _item("quantity_basis", "primary", flags=["two_quantities"])])
    waiting, plan = _both(items)
    assert waiting["values"] == 8  # both can be decided until the record is accepted without them
    _reconciles(waiting, plan)
    accepted = [_decision(i) for i in items[:6]]
    accepted[1]["left_out"] = {"meter_number": ["M-9"], "quantity_basis": ["primary"]}
    tally, plan = _both(items, accepted)
    assert tally == {"values": 6, "accepted": 6, "to_review": 0, "issues": 0}
    _reconciles(tally, plan)
    assert [i["field_name"] for i in mark_reread_items(items, accepted, TYPE) if i.get("outside_record") == "taken_out"] == [
        "meter_number", "quantity_basis"]
    # a re-read that says something else is a value to review again, and so is each once the Accept is taken back
    reread = [{**i, "normalized_value": "M-10"} if i["field_name"] == "meter_number" else i for i in items]
    assert _both(reread, accepted)[0]["to_review"] == 1
    taken_back = [d for d in accepted if d["field_name"] != "activity_quantity"]
    assert _both(items, taken_back)[0]["to_review"] == 3
    # a decision made on it later counts
    assert _both(items, [*accepted, _decision(items[6])])[0] == {"values": 7, "accepted": 7, "to_review": 0, "issues": 0}
