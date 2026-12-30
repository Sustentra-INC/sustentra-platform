"""A record whose values were all accepted one at a time (or with Accept all), with no Accept of the record: the panel
reads as accepted, agreeing with the tree; no figure moves, opening it writes nothing and it can be undone. Fictional
data only."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.bill_alternate import BASIS_FIELD
from backend.tests.added_values_support import item
from backend.tests.db.test_document_record_db import (  # noqa: F401 - the fixtures
    ALTERNATE_FIELD, BASE, DOC, EVIDENCE, ORG_A, S1Scope, add_document, call, candidate_of, co2, decisions, events,
    make_engagement, pytestmark, record_of, reviews_api, scoped, seeded, store, url,
)

FIELDS = [("fuel_type", "natural_gas", None), ("activity_quantity", 13620, "therm"), ("activity_unit", "therm", None),
          ("service_period_start", "2025-01-01", None), ("service_period_end", "2025-01-31", None),
          ("facility_name", "Kent Cannery", None), ("service_address", "1 Dock Rd", None),
          ("supplier_name", "Meridian Gas", None), ("account_number", "123", None), ("meter_number", "M1", None),
          ("statement_date", "2025-02-04", None)]
SAM = "sam.cole@acme.test"
DANA = "dana.reyes@acme.test"


def _decide(candidate: dict[str, Any], decision: str, value: Any = None,  # noqa: ANN401
            extra: dict[str, Any] | None = None, who: str = SAM) -> dict[str, Any]:
    with scoped(S1Scope.tenant(ORG_A)):
        return reviews_api.current_service().submit_decision(
            candidate, decision, who, value, None, "checked" if decision != "accepted" else None, str(ORG_A), extra=extra)


def _bill(store: Any,  # noqa: ANN401, F811
          leave_open: str | None = None, reject: str | None = None, extra: tuple = (), flag: str | None = None,
          ) -> tuple[str, list[dict[str, Any]]]:
    """A gas bill decided value by value; the address was edited, taken back and accepted again."""

    eid = make_engagement()
    items = add_document(store, eid)
    items[:] = [item(n, v, u, document_id=DOC, evidence_id=EVIDENCE) for n, v, u in [*FIELDS, *extra]]
    for found in items:
        if found["field_name"] == flag:
            found["validation_flags"] = ["ai_disagrees"]
    address = candidate_of(next(i for i in items if i["field_name"] == "service_address"))
    edit = _decide(address, "edited", "2 Dock Rd")
    _decide(address, "retracted", extra={"retracts_review_decision_id": edit["review_decision_id"]})
    for found in items[:len(FIELDS)]:
        name = found["field_name"]
        if name not in (leave_open, flag):
            _decide(candidate_of(found), "rejected" if name == reject else "accepted")
    return eid, items


def _totals(engagement_id: str) -> dict[str, int]:
    return call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member").json()["value_totals"]


def _reads_accepted_then_undoes(store: Any, eid: str) -> None:  # noqa: ANN401, F811
    before, figure, totals = len(decisions()), co2(store, eid), _totals(eid)
    assert totals["to_review"] == 0 and figure > 0

    shown = record_of(eid)
    last = [d for d in decisions() if d["decision"] == "accepted" and d["field_name"] != "statement_date"][-1]
    assert shown["accepted"] is None and not shown["can_undo_accept"]  # no Accept of the record is made up
    assert shown["accepted_by_values"] == {"by": SAM, "at": last["reviewed_at"], "initials": "SC"}
    assert shown["record"]["quantity"]["number"] == 13620
    assert len(decisions()) == before and events(eid) == [] and co2(store, eid) == figure and _totals(eid) == totals

    stale = call("POST", url(eid, "/undo-value-accepts"), "a_member", {"version": "x"})
    assert stale.status_code == 409 and len(decisions()) == before
    undone = call("POST", url(eid, "/undo-value-accepts"), "a_member", {"version": shown["version"]})
    assert undone.status_code == 200, undone.text
    assert undone.json()["accepted"] is None and undone.json()["accepted_by_values"] is None
    assert not undone.json()["can_undo_accept"] and {d["decision"] for d in decisions()[before:]} == {"retracted"}
    assert [e["event_type"] for e in events(eid)] == ["document_record_accept_undone"]
    assert _totals(eid)["accepted"] == 0 and co2(store, eid) == 0
    assert undone.json()["record"]["quantity"]["number"] == 13620
    accepted = call("POST", url(eid, "/accept"), "a_member")  # and Accept works as on any record
    assert accepted.status_code == 200 and accepted.json()["accepted"] and co2(store, eid) == figure


def test_values_accepted_one_by_one(store) -> None:  # noqa: ANN001, F811
    eid, _items = _bill(store)
    _reads_accepted_then_undoes(store, eid)


def test_values_accepted_with_accept_all(store) -> None:  # noqa: ANN001, F811
    eid = make_engagement()
    items = add_document(store, eid)
    items[:] = [item(n, v, u, document_id=DOC, evidence_id=EVIDENCE) for n, v, u in FIELDS]
    done = call("POST", f"{BASE}/{eid}/documents/{DOC}/accept-all", "a_member", {})
    assert done.status_code == 200, done.text
    assert record_of(eid)["accepted_by_values"] is not None and record_of(eid)["accepted"] is None
    assert call("POST", url(eid, "/undo-value-accepts"), "a_member").json()["accepted_by_values"] is None
    assert co2(store, eid) == 0


def _still_offers_accept(eid: str) -> None:
    shown = record_of(eid)
    assert shown["accepted"] is None and shown["accepted_by_values"] is None
    before = len(decisions())
    refused = call("POST", url(eid, "/undo-value-accepts"), "a_member")
    assert refused.status_code == 409 and refused.json()["detail"] == "not_accepted" and len(decisions()) == before


def test_a_value_left_pending(store) -> None:  # noqa: ANN001, F811
    eid, _items = _bill(store, leave_open="meter_number")
    _still_offers_accept(eid)


def test_a_rejected_value(store) -> None:  # noqa: ANN001, F811
    eid, _items = _bill(store, reject="meter_number")
    _still_offers_accept(eid)


def test_an_ai_difference_nobody_decided(store) -> None:  # noqa: ANN001, F811
    eid, _items = _bill(store, flag="activity_quantity")
    _still_offers_accept(eid)


def test_a_second_quantity_nobody_accepted(store) -> None:  # noqa: ANN001, F811
    eid, _items = _bill(store, extra=((ALTERNATE_FIELD, 1362, "MMBtu"),))
    _still_offers_accept(eid)


def test_two_meters_added_up_are_not_accepted_by_their_values(store) -> None:  # noqa: ANN001, F811
    second = (("meter_number", "M2", None), ("activity_quantity", 50, "therm"))
    eid = make_engagement()
    items = add_document(store, eid)
    items[:] = [item(n, v, u, document_id=DOC, evidence_id=EVIDENCE) for n, v, u in FIELDS]
    items += [item(n, v, u, document_id=DOC, evidence_id=EVIDENCE, record_index=1) for n, v, u in second]
    for found in items:
        _decide(candidate_of(found), "accepted")
    _still_offers_accept(eid)


def _save_quantity(eid: str, number: int) -> dict[str, Any]:
    shown = record_of(eid)
    record = {**shown["record"], "quantity": {**shown["record"]["quantity"], "number": number}}
    saved = call("PUT", url(eid), "a_member", {**record, "version": shown["version"]})
    assert saved.status_code == 200, saved.text
    return saved.json()


def _edit_cases(store: Any, how: str) -> str:  # noqa: ANN401, F811
    """A bill accepted as ``how`` says."""

    if how == "accept all":
        eid = make_engagement()
        items = add_document(store, eid)
        items[:] = [item(n, v, u, document_id=DOC, evidence_id=EVIDENCE) for n, v, u in FIELDS]
        assert call("POST", f"{BASE}/{eid}/documents/{DOC}/accept-all", "a_member", {}).status_code == 200
        return eid
    eid, _items = _bill(store, leave_open="meter_number" if how == "one value only in the record Accept" else None)
    if how != "one by one":
        assert call("POST", url(eid, "/accept"), "a_member").status_code == 200
    return eid


@pytest.mark.parametrize("numbers", [(15000,), (15000, 13620)], ids=["changed", "changed and changed back"])
@pytest.mark.parametrize("how", ["one by one", "Accept after one by one", "accept all",
                                 "one value only in the record Accept"])
def test_any_edit_after_accept_stops_the_values_counting(store, how, numbers) -> None:  # noqa: ANN001, F811
    eid = _edit_cases(store, how)
    figure = co2(store, eid)
    assert figure > 0
    for number in numbers:
        saved = _save_quantity(eid, number)
    assert saved["accepted"] is None and saved["accepted_by_values"] is None and not saved["can_undo_accept"]
    assert co2(store, eid) == 0 and _totals(eid) == {"accepted": 0, "to_review": 10}
    accepted = call("POST", url(eid, "/accept"), "a_member", {"version": saved["version"]})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["record"]["quantity"]["number"] == numbers[-1]
    assert co2(store, eid) == pytest.approx(figure * numbers[-1] / 13620)
    assert call("POST", url(eid, "/undo-accept"), "a_member").status_code == 200
    assert co2(store, eid) == 0 and _totals(eid)["accepted"] == 0
    assert call("POST", url(eid, "/accept"), "a_member").status_code == 200
    assert co2(store, eid) == pytest.approx(figure * numbers[-1] / 13620)


def test_a_refused_accept_after_an_edit_does_not_bring_the_acceptance_back(store) -> None:  # noqa: ANN001, F811
    eid, items = _bill(store)
    saved = _save_quantity(eid, 15000)
    supplier = candidate_of(next(i for i in items if i["field_name"] == "supplier_name"))
    _decide(supplier, "edited", "Meridian Gas Co")
    refused = call("POST", url(eid, "/accept"), "a_member", {"version": saved["version"]})
    assert refused.status_code == 409
    shown = record_of(eid)
    assert shown["accepted"] is None and shown["accepted_by_values"] is None and co2(store, eid) == 0


def test_records_on_two_lines_are_judged_one_at_a_time(store) -> None:  # noqa: ANN001, F811
    second = [("fuel_type", "propane", None), ("activity_quantity", 50, "gallons"), ("activity_unit", "gallons", None),
              ("meter_number", "M2", None)]
    eid = make_engagement()
    items = add_document(store, eid)
    items[:] = [item(n, v, u, document_id=DOC, evidence_id=EVIDENCE, record_index=0) for n, v, u in FIELDS]
    items += [item(n, v, u, document_id=DOC, evidence_id=EVIDENCE, record_index=1) for n, v, u in second]
    for found in items[:len(FIELDS)]:
        _decide(candidate_of(found), "accepted")

    shown = record_of(eid)
    assert shown["other_records"] == [1] and shown["accepted_by_values"] is not None
    totals = _totals(eid)
    assert totals["to_review"] > 0  # the other record still waits
    assert call("POST", url(eid, "/undo-value-accepts"), "a_member").status_code == 200
    taken = {d["retracts_review_decision_id"] for d in decisions() if d["decision"] == "retracted"}
    assert len(taken) == len(FIELDS) - 1 and _totals(eid)["accepted"] == 0


def test_undo_with_a_saved_draft_leaves_accept_working(store) -> None:  # noqa: ANN001, F811
    eid = make_engagement()
    items = add_document(store, eid)
    items[:] = [item(n, v, u, document_id=DOC, evidence_id=EVIDENCE) for n, v, u in FIELDS]
    _save_quantity(eid, 15000)  # a draft, saved before anything was accepted
    _save_quantity(eid, 13620)
    for found in items:
        _decide(candidate_of(found), "accepted")
    stale = call("POST", url(eid, "/accept"), "a_member")  # the values moved under the draft: refused once, as before
    assert stale.status_code == 409
    shown = record_of(eid)
    assert shown["accepted_by_values"] is not None
    undone = call("POST", url(eid, "/undo-value-accepts"), "a_member", {"version": shown["version"]})
    assert undone.status_code == 200, undone.text
    accepted = call("POST", url(eid, "/accept"), "a_member", {"version": undone.json()["version"]})
    assert accepted.status_code == 200, accepted.text


def test_everyone_whose_decision_counts_is_named_in_order(store) -> None:  # noqa: ANN001, F811
    eid = make_engagement()
    items = add_document(store, eid)
    items[:] = [item(n, v, u, document_id=DOC, evidence_id=EVIDENCE) for n, v, u in FIELDS]
    for index, found in enumerate(items):
        _decide(candidate_of(found), "accepted", who=DANA if index in (0, 5) else SAM)
    shown = record_of(eid)["accepted_by_values"]
    assert shown["initials"] == "DR, SC" and shown["by"] == SAM


def test_a_number_corrected_as_text_counts_as_the_same_figure(store) -> None:  # noqa: ANN001, F811
    eid, items = _bill(store, leave_open="activity_quantity")
    quantity = candidate_of(next(i for i in items if i["field_name"] == "activity_quantity"))
    _decide(quantity, "edited", "14000")
    assert record_of(eid)["accepted_by_values"] is not None


def test_a_colleagues_accept_in_between_reads_as_out_of_date(store) -> None:  # noqa: ANN001, F811
    eid, _items = _bill(store)
    seen = record_of(eid)["version"]
    theirs = call("POST", url(eid, "/accept"), "a_member")  # from a page loaded before the last value was decided
    assert theirs.status_code == 200 and theirs.json()["accepted"] is not None
    late = call("POST", url(eid, "/undo-value-accepts"), "a_member", {"version": seen})
    assert late.status_code == 409 and late.json()["detail"] == "record_out_of_date"


def test_support_sees_it_accepted_and_cannot_undo(store) -> None:  # noqa: ANN001, F811
    eid, _items = _bill(store)
    seen = call("GET", url(eid), "provider").json()
    assert seen["accepted_by_values"] == record_of(eid)["accepted_by_values"] is not None
    assert call("POST", url(eid, "/undo-value-accepts"), "provider").status_code == 403


def test_the_choice_of_counting_quantity_stays_as_after_an_ordinary_undo(store) -> None:  # noqa: ANN001, F811
    eid, items = _bill(store, extra=((ALTERNATE_FIELD, 1362, "MMBtu"), (BASIS_FIELD, "primary", None)))
    alternate, basis = (candidate_of(i) for i in items[len(FIELDS):])
    _decide(alternate, "accepted")
    _decide(basis, "accepted")
    assert record_of(eid)["accepted_by_values"] is not None
    before = len(decisions())
    assert call("POST", url(eid, "/undo-value-accepts"), "a_member").status_code == 200
    assert BASIS_FIELD not in {d["field_name"] for d in decisions()[before:]}
    assert call("POST", url(eid, "/accept"), "a_member").status_code == 200
    before = len(decisions())
    assert call("POST", url(eid, "/undo-accept"), "a_member").status_code == 200
    assert BASIS_FIELD not in {d["field_name"] for d in decisions()[before:]}


def test_accept_all_after_an_edit_does_not_bring_the_old_values_back(store) -> None:  # noqa: ANN001, F811
    eid, _items = _bill(store)
    _save_quantity(eid, 15000)
    done = call("POST", f"{BASE}/{eid}/documents/{DOC}/accept-all", "a_member", {})
    assert done.status_code == 200, done.text
    assert co2(store, eid) == 0 and record_of(eid)["accepted_by_values"] is None
