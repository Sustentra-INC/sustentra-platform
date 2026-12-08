"""F1: value review and re-read are refused on an archived engagement (409 ``Engagement is archived.``, the answer
the other engagement writes give), through the real app, the Postgres S1 stores and RLS. An active engagement is
unchanged, and another org still gets 404.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.api import reviews as reviews_api
from backend.tests.db.test_evidence_engagement_scope import (  # noqa: F401 - `stores` is a fixture
    _admin,
    call,
    engagement,
    pytestmark,
    stores,
    upload,
)

ARCHIVED = {"detail": "Engagement is archived."}


def _candidate(evidence_id: str, document_id: str) -> dict[str, Any]:
    return {
        "candidate_id": f"candidate::{evidence_id}::{document_id}::activity_quantity",
        "evidence_id": evidence_id, "document_id": document_id, "field_name": "activity_quantity",
        "display_label": "Activity quantity", "raw_value": "120 therms", "normalized_value": 120, "unit": "therm",
        "confidence": 0.9, "source_reference": {"document_id": document_id, "text_snippet": "Total Usage: 120 therms"},
        "validation_flags": [],
    }


def _review(token: str, uploaded: dict[str, Any], decision: str = "accepted") -> Any:
    evidence_id, document_id = uploaded["evidence_id"], uploaded["document_id"]
    return call("PUT", f"/api/v1/evidence/{evidence_id}/fields/activity_quantity/review", token,
                json={"candidate": _candidate(evidence_id, document_id), "decision": decision,
                      "reviewer_id": "x"})


def _reviews(evidence_id: str) -> int:
    return len(reviews_api.current_service().list_by_evidence(evidence_id))


def _runs() -> int:
    return len(asyncio.run(_admin("SELECT 1 FROM s1_processing_runs")))


@pytest.mark.usefixtures("stores")
def test_an_archived_engagement_takes_no_value_review_and_no_re_read() -> None:
    eng = engagement("a_member", "FY24")
    uploaded = upload("a_member", eng).json()
    document_id = uploaded["document_id"]
    # active: both go through as before
    assert _review("a_member", uploaded).status_code == 200
    assert call("POST", f"/api/v1/documents/{document_id}/processing-runs", "a_member", json={}).status_code in (200, 202)
    reviews, runs = _reviews(uploaded["evidence_id"]), _runs()
    assert reviews == 1 and runs == 1

    assert call("PATCH", f"/api/v1/engagements/{eng}", "a_member", json={"status": "archived"}).status_code == 200
    for decision in ("accepted", "edited", "rejected"):
        refused = _review("a_member", uploaded, decision)
        assert (refused.status_code, refused.json()) == (409, ARCHIVED), decision
    for path in (f"/api/v1/documents/{document_id}/processing-runs", f"/api/v1/documents/{document_id}/pipeline/process"):
        refused = call("POST", path, "a_member", json={})
        assert (refused.status_code, refused.json()) == (409, ARCHIVED), path
    assert (_reviews(uploaded["evidence_id"]), _runs()) == (reviews, runs)  # nothing was written

    # reading stays allowed, and another org still gets a 404
    assert call("GET", f"/api/v1/documents/{document_id}/processing-runs/latest", "a_member").status_code != 409
    assert _review("b_member", uploaded).status_code == 404

    # re-opened: writes work again
    assert call("PATCH", f"/api/v1/engagements/{eng}", "a_member", json={"status": "active"}).status_code == 200
    assert _review("a_member", uploaded).status_code == 200


@pytest.mark.usefixtures("stores")
def test_a_correction_note_with_a_nul_is_a_422_never_a_500_and_stores_nothing() -> None:
    """E8: NUL in a note is refused before the database (it is a 500 in Postgres JSONB)."""

    uploaded = upload("a_member", engagement("a_member", "FY24")).json()
    before = _reviews(uploaded["evidence_id"])
    for decision, note in (("edited", "ok\x00"), ("edited", "\x00"), ("rejected", "bad\x00bill")):
        response = call("PUT", f"/api/v1/evidence/{uploaded['evidence_id']}/fields/activity_quantity/review", "a_member",
                        json={"candidate": _candidate(uploaded["evidence_id"], uploaded["document_id"]),
                              "decision": decision, "reviewed_value": 5, "reviewer_note": note})
        assert (response.status_code, response.json()) == (422, {"detail": "reason_invalid"}), (decision, note)
    assert _reviews(uploaded["evidence_id"]) == before
