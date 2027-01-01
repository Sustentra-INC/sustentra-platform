"""Inquiry coverage: what arrived and what is missing, from the Evidence tree's own documents. Invented data."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from backend.app.services import calculation_lines as cl
from backend.app.services import inquiry_coverage as coverage
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.services.test_calculation_lines import KC, STL, _elec, _gas, _tree_service
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own

YEAR = (date(2025, 1, 1), date(2025, 12, 31))


def _engagement() -> dict:
    return {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
            "settings": {"facilities": [KC, STL]}}


def _found(store: FakeStore, decisions: dict | None = None) -> list[coverage.Arrival]:
    return coverage.arrivals(_tree_service(store).load(_engagement(), _own, decisions))


def _line(period: str = "Jan to Dec 2025", category: str = "stationary:natural-gas",
          facility: str = "Kansas City Plant") -> dict[str, Any]:
    start, end = coverage.parse_period(period, YEAR)
    return {"category_key": category, "facility": facility, "period_text": period, "period_start": start,
            "period_end": end, "measure": coverage.measure_of(category, period)}


def _bills(*spans: tuple[str, str, str]) -> FakeStore:
    store = FakeStore()
    for name, start, end in spans:
        store.add_document(name, "CT-S1-FUELQTY", [_gas(100, start, end)], decision=None)
    return store


@pytest.mark.parametrize(("words", "start", "end"), [
    ("Jan to Dec 2025", "2025-01-01", "2025-12-31"),
    ("January 2025 to March 2025", "2025-01-01", "2025-03-31"),
    ("Q1 to Q4 2025", "2025-01-01", "2025-12-31"),
    ("Q2 2025", "2025-04-01", "2025-06-30"),
    ("FY 2025", "2025-01-01", "2025-12-31"),
    ("2025", "2025-01-01", "2025-12-31"),
    ("Aug 2025", "2025-08-01", "2025-08-31"),
    ("Jul 2024 - Jun 2025", "2024-07-01", "2025-06-30"),
    ("2025-01-15 to 2025-02-14", "2025-01-15", "2025-02-14"),
])
def test_period_words_are_read(words: str, start: str, end: str) -> None:
    assert coverage.parse_period(words, YEAR) == (date.fromisoformat(start), date.fromisoformat(end))


@pytest.mark.parametrize("words", ["", "all year", "Nov to Feb 2025", "FY 2019", "Jan", "13 2025", "Q5 2025",
                                   "1900 to 2025", "Jan to Feb to Mar 2025"])
def test_period_words_that_cannot_be_read_give_no_dates(words: str) -> None:
    assert coverage.parse_period(words, YEAR) == (None, None)


def test_a_fiscal_year_is_the_reporting_period() -> None:
    fiscal = (date(2024, 7, 1), date(2025, 6, 30))
    assert coverage.parse_period("FY 2025", fiscal) == fiscal
    assert coverage.parse_period("FY 2025", (None, None)) == (None, None)
    for period in (YEAR, fiscal, (date(2025, 1, 15), date(2025, 3, 10)), (date(2025, 8, 1), date(2025, 8, 31))):
        assert coverage.parse_period(coverage.period_words(*period), YEAR) == period


def test_nothing_has_arrived() -> None:
    seen = coverage.coverage(_line(), [])
    assert seen["received"] == [] and not seen["coversPeriod"] and seen["missing"] == "Jan to Dec 2025"


def test_a_quarter_bill_leaves_the_other_months_missing() -> None:
    seen = coverage.coverage(_line(), _found(_bills(("Q1", "2025-01-01", "2025-03-31"))))
    assert seen["missing"] == "Apr to Dec 2025" and seen["missingMonths"][0] == "2025-04"
    assert seen["received"] == [{"documentId": "Q1", "fileName": "Q1.pdf", "arrivedAt": None, "start": "2025-01-01",
                                 "end": "2025-03-31", "noDates": False}]


def test_a_yearly_bill_covers_the_period() -> None:
    seen = coverage.coverage(_line(), _found(_bills(("Y", "2025-01-01", "2025-12-31"))))
    assert seen["coversPeriod"] and seen["missing"] is None and seen["missingMonths"] == []


def test_a_gap_in_the_middle_and_a_month_covered_only_in_part_are_missing() -> None:
    store = _bills(("A", "2025-01-01", "2025-07-31"), ("B", "2025-09-01", "2025-11-15"))
    seen = coverage.coverage(_line(), _found(store))
    assert seen["missing"] == "Aug 2025, Nov to Dec 2025"


@pytest.mark.parametrize("line", [
    _line(facility="St Louis Plant"), _line(category="purchased_energy:electricity"), _line(category="mobile"),
    _line(facility=""), _line(category=""), _line(category=cl.BLOCK_SUMMARY),
])
def test_a_file_for_another_line_does_not_count(line: dict) -> None:
    seen = coverage.coverage(line, _found(_bills(("Y", "2025-01-01", "2025-12-31"))))
    assert seen["received"] == [] and not seen["coversPeriod"]


def test_a_category_wide_line_takes_the_bill() -> None:
    found = _found(_bills(("Y", "2025-01-01", "2025-12-31")))
    for line in (_line(category="stationary"), _line(facility="  kansas city plant ")):
        assert coverage.coverage(line, found, 2)["coversPeriod"]


def test_a_company_wide_line_of_an_engagement_with_one_facility_is_covered_by_its_bills() -> None:
    seen = coverage.coverage(_line(facility="Company-wide"), _found(_bills(("Y", "2025-01-01", "2025-12-31"))), 1)
    assert seen["coversPeriod"] and seen["missing"] is None and seen["missingByFacility"] == []


@pytest.mark.parametrize("sites", [2, 7, 0])  # 0: the facility list is not known
def test_one_sites_bills_never_finish_a_company_wide_line_of_several(sites: int) -> None:
    seen = coverage.coverage(_line(facility="Company-wide"), _found(_bills(("Y", "2025-01-01", "2025-12-31"))), sites)
    assert not seen["coversPeriod"] and seen["received"] and seen["missing"] is None


def test_a_company_wide_line_lists_the_missing_months_of_each_facility_that_has_sent() -> None:
    store = _bills(("KC", "2025-01-01", "2025-07-31"))
    store.add_document("STL", "CT-S1-FUELQTY", [_gas(50, "2025-01-01", "2025-10-31", plant="St Louis Plant")],
                       decision=None)
    seen = coverage.coverage(_line(facility="Company-wide"), _found(store), 3)  # the third has sent nothing
    assert seen["missingByFacility"] == [
        {"facility": "Kansas City Plant", "missing": "Aug to Dec 2025",
         "missingMonths": ["2025-08", "2025-09", "2025-10", "2025-11", "2025-12"]},
        {"facility": "St Louis Plant", "missing": "Nov to Dec 2025", "missingMonths": ["2025-11", "2025-12"]}]
    assert seen["missing"] == "Aug to Dec 2025" and not seen["coversPeriod"]
    nothing = coverage.coverage(_line(facility="Company-wide"), [], 3)
    assert nothing["missing"] == "Jan to Dec 2025" and nothing["missingByFacility"] == []


def test_one_listed_site_is_done_only_on_bills_placed_there() -> None:
    line = _line(facility="Company-wide")
    half = ("A", "2025-01-01", "2025-06-30")
    for plant, missing in (("Boise Depot", "Jul to Dec 2025"), ("", None)):  # another site; no site named
        store = _bills(half)
        store.add_document("B", "CT-S1-FUELQTY", [_gas(100, "2025-07-01", "2025-12-31", plant=plant)], decision=None)
        seen = coverage.coverage(line, _found(store), 1)
        assert not seen["coversPeriod"] and seen["missing"] == missing and len(seen["received"]) == 2, plant


@pytest.mark.parametrize("facility", ["Kansas City Plant", "Company-wide"])
@pytest.mark.parametrize("decision", ["rejected", "needs_more_evidence"])
def test_a_rejected_or_waiting_record_covers_nothing(facility: str, decision: str) -> None:
    store = FakeStore()
    store.add_document("Y", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-12-31")], decision=decision)
    seen = coverage.coverage(_line(facility=facility), _found(store), 1)
    assert not seen["coversPeriod"] and seen["missing"] == "Jan to Dec 2025"  # a rejected name also loses the site


def test_two_sites_of_one_name_are_never_finished_by_one_of_them() -> None:
    first = coverage.Arrival("D1", "a.pdf", None, "stationary", "natural-gas", frozenset({"plant"}), date(2025, 1, 1),
                             date(2025, 12, 31), True, "Plant", facility_id="f1", shared_name=True)
    seen = coverage.coverage(_line(facility="Plant"), [first], 2)
    assert not seen["coversPeriod"] and seen["received"]
    second = replace(first, document_id="D2", facility_id="f2", end=date(2025, 3, 31))
    seen = coverage.coverage(_line(facility="Plant"), [first, second], 2)
    assert [e["missing"] for e in seen["missingByFacility"]] == ["Apr to Dec 2025"] and not seen["coversPeriod"]


def test_files_naming_no_facility_are_a_group_of_their_own() -> None:
    store = FakeStore()
    store.add_document("Y", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-02-28", plant="")], decision=None)
    seen = coverage.coverage(_line(facility="Company-wide"), _found(store), 2)
    assert seen["received"] and seen["missing"] == "Mar to Dec 2025" and seen["missingByFacility"] == []
    whole = coverage.coverage(_line(facility="Company-wide"), _found(_bills_without_a_site()), 2)
    assert whole["missing"] is None and not whole["coversPeriod"]  # only Mark complete finishes it


def _bills_without_a_site() -> FakeStore:
    store = FakeStore()
    store.add_document("Z", "CT-S1-FUELQTY", [_gas(100, "2025-01-01", "2025-12-31", plant="")], decision=None)
    return store


def test_a_company_wide_line_with_no_period_is_not_finished_by_one_sites_list() -> None:
    listed = coverage.Arrival("L", "list.xlsx", None, "mobile", None, frozenset({"kansas city plant"}), None, None,
                              False, "Kansas City Plant")
    line = _line(period="", category="mobile", facility="Company-wide")
    assert coverage.coverage(line, [listed], 1)["coversPeriod"] and not coverage.coverage(line, [listed], 2)["coversPeriod"]


@pytest.mark.parametrize("decision", [
    {"COPY": {"disposition": "withdrawn"}},
    {"COPY": {"relationships": [{"kind": "duplicate", "otherDocumentId": "FIRST"}]}},
    {"FIRST": {"relationships": [{"kind": "supersedes", "otherDocumentId": "COPY"}]}},  # FIRST replaces COPY
])
def test_withdrawn_duplicate_and_replaced_documents_do_not_count(decision: dict) -> None:
    store = _bills(("FIRST", "2025-01-01", "2025-03-31"), ("COPY", "2025-04-01", "2025-12-31"))
    seen = coverage.coverage(_line(), _found(store, decision))
    assert [r["documentId"] for r in seen["received"]] == ["FIRST"] and seen["missing"] == "Apr to Dec 2025"


def test_a_bill_whose_dates_could_not_be_read_is_flagged() -> None:
    store = FakeStore()
    record = _gas()
    del record["service_period_start"], record["service_period_end"]
    store.add_document("SCAN", "CT-S1-FUELQTY", [record], decision=None)
    seen = coverage.coverage(_line(), _found(store))
    assert seen["noDates"] and seen["received"][0]["noDates"] and seen["missing"] == "Jan to Dec 2025"


def test_a_client_upload_still_waiting_to_be_filed_counts() -> None:
    inbox = {"Y": {"placements": [{"from": cl.ALL_PLACES, "to": cl.CLIENT_UPLOADS}]}}
    seen = coverage.coverage(_line(), _found(_bills(("Y", "2025-01-01", "2025-12-31")), inbox), 2)
    assert seen["coversPeriod"]


def test_a_document_a_person_moved_off_its_line_does_not_count_for_it() -> None:
    moved = {"Y": {"placements": [{"from": "s1:stationary:natural-gas:company",
                                   "to": cl.SUPPORTING_UNASSIGNED}]}}
    assert coverage.coverage(_line(), _found(_bills(("Y", "2025-01-01", "2025-12-31")), moved))["received"] == []


def test_a_document_with_no_period_is_done_when_one_arrives_but_a_bill_does_not_count() -> None:
    line = _line(period="", category="mobile")
    assert line["measure"] == coverage.NONE
    listed = coverage.Arrival("L", "list.xlsx", None, "mobile", None, frozenset({"kansas city plant"}), None, None,
                              False)
    bill = coverage.Arrival("B", "fuel.pdf", None, "mobile", None, frozenset({"kansas city plant"}), None, None, True)
    assert coverage.coverage(line, [bill])["coversPeriod"] is False
    assert coverage.coverage(line, [listed])["coversPeriod"] and not coverage.coverage(line, [listed])["noDates"]


def test_single_date_records_are_never_done_by_themselves() -> None:
    line = _line(period="Jan to Dec 2025", category="fugitive:r-410a")
    assert line["measure"] == coverage.SINGLE_DATE
    visit = coverage.Arrival("V", "log.pdf", None, "fugitive", "r-410a", frozenset({"kansas city plant"}),
                             date(2025, 3, 2), date(2025, 3, 2), True)
    seen = coverage.coverage(line, [visit])
    assert seen["received"] and not seen["coversPeriod"] and seen["missing"] is None


def test_working_out_coverage_moves_no_emission_total() -> None:
    store = FakeStore()
    store.add_document("ACCEPTED", "CT-S1-FUELQTY", [_gas(310, "2025-01-01", "2025-01-31")])
    store.add_document("BOUGHT", "CT-S2-ELEC", [_elec(5)])

    def totals() -> Any:
        return EngagementRecalculationService(store, store, store).recalculate(_engagement(), _own)["scope_totals"]

    before = totals()
    # a new file arrives: Inquiry counts it at once, the totals do not until a person accepts its values
    store.add_document("NEW", "CT-S1-FUELQTY", [_gas(900, "2025-02-01", "2025-12-31")], decision=None)
    assert coverage.coverage(_line(), _found(store))["coversPeriod"]
    assert totals() == before
