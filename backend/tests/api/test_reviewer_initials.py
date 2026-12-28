"""PRO-76: each decision says who made it as Engagement setup's initials, the same in both reads."""

from __future__ import annotations

from backend.app.api.reviews import document_reviews_view, with_reviewer_initials

SETTINGS = {"engagementTeam": [
    {"name": "Tara Hill", "login": "tara@acme.test", "initials": "TXH"},
    {"name": "Sam Park", "email": "sam@acme.test"},
    {"name": "Ted Hall", "login": "ted@acme.test", "initials": "TXH"},
]}


def test_setup_initials_a_member_without_one_a_removed_member_and_two_with_the_same() -> None:
    who = ["tara@acme.test", "SAM@acme.test", "gone.person@acme.test", "ted@acme.test", None]
    shown = with_reviewer_initials([{"reviewer_id": w} for w in who], SETTINGS)
    assert [d["reviewer_initials"] for d in shown] == ["TXH", "SP", "GP", "TXH", None]
    assert [d["reviewer_id"] for d in shown] == who


def test_the_reviews_view_carries_them() -> None:
    decision = {"review_decision_id": "r1", "candidate_id": "c1", "decision": "accepted", "reviewer_id": "tara@acme.test"}
    assert document_reviews_view([], [decision], SETTINGS)[0]["reviewer_initials"] == "TXH"


def test_an_old_decision_stored_under_an_id_gets_no_made_up_initials() -> None:
    who = ["fa3c1b2a-1d2e-4f50-9a61-0b1c2d3e4f50", "usr_9f2c", "u-17"]
    assert [d["reviewer_initials"] for d in with_reviewer_initials([{"reviewer_id": w} for w in who], SETTINGS)] == [None] * 3
