"""B-6: an empty field nobody can decide is not a value in the review counts. Hand-worked, fictional data."""

from __future__ import annotations

from typing import Any

from backend.app.services import calculation_lines as cl
from backend.app.services.reviewed_evidence import group_reviewed_records

DOC = "doc-1"


def _item(field: str, value: Any, *, record: int = 0, flags: list[str] | None = None) -> dict[str, Any]:
    return {"candidate_id": f"c-{record}-{field}", "document_id": DOC, "field_name": field, "record_index": record,
            "normalized_value": value, "unit": None, "validation_flags": flags or [], "source_reference": None}


def _decision(item: dict[str, Any], decision: str, value: Any = None) -> dict[str, Any]:
    return {"candidate_id": item["candidate_id"], "document_id": DOC, "field_name": item["field_name"],
            "decision": decision, "reviewed_value": value, "reviewed_unit": None, "reviewer_id": "a@example.com",
            "reviewed_at": "2026-01-02T10:00:00+00:00", "candidate_snapshot": dict(item)}


def _records(items: list[dict[str, Any]], reviews: list[dict[str, Any]] | None = None):
    return group_reviewed_records({"document_id": DOC}, "CT-S1-FUELQTY", items, reviews or [])


def _base() -> list[dict[str, Any]]:
    return [_item("activity_quantity", "100"), _item("meter_number", ""), _item("account_number", "", flags=["field_not_found"])]


def test_found_empty_optional_and_empty_required_gives_two_values_two_to_review() -> None:
    # quantity found (1) + required missed (1); the empty optional field is not counted. Before: 3 values, 3 to review.
    assert cl.tally(_records(_base())) == {"values": 2, "accepted": 0, "to_review": 2, "issues": 0}


def test_entering_the_required_value_accepts_one_and_leaves_one() -> None:
    items = _base()
    reviews = [_decision(items[2], "edited", "ACCT-1")]
    # Before: 3 / 1 / 2. After: quantity waits (1), account edited (1) -> values 2, accepted 1, to_review 1.
    assert cl.tally(_records(items, reviews)) == {"values": 2, "accepted": 1, "to_review": 1, "issues": 0}


def test_an_ai_pending_value_counts_as_to_review() -> None:
    items = [_item("activity_quantity", "100"), _item("meter_number", "M-9", flags=["ai_suggested"])]
    (record,) = _records(items)
    assert record.fields["meter_number"].ai_pending is True and record.fields["meter_number"].extracted is None
    assert cl.tally([record]) == {"values": 2, "accepted": 0, "to_review": 2, "issues": 0}


def test_a_rejected_empty_field_counts_as_an_issue() -> None:
    items = _base()
    reviews = [_decision(items[1], "rejected")]
    # quantity waits (1), required waits (1), the rejected empty optional field is an issue (1).
    assert cl.tally(_records(items, reviews)) == {"values": 3, "accepted": 0, "to_review": 2, "issues": 1}


def test_an_empty_field_alone_is_no_value_and_the_percentage_follows() -> None:
    items = [_item("activity_quantity", "100"), _item("meter_number", ""), _item("supplier_name", None)]
    reviews = [_decision(items[0], "accepted", "100")]
    counts = cl.with_percentage(cl.tally(_records(items, reviews)))
    # Before: 1 of 3 = 33.3. After: 1 of 1 = 100.0.
    assert counts == {"values": 1, "accepted": 1, "to_review": 0, "issues": 0, "pct_accepted": 100.0}


def test_a_record_of_only_empty_fields_counts_nothing() -> None:
    assert cl.tally(_records([_item("meter_number", ""), _item("supplier_name", "  ")])) == {
        "values": 0, "accepted": 0, "to_review": 0, "issues": 0}


def test_two_disagreeing_reviewed_candidates_still_count() -> None:
    first, second = _item("activity_quantity", "100"), {**_item("activity_quantity", "120"), "candidate_id": "c-0-activity_quantity-b"}
    reviews = [_decision(first, "accepted", "100"), _decision(second, "accepted", "120")]
    (record,) = _records([first, second], reviews)
    assert record.fields["activity_quantity"].conflict is True
    assert cl.tally([record]) == {"values": 1, "accepted": 0, "to_review": 1, "issues": 0}


def test_accepted_count_never_changes() -> None:
    # The recalculation reads ``tally(...)["accepted"]``: an accepted field always counts, empty or not.
    items = _base()
    reviews = [_decision(items[0], "accepted", "100"), _decision(items[1], "accepted", "M-1")]
    assert cl.tally(_records(items, reviews))["accepted"] == 2
