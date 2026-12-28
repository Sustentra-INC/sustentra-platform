"""PRO-118: bills outside the reporting year count as the company states them. No pro-rating, nothing zeroed or cut:
a record that crosses the reporting period or lies wholly outside it is placed on its line and counts in full, on every
screen. Expected values are worked by hand. Reporting period 2025-01-01 to 2025-12-31."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from backend.app.api.engagements import _check_settings
from backend.app.services import calculation_lines as cl
from backend.app.services.workpaper_export_service import MONTHLY_TOTAL, MONTHLY_UNDATED, reconciliation_entries
from backend.tests.services.test_calculation_lines import GAS_KC, _tree_service
from backend.tests.services.test_calculation_lines import _elec as _elec_record
from backend.tests.services.test_calculation_lines import _gas as _gas_record
from backend.tests.services.test_engagement_recalculation_service import (
    FakeStore, _fill, _own, _refrigerant)
from backend.tests.services.test_engagement_recalculation_service import _engagement as _plain_engagement
from backend.tests.services.test_engagement_recalculation_service import _service as _plain_service
from backend.tests.services.test_recalculation_lines import REGIONS, _by_key, _engagement, _service
from backend.tests.services.test_thermal import _thermal

YEAR = (date(2025, 1, 1), date(2025, 12, 31))
CO2_T_PER_MMBTU = 0.05306
# before the year, across its start, inside, across its end
BILLS = (("NOV-2024", 1138, "2024-11-01", "2024-11-30"), ("CROSS-IN", 3100, "2024-12-19", "2025-01-18"),
         ("INSIDE", 1000, "2025-03-01", "2025-03-31"), ("CROSS-OUT", 310, "2025-12-15", "2026-01-14"))
TOTAL = 1138 + 3100 + 1000 + 310
# a settings key stored before PRO-118 changes nothing
STORED = ({}, {"period_allocation": "pro_rata"}, {"period_allocation": "full_in_end_year"})


def _gas_store() -> FakeStore:
    store = FakeStore()
    for name, mmbtu, start, end in BILLS:
        store.add_document(name, "CT-S1-FUELQTY", [_gas_record(mmbtu, start, end)])
    return store


@pytest.mark.parametrize("settings", STORED)
def test_every_bill_counts_its_stated_quantity(settings: dict) -> None:
    result = _service(_gas_store()).recalculate(_engagement(**settings), _own)
    line = _by_key(result)[GAS_KC]
    rows = line["step1"]["rows"]
    assert sorted((r["quantity"], r["counted_quantity"], r["share_in_period"]) for r in rows) == sorted(
        (q, q, 1) for _, q, _, _ in BILLS)
    assert line["step1"]["total"]["quantity"] == TOTAL
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(TOTAL * CO2_T_PER_MMBTU, rel=1e-12)
    # the facts stay as information: which bill crosses, which lies outside
    assert sorted((r["outside_period"], r["crosses_period"]) for r in rows) == [
        (False, False), (False, True), (False, True), (True, False)]
    assert {"crosses_reporting_period", "counted_outside_reporting_period"} <= set(line["flags"])
    assert [i["counted"] for i in result["outside_period_items"]] == [True]


def test_electricity_single_date_fuel_and_refrigerant_records_count_in_full() -> None:
    store = FakeStore()
    store.add_document("RENO", "CT-S2-ELEC", [_elec_record(286.56, "Kansas City Plant", "2024-12-15", "2025-01-14")])
    result = _service(store).recalculate(_engagement(recalculation={"grid_regions": REGIONS}), _own)
    (line,) = result["calculation_lines"]
    assert line["step1"]["total"]["quantity"] == pytest.approx(286.56, rel=1e-12)

    store = FakeStore()
    store.add_document("CARD", "CT-S1-MOBFUEL", [_fill(40, "2025-03-02"), _fill(60, "2024-12-31"), _fill(25, "2026-01-01")])
    store.add_document("REF", "CT-S1-REFRSVC", [_refrigerant("R-410A", "2025-05-01", added=4.5),
                                                _refrigerant("R-410A", "2024-05-01", added=3)])
    service = _plain_service(store)
    result = service.recalculate(_plain_engagement(), _own)
    diesel = next(ln for ln in result["categories"]["mobile_combustion"]["lines"] if ln["key"] == "Diesel Fuel")
    assert diesel["mass_t"]["CO2"] == pytest.approx(125 * 10.21 / 1000, rel=1e-12)
    assert result["categories"]["fugitive_refrigerants"]["lines"][0]["steps"][0]["result"] == pytest.approx(7.5, rel=1e-12)
    assert sorted((c.family, c.quantity, c.counted) for c in service._ledger.contributions) == [
        ("fugitive", 3, 3), ("fugitive", 4.5, 4.5), ("mobile", 25, 25), ("mobile", 40, 40), ("mobile", 60, 60)]


def test_a_steam_bill_across_the_year_end_counts_in_full() -> None:
    """900 MMBtu billed 2025-12-15 to 2026-01-14: all 900 MMBtu x 66.398 kg CO2e (EPA Hub Table 7)."""

    store = FakeStore()
    store.add_document("STEAM-DEC", "CT-S2-THERMAL", [_thermal("steam", 900, "MMBtu", start="2025-12-15",
                                                              end="2026-01-14")])
    result = _plain_service(store).recalculate(_plain_engagement(), _own)
    category = result["categories"]["purchased_steam_location_based"]
    assert category["total_co2e"] == pytest.approx(59.7583125, rel=1e-12)
    (line,) = result["calculation_lines"]
    (row,) = line["step1"]["rows"]
    assert (row["quantity"], row["counted_quantity"], row["share_in_period"], row["crosses_period"]) == (900, 900, 1, True)


def test_the_total_the_months_and_the_schedule_agree() -> None:
    schedule = _tree_service(_gas_store()).schedule(_engagement(), _own, GAS_KC, exact_months=True)
    assert schedule is not None
    assert "period_allocation" not in schedule
    totals = schedule["coverage_totals"]
    months = sum(m["quantity"] or 0.0 for m in schedule["coverage"])
    assert totals["line_total"] == pytest.approx(TOTAL, rel=1e-12)
    # the months cover the reporting period only: the rest of the counted total is shown beside them
    assert months + totals["outside_period"] + totals["undated"] == pytest.approx(TOTAL, rel=1e-12)
    assert totals["outside_period"] == pytest.approx(1138 + 3100 * 13 / 31 + 310 * 14 / 31, rel=1e-12)
    assert sorted(v["quantity"] for v in schedule["values"]) == sorted(q for _, q, _, _ in BILLS)
    assert not any("counted_share" in v or "counted_quantity" in v for v in schedule["values"] + schedule["rows"])
    rows = {r["reconciliation"]: r["quantity"] for r in reconciliation_entries(totals)}
    assert rows[MONTHLY_TOTAL] == pytest.approx(TOTAL, rel=1e-12) and rows[MONTHLY_UNDATED] == 0


def test_the_findings_never_say_a_value_is_left_out_or_cut() -> None:
    result = _service(_gas_store()).recalculate(_engagement(), _own)
    found = [f for f in result["quality_checks"] if f["check"] == "Q-005"]
    assert sorted(f["trigger"] for f in found) == [
        "cross_year_counted_in_full", "cross_year_counted_in_full", "outside_period"]
    for finding in found:
        assert "counted in full" in finding["message"]
        assert not any(w in finding["message"].lower() for w in ("not counted", "prorat", "excluded", "only the"))
    assert "18 days (58.1%)" in " ".join(f["message"] for f in found)


def test_the_coverage_helpers_agree_without_the_tree() -> None:
    values = [cl.Covered(date(2024, 12, 15), date(2025, 1, 14), 286_560.0, "kWh", True, "RENO"),
              cl.Covered(date(2024, 11, 1), date(2024, 11, 30), 1000.0, "kWh", True, "NOV")]
    totals = cl.coverage_totals(YEAR, values, unit="kWh")
    assert totals is not None and totals["line_total"] == 287_560
    months = cl.month_coverage(YEAR, values, exact=True, unit="kWh")
    assert months[0]["quantity"] == pytest.approx(286_560 * 14 / 31, rel=1e-12)
    assert months[0]["quantity"] + totals["outside_period"] == pytest.approx(totals["line_total"], rel=1e-12)


def test_the_retired_setting_is_still_accepted_on_save() -> None:
    for settings in STORED[1:]:
        assert _check_settings(dict(settings)) == settings


def test_a_sign_off_made_under_other_counting_rules_reads_changed_since_signing() -> None:
    from backend.app.services import signoff_service as so

    now = {"methodology": "m", "values": "v", "lines": "l", "documents": "d", "settings": "s",
           "rules": so.CALCULATION_RULES_VERSION}
    signed = {"action": "signed", "target_type": "page", "target_key": "verification", "role": "reviewer", "name": "A",
              "initials": "A", "user_id": "u", "at": "t", "basis": {**now, "rules": "2026-12-09-period-share"}}
    user = SimpleNamespace(id="u")
    state = so._state([signed], now, user)
    assert state["stale"] is True and state["stale_parts"] == ["rules"] and state["stale_reason"] == "calculation rules"
    assert so._state([{**signed, "basis": now}], now, user)["stale"] is False
    # the methodology page does not depend on the counting rules
    assert so._state([{**signed, "target_key": "methodology_review"}], now, user)["stale"] is False


# --- a rejected service period is no service period, on every screen ------------------------------------------------
def test_rejected_dates_count_as_no_service_period_in_the_recalculation_the_schedule_and_the_workpaper() -> None:
    """A rejected period is no date (``ReviewedRecord.dated``): the record has no service period (``date_missing``),
    so nothing flags it as outside the period, whatever the rejected dates read."""

    from backend.tests.services.test_calculation_lines import _engagement as _eng
    from backend.tests.services.test_date_missing import _case_store
    from backend.tests.services.test_engagement_recalculation_service import _service as _svc

    store = _case_store("rejected", True, "2023-11-01", "2023-11-30")
    result = _svc(store).recalculate(_eng(), _own)
    (line,) = result["calculation_lines"]
    (row,) = line["step1"]["rows"]
    assert row["date_missing"] is True and row["outside_period"] is False and row["counted_quantity"] == 10
    schedule = _tree_service(store).schedule(_eng(), _own, GAS_KC, exact_months=True)
    assert schedule is not None
    totals = schedule["coverage_totals"]
    assert (totals["line_total"], totals["undated"], totals["outside_period"]) == (10, 10, 0)
    rows = {r["reconciliation"]: r["quantity"] for r in reconciliation_entries(totals)}
    assert rows[MONTHLY_TOTAL] == 10 and rows[MONTHLY_UNDATED] == 10
    assert line["step1"]["total"]["quantity"] == totals["line_total"]  # Sources counts the same
