"""PRO-138: an edit sent without a unit means the read's unit. Where the correction standing on the value has another
one, both write routes refuse it, so "1,048" sent bare over "1,047 therms" never counts as 1,048 MMBtu. Fictional data.

Hand-worked: 1 therm = 0.1 MMBtu, natural gas 53.06 kg CO2 per MMBtu. 1,048 therms = 104.8 MMBtu = 5.561 t CO2.
The same number read as MMBtu would be 55.607 t.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.review_bulk_service import candidate_of
from backend.app.services.review_decision_service import UNIT_LEFT_OUT
from backend.app.services.reviewed_evidence import group_reviewed_records
from backend.tests.added_values_support import DOCUMENT, EVIDENCE, gas_bill_items
from backend.tests.api.test_added_values import URL, Env, _co2, add, client, env  # noqa: F401

ROUTES = ["review", "added-values"]


@pytest.fixture
def read(env: Env) -> list[dict]:  # noqa: F811
    """The bill as the read stores it: 1,037 therms kept as 103.7 MMBtu, everything else accepted."""

    items = gas_bill_items(103.7, plant="Kansas City Plant")
    env.read(items)  # a later read than the fixture's, whose quantity was not found
    return items


def edit(client: TestClient, route: str, item: dict, value: str, unit: str | None) -> Any:  # noqa: F811
    if route == "added-values":
        return client.post(URL, json={"field_name": item["field_name"], "record_index": None, "value": value,
                                      "location": None, "note": "Bill page 1", **({"unit": unit} if unit is not None else {})})
    return client.put(f"/v1/evidence/{EVIDENCE}/fields/{item['field_name']}/review", json={
        "candidate": candidate_of(item), "decision": "edited", "reviewed_value": value, "reviewed_unit": unit,
        "reviewer_note": "Bill page 1"})


def ok(response: Any) -> dict:
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.mark.parametrize("route", ROUTES)
def test_a_first_correction_is_taken_with_or_without_a_unit(env: Env, client: TestClient, read: list[dict],  # noqa: F811
                                                            route: str) -> None:
    assert ok(edit(client, route, read[1], "104", None))["reviewed_unit"] is None
    assert ok(edit(client, route, read[1], "105", None))["reviewed_unit"] is None  # the standing one means the read's
    assert ok(edit(client, route, read[1], "106", "MMBtu"))["reviewed_unit"] == "MMBtu"
    assert ok(edit(client, route, read[1], "107", None))["reviewed_unit"] is None  # the same unit as the read's


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("first", ROUTES)
@pytest.mark.parametrize("bare", [None, "", "  "])
def test_a_second_correction_without_a_unit_is_refused_after_another_unit(
        env: Env, client: TestClient, read: list[dict], route: str, first: str, bare: str | None) -> None:  # noqa: F811
    ok(edit(client, first, read[1], "1047", "therms"))
    saved, events = len(env.saved()), len(env.events)
    refused = edit(client, route, read[1], "1048", bare)
    assert refused.status_code == 422 and refused.json()["detail"] == UNIT_LEFT_OUT
    assert (len(env.saved()), len(env.events)) == (saved, events)  # nothing stored
    assert ok(edit(client, route, read[1], "1048", "therms"))["reviewed_unit"] == "therms"


@pytest.mark.parametrize("route", ROUTES)
def test_the_counted_figure(env: Env, client: TestClient, read: list[dict], route: str) -> None:  # noqa: F811
    ok(edit(client, route, read[1], "1047", "therms"))
    assert edit(client, route, read[1], "1048", None).status_code == 422
    assert round(_co2(env), 3) == 5.555  # still 1,047 therms
    ok(edit(client, route, read[1], "1048", "therms"))
    assert round(_co2(env), 3) == 5.561


@pytest.mark.parametrize("route", ROUTES)
def test_after_a_reject_no_correction_stands(env: Env, client: TestClient, read: list[dict], route: str) -> None:  # noqa: F811
    ok(edit(client, "review", read[1], "1047", "therms"))
    ok(client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review", json={
        "candidate": candidate_of(read[1]), "decision": "rejected", "reviewer_note": "wrong bill"}))
    assert ok(edit(client, route, read[1], "104", None))["reviewed_unit"] is None


@pytest.mark.parametrize("route", ROUTES)
def test_an_undo_brings_back_what_stood_before(env: Env, client: TestClient, read: list[dict], route: str) -> None:  # noqa: F811
    only = ok(add(client, value="1047", unit="therms", location=None))
    assert client.delete(f"{URL}/{only['review_decision_id']}").status_code == 200
    ok(edit(client, route, read[1], "104", None))  # nothing stands

    ok(add(client, value="1047", unit="therms", location=None))
    back = ok(add(client, value="104", unit="MMBtu", location=None))
    ok(edit(client, route, read[1], "105", None))
    ok(add(client, value="1047", unit="therms", location=None))
    later = ok(add(client, value="104", unit="MMBtu", location=None))
    assert back["review_decision_id"] != later["review_decision_id"]
    assert client.delete(f"{URL}/{later['review_decision_id']}").status_code == 200  # therms stands again
    assert edit(client, route, read[1], "1048", None).status_code == 422


@pytest.mark.parametrize("route", ROUTES)
def test_a_later_read_in_another_unit_does_not_change_what_a_bare_number_means(
        env: Env, client: TestClient, read: list[dict], route: str) -> None:  # noqa: F811
    ok(edit(client, route, read[1], "104", "MMBtu"))
    env.read(gas_bill_items(103.7, plant="Kansas City Plant"))
    env.store.results[read[1]["document_id"]][-1]["items"][1]["unit"] = "therms"
    refused = edit(client, route, read[1], "105", None)
    assert refused.status_code == 422, refused.text


@pytest.mark.parametrize("route", ROUTES)
def test_a_field_with_no_unit_never_asks(env: Env, client: TestClient, read: list[dict], route: str) -> None:  # noqa: F811
    plant = read[5]
    assert plant["field_name"] == "facility_name"
    ok(edit(client, route, plant, "Kent Cannery", None))
    ok(edit(client, route, plant, "Kansas City Plant", None))


def _unit_of(env: Env, field: str) -> str | None:  # noqa: F811
    items = env.store.results[DOCUMENT][-1]["items"]
    record = group_reviewed_records(env.document, "CT-S1-FUELQTY", items, env.saved())[0]
    return record.fields[field].unit


@pytest.mark.parametrize("route", ROUTES)
def test_a_stored_unit_on_a_field_that_has_none_can_be_cleared(
        env: Env, client: TestClient, read: list[dict], route: str) -> None:  # noqa: F811
    plant = read[5]
    ok(edit(client, "review", plant, "Kent Cannery", "therms"))
    assert ok(edit(client, route, plant, "Kent Cannery", None))["reviewed_unit"] is None
    assert _unit_of(env, "facility_name") is None


@pytest.mark.parametrize("route", ROUTES)
def test_a_value_added_by_hand_with_a_stray_unit_can_be_cleared(
        env: Env, client: TestClient, read: list[dict], route: str) -> None:  # noqa: F811
    added = ok(client.post(URL, json={"field_name": "alternate_quantity", "value": "1037", "unit": "therms",
                                      "location": None}))
    quantity = added["candidate_snapshot"]
    assert edit(client, "review", quantity, "1038", None).status_code == 200  # the first unit is the candidate's own
    ok(edit(client, "added-values", quantity, "1037", "MMBtu"))
    assert edit(client, route, quantity, "1038", None).status_code == 422  # a quantity still asks

    stray = ok(client.post(URL, json={"field_name": "account_number", "value": "A-1", "unit": "therms",
                                      "location": None}))["candidate_snapshot"]
    assert ok(edit(client, route, stray, "A-1", None))["reviewed_unit"] is None
    assert _unit_of(env, "account_number") is None


@pytest.mark.parametrize("route", ROUTES)
def test_a_field_not_listed_that_the_read_gave_a_unit_still_asks(
        env: Env, client: TestClient, read: list[dict], route: str) -> None:  # noqa: F811
    read[5]["unit"] = "site"
    env.store.results[read[5]["document_id"]][-1]["items"][5]["unit"] = "site"
    ok(edit(client, "review", read[5], "Kent Cannery", "yard"))
    assert edit(client, route, read[5], "Kent Cannery", None).status_code == 422


def test_the_pages_list_of_unit_fields_is_the_backends() -> None:
    source = (Path(__file__).parents[3] / "frontend/features/s1/adapters/reviewValueAdapter.ts").read_text()
    block = re.search(r"UNIT_FIELDS = new Set\(\s*\(([\s\S]*?)\)\.split", source)
    assert block is not None
    listed = "".join(re.findall(r'"([^"]*)"', block.group(1))).split()
    quantities = {c.field_id for c in ExtractionTargetService().configs if c.value_type == "quantity" and c.expected_units}
    assert listed == sorted(quantities | {"alternate_quantity"})
