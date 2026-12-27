# ruff: noqa: F811
"""PRO-125: the Evidence tree's ``value_totals``, the one value count Dashboard, Requests and Findings show.

Same in-memory stores as test_review_bulk.py (its ``env`` fixture).
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import evidence_tree as tree_api
from backend.app.services.calculation_lines import BLOCK_SUMMARY, BLOCK_UNASSIGNED, CLIENT_UPLOADS
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_review_bulk import ENG, WORKBOOK, _bill, env  # noqa: F401 - the fixture


@pytest.fixture(autouse=True)
def _engagement(monkeypatch: pytest.MonkeyPatch) -> None:
    async def visible(*_: Any) -> dict[str, Any]:  # stands in for the Postgres lookups of the tree route
        return {"id": ENG, "org_id": ORG_A, "status": "active", "settings": {}}

    async def names(*_: Any) -> dict[str, str]:
        return {}

    monkeypatch.setattr(tree_api, "_visible", visible)
    monkeypatch.setattr(tree_api, "creator_names", names)


def _totals(env: dict[str, Any]) -> dict[str, int]:
    response = env["client"].get("/v1/engagements/ENG-1/evidence-tree")
    assert response.status_code == 200, response.text
    return response.json()["value_totals"]


def test_counts_every_place_a_value_is_reviewed_once_and_not_the_summary_documents(env: dict[str, Any]) -> None:
    env["add"]("BILL", _bill("BILL"))  # a supporting document
    env["add"]("SENT", _bill("SENT"))  # moved to "Uploaded by client": its values are still to review
    env["add"]("BOOK", _bill("BOOK"), type_id=WORKBOOK)  # Block 1: reference only
    env["decisions"]["SENT"] = {"documentId": "SENT", "placements": [{"from": "*", "to": CLIENT_UPLOADS}]}
    env["decide"]("BILL", "candidate::EV-1::BILL::fuel_type::r1")
    env["decide"]("BILL", "candidate::EV-1::BILL::activity_unit::r1", "rejected")
    assert _totals(env) == {"accepted": 1, "to_review": 10}  # the rejected value is in neither


FACILITY = {"facilityId": "F1", "name": "Müller Käserei – Zürich"}  # the one _bill names


def _with_settings(settings: dict[str, Any]):  # noqa: ANN202
    async def visible(*_: Any) -> dict[str, Any]:
        return {"id": ENG, "org_id": ORG_A, "status": "active", "settings": {"facilities": [FACILITY], **settings}}

    return visible


def _places(env: dict[str, Any], document_id: str) -> list[str]:
    """Where a document's rows are: the folder or line of each."""

    supporting = env["client"].get("/v1/engagements/ENG-1/evidence-tree").json()["blocks"]["supporting"]
    folders = [f for s in supporting["scopes"] for c in s["categories"]
               for f in [c["general"], *(n for level2 in c["level2s"] for n in level2["lines"])]]
    return [d["placement_from"] for f in folders for d in f["documents"] if d["document_id"] == document_id]


def test_a_document_with_a_row_in_the_summary_documents_has_nothing_waiting(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tree_api, "_visible", _with_settings({}))
    rows = _bill("MIXED", 2)
    for item in rows:  # the second record names no known facility, so it is filed apart from the first
        if item["record_index"] == 2 and item["field_name"] == "facility_name":
            item["normalized_value"] = "Somewhere else"
    env["add"]("BILL", _bill("BILL"))
    env["add"]("MIXED", rows)
    assert _totals(env) == {"accepted": 0, "to_review": 18}
    places = _places(env, "MIXED")
    assert len(places) == 2
    env["decisions"]["MIXED"] = {"documentId": "MIXED", "placements": [{"from": places[0], "to": BLOCK_SUMMARY}]}
    assert _places(env, "MIXED") == [places[1]]  # one row is still on the Supporting evidence side
    assert _totals(env) == {"accepted": 0, "to_review": 6}  # BILL only: MIXED cannot be accepted
    assert env["client"].post("/v1/engagements/ENG-1/documents/MIXED/accept-all",
                              json={"expected_count": 6}).status_code == 409


def test_counts_values_on_a_line_and_unassigned_and_leaves_out_a_locked_category(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tree_api, "_visible", _with_settings({}))
    env["add"]("ONLINE", _bill("ONLINE"))  # on its natural gas line
    env["add"]("LOOSE", _bill("LOOSE"))
    env["decisions"]["LOOSE"] = {"documentId": "LOOSE", "placements": [{"from": "*", "to": BLOCK_UNASSIGNED}]}
    assert [p.split(":")[:2] for p in _places(env, "ONLINE")] == [["s1", "stationary"]]
    assert _totals(env) == {"accepted": 0, "to_review": 12}
    monkeypatch.setattr(tree_api, "_visible", _with_settings({"enabledCategories": ["mobile"]}))
    assert _totals(env) == {"accepted": 0, "to_review": 6}  # the line of the locked category adds nothing
