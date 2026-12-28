# ruff: noqa: F811
"""A quantity whose unit the calculation can't read counted nothing once accepted. Accept refuses it as it refuses an
incomplete quantity; one by one it says the unit can't be read, and accept all leaves it."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.document_record import unreadable_unit
from backend.tests.db.test_document_record_db import (  # noqa: F401
    DOC, add_document, co2, decisions, make_engagement, put, record_of, seeded, store, total_co2, url,
)
from backend.tests.db.test_engagements import BASE, ORG_A, call, pytestmark  # noqa: F401
from backend.tests.added_values_support import EVIDENCE


@pytest.fixture
def engagement_id(store: Any) -> str:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    return engagement_id


def typed(engagement_id: str, **over: Any) -> Any:
    page = record_of(engagement_id)
    saved = put(engagement_id, {**page["record"], **over, "version": page["version"]})
    assert saved.status_code == 200, saved.text
    return call("POST", url(engagement_id, "/accept"), "a_member", {"version": saved.json()["version"]})


def quantity(unit: str, number: str = "104") -> dict[str, Any]:
    return {"number": number, "unit": unit, "number_location": None, "unit_location": None}


def refused(answer: Any, *missing: str) -> None:
    assert answer.status_code == 422, answer.text
    assert answer.json() == {"detail": "record_incomplete", "missing": list(missing)}
    assert decisions() == []


@pytest.mark.parametrize("unit", ["xx", "units", "?"])
def test_a_unit_nobody_knows_is_not_accepted(store: Any, engagement_id: str, unit: str) -> None:
    refused(typed(engagement_id, quantity=quantity(unit)), "quantity.unit")


def test_the_second_quantity_needs_a_unit_the_app_knows_too(store: Any, engagement_id: str) -> None:
    refused(typed(engagement_id, quantity_second=quantity("xx", "7")), "quantity_second.unit")


@pytest.mark.parametrize("unit", ["therms", "Total Therms", "CCF", "gallons"])
def test_a_unit_the_app_reads_is_accepted(store: Any, engagement_id: str, unit: str) -> None:
    assert typed(engagement_id, quantity=quantity(unit)).status_code == 200


def review(engagement_id: str, field: str, decision: str, value: Any = None, unit: str | None = None) -> Any:
    item = next(i for i in _items if i["field_name"] == field)
    body = {"candidate": item, "decision": decision, "reviewed_value": value, "reviewed_unit": unit,
            "reviewer_note": "as printed"}
    return call("PUT", f"/api/v1/evidence/{EVIDENCE}/fields/{field}/review", "a_member", body)


_items: list[dict[str, Any]] = []


def add_read(store: Any, engagement_id: str, unit: str, canonical: str = "CT-S1-FUELQTY") -> None:
    items = add_document(store, engagement_id, canonical=canonical)
    for item in items:
        if item["field_name"] == "activity_quantity":
            item["unit"] = unit
        if item["field_name"] == "activity_unit":
            item["normalized_value"] = unit
    _items[:] = items


def said(answer: Any) -> None:
    assert answer.status_code == 422 and answer.json()["detail"] == "The calculation can't read this unit. Correct the unit first.", answer.text
    assert decisions() == []


def test_one_by_one_an_unknown_unit_is_neither_accepted_nor_typed(store: Any) -> None:
    engagement_id = make_engagement()
    add_read(store, engagement_id, "xx")
    said(review(engagement_id, "activity_quantity", "accepted"))
    said(review(engagement_id, "activity_unit", "accepted"))
    said(review(engagement_id, "activity_quantity", "edited", 104, "zz"))
    said(review(engagement_id, "activity_unit", "edited", "zz"))
    assert review(engagement_id, "activity_quantity", "edited", 104, "therms").status_code == 200


def test_one_by_one_a_value_can_still_be_rejected(store: Any) -> None:
    engagement_id = make_engagement()
    add_read(store, engagement_id, "xx")
    assert review(engagement_id, "activity_quantity", "rejected").status_code == 200


def test_accept_all_leaves_an_unknown_unit(store: Any) -> None:
    engagement_id = make_engagement()
    add_read(store, engagement_id, "xx")
    done = call("POST", f"{BASE}/{engagement_id}/documents/{DOC}/accept-all", "a_member", {})
    assert done.status_code == 200, done.text
    left = {s["field"].split("::")[3]: s["reason"] for s in done.json()["skipped"]}
    assert left == {"activity_quantity": "invalid", "activity_unit": "invalid"}, done.json()


def test_a_value_typed_on_the_document_needs_a_known_unit(store: Any, engagement_id: str) -> None:
    body = {"field_name": "alternate_quantity", "value": 7, "unit": "xx"}
    answer = call("POST", f"/api/v1/documents/{DOC}/added-values", "a_member", body)
    said(answer)


@pytest.mark.parametrize("canonical, unit, unreadable", [
    ("CT-S2-ELEC", "gallons", True), ("CT-S2-ELEC", "Total Therms", True), ("CT-S2-ELEC", "kWh", False),
    ("CT-S2-ELEC", "MWh", False), ("CT-S1-FUELQTY", "Total Therms", False), ("CT-S1-FUELQTY", "", False),
    ("CT-S1-FUELQTY", None, False),
])
def test_which_units_are_read(canonical: str, unit: str | None, unreadable: bool) -> None:
    assert unreadable_unit(canonical, unit) is unreadable
