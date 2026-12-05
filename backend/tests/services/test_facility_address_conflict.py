"""A name that matches a Setup facility is not enough when the printed address is somewhere else, and a document
whose rows name different facilities is never filed under the first one's name. Invented facilities (the shared
cases' Setup: Tacoma Plant, WA; Kent Cannery, WA); the placement cases themselves are in the shared fixture."""

from __future__ import annotations

import pytest

from backend.app.services.reviewed_evidence import address_conflict, near_names
from backend.tests.services.test_facility_basis import _row

TACOMA = "1100 Port of Tacoma Rd, Tacoma, WA 98421"


@pytest.mark.parametrize("bill,setup,expected", [
    ("4100 Deepwater Terminal Rd, Richmond, VA 23224", TACOMA, "in Virginia"),
    ("12 Elm St, Portland, Oregon 97201", TACOMA, "in Oregon"),
    ("12 Elm St, Charlottesville, VA", "1 Main St, Richmond, VA", "in Charlottesville"),
    ("Richmond, VA", TACOMA, "in Virginia"),
    ("1100 Port of Tacoma Road, Tacoma, WA 98421", TACOMA, None),
    ("Tacoma, WA", TACOMA, None),
    ("1100 Port of Tacoma Rd", TACOMA, None),  # no state, no city: too little to say
    ("9 Virginia Ave, Tacoma, WA", TACOMA, None),  # a street called Virginia is not a state
    ("77 Other St, Tacoma, WA 98421", TACOMA, None),  # another street, same city: not a conflict
    ("PO Box 5521, Dallas, TX 75201", TACOMA, None),  # a PO box is where payments go, never a site
    ("1100 Port of Tacoma Rd, Tacoma, WA 98421 Remit to: PO Box 1, Pittsburgh, PA 15222", TACOMA, None),
    ("12 Elm St, Richmond, VA 23224 Mail to PO Box 9, Seattle, WA", TACOMA, "in Virginia"),
    (None, TACOMA, None),
    (TACOMA, None, None),
])
def test_address_conflict(bill: str | None, setup: str | None, expected: str | None) -> None:
    assert address_conflict(bill, setup) == expected


def test_near_names_are_whole_word_prefixes_only() -> None:
    facilities = [{"facilityId": "a", "name": "Facility A - Albany"}, {"facilityId": "b", "name": "Facility Alpha"}]
    assert [f["facilityId"] for f in near_names("Facility A", facilities)] == ["a"]
    assert near_names("Facility A - Albany", facilities) == []  # the same name is a match, not a near one
    assert near_names("Fa", facilities) == []


def test_a_conflicting_address_leaves_the_row_unplaced_with_both_facilities_to_choose_from() -> None:
    row = _row([{"facility_name": ["Tacoma Plant", "rule"],
                 "service_address": ["450 Valley Freight Rd, Kent, WA 98032", "rule"]}])
    assert row["facility_id"] is None and row["facility_basis"] is None
    assert row["facility_note"] == "Facility name matches Tacoma Plant but the address matches Kent Cannery. Choose the facility."
    assert row["facility_candidates"] == [{"facility_id": "fac-tac", "facility_name": "Tacoma Plant"},
                                          {"facility_id": "fac-kent", "facility_name": "Kent Cannery"}]


def test_a_conflict_in_another_state_names_it_and_offers_the_named_facility() -> None:
    row = _row([{"facility_name": ["Tacoma Plant", "rule"],
                 "service_address": ["4100 Deepwater Terminal Rd, Richmond, VA 23224", "rule"]}])
    assert row["facility_id"] is None
    assert row["facility_note"] == "Facility name matches Tacoma Plant but the address is in Virginia. Choose the facility."
    assert row["facility_candidates"] == [{"facility_id": "fac-tac", "facility_name": "Tacoma Plant"}]


def test_the_reviewer_can_still_choose_the_named_facility() -> None:
    row = _row([{"facility_name": ["Tacoma Plant", "rule"],
                 "service_address": ["4100 Deepwater Terminal Rd, Richmond, VA 23224", "rule"]}],
               {"D1": {"facilityId": "fac-tac"}})
    assert row["facility_id"] == "fac-tac" and row["facility_basis"]["confirmed"] is True


def test_rows_naming_different_facilities_are_not_labelled_with_the_first() -> None:
    row = _row([{"facility_name": ["Kent", "rule"]}, {"facility_name": ["Elsewhere Depot", "rule"]},
                {"facility_name": ["Kent", "rule"]}])
    assert row["facility_id"] is None
    assert row["facility_name"] == "Kent, Elsewhere Depot"
    assert "name different facilities (Kent, Elsewhere Depot)" in row["facility_note"]


def test_a_name_that_begins_a_setup_name_is_offered_never_placed() -> None:
    row = _row([{"facility_name": ["Kent", "rule"]}])
    assert row["facility_id"] is None and row["facility_note"] is None
    assert row["facility_candidates"] == [{"facility_id": "fac-kent", "facility_name": "Kent Cannery"}]


def test_a_number_that_agrees_with_the_name_places_it_despite_the_address() -> None:
    row = _row([{"facility_name": ["Tacoma Plant", "rule"], "account_number": ["2001-7788", "rule"],
                 "service_address": ["800 Fourth Ave, Seattle, WA 98104", "rule"]}])
    assert row["facility_id"] == "fac-tac"
    assert row["facility_basis"]["by"] == "account_number"


def test_a_number_that_points_elsewhere_does_not_rescue_the_name() -> None:
    row = _row([{"facility_name": ["Tacoma Plant", "rule"], "account_number": ["GRG-77120", "rule"],
                 "service_address": ["4100 Deepwater Terminal Rd, Richmond, VA 23224", "rule"]}])
    assert row["facility_id"] is None and "address is in Virginia" in row["facility_note"]
