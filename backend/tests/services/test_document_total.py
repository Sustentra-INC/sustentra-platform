"""PRO-124: which records of a document count (``services/document_total``), without a database. Fictional data only."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.services import document_record as rec
from backend.app.services import document_total as dt
from backend.app.services.review_bulk_service import candidate_of
from backend.app.services.reviewed_evidence import MOBILE, REFRIGERANT, STATIONARY
from backend.tests.added_values_support import DOCUMENT, item

KENT = {"facilityId": "F1", "name": "Kent Cannery", "accountNumbers": ["11111111"]}
BOISE = {"facilityId": "F2", "name": "Boise Depot", "accountNumbers": ["22222222"]}


def read(*rows: dict[str, Any], flags: list[str] | None = None) -> list[dict[str, Any]]:
    return [item(name, *(held if isinstance(held, tuple) else (held, None)), record_index=index, flags=flags)
            for index, row in enumerate(rows) for name, held in row.items()]


def meter(quantity: Any, unit: str = "MMBtu", fuel: str = "natural_gas", **more: Any) -> dict[str, Any]:
    return {"fuel_type": fuel, "activity_quantity": (quantity, unit), "activity_unit": unit, **more}


def shape(items: list[dict[str, Any]], *facilities: dict[str, Any], canonical: str = STATIONARY) -> str:
    return dt.shape({"document_id": DOCUMENT}, canonical, items, [],
                    dt.Placing(default_emission_factor_reference, list(facilities)))


@pytest.mark.parametrize("rows, facilities, expected", [
    ([meter(1)], [KENT], dt.ONE),
    ([meter(1), meter(2)], [KENT], dt.TOTAL),  # nothing says they are two places
    ([meter(1, facility_name="Kent Cannery"), meter(2, facility_name="KENT CANNERY")], [KENT], dt.TOTAL),
    ([meter(1, facility_name="Kent Cannery"), meter(2, facility_name="Boise Depot")], [KENT], dt.SEPARATE),
    ([meter(1), meter(2, fuel="kerosene")], [KENT], dt.SEPARATE),
    ([meter(1), meter(2, fuel="fuel_oil")], [KENT], dt.SEPARATE),  # a fuel to choose is still not natural gas
    ([meter(1), meter(2, fuel="Natural Gas")], [KENT], dt.TOTAL),  # one fuel, written two ways
    ([meter(1, account_number="11111111"), meter(2, account_number="22222222")], [KENT, BOISE], dt.SEPARATE),
    ([meter(1, account_number="11111111"), meter(2, account_number="22222222")], [KENT], dt.SEPARATE),  # not listed yet
    ([meter(1, account_number="33333333"), meter(2, account_number="44444444")], [KENT], dt.TOTAL),  # neither is
    ([meter(1, facility_name="Kent Cannery"), meter(2)], [KENT], dt.SEPARATE),  # nothing says where the second one is
    ([meter(1, facility_name="Kent Cannery"), meter(2, account_number="44444444")], [KENT], dt.SEPARATE),
    ([meter(1), {"activity_quantity": (2, "MMBtu")}], [KENT], dt.SEPARATE),  # nor what the second one is of
    ([{"activity_quantity": (1, "MMBtu")}, {"activity_quantity": (2, "MMBtu")}], [KENT], dt.TOTAL),
])
def test_records_are_added_up_only_on_one_place_and_one_fuel(
        rows: list[dict[str, Any]], facilities: list[dict[str, Any]], expected: str) -> None:
    assert shape(read(*rows), *facilities) == expected
    # what only Sustentra's AI read parts the records as an accepted value does
    assert shape(read(*rows, flags=["ai_suggested"]), *facilities) == expected


def test_a_type_with_no_record_has_no_total() -> None:
    assert shape(read({"refrigerant_type": "R-404A"}, {"refrigerant_type": "R-404A"}), canonical=REFRIGERANT) == dt.ONE


def test_a_fuel_logs_records_are_one_total() -> None:
    rows = [{"fuel_type": "diesel", "activity_quantity": (10, "gal"), "transaction_date": f"2025-03-0{n}"} for n in (1, 2)]
    assert shape(read(*rows), KENT, canonical=MOBILE) == dt.TOTAL


def test_built_from_is_the_figures_not_how_they_are_written() -> None:
    first = dt.built_from(STATIONARY, read(meter(100, service_period_start="2025-01-01"), meter(50)), [])
    assert dt.built_from(STATIONARY, read(meter("100.0", service_period_start="2025-01-01T00:00:00"), meter(50.0)), []) == first
    for changed in ([meter(100, service_period_start="2025-01-01"), meter(51)], [meter(100, service_period_start="2025-01-02"), meter(50)],
                    [meter(100, service_period_start="2025-01-01"), meter(50, unit="therms")],
                    [meter(100, service_period_start="2025-01-01")],
                    [meter(100, service_period_start="2025-01-01"), meter(50), meter(0)]):
        assert dt.built_from(STATIONARY, read(*changed), []) != first, changed


def test_of_two_quantities_on_each_bill_the_total_adds_the_one_that_counts() -> None:
    def bill(volume: float, energy: float) -> dict[str, Any]:
        return {"fuel_type": "natural_gas", "activity_quantity": (volume, "CCF"), "activity_unit": "CCF",
                "alternate_quantity": (energy, "therms"), "quantity_basis": "alternate"}

    record = rec.derived(STATIONARY, read(bill(1000, 1037), bill(500, 518)), [], "Natural gas")
    assert (record["quantity"]["number"], record["quantity"]["unit"]) == (1555, "therms")
    assert (record["quantity_second"]["number"], record["quantity_second"]["unit"]) == (1500, "CCF")


def test_a_log_with_more_reference_values_than_a_person_may_add_can_be_saved() -> None:
    record = rec.derived(STATIONARY, read(*(meter(1, meter_number=f"GM-{n}") for n in range(80))), [], "Natural gas")
    assert len(record["reference"]) == 80 and rec.checked(record, STATIONARY)["reference"] == record["reference"]
    mine = [{"label": "Note", "value": str(n)} for n in range(rec.MAX_REFERENCE + 1)]
    with pytest.raises(rec.RecordInvalid, match="too_many_values"):
        rec.checked({**record, "reference": [*record["reference"], *mine]}, STATIONARY)


def test_the_unit_of_a_first_quantity_that_was_rejected_is_no_part_of_the_total() -> None:
    def bill(unit: str) -> list[dict[str, Any]]:
        return read({**meter(100, unit=unit), "alternate_quantity": (410, "therms"), "quantity_basis": "primary"}, meter(50))

    decided = [{"review_decision_id": f"d{n}", "candidate_id": candidate_of(one)["candidate_id"], "document_id": DOCUMENT,
                "decision": decision, "reviewed_value": None if decision == "rejected" else one["normalized_value"],
                "reviewed_at": "2026-12-27T10:00:00+00:00", "candidate_snapshot": candidate_of(one)}
               for n, (one, decision) in enumerate(((bill("ccf")[1], "rejected"), (bill("ccf")[3], "accepted")))]
    assert dt.built_from(STATIONARY, bill("ccf"), decided) == dt.built_from(STATIONARY, bill("therms"), decided)
    assert dt.built_from(STATIONARY, bill("ccf"), []) != dt.built_from(STATIONARY, bill("therms"), [])


def test_a_total_does_not_stand_once_the_other_quantity_of_a_bill_counts() -> None:
    """A bill read by its second quantity, whose first a person then accepts: the values are the same, the figure is not."""

    items = read({**meter(50.2), "alternate_quantity": (410, "therms"), "quantity_basis": "alternate"}, meter(50))
    first = candidate_of(items[1])
    accepted = [{"review_decision_id": "d1", "candidate_id": first["candidate_id"], "document_id": DOCUMENT, "decision": "accepted",
                 "reviewed_value": 50.2, "reviewed_unit": "MMBtu", "reviewed_at": "2026-12-27T10:00:00+00:00",
                 "candidate_snapshot": first}]
    assert rec.counting_quantities(STATIONARY, items, [])[0] == {0}
    assert rec.counting_quantities(STATIONARY, items, accepted)[0] == set()
    assert dt.built_from(STATIONARY, items, accepted) != dt.built_from(STATIONARY, items, [])
