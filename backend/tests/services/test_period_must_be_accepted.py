"""E6 (R30): a record's service period must be accepted (by a person, or by accept all) before the record counts,
including a period the rules read. A period nothing was read for, or one a reviewer rejected, is date_missing: the
record counts undated, as before.

Natural gas, Hub Table 1 per MMBtu: CO2 53.06 kg.  100 MMBtu x 53.06 / 1000 = 5.306 t.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.review_bulk_service import plan_accept_all
from backend.tests.services.calc_trace.recalc_scenarios import run
from backend.tests.services.test_calculation_lines import _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

PERIOD = ("service_period_start", "service_period_end")
CO2_100 = 100 * 53.06 / 1000  # 5.306 t


def _store(record: dict[str, Any], undecided: tuple[str, ...] = (), rejected: tuple[str, ...] = (),
           type_id: str = "CT-S1-FUELQTY") -> FakeStore:
    store = FakeStore()
    store.add_document("D1", type_id, [record])
    kept = []
    for review in store.reviews["D1"]:
        name = review["field_name"]
        if name in undecided:
            continue
        if name in rejected:
            review = {**review, "decision": "rejected", "reviewed_value": None, "reviewed_unit": None}
        kept.append(review)
    store.reviews["D1"] = kept
    return store


def _co2(response: dict[str, Any]) -> float | None:
    category = response["categories"]["stationary_combustion"]
    return None if category is None else float(category["total_mass_t"]["CO2"])


def _waiting(response: dict[str, Any]) -> list[tuple[str, list[str]]]:
    return [(i["document_id"], i["fields"]) for i in response["awaiting_review"]]


def test_a_period_the_rules_read_and_nobody_accepted_holds_the_record_back() -> None:
    response = run(_store(_gas(100), undecided=PERIOD))
    assert _co2(response) is None  # was 5.306 t: it counted with the period undecided
    assert _waiting(response) == [("D1", ["service_period_start", "service_period_end"])]
    assert response["categories"]["stationary_combustion"] is None


def test_one_side_of_the_period_unaccepted_still_holds_it() -> None:
    response = run(_store(_gas(100), undecided=("service_period_end",)))
    assert _co2(response) is None
    assert _waiting(response) == [("D1", ["service_period_end"])]


def test_the_accepted_period_counts_as_before() -> None:
    response = run(_store(_gas(100)))
    assert _co2(response) == pytest.approx(CO2_100, rel=1e-12)
    assert response["awaiting_review"] == []


def test_a_rejected_period_is_date_missing_and_the_record_counts_undated() -> None:
    response = run(_store(_gas(100), rejected=PERIOD))
    assert _co2(response) == pytest.approx(CO2_100, rel=1e-12)  # unchanged: the user decided, there is no date
    assert response["awaiting_review"] == []


def test_a_period_nothing_was_read_for_is_date_missing_and_counts_undated() -> None:
    record = _gas(100)
    del record["service_period_start"], record["service_period_end"]
    response = run(_store(record))
    assert _co2(response) == pytest.approx(CO2_100, rel=1e-12)
    assert response["awaiting_review"] == []


def test_an_ai_suggested_period_is_date_missing_and_the_record_counts_undated() -> None:
    store = _store(_gas(100), undecided=("service_period_start",))  # unchanged from BE-15d
    for item in store.results["D1"][0]["items"]:
        if item["field_name"] == "service_period_start":
            item["validation_flags"] = ["ai_suggested"]
    response = run(store)
    assert _co2(response) == pytest.approx(CO2_100, rel=1e-12)
    assert response["awaiting_review"] == []


def test_electricity_waits_for_its_period_as_well() -> None:
    store = _store(_elec(2, start="2025-01-01", end="2025-01-31"), undecided=PERIOD, type_id="CT-S2-ELEC")
    response = run(store, grid_regions={"Kansas City Plant": "NYUP"})
    assert _waiting(response) == [("D1", ["service_period_start", "service_period_end"])]
    accepted = run(_store(_elec(2), type_id="CT-S2-ELEC"), grid_regions={"Kansas City Plant": "NYUP"})
    assert accepted["awaiting_review"] == []
    assert response["categories"]["purchased_electricity_location_based"] != accepted["categories"][
        "purchased_electricity_location_based"]


def test_a_mobile_transaction_date_is_not_a_service_period() -> None:
    from backend.tests.services.test_engagement_recalculation_service import _diesel_purchase

    store = FakeStore()
    record = _diesel_purchase(600)
    store.add_document("FLEET", "CT-S1-MOBFUEL", [record])
    store.reviews["FLEET"] = [r for r in store.reviews["FLEET"] if r["field_name"] != "transaction_date"]
    assert all(i["document_id"] != "FLEET" for i in run(store)["awaiting_review"])


def test_accept_all_accepts_the_period_with_the_other_fields() -> None:
    store = _store(_gas(100), undecided=tuple(["fuel_type", "activity_quantity", "activity_unit", *PERIOD,
                                               "facility_name"]))
    for item in store.results["D1"][0]["items"]:  # ids as the review screen builds them
        item.update(evidence_id="EV-1", document_id="D1", display_label=item["field_name"],
                    candidate_id=f"candidate::EV-1::D1::{item['field_name']}::r1")
    plan = plan_accept_all(store.results["D1"], [], document_id="D1")
    accepted = {c["field_name"] for c in plan.accept}
    assert set(PERIOD) <= accepted and "activity_quantity" in accepted
    assert plan.skipped == []
