# ruff: noqa: F811
"""PRO-125: the Evidence tree's ``value_totals``, the one value count Dashboard, Requests and Findings show.

Same in-memory stores as test_review_bulk.py (its ``env`` fixture).
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import evidence_tree as tree_api
from backend.app.api import review_bulk
from backend.app.api import reviews as reviews_api
from backend.app.services import engagement_service, signoff_service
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
    monkeypatch.setattr(signoff_service, "document_accepts", names)  # no summary document accepted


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


def _tree_sum(env: dict[str, Any]) -> dict[str, int]:
    """The tree's own counts of every place a value is reviewed, added up (no document here is in two of them twice)."""

    blocks = env["client"].get("/v1/engagements/ENG-1/evidence-tree").json()["blocks"]
    supporting = blocks["supporting"]
    counts = [*(s["counts"] for s in supporting["scopes"]), supporting["unassigned_counts"],
              blocks["unassigned_counts"], supporting["client_uploads"]["counts"]]
    return {key: sum(c[key] for c in counts) for key in ("accepted", "to_review")}


def _split(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """BILL, and MIXED with its first record still on a line and its second moved to the Summary documents."""

    settings = _with_settings({})
    monkeypatch.setattr(tree_api, "_visible", settings)
    for name in ("_visible", "require_open_engagement", "_lock_engagement"):  # accept all reads the same engagement
        monkeypatch.setattr(review_bulk, name, settings)
    rows = _bill("MIXED", 2)
    for item in rows:  # the second record names no known facility, so it is filed apart from the first
        if item["record_index"] == 2 and item["field_name"] == "facility_name":
            item["normalized_value"] = "Somewhere else"
    env["add"]("BILL", _bill("BILL"))
    env["add"]("MIXED", rows)
    assert _totals(env) == {"accepted": 0, "to_review": 18}
    places = _places(env, "MIXED")
    assert len(places) == 2
    line = next(p for p in places if not p.endswith(":general"))
    other = next(p for p in places if p != line)
    env["decisions"]["MIXED"] = {"documentId": "MIXED", "placements": [{"from": other, "to": BLOCK_SUMMARY}]}
    assert _places(env, "MIXED") == [line]  # one record is still on the Supporting evidence side


def test_only_the_record_in_the_summary_documents_is_reference(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    _split(env, monkeypatch)
    assert _totals(env) == {"accepted": 0, "to_review": 12} == _tree_sum(env)
    url = "/v1/engagements/ENG-1/documents/MIXED/accept-all"
    preview = env["client"].get(f"{url}/preview").json()
    assert (preview["would_accept"], preview["values"], preview["skipped"]) == (6, 6, [])
    response = env["client"].post(url, json={"expected_count": 6})
    assert response.status_code == 200, response.text
    assert response.json()["accepted"] == 6 and response.json()["held"] == {}
    assert {r["candidate_id"].rsplit("::", 1)[1] for r in env["repository"].list_all()} == {"r1"}
    assert _totals(env) == {"accepted": 6, "to_review": 6} == _tree_sum(env)


def test_a_value_can_be_added_to_the_record_on_a_line_and_not_to_the_one_in_the_summary_documents(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    _split(env, monkeypatch)
    _engagement_of_the_split(env, monkeypatch)

    def add(record: int) -> Any:
        return env["client"].post("/v1/documents/MIXED/added-values", json={
            "field_name": "activity_quantity", "record_index": record, "value": "12", "unit": "MMBtu", "note": "page 1"})

    assert (add(2).status_code, add(2).json()) == (409, {"detail": "reference_document"})
    assert env["repository"].list_all() == []
    assert add(1).status_code == 201, add(1).text


def test_the_summary_row_of_a_split_document_names_its_records_and_a_named_value_there_is_answered(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    _split(env, monkeypatch)
    [row] = env["client"].get("/v1/engagements/ENG-1/evidence-tree").json()["blocks"]["summary"]
    assert row["summary_record_indexes"] == [2]
    named = [f"candidate::EV-1::MIXED::fuel_type::r{i}" for i in (1, 2)]
    preview = env["client"].get("/v1/engagements/ENG-1/documents/MIXED/accept-all/preview",
                                params={"field_keys": named}).json()
    assert preview["fields"] == named[:1]
    assert {"field": named[1], "reason": "reference_document"} in preview["skipped"]
    assert preview["values"] == preview["would_accept"] + len(preview["skipped"])


def _engagement_of_the_split(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    async def engagement(*_: Any) -> dict[str, Any]:
        return {"id": ENG, "org_id": ORG_A, "status": "active", "settings": {"facilities": [FACILITY]}}

    async def saved(_db: Any, _engagement: Any, document: dict[str, Any]) -> dict[str, Any]:
        return env["decisions"].get(document["document_id"]) or {}

    monkeypatch.setattr(engagement_service, "get_engagement", engagement)
    monkeypatch.setattr(reviews_api, "_saved_decision", saved)


def _new_record(env: dict[str, Any], *more: tuple[str, str]) -> Any:
    return env["client"].post("/v1/documents/MIXED/added-values", json={
        "field_name": "activity_quantity", "record_index": "new", "value": "12", "unit": "MMBtu",
        "more": [{"field_name": k, "value": v} for k, v in more]})


def test_a_new_record_that_would_be_filed_in_the_summary_documents_is_refused(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    _split(env, monkeypatch)  # the unassigned folder of the category was moved to the Summary documents
    _engagement_of_the_split(env, monkeypatch)
    response = _new_record(env)  # names no facility: it would go to that folder
    assert (response.status_code, response.json()) == (409, {"detail": "reference_document"}), response.text
    assert env["repository"].list_all() == []
    on_a_line = _new_record(env, ("fuel_type", "natural_gas"), ("facility_name", FACILITY["name"]))
    assert on_a_line.status_code == 201, on_a_line.text


def test_a_value_added_to_a_record_now_in_the_summary_documents_cannot_be_taken_back(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    _split(env, monkeypatch)
    _engagement_of_the_split(env, monkeypatch)
    moved = env["decisions"].pop("MIXED")
    added = env["client"].post("/v1/documents/MIXED/added-values", json={
        "field_name": "activity_quantity", "record_index": 2, "value": "12", "unit": "MMBtu", "note": "page 1"})
    assert added.status_code == 201, added.text
    env["decisions"]["MIXED"] = moved
    response = env["client"].delete(f"/v1/documents/MIXED/added-values/{added.json()['review_decision_id']}")
    assert (response.status_code, response.json()) == (409, {"detail": "reference_document"}), response.text


def test_a_document_wholly_in_the_summary_documents_counts_nothing_and_is_refused(env: dict[str, Any]) -> None:
    env["add"]("BOOK", _bill("BOOK", 2))
    env["decisions"]["BOOK"] = {"documentId": "BOOK", "placements": [{"from": "*", "to": BLOCK_SUMMARY}]}
    assert _totals(env) == {"accepted": 0, "to_review": 0}
    response = env["client"].post("/v1/engagements/ENG-1/documents/BOOK/accept-all", json={})
    assert (response.status_code, response.json()) == (409, {"detail": "reference_document"})
    assert env["repository"].list_all() == []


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
