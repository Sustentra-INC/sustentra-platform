"""Issues, Resolve and Accept blocked while an issue is open (B1), through the real app and Postgres RLS. The company's
workbook is seeded the way a locate run stores it. No AI call is made anywhere in this file.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest

from backend.app.services.company_column.rules import EF_SOURCE_FAR
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_MEMBER,
    BASE,
    ORG_A,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.db.test_methodology_box_actions_db import accept_box, gas_total, rows_of, sug
from backend.tests.db.test_methodology_boxes_db import decided, seed
from backend.tests.db.test_methodology_review import act, add_row, no_known_values, record, review, suggest  # noqa: F401 - no_known_values is an autouse fixture

FACTOR = "factor:scope1"


def resolve(eid: str, field_id: str, body: Any = None, token: str = "a_member") -> Any:
    return call("POST", f"{BASE}/{eid}/methodology-review/{field_id}/resolve", token, body)


def issue(eid: str, field_id: str) -> Any:
    return record_issue(review(eid).json()["fields"], field_id)


def record_issue(fields: list[dict[str, Any]], field_id: str) -> Any:
    return next(f for f in fields if f["field_id"] == field_id)["issue"]


def workbook(eid: str, found: dict[str, Any], seq: int = 1, far: bool = False) -> None:
    """What a locate run stored for the company's workbook: the engagement-wide values."""

    event = {"line_key": "company-workbook", "stream": "company|located|", "target": "company", "target_id": "located",
             "side": None, "seq": seq,
             "record": {"document_id": "WB-1", "file_name": "company.xlsx", "located_at": "2026-12-04T12:00:00Z",
                        "by": {"name": "Rita", "login": "r"}, "ai": "off", "read_in_part": False,
                        "found": {k: {"value": v, "origin": "rules",
                                      "reason": "the text naming the emission factor source" + (EF_SOURCE_FAR if far else "")}
                                  for k, v in found.items()}, "not_found": [],
                        "ambiguous": {}}}
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by) "
        "VALUES ($1, $2, 'calc_line', $3, $4::jsonb, $5, $5) ON CONFLICT (engagement_id, kind, item_key) "
        "DO UPDATE SET payload = EXCLUDED.payload",
        ORG_A, uuid.UUID(eid), f"company-located:{seq}", json.dumps(event), A_MEMBER))


def factor_row(eid: str, database: str, edition: str) -> str:
    field_id = add_row(eid, FACTOR).json()["field"]["field_id"]
    assert act(eid, field_id, "edit", {"value": {"database": database, "edition": edition, "source_id": None}}).status_code == 200
    return field_id


def events(action: str) -> list[dict[str, Any]]:
    rows = asyncio.run(_admin("SELECT metadata::text AS metadata FROM audit_logs WHERE event_type = 'methodology_decision' "
                              "ORDER BY created_at, id"))
    return [m for m in (json.loads(r["metadata"]) for r in rows) if m["action"] == action]


# --- Mismatch ---------------------------------------------------------------------------------------------------------

def test_a_factor_row_that_names_another_database_year_than_the_workbook_shows_a_mismatch() -> None:
    eid = create()["id"]
    workbook(eid, {"ef_source": "EPA GHG Emission Factors Hub 2024"})
    field_id = factor_row(eid, "EPA GHG Emission Factors Hub", "2025")
    shown = issue(eid, field_id)
    assert shown == {"code": "mismatch", "resolved": False, "resolved_by": None, "resolved_at": None,
                     "message": "The company's statement names 'EPA GHG Emission Factors Hub 2025', but its own workbook "
                                "cites 'EPA GHG Emission Factors Hub 2024'. Check which database the company used."}
    other = factor_row(eid, "40 CFR Part 98 Subpart C", "")
    assert issue(eid, other)["code"] == "mismatch" and issue(eid, field_id)["code"] == "mismatch"  # none agrees
    same = factor_row(eid, "EPA Hub", "2024")
    # one Scope 1 row agrees with the workbook (the same database and year, worded differently): no row has an issue
    assert issue(eid, same) is None and issue(eid, field_id) is None and issue(eid, other) is None


def test_a_scope_2_factor_row_never_has_a_mismatch_and_cannot_be_resolved() -> None:
    eid = create()["id"]
    workbook(eid, {"ef_source": "EPA GHG Emission Factors Hub 2025"})
    scope2 = add_row(eid, "factor:scope2").json()["field"]["field_id"]
    assert act(eid, scope2, "edit", {"value": {"database": "eGRID", "edition": "2023", "source_id": None}}).status_code == 200
    assert issue(eid, scope2) is None
    assert resolve(eid, scope2).status_code == 409
    assert act(eid, scope2, "accept").status_code == 200


def test_a_workbook_source_found_away_from_the_factor_rows_raises_nothing() -> None:
    eid = create()["id"]
    workbook(eid, {"ef_source": "40 CFR Part 98"}, far=True)
    field_id = factor_row(eid, "EPA Hub", "2025")
    assert issue(eid, field_id) is None


def test_a_gwp_row_for_refrigerants_only_is_not_compared_with_the_workbook() -> None:
    eid = create()["id"]
    workbook(eid, {"gwp.CH4": 25, "gwp.N2O": 298})
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "100-year", "applies_to": "HFC refrigerants only"}))
    assert issue(eid, "gwp") is None


def test_a_gwp_row_that_names_another_ar_than_the_workbooks_values_shows_a_mismatch() -> None:
    eid = create()["id"]
    workbook(eid, {"gwp.CH4": 25, "gwp.N2O": 298})
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "100-year"}))
    shown = issue(eid, "gwp")
    assert shown["code"] == "mismatch" and shown["resolved"] is False
    assert shown["message"] == ("The company's statement names AR5, but the GWP values in its workbook (CH4 25, N2O 298) "
                                "are AR4. Check which AR the company used.")
    assert act(eid, "gwp", "edit", {"value": {"set": "AR4", "horizon": "100-year", "applies_to": ""}}).status_code == 200
    assert issue(eid, "gwp") is None


def test_with_no_workbook_or_one_that_cites_nothing_no_issue_is_raised() -> None:
    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "100-year"}))
    field_id = factor_row(eid, "EPA Hub", "2025")
    fields = review(eid).json()["fields"]
    assert record_issue(fields, "gwp") is None and record_issue(fields, field_id) is None
    assert all(f["issue"] is None for f in fields)  # every row carries the key
    workbook(eid, {"activity.total": 5})  # a workbook that says nothing about the database or the GWPs
    fields = review(eid).json()["fields"]
    assert record_issue(fields, "gwp") is None and record_issue(fields, field_id) is None
    assert accept_box(eid, "gwp").status_code == 200  # nothing stops the box


# --- Not 100-year -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("horizon, raised", [("20-year", True), ("500-year", True), ("100-year", False), ("Not stated", False)])
def test_a_20_or_500_year_horizon_raises_not_100_year_and_not_stated_raises_nothing(horizon: str, raised: bool) -> None:
    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": horizon}))
    shown = issue(eid, "gwp")
    if raised:
        assert shown["code"] == "not_100_year" and shown["resolved"] is False
        assert shown["message"] == f"The time horizon is {horizon}. Sustentra calculates with 100-year GWP values only."
    else:
        assert shown is None


# --- Resolve ------------------------------------------------------------------------------------------------------------

def test_resolve_records_who_when_and_the_note_logs_it_and_leaves_the_decision_alone() -> None:
    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "20-year"}))
    before = record(eid, "gwp")
    resolved = resolve(eid, "gwp", {"note": "The company confirmed the 20-year values are for information."})
    assert resolved.status_code == 200, resolved.text
    body = resolved.json()
    assert body["issue"]["resolved"] is True and body["issue"]["code"] == "not_100_year"
    assert body["issue"]["resolved_by"]["login"] and body["issue"]["resolved_at"]
    stored = record(eid, "gwp")
    assert stored["decision"] == before["decision"] is None and stored["suggestion"] == before["suggestion"]
    event = stored["history"][-1]
    assert event["action"] == "resolve" and event["code"] == "not_100_year" and event["fingerprint"]
    assert event["note"] == "The company confirmed the 20-year values are for information."
    assert event["by"] == body["issue"]["resolved_by"] and event["at"] == body["issue"]["resolved_at"]
    assert issue(eid, "gwp")["resolved"] is True
    [logged] = events("resolve")
    assert logged["field_id"] == "gwp" and "confirmed" not in json.dumps(logged)  # never the note


def test_resolve_without_a_note_and_the_refusals() -> None:
    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "500-year"}))
    assert resolve(eid, "gwp", {"note": "x" * 501}).status_code == 422
    assert resolve(eid, "gwp", {"by": "Someone"}).status_code == 422
    assert resolve(eid, "gwp").status_code == 200
    assert "note" not in record(eid, "gwp")["history"][-1]
    again = resolve(eid, "gwp")
    assert again.status_code == 409 and "no open issue" in again.json()["detail"]
    assert resolve(eid, "exclusion:inventory").status_code == 409  # a field that cannot have an issue
    assert resolve(eid, "not_a_field").status_code == 404
    assert resolve(eid, "gwp", token="b_member").status_code == 404
    assert resolve(eid, "gwp", token="provider").status_code == 403
    assert len(events("resolve")) == 1


def test_a_resolved_issue_reopens_when_the_row_or_the_workbook_changes() -> None:
    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "20-year"}))
    assert resolve(eid, "gwp").status_code == 200 and issue(eid, "gwp")["resolved"] is True
    assert act(eid, "gwp", "edit", {"value": {"set": "AR5", "horizon": "500-year", "applies_to": ""}}).status_code == 200
    reopened = issue(eid, "gwp")
    assert reopened["code"] == "not_100_year" and reopened["resolved"] is False and reopened["resolved_by"] is None

    workbook(eid, {"ef_source": "EPA Hub 2024"})
    field_id = factor_row(eid, "EPA Hub", "2025")
    assert resolve(eid, field_id).status_code == 200 and issue(eid, field_id)["resolved"] is True
    workbook(eid, {"ef_source": "40 CFR Part 98 Subpart C"}, seq=2)  # the workbook now cites something else
    assert issue(eid, field_id)["resolved"] is False
    assert resolve(eid, field_id, {"note": "Checked again"}).status_code == 200 and issue(eid, field_id)["resolved"] is True


# --- Accept ---------------------------------------------------------------------------------------------------------------

def test_a_single_accept_on_a_line_with_an_open_issue_is_refused_until_resolved_and_then_the_verifier_accepts() -> None:
    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "20-year"}))
    refused = act(eid, "gwp", "accept")
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["code"] == "line_has_open_issue" and detail["field_id"] == "gwp" and detail["issue"]["code"] == "not_100_year"
    assert record(eid, "gwp")["decision"] is None  # nothing was saved
    assert act(eid, "gwp", "edit", {"value": {"set": "AR5", "horizon": "20-year", "applies_to": ""}}).status_code == 200
    assert act(eid, "gwp", "accept").status_code == 409  # an edited value with the issue is refused too
    assert resolve(eid, "gwp").status_code == 200
    assert record(eid, "gwp")["decision"]["status"] == "edited"  # Resolve decided nothing
    accepted = act(eid, "gwp", "accept")
    assert accepted.status_code == 200 and accepted.json()["decision"]["status"] == "accepted"
    assert accepted.json()["issue"]["resolved"] is True


def test_accepting_a_box_is_a_409_listing_the_lines_while_any_line_has_an_open_issue() -> None:
    eid = create()["id"]
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "20-year"}))
    row = add_row(eid, "gwp").json()["field"]["field_id"]
    assert act(eid, row, "edit", {"value": {"set": "AR5", "horizon": "500-year", "applies_to": ""}}).status_code == 200
    refused = accept_box(eid, "gwp")
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["code"] == "box_has_open_issues" and detail["box"] == "gwp"
    assert [(ln["field_id"], ln["code"]) for ln in detail["lines"]] == [("gwp", "not_100_year"), (row, "not_100_year")]
    assert all(ln["label"] and ln["message"] for ln in detail["lines"]) and detail["message"]
    assert record(eid, "gwp")["decision"] is None and record(eid, row)["decision"]["status"] == "edited"  # nothing was saved
    assert not asyncio.run(_admin("SELECT 1 FROM audit_logs WHERE event_type = 'methodology_box_accepted'"))

    assert resolve(eid, "gwp").status_code == 200
    still = accept_box(eid, "gwp")
    assert still.status_code == 409 and [ln["field_id"] for ln in still.json()["detail"]["lines"]] == [row]
    assert resolve(eid, row).status_code == 200
    # resolved: the box accepts the rows, but two 20 or 500 year sets would stop the calculation, so each is left for its own Accept
    done = accept_box(eid, "gwp")
    assert done.status_code == 409 and done.json()["detail"]["code"] == "nothing_to_accept"
    assert {s["code"] for s in done.json()["detail"]["skipped"]} == {"needs_single_choice"}
    assert act(eid, "gwp", "accept").status_code == 200  # the verifier still clicks Accept


def test_a_factor_box_is_stopped_by_a_mismatch_and_accepts_once_it_is_resolved() -> None:
    eid = create()["id"]
    workbook(eid, {"ef_source": "EPA Hub 2024"})
    bad = factor_row(eid, "EPA Hub", "2025")
    also_bad = factor_row(eid, "40 CFR Part 98 Subpart C", "")
    refused = accept_box(eid, "factors_scope1")
    assert refused.status_code == 409 and {ln["field_id"] for ln in refused.json()["detail"]["lines"]} == {bad, also_bad}
    assert {ln["code"] for ln in refused.json()["detail"]["lines"]} == {"mismatch"}
    assert resolve(eid, bad).status_code == 200
    assert accept_box(eid, "factors_scope1").status_code == 409  # the other one is still open
    assert resolve(eid, also_bad).status_code == 200
    done = accept_box(eid, "factors_scope1")
    assert done.status_code == 200 and set(done.json()["accepted"]) == {bad, also_bad}
    assert all(f["issue"] is None or f["issue"]["resolved"] for f in done.json()["fields"])


def test_one_resolve_clears_every_open_issue_of_the_row() -> None:
    eid = create()["id"]
    workbook(eid, {"gwp.CH4": 25, "gwp.N2O": 298})
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "20-year"}))
    assert issue(eid, "gwp")["code"] == "not_100_year"
    body = resolve(eid, "gwp").json()
    assert body["issue"]["resolved"] is True
    stored = record(eid, "gwp")
    assert [e["code"] for e in stored["history"] if e["action"] == "resolve"] == ["not_100_year", "mismatch"]
    assert resolve(eid, "gwp").status_code == 409  # nothing is left open


def test_a_line_accepted_before_issues_existed_keeps_its_red_box_but_does_not_block_the_box() -> None:
    eid = create()["id"]
    workbook(eid, {"gwp.CH4": 25, "gwp.N2O": 298})
    seed(eid, "gwp", decided({"set": "AR5", "horizon": "100-year"}))
    row = "gwp:ab12cd34ef56"
    # the same set as the general one (Claire's Q5: a different refrigerant set would be a second set, left unaccepted)
    suggest(eid, row, sug({"set": "AR5", "horizon": "100-year", "applies_to": "HFC refrigerants only"}))
    assert issue(eid, "gwp")["resolved"] is False  # still shown
    done = accept_box(eid, "gwp")
    assert done.status_code == 200 and done.json()["accepted"] == [row]
    assert resolve(eid, "gwp").status_code == 200 and issue(eid, "gwp")["resolved"] is True  # Resolve still clears it


# --- the numbers --------------------------------------------------------------------------------------------------------------

def test_resolving_changes_no_number_and_the_calculation_never_reads_it() -> None:
    eid = create()["id"]
    workbook(eid, {"gwp.CH4": 25, "gwp.N2O": 298})
    suggest(eid, "gwp", sug({"set": "AR5", "horizon": "100-year"}))
    assert act(eid, "gwp", "edit", {"value": {"set": "AR5", "horizon": "100-year", "applies_to": ""}}).status_code == 200
    assert issue(eid, "gwp")["code"] == "mismatch"
    assert act(eid, "gwp", "accept").status_code == 409
    # nothing accepted: no CO2e (Claire's Q2), and Resolve does not accept
    assert gas_total(rows_of(eid)) == (None, None, None)
    assert resolve(eid, "gwp").status_code == 200
    assert gas_total(rows_of(eid)) == (None, None, None)  # resolved but not accepted: still nothing
    assert act(eid, "gwp", "accept").status_code == 200
    # the company's AR5 is what is accepted, whatever the workbook says: AR5 values
    assert gas_total(rows_of(eid)) == pytest.approx((3448.9, 1.82, 1.7225))
    without_history = {k: {**v, "history": [e for e in v["history"] if e.get("action") != "resolve"]} for k, v in rows_of(eid).items()}
    assert gas_total(without_history) == pytest.approx(gas_total(rows_of(eid)))
