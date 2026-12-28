"""A record whose values were all accepted one at a time (or with Accept all), with no Accept of the record: the panel
reads as accepted, agreeing with the tree; no figure moves, opening it writes nothing and it can be undone. Fictional
data only."""

from __future__ import annotations

from typing import Any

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


def _decide(candidate: dict[str, Any], decision: str, value: Any = None,  # noqa: ANN401
            extra: dict[str, Any] | None = None) -> dict[str, Any]:
    with scoped(S1Scope.tenant(ORG_A)):
        return reviews_api.current_service().submit_decision(
            candidate, decision, SAM, value, None, "checked" if decision != "accepted" else None, str(ORG_A), extra=extra)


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


def test_an_edit_afterwards_goes_back_to_accept(store) -> None:  # noqa: ANN001, F811
    eid, _items = _bill(store)
    shown = record_of(eid)
    record = {**shown["record"], "quantity": {**shown["record"]["quantity"], "number": 13000}}
    saved = call("PUT", url(eid), "a_member", {**record, "version": shown["version"]})
    assert saved.status_code == 200, saved.text
    _still_offers_accept(eid)
    assert record_of(eid)["record"]["quantity"]["number"] == 13000 and _totals(eid)["to_review"] == 0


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
