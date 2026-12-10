"""A mobile record's facility_name (a column of a periodic fuel log) places it only by the exact full name of a Setup
facility: a supplier's depot ("Boise Depot") must never reach the client's "Halvorsen Boise Depot"."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.app.services.reviewed_evidence import MOBILE, STATIONARY, place_on_facility

FACILITIES = [
    {"facilityId": "F-BOISE", "name": "Halvorsen Boise Depot", "address": "72 Ridgeview Ln, Boise, ID"},
    {"facilityId": "F-FRESNO", "name": "Halvorsen Fresno DC", "address": "4410 E Harlan Ave, Fresno, CA"},
]


def _place(name: str, type_id: str = MOBILE) -> str | None:
    record = SimpleNamespace(canonical_type_id=type_id, for_placement=lambda k: {"facility_name": name}.get(k))
    return (place_on_facility(FACILITIES, {}, "D", record, "Halvorsen Cold Storage Inc.").facility or {}).get("facilityId")


@pytest.mark.parametrize("name", ["Boise Depot", "Boise", "Halvorsen Boise", "Fresno DC", "Halvorsen Boise Depot East"])
def test_a_shortened_or_partial_name_never_places_a_mobile_record(name: str) -> None:
    assert _place(name) is None


@pytest.mark.parametrize("name", ["Halvorsen Boise Depot", "  halvorsen   BOISE depot ", "HALVORSEN BOISE DEPOT"])
def test_the_exact_full_name_places_a_mobile_record(name: str) -> None:
    assert _place(name) == "F-BOISE"


def test_other_record_types_keep_their_shortened_name_placement() -> None:
    assert _place("Boise Depot", STATIONARY) == "F-BOISE"
