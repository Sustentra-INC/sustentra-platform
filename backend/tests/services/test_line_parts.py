"""PRO-128: a line whose records use different units or fuels is edited part by part."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.calc_trace import parts
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.methodology_gate_support import ef_accepted
from backend.tests.services.calc_trace.test_calc_trace_decisions import event, line_of
from backend.tests.services.test_calculation_lines import KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own

CFR = "epa_40cfr98_subpart_c"
OIL = "Distillate Fuel Oil No. 2"
LINE = "s1:stationary:distillate-fuel-oil-no-2:company"
DIST, KERO = "#distillate-fuel-oil-no-2.gal", "#kerosene.gal"
# t CO2e per MMBtu (40 CFR Part 98 Subpart C, AR5)
RATE_DIST = 73.96e-3 + 3e-6 * 28 + 0.6e-6 * 265
RATE_KERO = 75.20e-3 + 3e-6 * 28 + 0.6e-6 * 265
MOVED = {"K": {"placements": [{"from": "s1:stationary:kerosene:company", "to": LINE}]}}


def two_fuels(**quantities: float) -> FakeStore:
    """Gallons of two fuels Subpart C has no per-gallon factor for, on one line."""

    store = FakeStore()
    for name, fuel in (("P", OIL), ("K", "Kerosene")):
        quantity = quantities.get(name, 1000)
        store.add_document(name, "CT-S1-FUELQTY", [{**_gas(quantity, "2025-01-01", "2025-12-31", fuel=fuel),
                                                    "activity_quantity": (quantity, "gal"),
                                                    "activity_unit": ("gal", None)}])
    return store


def work(store: FakeStore, *events: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL]}, "methodology_ef_sources": ef_accepted(s1=(CFR,))}
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, MOVED, with_traces=True, line_decisions=list(events), **kwargs)


def hhv(tag: str, value: float, status: str = "edited") -> dict[str, Any]:
    return event(LINE, f"input|hhv{tag}|recomputed", status, value, "MMBtu/gal")


def scope1(response: dict[str, Any]) -> float | None:
    return response["rollup"]["nodes"]["scope1_total"]["co2e_t"]


def test_two_heat_contents_on_one_line_are_one_each() -> None:
    response = work(two_fuels(), hhv(DIST, 0.138), hhv(KERO, 0.135))
    expected = 1000 * 0.138 * RATE_DIST + 1000 * 0.135 * RATE_KERO
    assert line_of(response, LINE)["results"]["total_co2e_t"] == pytest.approx(expected, rel=1e-9)
    assert scope1(response) == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("tag", [DIST, KERO])
def test_one_heat_content_of_two_leaves_the_line_and_the_scope_empty(tag: str) -> None:
    response = work(two_fuels(), hhv(tag, 0.138))
    assert line_of(response, LINE)["results"]["total_co2e_t"] is None
    assert scope1(response) is None


def test_a_reverted_heat_content_is_gone() -> None:
    response = work(two_fuels(), hhv(DIST, 0.138), hhv(KERO, 0.135, "pending"))
    assert scope1(response) is None


def test_a_part_reads_its_own_streams_under_the_plain_names() -> None:
    mine = hhv(DIST, 0.138)["record"]
    other = hhv(KERO, 0.135)["record"]
    records = {f"input|hhv{DIST}|recomputed": mine, f"input|hhv{KERO}|recomputed": other}
    assert parts.records_of(records, (OIL, "gal")) == {"input|hhv|recomputed": mine}


def test_the_newer_of_the_plain_and_the_parts_own_entry_counts() -> None:
    plain = hhv("", 0.138)["record"]
    plain["decision"]["basis"] = '{"part":["Distillate Fuel Oil No. 2","gal"],"named":true}'
    undone = hhv(DIST, 0.14, "pending")["record"]
    undone["history"] = [{"at": "2026-11-27T10:00:00Z"}]
    records = {"input|hhv|recomputed": plain, f"input|hhv{DIST}|recomputed": undone}
    assert parts.records_of(records, (OIL, "gal"))["input|hhv|recomputed"] is undone
    assert parts.records_of(records, ("Kerosene", "gal")) == {}
