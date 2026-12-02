"""How a bill's Setup facility was found, shown to the reviewer: the Evidence tree row's ``facility_basis`` and
``facility_candidates``. A match by account or meter number is a suggestion to confirm (``confirmed`` false): only the
reviewer's own choice is confirmed. Names, accounts and meters are the shared cases' invented Setup facilities."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import calculation_lines as cl
from backend.app.services.facility_identifiers import match_by_identifier, matches_sentence
from backend.tests.services.test_calculation_lines import _engagement, _tree_service
from backend.tests.services.test_engagement_recalculation_service import _own
from backend.tests.services.test_facility_placement_cases import DEFAULT_COMPANY, FACILITIES, _rows, _store


def _row(records: list[dict[str, Any]], decisions: dict[str, Any] | None = None) -> dict[str, Any]:
    case = {"records": records}
    store = _store(case)
    engagement = {**_engagement(facilities=FACILITIES), "client_name": DEFAULT_COMPANY}
    tree = _tree_service(store).tree(engagement, _own, decisions or {})
    rows = _rows(tree)
    assert rows
    assert all(r["facility_basis"] == rows[0]["facility_basis"] for r in rows)  # every filing of the bill agrees
    return rows[0]


def test_an_account_number_places_the_bill_as_a_suggestion_with_its_reason() -> None:
    row = _row([{"account_number": ["2001 7788", "rule"]}])
    assert row["facility_id"] == "fac-tac"
    assert row["facility_basis"] == {"by": "account_number", "reason": "Account number matches Tacoma Plant",
                                     "confirmed": False}
    assert row["facility_candidates"] == []


def test_a_meter_number_places_it_the_same_way() -> None:
    row = _row([{"account_number": ["E-55604", "rule"]}, ])  # an account that matches nothing
    assert row["facility_id"] is None and row["facility_basis"] is None
    row = _row([{"meter_number": ["E-55604", "rule"]}])
    assert row["facility_id"] == "fac-kent"
    assert row["facility_basis"]["by"] == "meter_number"
    assert row["facility_basis"]["reason"] == "Meter number matches Kent Cannery"
    assert row["facility_basis"]["confirmed"] is False


def test_a_number_listed_on_two_facilities_places_nothing_and_offers_both() -> None:
    row = _row([{"account_number": ["7700-1234", "rule"]}])
    assert row["facility_id"] is None and row["facility_basis"] is None
    assert row["facility_note"] and "listed on two facilities" in row["facility_note"]
    assert row["facility_candidates"] == [{"facility_id": "fac-spn", "facility_name": "Spokane North"},
                                          {"facility_id": "fac-sps", "facility_name": "Spokane South"}]


def test_a_number_in_no_facility_leaves_the_row_as_it_was() -> None:
    row = _row([{"account_number": ["9999-0000", "rule"]}])
    assert row["facility_id"] is None and row["facility_basis"] is None
    assert row["facility_candidates"] == [] and row["facility_note"] is None


def test_a_number_only_the_ai_read_is_not_a_suggestion() -> None:
    row = _row([{"account_number": ["2001-7788", "ai_only"]}])
    assert row["facility_id"] is None and row["facility_basis"] is None


def test_a_name_match_is_also_described_and_unconfirmed() -> None:
    row = _row([{"facility_name": ["Tacoma Plant", "rule"]}])
    assert row["facility_basis"] == {"by": "facility_name", "reason": "Facility name matches Tacoma Plant",
                                     "confirmed": False}


def test_only_the_reviewers_own_choice_is_confirmed() -> None:
    row = _row([{"account_number": ["2001-7788", "rule"]}], {"D1": {"facilityId": "fac-kent"}})
    assert row["facility_id"] == "fac-kent"
    assert row["facility_basis"] == {"by": "reviewer", "reason": "Chosen by the reviewer: Kent Cannery",
                                     "confirmed": True}


def test_a_bill_with_several_records_is_decided_record_by_record() -> None:
    store = _store({"records": [{"account_number": ["2001-7788", "rule"]}, {"account_number": ["7700-1234", "rule"]},
                                {"meter_number": ["E-55604", "rule"]}]})
    engagement = {**_engagement(facilities=FACILITIES), "client_name": DEFAULT_COMPANY}
    loaded = _tree_service(store).load(engagement, _own, {})
    doc = loaded.docs[0]
    by_index = {r.record_index: i for i, r in enumerate(doc.records)}
    assert [doc.facility_basis[by_index[n]] and doc.facility_basis[by_index[n]]["reason"] for n in (1, 2, 3)] == [
        "Account number matches Tacoma Plant", None, "Meter number matches Kent Cannery"]
    assert [c["facility_name"] for c in doc.facility_candidates[by_index[2]]] == ["Spokane North", "Spokane South"]


@pytest.mark.parametrize("account", ["", " ", "0", "12", "ž" * 5000, "２００１-７７８８", "2001-7788" * 500])
def test_hostile_numbers_never_break_the_row(account: str) -> None:
    row = _row([{"account_number": [account, "rule"]}])
    assert row["facility_basis"] is None or row["facility_basis"]["by"] == "account_number"


def test_the_matching_step_names_the_kind_and_the_candidates() -> None:
    hit = match_by_identifier("2001-7788", None, FACILITIES)
    assert hit.kind == "account" and hit.facility is not None and hit.facility["facilityId"] == "fac-tac"
    both = match_by_identifier("7700-1234", None, FACILITIES)
    assert both.facility is None and [c["facilityId"] for c in both.candidates] == ["fac-spn", "fac-sps"]
    apart = match_by_identifier("2001-7788", "E-55604", FACILITIES)  # account and meter on different facilities
    assert apart.ambiguous and {c["facilityId"] for c in apart.candidates} == {"fac-tac", "fac-kent"}
    assert match_by_identifier("0000", None, FACILITIES).facility is None  # too few digits to trust
    assert matches_sentence("meter", "  Kent   Cannery ") == "Meter number matches Kent Cannery"


def test_the_calculation_still_uses_the_same_placement() -> None:
    store = _store({"records": [{"account_number": ["2001-7788", "rule"]}]})
    engagement = {**_engagement(facilities=FACILITIES), "client_name": DEFAULT_COMPANY}
    loaded = _tree_service(store).load(engagement, _own, {})
    record = loaded.docs[0].records[0]
    found = cl.facility_match(loaded.facilities, {}, "D1", record, DEFAULT_COMPANY)
    assert found is not None and found[0]["facilityId"] == "fac-tac"
    assert cl.facility_placement(loaded.facilities, {}, "D1", record, DEFAULT_COMPANY).facility is found[0]
