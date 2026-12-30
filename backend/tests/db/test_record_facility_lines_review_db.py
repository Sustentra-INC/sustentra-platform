# ruff: noqa: F811
"""Review of PRO-157's taken-out facility lines: a bill counts at a facility only when its record settles which one.
Real app, Postgres and RLS; fictional data only."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from backend.app.api import reviews as reviews_api
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.services import line_plan
from backend.app.services.calculation_lines import planned_facility_anchor
from backend.tests.added_values_support import item
from backend.tests.db.test_document_record_db import (  # noqa: F401
    DOC, candidate_of, put, record_of, review, seeded, store, url,
)
from backend.tests.db.test_engagements import BASE, ORG_A, call, pytestmark  # noqa: F401
from backend.tests.db.test_record_reference_facility_db import accept, add_line, read_again
from backend.tests.db import test_record_reference_facility_db as shared
from backend.tests.services.test_engagement_recalculation_service import _engagement, _service
from backend.tests.services.test_line_plan import _entry, _plan

FACILITIES = [
    {"facilityId": "F-M", "name": "Missoula Plant", "address": "3105 Larch Basin Way, Missoula, MT 59808", "gridRegion": "NWPP"},
    {"facilityId": "F-T", "name": "Toledo Plant", "address": "12 Ferry St, Toledo, OH 43605", "gridRegion": "RFCW"},
]
LINES = "Choose the facility in Supporting documents."


@pytest.fixture(autouse=True)
def facilities(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shared, "FACILITIES", FACILITIES)


def bill(site: str | None, quantity: int = 100, month: str = "05", index: int | None = None) -> list[dict[str, Any]]:
    values = [("energy_type", "electricity", None), ("activity_quantity", quantity, "MWh"), ("activity_unit", "MWh", None),
              ("service_period_start", f"2025-{month}-01", None), ("service_period_end", f"2025-{month}-28", None),
              ("facility_name", site, None)]
    return [item(name, value, unit, record_index=index, document_id=DOC) for name, value, unit in values]


def two_sites(first: str | None = "Toledo Plant", second: str | None = "Missoula Plant") -> list[dict[str, Any]]:
    return bill(first, 100, "05", 0) + bill(second, 40, "06", 1)


def result_of(store: Any, engagement_id: str, chosen: str | None = None, by_site: bool = False) -> dict[str, Any]:
    settings = call("GET", f"{BASE}/{engagement_id}", "a_member").json()["settings"]
    if by_site:  # a line per facility, so one bill's open question does not hold the others' figure back
        lines = [_entry("facility", planned_facility_anchor(f), f["name"]) for f in FACILITIES]
        settings[line_plan.SETTINGS_KEY] = _plan(purchased_energy__electricity=lines)
    with scoped(S1Scope.tenant(ORG_A)):
        return _service(store).recalculate({**_engagement(), "id": engagement_id, "client_name": "Acme Foods", "settings": settings},
                                           lambda record: True, {DOC: {"facilityId": chosen}} if chosen else None)


def co2(store: Any, engagement_id: str, chosen: str | None = None, by_site: bool = False) -> float:
    category = result_of(store, engagement_id, chosen, by_site)["categories"].get("purchased_electricity_location_based") or {}
    return round(float(sum(line["mass_t"].get("CO2", 0.0) for line in category.get("lines", []))), 3)


def said(store: Any, engagement_id: str) -> list[str]:
    return [n["message"] for n in result_of(store, engagement_id)["needs_input"]]


def delete_read_line(engagement_id: str, *typed: str) -> None:
    record = record_of(engagement_id)["record"]
    record["reference"] = [p for p in record["reference"] if p["id"] != "ref-facility_name"]
    assert put(engagement_id, record).status_code == 200
    for value in typed:
        add_line(engagement_id, value)


def one_by_one(store: Any, index: int) -> None:
    with scoped(S1Scope.tenant(ORG_A)):
        for one in [i for i in store.results[DOC][-1]["items"] if i["record_index"] == index and i["normalized_value"] is not None]:
            reviews_api.current_service().submit_decision(candidate_of(one), "accepted", "m@acme.test", org_id=str(ORG_A))


def first_of_two(store: Any, *typed: str) -> str:
    """Two sites in one document; the second row accepted on its own, the first with its facility line deleted."""

    engagement_id = shared.set_up(store, two_sites())
    one_by_one(store, 1)
    delete_read_line(engagement_id, *typed)
    accept(engagement_id)
    return engagement_id


@pytest.mark.parametrize("typed", [(), ("Toledo Plant", "Missoula Plant")], ids=["deleted", "disagreeing"])
def test_another_sites_row_stays_off_the_facility_chosen_for_the_document(store: Any, typed: tuple[str, ...]) -> None:
    engagement_id = first_of_two(store, *typed)
    # as the app answers any row a document-wide choice contradicts: not counted at Toledo, and asked about
    assert co2(store, engagement_id, "F-T", by_site=True) == 41.337
    [asked] = [n["message"] for n in result_of(store, engagement_id, "F-T", by_site=True)["needs_input"]]
    assert "the whole document was placed on one facility, but the row names another (Missoula Plant)" in asked


def test_a_facility_set_after_an_accept_with_disagreeing_lines_counts(store: Any) -> None:
    items = bill("Toledo Plant")
    engagement_id = shared.set_up(store, items)
    accept(engagement_id)
    delete_read_line(engagement_id, "Toledo Plant", "Missoula Plant")
    accept(engagement_id)
    assert co2(store, engagement_id) == 0 and LINES in said(store, engagement_id)
    name = next(i for i in items if i["field_name"] == "facility_name")
    assert review(engagement_id, name, "Missoula Plant", None).status_code == 200
    assert co2(store, engagement_id) == 28.654


def test_rows_accepted_one_by_one_after_a_stale_total_count_where_they_say(store: Any) -> None:
    engagement_id = shared.set_up(store, two_sites("Toledo Plant", "Toledo Plant"))
    delete_read_line(engagement_id, "Toledo Plant", "Missoula Plant")
    accept(engagement_id)
    read_again(store, two_sites("Toledo Plant", "Toledo Plant") )
    again = copy.deepcopy(store.results[DOC][-1])
    next(i for i in again["items"] if i["field_name"] == "activity_quantity")["normalized_value"] = 101
    store.results[DOC][-1] = again
    one_by_one(store, 0)
    one_by_one(store, 1)
    assert co2(store, engagement_id) == 58.285


def test_a_reread_that_swaps_the_rows_keeps_the_question_on_the_same_bill(store: Any) -> None:
    items = two_sites()
    for one in items:
        one["record_key"] = f"r{one['record_index']}:2025-0{5 + one['record_index']}"
    engagement_id = shared.set_up(store, items)
    one_by_one(store, 1)
    delete_read_line(engagement_id, "Missoula Plant", "Toledo Plant")
    accept(engagement_id)
    assert co2(store, engagement_id, by_site=True) == 11.461
    swapped = copy.deepcopy(items)
    for one in swapped:
        old = one["record_index"]
        one["record_index"] = 1 - old
        one["candidate_id"] = one["candidate_id"].rsplit("::r", 1)[0] + f"::r{1 - old}"
        one["record_key"] = f"r{1 - old}:" + one["record_key"].split(":", 1)[1]
    read_again(store, sorted(swapped, key=lambda one: one["record_index"]))
    assert co2(store, engagement_id, by_site=True) == 11.461
    [asked] = [n["message"] for n in result_of(store, engagement_id, by_site=True)["needs_input"]]
    assert asked == ("1 accepted record not counted in this category: more than one listed facility matches the name "
                     f"or address. {LINES}")


@pytest.mark.parametrize("second", ["Toledo Plant.", "-", "  ", "Acme Foods - Toledo Plant"])
def test_one_facility_spelled_two_ways_or_a_blank_line_is_no_disagreement(store: Any, second: str) -> None:
    engagement_id = shared.set_up(store, bill("Toledo Plant"))
    accept(engagement_id)
    delete_read_line(engagement_id, "Toledo Plant", second) if second.strip() else delete_read_line(engagement_id, "Toledo Plant")
    accept(engagement_id)
    assert co2(store, engagement_id) == 41.337 and said(store, engagement_id) == []


def test_a_deleted_facility_stays_out_when_the_accepts_first_value_is_accepted_again(store: Any) -> None:
    items = bill("Toledo Plant")
    engagement_id = shared.set_up(store, items)
    accept(engagement_id)
    delete_read_line(engagement_id)
    accept(engagement_id)
    for one in items:
        if one["field_name"] != "facility_name":
            assert review(engagement_id, one, one["normalized_value"], one["unit"], "accepted").status_code == 200
    assert co2(store, engagement_id) == 0


def test_a_bill_whose_facility_line_was_deleted_is_not_told_to_add_a_facility(store: Any) -> None:
    engagement_id = shared.set_up(store, two_sites())
    one_by_one(store, 1)
    delete_read_line(engagement_id)
    accept(engagement_id)
    asked = " ".join(n["message"] for n in result_of(store, engagement_id, by_site=True)["needs_input"])
    assert "not in Methodology review" not in asked and "in Supporting documents" in asked
