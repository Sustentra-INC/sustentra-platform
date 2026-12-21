"""BE-15d: the red dot (``date_missing``) on Data Point Review, and the rule that nothing is accepted without a user.

A record with no accepted service period is ``date_missing``: a red dot, never a warning. Claire's rule:
no date is saved for that row, and whether to accept the quantity is the user's call. A rejected period counts as no
period. A period Sustentra's AI read and nobody has decided yet is not an accepted date, so it is missing too.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from backend.app.services.reviewed_evidence import group_reviewed_records
from backend.tests.services.test_calculation_lines import GAS_KC, _engagement, _gas, _tree_service
from backend.tests.services.test_engagement_recalculation_service import ORG, FakeStore, _own

PERIOD = ("service_period_start", "service_period_end")


def _schedule(store: FakeStore) -> dict[str, Any]:
    schedule = _tree_service(store).schedule(_engagement(), _own, GAS_KC)
    assert schedule is not None
    return schedule


def _decide(store: FakeStore, doc: str, field_name: str, decision: str | None, index: int = 1,
            value: Any = None) -> None:
    """Replace the decision on one field of a one-record document (None: undecided)."""

    candidate = f"{doc}:{index}:{field_name}"
    store.reviews[doc] = [r for r in store.reviews[doc] if r["candidate_id"] != candidate]
    if decision:
        item = next(i for i in store.results[doc][0]["items"] if i["candidate_id"] == candidate)
        store.reviews[doc].append({
            "candidate_id": candidate, "decision": decision, "org_id": ORG, "document_id": doc,
            "field_name": field_name, "reviewed_value": value if decision in ("accepted", "edited") else None,
            "reviewed_unit": None, "reviewer_note": "no" if decision == "rejected" else None,
            "candidate_snapshot": {k: v for k, v in item.items() if k != "record_index"}})


def _flags(schedule: dict[str, Any]) -> dict[str, tuple[bool, bool]]:
    rows = {r["document_id"]: r["date_missing"] for r in schedule["rows"]}
    values = {v["document_id"]: v["date_missing"] for v in schedule["values"]}
    return {d: (rows[d], values[d]) for d in rows}


def test_an_undated_bill_shows_date_missing_and_it_is_not_a_warning() -> None:
    store = FakeStore()
    store.add_document("DATED", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-01-31")])
    store.add_document("NONE", "CT-S1-FUELQTY", [_gas(50, None, None)])  # type: ignore[arg-type]
    schedule = _schedule(store)
    assert _flags(schedule) == {"DATED": (False, False), "NONE": (True, True)}
    row = next(r for r in schedule["rows"] if r["document_id"] == "NONE")
    assert row["date"]["start"] is None and row["date"]["end"] is None  # no date is saved for the row
    # nothing in the row's own warning lists: the quantity is accepted and nothing else is awaited or rejected
    assert row["accepted"] is True and row["waiting_on"] == [] and row["rejected_fields"] == []
    assert row["decision"] == "accepted"


def test_the_flag_is_a_plain_bool_present_on_every_row_and_value() -> None:
    store = FakeStore()
    store.add_document("A", "CT-S1-FUELQTY", [_gas(1)], decision=None)
    schedule = _schedule(store)
    assert all(type(r["date_missing"]) is bool for r in schedule["rows"])
    assert all(type(v["date_missing"]) is bool for v in schedule["values"])


def test_only_the_undated_record_of_a_multi_record_file_is_flagged() -> None:
    store = FakeStore()
    store.add_document("TWO", "CT-S1-FUELQTY", [_gas(100), _gas(40, None, None)])  # type: ignore[arg-type]
    schedule = _schedule(store)
    assert [(r["record_key"], r["date_missing"]) for r in schedule["rows"]] == [("TWO:1", False), ("TWO:2", True)]
    assert sorted((v["quantity"], v["date_missing"]) for v in schedule["values"]) == [(40, True), (100, False)]


@pytest.mark.parametrize("start,end", [("2025-01-01", None), (None, "2025-01-31")])
def test_a_one_sided_period_is_not_date_missing(start: str | None, end: str | None) -> None:
    store = FakeStore()
    store.add_document("HALF", "CT-S1-FUELQTY", [_gas(10, start, end)])  # type: ignore[arg-type]
    assert _flags(_schedule(store)) == {"HALF": (False, False)}


def test_a_rejected_period_counts_as_undated_and_the_quantity_can_still_be_accepted() -> None:
    store = FakeStore()
    store.add_document("REJ", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-01-31")])
    assert _flags(_schedule(store)) == {"REJ": (False, False)}
    for name in PERIOD:
        _decide(store, "REJ", name, "rejected")
    schedule = _schedule(store)
    assert _flags(schedule) == {"REJ": (True, True)}
    # the user may still accept the quantity: the row keeps counting, the period is the red dot
    row = schedule["rows"][0]
    assert row["accepted"] is True and row["activity_quantity"]["value"] == 100
    assert schedule["calculated"] is True


def test_one_rejected_side_leaves_the_other_so_the_record_is_dated() -> None:
    store = FakeStore()
    store.add_document("R1", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-01-31")])
    _decide(store, "R1", "service_period_end", "rejected")
    assert _flags(_schedule(store)) == {"R1": (False, False)}


def test_an_accepted_empty_period_is_still_missing_and_an_edited_one_is_present() -> None:
    store = FakeStore()
    store.add_document("EMPTY", "CT-S1-FUELQTY", [_gas(10, None, None)])  # type: ignore[arg-type]
    assert _flags(_schedule(store)) == {"EMPTY": (True, True)}  # accepted with nothing to accept
    _decide(store, "EMPTY", "service_period_start", "accepted", value="2025-03-01")
    assert _flags(_schedule(store)) == {"EMPTY": (False, False)}


def test_an_undecided_ai_period_is_not_an_accepted_date_so_it_is_missing() -> None:
    store = FakeStore()
    store.add_document("AI", "CT-S1-FUELQTY", [_gas(10, "2025-01-01", "2025-01-31")])
    for item in store.results["AI"][0]["items"]:
        if item["field_name"] in PERIOD:
            item["validation_flags"] = ["ai_suggested"]
    for name in PERIOD:
        _decide(store, "AI", name, None)
    assert _flags(_schedule(store)) == {"AI": (True, True)}
    # ... and it is still hidden from every reader: no date is shown for the row
    assert _schedule(store)["rows"][0]["date"]["start"] is None
    # accepting the AI reading makes the record dated
    for name, value in zip(PERIOD, ("2025-01-01", "2025-01-31")):
        _decide(store, "AI", name, "accepted", value=value)
    assert _flags(_schedule(store)) == {"AI": (False, False)}


def _case_store(case: str, quantity_decided: bool, start: str = "2025-01-01", end: str = "2025-01-31") -> FakeStore:
    """One bill whose period is, by ``case``: none (no date), rejected, ai (suggested, undecided), ai_then_rejected,
    rule_read (read by the rules, undecided), accepted, edited, or half (start accepted, end an undecided AI one)."""

    store = FakeStore()
    store.add_document("D", "CT-S1-FUELQTY", [_gas(10, None, None) if case == "none" else  # type: ignore[arg-type]
                                              _gas(10, start, end)])
    values = dict(zip(PERIOD, (start, end)))

    def suggest(*names: str) -> None:
        for item in store.results["D"][0]["items"]:
            if item["field_name"] in names:
                item["validation_flags"] = ["ai_suggested"]

    for name in PERIOD:  # the fixture accepts everything: start from "nobody has decided the period"
        _decide(store, "D", name, None)
    if case == "rejected":
        for name in PERIOD:
            _decide(store, "D", name, "rejected")
    elif case in ("ai", "ai_then_rejected"):
        suggest(*PERIOD)
        for name in PERIOD:
            _decide(store, "D", name, "rejected" if case == "ai_then_rejected" else None)
    elif case in ("accepted", "edited"):
        for name in PERIOD:
            _decide(store, "D", name, case, value=values[name])
    elif case == "half":
        suggest("service_period_end")
        _decide(store, "D", "service_period_start", "accepted", value=start)
    if not quantity_decided:
        _decide(store, "D", "activity_quantity", None)
    return store


CASES = [("none", True), ("rejected", True), ("ai", True), ("ai_then_rejected", True),
         ("rule_read", False), ("accepted", False), ("edited", False), ("half", False)]


def _accept_all_held(case: str, include_flagged: bool = False) -> set[str]:
    from backend.app.services.review_bulk_service import DATE_MISSING, plan_accept_all

    store = _case_store(case, quantity_decided=False)
    for item in store.results["D"][0]["items"]:  # ids as the review screen builds them
        old = item["candidate_id"]
        item.update(evidence_id="EV-1", document_id="D", display_label=item["field_name"],
                    candidate_id=f"candidate::EV-1::D::{item['field_name']}::r1")
        for review in store.reviews["D"]:
            if review["candidate_id"] == old:
                review["candidate_id"] = item["candidate_id"]
    plan = plan_accept_all(store.results["D"], store.reviews["D"], document_id="D", include_flagged=include_flagged)
    return {s["field"].split("::")[-2] for s in plan.skipped if s["reason"] == DATE_MISSING}


@pytest.mark.parametrize(("case", "missing"), CASES)
def test_one_definition_of_date_missing_across_step1_evidence_and_accept_all(case: str, missing: bool) -> None:
    from backend.tests.services.test_engagement_recalculation_service import _service

    store = _case_store(case, quantity_decided=True)
    # the Evidence tree: the row and the value flags
    assert _flags(_schedule(store)) == {"D": (missing, missing)}
    # the Step 1 row of the calculation line
    response = _service(store).recalculate(_engagement(), _own)
    if case == "rule_read":  # E6: a period the rules read and nobody accepted holds the record back: no row
        assert response["calculation_lines"] == [] and [i["fields"] for i in response["awaiting_review"]] == [
            ["service_period_start", "service_period_end"]]
    else:
        (line,) = response["calculation_lines"]
        (row,) = line["step1"]["rows"]
        assert row["date_missing"] is missing
    # accept-all holds the quantity of an undated record, and only that
    assert _accept_all_held(case) == ({"activity_quantity"} if missing else set())
    # and the data-quality check N-003 says the same
    quality = _service(store).recalculate(_engagement(), _own)["quality_checks"]
    assert any(f["check"] == "N-003" and "no accepted service period" in f["message"] for f in quality) is missing


@pytest.mark.parametrize("case", ["ai", "ai_then_rejected", "none"])
def test_include_flagged_releases_the_hold(case: str) -> None:
    assert _accept_all_held(case) == {"activity_quantity"}
    assert _accept_all_held(case, include_flagged=True) == set()


@pytest.mark.parametrize("case", ["rejected", "ai"])
def test_a_period_nobody_accepted_carries_no_crossing_facts_on_step1(case: str) -> None:
    from backend.tests.services.test_engagement_recalculation_service import _service

    # 15 Dec 2024 to 15 Jan 2025 crosses the reporting year when the dates are accepted ...
    crossing = _case_store("accepted", True, "2024-12-15", "2025-01-15")
    (line,) = _service(crossing).recalculate(_engagement(), _own)["calculation_lines"]
    (row,) = line["step1"]["rows"]
    assert row["crosses_period"] is True and row["date_missing"] is False
    # ... but a rejected or undecided-AI period is no date: no crossing, no boundary, and no proration flag
    store = _case_store(case, True, "2024-12-15", "2025-01-15")
    result = _service(store).recalculate(_engagement(), _own)
    (line,) = result["calculation_lines"]
    (row,) = line["step1"]["rows"]
    assert row["date_missing"] is True and row["crosses_period"] is False and row["outside_period"] is False
    assert row["period_boundary"] is None and "crosses_reporting_period" not in str(line["step1"])
    assert row["counted_quantity"] == pytest.approx(10.0, rel=1e-12)  # the quantity counts as before


def test_an_accepted_undated_quantity_counts_in_full() -> None:
    from backend.tests.services.test_engagement_recalculation_service import _service

    store = FakeStore()
    store.add_document("A", "CT-S1-FUELQTY", [_gas(100, None, None)])  # type: ignore[arg-type]
    result = _service(store).recalculate(_engagement(), _own)
    assert result["awaiting_review"] == []
    (line,) = result["calculation_lines"]
    (row,) = line["step1"]["rows"]
    # hand-worked: no service period, so the whole accepted quantity counts (share 1.0): 100 MMBtu
    assert (row["review"], row["share_in_period"]) == ("accepted", 1.0)
    assert row["counted_quantity"] == pytest.approx(100.0, rel=1e-12)
    assert line["step1"]["total"]["quantity"] == pytest.approx(100.0, rel=1e-12)


def test_the_record_helper_matches_the_rule() -> None:
    item = lambda name, value, flags=None: {  # noqa: E731
        "candidate_id": f"c::{name}", "field_name": name, "normalized_value": value, "unit": None,
        "record_index": None, "validation_flags": flags or []}
    doc = {"document_id": "X", "file_name": "X.pdf"}
    (undated,) = group_reviewed_records(doc, "CT-S1-FUELQTY", [item("service_period_start", None)], [])
    assert undated.date_missing and undated.missing_dates() == ["start", "end"]
    (half,) = group_reviewed_records(doc, "CT-S1-FUELQTY", [item("service_period_start", "2025-01-01")], [])
    assert not half.date_missing and half.missing_dates() == ["end"]
    (junk,) = group_reviewed_records(doc, "CT-S1-FUELQTY", [item("service_period_start", "not a date")], [])
    assert junk.date_missing  # an unreadable date is no date
    (mobile,) = group_reviewed_records(doc, "CT-S1-MOBFUEL", [item("transaction_date", "2025-02-02")], [])
    assert not mobile.date_missing
    (mobile_none,) = group_reviewed_records(doc, "CT-S1-MOBFUEL", [item("fuel_type", "diesel")], [])
    assert mobile_none.date_missing


# --- no code path accepts a value without a user action ------------------------------------------
APP = Path(__file__).resolve().parents[2] / "app"
# The only modules that write a review decision, and what makes each one a user action.
DECISION_WRITERS = {
    "api/reviews.py",        # PUT /evidence/{id}/fields/{field}/review: one click, by a signed-in writer
    "api/review_bulk.py",    # POST .../accept-all: a user starts it; holds AI readings, warnings and undated records
    "api/added_values.py",   # B-1 POST/DELETE .../added-values: a signed-in writer highlights a value on the page
    "api/document_record.py",  # PRO-101 POST .../record/accept and undo: a signed-in writer accepts the record
}
# Modules allowed to build an "edited"/"accepted" record by hand: the service itself, and the B-1 highlighter route,
# whose "edited" record is a signed-in writer's own highlight, saved through ReviewDecisionService.submit_decisions, and
# the PRO-101 record route, whose Accept passes a signed-in writer's entries to ReviewDecisionService.submit_locked (the
# service builds and validates every record, as for the highlighter).
HAND_BUILT_OK = {"services/review_decision_service.py", "api/added_values.py", "api/document_record.py"}
WRITE_CALLS = {"submit_decision", "submit_decisions", "submit_locked", "accept_document", "prepare_accepts", "_decision_record"}


def _calls(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
            if name in WRITE_CALLS:
                out.add(name)
    return out


def _writes_accepted_literal(path: Path) -> bool:
    """A dict literal ``{"decision": "accepted"|"edited"}``: a decision record built by hand."""

    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (isinstance(key, ast.Constant) and key.value == "decision"
                        and isinstance(value, ast.Constant) and value.value in ("accepted", "edited")):
                    return True
    return False


def test_only_the_two_user_routes_write_review_decisions() -> None:
    """The rules, the AI readers, the extractors and the recalculation never write a decision."""

    callers = {}
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP).as_posix()
        if rel == "services/review_decision_service.py":
            continue  # the service itself: it defines the writes
        found = _calls(path)
        if found:
            callers[rel] = found
        assert not _writes_accepted_literal(path) or rel in HAND_BUILT_OK, \
            f"{rel} builds an accepted decision by hand"
    assert set(callers) == DECISION_WRITERS, callers


def test_nothing_in_the_app_imports_the_smoke_scripts_or_fixtures() -> None:
    """The smoke scripts accept values to exercise the stores; the app must never import them."""

    for path in sorted(APP.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "backend.scripts" not in text and "backend.tests" not in text and "demo-backend" not in text, path


def test_an_extracted_or_ai_read_value_is_unreviewed_and_counts_for_nothing_until_a_user_decides() -> None:
    items = [
        {"candidate_id": "c::q", "field_name": "activity_quantity", "normalized_value": 10, "unit": "MMBtu",
         "record_index": None, "validation_flags": []},
        {"candidate_id": "c::f", "field_name": "fuel_type", "normalized_value": "natural_gas", "unit": None,
         "record_index": None, "validation_flags": ["ai_suggested"]},
    ]
    (record,) = group_reviewed_records({"document_id": "X", "file_name": "X.pdf"}, "CT-S1-FUELQTY", items, [])
    assert {f.status for f in record.fields.values()} == {"unreviewed"}
    assert record.reviewed("activity_quantity") is None and record.reviewed("fuel_type") is None
    assert record.best("fuel_type") is None  # the AI reading is hidden until it is accepted


def test_reading_a_document_the_schedule_and_the_recalculation_write_no_decision() -> None:
    store = FakeStore()
    store.add_document("A", "CT-S1-FUELQTY", [_gas(100)], decision=None)
    schedule = _schedule(store)
    assert store.reviews["A"] == [] and schedule["rows"][0]["accepted"] is False
    assert schedule["rows"][0]["decision"] == "not_reviewed" and schedule["calculated"] is False
