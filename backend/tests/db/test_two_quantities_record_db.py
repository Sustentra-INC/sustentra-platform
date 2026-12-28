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


def page(engagement_id: str) -> dict[str, Any]:
    """The record as the page holds it: what a save sends back, with which quantity each box holds."""

    shown = record_of(engagement_id)
    return {**shown["record"], "second_in_main": shown["second_in_main"], "version": shown["version"]}


def typed(engagement_id: str, number: str, unit: str = "therms") -> None:
    record = page(engagement_id)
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
    first = page(engagement_id)
    typed(engagement_id, "1100")
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(110)
    assert boxes(engagement_id) == [(1100, "therms"), (1000, "ccf")]
    assert stored("alternate_quantity") == [1100] and stored("activity_quantity") == [1000]
    undo(engagement_id)  # Undo accept: nothing counts, the boxes keep the edit
    assert co2(store, engagement_id) == 0 and boxes(engagement_id) == [(1100, "therms"), (1000, "ccf")]
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(110)
    earlier = {**first, "version": record_of(engagement_id)["version"]}
    assert put(engagement_id, earlier).status_code == 200  # the page's Undo: it sends the earlier record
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
    before = page(engagement_id)
    decide(store, "quantity_basis", "primary")
    assert boxes(engagement_id) == [(1000, "ccf"), (1100, "therms")]
    assert record_of(engagement_id)["version"] != before["version"]
    assert put(engagement_id, before).status_code == 409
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
    record = page(engagement_id)
    record["quantity_second"] = None
    assert put(engagement_id, record).status_code == 200
    assert boxes(engagement_id) == [(103.7, "MMBtu"), None]
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(103.7) and stored("activity_quantity") == []


def test_a_change_from_outside_is_named_by_the_box_it_is_in(store: Any) -> None:
    engagement_id = bill(store)
    record = page(engagement_id)
    record["description"] = "January"
    assert put(engagement_id, record).status_code == 200
    decide(store, "alternate_quantity", 110.0)
    assert out_of_date(engagement_id) == ["quantity.number", "quantity.unit"]
    assert boxes(engagement_id) == [(110, "MMBtu"), (1000, "ccf")]
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(110)


# --- the two quantities change places while a page is open (the review of d65fa01a) -------------------------------

CCF_1100_T = 1100 * CCF_T / 1000


def volume_only() -> list[dict[str, Any]]:
    """A bill that prints 1,000 CCF only: the reader has no second quantity and no default."""

    return [i for i in two_quantity_items() if i["field_name"] not in ("alternate_quantity", "quantity_basis")]


def count_in(engagement_id: str, unit: str | None) -> None:
    key = lines_of(engagement_id)["F1"]
    current = call("GET", f"{BASE}/{engagement_id}", "a_member").json()["settings"]
    units = {} if unit is None else {"company_units": {key: unit}}
    saved = call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"settings": {**current, "recalculation": units}})
    assert saved.status_code == 200, saved.text


def save(engagement_id: str, record: dict[str, Any]) -> Any:
    record = {k: v for k, v in record.items() if k != "version"}
    return put(engagement_id, record)


def test_a_second_quantity_added_by_hand_is_in_the_main_box_when_it_will_count(store: Any) -> None:
    engagement_id = bill(store, volume_only())
    count_in(engagement_id, "MMBtu")
    old = page(engagement_id)
    added = {**old, "quantity_second": {"number": "103.7", "unit": "MMBtu"}}
    assert save(engagement_id, added).status_code == 200
    assert boxes(engagement_id) == [(103.7, "MMBtu"), (1000, "ccf")]  # before Accept: what will count
    # the page that did not turn its boxes: the CCF corrected where it was
    crossed = {**added, "quantity": {**added["quantity"], "number": "1100"}}
    assert save(engagement_id, crossed).status_code == 409
    record = page(engagement_id)
    record["quantity_second"] = {**record["quantity_second"], "number": "1100"}
    assert save(engagement_id, record).status_code == 200
    count_in(engagement_id, None)
    assert boxes(engagement_id) == [(1100, "ccf"), (103.7, "MMBtu")]
    accept(engagement_id)
    assert co2(store, engagement_id) == pytest.approx(CCF_1100_T, rel=1e-6)


def test_the_main_box_before_accept_is_what_counts_after_it_when_the_ccf_was_accepted_alone(store: Any) -> None:
    engagement_id = bill(store)
    old = page(engagement_id)
    decide(store, "activity_quantity")
    assert boxes(engagement_id) == [(103.7, "MMBtu"), (1000, "ccf")]
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(103.7) and boxes(engagement_id)[0] == (103.7, "MMBtu")
    stale = {**old, "second_in_main": False, "quantity": {"number": "1100", "unit": "ccf"},
             "quantity_second": {"number": 103.7, "unit": "MMBtu"}}
    assert save(engagement_id, stale).status_code == 409
    assert co2(store, engagement_id) == total_co2(103.7) and boxes(engagement_id)[1] == (1000, "ccf")


def test_a_volume_added_back_is_shown_in_the_main_box_when_it_will_count(store: Any) -> None:
    engagement_id = bill(store, two_quantity_items(basis="primary"))
    one = next(i for i in store.results[DOC][0]["items"] if i["field_name"] == "activity_quantity")
    with scoped(S1Scope.tenant(ORG_A)):
        reviews_api.current_service().submit_decision(candidate_of(one), "rejected", "member@acme.test", None, None,
                                                      "not the usage", str(ORG_A))
    decide(store, "alternate_quantity")
    record = page(engagement_id)
    assert boxes(engagement_id) == [(103.7, "MMBtu"), None]
    record["quantity_second"] = {"number": "1000", "unit": "ccf"}
    assert save(engagement_id, record).status_code == 200
    main = boxes(engagement_id)[0]
    accept(engagement_id)
    assert main == (1000, "ccf") and co2(store, engagement_id) == pytest.approx(CCF_T, rel=1e-6)
    assert boxes(engagement_id) == [(1000, "ccf"), (103.7, "MMBtu")]


# --- a quantity half typed when the autosave goes out (the re-check of 947a9ed1) ----------------------------------


def half(engagement_id: str, box: str, part: str, text: str | None) -> list[Any]:
    """One autosave of the open page with ``text`` in that box; what the boxes are then."""

    record = page(engagement_id)
    record[box] = {**record[box], part: text}
    saved = put(engagement_id, record)
    assert saved.status_code == 200, saved.text
    return boxes(engagement_id)


@pytest.mark.parametrize(("unit", "main"), [(None, "MMBtu"), ("ccf", "ccf")])  # the therms are kept in MMBtu
@pytest.mark.parametrize("box", ["quantity", "quantity_second"])
def test_a_number_cleared_before_it_is_retyped_does_not_move_the_boxes(store: Any, unit: str | None, main: str,
                                                                       box: str) -> None:
    engagement_id = bill(store)
    if unit:
        count_in(engagement_id, unit)
    before = boxes(engagement_id)
    assert before[0][1] == main
    at = 0 if box == "quantity" else 1
    cleared = half(engagement_id, box, "number", None)
    assert [b[1] for b in cleared] == [b[1] for b in before] and cleared[at][0] is None
    typed_again = half(engagement_id, box, "number", "104")
    assert typed_again[at] == (104, before[at][1]) and typed_again[1 - at] == before[1 - at]


@pytest.mark.parametrize("unit", ["th", "therm"])
def test_a_unit_half_typed_does_not_move_the_boxes(store: Any, unit: str) -> None:
    engagement_id = bill(store)
    half(engagement_id, "quantity", "unit", None)
    assert half(engagement_id, "quantity", "unit", unit) == [(103.7, unit), (1000, "ccf")]
    assert half(engagement_id, "quantity", "unit", "MMBtu") == [(103.7, "MMBtu"), (1000, "ccf")]


@pytest.mark.parametrize("first", ["unit", "number"])
def test_an_added_second_quantity_takes_the_main_box_only_once_it_can_be_compared(store: Any, first: str) -> None:
    engagement_id = bill(store, volume_only())
    count_in(engagement_id, "MMBtu")
    values = {"unit": "MMBtu", "number": "1"}
    record = page(engagement_id)
    record["quantity_second"] = {"number": None, "unit": None, first: values[first]}
    assert put(engagement_id, record).status_code == 200
    assert boxes(engagement_id)[0] == (1000, "ccf")
    then = "number" if first == "unit" else "unit"
    assert half(engagement_id, "quantity_second", then, values[then]) == [(1, "MMBtu"), (1000, "ccf")]


def test_accept_refuses_a_unit_nobody_can_read_in_the_other_box(store: Any) -> None:
    engagement_id = bill(store)
    count_in(engagement_id, "ccf")
    half(engagement_id, "quantity_second", "unit", "xx")  # therms' unit unreadable: the ccf stays in the main box
    count_in(engagement_id, None)  # the bill's own default is the therms
    assert boxes(engagement_id)[0] == (1000, "ccf")
    # Accept would count the therms, whose unit nobody can read: refused, and nothing moves
    refused = call("POST", url(engagement_id, "/accept"), "a_member")
    assert refused.status_code == 422 and refused.json()["missing"] == ["quantity_second.unit"], refused.text
    assert boxes(engagement_id)[0] == (1000, "ccf")


# --- a unit as printed or typed counts as that unit -------------------------------------------------------------------
ENERGY_SPELLINGS = {"Therms": 0.1, "therms": 0.1, "THERM": 0.1, "mmbtu": 1.0, "MMBTU": 1.0, "kwh": 0.003412141633}
VOLUME_SPELLINGS = {"Ccf": 1.0, "CCF": 1.0, "cu ft": 0.01}  # in ccf
SPELLINGS = [*ENERGY_SPELLINGS, *VOLUME_SPELLINGS]


@pytest.mark.parametrize("box", ["quantity", "quantity_second"])
@pytest.mark.parametrize("unit", SPELLINGS)
def test_what_the_main_box_shows_counts_however_the_unit_is_spelled(store: Any, unit: str, box: str) -> None:
    energy = unit in ENERGY_SPELLINGS
    # the box's quantity is energy when an energy spelling is typed in it; the line counts in the main box's dimension
    main_is_energy = energy if box == "quantity" else not energy
    engagement_id = bill(store, two_quantity_items(basis="primary" if main_is_energy else "alternate"))  # the other default
    count_in(engagement_id, "MMBtu" if main_is_energy else "ccf")
    record = page(engagement_id)
    record[box] = {**record[box], "number": "1047", "unit": unit}
    saved = put(engagement_id, record)
    assert saved.status_code == 200, saved.text
    before = boxes(engagement_id)
    assert before[0 if box == "quantity" else 1] == (1047, unit)
    accept(engagement_id)
    assert boxes(engagement_id) == before
    number, shown = before[0]
    if main_is_energy:
        expected = total_co2(number * ENERGY_SPELLINGS.get(shown, 1.0))
    else:
        expected = pytest.approx(number * VOLUME_SPELLINGS.get(shown, 1.0) / 1000 * CCF_T, rel=1e-6)
    assert co2(store, engagement_id) == expected


@pytest.mark.parametrize("box", ["quantity", "quantity_second"])
def test_what_was_accepted_before_a_unit_was_read_by_its_name_still_counts_that(
        store: Any, monkeypatch: pytest.MonkeyPatch, box: str) -> None:
    """Accepted earlier with a hand-typed "therms", on a CCF-default bill of a line counted in MMBtu: the CCF counted
    (the typed unit was not known), and it keeps counting while that Accept stands."""

    from backend.app.services import review_decision_service

    engagement_id = bill(store, two_quantity_items(basis="primary"))
    count_in(engagement_id, "MMBtu")
    with monkeypatch.context() as earlier:  # as the decisions were written then: nothing said how to read the unit
        earlier.setattr(review_decision_service, "_unit_to_read_by_name", lambda *_: False)
        record = page(engagement_id)
        record[box] = {**record[box], "number": "1047" if box == "quantity" else "1000",
                       "unit": "therms" if box == "quantity" else "Ccf"}
        assert put(engagement_id, record).status_code == 200
        accept(engagement_id)
    assert not any(d.get("unit_by_name") for d in decisions())
    counted = co2(store, engagement_id)
    if box == "quantity":
        assert counted == pytest.approx(CCF_T, rel=1e-6)
    else:
        assert counted == total_co2(103.7)
    assert record_of(engagement_id)["accepted"] is not None
    assert co2(store, engagement_id) == counted
    undo(engagement_id)
    accept(engagement_id)  # accepted again: what the main box shows
    number, shown = boxes(engagement_id)[0]
    assert co2(store, engagement_id) == total_co2(number * ENERGY_SPELLINGS.get(shown, 1.0))


def test_a_fuel_volume_typed_by_another_name_is_accepted(store: Any) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [{"fuel_type": "propane", "activity_quantity": (100, "gal"),
                                    "service_period_start": "2025-01-01", "service_period_end": "2025-01-31"}])
    record = page(engagement_id)
    record["quantity"] = {**record["quantity"], "number": "120", "unit": "Gallons"}
    assert put(engagement_id, record).status_code == 200
    accept(engagement_id)
    assert boxes(engagement_id)[0] == (120, "Gallons")
