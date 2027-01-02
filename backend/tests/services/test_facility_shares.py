"""PRO-20: the facility share list in the Organizational boundary box (Claire's design, 15 Dec).

The share column follows the accepted approach (control: every facility 100; Equity Share: the share entered on the row),
"Changed from [previous %]" shows when the approach moved a share since the last Accept, "Corrected from [original]"
when a reviewer changed a share accepted earlier under the same approach, and one Accept covers the whole list.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import consolidation_basis as cb
from backend.app.services.engagement_recalculation_service import validate_facilities

AT = "2026-12-15T10:00:00.000Z"


def settings(*shares: float | None, accepted: dict[str, Any] | None = None) -> dict[str, Any]:
    names = ("Kent Cannery", "Kent Plant", "Tacoma Depot")
    out: dict[str, Any] = {"facilities": [
        {"facilityId": f"F{i + 1}", "name": names[i], **({"sharePct": s} if s is not None else {})}
        for i, s in enumerate(shares)]}
    if accepted is not None:
        out[cb.ACCEPTED_KEY] = accepted
    return out


def rows(view: dict[str, Any]) -> dict[str, tuple[Any, Any, Any]]:
    return {r["facility_id"]: (r["share_pct"], r["changed_from_pct"], r["corrected_from_pct"]) for r in view["rows"]}


def test_with_no_approach_every_facility_shows_100_and_there_is_nothing_to_accept() -> None:
    view = cb.list_view(None, settings(40.0, None))
    assert view["state"] == "no_approach" and rows(view) == {"F1": (100.0, None, None), "F2": (100.0, None, None)}
    with pytest.raises(cb.AcceptRefused) as refused:
        cb.accept_record(None, settings(40.0), "u1", AT)
    assert refused.value.code == "no_approach_confirmed"


@pytest.mark.parametrize("approach", ["Operational Control", "Financial Control"])
def test_a_control_approach_puts_every_share_at_100_and_says_what_it_changed(approach: str) -> None:
    # never accepted: the shares in force were the default 100, so nothing changed
    assert rows(cb.list_view(approach, settings(40.0, None))) == {"F1": (100.0, None, None), "F2": (100.0, None, None)}
    # accepted under Equity Share at 40 / 60, then the approach became control: both changed to 100
    eq = cb.accept_record("Equity Share", settings(40.0, 60.0), "u1", AT)
    view = cb.list_view(approach, settings(40.0, 60.0, accepted=eq))
    assert view["state"] == "pending" and rows(view) == {"F1": (100.0, 40.0, None), "F2": (100.0, 60.0, None)}
    # one Accept for the list: "Accepted", and the "Changed from" labels go
    record = cb.accept_record(approach, settings(40.0, 60.0, accepted=eq), "u2", AT)
    view = cb.list_view(approach, settings(40.0, 60.0, accepted=record))
    assert view["state"] == "accepted" and view["accepted_by"] == "u2" and view["accepted_at"] == AT
    assert rows(view) == {"F1": (100.0, None, None), "F2": (100.0, None, None)}


def test_equity_share_reads_each_row_changes_from_100_and_needs_every_share_to_accept() -> None:
    view = cb.list_view("Equity Share", settings(40.0, None))
    assert view["state"] == "pending"
    # no share entered: blank, and no "Changed from" beside an empty share
    assert rows(view) == {"F1": (40.0, 100.0, None), "F2": (None, None, None)}
    with pytest.raises(cb.AcceptRefused) as refused:
        cb.accept_record("Equity Share", settings(40.0, None), "u1", AT)
    assert refused.value.code == "facility_share_missing" and "Kent Plant" in refused.value.message


def test_a_reviewer_correction_shows_corrected_from_the_original_before_and_after_accept() -> None:
    first = cb.accept_record("Equity Share", settings(40.0, 60.0), "u1", AT)
    assert cb.list_view("Equity Share", settings(40.0, 60.0, accepted=first))["state"] == "accepted"
    edited = settings(45.0, 60.0, accepted=first)
    view = cb.list_view("Equity Share", edited)
    assert view["state"] == "pending" and rows(view) == {"F1": (45.0, None, 40.0), "F2": (60.0, None, None)}
    again = cb.accept_record("Equity Share", edited, "u2", AT)
    assert again["original"] == {"F1": 40.0, "F2": 60.0} and again["shares"] == {"F1": 45.0, "F2": 60.0}
    view = cb.list_view("Equity Share", settings(45.0, 60.0, accepted=again))
    assert view["state"] == "accepted" and rows(view)["F1"] == (45.0, None, 40.0)
    # set back to the original: no label
    assert rows(cb.list_view("Equity Share", settings(40.0, 60.0, accepted=again)))["F1"] == (40.0, None, None)


def test_a_facility_added_after_accept_reopens_the_list() -> None:
    first = cb.accept_record("Operational Control", settings(None, None), "u1", AT)
    view = cb.list_view("Operational Control", settings(None, None, None, accepted=first))
    assert view["state"] == "pending" and rows(view)["F3"] == (100.0, None, None)


def test_hostile_stored_accepts_never_raise() -> None:
    for junk in (None, "x", 5, {"approach": "Nope"}, {"approach": "Equity Share", "shares": "x", "original": [1]}):
        view = cb.list_view("Equity Share", settings(40.0, accepted=junk))  # type: ignore[arg-type]
        assert view["state"] == "pending"
    with pytest.raises(cb.AcceptRefused) as refused:
        cb.accept_record("Equity Share", {"facilities": []}, "u1", AT)
    assert refused.value.code == "no_facilities"


@pytest.mark.parametrize("value", [-1, 100.5, "40", True, float("nan"), float("inf")])
def test_a_facility_share_outside_0_to_100_is_refused_on_save(value: Any) -> None:
    with pytest.raises(ValueError, match="share must be a number from 0 to 100"):
        validate_facilities([{"facilityId": "F1", "name": "Kent Plant", "sharePct": value}])


@pytest.mark.parametrize("value", [0, 40, 12.5, 100, None])
def test_a_facility_share_from_0_to_100_or_none_saves(value: Any) -> None:
    validate_facilities([{"facilityId": "F1", "name": "Kent Plant", "sharePct": value}])


# --- carry-over for engagements saved before PRO-20 (read time, nothing rewritten) ------------------------------------
def entity(field_id: str, facilities: list[str], equity: Any) -> dict[str, Any]:
    return {"field_id": field_id, "name": field_id, "facilities": facilities, "equity_share_pct": equity,
            "included": None, "financial_control": None}


def test_a_facility_mapped_to_an_entity_at_40_with_no_share_entered_counts_40() -> None:
    basis = {"approach": "Equity Share", "entities": [entity("entity:a", ["Other name"], 40.0)],
             "facility_shares": {"F1": None}, "mapping": {"F1": "entity:a"}}
    share = cb.resolve(basis, "Kent Cannery", "F1")
    assert share.pct == 40.0 and not share.unmapped and share.source["basis"] == "facility_share"
    view = cb.list_view("Equity Share", settings(None), basis)
    assert view["rows"][0]["share_pct"] == 40.0
    assert cb.accept_record("Equity Share", settings(None), "u1", AT, basis)["shares"] == {"F1": 40.0}


def test_carry_over_by_name_an_entered_share_wins_and_neither_flags() -> None:
    by_name = {"approach": "Equity Share", "entities": [entity("entity:a", ["kent  cannery"], 25.0)],
               "facility_shares": {"F1": None}}
    assert cb.resolve(by_name, "Kent Cannery", "F1").pct == 25.0
    assert cb.resolve({**by_name, "facility_shares": {"F1": 70.0}}, "Kent Cannery", "F1").pct == 70.0
    twice = {**by_name, "entities": [entity("entity:a", ["Kent Cannery"], 25.0),
                                     entity("entity:b", ["Kent Cannery"], 30.0)]}
    assert cb.resolve(twice, "Kent Cannery", "F1").unmapped  # ambiguous: never a guess
    no_pct = {**by_name, "entities": [entity("entity:a", ["Kent Cannery"], None)]}
    assert cb.resolve(no_pct, "Kent Cannery", "F1").unmapped


def test_no_changed_from_next_to_an_empty_share() -> None:
    assert cb.list_view("Equity Share", settings(None))["rows"][0]["changed_from_pct"] is None


def test_an_accepted_list_names_who_accepted_it_and_an_older_accept_names_nobody() -> None:
    kept = cb.accept_record("Equity Share", settings(40.0, 60.0), "user-1", "2026-12-30T10:00:00+00:00")
    older = cb.list_view("Equity Share", settings(40.0, 60.0, accepted=kept))
    assert older["state"] == "accepted" and "accepted_by_name" not in older and "accepted_by_login" not in older

    named = {**kept, "by_name": "Sky Cheng", "by_login": "sky@example.com"}
    view = cb.list_view("Equity Share", settings(40.0, 60.0, accepted=named))
    assert (view["accepted_by_name"], view["accepted_by_login"]) == ("Sky Cheng", "sky@example.com")
    # no name once the list waits again
    assert "accepted_by_name" not in cb.list_view("Equity Share", settings(45.0, 60.0, accepted=named))
