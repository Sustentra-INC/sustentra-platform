"""PRO-131 through the real app, Postgres and RLS: on a gas bill that prints a volume and energy, the record's main box
holds the quantity that counts and an edit of it changes what counts. Fictional data only.

Hand-worked: 1,000 CCF and 1,037 therms (103.7 MMBtu), 53.06 kg CO2 per MMBtu; the therms count unless a person chose
the CCF or the line's company counts in CCF (1,000 CCF is 5.444 t, the reader's own tests).
"""

# ruff: noqa: F811  (the `store` fixture is imported)
from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import documents as documents_api
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.services.review_bulk_service import candidate_of
from backend.tests.added_values_support import gas_bill_items, item
from backend.tests.db.test_document_record_db import (  # noqa: F401
    DOC, accept, accept_all, accept_values, co2, decisions, lines_of, make_engagement, out_of_date, put, record_of,
    reviews_api, rows_of, seeded, store, total_co2, undo, url,
)
from backend.tests.db.test_engagements import BASE, ORG_A, call, pytestmark  # noqa: F401

CCF_T = 5.444


def two_quantity_items(ccf: float = 1000, therms: str = "1,037", mmbtu: float = 103.7, *, basis: str = "alternate",
                       record_index: int | None = None, meter: str | None = None) -> list[dict[str, Any]]:
    items = gas_bill_items(ccf, record_index=record_index)
    for one in items:
        if one["field_name"] == "activity_quantity":
            one["unit"] = "ccf"
        if one["field_name"] == "activity_unit":
            one["raw_value"], one["normalized_value"] = "CCF", "ccf"
    second = item("alternate_quantity", mmbtu, "MMBtu", record_index=record_index, flags=["unit_converted"])
    second["raw_value"] = therms
    second["source_reference"]["text_snippet"] = f"Billed Therms {therms}"
    choice = item("quantity_basis", basis, None, record_index=record_index, flags=["two_quantities"])
    extra = [] if meter is None else [item("meter_number", meter, None, record_index=record_index)]
    return [*items, second, choice, *extra]


def bill(store: Any, *records: list[dict[str, Any]], settings: dict[str, Any] | None = None) -> str:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [{"fuel_type": "natural_gas"}])
    store.results[DOC][0]["items"] = [i for record in (records or [two_quantity_items()]) for i in record]
    if settings:
        current = call("GET", f"{BASE}/{engagement_id}", "a_member").json()["settings"]
        saved = call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"settings": {**current, **settings}})
        assert saved.status_code == 200, saved.text
    return engagement_id


def boxes(engagement_id: str) -> list[tuple[Any, Any] | None]:
    record = record_of(engagement_id)["record"]
    return [None if p is None else (p["number"], p["unit"]) for p in (record["quantity"], record["quantity_second"])]


def typed(engagement_id: str, number: str, unit: str = "therms") -> None:
    record = record_of(engagement_id)["record"]
    record["quantity"] = {**record["quantity"], "number": number, "unit": unit}
    saved = put(engagement_id, record)
    assert saved.status_code == 200, saved.text
    assert (saved.json()["record"]["quantity"]["number"], saved.json()["record"]["quantity"]["unit"]) \
        == (float(number), unit)


def decide(store: Any, field: str, value: Any = None) -> None:
    one = next(i for i in store.results[DOC][0]["items"] if i["field_name"] == field)
    with scoped(S1Scope.tenant(ORG_A)):
        reviews_api.current_service().submit_decision(
            candidate_of(one), "accepted" if value is None else "edited", "member@acme.test", value, one["unit"],
            None if value is None else "checked on the bill", str(ORG_A))


def stored(field: str) -> list[float]:
    """What the standing decisions say of one field of the read."""

    from backend.app.services.reviewed_evidence import without_retracted

    return [float(d.get("reviewed_value") if d["decision"] == "edited" else d["candidate_snapshot"]["normalized_value"])
            for d in without_retracted(decisions()) if d["field_name"] == field]


def test_the_main_box_holds_the_therms_and_an_edit_of_it_counts(store: Any) -> None:
    engagement_id = bill(store)
    shown = record_of(engagement_id)
    assert boxes(engagement_id) == [(103.7, "MMBtu"), (1000, "ccf")] and shown["second_in_main"] is True
    first = record_of(engagement_id)["record"]
    typed(engagement_id, "1100")
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(110)
    assert boxes(engagement_id) == [(1100, "therms"), (1000, "ccf")]
    assert stored("alternate_quantity") == [1100] and stored("activity_quantity") == [1000]
    undo(engagement_id)  # Undo accept: nothing counts, the boxes keep the edit
    assert co2(store, engagement_id) == 0 and boxes(engagement_id) == [(1100, "therms"), (1000, "ccf")]
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(110)
    assert put(engagement_id, first).status_code == 200  # the page's Undo: it sends the earlier record
    assert boxes(engagement_id) == [(103.7, "MMBtu"), (1000, "ccf")]
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(103.7)


def test_the_second_quantity_is_served_with_the_unit_the_bill_prints(store: Any,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    engagement_id = bill(store)
    monkeypatch.setattr(documents_api, "_upload_service", documents_api.current_upload_service())
    monkeypatch.setattr(documents_api, "_pipeline_service", store)
    found = call("GET", f"/api/v1/documents/{DOC}/extraction-result/latest", "a_member")
    assert found.status_code == 200, found.text
    assert {i["field_name"]: i.get("printed_unit") for i in found.json()["items"] if "printed_unit" in i} \
        == {"alternate_quantity": "Therms"}
    assert engagement_id


def test_a_bill_with_one_quantity_is_as_it_was(store: Any) -> None:
    engagement_id = bill(store, gas_bill_items(100))
    assert boxes(engagement_id) == [(100, "MMBtu"), None] and record_of(engagement_id)["second_in_main"] is False
    typed(engagement_id, "110", "MMBtu")
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(110) and stored("activity_quantity") == [110]


def test_a_two_meter_bill_in_both_units_is_one_total_of_the_therms(store: Any) -> None:
    engagement_id = bill(store, two_quantity_items(record_index=1, meter="GM-1"),
                         two_quantity_items(500, "520", 52.0, record_index=2, meter="GM-2"))
    assert boxes(engagement_id) == [(155.7, "MMBtu"), (1500, "ccf")]
    assert record_of(engagement_id)["second_in_main"] is True
    typed(engagement_id, "1600")
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(160) and boxes(engagement_id) == [(1600, "therms"), (1500, "ccf")]


@pytest.mark.parametrize("meters", [1, 2])
def test_a_line_counted_in_ccf_has_the_ccf_in_the_main_box(store: Any, meters: int) -> None:
    records = [two_quantity_items(record_index=n, meter=f"GM-{n}") for n in range(1, meters + 1)] \
        if meters > 1 else [two_quantity_items()]
    engagement_id = bill(store, *records)
    key = lines_of(engagement_id)["F1"]
    current = call("GET", f"{BASE}/{engagement_id}", "a_member").json()["settings"]
    patched = call("PATCH", f"{BASE}/{engagement_id}", "a_member",
                   {"settings": {**current, "recalculation": {"company_units": {key: "ccf"}}}})
    assert patched.status_code == 200, patched.text
    assert boxes(engagement_id) == [(1000 * meters, "ccf"), (103.7 * meters, "MMBtu")]
    assert record_of(engagement_id)["second_in_main"] is False
    typed(engagement_id, str(2000 * meters), "ccf")
    accept(engagement_id)
    assert co2(store, engagement_id) == pytest.approx(2 * meters * CCF_T, rel=1e-6)
    assert boxes(engagement_id) == [(2000 * meters, "ccf"), (103.7 * meters, "MMBtu")]


def test_the_boxes_follow_the_reviewers_choice_and_a_saved_edit_stays_with_its_quantity(store: Any) -> None:
    engagement_id = bill(store)
    typed(engagement_id, "1100")
    before = record_of(engagement_id)
    decide(store, "quantity_basis", "primary")
    assert boxes(engagement_id) == [(1000, "ccf"), (1100, "therms")]
    assert record_of(engagement_id)["version"] != before["version"]
    assert put(engagement_id, {**before["record"], "version": before["version"]}).status_code == 409
    accept(engagement_id)
    assert co2(store, engagement_id) == pytest.approx(CCF_T, rel=1e-6)
    assert stored("alternate_quantity") == [1100] and stored("activity_quantity") == [1000]


@pytest.mark.parametrize("how", ["one by one", "accept all"])
def test_values_accepted_earlier_keep_counting_the_therms(store: Any, how: str) -> None:
    engagement_id = bill(store)
    if how == "accept all":
        accept_all(engagement_id)
    else:
        for field in ("fuel_type", "activity_quantity", "activity_unit", "alternate_quantity", "service_period_start",
                      "service_period_end", "facility_name"):
            decide(store, field)
    assert co2(store, engagement_id) == total_co2(103.7)
    assert boxes(engagement_id) == [(103.7, "MMBtu"), (1000, "ccf")]
    decide(store, "activity_quantity", 1200)  # an edit made on the CCF when it was in the main box
    assert co2(store, engagement_id) == total_co2(103.7) and boxes(engagement_id) == [(103.7, "MMBtu"), (1200, "ccf")]


def test_removing_the_volume_leaves_the_therms_counting(store: Any) -> None:
    engagement_id = bill(store)
    record = record_of(engagement_id)["record"]
    record["quantity_second"] = None
    assert put(engagement_id, record).status_code == 200
    assert boxes(engagement_id) == [(103.7, "MMBtu"), None]
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(103.7) and stored("activity_quantity") == []


def test_a_change_from_outside_is_named_by_the_box_it_is_in(store: Any) -> None:
    engagement_id = bill(store)
    record = record_of(engagement_id)["record"]
    record["description"] = "January"
    assert put(engagement_id, record).status_code == 200
    decide(store, "alternate_quantity", 110.0)
    assert out_of_date(engagement_id) == ["quantity.number", "quantity.unit"]
    assert boxes(engagement_id) == [(110, "MMBtu"), (1000, "ccf")]
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(110)
