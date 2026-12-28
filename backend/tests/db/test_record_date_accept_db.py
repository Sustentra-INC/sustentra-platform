# ruff: noqa: F811
"""An Accept accepts or says why not: a record switched from a period to a single date, on a document split over two
sites, is accepted (the read's end date, never decided, is not taken for the sign of a re-read)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.tests.db.test_document_record_db import (  # noqa: F401
    DOC, add_document, co2, make_engagement, put, record_of, seeded, split_document, store, total_co2, url,
)
from backend.tests.db.test_engagements import call, pytestmark  # noqa: F401


@pytest.mark.parametrize("keyed", [False, True])
def test_a_record_switched_to_a_date_on_a_split_document_is_accepted(store: Any, keyed: bool) -> None:
    engagement_id = split_document(store)
    if keyed:  # a read of several records names each
        for item in store.results[DOC][-1]["items"]:
            item["record_key"] = f"r{item['record_index']}:meter {item['record_index']} 2025-01-01 2025-01-31"
    page = record_of(engagement_id)
    saved = put(engagement_id, {**page["record"], "date_kind": "date", "date": "2025-01-15", "period_start": None,
                                "period_end": None, "version": page["version"]})
    assert saved.status_code == 200, saved.text
    answer = call("POST", url(engagement_id, "/accept"), "a_member", {"version": saved.json()["version"]})
    assert answer.status_code == 200, answer.text
    assert answer.json()["accepted"] is not None
    now = record_of(engagement_id)
    assert now["accepted"] == answer.json()["accepted"] and now["record"]["date"] == "2025-01-15"


@pytest.mark.parametrize("split", [False, True])
def test_an_accepted_single_date_is_counted(store: Any, split: bool) -> None:
    """The period's end the reviewer took out of the record is waited for by nothing."""

    if split:
        engagement_id = split_document(store)
    else:
        engagement_id = make_engagement()
        add_document(store, engagement_id)
    page = record_of(engagement_id)
    saved = put(engagement_id, {**page["record"], "date_kind": "date", "date": "2025-01-15", "period_start": None,
                                "period_end": None, "version": page["version"]})
    assert saved.status_code == 200, saved.text
    assert call("POST", url(engagement_id, "/accept"), "a_member", {"version": saved.json()["version"]}).status_code == 200
    assert co2(store, engagement_id) == total_co2(100)
