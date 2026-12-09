"""DA-5: the documents list says which documents the reviewers set aside (withdrawn, duplicate, superseded).

Through the real app and Postgres, documents from the recalculation tests' FakeStore (as test_evidence_actions).
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import documents as documents_api

from backend.tests.db.test_engagements import call
from backend.tests.db.test_evidence_actions import make_engagement, path, seeded, store  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore


@pytest.fixture(autouse=True)
def lists_the_fake_documents(store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """The documents route reads its module's upload service: point it at the fake store as well."""

    monkeypatch.setattr(documents_api, "_upload_service", documents_api.current_upload_service())


def listed(engagement_id: str, token: str = "a_member") -> dict[str, dict[str, Any]]:
    response = call("GET", path(engagement_id, "documents"), token)
    assert response.status_code == 200, response.text
    return {d["document_id"]: d for d in response.json()["items"]}


def save(engagement_id: str, document_id: str, payload: dict[str, Any], token: str = "a_member") -> None:
    response = call("PUT", path(engagement_id, f"workpaper-items/document/{document_id}"), token,
                    {"payload": {"documentId": document_id, **payload}})
    assert response.status_code == 200, response.text


def test_every_document_says_whether_it_is_withdrawn(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement(store, docs=5)
    save(engagement_id, "D0", {"disposition": "withdrawn", "note": "wrong site"})
    save(engagement_id, "D1", {"relationships": [{"kind": "duplicate", "otherDocumentId": "D2"}]})
    save(engagement_id, "D3", {"relationships": [{"kind": "supersedes", "otherDocumentId": "D4"}]})
    found = listed(engagement_id)
    assert {k: (v["withdrawn"], v["set_aside"]) for k, v in found.items()} == {
        "D0": (True, "withdrawn"),
        "D1": (False, "duplicate"),  # the document marked duplicate is set aside, its original (D2) is not
        "D2": (False, None),
        "D3": (False, None),  # the newer document stays
        "D4": (False, "superseded"),
    }
    assert found["D0"]["file_name"] and found["D0"]["engagement_id"] == engagement_id  # the rest is unchanged


def test_a_withdrawal_taken_back_or_a_note_alone_leaves_the_document_counted(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement(store, docs=2)
    save(engagement_id, "D0", {"disposition": "withdrawn"})
    assert listed(engagement_id)["D0"]["withdrawn"] is True
    save(engagement_id, "D0", {"disposition": "active"})
    save(engagement_id, "D1", {"note": "only a note", "relationships": "junk"})
    found = listed(engagement_id)
    assert (found["D0"]["withdrawn"], found["D0"]["set_aside"]) == (False, None)
    assert (found["D1"]["withdrawn"], found["D1"]["set_aside"]) == (False, None)


def test_hostile_decisions_do_not_fail_the_list(store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    # Stored data from before DA-8's check on save (or written another way): the save check is switched off here so the
    # hostile shapes reach the store, and the list must still answer.
    from backend.app.api import workpaper_items

    async def anything_goes(*_: Any) -> None:
        return None

    monkeypatch.setattr(workpaper_items, "_require_known_replacements", anything_goes)
    engagement_id = make_engagement(store, docs=1)
    save(engagement_id, "ghost.D-1", {"disposition": "withdrawn"})  # a decision for a document that is not here
    save(engagement_id, "D0", {"relationships": [None, 7, {"kind": "supersedes"}, {"otherDocumentId": "x"}]})
    assert listed(engagement_id)["D0"]["withdrawn"] is False
    assert call("GET", path("not-an-engagement-id", "documents"), "a_member").status_code in (200, 404)


def test_another_org_gets_404_and_never_sees_the_state(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement(store, docs=1)
    save(engagement_id, "D0", {"disposition": "withdrawn"})
    assert call("GET", path(engagement_id, "documents"), "b_member").status_code == 404


def test_an_empty_engagement_lists_nothing(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement(store)
    assert call("GET", path(engagement_id, "documents"), "a_member").json() == {
        "engagement_id": engagement_id, "items": []}


# --- the review-state batch, through the real guard and Postgres ----------------------------------

def test_the_review_state_lists_the_documents_and_hides_them_from_another_org(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement(store, docs=3)
    response = call("GET", path(engagement_id, "documents/review-state"), "a_member")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["engagement_id"] == engagement_id
    assert {i["document_id"] for i in body["items"]} == set(listed(engagement_id))
    for item in body["items"]:
        assert set(item) == {"document_id", "evidence_id", "latest_run", "extraction_result", "reviews"}
    assert call("GET", path(engagement_id, "documents/review-state"), "b_member").status_code == 404
