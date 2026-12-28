"""PRO-127: Scope 1 has one figure. The scope totals, the comparisons, the roll-up, its final outputs and the workpaper's
Summary and Final outputs sheets never differ, whatever a refrigerant holds that no total counts."""

from __future__ import annotations

from io import BytesIO
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.services import consolidation_basis as cb
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.methodology_gate_support import ef_accepted, gwp_accepted
from backend.tests.services.calc_trace.test_calc_trace_fugitive import gwp_event, rec
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_share_totals import CHI, KC, STL, A, B, C, basis

# an HCFC blend, an HFC and PFC blend, a blend with HFOs, a gas outside the 7, a single HFC
GASES = ("R-402A", "R-508A", "R-448A", "R-290 (propane)", "HFC-134a")
ENTERED = {"R-402A": 2989, "R-290 (propane)": 3}
T = 100 * 0.45359237 / 1000


def recalculate(gwp_set: str, share: float | None, decided: list[dict[str, Any]] | None = None,
                gases: tuple[str, ...] = GASES, entered: dict[str, float] = ENTERED) -> dict[str, Any]:
    store = FakeStore()
    for i, gas in enumerate(gases):
        store.add_document(f"R{i}", "CT-S1-REFRSVC", [rec(gas, "2025-03-01", added=100)])
    gwps = {gas: {"value": v, "gwp_set": gwp_set} for gas, v in entered.items()}
    engagement: dict[str, Any] = {
        "id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "settings": {"facilities": [KC, STL, CHI], "recalculation": {"refrigerant_gwps": gwps,
                                                                    "reported": {"scope1_total": 500.0}}},
        "methodology_gwp": gwp_accepted(gwp_set), "methodology_ef_sources": ef_accepted()}
    if share is not None:
        engagement[cb.ATTACHED] = basis("Equity Share", {A: share, B: 100.0, C: 100.0})
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, with_traces=True, line_decisions=decided)


def _cell(sheet: Any, label: str, column: int) -> float:
    row = next(r for r in sheet.iter_rows(values_only=True) if label in r)
    return float(row[column])


@pytest.mark.parametrize("gwp_set", ["AR4", "AR5", "AR6"])
@pytest.mark.parametrize("share", [None, 60.0])
def test_every_place_gives_one_scope1_total(gwp_set: str, share: float | None) -> None:
    decided = [gwp_event("s1:fugitive:r-402a:fac-kc01", "HFC-125", 4000)]
    response = recalculate(gwp_set, share, decided)
    rolled = response["rollup"]
    outputs = {o["key"]: o for o in rolled["final_outputs"]}
    compared = {c["key"]: c for c in response["comparisons"]}
    fugitive = response["categories"]["fugitive_refrigerants"]
    for key, figures in (
        ("scope1_total", [response["scope_totals"]["scope1"]["total_co2e"],
                          sum(v["total_co2e"] for k, v in response["categories"].items()
                              if v and k in response["scope_totals"]["scope1"]["categories"])]),
        ("fugitive_total", [fugitive["total_co2e"], fugitive["steps"][-1]["result"]]),
    ):
        figures += [compared[key]["recalculated"], outputs[key]["recalculated"], rolled["nodes"][key]["co2e_t"]]
        assert figures == [pytest.approx(figures[0], rel=1e-12)] * len(figures), (key, figures)

    content = build_workbook(engagement={"name": "E", "settings": {}}, recalculation=response, register={}, items=[],
                             exported_by="x")
    sheets = load_workbook(BytesIO(content))
    total = response["scope_totals"]["scope1"]["total_co2e"]
    shown = [_cell(sheets["Summary"], "Scope 1 recalculated (t CO2e)", 1),
             _cell(sheets["Final outputs"], "Scope 1 (Total)", 5), _cell(sheets["Roll-up"], "Scope 1 (Total)", 2)]
    assert shown == [pytest.approx(total, rel=1e-12)] * 3
    # what is excluded stays visible on its own, and is in none of them
    assert rolled["categories"]["fugitive_refrigerants"]["excluded"]["mass_t"] > 0
    [left_out] = [e for e in response["excluded"] if e["reason"] == "outside_seven_gases"]
    assert left_out["gas"] == "R-290 (propane)"


def test_a_gas_outside_the_seven_is_listed_and_not_counted_whatever_was_entered() -> None:
    response = recalculate("AR5", None)
    split = response["rollup"]["categories"]["fugitive_refrigerants"]["gas_split"]
    assert "R-290 (propane)" not in split
    assert not any(n["kind"].startswith("refrigerant_gwp") and n["key"] == "R-290 (propane)"
                   for n in response["needs_input"])
    counted = response["categories"]["fugitive_refrigerants"]["total_co2e"]
    hfc_448a = 0.26 * 677 + 0.26 * 3170 + 0.21 * 1300
    assert counted == pytest.approx(T * (1902 + 11607 + hfc_448a + 1300), rel=1e-12)


@pytest.mark.parametrize("gwp_set", ["AR4", "AR5", "AR6"])
@pytest.mark.parametrize("share", [None, 60.0])
@pytest.mark.parametrize("others", [(), ("HFC-134a",)])
def test_a_refrigerant_of_unknown_make_up_gives_one_total(gwp_set: str, share: float | None,
                                                          others: tuple[str, ...]) -> None:
    response = recalculate(gwp_set, share, gases=("R-454B", *others), entered={"R-454B": 466})
    rolled = response["rollup"]
    outputs = {o["key"]: o for o in rolled["final_outputs"]}
    total = response["scope_totals"]["scope1"]["total_co2e"]
    assert response["categories"]["fugitive_refrigerants"]["total_co2e"] == pytest.approx(total, rel=1e-12)
    for key in ("scope1_total", "fugitive_total"):
        assert rolled["nodes"][key]["co2e_t"] == pytest.approx(total, rel=1e-12)
        assert outputs[key]["recalculated"] == pytest.approx(total, rel=1e-12)
    unsplit = rolled["categories"]["fugitive_refrigerants"]["gas_split"]["R-454B"]["unsplit_co2e_t"]
    assert unsplit == pytest.approx(T * 466 * (1 if share is None else share / 100), rel=1e-12)
    for key in ("scope1_hfcs", "scope1_pfcs"):
        assert (rolled["nodes"][key]["mass_t"], rolled["nodes"][key]["co2e_t"]) == (None, None)
        assert next(o for o in rolled["final_outputs"] if o["node"] == key)["reason"] == "gas_split_unknown"
    assert all(check["ok"] for check in rolled["checks"])

    content = build_workbook(engagement={"name": "E", "settings": {}}, recalculation=response, register={}, items=[],
                             exported_by="x")
    sheets = load_workbook(BytesIO(content))
    shown = [_cell(sheets["Summary"], "Scope 1 recalculated (t CO2e)", 1),
             _cell(sheets["Final outputs"], "Scope 1 (Total)", 5), _cell(sheets["Roll-up"], "Scope 1 (Total)", 2)]
    assert shown == [pytest.approx(total, rel=1e-12)] * 3
    words = [str(v) for name in ("Final outputs", "Roll-up") for row in sheets[name].iter_rows(values_only=True)
             for v in row if v]
    assert any("A refrigerant's gases are not known" in w for w in words)
    assert not any("gas_split_unknown" in w for w in words)


def test_a_refrigerant_of_unknown_make_up_with_no_gwp_counts_nowhere() -> None:
    response = recalculate("AR5", None, gases=("R-454B", "HFC-134a"), entered={})
    nodes = response["rollup"]["nodes"]
    assert nodes["scope1_total"]["co2e_t"] == pytest.approx(T * 1300, rel=1e-12)
    assert response["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(T * 1300, rel=1e-12)
    assert "R-454B" not in response["rollup"]["categories"]["fugitive_refrigerants"]["gas_split"]
