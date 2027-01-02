# ruff: noqa: F811
"""Open flag 219, PRO-157's leftovers: an Accept made before typed lines were read counts at the typed facility, not
the one whose line it deleted; and a deleted address typed back places the bill again. Real app, Postgres and RLS;
fictional data only."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import document_record as record_api
from backend.app.services import document_record as rec
from backend.tests.added_values_support import item
from backend.tests.db.test_document_record_db import DOC, put, record_of, seeded, store  # noqa: F401
from backend.tests.db.test_engagements import pytestmark  # noqa: F401
from backend.tests.db.test_record_facility_lines_review_db import FACILITIES, bill, co2, result_of
from backend.tests.db.test_record_reference_facility_db import accept, add_line
from backend.tests.db import test_record_reference_facility_db as shared

ADDRESS = "Service, delivery or site address"
TOLEDO = next(f for f in FACILITIES if f["facilityId"] == "F-T")


@pytest.fixture(autouse=True)
def facilities(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shared, "FACILITIES", FACILITIES)


def delete_line(engagement_id: str, pair_id: str) -> None:
    record = record_of(engagement_id)["record"]
    assert any(p["id"] == pair_id for p in record["reference"])
    record["reference"] = [p for p in record["reference"] if p["id"] != pair_id]
    assert put(engagement_id, record).status_code == 200


def as_before(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Accept as it wrote before typed lines were read: no decision for them."""

    before = monkeypatch.context()
    patched = before.__enter__()
    patched.setattr(rec, "_typed_reference", lambda canonical, record: [])
    return before, patched


def test_an_older_accept_with_one_typed_facility_no_longer_counts_at_the_deleted_site(
        store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    engagement_id = shared.set_up(store, bill("Toledo Plant"))
    with monkeypatch.context() as before:  # no decision for a typed line, and no list of what Accept left out
        before.setattr(rec, "_typed_reference", lambda canonical, record: [])
        before.setattr(record_api, "_left_out", lambda loaded, record: {})
        delete_line(engagement_id, "ref-facility_name")
        add_line(engagement_id, "Missoula Plant")
        accept(engagement_id)
    sites = result_of(store, engagement_id)["categories"]["purchased_electricity_location_based"]["lines"]
    assert [line["key"] for line in sites] == ["Missoula Plant"]


@pytest.mark.parametrize("older", [False, True], ids=["now", "older_accept"])
def test_a_deleted_address_typed_back_places_the_bill_again(
        store: Any, monkeypatch: pytest.MonkeyPatch, older: bool) -> None:
    values = [*bill(None), item("service_address", TOLEDO["address"], None, document_id=DOC)]
    engagement_id = shared.set_up(store, values)
    accept(engagement_id)
    placed = co2(store, engagement_id)
    assert placed > 0
    with monkeypatch.context() as before:
        if older:
            before.setattr(rec, "_typed_reference", lambda canonical, record: [])
        delete_line(engagement_id, "ref-service_address")
        accept(engagement_id)
        assert co2(store, engagement_id) == 0
        add_line(engagement_id, TOLEDO["address"], label=ADDRESS)
        accept(engagement_id)
    assert co2(store, engagement_id) == placed
