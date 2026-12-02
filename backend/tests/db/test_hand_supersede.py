"""DA-8: a document a reviewer marks superseded by hand (``superseded_by`` on the old document's decision, saved
through the document item) is kept on record in the Evidence tree and leaves the counts, as one replaced from a
request reply's file is. Through the real app and Postgres, documents from the recalculation tests' FakeStore.
"""

from __future__ import annotations

from typing import Any

from backend.tests.db.test_engagements import call
from backend.tests.db.test_evidence_actions import GAS_KENT, make_engagement, path, seeded, store  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore


def save(engagement_id: str, document_id: str, payload: dict[str, Any], token: str = "a_member") -> None:
    response = call("PUT", path(engagement_id, f"workpaper-items/document/{document_id}"), token,
                    {"payload": {"documentId": document_id, **payload}})
    assert response.status_code == 200, response.text


def kent_line(engagement_id: str, token: str = "a_member") -> tuple[dict[str, Any], dict[str, Any]]:
    response = call("GET", path(engagement_id, "evidence-tree"), token)
    assert response.status_code == 200, response.text
    body = response.json()
    for scope in body["blocks"]["supporting"]["scopes"]:
        for category in scope["categories"]:
            for level2 in category["level2s"]:
                for entry in level2["lines"]:
                    if entry["line"]["key"] == GAS_KENT:
                        return body, entry
    raise AssertionError("no Kent line")


def test_a_hand_marked_superseded_document_is_listed_struck_through_and_not_counted(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement(store, docs=2)
    _, before = kent_line(engagement_id)
    assert [d["document_id"] for d in before["documents"]] == ["D0", "D1"] and before["supersededDocuments"] == []
    save(engagement_id, "D0", {"relationships": [{"kind": "superseded_by", "otherDocumentId": "D1"}]})
    body, line = kent_line(engagement_id)
    assert [d["document_id"] for d in line["documents"]] == ["D1"]
    [row] = line["supersededDocuments"]
    assert row["document_id"] == "D0" and row["superseded"] is True
    assert row["supersededBy"]["document_id"] == "D1" and row["supersededBy"]["file_name"]
    assert row["fromRequest"] is None  # marked by hand, not from a request
    entry = next(e for e in body["set_aside"] if e["document_id"] == "D0")
    assert entry["reason"] == "superseded" and entry["superseded_by"]["document_id"] == "D1"
    assert line["counts"]["documents"] == 1


def test_the_newer_document_naming_the_old_one_by_hand_shows_the_same(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement(store, docs=2)
    save(engagement_id, "D1", {"relationships": [{"kind": "supersedes", "otherDocumentId": "D0"}]})
    _, line = kent_line(engagement_id)
    assert [d["document_id"] for d in line["documents"]] == ["D1"]
    assert [d["document_id"] for d in line["supersededDocuments"]] == ["D0"]


def test_taking_the_mark_back_or_a_bad_mark_leaves_every_document_counted(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement(store, docs=2)
    save(engagement_id, "D0", {"relationships": [{"kind": "superseded_by", "otherDocumentId": "D1"}]})
    save(engagement_id, "D0", {"relationships": []})  # taken back
    _, line = kent_line(engagement_id)
    assert [d["document_id"] for d in line["documents"]] == ["D0", "D1"] and line["supersededDocuments"] == []
    save(engagement_id, "D0", {"relationships": [{"kind": "superseded_by", "otherDocumentId": "D0"}]})  # itself
    save(engagement_id, "D1", {"relationships": [{"kind": "supersedes", "otherDocumentId": "D1"}]})
    _, line = kent_line(engagement_id)
    assert [d["document_id"] for d in line["documents"]] == ["D0", "D1"]
    save(engagement_id, "D0", {"relationships": [{"kind": "superseded_by", "otherDocumentId": "D1"}]})
    save(engagement_id, "D1", {"relationships": [{"kind": "superseded_by", "otherDocumentId": "D0"}]})  # each other
    _, line = kent_line(engagement_id)
    assert [d["document_id"] for d in line["documents"]] == ["D0", "D1"] and line["supersededDocuments"] == []


def test_a_withdrawn_document_is_listed_as_withdrawn_not_superseded_and_another_org_gets_404(store: FakeStore) -> None:  # noqa: F811
    engagement_id = make_engagement(store, docs=2)
    save(engagement_id, "D0", {"disposition": "withdrawn",
                               "relationships": [{"kind": "superseded_by", "otherDocumentId": "D1"}]})
    body, line = kent_line(engagement_id)
    assert next(e for e in body["set_aside"] if e["document_id"] == "D0")["reason"] == "withdrawn"
    assert line["supersededDocuments"] == []
    assert call("GET", path(engagement_id, "evidence-tree"), "b_member").status_code == 404
