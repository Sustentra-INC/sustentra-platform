"""9 Dec 2026 methodology decision: a record counts only for the days of its service period inside the reporting
period (``period_allocation``). Wholly outside: zero, even when accepted. Across a boundary: quantity x days inside /
days in the service period (inclusive), or, under ``full_in_end_year``, in full in the year the service period ends.
Totals, the monthly coverage and its reconciliation, the findings and the schedule's per-record share all agree.
Expected values are worked by hand. Reporting period 2025-01-01 to 2025-12-31 (the helpers' full-year engagement)."""

from __future__ import annotations

from datetime import date

import pytest

from backend.app.api.engagements import _check_settings
from backend.app.services import calculation_lines as cl
from backend.app.services import period_allocation as pa
from backend.app.services.workpaper_export_service import reconciliation_entries
from backend.tests.services.test_calculation_lines import ELEC_KC, GAS_KC, _tree_service
from backend.tests.services.test_calculation_lines import _elec as _elec_record
from backend.tests.services.test_calculation_lines import _gas as _gas_record
from backend.tests.services.test_engagement_recalculation_service import (
    FakeStore, _fill, _own, _refrigerant)
from backend.tests.services.test_engagement_recalculation_service import _engagement as _plain_engagement
from backend.tests.services.test_engagement_recalculation_service import _service as _plain_service
from backend.tests.services.test_recalculation_lines import REGIONS, _by_key, _engagement, _service

YEAR = (date(2025, 1, 1), date(2025, 12, 31))
CO2_T_PER_MMBTU = 0.05306
FULL_RULE = {"period_allocation": "full_in_end_year"}


def _d(text: str) -> date:
    return date.fromisoformat(text)


def _share(start: str, end: str, allocation: str = pa.PRO_RATA) -> pa.PeriodShare:
    found = pa.share_of(_d(start), _d(end), YEAR, allocation)
    assert found is not None
    return found


# --- the share itself -----------------------------------------------------------------------------------------------
def test_the_share_of_a_service_period_in_every_position() -> None:
    inside = _share("2025-03-01", "2025-03-31")
    assert (inside.days_in, inside.days_total, inside.fraction, inside.crosses, inside.outside) == (
        31, 31, 1.0, False, False)
    start = _share("2024-12-15", "2025-01-14")  # 31 days, 14 inside
    assert (start.days_in, start.days_total, start.crosses) == (14, 31, True)
    assert start.fraction == pytest.approx(14 / 31)
    end = _share("2025-12-15", "2026-01-14")  # 31 days, 17 inside
    assert (end.days_in, end.days_total) == (17, 31) and end.fraction == pytest.approx(17 / 31)
    gone = _share("2024-11-01", "2024-11-30")
    assert (gone.days_in, gone.days_total, gone.fraction, gone.outside) == (0, 30, 0.0, True)
    assert gone.counted(1138.0) == 0.0


def test_a_single_date_is_inside_in_full_or_outside_at_zero() -> None:
    assert _share("2025-06-01", "2025-06-01").fraction == 1.0
    assert _share("2025-12-31", "2025-12-31").fraction == 1.0
    assert _share("2024-12-31", "2024-12-31").fraction == 0.0
    assert _share("2026-01-01", "2026-01-01").fraction == 0.0
    # one side of a service period only: that one day
    assert pa.share_of(None, _d("2025-02-02"), YEAR).fraction == 1.0  # type: ignore[union-attr]


def test_a_record_that_cannot_be_judged_is_left_to_count_as_before() -> None:
    assert pa.share_of(None, None, YEAR) is None
    assert pa.share_of(_d("2025-02-10"), _d("2025-02-01"), YEAR) is None  # reversed
    assert pa.share_of(_d("2025-02-01"), _d("2025-02-10"), (None, None)) is None  # no reporting period


def test_the_counted_quantity_keeps_full_precision() -> None:
    """Electric bill 2024-12-15 to 2025-01-14: 286,560 kWh x 14/31 = 129,414.1935... kWh (nothing rounded)."""

    counted = _share("2024-12-15", "2025-01-14").counted(286_560.0)
    assert counted == pytest.approx(286_560 * 14 / 31, rel=1e-15)
    assert round(counted, 2) == 129_414.19


def test_full_in_end_year_counts_a_crossing_bill_in_the_year_it_ends() -> None:
    ends_in = _share("2024-12-15", "2025-01-14", pa.FULL_IN_END_YEAR)  # ends in 2025: all of it
    assert (ends_in.days_in, ends_in.days_total, ends_in.fraction) == (14, 31, 1.0)
    ends_after = _share("2025-12-15", "2026-01-14", pa.FULL_IN_END_YEAR)  # ends in 2026: none of it here
    assert (ends_after.days_in, ends_after.days_total, ends_after.fraction) == (17, 31, 0.0)
    assert _share("2024-11-01", "2024-11-30", pa.FULL_IN_END_YEAR).fraction == 0.0  # outside: never counted
    assert _share("2025-03-01", "2025-03-31", pa.FULL_IN_END_YEAR).fraction == 1.0  # inside: unchanged


def test_the_setting_defaults_to_pro_rata_and_only_knows_two_rules() -> None:
    assert pa.allocation_of({}) == pa.PRO_RATA and pa.allocation_of(None) == pa.PRO_RATA
    assert pa.allocation_of({"period_allocation": "full_in_end_year"}) == pa.FULL_IN_END_YEAR
    assert pa.allocation_of({"period_allocation": "nonsense"}) == pa.PRO_RATA
    assert _check_settings({"period_allocation": "pro_rata"}) == {"period_allocation": "pro_rata"}
    with pytest.raises(ValueError, match="period_allocation"):
        _check_settings({"period_allocation": "nonsense"})


# --- the recalculation ----------------------------------------------------------------------------------------------
def _gas_store(*bills: tuple[str, float, str, str]) -> FakeStore:
    store = FakeStore()
    for name, mmbtu, start, end in bills:
        store.add_document(name, "CT-S1-FUELQTY", [_gas_record(mmbtu, start, end)])
    return store


def _gas_line(store: FakeStore, **settings: object) -> dict:
    return _by_key(_service(store).recalculate(_engagement(**settings), _own))[GAS_KC]


def test_a_bill_with_no_day_in_the_period_counts_zero_even_when_accepted() -> None:
    """Halvorsen's November 2024 gas bill: 1,138 MMBtu, accepted, no day in FY2025: counted 0 (before: 1,138)."""

    line = _gas_line(_gas_store(("NOV-2024", 1138, "2024-11-01", "2024-11-30"), ("JAN", 1000, "2025-01-01", "2025-01-31")))
    nov, jan = line["step1"]["rows"]
    assert (nov["quantity"], nov["counted_quantity"], nov["share_in_period"]) == (1138, 0, 0)
    assert nov["outside_period"] is True and jan["counted_quantity"] == 1000
    assert line["step1"]["total"]["quantity"] == 1000
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(1000 * CO2_T_PER_MMBTU, rel=1e-12)
    assert "not_counted_outside_reporting_period" in line["flags"]


def test_a_bill_across_the_start_of_the_year_counts_its_days_inside() -> None:
    line = _gas_line(_gas_store(("CROSS", 3100, "2024-12-19", "2025-01-18")))  # 31 days, 18 inside
    (row,) = line["step1"]["rows"]
    assert row["counted_quantity"] == pytest.approx(3100 * 18 / 31, rel=1e-15)
    assert row["period_boundary"]["days_inside"] == 18 and row["period_boundary"]["days_total"] == 31
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(3100 * 18 / 31 * CO2_T_PER_MMBTU, rel=1e-12)


def test_a_bill_across_the_end_of_the_year_counts_its_days_inside() -> None:
    line = _gas_line(_gas_store(("CROSS", 310, "2025-12-15", "2026-01-14")))  # 31 days, 17 inside
    (row,) = line["step1"]["rows"]
    assert row["counted_quantity"] == pytest.approx(310 * 17 / 31, rel=1e-15) and row["crosses_period"] is True
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(170 * CO2_T_PER_MMBTU, rel=1e-12)


def test_a_bill_inside_the_year_is_unchanged() -> None:
    line = _gas_line(_gas_store(("JAN", 30000, "2025-01-01", "2025-01-31"), ("DEC", 500, "2025-12-01", "2025-12-31")))
    assert [(r["counted_quantity"], r["share_in_period"], r["crosses_period"], r["outside_period"])
            for r in line["step1"]["rows"]] == [(30000, 1, False, False), (500, 1, False, False)]
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(30500 * CO2_T_PER_MMBTU, rel=1e-12)


def test_a_bill_with_no_service_period_counts_as_before() -> None:
    record = {**_gas_record(77), "service_period_start": (None, None), "service_period_end": (None, None)}
    store = FakeStore()
    store.add_document("NODATES", "CT-S1-FUELQTY", [record])
    line = _gas_line(store)
    (row,) = line["step1"]["rows"]
    assert row["date_missing"] is True and row["counted_quantity"] == 77 and row["share_in_period"] == 1
    assert line["results"]["mass_t"]["CO2"] == pytest.approx(77 * CO2_T_PER_MMBTU, rel=1e-12)


def test_the_reno_electric_bill_counts_14_of_31_days() -> None:
    """Halvorsen Reno: 286.56 MWh, 2024-12-15 to 2025-01-14, FY2025: counts 286.56 x 14/31 = 129.41419 MWh (was 286.56)."""

    def total(*bills: tuple[float, str, str]) -> float:
        store = FakeStore()
        for n, (mwh, start, end) in enumerate(bills):
            store.add_document(f"E{n}", "CT-S2-ELEC", [_elec_record(mwh, "Kansas City Plant", start, end)])
        result = _service(store).recalculate(_engagement(recalculation={"grid_regions": REGIONS}), _own)
        line = _by_key(result)[ELEC_KC]
        assert line["step1"]["total"]["unit"] == "MWh"
        return float(line["step1"]["total"]["quantity"])

    assert total((286.56, "2024-12-15", "2025-01-14")) == pytest.approx(129.41419354838709, rel=1e-12)
    assert total((286.56, "2025-12-15", "2026-01-14"), (100, "2025-02-01", "2025-02-28")) == pytest.approx(
        286.56 * 17 / 31 + 100, rel=1e-12)
    # the category total is the sum of the lines it counts: a number is the same on every screen
    store = FakeStore()
    store.add_document("RENO", "CT-S2-ELEC", [_elec_record(286.56, "Kansas City Plant", "2024-12-15", "2025-01-14")])
    store.add_document("FULL", "CT-S2-ELEC", [_elec_record(286.56 * 14 / 31, "Kansas City Plant", "2025-02-01", "2025-02-28")])
    result = _service(store).recalculate(_engagement(recalculation={"grid_regions": REGIONS}), _own)
    by_line = _by_key(result)[ELEC_KC]
    assert by_line["step1"]["total"]["quantity"] == pytest.approx(2 * 286.56 * 14 / 31, rel=1e-12)
    category = result["categories"]["purchased_electricity_location_based"]
    assert category["total_co2e"] == pytest.approx(by_line["results"]["total_co2e_t"], rel=1e-12)
    assert result["scope_totals"]["scope2_location"]["total_co2e"] == pytest.approx(category["total_co2e"], rel=1e-12)


def test_single_date_records_inside_count_in_full_and_outside_count_zero() -> None:
    store = FakeStore()
    store.add_document("CARD", "CT-S1-MOBFUEL", [_fill(40, "2025-03-02"), _fill(60, "2024-12-31"), _fill(25, "2026-01-01")])
    store.add_document("REF", "CT-S1-REFRSVC", [_refrigerant("R-410A", "2025-05-01", added=4.5),
                                                _refrigerant("R-410A", "2024-05-01", added=3)])
    service = _plain_service(store)
    result = service.recalculate(_plain_engagement(), _own)
    diesel = next(ln for ln in result["categories"]["mobile_combustion"]["lines"] if ln["key"] == "Diesel Fuel")
    assert diesel["mass_t"]["CO2"] == pytest.approx(40 * 10.21 / 1000, rel=1e-12)
    assert result["categories"]["fugitive_refrigerants"]["lines"][0]["steps"][0]["result"] == pytest.approx(4.5, rel=1e-12)
    counted = sorted((c.family, c.quantity, c.counted) for c in service._ledger.contributions)
    assert counted == [("fugitive", 3, 0), ("fugitive", 4.5, 4.5), ("mobile", 25, 0), ("mobile", 40, 40),
                       ("mobile", 60, 0)]


# --- totals, coverage and the schedule agree ------------------------------------------------------------------------
def _mixed_store() -> FakeStore:
    return _gas_store(("NOV-2024", 1138, "2024-11-01", "2024-11-30"), ("CROSS-IN", 3100, "2024-12-19", "2025-01-18"),
                      ("INSIDE", 1000, "2025-03-01", "2025-03-31"), ("CROSS-OUT", 310, "2025-12-15", "2026-01-14"))


def _schedule(store: FakeStore, **settings: object) -> dict:
    schedule = _tree_service(store).schedule(_engagement(**settings), _own, GAS_KC, exact_months=True)
    assert schedule is not None
    return schedule


@pytest.mark.parametrize("settings, expected", [
    ({}, 3100 * 18 / 31 + 1000 + 310 * 17 / 31),
    (FULL_RULE, 3100 + 1000),  # the bill ending in 2025 counts whole, the one ending in 2026 counts nothing here
])
def test_the_total_the_months_and_the_schedule_agree(settings: dict, expected: float) -> None:
    store = _mixed_store()
    line = _gas_line(store, **settings)
    assert line["step1"]["total"]["quantity"] == pytest.approx(expected, rel=1e-12)
    schedule = _schedule(store, **settings)
    months = sum(m["quantity"] or 0.0 for m in schedule["coverage"])
    totals = schedule["coverage_totals"]
    assert totals["line_total"] == pytest.approx(expected, rel=1e-12)
    assert months + totals["undated"] == pytest.approx(totals["line_total"], rel=1e-12)
    assert schedule["period_allocation"] == pa.allocation_of(settings)
    # the part not counted is what the accepted quantities lose: the whole 2024 bill and what lies outside the others
    assert totals["outside_period"] == pytest.approx(1138 + 3100 + 1000 + 310 - expected, rel=1e-12)
    # each record's share and counted quantity, for "14 of 31 days"
    by_doc = {v["document_id"]: v for v in schedule["values"]}
    assert by_doc["CROSS-IN"]["counted_share"]["days_in"] == 18 and by_doc["CROSS-IN"]["counted_share"]["days_total"] == 31
    assert by_doc["NOV-2024"]["counted_share"] == {"days_in": 0, "days_total": 30, "fraction": 0.0}
    assert by_doc["NOV-2024"]["counted_quantity"] == 0 and by_doc["INSIDE"]["counted_quantity"] == 1000
    assert sum(v["counted_quantity"] for v in schedule["values"]) == pytest.approx(expected, rel=1e-12)
    rows = {r["record_key"].split(":")[0]: r for r in schedule["rows"]}
    assert rows["CROSS-IN"]["counted_share"] == by_doc["CROSS-IN"]["counted_share"]
    assert [r["quantity"] for r in reconciliation_entries(totals) if r["reconciliation"] == cl_total_label()] == [
        pytest.approx(expected, rel=1e-12)]


def cl_total_label() -> str:
    from backend.app.services.workpaper_export_service import MONTHLY_TOTAL

    return MONTHLY_TOTAL


def test_switching_to_full_in_end_year_counts_a_crossing_bill_whole_in_the_year_it_ends() -> None:
    ends_in_year = _gas_line(_gas_store(("CROSS", 3100, "2024-12-19", "2025-01-18")), **FULL_RULE)
    assert ends_in_year["step1"]["total"]["quantity"] == 3100
    assert ends_in_year["step1"]["rows"][0]["period_boundary"]["allocation"] == "full_in_end_year"
    ends_after = _gas_store(("CROSS", 310, "2025-12-15", "2026-01-14"), ("JAN", 1000, "2025-01-01", "2025-01-31"))
    assert _gas_line(ends_after, **FULL_RULE)["step1"]["total"]["quantity"] == 1000
    outside = _gas_store(("NOV", 1138, "2024-11-01", "2024-11-30"), ("JAN", 1000, "2025-01-01", "2025-01-31"))
    assert _gas_line(outside, **FULL_RULE)["step1"]["total"]["quantity"] == 1000  # zero-day: not a setting


def test_the_finding_says_how_much_counts_under_either_rule() -> None:
    store = _gas_store(("CROSS", 3100, "2024-12-19", "2025-01-18"))
    found = [f for f in _service(store).recalculate(_engagement(), _own)["quality_checks"] if f["check"] == "Q-005"]
    assert [f["trigger"] for f in found] == ["cross_year_counted_in_part"]
    assert "18 of 31 days" in found[0]["message"] and found[0]["detail"]["counted_fraction"] == pytest.approx(18 / 31)
    full = [f for f in _service(store).recalculate(_engagement(**FULL_RULE), _own)["quality_checks"] if f["check"] == "Q-005"]
    assert full[0]["detail"]["counted_fraction"] == 1.0 and full[0]["detail"]["allocation"] == "full_in_end_year"


def test_the_coverage_helpers_agree_without_the_tree() -> None:
    values = [cl.Covered(_d("2024-12-15"), _d("2025-01-14"), 286_560.0, "kWh", True, "RENO"),
              cl.Covered(_d("2024-11-01"), _d("2024-11-30"), 1000.0, "kWh", True, "NOV")]
    totals = cl.coverage_totals(YEAR, values, unit="kWh")
    assert totals is not None and totals["line_total"] == pytest.approx(286_560 * 14 / 31, rel=1e-15)
    assert totals["outside_period"] == pytest.approx(286_560 * 17 / 31 + 1000, rel=1e-12)
    months = cl.month_coverage(YEAR, values, exact=True, unit="kWh")
    assert months[0]["month"] == "2025-01" and months[0]["quantity"] == pytest.approx(286_560 * 14 / 31, rel=1e-12)


def test_a_sign_off_made_under_the_old_counting_rules_reads_changed_since_signing() -> None:
    from backend.app.services import signoff_service as so

    now = {"methodology": "m", "values": "v", "lines": "l", "documents": "d", "settings": "s",
           "rules": so.CALCULATION_RULES_VERSION}
    old = {"action": "signed", "target_type": "page", "target_key": "verification", "role": "reviewer", "name": "A",
           "initials": "A", "user_id": "u", "at": "t", "basis": {k: v for k, v in now.items() if k != "rules"}}
    state = so._state(old, now)
    assert state["stale"] is True and state["stale_parts"] == ["rules"] and state["stale_reason"] == "calculation rules"
    fresh = so._state({**old, "basis": now}, now)
    assert fresh["stale"] is False
    # the methodology page does not depend on the counting rules
    assert so._state({**old, "target_key": "methodology_review"}, now)["stale"] is False


# --- a rejected service period is no service period, on every screen ------------------------------------------------
def test_rejected_dates_count_as_no_service_period_in_the_recalculation_the_schedule_and_the_workpaper() -> None:
    """A rejected period is no date (``ReviewedRecord.dated``): the record has no service period and counts in full,
    as an undated accepted quantity does today (``date_missing``, flag ``no_service_period``). The rejected dates read
    by the rules lie outside the period, but nothing may count them: every screen agrees."""

    from backend.app.services.workpaper_export_service import MONTHLY_TOTAL, MONTHLY_UNDATED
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
    (value,) = schedule["values"]
    assert value["counted_share"] is None and value["counted_quantity"] == 10
    totals = schedule["coverage_totals"]
    assert (totals["line_total"], totals["undated"], totals["outside_period"]) == (10, 10, 0)
    rows = {r["reconciliation"]: r["quantity"] for r in reconciliation_entries(totals)}
    assert rows[MONTHLY_TOTAL] == 10 and rows[MONTHLY_UNDATED] == 10
    assert line["step1"]["total"]["quantity"] == totals["line_total"]  # Sources counts the same
