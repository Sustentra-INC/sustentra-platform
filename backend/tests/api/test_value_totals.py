# ruff: noqa: F811
"""PRO-125: the Evidence tree's ``value_totals``, the one value count Dashboard, Requests and Findings show.

Same in-memory stores as test_review_bulk.py (its ``env`` fixture).
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import evidence_tree as tree_api
from backend.app.services.calculation_lines import CLIENT_UPLOADS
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
