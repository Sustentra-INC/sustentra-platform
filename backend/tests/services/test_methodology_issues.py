"""Issues on Methodology rows (pure): Mismatch against the company's own workbook, Not 100-year, Resolve and the reopening.
The same behaviour through the app and Postgres is in ``tests/db/test_methodology_issues_db.py``."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services import methodology_boxes as boxes
from backend.app.services import methodology_issues as issues
from backend.app.services import review_field
from backend.app.services.company_column.rules import EF_SOURCE_FAR
from backend.app.services.request_service import Actor

ACTOR = Actor(user_id="u1", name="Ada Admin", login="ada@acme.test")
NOW = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)
FACTOR = "factor:scope1:ab12cd34ef56"
GWP_ROW = "gwp:ab12cd34ef56"


def row(field_id: str, value: Any, status: str | None = None) -> dict[str, Any]:
    decision = {"status": status, "value": value, "by": {"name": "A", "login": "a"}, "at": "x"} if status else None
    return {"field_id": field_id, "suggestion": None if status else {"value": value, "quote": "q"},
            "decision": decision, "history": []}


def facts(ef_source: str | None = None, **gwp: float) -> dict[str, Any]:
    return {"ef_source": ef_source, "gwp": gwp}


def state(found: dict[str, Any] | None = None, decisions: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"located": {"found": {k: {"value": v} for k, v in (found or {}).items()}}, "decisions": decisions or {}}


def codes(field_id: str, record: dict[str, Any], f: dict[str, Any] | None) -> list[str]:
    return [i.code for i in issues.issues_of(field_id, record, f)]


# --- Mismatch: the emission factor database and year -------------------------------------------------------------------

@pytest.mark.parametrize("row_words, cited, mismatch", [
    (("EPA GHG Emission Factors Hub", "2025"), "EPA Hub 2024", True),  # the year differs
    (("EPA GHG Emission Factors Hub", "2025"), "EPA GHG Emission Factors Hub (2025)", False),  # the same words, said differently
    (("EPA Emission Factors Hub", "2025"), "40 CFR Part 98 Subpart C", True),  # the database differs
    (("40 CFR Part 98 Subpart C", ""), "40 CFR 98, Table C-1", False),
    (("EPA Hub", "2025"), "DEFRA 2025", True),  # a database no loaded source is: the families are compared
    (("DEFRA", "2024"), "UK Government DEFRA 2025", True),  # the same family, a different year
    (("DEFRA", "2025"), "DEFRA conversion factors 2025", False),
    (("EPA Hub", ""), "EPA Hub 2025", False),  # a year only one side gives is not a disagreement
    (("Some in-house table", "2025"), "EPA Hub 2025", False),  # a name that cannot be placed says nothing
    (("EPA Hub", "2025"), "EPA Hub 2025 and 40 CFR Part 98", False),  # a cited text that names two databases says nothing
    (("EPA Hub", "2025"), "EPA Hub 2025, IPCC AR5", False),  # the AR is not the database
])
def test_a_factor_row_and_the_workbook_that_name_different_databases_or_years_are_a_mismatch(
        row_words: tuple[str, str], cited: str, mismatch: bool) -> None:
    record = row(FACTOR, {"database": row_words[0], "edition": row_words[1]})
    assert codes(FACTOR, record, facts(cited)) == (["mismatch"] if mismatch else [])


def test_the_message_says_what_each_side_names_in_plain_words() -> None:
    record = row(FACTOR, {"database": "EPA Hub", "edition": "2025"})
    [issue] = issues.issues_of(FACTOR, record, facts("EPA Hub 2024"))
    assert issue.message == ("The company's statement names 'EPA Hub 2025', but its own workbook cites 'EPA Hub 2024'. "
                             "Check which database the company used.")


@pytest.mark.parametrize("no_workbook", [None, {}, facts(None), facts("   ")])
def test_no_workbook_or_a_workbook_that_cites_nothing_raises_no_issue(no_workbook: dict[str, Any] | None) -> None:
    assert codes(FACTOR, row(FACTOR, {"database": "EPA Hub", "edition": "2025"}), no_workbook) == []
    assert codes("gwp", row("gwp", {"set": "AR5", "horizon": "100-year"}), no_workbook) == []
    assert issues.workbook_facts(None) == {"ef_source": None, "gwp": {}}


def test_a_row_with_nothing_stated_a_rejected_row_and_a_removed_row_raise_nothing() -> None:
    assert codes(FACTOR, row(FACTOR, {"database": "", "edition": ""}), facts("EPA Hub 2024")) == []
    assert codes(FACTOR, row(FACTOR, {"database": "EPA Hub", "edition": "2025"}, "rejected"), facts("EPA Hub 2024")) == []
    gone = {**row(FACTOR, {"database": "EPA Hub", "edition": "2025"}), "removed": True}
    assert codes(FACTOR, gone, facts("EPA Hub 2024")) == []


def test_other_fields_never_have_an_issue() -> None:
    assert not issues.has_issues("category:scope1:stationary") and not issues.has_issues("base_year:year")
    assert codes("reporting_period", row("reporting_period", {"database": "EPA Hub 2025"}), facts("EPA Hub 2024")) == []


def test_the_value_an_issue_looks_at_is_the_decisions_else_the_suggestions() -> None:
    edited = row(FACTOR, {"database": "EPA Hub", "edition": "2024"}, "edited")
    assert codes(FACTOR, edited, facts("EPA Hub 2024")) == []
    pending_with_suggestion = row(FACTOR, {"database": "EPA Hub", "edition": "2025"})
    assert codes(FACTOR, pending_with_suggestion, facts("EPA Hub 2024")) == ["mismatch"]


# --- Mismatch: the AR ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("workbook, implied", [
    ({"CH4": 25, "N2O": 298}, "AR4"), ({"CH4": 28, "N2O": 265}, "AR5"), ({"CH4": 27, "N2O": 273}, "AR6"),
    ({"CH4": 29.8, "N2O": 273}, "AR6"), ({"CH4": 28}, "AR5"), ({"N2O": 273}, "AR6"),
    ({"CH4": 25, "N2O": 265}, None),  # two sets: nothing can be said
    ({"CH4": 31, "N2O": 265}, None),  # a value no set has
    ({}, None),
])
def test_the_set_the_workbooks_gwp_values_imply(workbook: dict[str, float], implied: str | None) -> None:
    assert issues.implied_set(workbook) == implied


@pytest.mark.parametrize("company_set, workbook, mismatch", [
    ("AR5", {"CH4": 25, "N2O": 298}, True),
    ("AR4", {"CH4": 25, "N2O": 298}, False),
    ("AR6", {"CH4": 28, "N2O": 265}, True),
    ("AR5", {"CH4": 28, "N2O": 265}, False),
    ("AR5", {"CH4": 27, "N2O": 273}, True),
    ("AR6", {"CH4": 25, "N2O": 265}, False),  # the workbook disagrees with itself: nothing is said
])
def test_a_gwp_row_whose_set_is_not_the_one_the_workbooks_values_are_a_mismatch(
        company_set: str, workbook: dict[str, float], mismatch: bool) -> None:
    for field_id in ("gwp", GWP_ROW):
        record = row(field_id, {"set": company_set, "horizon": "100-year"})
        assert codes(field_id, record, facts(None, **workbook)) == (["mismatch"] if mismatch else [])


def test_the_gwp_message_names_both_sets_and_the_workbooks_values() -> None:
    [issue] = issues.issues_of("gwp", row("gwp", {"set": "AR5", "horizon": "100-year"}), facts(None, CH4=25, N2O=298))
    assert issue.message == ("The company's statement names AR5, but the GWP values in its workbook (CH4 25, N2O 298) "
                             "are AR4. Check which AR the company used.")


def test_the_workbook_facts_take_the_reviewers_decision_over_what_was_found() -> None:
    found = {"ef_source": "EPA Hub 2024", "gwp.CH4": 25, "gwp.N2O": 298}
    assert issues.workbook_facts(state(found)) == {"ef_source": "EPA Hub 2024", "gwp": {"CH4": 25.0, "N2O": 298.0}}
    decided = {"ef_source": {"decision": {"status": "edited", "value": "EPA Hub 2025"}},
               "gwp.CH4": {"decision": {"status": "rejected", "value": 25}},
               "gwp.N2O": {"decision": {"status": "accepted", "value": 265}}}
    assert issues.workbook_facts(state(found, decided)) == {"ef_source": "EPA Hub 2025", "gwp": {"N2O": 265.0}}


# --- Not 100-year ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("horizon, raised", [("20-year", True), ("500-year", True), ("100-year", False), ("Not stated", False)])
def test_a_20_or_500_year_horizon_is_not_100_year_and_not_stated_raises_nothing(horizon: str, raised: bool) -> None:
    record = row("gwp", {"set": "AR5", "horizon": horizon})
    assert codes("gwp", record, None) == (["not_100_year"] if raised else [])


def test_the_not_100_year_message() -> None:
    [issue] = issues.issues_of("gwp", row("gwp", {"set": "AR5", "horizon": "20-year"}), None)
    assert issue.message == "The time horizon is 20-year. Sustentra calculates with 100-year GWP values only."


def test_a_row_with_both_issues_shows_the_one_that_stops_the_calculation_first_and_one_resolve_clears_both() -> None:
    record = row("gwp", {"set": "AR5", "horizon": "20-year"})
    f = facts(None, CH4=25, N2O=298)
    assert codes("gwp", record, f) == ["not_100_year", "mismatch"]
    assert issues.view("gwp", record, f)["code"] == "not_100_year"  # type: ignore[index]
    resolved = issues.resolve("gwp", record, "GWP", f, ACTOR, NOW)
    assert issues.open_issues("gwp", resolved, f) == []
    assert issues.view("gwp", resolved, f)["resolved"] is True  # type: ignore[index]
    assert [e["code"] for e in resolved["history"]] == ["not_100_year", "mismatch"]


# --- where an issue is not raised (#599 review) ---------------------------------------------------------------------------

def test_scope_2_factor_rows_never_have_a_mismatch_the_workbook_is_the_stationary_one() -> None:
    scope2 = "factor:scope2:ab12cd34ef56"
    record = row(scope2, {"database": "eGRID", "edition": "2023"})
    assert not issues.has_issues(scope2) and codes(scope2, record, facts("EPA GHG Emission Factors Hub 2025")) == []


def test_with_several_scope_1_rows_a_mismatch_is_raised_only_when_none_agrees_with_the_workbook() -> None:
    other = "factor:scope1:cd34ef56ab12"
    hub24 = row(FACTOR, {"database": "EPA Hub", "edition": "2024"})
    hub25 = row(other, {"database": "EPA Hub", "edition": "2025"})
    stored = {FACTOR: hub24, other: hub25}
    f = facts("EPA Hub 2025")
    assert issues.issues_of(FACTOR, hub24, f, stored) == [] and issues.issues_of(other, hub25, f, stored) == []
    assert [i.code for i in issues.issues_of(FACTOR, hub24, f, {FACTOR: hub24})] == ["mismatch"]  # alone it disagrees
    cfr = row(other, {"database": "40 CFR Part 98", "edition": ""})
    both_off = {FACTOR: hub24, other: cfr}
    assert [i.code for i in issues.issues_of(FACTOR, hub24, f, both_off)] == ["mismatch"]
    assert [i.code for i in issues.issues_of(other, cfr, f, both_off)] == ["mismatch"]
    unplaced = row(other, {"database": "Some in-house table", "edition": ""})
    assert issues.issues_of(FACTOR, hub24, f, {FACTOR: hub24, other: unplaced}) == []  # one that cannot be compared is enough
    removed = {**hub25, "removed": True}
    assert [i.code for i in issues.issues_of(FACTOR, hub24, f, {FACTOR: hub24, other: removed})] == ["mismatch"]


@pytest.mark.parametrize("note, raised", [("", True), ("default", True), ("HFC refrigerants only", False),
                                           ("embedded in the third-party factors", False)])
def test_a_gwp_row_limited_to_refrigerants_or_embedded_in_factors_is_not_compared_with_the_workbook(
        note: str, raised: bool) -> None:
    record = row(GWP_ROW, {"set": "AR5", "horizon": "100-year", "applies_to": note})
    assert codes(GWP_ROW, record, facts(None, CH4=25, N2O=298)) == (["mismatch"] if raised else [])


def test_a_20_year_refrigerant_row_is_still_not_100_year() -> None:
    record = row(GWP_ROW, {"set": "AR5", "horizon": "20-year", "applies_to": "refrigerants only"})
    assert codes(GWP_ROW, record, None) == ["not_100_year"]


@pytest.mark.parametrize("workbook", [{"CH4": 28, "N2O": 298}, {"CH4": 34, "N2O": 298}])
def test_mixed_gwp_values_in_the_workbook_raise_nothing_claires_question_15(workbook: dict[str, float]) -> None:
    assert codes("gwp", row("gwp", {"set": "AR5", "horizon": "100-year"}), facts(None, **workbook)) == []


def test_a_workbook_source_found_away_from_the_factor_rows_cites_nothing_unless_a_person_accepted_it() -> None:
    far = {"located": {"found": {"ef_source": {"value": "40 CFR 98", "reason": "the text naming the emission factor source"
                                                                              + EF_SOURCE_FAR}}}, "decisions": {}}
    assert issues.workbook_facts(far)["ef_source"] is None
    near = {"located": {"found": {"ef_source": {"value": "40 CFR 98", "reason": "the text naming the emission factor source"}}},
            "decisions": {}}
    assert issues.workbook_facts(near)["ef_source"] == "40 CFR 98"
    accepted = {**far, "decisions": {"ef_source": {"decision": {"status": "accepted", "value": "40 CFR 98"}}}}
    assert issues.workbook_facts(accepted)["ef_source"] == "40 CFR 98"


def test_a_resolution_survives_the_history_cap() -> None:
    record = row("gwp", {"set": "AR5", "horizon": "20-year"}, "accepted")
    resolved = issues.resolve("gwp", record, "GWP", None, ACTOR, NOW)
    crowded = {**resolved, "history": [{"at": "x", "by": {}, "action": "edit"}] * 50}  # the Resolve event has dropped out
    assert issues.open_issues("gwp", crowded, None) == []
    assert issues.view("gwp", crowded, None)["resolved"] is True  # type: ignore[index]


# --- Resolve ----------------------------------------------------------------------------------------------------------------

def test_resolve_stores_code_fingerprint_who_when_and_the_note_in_the_history_and_changes_nothing_else() -> None:
    record = row("gwp", {"set": "AR5", "horizon": "20-year"}, "accepted")
    [issue] = issues.issues_of("gwp", record, None)
    resolved = issues.resolve("gwp", record, "GWP factors source", None, ACTOR, NOW, "  The company confirmed it.  ")
    assert resolved["history"] == [{"at": "2026-12-10T09:30:00.000Z", "by": {"name": "Ada Admin", "login": "ada@acme.test"},
                                    "action": "resolve", "code": "not_100_year", "fingerprint": issue.fingerprint,
                                    "note": "The company confirmed it."}]
    assert {k: v for k, v in resolved.items() if k not in ("history", "resolutions")} == {
        k: v for k, v in record.items() if k != "history"}
    assert resolved["resolutions"] == {"not_100_year": {"at": "2026-12-10T09:30:00.000Z", "fingerprint": issue.fingerprint,
                                                         "by": {"name": "Ada Admin", "login": "ada@acme.test"},
                                                         "note": "The company confirmed it."}}
    view = issues.view("gwp", resolved, None)
    assert view == {"code": "not_100_year", "message": issue.message, "resolved": True,
                    "resolved_by": {"name": "Ada Admin", "login": "ada@acme.test"}, "resolved_at": "2026-12-10T09:30:00.000Z"}
    assert issues.open_issues("gwp", resolved, None) == []


def test_resolve_without_a_note_stores_none() -> None:
    record = row("gwp", {"set": "AR5", "horizon": "500-year"})
    assert "note" not in issues.resolve("gwp", record, "GWP", None, ACTOR, NOW, "   ")["history"][-1]


def test_resolve_refuses_a_row_with_no_open_issue_and_a_note_that_does_not_fit() -> None:
    clean = row("gwp", {"set": "AR5", "horizon": "100-year"})
    with pytest.raises(review_field.ReviewConflict, match="has no open issue"):
        issues.resolve("gwp", clean, "GWP", None, ACTOR, NOW)
    bad = row("gwp", {"set": "AR5", "horizon": "20-year"})
    with pytest.raises(review_field.ReviewInvalid):
        issues.resolve("gwp", bad, "GWP", None, ACTOR, NOW, "x" * 501)
    with pytest.raises(review_field.ReviewInvalid):
        issues.resolve("gwp", bad, "GWP", None, ACTOR, NOW, 5)
    resolved = issues.resolve("gwp", bad, "GWP", None, ACTOR, NOW)
    with pytest.raises(review_field.ReviewConflict):  # it is resolved already
        issues.resolve("gwp", resolved, "GWP", None, ACTOR, NOW)


def test_a_resolved_issue_reopens_when_the_row_changes_what_it_compares() -> None:
    record = row(FACTOR, {"database": "EPA Hub", "edition": "2025"}, "accepted")
    f = facts("EPA Hub 2024")
    resolved = issues.resolve(FACTOR, record, "Scope 1 source", f, ACTOR, NOW)
    assert issues.open_issues(FACTOR, resolved, f) == []
    edited = {**resolved, "decision": {**resolved["decision"], "status": "edited",
                                        "value": {"database": "40 CFR Part 98 Subpart C", "edition": ""}}}
    assert [i.code for i in issues.open_issues(FACTOR, edited, f)] == ["mismatch"]  # a different row value, a different issue
    again = {**resolved, "decision": {**resolved["decision"], "value": {"database": "EPA Hub", "edition": "2025"}}}
    assert issues.open_issues(FACTOR, again, f) == []  # back to what was resolved: still resolved
    assert [i.code for i in issues.open_issues(FACTOR, resolved, facts("EPA Hub 2023"))] == ["mismatch"]  # the workbook changed


def test_a_resolved_horizon_issue_reopens_for_the_other_horizon() -> None:
    record = row("gwp", {"set": "AR5", "horizon": "20-year"})
    resolved = issues.resolve("gwp", record, "GWP", None, ACTOR, NOW)
    changed = {**resolved, "suggestion": {"value": {"set": "AR5", "horizon": "500-year"}}}
    assert issues.view("gwp", changed, None)["resolved"] is False  # type: ignore[index]


def test_rewording_the_same_database_does_not_reopen_a_resolved_mismatch() -> None:
    record = row(FACTOR, {"database": "EPA Hub", "edition": "2025"})
    f = facts("EPA Hub 2024")
    resolved = issues.resolve(FACTOR, record, "Scope 1 source", f, ACTOR, NOW)
    reworded = {**resolved, "suggestion": {"value": {"database": "EPA GHG Emission Factors Hub", "edition": "2025"}}}
    assert issues.open_issues(FACTOR, reworded, f) == []


# --- the box -------------------------------------------------------------------------------------------------------------------

def test_a_box_lists_every_line_with_an_open_issue_and_a_resolved_one_is_left_off() -> None:
    bad = row("gwp", {"set": "AR5", "horizon": "20-year"})
    other = row(GWP_ROW, {"set": "AR5", "horizon": "500-year"})
    stored = {"gwp": bad, GWP_ROW: other}
    lines = boxes.open_issue_lines("gwp", stored, None)
    assert [(ln["field_id"], ln["code"]) for ln in lines] == [("gwp", "not_100_year"), (GWP_ROW, "not_100_year")]
    assert lines[0]["label"] == "GWP factors source"
    stored["gwp"] = issues.resolve("gwp", bad, "GWP factors source", None, ACTOR, NOW)
    assert [ln["field_id"] for ln in boxes.open_issue_lines("gwp", stored, None)] == [GWP_ROW]
    detail = boxes.box_issue_detail("gwp", boxes.open_issue_lines("gwp", stored, None))
    assert detail["code"] == "box_has_open_issues" and detail["lines"][0]["field_id"] == GWP_ROW
    assert detail["message"] == "'GWP source' can't be accepted while 'GWP set' has an open issue. Resolve it first."


def test_a_line_accepted_before_issues_existed_keeps_its_red_box_but_does_not_block_the_box() -> None:
    accepted = row("gwp", {"set": "AR5", "horizon": "20-year"}, "accepted")
    other = row(GWP_ROW, {"set": "AR5", "horizon": "500-year"})
    assert [ln["field_id"] for ln in boxes.open_issue_lines("gwp", {"gwp": accepted}, None)] == []
    assert issues.view("gwp", accepted, None)["resolved"] is False  # type: ignore[index]  # still shown, still to be resolved
    assert [ln["field_id"] for ln in boxes.open_issue_lines("gwp", {"gwp": accepted, GWP_ROW: other}, None)] == [GWP_ROW]
    edited = row("gwp", {"set": "AR5", "horizon": "20-year"}, "edited")
    assert [ln["field_id"] for ln in boxes.open_issue_lines("gwp", {"gwp": edited}, None)] == ["gwp"]


def test_a_removed_row_and_the_other_boxes_have_no_open_lines() -> None:
    removed = {**row(GWP_ROW, {"set": "AR5", "horizon": "20-year"}), "removed": True}
    assert boxes.open_issue_lines("gwp", {GWP_ROW: removed}, None) == []
    assert boxes.open_issue_lines("scope1", {"gwp": row("gwp", {"set": "AR5", "horizon": "20-year"})}, None) == []


def test_resolve_shows_in_the_box_history_in_plain_words() -> None:
    record = issues.resolve("gwp", row("gwp", {"set": "AR5", "horizon": "20-year"}, "accepted"), "GWP factors source", None,
                            ACTOR, NOW, "Confirmed with the company.")
    [entry] = boxes.merge_history("gwp", {"gwp": record}, [], 10)
    assert entry["text"] == "Resolved the not 100-year issue on 'GWP factors source'"
    assert entry["code"] == "not_100_year" and entry["note"] == "Confirmed with the company."


def test_the_activity_log_words_a_resolve_in_plain_words() -> None:
    from backend.app.services import activity_log

    context = activity_log.Context(engagement_name="E", documents={}, requests={}, lines={}, facilities={})
    said = activity_log._summary("methodology_decision", "Ada", {"field_id": "gwp", "action": "resolve", "status": None},
                                 context, automatic=False)
    assert said == "Ada resolved an issue on GWP factors source in Methodology"
