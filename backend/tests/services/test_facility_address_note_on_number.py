"""A bill placed by its account or meter number although its printed address differs from the facility's tells the
reviewer so (``facility_note`` on the placed row), and is placed and counted exactly as before. Fictional Setup (the
shared cases': Tacoma Plant, 1100 Port of Tacoma Rd, Tacoma, WA; account 2001-7788; meter M-44021)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import calculation_lines as cl
from backend.app.services.reviewed_evidence import place_on_facility, printed_place
from backend.tests.services.test_calculation_lines import _engagement, _tree_service
from backend.tests.services.test_engagement_recalculation_service import _own
from backend.tests.services.test_facility_basis import _row
from backend.tests.services.test_facility_identifiers import _recalc
from backend.tests.services.test_facility_placement_cases import DEFAULT_COMPANY, FACILITIES, _store

SEATTLE = "800 Fourth Ave, Seattle, WA 98104"
NOTE_ACCOUNT = ("A bill on this row was placed by account number; its printed address (Seattle, WA) differs from this "
                "facility's address.")
NOTE_METER = ("A bill on this row was placed by meter number; its printed address (Seattle, WA) differs from this "
              "facility's address.")


def _record(**fields: str) -> dict[str, Any]:
    return {"facility_name": ["Tacoma Plant", "rule"], **{k: [v, "rule"] for k, v in fields.items()}}


def test_a_conflicting_address_with_an_account_match_is_placed_and_noted() -> None:
    row = _row([_record(account_number="2001-7788", service_address=SEATTLE)])
    assert row["facility_id"] == "fac-tac"
    assert row["facility_basis"] == {"by": "account_number", "reason": "Account number matches Tacoma Plant",
                                     "confirmed": False}
    assert row["facility_note"] == NOTE_ACCOUNT
    assert row["facility_candidates"] == []


def test_a_conflicting_address_with_a_meter_match_is_placed_and_noted() -> None:
    row = _row([_record(meter_number="M-44021", service_address=SEATTLE)])
    assert row["facility_id"] == "fac-tac" and row["facility_basis"]["by"] == "meter_number"
    assert row["facility_note"] == NOTE_METER


def test_the_note_names_the_address_line_when_there_is_no_city_and_state() -> None:
    row = _row([_record(account_number="2001-7788", service_address="800 Fourth Ave Seattle")])
    assert row["facility_id"] == "fac-tac"
    assert row["facility_note"] == ("A bill on this row was placed by account number; its printed address "
                                    "(800 Fourth Ave Seattle) differs from this facility's address.")


@pytest.mark.parametrize("address", ["1100 Port of Tacoma Road, Tacoma, WA 98421", "Tacoma, WA", None])
def test_no_note_when_the_addresses_agree_or_the_bill_has_none(address: str | None) -> None:
    fields = {"account_number": "2001-7788", **({"service_address": address} if address else {})}
    row = _row([_record(**fields)])
    assert row["facility_id"] == "fac-tac" and row["facility_basis"]["by"] in ("facility_name", "account_number")
    assert row["facility_note"] is None


def test_no_note_when_the_facility_has_no_address() -> None:
    bare = [{**f, "address": None} if f["facilityId"] == "fac-tac" else f for f in FACILITIES]
    store = _store({"records": [_record(account_number="2001-7788", service_address=SEATTLE)]})
    engagement = {**_engagement(facilities=bare), "client_name": DEFAULT_COMPANY}
    rows = [r for r in _flatten(_tree_service(store).tree(engagement, _own, {}))]
    assert rows and all(r["facility_id"] == "fac-tac" and r["facility_note"] is None for r in rows)


def _flatten(node: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if node.get("document_id") == "D1" and "facility_id" in node:
            out.append(node)
        for value in node.values():
            out.extend(_flatten(value))
    elif isinstance(node, list):
        for value in node:
            out.extend(_flatten(value))
    return out


def test_a_conflict_with_no_number_is_still_left_unplaced_as_before() -> None:
    row = _row([_record(service_address=SEATTLE)])
    assert row["facility_id"] is None
    assert row["facility_note"].startswith("Facility name matches Tacoma Plant but the address")


def test_the_reviewers_own_choice_carries_no_address_note() -> None:
    row = _row([_record(account_number="2001-7788", service_address=SEATTLE)], {"D1": {"facilityId": "fac-tac"}})
    assert row["facility_basis"]["by"] == "reviewer" and row["facility_note"] is None


def test_a_note_for_one_record_is_not_shown_on_the_row_of_a_record_placed_elsewhere() -> None:
    store = _store({"records": [_record(account_number="2001-7788", service_address=SEATTLE),
                                {"facility_name": ["Kent Cannery", "rule"]}]})
    engagement = {**_engagement(facilities=FACILITIES), "client_name": DEFAULT_COMPANY}
    rows = _flatten(_tree_service(store).tree(engagement, _own, {}))
    by_facility = {r["facility_id"]: r["facility_note"] for r in rows}
    assert by_facility["fac-tac"] == NOTE_ACCOUNT and by_facility["fac-kent"] is None


def test_the_calculation_and_the_placement_do_not_change_and_no_total_moves() -> None:
    """The same bill with and without the conflicting address: the same facility, basis and calculation lines
    (a 1000 MMBtu gas bill: the lines are compared exactly, nothing is rounded)."""

    plain = {"records": [_record(account_number="2001-7788")]}
    noted = {"records": [_record(account_number="2001-7788", service_address=SEATTLE)]}
    lines = {}
    for label, case in (("plain", plain), ("noted", noted)):
        store = _store(case)
        loaded = _tree_service(store).load({**_engagement(facilities=FACILITIES), "client_name": DEFAULT_COMPANY},
                                           _own, {})
        found = place_on_facility(loaded.facilities, {}, "D1", loaded.docs[0].records[0], DEFAULT_COMPANY)
        assert found.facility is not None and found.facility["facilityId"] == "fac-tac"
        assert cl.unplaced_note(loaded.facilities, {}, "D1", loaded.docs[0].records[0], DEFAULT_COMPANY) is None
        result = _recalc(store, FACILITIES, DEFAULT_COMPANY, {})
        assert result["calculation_unplaced"] == [] and result["uncounted_values"]["documents"] == []
        lines[label] = result["calculation_lines"]
    assert lines["plain"] and lines["noted"] == lines["plain"]


@pytest.mark.parametrize("address,expected", [
    (SEATTLE, "Seattle, WA"),
    ("12 Elm St, Portland, Oregon 97201", "Portland, Oregon"),
    ("Richmond, VA", "Richmond, VA"),
    ("800 Fourth Ave Seattle WA", "800 Fourth Ave Seattle WA"),
    ("800 Fourth Ave, Seattle, WA 98104 Remit to: PO Box 9, Dallas, TX", "Seattle, WA"),
    ("  800   Fourth\nAve  ", "800 Fourth Ave"),
    ("800 Fourth Ave\nSeattle, WA 98104", "Seattle, WA"),
    ("800 Fourth Ave; Seattle; WA 98104", "Seattle, WA"),
    ("OR", "OR"),
    ("9" * 300, ("9" * 119) + "\u2026"),
    (("9" * 300) + " Ave, Seattle, WA", "Seattle, WA"),
    (("9" * 300) + " Ave Seattle WA", ("9" * 115) + "\u2026, WA"),
])
def test_how_the_printed_place_is_named(address: str, expected: str) -> None:
    assert printed_place(address) == expected


def test_two_conflicting_records_on_one_row_name_both_places_in_record_order() -> None:
    store = _store({"records": [_record(account_number="2001-7788", service_address=SEATTLE),
                                _record(account_number="2001-7788", service_address="12 Elm St, Portland, OR 97201"),
                                _record(account_number="2001-7788", service_address=SEATTLE)]})
    engagement = {**_engagement(facilities=FACILITIES), "client_name": DEFAULT_COMPANY}
    rows = _flatten(_tree_service(store).tree(engagement, _own, {}))
    assert rows and {r["facility_note"] for r in rows} == {
        "Bills on this row were placed by account number; their printed addresses (Seattle, WA; Portland, OR) "
        "differ from this facility's address."}


def test_the_note_does_not_claim_to_describe_a_row_basis_set_by_another_record() -> None:
    store = _store({"records": [{"facility_name": ["Tacoma Plant", "rule"]},
                                _record(account_number="2001-7788", service_address=SEATTLE)]})
    engagement = {**_engagement(facilities=FACILITIES), "client_name": DEFAULT_COMPANY}
    rows = _flatten(_tree_service(store).tree(engagement, _own, {}))
    assert rows and all(r["facility_id"] == "fac-tac" for r in rows)
    assert {r["facility_basis"]["by"] for r in rows} == {"facility_name"}  # the row's basis is the first record's
    assert {r["facility_note"] for r in rows} == {NOTE_ACCOUNT}  # the note speaks of "a bill on this row"
