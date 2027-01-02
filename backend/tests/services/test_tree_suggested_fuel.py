"""Flag 373: a record whose fuel only Sustentra's AI read sits with its document's other records on that fuel."""

from __future__ import annotations

import pytest

from backend.tests.services.test_calculation_lines import _gas, _lines_with_docs, _tree
from backend.tests.services.test_engagement_recalculation_service import FakeStore


def _filed(third_fuel: str | None, first_fuels: tuple[str, str] = ("natural_gas", "natural_gas")) -> dict:
    store = FakeStore()
    records = [_gas(fuel=first_fuels[0]), _gas(start="2025-02-01", end="2025-02-28", fuel=first_fuels[1]),
               _gas(start="2025-03-01", end="2025-03-31", fuel=third_fuel or "natural_gas")]
    store.add_document("G", "CT-S1-FUELQTY", records, decision=None)
    for item in _items(store):
        if item["record_index"] == 3:
            item["validation_flags"] = ["ai_suggested"]
            if third_fuel is None and item["field_name"] == "fuel_type":
                item["normalized_value"] = None
    return _tree(store)


def _items(store: FakeStore) -> list[dict]:
    return [item for results in store.results["G"] for item in results["items"]]


def _records_on(tree: dict, category: str, level2: str) -> int:
    return sum(line["counts"]["values"] for scope in tree["blocks"]["supporting"]["scopes"]
               for c in scope["categories"] if c["category"] == category
               for l2 in c["level2s"] if l2["level2"] == level2 for line in l2["lines"]) // 6  # six values a record


def _unassigned(tree: dict) -> int:
    """Records in Stationary combustion > Unassigned."""

    return sum(c["general"]["counts"]["values"] for scope in tree["blocks"]["supporting"]["scopes"]
               for c in scope["categories"] if c["category"] == "stationary") // 6


def test_an_ai_suggested_fuel_like_the_others_sits_on_their_line() -> None:
    tree = _filed("natural_gas")
    assert list(_lines_with_docs(tree)) == list(_lines_with_docs(_filed_all_rules()))
    assert _records_on(tree, "stationary", "natural-gas") == 3 and _unassigned(tree) == 0


def _filed_all_rules() -> dict:
    store = FakeStore()
    store.add_document("G", "CT-S1-FUELQTY", [_gas(), _gas(start="2025-02-01", end="2025-02-28")], decision=None)
    return _tree(store)


@pytest.mark.parametrize("third", ["diesel", "unknown_fuel", None])
def test_another_or_no_fuel_stays_unassigned(third: str | None) -> None:
    tree = _filed(third)
    assert _records_on(tree, "stationary", "natural-gas") == 2 and _unassigned(tree) == 1


def test_a_document_of_two_fuels_is_left_as_it_was() -> None:
    tree = _filed("natural_gas", ("natural_gas", "diesel"))
    assert _records_on(tree, "stationary", "natural-gas") == 1 and _unassigned(tree) == 1
