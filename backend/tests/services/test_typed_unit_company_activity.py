"""A company's activity typed under "Edit company figures" is judged by the reading its line's calculation uses: a unit
that reading would cut down is refused, one it reads whole gives the right Step 2 figure. Fictional data only."""

from __future__ import annotations

import pytest

from backend.app.services.engagement_recalculation_service import drops_a_typed_unit
from backend.tests.services.calc_trace.test_calc_trace_steam import HEAT, KEY as STEAM, kent_store, line_of, run
from backend.tests.services.test_calculation_lines import GAS_KC, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore
from backend.tests.services.test_recalculation_lines import _by_key, _run

COAL = "s1:stationary:bituminous:company"


def refused(key: str, unit: str) -> bool:
    return drops_a_typed_unit({"reported_activity": {key: {"quantity": 100, "unit": unit}}}, None)


def coal_store() -> FakeStore:
    store = FakeStore()
    store.add_document("COAL", "CT-S1-FUELQTY", [{**_gas(100, fuel="bituminous_coal"),
                                                   "activity_quantity": (100, "short_ton"),
                                                   "activity_unit": ("short_ton", None)}])
    return store


def gas_store() -> FakeStore:
    store = FakeStore()
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas(1000)])
    return store


@pytest.mark.parametrize(("store", "key", "cut", "whole", "quantity", "step_2"), [
    (coal_store, COAL, ["thousand lbs", "M lb", "thousand pounds"], "short tons of coal", 50, 50),
    (coal_store, COAL, ["thousand lbs"], "lbs used", 100_000, 50),
    (gas_store, GAS_KC, ["thousand btu", "thousand btu of natural gas"], "MMBtu of natural gas", 65_000, 65_000),
    (gas_store, GAS_KC, ["M therms"], "therms billed", 650_000, 65_000),
])
def test_a_stationary_line(store, key: str, cut: list[str], whole: str, quantity: float, step_2: float) -> None:  # noqa: ANN001
    assert [u for u in cut if not refused(key, u)] == []
    assert not refused(key, whole)
    chosen = {"stationary:bituminous_coal": "Bituminous"}
    line = _by_key(_run(store(), fuel_choices=chosen, reported_activity={key: {"quantity": quantity, "unit": whole}}))[key]
    assert line["company"]["step2"]["result"]["quantity"] == pytest.approx(step_2)


@pytest.mark.parametrize("unit", ["thousand lbs", "thousand lbs used", "M lbs", "Mlb"])
def test_a_steam_line_reads_thousands_of_pounds(unit: str) -> None:
    assert not refused(STEAM, unit)
    got = line_of(run(kent_store(), **HEAT, reported_activity={STEAM: {"quantity": 15800, "unit": unit}}), STEAM)
    assert got["company"]["results"]["mass_t"]["CO2"] == pytest.approx(
        line_of(run(kent_store(), **HEAT, reported_activity={STEAM: {"quantity": 15800, "unit": "Mlb"}}), STEAM)
        ["company"]["results"]["mass_t"]["CO2"])
    assert got["company"]["results"]["mass_t"]["CO2"] > 500  # 15,800 thousand lbs, not 15,800 lbs
