"""B-11: a single-fuel line sets the fuel type of a record only when a PERSON placed it there. Fictional bills; every
expected number is worked by hand beside it (EPA Hub 2025: natural gas 53.06 kg CO2, 1 g CH4, 0.1 g N2O per MMBtu;
distillate fuel oil No. 2 73.96 kg, 3 g, 0.6 g; GWP 28 for CH4 and 265 for N2O)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import calculation_lines as cl
from backend.app.services.review_bulk_service import plan_accept_all
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.services.test_calculation_lines import GAS_KC, GAS_STL, _engagement, _gas, _tree_service
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own, _service

OWN_WORDS = "s1:stationary:boiler-house:fac-kc01"
DIESEL_KC = "s1:stationary:distillate-fuel-oil-no-2:fac-kc01"
WHO = {"by": "Ana Reyes", "at": "2026-12-02T10:00:00+00:00"}
# the Natural Gas line of the Kansas City plant, made by the reviewer (no bill names natural gas in these tests)
NG_LINE = {"evidenceLines": cl.normalize_evidence_lines([{
    "category": "stationary", "level2_label": "Natural Gas", "anchor_kind": "facility", "anchor_id": "fac-kc01",
    "label": "Natural Gas, Kansas City Plant"}])}


def _moved(source: str, target: str, *, named: bool = True) -> dict:
    """A reviewer's move of document A, as the move route stores it (the chain and who/when)."""

    return {"A": {"placements": [{"from": source, "to": target}], **({"placedOn": {target: WHO}} if named else {})}}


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


def _category(result: dict) -> dict:
    return result["categories"]["stationary_combustion"] or {"lines": [], "total_co2e": 0.0}


def _co2(result: dict) -> float:
    return sum(line["mass_t"]["CO2"] for line in _category(result)["lines"])


def _co2e(result: dict) -> float:
    return _category(result)["total_co2e"]


def _fields(result: dict) -> list[list[str]]:
    return [a["fields"] for a in result["awaiting_review"]]


def test_a_bill_the_system_placed_keeps_waiting_on_its_fuel_type() -> None:
    """The rule-read fuel chose the line, so the line only repeats the reading: nobody decided it. Before and after
    this change: waiting on Fuel type, 0 t."""

    result = _run(_bill("natural_gas", decision=None))
    assert _fields(result) == [["fuel_type"]] and _co2(result) == 0.0 and _co2e(result) == 0.0
    assert "fuel_type_notes" not in result and result["documents_reviewed"] == 0
    diesel = _run(_bill("diesel", decision=None))  # any fuel works alike
    assert _fields(diesel) == [["fuel_type"]] and _co2(diesel) == 0.0 and "fuel_type_notes" not in diesel


def test_a_bill_a_person_moved_onto_a_natural_gas_line_takes_the_lines_fuel() -> None:
    """The bill says natural gas and the system put it on the Kansas City line; a reviewer moved it to the St Louis
    Natural Gas line. 212 x 53.06 = 11,248.72 kg = 11.24872 t CO2; CH4 212 g x 28 = 0.005936 t, N2O 21.2 g x 265 =
    0.005618 t: 11.260274 t CO2e (before: waits on Fuel type, 0 t)."""

    store = _bill("natural_gas", decision=None)
    result = _run(store, _moved(GAS_KC, GAS_STL))
    assert result["awaiting_review"] == []
    assert _co2(result) == pytest.approx(11.24872, rel=1e-12) and _co2e(result) == pytest.approx(11.260274, rel=1e-12)
    assert result["fuel_type_notes"] == [
        {"document_id": "A", "record": "A.pdf", "source": "line", "line_key": GAS_STL, "line_fuel": "Natural Gas",
         "differs": False, "decided": True, "own_value": None, "placed_by": "Ana Reyes",
         "placed_at": "2026-12-02T10:00:00+00:00"}]
    assert result["documents_reviewed"] == 0  # never "fully reviewed": nobody accepted the fuel type
    assert _run(_bill("natural_gas"))["documents_reviewed"] == 1  # the same bill with its fuel accepted
    flags = _category(result)["lines"][0]["flags"]
    assert "fuel_type_from_line" in flags and "fuel_type_differs_from_line" not in flags


def test_a_move_saved_before_names_were_kept_still_counts_without_a_name() -> None:
    result = _run(_bill("natural_gas", decision=None), _moved(GAS_KC, GAS_STL, named=False))
    assert _co2(result) == pytest.approx(11.24872, rel=1e-12)
    note = result["fuel_type_notes"][0]
    assert note["placed_by"] is None and note["placed_at"] is None


def test_a_document_that_states_no_fuel_takes_the_line_a_reviewer_put_it_on() -> None:
    """100 MMBtu: 5.306 t CO2 + 100 g x 28 = 0.0028 t + 10 g x 265 = 0.00265 t = 5.31145 t CO2e (before: 0)."""

    store = _bill(None, 100)
    assert _co2(_run(store)) == 0.0  # parked in Unassigned: nothing counts
    result = _run(store, _moved(cl.SUPPORTING_UNASSIGNED, GAS_KC), **NG_LINE)
    assert result["awaiting_review"] == []
    assert _co2(result) == pytest.approx(5.306, rel=1e-12) and _co2e(result) == pytest.approx(5.31145, rel=1e-12)
    assert result["fuel_type_notes"][0]["line_key"] == GAS_KC


def test_a_fuel_a_person_set_that_differs_from_the_line_is_kept_flagged_and_counted_as_their_fuel() -> None:
    """Diesel accepted, bill moved onto the Natural Gas line: 212 x 73.96 = 15.67952 t CO2; 212 x 3 g x 28 = 0.017808 t,
    212 x 0.6 g x 265 = 0.033708 t: 15.731036 t CO2e. Same numbers as before; only the flag is new."""

    result = _run(_bill("diesel"), _moved(DIESEL_KC, GAS_KC), **NG_LINE)
    assert result["awaiting_review"] == []
    assert _co2(result) == pytest.approx(15.67952, rel=1e-12) and _co2e(result) == pytest.approx(15.731036, rel=1e-12)
    assert result["fuel_type_notes"][0]["source"] == "document" and result["fuel_type_notes"][0]["differs"] is True
    assert "fuel_type_differs_from_line" in _category(result)["lines"][0]["flags"]


def test_a_stated_fuel_nobody_accepted_that_differs_from_the_line_is_kept_and_still_waits() -> None:
    result = _run(_bill("diesel", decision=None), _moved(DIESEL_KC, GAS_KC), **NG_LINE)
    assert result["awaiting_review"] == [{"document_id": "A", "record": "A.pdf", "canonical_type_id": "CT-S1-FUELQTY",
                                          "fields": ["fuel_type"], "flags": ["fuel_type_differs_from_line"],
                                          "category": "stationary_combustion"}]
    assert _co2(result) == 0.0
    assert result["fuel_type_notes"][0]["differs"] is True and result["fuel_type_notes"][0]["decided"] is False


def test_a_pending_ai_suggestion_of_another_fuel_keeps_the_record_waiting_for_a_person() -> None:
    """Nobody accepted anything; Sustentra's AI suggested diesel; a reviewer moved the bill onto the Natural Gas line.
    As for a stated differing fuel, the record waits (0 t, before and after) and is flagged until a person decides."""

    store = _bill("diesel", decision=None)
    for item in store.results["A"][0]["items"]:
        if item["field_name"] == "fuel_type":
            item["validation_flags"] = ["ai_suggested"]
    # an AI value is invisible to placement, so the bill starts unassigned and the reviewer moves it from there
    result = _run(store, _moved(cl.SUPPORTING_UNASSIGNED, GAS_KC), **NG_LINE)
    assert result["awaiting_review"] == [{"document_id": "A", "record": "A.pdf", "canonical_type_id": "CT-S1-FUELQTY",
                                          "fields": ["fuel_type"], "flags": ["fuel_type_differs_from_line"],
                                          "category": "stationary_combustion"}]
    assert _co2(result) == 0.0 and _co2e(result) == 0.0
    note = result["fuel_type_notes"][0]
    assert note["source"] == "document" and note["differs"] is True and note["own_value"] == "diesel"


def _from_a_reply(target: str, note: dict | None) -> dict:
    """A document filed from a request reply's file: ``placements`` to ``target`` and its origin, with the save's note."""

    return {"A": {"placements": [{"from": cl.ALL_PLACES, "to": target}], "origin": {"action": "saved"},
                  **({"placedOn": {target: note}} if note else {})}}


def test_a_request_file_a_person_saved_onto_a_line_takes_its_fuel() -> None:
    """The save records who picked the line and when. 212 x 53.06 = 11.24872 t CO2 / 11.260274 t CO2e (before: 0).
    Picking the very line the bill reads onto counts too: the person chose it."""

    pick = {"by": "Ana Reyes", "at": "2026-12-02T10:00:00+00:00", "picked": True}
    for target in (GAS_STL, GAS_KC):
        result = _run(_bill("natural_gas", decision=None), _from_a_reply(target, pick))
        assert result["awaiting_review"] == [] and _co2e(result) == pytest.approx(11.260274, rel=1e-12)
        assert result["fuel_type_notes"][0]["placed_by"] == "Ana Reyes"


def test_a_replacement_of_a_system_placed_bill_is_system_placed_and_still_waits() -> None:
    result = _run(_bill("natural_gas", decision=None), _from_a_reply(GAS_STL, None))
    assert _fields(result) == [["fuel_type"]] and _co2(result) == 0.0 and "fuel_type_notes" not in result


def test_a_replacement_inherits_the_old_bills_note_only_when_a_person_placed_the_old_one() -> None:
    from backend.app.services import request_file_service as rfs

    def old_state(decisions: dict) -> Any:
        loaded = _tree_service(_bill("natural_gas", decision=None)).load(_engagement(), _own, decisions)
        return next(d for d in loaded.docs if d.document_id == "A")

    person = _moved(GAS_KC, GAS_STL)
    assert rfs.person_placed(old_state(person), person["A"]) == {GAS_STL: WHO}
    # the system placed the old one (no move): nothing to inherit
    assert rfs.person_placed(old_state({}), {}) == {}
    # a stale note on a place the bill is no longer in is not inherited
    stale = {"A": {**_moved(GAS_KC, GAS_STL)["A"], "placedOn": {GAS_KC: WHO}}}
    assert rfs.person_placed(old_state(stale), stale["A"]) == {}
    folder = rfs.Folder(GAS_STL, ("Natural Gas",), GAS_STL)
    made = rfs.placement_payload({}, "NEW", folder, {"action": "replaced"}, supersedes="A",
                                 placed_on=rfs.person_placed(old_state(person), person["A"]))
    assert made["placedOn"] == {GAS_STL: WHO}
    assert "placedOn" not in rfs.placement_payload({"placedOn": {GAS_KC: WHO}}, "NEW", folder, {"action": "replaced"},
                                                   supersedes="A", placed_on={})


def test_a_rejected_fuel_type_is_not_overwritten_by_the_line() -> None:
    result = _run(_bill("natural_gas", decision="rejected"), _moved(GAS_KC, GAS_STL))
    assert _fields(result) == [["fuel_type"]] and _co2(result) == 0.0 and "fuel_type_notes" not in result


def test_a_line_named_in_the_reviewers_own_words_is_untouched() -> None:
    mine = cl.normalize_evidence_lines([{"category": "stationary", "level2_label": "Boiler house",
                                         "anchor_kind": "facility", "anchor_id": "fac-kc01", "label": "Boiler house"}])
    result = _run(_bill("natural_gas", decision=None), _moved(GAS_KC, OWN_WORDS), evidenceLines=mine)
    assert _fields(result) == [["fuel_type"]] and _co2(result) == 0.0 and "fuel_type_notes" not in result


def test_a_bill_a_person_moved_off_every_line_still_waits() -> None:
    result = _run(_bill("natural_gas", decision=None), _moved(GAS_KC, cl.SUPPORTING_UNASSIGNED))
    assert _fields(result) == [["fuel_type"]] and "fuel_type_notes" not in result


def test_the_schedule_and_the_recalculation_say_the_same() -> None:
    store = _bill("natural_gas", decision=None)
    auto = _tree_service(store).schedule(_engagement(), _own, GAS_KC)
    assert auto is not None and auto["rows"][0]["waiting_on"] == ["Fuel type"] and auto["calculated"] is False
    assert "fuel_type_source" not in auto["rows"][0]
    placed = _tree_service(store).schedule(_engagement(), _own, GAS_STL, _moved(GAS_KC, GAS_STL))
    assert placed is not None
    row = placed["rows"][0]
    assert row["waiting_on"] == [] and row["accepted"] is True and placed["calculated"] is True
    assert row["fuel_type_source"] == {"source": "line", "label": "From the line", "line_key": GAS_STL,
                                       "fuel": "Natural Gas", "placed_by": "Ana Reyes",
                                       "placed_at": "2026-12-02T10:00:00+00:00"}
    kept = _bill("diesel", decision=None)
    other = _tree_service(kept).schedule(_engagement(**NG_LINE), _own, GAS_KC, _moved(DIESEL_KC, GAS_KC))
    assert other is not None
    differing = other["rows"][0]
    assert differing["waiting_on"] == ["Fuel type"] and differing["fuel_type_flags"] == ["fuel_type_differs_from_line"]
    assert differing["fuel_type_source"]["source"] == "document" and differing["fuel_type_source"]["fuel"] == "diesel"


def test_the_workpaper_says_where_the_fuel_came_from_and_never_calls_it_reviewed() -> None:
    import io

    from openpyxl import load_workbook

    result = _run(_bill("natural_gas", decision=None), _moved(GAS_KC, GAS_STL))
    plain = _run(_bill("natural_gas"))
    register = {"documents": [], "values": []}

    def book(recalculation: dict) -> Any:
        data = build_workbook(engagement={"name": "Fictional Co"}, recalculation=recalculation, register=register,
                              items=[], exported_by="a@example.test")
        return load_workbook(io.BytesIO(data))

    summary = {r[0].value: r[1].value for r in book(result)["Summary"].iter_rows(min_row=2, max_col=2)}
    row = summary["Fuel type from the line (not accepted as a value)"]
    assert row == "A.pdf: Natural Gas, from the line (placed by Ana Reyes, Dec 2, 2026)"
    assert summary["Documents counted in the totals and fully reviewed (nothing open)"] == 0
    assert "nobody accepted their fuel type" in (book(result)["Sources"]["A1"].value or "")
    clean = {r[0].value for r in book(plain)["Summary"].iter_rows(min_row=2, max_col=1)}
    assert "Fuel type from the line (not accepted as a value)" not in clean
    assert "nobody accepted" not in (book(plain)["Sources"]["A1"].value or "")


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


def test_accept_alls_line_test_only_looks_at_records_a_person_placed() -> None:
    from backend.app.api.review_bulk import _fuel_differs

    def differs(store: FakeStore, decisions: dict | None, fuel_value: str) -> Any:
        service = _tree_service(store)
        engagement = _engagement(**NG_LINE)
        loaded = service.load(engagement, _own, decisions)
        state = next(d for d in loaded.docs if d.document_id == "A")
        test = _fuel_differs(loaded, state, engagement, service.reference)
        item = {"field_name": "fuel_type", "record_index": None, "normalized_value": fuel_value}
        return None if test is None else test(item)

    assert differs(_bill("diesel", decision=None), _moved(DIESEL_KC, GAS_KC), "diesel") is True
    assert differs(_bill("natural_gas", decision=None), _moved(GAS_KC, GAS_STL), "natural_gas") is False
    assert differs(_bill("diesel", decision=None), None, "diesel") is None  # the system's placement: no hold
