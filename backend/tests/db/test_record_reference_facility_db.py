# ruff: noqa: F811
"""A Reference information line the reviewer adds under a known label ("Facility or site name") is that field's value
once the record is accepted: the electricity bill below names no facility of its own. Real app, Postgres and RLS;
fictional data only."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.core.s1_scope import S1Scope, scoped
from backend.tests.added_values_support import EVIDENCE, extraction_result, item
from backend.tests.db.test_document_record_db import (  # noqa: F401
    DOC, decisions, record_of, put, seeded, store, url,
)
from backend.tests.db.test_engagements import BASE, ORG_A, call, pytestmark  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import _engagement, _service

NAME = "Facility or site name"
SAID = "The facility lines on this record name different facilities. Choose the facility."
FACILITIES = [
    {"facilityId": "F-M", "name": "Missoula Plant", "address": "3105 Larch Basin Way, Missoula, MT 59808",
     "gridRegion": "NWPP", "meterNumbers": ["BL-730266"]},
    {"facilityId": "F-T", "name": "Toledo Plant", "address": "12 Ferry St, Toledo, OH 43605", "gridRegion": "RFCW"},
]


def bill(meter: str | None = None) -> list[dict[str, Any]]:
    """May 2025, 100 MWh, no facility name and no address. ``meter``: read by Sustentra's AI alone."""

    items = [item("energy_type", "electricity", None), item("activity_quantity", 100, "MWh"),
             item("activity_unit", "MWh", None), item("service_period_start", "2025-05-01", None),
             item("service_period_end", "2025-05-31", None), item("facility_name", None, None),
             item("service_address", None, None)]
    if meter:
        items.append(item("meter_number", meter, None, flags=["ai_suggested"]))
    return items


def set_up(store: Any, items: list[dict[str, Any]]) -> str:
    created = call("POST", BASE, "a_member", {"name": "FY2025", "reporting_period_start": "2025-01-01",
                                              "reporting_period_end": "2025-12-31",
                                              "settings": {"facilities": FACILITIES}})
    assert created.status_code == 201, created.text
    engagement_id = created.json()["id"]
    store.documents.append({"document_id": DOC, "engagement_id": engagement_id, "org_id": str(ORG_A),
                            "evidence_id": EVIDENCE, "file_name": "bill.pdf", "mime_type": "application/pdf",
                            "processing_status": "completed"})
    read_again(store, items)
    store.reviews[DOC] = []
    return engagement_id


def read_again(store: Any, items: list[dict[str, Any]]) -> None:
    result = extraction_result(items, str(ORG_A), canonical_type_id="CT-S2-ELEC")
    store.results.setdefault(DOC, []).append({**result, "created_at": datetime.now(UTC).isoformat()})


def calculated(store: Any, engagement_id: str, chosen: str | None = None) -> tuple[float, list[str]]:
    """(location-based CO2 mass of purchased electricity, the grid region items' messages)."""

    settings = call("GET", f"{BASE}/{engagement_id}", "a_member").json()["settings"]
    with scoped(S1Scope.tenant(ORG_A)):
        result = _service(store).recalculate(
            {**_engagement(), "id": engagement_id, "settings": settings}, lambda record: True,
            {DOC: {"facilityId": chosen}} if chosen else None)
    category = result["categories"].get("purchased_electricity_location_based") or {}
    return (float(sum(line["mass_t"].get("CO2", 0.0) for line in category.get("lines", []))),
            [i["message"] for i in result["needs_input"] if i["kind"] == "grid_region"])


def add_line(engagement_id: str, value: str, label: str = NAME) -> None:
    record = record_of(engagement_id)["record"]
    record["reference"].append({"label": label, "value": value})
    assert put(engagement_id, record).status_code == 200


def accept(engagement_id: str) -> dict:
    answer = call("POST", url(engagement_id, "/accept"), "a_member")
    assert answer.status_code == 200, answer.text
    return answer.json()


def facility_values() -> list[Any]:
    """The facility values that stand in the stored decisions."""

    gone = {d.get("retracts_review_decision_id") for d in decisions() if d["decision"] == "retracted"}
    return [d.get("reviewed_value") for d in decisions() if d["field_name"] == "facility_name"
            and d["decision"] != "retracted" and d["review_decision_id"] not in gone]


def lines(shown: dict) -> list[tuple[str, str]]:
    return [(p["label"], p["value"]) for p in shown["record"]["reference"]]


def test_a_typed_facility_places_the_bill_once_accepted_and_edit_clear_and_undo_follow(store: Any) -> None:
    engagement_id = set_up(store, bill())
    accept(engagement_id)
    nowhere, asked = calculated(store, engagement_id)
    assert nowhere == 0 and "Unnamed facility" in asked[0]  # the fault's starting point

    add_line(engagement_id, "Missoula Plant")
    assert calculated(store, engagement_id)[0] == 0  # saved is not accepted
    assert lines(accept(engagement_id)) == [(NAME, "Missoula Plant")]
    placed, asked = calculated(store, engagement_id)
    assert placed > 0 and asked == []
    assert facility_values() == ["Missoula Plant"]
    assert lines(record_of(engagement_id)) == [(NAME, "Missoula Plant")]  # shown once, never a second line

    record = record_of(engagement_id)["record"]
    record["reference"][0]["value"] = "Toledo Plant"
    assert put(engagement_id, record).json()["accepted"] is None
    assert facility_values() == [] and calculated(store, engagement_id)[0] == 0
    accept(engagement_id)
    assert facility_values() == ["Toledo Plant"]
    other = calculated(store, engagement_id)[0]
    assert other > 0 and other != pytest.approx(placed)  # RFCW's rate now

    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    assert facility_values() == [] and calculated(store, engagement_id)[0] == 0
    assert lines(record_of(engagement_id)) == [(NAME, "Toledo Plant")]

    accept(engagement_id)
    record = record_of(engagement_id)["record"]
    record["reference"] = []
    put(engagement_id, record)
    accept(engagement_id)
    assert facility_values() == [] and calculated(store, engagement_id)[0] == 0


def test_a_reread_that_still_finds_no_facility_keeps_the_typed_one(store: Any) -> None:
    engagement_id = set_up(store, bill())
    add_line(engagement_id, "Missoula Plant")
    accept(engagement_id)
    placed = calculated(store, engagement_id)[0]
    read_again(store, copy.deepcopy(bill()))
    assert calculated(store, engagement_id)[0] == pytest.approx(placed) and placed > 0
    shown = record_of(engagement_id)
    assert shown["accepted"] is not None and lines(shown) == [(NAME, "Missoula Plant")]


def test_an_unknown_name_is_named_and_a_chosen_facility_wins(store: Any) -> None:
    engagement_id = set_up(store, bill())
    add_line(engagement_id, "Larch Yard", label="  facility OR site name ")
    accept(engagement_id)
    value, asked = calculated(store, engagement_id)
    assert value == 0 and "Larch Yard" in asked[0]
    chosen, asked = calculated(store, engagement_id, chosen="F-T")
    assert chosen > 0 and asked == []


def test_two_added_lines_that_disagree_and_an_unknown_label_give_no_facility(store: Any) -> None:
    engagement_id = set_up(store, bill())
    add_line(engagement_id, "Missoula Plant")
    add_line(engagement_id, "Toledo Plant")
    add_line(engagement_id, "Missoula Plant", label="Plant")
    accept(engagement_id)
    assert facility_values() == []
    assert calculated(store, engagement_id)[0] == 0


def test_typed_address_account_and_meter_lines_are_those_fields(store: Any) -> None:
    engagement_id = set_up(store, bill())
    add_line(engagement_id, "BL-730266", label="Meter number")
    add_line(engagement_id, "610-88342", label="Account number (including the supplier's account number on unbundled bills)")
    accept(engagement_id)
    standing = {d["field_name"]: d.get("reviewed_value") for d in decisions() if d["decision"] == "edited"}
    assert standing["meter_number"] == "BL-730266" and standing["account_number"] == "610-88342"
    assert calculated(store, engagement_id)[0] > 0  # placed by the meter number the facility list has


def test_the_ais_meter_number_places_the_bill_only_once_accepted(store: Any) -> None:
    engagement_id = set_up(store, bill(meter="BL-730266"))
    assert calculated(store, engagement_id)[0] == 0
    accept(engagement_id)
    assert calculated(store, engagement_id)[0] > 0


def test_a_typed_facility_places_a_document_total_too(store: Any) -> None:
    """Two records of one bill (April and May, 100 MWh each), neither naming a facility: one Accept for the total."""

    items = []
    for index, month in ((1, "04"), (2, "05")):
        for one in bill():
            name = one["field_name"]
            value = f"2025-{month}-01" if name == "service_period_start" else \
                f"2025-{month}-28" if name == "service_period_end" else one["normalized_value"]
            items.append(item(name, value, one["unit"], record_index=index))
    engagement_id = set_up(store, items)
    add_line(engagement_id, "Missoula Plant")
    accept(engagement_id)
    assert facility_values() == ["Missoula Plant"]
    value, asked = calculated(store, engagement_id)
    assert value > 0 and asked == []


def named(name: str) -> list[dict[str, Any]]:
    """The bill, with the facility name the read found, and the meter number of the Missoula Plant."""

    return [item("facility_name", name, None) if one["field_name"] == "facility_name" else one
            for one in bill()] + [item("meter_number", "BL-730266", None)]


def retype(engagement_id: str, *values: str) -> None:
    """Delete the record's facility line and type ``values`` as facility lines."""

    record = record_of(engagement_id)["record"]
    record["reference"] = [p for p in record["reference"] if p["label"] != NAME]
    record["reference"] += [{"label": NAME, "value": value} for value in values]
    assert put(engagement_id, record).status_code == 200


def test_a_deleted_facility_does_not_count_when_the_typed_lines_disagree(store: Any) -> None:
    engagement_id = set_up(store, named("Toledo Plant"))
    accept(engagement_id)
    at_toledo = calculated(store, engagement_id)[0]
    assert at_toledo > 0

    retype(engagement_id, "Missoula Plant", "Toledo Plant")
    accept(engagement_id)
    nowhere, asked = calculated(store, engagement_id)
    assert nowhere == 0 and asked == [SAID]  # nor by the meter number, nor under the deleted name
    assert facility_values() == []
    assert calculated(store, engagement_id, chosen="F-T")[0] == pytest.approx(at_toledo)

    read_again(store, named("Toledo Plant"))
    assert calculated(store, engagement_id)[0] == 0

    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    accept_one = record_of(engagement_id)["record"]
    accept_one["reference"] = [p for p in accept_one["reference"] if p["value"] != "Toledo Plant"]
    assert put(engagement_id, accept_one).status_code == 200
    accept(engagement_id)
    placed, asked = calculated(store, engagement_id)
    assert facility_values() == ["Missoula Plant"] and asked == [] and 0 < placed != pytest.approx(at_toledo)


def test_disagreeing_lines_place_a_document_total_nowhere(store: Any) -> None:
    items = []
    for index, month in ((1, "04"), (2, "05")):
        for one in named("Toledo Plant"):
            name = one["field_name"]
            value = f"2025-{month}-01" if name == "service_period_start" else \
                f"2025-{month}-28" if name == "service_period_end" else one["normalized_value"]
            items.append(item(name, value, one["unit"], record_index=index))
    engagement_id = set_up(store, items)
    retype(engagement_id, "Missoula Plant", "Toledo Plant")
    accept(engagement_id)
    value, asked = calculated(store, engagement_id)
    assert value == 0 and asked == [SAID]


def test_only_disagreeing_lines_get_the_sentence(store: Any) -> None:
    engagement_id = set_up(store, bill())
    accept(engagement_id)
    assert "Unnamed facility" in calculated(store, engagement_id)[1][0]  # nothing typed: the question as before
    add_line(engagement_id, "Missoula Plant")
    add_line(engagement_id, "Toledo Plant")
    accept(engagement_id)
    assert calculated(store, engagement_id)[1] == [SAID]
