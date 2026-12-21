"""B-1: a value a reviewer added and took back (a ``retracted`` decision) in the reviewed-evidence layer.
Decisions are only ever added; a retraction and the decision it takes back apply to nothing, so an earlier decision
applies again. Fictional data only."""

from __future__ import annotations

from backend.app.services.reviewed_evidence import resolve_decisions, retracted_ids, without_retracted
from backend.tests.added_values_support import DOCUMENT, EVIDENCE, gas_bill_items

ITEMS = gas_bill_items(100)
QUANTITY = ITEMS[1]


def decision(number: int, kind: str, value: float | None = None, **extra: object) -> dict:
    return {"review_decision_id": f"rd-{number}", "candidate_id": QUANTITY["candidate_id"], "evidence_id": EVIDENCE,
            "document_id": DOCUMENT, "field_name": "activity_quantity", "decision": kind, "reviewed_value": value,
            "reviewed_unit": "MMBtu" if value is not None else None, "candidate_snapshot": dict(QUANTITY), **extra}


def applying(reviews: list[dict]) -> str | None:
    resolved = resolve_decisions([QUANTITY], reviews)[0].decision
    return None if resolved is None else str(resolved["review_decision_id"])


def test_a_taken_back_edit_leaves_the_accept_before_it() -> None:
    accepted, edit = decision(1, "accepted", 100), decision(2, "edited", 250, reviewer_entered=True)
    assert applying([accepted, edit]) == "rd-2"
    retraction = decision(3, "retracted", retracts_review_decision_id="rd-2")
    assert applying([accepted, edit, retraction]) == "rd-1"  # 100 counts again, not 250
    assert [d["review_decision_id"] for d in without_retracted([accepted, edit, retraction])] == ["rd-1"]


def test_with_nothing_before_it_the_value_is_unreviewed_again() -> None:
    edit = decision(1, "edited", 250, reviewer_entered=True)
    assert applying([edit, decision(2, "retracted", retracts_review_decision_id="rd-1")]) is None


def test_a_decision_after_the_retraction_applies_and_a_retraction_of_an_unknown_id_takes_nothing_back() -> None:
    edit, retraction = decision(1, "edited", 250), decision(2, "retracted", retracts_review_decision_id="rd-1")
    rejected = decision(3, "rejected")
    assert applying([edit, retraction, rejected]) == "rd-3"
    assert applying([edit, decision(4, "retracted", retracts_review_decision_id="rd-99")]) == "rd-1"
    assert retracted_ids([retraction]) == {"rd-1"} and retracted_ids([edit]) == set()


def test_the_same_objects_come_back_in_order() -> None:
    first, second = decision(1, "accepted", 1), decision(2, "accepted", 2)
    kept = without_retracted([first, second])
    assert kept[0] is first and kept[1] is second


def test_a_retraction_taken_back_gives_the_decision_back_and_a_later_decision_still_wins() -> None:
    rejected, accepted = decision(1, "rejected"), decision(2, "accepted", 100)
    removal = decision(3, "retracted", retracts_review_decision_id="rd-2")
    undo = decision(4, "retracted", retracts_review_decision_id="rd-3")
    assert applying([rejected, accepted, removal]) == "rd-1"
    assert applying([rejected, accepted, removal, undo]) == "rd-2"  # the accept stands again
    assert [d["review_decision_id"] for d in without_retracted([rejected, accepted, removal, undo])] == ["rd-1", "rd-2"]
    assert retracted_ids([rejected, accepted, removal, undo]) == {"rd-3"}
    later = decision(5, "rejected")
    assert applying([rejected, accepted, removal, later, undo]) == "rd-5"
    again = decision(6, "retracted", retracts_review_decision_id="rd-4")  # undoing the undo removes it once more
    assert retracted_ids([accepted, removal, undo, again]) == {"rd-2", "rd-4"}


def test_a_decision_given_back_by_an_undo_is_live_and_not_marked_removed() -> None:
    from backend.app.api.reviews import with_location_keys

    accepted = decision(1, "accepted", 100)
    removal = decision(2, "retracted", retracts_review_decision_id="rd-1")
    undo = decision(3, "retracted", retracts_review_decision_id="rd-2")
    shown = {d["review_decision_id"]: d for d in with_location_keys([accepted, removal, undo])}
    assert shown["rd-1"]["live"] and "removed_by_decision_id" not in shown["rd-1"]
    assert shown["rd-2"]["removed_by_decision_id"] == "rd-3"  # the removal itself was taken back by the undo
    removed = {d["review_decision_id"]: d for d in with_location_keys([accepted, removal])}
    assert removed["rd-1"]["removed_by_decision_id"] == "rd-2" and not removed["rd-1"]["live"]
