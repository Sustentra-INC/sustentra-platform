"""R-6 (M11): every scope total and the inventory totals say whether they include categories counted as 0.

Additive: the lists (`counted_as_zero`) and every number are the ones the roll-up always produced."""

from __future__ import annotations

import io
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.services.emissions_rollup import COUNTED_AS_ZERO, counted_as_zero_by_total
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.services.test_emissions_rollup import ABSENT_A, _rollup, _scenario_a
from backend.tests.services.test_engagement_recalculation_service import (
    _engagement,
    _gas,
    _own,
    _refrigerant,
    _service,
    _workbook_example_store,
)

TOTALS = ("scope1", "scope2_location", "scope2_market", "inventory_location", "inventory_market")


def test_totals_that_count_a_category_as_zero_carry_the_flag_and_the_labelled_list() -> None:
    result = _rollup(_scenario_a())  # nothing confirmed absent: process, agriculture ... count as 0
    by_total = counted_as_zero_by_total(result["nodes"], result["categories"])
    assert set(by_total) == set(TOTALS)
    for name in TOTALS:
        assert by_total[name]["includes_counted_as_zero"] is True
        assert by_total[name]["counted_as_zero"], name
        assert {m["reason"] for m in by_total[name]["counted_as_zero"]} <= set(COUNTED_AS_ZERO)
        assert all(m["label"] and m["label"] != m["source"] for m in by_total[name]["counted_as_zero"])
    assert {m["source"] for m in by_total["scope1"]["counted_as_zero"]} >= {"process_sources", "mobile_combustion"}
    for key in ("scope1_total", "scope2_location_total", "inventory_market_total", "stationary_combustion_total"):
        assert result["nodes"][key]["includes_counted_as_zero"] is bool(result["nodes"][key]["counted_as_zero"])


def test_a_total_with_every_category_calculated_or_confirmed_absent_is_not_flagged() -> None:
    result = _rollup(_scenario_a(), absent=ABSENT_A)
    by_total = counted_as_zero_by_total(result["nodes"], result["categories"])
    assert not any(v["includes_counted_as_zero"] for v in by_total.values())
    assert all(v["counted_as_zero"] == [] for v in by_total.values())
    assert all(o["includes_counted_as_zero"] is False for o in result["final_outputs"])


def test_the_flag_does_not_move_a_number() -> None:
    flagged, absent = _rollup(_scenario_a()), _rollup(_scenario_a(), absent=ABSENT_A)
    for key in ("scope1_total", "scope2_location_total", "inventory_location_total"):
        assert flagged["nodes"][key]["co2e_t"] == pytest.approx(absent["nodes"][key]["co2e_t"], rel=1e-12)
        assert flagged["nodes"][key]["status"] == absent["nodes"][key]["status"] == "complete"


def test_recalculation_response_carries_the_flag_on_scope_totals_and_the_inventory_totals() -> None:
    store = _workbook_example_store()
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas(1000)])
    store.add_document("REFRIG-LOG", "CT-S1-REFRSVC", [_refrigerant("R-410A", "2025-04-09", added=100)])
    settings = {"recalculation": {"grid_regions": {"Facility A": "NYUP", "Facility B": "RFCE"},
                                  "certificates": [{"label": "REC", "mwh": 600}]}}
    result = _service(store).recalculate(_engagement(**settings), _own)
    summary = result["totals_counted_as_zero"]
    assert set(summary) == set(TOTALS)
    scope1 = result["scope_totals"]["scope1"]
    assert scope1["includes_counted_as_zero"] is True and scope1["counted_as_zero"] == summary["scope1"]["counted_as_zero"]
    assert {m["source"] for m in scope1["counted_as_zero"]} >= {"mobile_combustion", "process_sources"}
    assert all(m["label"] for m in scope1["counted_as_zero"])
    assert summary["inventory_location"]["includes_counted_as_zero"] is True
    nodes = result["rollup"]["nodes"]
    assert nodes["scope1_total"]["includes_counted_as_zero"] is True
    assert nodes["scope1_total"]["co2e_t"] == pytest.approx(scope1["total_co2e"])  # the number is untouched


def _summary_rows(recalculation: dict[str, Any]) -> list[tuple[Any, Any]]:
    data = build_workbook(engagement={"name": "Fictional Co FY2025"}, recalculation=recalculation,
                          register={"documents": [], "values": []}, items=[], exported_by="a@example.test")
    sheet = load_workbook(io.BytesIO(data))["Summary"]
    return [(r[0].value, r[1].value) for r in sheet.iter_rows(min_row=2, max_col=2)]


def _node(zeroed: list[dict[str, str]]) -> dict[str, Any]:
    return {"step": "step_1a", "label": "x", "kind": "total", "scope": "scope1", "unit": "t CO2e", "formula": "x",
            "co2e_t": 5.0, "status": "complete", "terms": [], "missing": [], "lower_bound": False, "flags": [],
            "counted_as_zero": zeroed, "includes_counted_as_zero": bool(zeroed)}


def test_workpaper_prints_a_note_next_to_a_total_that_counts_a_category_as_zero() -> None:
    zeroed = [{"source": "process_sources", "reason": "not_built"}, {"source": "mobile_combustion", "reason": "no_evidence"}]
    nodes = {k: _node(zeroed if k in ("scope1_total", "inventory_location_total") else [])
             for k in ("scope1_total", "inventory_location_total", "inventory_market_total")}
    recalculation = {"scope_totals": {"scope1": {"total_co2e": 5.0}, "scope2_location": None, "scope2_market": None},
                     "rollup": {"categories": {"process_sources": {"label": "Process sources"},
                                               "mobile_combustion": {"label": "Mobile combustion"}},
                                "nodes": nodes, "steps": [], "final_outputs": []}}
    rows = _summary_rows(recalculation)
    labels = [label for label, _ in rows]
    at = labels.index("Scope 1 recalculated (t CO2e)")
    assert labels[at + 1] == "  Note on Scope 1"
    note = rows[at + 1][1]
    assert "counted as 0" in note and "Process sources: not built yet" in note and "Mobile combustion: no evidence" in note
    assert "  Note on Inventory total, location-based" in labels
    assert "  Note on Inventory total, market-based" not in labels  # nothing counted as 0 there: no note
    assert "  Note on Scope 2 market-based" not in labels
