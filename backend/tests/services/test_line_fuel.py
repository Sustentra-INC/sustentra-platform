"""B-11: a single-fuel line sets the fuel type of the records on it. Fictional bills; every expected number is worked
by hand beside it (EPA Hub 2025: natural gas 53.06 kg CO2 per MMBtu, distillate fuel oil No. 2 73.96 kg per MMBtu)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import calculation_lines as cl
from backend.app.services.review_bulk_service import plan_accept_all
from backend.tests.services.test_calculation_lines import GAS_KC, _engagement, _gas, _tree_service
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own, _service

OWN_WORDS = "s1:stationary:boiler-house:fac-kc01"
# the Natural Gas line of the Kansas City plant, created by the reviewer (no bill names natural gas in these tests)
NG_LINE = {"evidenceLines": cl.normalize_evidence_lines([{
    "category": "stationary", "level2_label": "Natural Gas", "anchor_kind": "facility", "anchor_id": "fac-kc01",
    "label": "Natural Gas, Kansas City Plant"}])}
MOVE_DIESEL = {"A": {"placements": [{"from": "s1:stationary:distillate-fuel-oil-no-2:fac-kc01", "to": GAS_KC}]}}
MOVE_TO_GAS = {"A": {"placements": [{"from": cl.SUPPORTING_UNASSIGNED, "to": GAS_KC}]}}


def _bill(fuel: str | None, quantity: float = 212, decision: str | None = "accepted") -> FakeStore:
    """One March bill of ``quantity`` MMBtu whose quantity is accepted and whose fuel type is ``decision``-ed
    (None: nobody has decided it). ``fuel`` None: the document states no fuel at all."""

    record = _gas(quantity, "2025-03-01", "2025-03-31")
    if fuel is None:
        del record["fuel_type"]
    else:
        record["fuel_type"] = (fuel, None)
    store = FakeStore()
    store.add_document("A", "CT-S1-FUELQTY", [record])
    fuel_review = [r for r in store.reviews["A"] if r["candidate_id"].endswith(":fuel_type")]
    if decision is None:
        store.reviews["A"] = [r for r in store.reviews["A"] if r not in fuel_review]
    elif decision != "accepted":
        store.reviews["A"] = [{**r, "decision": decision, "reviewed_value": None, "reviewed_unit": None}
                              if r in fuel_review else r for r in store.reviews["A"]]
    return store


def _run(store: FakeStore, decisions: dict | None = None, **settings: Any) -> dict:
    return _service(store).recalculate(_engagement(**settings), _own, decisions)


def _co2(result: dict) -> float:
    category = result["categories"]["stationary_combustion"]
    return sum(line["mass_t"]["CO2"] for line in category["lines"]) if category else 0.0


def _fields(result: dict) -> list[list[str]]:
    return [a["fields"] for a in result["awaiting_review"]]


def test_before_after_unreviewed_natural_gas_on_the_natural_gas_line() -> None:
    """The bill says natural gas, sits on the Natural Gas line, its fuel type is not accepted.
    Before: waits on Fuel type, counts nothing. After: counts 212 x 53.06 / 1000 = 11.24872 t CO2."""

    result = _run(_bill("natural_gas", decision=None))
    assert result["awaiting_review"] == [] and result["fuel_type_notes"] == [
        {"document_id": "A", "record": "A.pdf", "source": "line", "line_key": GAS_KC, "line_fuel": "Natural Gas",
         "differs": False, "decided": True, "own_value": None}]
    assert _co2(result) == pytest.approx(212 * 53.06 / 1000, rel=1e-12)
    accepted = _run(_bill("natural_gas"))  # the same bill with its fuel type accepted: the same number, no note
    assert _co2(accepted) == pytest.approx(_co2(result), rel=1e-12)
    assert accepted["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(
        result["categories"]["stationary_combustion"]["total_co2e"], rel=1e-12)
    assert "fuel_type_notes" not in accepted


def test_a_document_that_states_no_fuel_takes_the_line_a_reviewer_put_it_on() -> None:
    """No fuel on the bill, moved by the reviewer onto the Natural Gas line: 100 MMBtu x 53.06 / 1000 = 5.306 t CO2
    (before: waiting on Fuel type, nothing counted)."""

    store = _bill(None, 100)
    assert _co2(_run(store)) == 0.0  # parked in Unassigned: nothing counts, as before
    result = _run(store, MOVE_TO_GAS, **NG_LINE)
    assert result["awaiting_review"] == [] and _co2(result) == pytest.approx(100 * 53.06 / 1000, rel=1e-12)
    assert result["fuel_type_notes"][0]["line_key"] == GAS_KC


def test_a_fuel_a_person_set_that_differs_from_the_line_is_kept_flagged_and_counted_as_their_fuel() -> None:
    """Diesel accepted by a reviewer on a bill moved onto the Natural Gas line: 212 x 73.96 / 1000 = 15.67952 t CO2
    (distillate fuel oil), not natural gas's 11.24872 t. Same number as before; only the flag is new."""

    result = _run(_bill("diesel"), MOVE_DIESEL, **NG_LINE)
    assert result["awaiting_review"] == []
    assert _co2(result) == pytest.approx(212 * 73.96 / 1000, rel=1e-12)
    assert result["fuel_type_notes"] == [
        {"document_id": "A", "record": "A.pdf", "source": "document", "line_key": GAS_KC, "line_fuel": "Natural Gas",
         "differs": True, "decided": True, "own_value": "diesel"}]
    stationary = result["categories"]["stationary_combustion"]
    assert "fuel_type_differs_from_line" in stationary["lines"][0]["flags"]


def test_a_stated_fuel_nobody_accepted_that_differs_from_the_line_is_kept_and_still_waits() -> None:
    """The document says diesel, nobody accepted it, a reviewer moved it onto the Natural Gas line: it keeps its own
    value, is flagged, still waits on Fuel type and counts nothing (before: the same, without the flag)."""

    result = _run(_bill("diesel", decision=None), MOVE_DIESEL, **NG_LINE)
    assert result["awaiting_review"] == [{"document_id": "A", "record": "A.pdf", "canonical_type_id": "CT-S1-FUELQTY",
                                          "fields": ["fuel_type"], "flags": ["fuel_type_differs_from_line"],
                                          "category": "stationary_combustion"}]
    assert _co2(result) == 0.0
    assert result["fuel_type_notes"][0]["differs"] is True and result["fuel_type_notes"][0]["decided"] is False


def test_a_rejected_fuel_type_is_not_overwritten_by_the_line() -> None:
    result = _run(_bill("natural_gas", decision="rejected"))
    assert _fields(result) == [["fuel_type"]] and _co2(result) == 0.0 and "fuel_type_notes" not in result


def test_a_line_named_in_the_reviewers_own_words_is_untouched() -> None:
    mine = cl.normalize_evidence_lines([{"category": "stationary", "level2_label": "Boiler house",
                                         "anchor_kind": "facility", "anchor_id": "fac-kc01", "label": "Boiler house"}])
    result = _run(_bill("natural_gas", decision=None),
                  {"A": {"placements": [{"from": GAS_KC, "to": OWN_WORDS}]}}, evidenceLines=mine)
    assert _fields(result) == [["fuel_type"]] and _co2(result) == 0.0 and "fuel_type_notes" not in result


def test_a_bill_on_no_line_still_waits_on_its_fuel_type() -> None:
    store = _bill("natural_gas", decision=None)
    result = _run(store, {"A": {"placements": [{"from": GAS_KC, "to": cl.SUPPORTING_UNASSIGNED}]}})
    assert _fields(result) == [["fuel_type"]] and "fuel_type_notes" not in result


def test_the_schedule_and_the_recalculation_say_the_same() -> None:
    store = _bill("natural_gas", decision=None)
    schedule = _tree_service(store).schedule(_engagement(), _own, GAS_KC)
    assert schedule is not None and schedule["rows"][0]["waiting_on"] == [] and schedule["calculated"] is True
    assert schedule["rows"][0]["fuel_type_source"]["source"] == "line"
    kept = _bill("diesel", decision=None)
    other = _tree_service(kept).schedule(_engagement(**NG_LINE), _own, GAS_KC, MOVE_DIESEL)
    assert other is not None
    row = other["rows"][0]
    assert row["waiting_on"] == ["Fuel type"] and row["fuel_type_flags"] == ["fuel_type_differs_from_line"]
    assert row["fuel_type_source"] == {"source": "document", "label": None, "line_key": GAS_KC, "fuel": "diesel"}


def test_accept_all_leaves_a_fuel_type_that_differs_from_its_line_even_with_include_flagged() -> None:
    def item(name: str, value: Any) -> dict:
        return {"candidate_id": f"candidate::E::D::{name}", "evidence_id": "E", "document_id": "D", "field_name": name,
                "display_label": name, "normalized_value": value, "unit": None, "record_index": None,
                "source_reference": {"page_number": 1}, "validation_flags": []}

    results = [{"document_id": "D", "canonical_type_id": "CT-S1-FUELQTY",
                "items": [item("fuel_type", "diesel"), item("facility_name", "Kansas City Plant"),
                          item("service_period_start", "2025-03-01"), item("service_period_end", "2025-03-31")]}]
    differs = lambda i: i["field_name"] == "fuel_type"  # noqa: E731
    for include in (False, True):
        plan = plan_accept_all(results, [], include_flagged=include, document_id="D", evidence_id="E",
                               fuel_differs=differs)
        assert [c["field_name"] for c in plan.accept] == ["facility_name", "service_period_start", "service_period_end"]
        assert plan.skipped == [{"field": "candidate::E::D::fuel_type", "reason": "flagged",
                                 "warning_codes": ["fuel_type_differs_from_line"]}]
    assert [c["field_name"] for c in plan_accept_all(results, [], document_id="D", evidence_id="E").accept] == [
        "fuel_type", "facility_name", "service_period_start", "service_period_end"]  # no line, no hold: as before


def test_accept_alls_line_test_names_the_fuel_types_that_differ_from_the_line_their_record_is_on() -> None:
    from backend.app.api.review_bulk import _fuel_differs

    def differs(store: FakeStore, decisions: dict | None, fuel_value: str) -> Any:
        service = _tree_service(store)
        engagement = _engagement(**NG_LINE)
        loaded = service.load(engagement, _own, decisions)
        state = next(d for d in loaded.docs if d.document_id == "A")
        test = _fuel_differs(loaded, state, engagement, service.reference)
        item = {"field_name": "fuel_type", "record_index": None, "normalized_value": fuel_value}
        return None if test is None else test(item)

    # diesel stored on a bill sitting on the Natural Gas line: differs; natural gas on it: agrees
    assert differs(_bill("diesel", decision=None), MOVE_DIESEL, "diesel") is True
    assert differs(_bill("natural_gas", decision=None), None, "natural_gas") is False
    # diesel on its own (distillate) line agrees with it
    assert differs(_bill("diesel", decision=None), None, "diesel") is False
