"""A unit accepted as "UK gal" was counted as US gallons: it now waits for a person (made-up records)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.services.engagement_recalculation_service import EngagementRecalculationService


def _record(unit: str) -> Any:
    return SimpleNamespace(document_id="D", label="Record 1", canonical_type_id="CT-S1-FUELQTY",
                           unit_of=lambda name: unit, reviewed=lambda name: unit)


@pytest.mark.parametrize(("unit", "waits"), [("UK gal", True), ("imperial gallons", True), ("gal", False),
                                             ("US gal", False), ("L", False)])
def test_an_accepted_uk_gallon_awaits_review(unit: str, waits: bool) -> None:
    awaiting: list[dict[str, Any]] = []
    EngagementRecalculationService._await_uk_gallons(_record(unit), awaiting)
    assert [a["fields"] for a in awaiting] == ([["activity_unit"]] if waits else [])
