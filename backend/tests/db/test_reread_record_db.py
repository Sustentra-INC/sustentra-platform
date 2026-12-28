# ruff: noqa: F811
"""PRO-135: which decision still holds after a re-read, for records the file gives no key: an edit of one site's record
never lands on the other's, and a typed figure keeps counting when a later read finds the record's dates."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

from backend.tests.added_values_support import gas_bill_items
from backend.tests.db.test_document_record_db import (  # noqa: F401
    DOC, co2, seeded, split_document, store, total_co2,
)
from backend.tests.db.test_engagements import BASE, call, pytestmark  # noqa: F401


def test_records_without_keys_that_a_reread_swaps_keep_no_edit(store: Any) -> None:
    """One value decided by hand on the first record; the re-read puts the other site's record first."""

    engagement_id = split_document(store)
    accepted = lambda: call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member").json()["value_totals"]["accepted"]  # noqa: E731
    start = next(i for i in store.results[DOC][-1]["items"]
                 if i["field_name"] == "service_period_start" and i["record_index"] == 1)
    quantity = next(i for i in store.results[DOC][-1]["items"]
                    if i["field_name"] == "activity_quantity" and i["record_index"] == 1)
    for item, value in ((start, "2025-01-01"), (quantity, 41)):
        answer = call("PUT", f"/api/v1/evidence/{item['evidence_id']}/fields/{item['field_name']}/review", "a_member",
                      {"candidate": item, "decision": "edited", "reviewed_value": value, "reviewer_note": "as printed"})
        assert answer.status_code == 200, answer.text
    again = copy.deepcopy(store.results[DOC][-1])
    for item in again["items"]:  # record 1 is now the other site's, on another period end
        first = item["record_index"] == 1
        if item["field_name"] == "facility_name":
            item["normalized_value"] = "Erie Depot" if first else "Kent Cannery"
        if item["field_name"] == "service_period_end":
            item["normalized_value"] = "2025-01-28" if first else "2025-01-31"
    again["created_at"] = datetime.now(UTC).isoformat()
    store.results[DOC].append(again)
    assert accepted() == 0  # nothing typed for Kent is read onto the record that is Erie's now


def keyed(dates: bool) -> list[dict[str, Any]]:
    """Two records under bare keys (no period in them): Kent 100 and Erie 250, with or without their dates."""

    items = [*gas_bill_items(100, record_index=1, document_id=DOC),
             *gas_bill_items(250, record_index=2, document_id=DOC, plant="Erie Depot")]
    for item in items:
        item["record_key"] = f"r{item['record_index']}"
        if not dates and item["field_name"].startswith("service_period"):
            item.update(raw_value=None, normalized_value=None)
    return items


def edit(store: Any, field: str, value: Any, record: int = 1) -> None:
    item = next(i for i in store.results[DOC][-1]["items"] if i["field_name"] == field and i["record_index"] == record)
    answer = call("PUT", f"/api/v1/evidence/{item['evidence_id']}/fields/{field}/review", "a_member",
                  {"candidate": item, "decision": "edited", "reviewed_value": value, "reviewer_note": "as printed"})
    assert answer.status_code == 200, answer.text


def read_as(store: Any, items: list[dict[str, Any]]) -> None:
    store.results[DOC].append({**store.results[DOC][-1], "items": items, "created_at": datetime.now(UTC).isoformat()})


def accept_all(engagement_id: str) -> None:
    answer = call("POST", f"{BASE}/{engagement_id}/documents/{DOC}/accept-all", "a_member", {})
    assert answer.status_code in (200, 201), answer.text


def test_a_typed_start_date_and_quantity_keep_their_figure_when_a_reread_finds_the_dates(store: Any) -> None:
    """41 + 250 MMBtu: a later Accept all is never evidence against an earlier edit."""

    engagement_id = split_document(store)
    read_as(store, keyed(dates=False))
    edit(store, "service_period_start", "2025-01-03")
    edit(store, "activity_quantity", 41)
    read_as(store, keyed(dates=True))
    accept_all(engagement_id)
    accept_all(engagement_id)
    assert co2(store, engagement_id) == total_co2(41 + 250)
