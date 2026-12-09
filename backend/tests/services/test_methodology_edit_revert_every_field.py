"""PRO-42 (every field editable) and PRO-39 (revert on every line), proved on every field of the catalog and every
kind of reviewer-added row, at the pure service level (``rules.edit`` / ``rules.revert``).

The tests are parametrised over ``CATALOG`` and ``ROW_GROUPS``, so a field or row group added later is covered
without touching this file. A value generator per ``kind`` makes the values; ``test_every_kind_has_a_generator``
fails if a new kind has none, so a kind cannot be skipped silently.

Accepting an edited-over value is tested only as it works today. Whether an edit should clear an earlier acceptance
is PRO-44 and is not asserted here.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services import methodology_review as m
from backend.app.services.request_service import Actor

ACTOR = Actor(user_id="u1", name="Ada Admin", login="ada@acme.test")
OTHER = Actor(user_id="u2", name="Bo Reviewer", login="bo@acme.test")
T0 = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)
T1 = datetime(2026, 11, 12, 10, 15, tzinfo=UTC)
T2 = datetime(2026, 11, 13, 11, 30, tzinfo=UTC)
MAX_YEAR = 2025  # the latest base year the service is told (the reporting period's end year)
NOTHING_TO_REVERT = "is already pending, so there is nothing to revert."

Pair = tuple[Any, Any]  # two valid, different values for one field


def _enum_pair(field: dict[str, Any]) -> Pair:
    return field["allowed"][0], field["allowed"][1]


def _multiselect_pair(field: dict[str, Any]) -> Pair:
    listed = [o for o in field["allowed"] if o not in m.STANDALONE_OPTIONS and o != "Other"]
    first = [{"option": listed[0], "wording": ""}]
    second = [{"option": listed[1], "wording": "the company's own words"}, {"option": listed[0], "wording": ""}]
    if field.get("free"):  # the listed options plus one the company named itself
        second.append({"option": "Weighbridge tickets", "wording": ""})
    return first, second


def _gwp_pair(field: dict[str, Any]) -> Pair:
    return ({"set": "AR5", "horizon": "100-year"},
            {"set": "AR6", "horizon": "20-year", "applies_to": "Stationary combustion only"})


def _factor_pair(field: dict[str, Any]) -> Pair:
    return ({"database": "EPA GHG Emission Factors Hub", "edition": "2024"},
            {"database": "EPA GHG Emission Factors Hub", "edition": "2025", "source_id": m.EF_SOURCE_IDS[0]})


def _entity_pair(field: dict[str, Any]) -> Pair:
    return ({"name": "Acme Foods Ltd", "facilities": ["Plant 1"], "equity_share_pct": 100, "financial_control": 100,
             "included": "Yes"},
            {"name": "Acme Foods (Canada) Inc.", "facilities": ["Plant 2", "Depot"], "equity_share_pct": 60.5,
             "financial_control": None, "included": "No"})


# One generator per kind that the catalog (or a row group) uses. A new kind has to be added here.
GENERATORS: dict[str, Callable[[dict[str, Any]], Pair]] = {
    "text": lambda f: ("First wording of the text.", "Second, different wording of the text."),
    "year": lambda f: (2020, 2021),
    "enum": _enum_pair,
    "multiselect": _multiselect_pair,
    "date_range": lambda f: ({"start": "2024-01-01", "end": "2024-12-31"}, {"start": "2024-07-01", "end": "2025-06-30"}),
    "entry_list": lambda f: ([{"source_type": "Fuel", "method": "Averaged the months reported"}],
                             [{"source_type": "Electricity", "method": "Prior-year use, scaled"},
                              {"source_type": "Refrigerant", "method": "Purchases less stock change"}]),
    "gwp": _gwp_pair,
    "factor": _factor_pair,
    "entity": _entity_pair,
}


def _row(group: str) -> dict[str, Any]:
    """The definition of a reviewer-added row of this group, made the way the server makes it."""

    definition = m.row_field(m.new_row_id(group))
    assert definition is not None
    return definition


FIXED = [pytest.param(f, id=f["field_id"]) for f in m.CATALOG]
ROWS = [pytest.param(group, id=f"row:{group}") for group in m.ROW_GROUPS]


def _record_for(field: dict[str, Any], *, suggestion: Any = None, user_added: bool = False) -> dict[str, Any]:
    record = m.new_record(field["field_id"])
    if user_added:
        record = m.new_row(field["field_id"], OTHER, T0)
    if suggestion is not None:
        record["suggestion"] = {"value": copy.deepcopy(suggestion), "quote": "q", "document_id": "d",
                                "file_name": "r.pdf", "source_reference": "p. 4", "origin": "ai",
                                "suggested_at": "2026-11-11T08:00:00.000Z"}
    return record


def _edit(record: dict[str, Any], field: dict[str, Any], value: Any, actor: Actor = ACTOR,
          now: datetime = T1) -> dict[str, Any]:
    return m.edit(record, field, value, actor, now, MAX_YEAR)


def _revert(record: dict[str, Any], field: dict[str, Any], actor: Actor = ACTOR, now: datetime = T2) -> dict[str, Any]:
    return m.revert(record, field, actor, now, MAX_YEAR)


def _clean(field: dict[str, Any], value: Any) -> Any:
    """The value as the service stores it (trimmed, a date range's basis added...)."""

    return m.validate_value(field, value, max_year=MAX_YEAR)


# --- the meta-tests: nothing can be skipped silently ---------------------------------------

def test_every_kind_has_a_generator() -> None:
    kinds = {f["kind"] for f in m.CATALOG} | {_row(group)["kind"] for group in m.ROW_GROUPS}
    assert kinds <= set(GENERATORS), f"no value generator for kind(s): {sorted(kinds - set(GENERATORS))}"
    assert set(GENERATORS) <= kinds, f"a generator no field uses: {sorted(set(GENERATORS) - kinds)}"


@pytest.mark.parametrize("field", FIXED)
def test_generated_values_are_valid_and_different(field: dict[str, Any]) -> None:
    first, second = GENERATORS[field["kind"]](field)
    assert _clean(field, first) != _clean(field, second)


@pytest.mark.parametrize("group", ROWS)
def test_generated_row_values_are_valid_and_different(group: str) -> None:
    field = _row(group)
    first, second = GENERATORS[field["kind"]](field)
    assert _clean(field, first) != _clean(field, second)


def test_catalog_is_covered_in_full() -> None:
    assert len(FIXED) == len(m.CATALOG) and len(ROWS) == len(m.ROW_GROUPS)
    assert {f["field_id"] for f in m.CATALOG} >= {"base_year:year", m.SCOPES_ID, "gwp", m.BOUNDARY_SENTENCE_ID}


# --- the checks, shared by fixed fields and rows ----------------------------------------------

def check_edit(field: dict[str, Any], user_added: bool) -> None:
    first, second = GENERATORS[field["kind"]](field)
    # Edit with a valid value, from a field that was never decided: 200 in the API, here the stored decision.
    edited = _edit(_record_for(field, user_added=user_added), field, first)
    assert edited["decision"]["status"] == m.EDITED
    assert edited["decision"]["value"] == _clean(field, first)
    assert edited["decision"]["by"] == {"name": ACTOR.name, "login": ACTOR.login}
    assert edited["decision"]["at"] == "2026-11-12T10:15:00.000Z"
    last = edited["history"][-1]
    assert (last["action"], last["by"], last["at"]) == (
        "edit", {"name": ACTOR.name, "login": ACTOR.login}, "2026-11-12T10:15:00.000Z")
    assert last["to"] == _clean(field, first)

    # Edit a value the reviewer had already accepted: it works as it does today (it becomes an edited decision).
    suggested = _record_for(field, suggestion=first, user_added=user_added)
    accepted = m.accept(suggested, field, OTHER, T0, MAX_YEAR)
    assert accepted["decision"]["status"] == m.ACCEPTED
    over_accepted = _edit(accepted, field, second)
    assert over_accepted["decision"]["status"] == m.EDITED
    assert over_accepted["decision"]["value"] == _clean(field, second)
    assert over_accepted["decision"]["by"]["login"] == ACTOR.login
    assert [h["action"] for h in over_accepted["history"]][-2:] == ["accept", "edit"]
    assert over_accepted["suggestion"] == accepted["suggestion"]  # the AI's suggestion stays beside the edit

    # The value that was submitted is not changed by the call, and a second edit replaces the first.
    again = _edit(edited, field, second, OTHER)
    assert again["decision"]["value"] == _clean(field, second) and again["decision"]["by"]["login"] == OTHER.login


def check_revert(field: dict[str, Any], user_added: bool) -> None:
    first, second = GENERATORS[field["kind"]](field)

    # Revert after an edit, with a suggestion: back to the suggestion (it stays on the field, pending).
    suggested = _record_for(field, suggestion=first, user_added=user_added)
    reverted = _revert(_edit(suggested, field, second), field)
    assert reverted["decision"]["status"] == m.PENDING
    assert reverted["suggestion"]["value"] == first
    assert reverted["decision"]["by"]["login"] == ACTOR.login
    event = reverted["history"][-1]
    assert (event["action"], event["restored"], event["by"]["login"]) == ("revert", "detected", ACTOR.login)
    assert event["at"] == "2026-11-13T11:30:00.000Z"

    # Revert after an edit, with an earlier decision: back to that decision.
    accepted = m.accept(suggested, field, OTHER, T0, MAX_YEAR)
    back = _revert(_edit(accepted, field, second), field)
    assert back["decision"]["status"] == m.ACCEPTED
    assert back["decision"]["value"] == _clean(field, first)
    assert back["history"][-1]["restored"] == "previous" and back["history"][-1]["action"] == "revert"
    assert back["history"][-1]["to"] == _clean(field, first)
    twice_edited = _revert(_edit(_edit(_record_for(field, user_added=user_added), field, first), field, second), field)
    assert twice_edited["decision"] == {**twice_edited["decision"], "status": m.EDITED,
                                        "value": _clean(field, first)}  # back to the earlier edit
    assert twice_edited["history"][-1]["restored"] == "previous"

    # Revert after an edit, with no suggestion and no earlier decision: back to empty.
    bare = _revert(_edit(_record_for(field, user_added=user_added), field, first), field)
    assert bare["decision"]["status"] == m.PENDING
    assert bare["history"][-1]["restored"] == "empty"
    if user_added:  # a reviewer-added row goes back to its blank value
        assert bare["decision"]["value"] == m.blank_value(field["field_id"])
    else:
        assert bare["decision"]["value"] is None

    # The history keeps the events in order, with the revert last.
    assert [h["action"] for h in reverted["history"]][-2:] == ["edit", "revert"]


def check_nothing_to_revert(field: dict[str, Any], user_added: bool) -> None:
    for record in (_record_for(field, user_added=user_added),
                   _record_for(field, suggestion=GENERATORS[field["kind"]](field)[0], user_added=user_added)):
        with pytest.raises(m.MethodologyConflict) as refused:
            _revert(record, field)
        assert str(refused.value) == f"'{field['label']}' {NOTHING_TO_REVERT}"
    # Once reverted there is nothing left to revert again.
    first = GENERATORS[field["kind"]](field)[0]
    pending = _revert(_edit(_record_for(field, user_added=user_added), field, first), field)
    with pytest.raises(m.MethodologyConflict, match="nothing to revert"):
        _revert(pending, field)


# --- PRO-42: every field is editable --------------------------------------------------------

@pytest.mark.parametrize("field", FIXED)
def test_edit_works_on_every_fixed_field(field: dict[str, Any]) -> None:
    check_edit(field, user_added=False)


@pytest.mark.parametrize("group", ROWS)
def test_edit_works_on_every_row_kind(group: str) -> None:
    check_edit(_row(group), user_added=True)


# --- PRO-39: revert on every line ------------------------------------------------------------

@pytest.mark.parametrize("field", FIXED)
def test_revert_after_an_edit_works_on_every_fixed_field(field: dict[str, Any]) -> None:
    check_revert(field, user_added=False)


@pytest.mark.parametrize("group", ROWS)
def test_revert_after_an_edit_works_on_every_row_kind(group: str) -> None:
    check_revert(_row(group), user_added=True)


@pytest.mark.parametrize("field", FIXED)
def test_revert_with_nothing_to_revert_is_refused_on_every_fixed_field(field: dict[str, Any]) -> None:
    check_nothing_to_revert(field, user_added=False)


@pytest.mark.parametrize("group", ROWS)
def test_revert_with_nothing_to_revert_is_refused_on_every_row_kind(group: str) -> None:
    check_nothing_to_revert(_row(group), user_added=True)
