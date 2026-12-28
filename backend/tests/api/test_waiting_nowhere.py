# ruff: noqa: F811
"""PRO-145: an empty value with nowhere to enter it is not waiting for review.

A bill, a refrigerant log and a mobile log in one engagement (the in-memory stores of test_review_bulk.py's ``env``).
"Before" is the same code with every record taken as reviewed value by value, which is the old rule.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import calculation_lines as cl
from backend.app.services import reviewed_evidence as rev
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.api.test_review_bulk import ENG, URL, _bill, _item, env  # noqa: F401 - the fixture
from backend.tests.api.test_value_totals import _engagement, _totals  # noqa: F401 - the fixture
from backend.tests.services.test_engagement_recalculation_service import FakeStore

REFRIGERANT, MOBILE = "CT-S1-REFRSVC", "CT-S1-MOBFUEL"
DOCUMENTS = ("BILL", "REFLOG", "MOBLOG")


def _empty(doc: str, field: str, index: int = 1) -> dict[str, Any]:
    return _item(doc, field, None, index=index)


def _load(env: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    bill = [*_bill("BILL"), _empty("BILL", "equipment_capacity"), _empty("BILL", "service_date"),
            _empty("BILL", "refrigerant_type")]
    log = [_item("REFLOG", f, v) for f, v in (("refrigerant_type", "R-410A"), ("refrigerant_added", 12),
                                              ("service_date", "2025-01-10"))] + [_empty("REFLOG", "equipment_capacity")]
    mobile = [_item("MOBLOG", f, v, index=i) for i in (1, 2) for f, v in (
        ("fuel_type", "diesel"), ("activity_quantity", 40), ("activity_unit", "gal"), ("transaction_date", "2025-01-0%d" % i))]
    # nowhere to enter the first two; the service date was read, so it stays
    mobile += [_empty("MOBLOG", "equipment_capacity"), _empty("MOBLOG", "service_address", 2),
               _item("MOBLOG", "service_date", "2025-01-02", index=2)]
    env["add"]("BILL", bill)
    env["add"]("REFLOG", log, type_id=REFRIGERANT)
    env["add"]("MOBLOG", mobile, type_id=MOBILE)
    return {"BILL": bill, "REFLOG": log, "MOBLOG": mobile}


def _read(env: dict[str, Any], items: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """The tree's one count, what Accept all says of each document, and what each document's screen can open."""

    previews = {d: env["client"].get(f"{URL.format(doc=d)}/preview").json() for d in DOCUMENTS}
    opens = {}
    for doc in DOCUMENTS:
        body = env["client"].get(f"/v1/documents/{doc}/extraction-result/latest").json()
        opens[doc] = sum(1 for i in body["items"] if not i.get("outside_record"))
    return {"totals": _totals(env), "values": {d: p["values"] for d, p in previews.items()}, "opens": opens,
            "accept": {d: p["fields"] for d, p in previews.items()},
            "held": {d: [s for s in p["skipped"] if s["reason"] != "empty"] for d, p in previews.items()}}


def test_only_an_empty_value_with_nowhere_to_enter_it_stops_waiting(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    items = _load(env)
    with monkeypatch.context() as old:
        old.setattr(rev, "_one_by_one", lambda kind, rows, resolved: {r.get("record_index") for r in rows})
        before = _read(env, items)
    after = _read(env, items)
    assert before["totals"] == {"accepted": 0, "to_review": 24}
    assert after["totals"] == {"accepted": 0, "to_review": 19}
    assert before["values"] == {"BILL": 9, "REFLOG": 4, "MOBLOG": 11}
    # the refrigerant log is reviewed value by value: its empty capacity has a card there and still waits
    assert after["values"] == {"BILL": 6, "REFLOG": 4, "MOBLOG": 9}
    assert after["values"] == after["opens"] and sum(after["opens"].values()) == after["totals"]["to_review"]
    assert after["accept"] == before["accept"] and after["held"] == before["held"]


def test_accept_all_leaves_nothing_waiting_on_a_bill(env: dict[str, Any]) -> None:
    _load(env)
    url = URL.format(doc="BILL")
    count = env["client"].get(f"{url}/preview").json()["would_accept"]
    assert env["client"].post(url, json={"expected_count": count}).status_code == 200
    preview = env["client"].get(f"{url}/preview").json()
    assert [s["reason"] for s in preview["skipped"]] == ["already_decided"] * count == ["already_decided"] * 6


def test_records_reviewed_one_by_one_keep_their_empty_values() -> None:
    """Two places: the record holds the first only, and the second's values each have a card."""

    rows = [_item("B", f, v, index=i) for i, place in ((1, "Kansas City"), (2, "Boise")) for f, v in (
        ("fuel_type", "diesel"), ("facility_name", place), ("equipment_capacity", None))]
    records = rev.group_reviewed_records({"document_id": "B"}, "CT-S1-FUELQTY", rows, [])
    assert {r.record_index: cl.tally([r])["values"] for r in records} == {1: 2, 2: 3}


def test_the_calculation_is_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    store = FakeStore()
    store.add_document("G1", "CT-S1-FUELQTY", [{
        "fuel_type": ("natural_gas", None), "activity_quantity": (310, "MMBtu"), "activity_unit": ("MMBtu", None),
        "service_period_start": ("2025-01-01", None), "service_period_end": ("2025-01-31", None),
        "facility_name": ("Kansas City Plant", None)}])
    store.results["G1"][0]["items"] += [
        {"candidate_id": f"G1:1:{f}", "field_name": f, "normalized_value": None, "unit": None, "record_index": None,
         "source_reference": {}} for f in ("equipment_capacity", "service_date", "transaction_date")]
    service = EngagementRecalculationService(store, store, store)
    engagement = {"id": ENG, "org_id": store.documents[0]["org_id"], "name": "FY2025", "settings": {},
                  "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31"}

    def run() -> Any:
        out = service.recalculate(engagement, lambda _: True)
        return {k: v for k, v in out.items() if k not in ("generated_at", "computed_at", "run_at")}

    with monkeypatch.context() as old:
        old.setattr(rev, "_one_by_one", lambda kind, rows, resolved: {r.get("record_index") for r in rows})
        before = run()
    assert run() == before


def test_a_record_added_by_hand_leaves_the_screen_and_the_count_agreeing() -> None:
    """Two records at one place, the second with an empty capacity that has no box. A third record, added by hand
    without a place, changes which are reviewed one by one: the screen's list has to follow the count."""

    read = [_item("B", f, v, index=i) for i, amount in ((1, 40), (2, 50)) for f, v in (
        ("fuel_type", "natural_gas"), ("facility_name", "Kansas City"), ("activity_quantity", amount),
        ("equipment_capacity", None))]
    made = _item("B", "activity_quantity", 60, index=None)
    made |= {"candidate_id": "candidate::B::added-0123456789ab::activity_quantity", "added_record": "added-0123456789ab",
             "record_key": "r3:added-0123456789ab", "validation_flags": [rev.ADDED_BY_REVIEWER]}
    decision = {"candidate_id": made["candidate_id"], "decision": "edited", "reviewed_value": 60,
                "field_name": "activity_quantity", "document_id": "B", "candidate_snapshot": made,
                "reviewed_at": "2026-01-02T00:00:00+00:00"}

    def left_out(reviews: list[dict[str, Any]]) -> tuple[list[Any], list[Any]]:
        whole = rev.items_with_added(read, reviews)
        counted = rev.outside_record("CT-S1-FUELQTY", whole, rev.resolve_decisions(whole, reviews))
        return ([i.get("outside_record") for i in rev.mark_reread_items(read, reviews, "CT-S1-FUELQTY")],
                counted[:len(read)])

    screen, alone = left_out([])
    assert screen == alone and alone[-1] == "no_place"
    screen, count = left_out([decision])
    assert screen == count and count != alone
