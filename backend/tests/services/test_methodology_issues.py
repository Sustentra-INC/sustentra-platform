"""Issues on Methodology rows (pure): Mismatch against the company's own workbook values, Not 100-year, Resolve and the reopening.
The same behaviour through the app and Postgres is in ``tests/db/test_methodology_issues_db.py``."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services import methodology_boxes as boxes
from backend.app.services import methodology_issues as issues
from backend.app.services import review_field
from backend.app.services.request_service import Actor

ACTOR = Actor(user_id="u1", name="Ada Admin", login="ada@acme.test")
NOW = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)
FACTOR = "factor:scope1:ab12cd34ef56"
GWP_ROW = "gwp:ab12cd34ef56"


def row(field_id: str, value: Any, status: str | None = None) -> dict[str, Any]:
    decision = {"status": status, "value": value, "by": {"name": "A", "login": "a"}, "at": "x"} if status else None
    return {"field_id": field_id, "suggestion": None if status else {"value": value, "quote": "q"},
            "decision": decision, "history": []}


def facts(*factors: tuple[str, float, str], fuel: str = "Natural Gas", **gwp: float) -> dict[str, Any]:
    return {"factors": [{"fuel": fuel, "gas": g, "value": v, "unit": u} for g, v, u in factors], "gwp": gwp}


HUB = {"database": "EPA Hub 2025"}
OFF = facts(("CO2", 56.1, "kg/MMBtu"))  # no source of ours has this natural gas figure
NG = "s1:stationary:natural-gas:fac-1"


def lines(line_key: str = NG, unit: str | None = "kg/MMBtu", value: float = 53.06) -> dict[str, Any]:
    return {line_key: {"located": {"found": {"ef.CO2": {"value": value, "unit": unit}}}, "decisions": {}}}


def gwp_state(found: dict[str, Any], decisions: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"company-workbook": {"located": {"found": {k: {"value": v} for k, v in found.items()}},
                                 "decisions": decisions or {}}}


def codes(field_id: str, record: dict[str, Any], f: dict[str, Any] | None) -> list[str]:
    return [i.code for i in issues.issues_of(field_id, record, f)]


# --- Mismatch: the workbook's factor values against the stated source ---------------------------------------------------

@pytest.mark.parametrize("gas, value, unit, mismatch", [
    ("CO2", 53.06, "kg/MMBtu", False),
    ("CO2", 53.2, "kg/MMBtu", False),  # within the rounding tolerance
    ("CO2", 53.5, "kg/MMBtu", True),
    ("CO2", 5.306, "kg/therm", False),  # the same factor per therm
    ("CO2", 0.05444, "kg/scf", False),
    ("CO2", 54.44, "kg/Mcf", False),
    ("CO2", 0.0600, "kg/scf", True),
    ("CH4", 0.001, "kg/MMBtu", False),  # kg for the source's g
    ("CH4", 0.00103, "g/scf", False),
    ("N2O", 0.0001, "g/scf", False),  # as the source prints it
    ("N2O", 0.000103, "g/scf", False),  # its per-MMBtu figure times its heat content
    ("N2O", 0.0002, "g/scf", True),
    ("CO2", 99.0, "kg/gal", False),  # natural gas is not published per gallon: nothing to compare
    ("CO2", 99.0, "kg/ton", False),  # short or metric: not said
    ("CO2", 99.0, "MMBtu", False),  # not a factor unit
])
def test_a_workbook_factor_that_differs_from_the_stated_source_is_a_mismatch(
        gas: str, value: float, unit: str, mismatch: bool) -> None:
    f = facts((gas, value, unit))
    assert codes(FACTOR, row(FACTOR, HUB), f) == (["mismatch"] if mismatch else [])


def test_the_source_the_row_names_decides_the_figure() -> None:
    f = facts(("CH4", 1.0, "g/MMBtu"), ("CO2", 53.02, "kg/MMBtu"), fuel="Natural Gas")
    assert codes(FACTOR, row(FACTOR, HUB), f) == []  # 53.02 is within 0.5% of the Hub's 53.06
    assert codes(FACTOR, row(FACTOR, {"database": "anything", "source_id": "epa_ghg_hub_2025"}), OFF) == ["mismatch"]


@pytest.mark.parametrize("gas, value, unit, mismatch", [
    ("CH4", 0.001, "g/scf", False),  # 0.00103 written to one significant digit
    ("CO2", 0.054, "kg/scf", False),
    ("CO2", 53.0, "kg/MMBtu", False),
    ("CH4", 0.0012, "g/scf", True),
    ("CO2", 0.055, "kg/scf", True),
])
def test_a_source_figure_rounded_to_the_workbooks_significant_digits_is_a_match(
        gas: str, value: float, unit: str, mismatch: bool) -> None:
    assert codes(FACTOR, row(FACTOR, HUB), facts((gas, value, unit))) == (["mismatch"] if mismatch else [])


def test_a_co_stated_row_that_cannot_compare_a_factor_silences_that_factor_only() -> None:
    other = "factor:scope1:cd34ef56ab12"
    hub = row(FACTOR, HUB)
    cfr = row(other, {"database": "40 CFR Part 98"})  # per MMBtu only: it cannot say anything per scf
    per_scf = ("CO2", 0.06, "kg/scf")
    assert codes(FACTOR, hub, facts(per_scf)) == ["mismatch"]
    assert issues.issues_of(FACTOR, hub, facts(per_scf), {FACTOR: hub, other: cfr}) == []
    both = facts(per_scf, ("CO2", 56.1, "kg/MMBtu"))
    [issue] = issues.issues_of(FACTOR, hub, both, {FACTOR: hub, other: cfr})
    assert "56.1 kg/MMBtu" in issue.message and "kg/scf" not in issue.message


def test_a_unit_the_workbook_does_not_print_is_not_compared_even_once_accepted() -> None:
    states = lines(value=116.98)
    states[NG]["located"]["found"]["ef.CO2"]["unit_assumed"] = True
    assert issues.workbook_facts(states)["factors"] == []
    accepted = {"status": "accepted", "value": 116.98, "unit": "kg/MMBtu"}
    states[NG]["decisions"] = {"ef.CO2": {"decision": accepted}}
    assert issues.workbook_facts(states)["factors"] == []
    states[NG]["decisions"] = {"ef.CO2": {"decision": {"status": "edited", "value": 116.98, "unit": "lb/MMBtu"}}}
    assert [x["unit"] for x in issues.workbook_facts(states)["factors"]] == ["lb/MMBtu"]


def test_the_message_names_the_database_and_both_figures() -> None:
    [issue] = issues.issues_of(FACTOR, row(FACTOR, HUB), OFF)
    assert issue.message == ("The company's statement names '2025 GHG Emission Factors Hub', but emission factors in "
                             "its workbook don't match it: Natural Gas CO2 56.1 kg/MMBtu (database 53.06).")


@pytest.mark.parametrize("database", [
    "", "Some in-house table", "EPA Hub", "EPA Hub 2025 and 40 CFR Part 98",
    "DEFRA 2026",  # listed, but their values are not loaded
    "eGRID2023", "Green-e residual mix",  # loaded, and hold no fuel factor to compare with
])
def test_no_stated_source_or_one_not_in_our_database_raises_nothing(database: str) -> None:
    assert codes(FACTOR, row(FACTOR, {"database": database}), OFF) == []


@pytest.mark.parametrize("no_workbook", [None, {}, facts()])
def test_no_workbook_values_raise_no_issue(no_workbook: dict[str, Any] | None) -> None:
    assert codes(FACTOR, row(FACTOR, HUB), no_workbook) == []
    assert codes("gwp", row("gwp", {"set": "AR5", "horizon": "100-year"}), no_workbook) == []
    assert issues.workbook_facts(None) == {"factors": [], "gwp": {}}


def test_the_workbook_need_not_name_a_source() -> None:
    f = issues.workbook_facts(lines(value=56.1))
    assert f["factors"] == [{"fuel": "Natural Gas", "gas": "CO2", "value": 56.1, "unit": "kg/MMBtu"}]
    assert codes(FACTOR, row(FACTOR, HUB), f) == ["mismatch"]


def test_a_factor_with_no_unit_or_of_a_line_that_names_no_fuel_is_left_out() -> None:
    assert issues.workbook_facts(lines(unit=None))["factors"] == []
    assert issues.workbook_facts(lines("s1:stationary:mystery:fac-1"))["factors"] == []


def test_the_workbook_facts_take_the_reviewers_decision_over_what_was_found() -> None:
    states = lines()
    states[NG]["decisions"] = {"ef.CO2": {"decision": {"status": "edited", "value": 56.1}}}
    assert [(x["value"], x["unit"]) for x in issues.workbook_facts(states)["factors"]] == [(56.1, "kg/MMBtu")]
    states[NG]["decisions"] = {"ef.CO2": {"decision": {"status": "rejected", "value": 53.06}}}
    assert issues.workbook_facts(states)["factors"] == []
    decided = {"gwp.CH4": {"decision": {"status": "rejected", "value": 25}},
               "gwp.N2O": {"decision": {"status": "accepted", "value": 265}}}
    assert issues.workbook_facts(gwp_state({"gwp.CH4": 25, "gwp.N2O": 298}, decided))["gwp"] == {"N2O": 265.0}


def test_a_row_with_nothing_stated_a_rejected_row_and_a_removed_row_raise_nothing() -> None:
    assert codes(FACTOR, row(FACTOR, {"database": ""}), OFF) == []
    assert codes(FACTOR, row(FACTOR, HUB, "rejected"), OFF) == []
    assert codes(FACTOR, {**row(FACTOR, HUB), "removed": True}, OFF) == []


def test_other_fields_never_have_an_issue() -> None:
    assert not issues.has_issues("category:scope1:stationary") and not issues.has_issues("base_year:year")
    assert codes("reporting_period", row("reporting_period", HUB), OFF) == []


def test_the_value_an_issue_looks_at_is_the_decisions_else_the_suggestions() -> None:
    assert codes(FACTOR, row(FACTOR, {"database": "DEFRA 2026"}, "edited"), OFF) == []
    assert codes(FACTOR, row(FACTOR, HUB), OFF) == ["mismatch"]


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
        assert codes(field_id, record, facts(**workbook)) == (["mismatch"] if mismatch else [])


def test_the_gwp_message_names_both_sets_and_the_workbooks_values() -> None:
    [issue] = issues.issues_of("gwp", row("gwp", {"set": "AR5", "horizon": "100-year"}), facts(CH4=25, N2O=298))
    assert issue.message == ("The company's statement names AR5, but the GWP values in its workbook (CH4 25, N2O 298) "
                             "are AR4. Check which AR the company used.")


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
    f = facts(CH4=25, N2O=298)
    assert codes("gwp", record, f) == ["not_100_year", "mismatch"]
    assert issues.view("gwp", record, f)["code"] == "not_100_year"  # type: ignore[index]
    resolved = issues.resolve("gwp", record, "GWP", f, ACTOR, NOW)
    assert issues.open_issues("gwp", resolved, f) == []
    assert issues.view("gwp", resolved, f)["resolved"] is True  # type: ignore[index]
    assert [e["code"] for e in resolved["history"]] == ["not_100_year", "mismatch"]


# --- where an issue is not raised (#599 review) ---------------------------------------------------------------------------

def test_scope_2_factor_rows_never_have_a_mismatch_no_electricity_factor_is_read_from_a_workbook() -> None:
    scope2 = "factor:scope2:ab12cd34ef56"
    assert not issues.has_issues(scope2) and codes(scope2, row(scope2, HUB), OFF) == []


def test_with_several_scope_1_rows_a_factor_another_rows_source_explains_is_not_held_against_a_row() -> None:
    other = "factor:scope1:cd34ef56ab12"
    hub, cfr = row(FACTOR, HUB), row(other, {"database": "40 CFR Part 98"})
    both = {FACTOR: hub, other: cfr}
    # Hub 2025 has 53.06 for natural gas; 56.1 is neither's
    assert [i.code for i in issues.issues_of(FACTOR, hub, OFF, both)] == ["mismatch"]
    assert [i.code for i in issues.issues_of(other, cfr, OFF, both)] == ["mismatch"]
    agrees = facts(("CO2", 53.06, "kg/MMBtu"))
    assert issues.issues_of(FACTOR, hub, agrees, both) == [] and issues.issues_of(other, cfr, agrees, both) == []
    unplaced = row(other, {"database": "Some in-house table"})
    assert issues.issues_of(FACTOR, hub, OFF, {FACTOR: hub, other: unplaced}) == []  # it may be that row's factor
    assert [i.code for i in issues.issues_of(FACTOR, hub, OFF, {FACTOR: hub, other: {**unplaced, "removed": True}})] == [
        "mismatch"]


@pytest.mark.parametrize("note, raised", [("", True), ("default", True), ("HFC refrigerants only", False),
                                           ("embedded in the third-party factors", False)])
def test_a_gwp_row_limited_to_refrigerants_or_embedded_in_factors_is_not_compared_with_the_workbook(
        note: str, raised: bool) -> None:
    record = row(GWP_ROW, {"set": "AR5", "horizon": "100-year", "applies_to": note})
    assert codes(GWP_ROW, record, facts(CH4=25, N2O=298)) == (["mismatch"] if raised else [])


def test_a_20_year_refrigerant_row_is_still_not_100_year() -> None:
    record = row(GWP_ROW, {"set": "AR5", "horizon": "20-year", "applies_to": "refrigerants only"})
    assert codes(GWP_ROW, record, None) == ["not_100_year"]


@pytest.mark.parametrize("workbook", [{"CH4": 28, "N2O": 298}, {"CH4": 34, "N2O": 298}])
def test_mixed_gwp_values_in_the_workbook_raise_nothing_claires_question_15(workbook: dict[str, float]) -> None:
    assert codes("gwp", row("gwp", {"set": "AR5", "horizon": "100-year"}), facts(**workbook)) == []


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


def test_a_resolved_issue_reopens_when_the_row_or_the_compared_values_change() -> None:
    record = row(FACTOR, HUB, "accepted")
    resolved = issues.resolve(FACTOR, record, "Scope 1 source", OFF, ACTOR, NOW)
    assert issues.open_issues(FACTOR, resolved, OFF) == []
    edited = {**resolved, "decision": {**resolved["decision"], "status": "edited",
                                        "value": {"database": "40 CFR Part 98 Subpart C"}}}
    assert [i.code for i in issues.open_issues(FACTOR, edited, OFF)] == ["mismatch"]  # another source, another issue
    again = {**resolved, "decision": {**resolved["decision"], "value": HUB}}
    assert issues.open_issues(FACTOR, again, OFF) == []  # back to what was resolved: still resolved
    changed = facts(("CO2", 57.0, "kg/MMBtu"))
    assert [i.code for i in issues.open_issues(FACTOR, resolved, changed)] == ["mismatch"]  # the workbook changed


def test_a_resolved_horizon_issue_reopens_for_the_other_horizon() -> None:
    record = row("gwp", {"set": "AR5", "horizon": "20-year"})
    resolved = issues.resolve("gwp", record, "GWP", None, ACTOR, NOW)
    changed = {**resolved, "suggestion": {"value": {"set": "AR5", "horizon": "500-year"}}}
    assert issues.view("gwp", changed, None)["resolved"] is False  # type: ignore[index]


def test_rewording_the_same_database_does_not_reopen_a_resolved_mismatch() -> None:
    record = row(FACTOR, HUB)
    resolved = issues.resolve(FACTOR, record, "Scope 1 source", OFF, ACTOR, NOW)
    reworded = {**resolved, "suggestion": {"value": {"database": "EPA GHG Emission Factors Hub 2025"}}}
    assert issues.open_issues(FACTOR, reworded, OFF) == []


# --- the box -------------------------------------------------------------------------------------------------------------------

def test_a_box_lists_every_line_with_an_open_issue_and_a_resolved_one_is_left_off() -> None:
    bad = row("gwp", {"set": "AR5", "horizon": "20-year"})
    other = row(GWP_ROW, {"set": "AR5", "horizon": "500-year"})
    stored = {"gwp": bad, GWP_ROW: other}
    lines = boxes.open_issue_lines("gwp", stored, None)
    assert [(ln["field_id"], ln["code"]) for ln in lines] == [("gwp", "not_100_year"), (GWP_ROW, "not_100_year")]
    assert lines[0]["label"] == "GWP source"
    stored["gwp"] = issues.resolve("gwp", bad, "GWP factors source", None, ACTOR, NOW)
    assert [ln["field_id"] for ln in boxes.open_issue_lines("gwp", stored, None)] == [GWP_ROW]
    detail = boxes.box_issue_detail("gwp", boxes.open_issue_lines("gwp", stored, None))
    assert detail["code"] == "box_has_open_issues" and detail["lines"][0]["field_id"] == GWP_ROW
    assert detail["message"] == "'GWP source' can't be accepted while 'GWP set' has an open issue. Resolve it first."


def test_an_accepted_line_with_an_open_issue_blocks_the_box_until_resolved() -> None:
    accepted = row("gwp", {"set": "AR5", "horizon": "20-year"}, "accepted")
    assert [ln["field_id"] for ln in boxes.open_issue_lines("gwp", {"gwp": accepted}, None)] == ["gwp"]
    resolved = issues.resolve("gwp", accepted, "GWP factors source", None, ACTOR, NOW)
    assert boxes.open_issue_lines("gwp", {"gwp": resolved}, None) == []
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
    assert entry["text"] == "Resolved the not 100-year issue on 'GWP source'"
    assert entry["code"] == "not_100_year" and entry["note"] == "Confirmed with the company."


def test_the_activity_log_words_a_resolve_in_plain_words() -> None:
    from backend.app.services import activity_log

    context = activity_log.Context(engagement_name="E", documents={}, requests={}, lines={}, facilities={})
    said = activity_log._summary("methodology_decision", "Ada", {"field_id": "gwp", "action": "resolve", "status": None},
                                 context, automatic=False)
    assert said == "Ada resolved an issue on GWP source in Methodology"


def test_rounding_match_needs_at_least_two_significant_digits():
    from backend.app.services.methodology_issues import _rounds_to

    assert _rounds_to(0.00103, 0.001)  # 0.0010 written as 0.001 after the store drops the zero
    assert _rounds_to(50.4, 50.0)
    assert not _rounds_to(53.06, 50.0)  # a round 50 is not a match for 53.06


def test_a_withdrawn_workbooks_values_are_not_compared_even_when_accepted() -> None:
    from backend.app.services.company_column import column

    def event(target_id: str, record: dict[str, Any]) -> dict[str, Any]:
        return {"target": "company", "line_key": "company-workbook", "target_id": target_id, "record": record}

    events = [event("located", {"document_id": "WB", "found": {"gwp.CH4": {"value": 28}, "gwp.N2O": {"value": 265}}}),
              event("gwp.CH4", {"decision": {"status": "accepted", "value": 28, "document_id": "WB"}})]
    assert issues.workbook_facts(column.by_line(events))["gwp"] == {"CH4": 28, "N2O": 265}
    assert issues.workbook_facts(column.by_line(column.counted(events, {"WB": "withdrawn"})))["gwp"] == {}
