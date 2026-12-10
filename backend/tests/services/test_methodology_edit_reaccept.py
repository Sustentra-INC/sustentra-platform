"""MVP-436 (Claire, 9 Dec, answers 1 and 7): an edit removes acceptance; the "edited" marker stays after Accept.

Only an ``accepted`` Methodology decision reaches the calculation and the Verification page. An ``edited`` one waits for
Accept, contributes nothing (the default applies), and Accept turns it into ``accepted`` keeping the edited value, with
``edited: true``. Line decisions and the other review_field owners keep today's behaviour. Pure; the database side is in
``tests/db/test_methodology_edit_reaccept_db.py``."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services import consolidation_basis, ef_source, methodology_boxes, methodology_gwp, workpaper_export_service
from backend.app.services import methodology_review as m
from backend.app.services import review_field as rf
from backend.app.services.request_service import Actor

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
ME = Actor(user_id="u1", name="Ada Admin", login="ada@acme.test")
WHO = {"name": "Ada Admin", "login": "ada@acme.test"}


def upper(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise rf.ReviewInvalid("'F': not text.")
    return value.upper()


def rec(status: str | None, value: Any, **decision: Any) -> dict[str, Any]:
    return {"field_id": "f", "suggestion": None, "history": [],
            "decision": {"status": status, "value": value, "by": WHO, "at": "t", **decision} if status else None}


# --- review_field ----------------------------------------------------------------------------------------------------

def test_the_shared_accept_refuses_an_edited_field_unless_the_owner_asks_for_the_reaccept() -> None:
    edited = rf.edit(rec(None, None), upper, "a", ME, NOW)
    with pytest.raises(rf.ReviewConflict, match="already edited"):  # line decisions and the company column: an edit is final
        rf.accept(edited, "F", upper, ME, NOW)
    again = rf.accept(edited, "F", upper, ME, NOW, reaccept_edited=True)
    assert again["decision"]["status"] == "accepted" and again["decision"]["value"] == "A" and again["decision"]["edited"] is True
    assert again["history"][-1]["action"] == "accept" and again["value_history"][-1]["status"] == "edited"
    for status in ("accepted", "rejected"):  # the flag opens nothing else
        with pytest.raises(rf.ReviewConflict):
            rf.accept(rec(status, "A"), "F", upper, ME, NOW, reaccept_edited=True)


def test_a_pending_accept_is_unchanged_and_carries_no_edited_marker() -> None:
    done = rf.accept({**rec(None, None), "suggestion": {"value": "x"}}, "F", upper, ME, NOW, reaccept_edited=True)
    assert done["decision"]["status"] == "accepted" and "edited" not in done["decision"]


def test_restorable_keeps_the_edited_flag_only_when_the_old_decision_had_it() -> None:
    kept = rf.restorable(upper, {"status": "accepted", "value": "a", "edited": True})
    assert kept == {"status": "accepted", "value": "A", "edited": True}
    plain = rf.restorable(upper, {"status": "accepted", "value": "a"})
    assert plain == {"status": "accepted", "value": "A"}
    for bogus in ("yes", 1, None):  # only a real boolean true is the marker
        assert "edited" not in rf.restorable(upper, {"status": "accepted", "value": "a", "edited": bogus})


# --- Methodology: edit, Accept, Revert -------------------------------------------------------------------------------

def test_a_methodology_edit_is_waiting_and_accept_keeps_the_edited_value_and_the_marker() -> None:
    f = m.catalog_field("exclusion:inventory")
    assert f is not None
    accepted = m.accept({**m.new_record(f["field_id"]), "suggestion": {"value": "2024"}}, f, ME, NOW, 2025)
    edited = m.edit(accepted, f, "2023", ME, NOW, 2025)
    assert m.status_of(edited) == "edited" and edited["decision"]["edited"] is True and edited["decision"]["value"] == "2023"
    again = m.accept(edited, f, ME, NOW, 2025)
    assert m.status_of(again) == "accepted" and again["decision"]["value"] == "2023" and again["decision"]["edited"] is True
    with pytest.raises(m.MethodologyConflict, match="already accepted"):
        m.accept(again, f, ME, NOW, 2025)
    # Revert walks back: the edit (waiting, marker kept), then the first acceptance (no marker)
    back = m.revert(again, f, ME, NOW, 2025)
    assert m.status_of(back) == "edited" and back["decision"]["edited"] is True and back["decision"]["value"] == "2023"
    first = m.revert(back, f, ME, NOW, 2025)
    assert m.status_of(first) == "accepted" and first["decision"]["value"] == "2024" and "edited" not in first["decision"]


def test_a_legacy_edited_decision_without_the_flag_can_be_accepted_and_reverted() -> None:
    f = m.catalog_field("exclusion:inventory")
    assert f is not None
    legacy = {**m.new_record(f["field_id"]), "decision": {"status": "edited", "value": "2023", "by": WHO, "at": "t"}}
    again = m.accept(legacy, f, ME, NOW, 2025)
    assert again["decision"]["status"] == "accepted" and again["decision"]["edited"] is True
    back = m.revert(again, f, ME, NOW, 2025)
    assert m.status_of(back) == "edited" and back["decision"]["value"] == "2023"


# --- the box Accept ---------------------------------------------------------------------------------------------------

def test_a_box_accept_takes_an_edited_field_too_and_keeps_its_value() -> None:
    mobile, process = "category:scope1:mobile", "category:scope1:process"
    stored = {mobile: {**m.new_record(mobile), "decision": {"status": "edited", "value": "No", "edited": True, "by": WHO, "at": "t"},
                       "suggestion": {"value": "Yes"}},
              process: {**m.new_record(process), "decision": {"status": "accepted", "value": "Yes", "by": WHO, "at": "t"}}}
    accepted, skipped = methodology_boxes.plan_accept("scope1", stored, ME, NOW, 2025)
    done = dict(accepted)
    assert done[mobile]["decision"]["status"] == "accepted" and done[mobile]["decision"]["value"] == "No"
    assert done[mobile]["decision"]["edited"] is True
    assert process not in done and any(s["field_id"] == process and s["code"] == "already_decided" for s in skipped)


# --- readers: only accepted counts ------------------------------------------------------------------------------------

@pytest.mark.parametrize(("status", "counts"), [("accepted", True), ("edited", False), ("pending", False), ("rejected", False)])
def test_the_gwp_choice_counts_only_an_accepted_decision(status: str, counts: bool) -> None:
    record = {"field_id": "gwp", "decision": {"status": status, "value": {"set": "AR6", "horizon": "100-year"}}}
    choice = methodology_gwp.choice_from_record(record)
    assert (choice["source"] == "methodology") is counts
    assert choice["set"] == ("AR6" if counts else methodology_gwp.DEFAULT_GWP_SET)


@pytest.mark.parametrize(("status", "counts"), [("accepted", True), ("edited", False)])
def test_the_ef_source_of_a_scope_counts_only_an_accepted_row(status: str, counts: bool) -> None:
    records = {"factor:scope1:aaa111": {"decision": {"status": status, "value": {"database": "EPA GHG Emission Factors Hub",
                                                                                 "edition": "2024"}}}}
    chosen = ef_source.choice_from_records(records)["s1"]
    assert (chosen["origin"] == "methodology") is counts
    assert (chosen["source_id"] == "epa_ghg_hub_2024") is counts


@pytest.mark.parametrize(("status", "counts"), [("accepted", True), ("edited", False)])
def test_the_consolidation_approach_counts_only_when_accepted(status: str, counts: bool) -> None:
    records = {consolidation_basis.APPROACH_FIELD: {"decision": {"status": status, "value": "Equity Share"}}}
    assert (consolidation_basis.basis_from_records(records) is not None) is counts


@pytest.mark.parametrize(("status", "expected"), [("accepted", ["Scope 1"]), ("edited", None), ("rejected", None)])
def test_covered_scopes_use_only_an_accepted_value(status: str, expected: list[str] | None) -> None:
    records = {m.SCOPES_ID: {"field_id": m.SCOPES_ID, "suggestion": None,
                             "decision": {"status": status, "value": [{"option": "Scope 1", "wording": ""}]}}}
    assert m.covered_scopes(records) == expected


def _answer(status: str, **more: Any) -> Any:
    field_id = "exclusion:inventory"
    payload = {"field_id": field_id, "suggestion": None, "history": [],
               "decision": {"status": status, "value": "2023", "by": WHO, "at": "2026-12-09T09:00:00.000Z", **more}}
    return workpaper_export_service._method_row({"item_key": field_id, "payload": payload})


def test_the_workpaper_shows_an_accepted_answer_but_labels_an_edited_one_as_waiting() -> None:
    accepted, edited = _answer("accepted"), _answer("edited")
    assert accepted is not None and edited is not None
    assert accepted[1][2] == "2023" and accepted[1][3] == "Accepted"
    assert edited[1][2] == "Edited, waiting to be accepted: 2023" and edited[1][3] == "Edited"



def test_the_workpaper_marks_a_re_accepted_edit_as_accepted_edited() -> None:
    row = _answer("accepted", edited=True)
    assert row is not None and row[1][2] == "2023" and row[1][3] == "Accepted (edited)"
    plain = _answer("accepted")
    assert plain is not None and plain[1][3] == "Accepted"
