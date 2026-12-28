"""PRO-124 with PRO-97: a document whose records the line plan puts on different lines is not one total. Its record,
accepted, gives each line what its values accepted one by one give, or leaves it waiting. Fictional data only."""

from __future__ import annotations

import random
from typing import Any

import pytest

from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.services import calculation_lines as cl
from backend.app.services import document_total as dt
from backend.app.services import line_plan
from backend.app.services.lines_before_0062 import levels_of_work
from backend.app.services.reviewed_evidence import MOBILE
from backend.tests.api.test_document_total_sequences import MemoryDriver
from backend.tests.document_total_model import DOC, SETUPS, Meter, items_of
from backend.tests.services.test_line_plan import _entry, _plan


def _named(label: str, *members: str, kind: str = "meter") -> dict[str, Any]:
    return _entry("custom", cl.named_anchor_id("custom", label), label,
                  members=[{"kind": kind, "value": value} for value in members])


BOILERS, OVENS = _named("Boilers", "GM-1", "GM-3"), _named("Ovens", "GM-2", "GM-4")
SPLIT = _plan(stationary__natural_gas=[BOILERS, OVENS])
BOILER_LINE = f"s1:stationary:natural-gas:{BOILERS['anchor_id']}"
OVEN_LINE = f"s1:stationary:natural-gas:{OVENS['anchor_id']}"


def _driver(monkeypatch: pytest.MonkeyPatch, meters: list[Meter], plan: Any = SPLIT) -> MemoryDriver:
    driver = MemoryDriver(monkeypatch)
    driver.engagement = {**driver.engagement, "settings": {"facilities": SETUPS["one"],
                                                           **({line_plan.SETTINGS_KEY: plan} if plan else {})}}
    driver.read_again(items_of(meters))
    return driver


def _lines(driver: MemoryDriver) -> dict[str, float]:
    return {ln["key"]: ln["results"]["total_co2e_t"] for ln in driver.recalculated()["calculation_lines"]
            if ln["results"]["total_co2e_t"]}


def _one_by_one(monkeypatch: pytest.MonkeyPatch, meters: list[Meter], plan: Any = SPLIT) -> dict[str, float]:
    driver = _driver(monkeypatch, meters, plan)
    driver.accept_others(items_of(meters))
    return _lines(driver)


def test_records_the_plan_puts_on_two_lines_are_not_one_total(monkeypatch: pytest.MonkeyPatch) -> None:
    meters = [Meter("GM-1", 100), Meter("GM-2", 50)]
    want = _one_by_one(monkeypatch, meters)
    assert set(want) == {BOILER_LINE, OVEN_LINE} and want[BOILER_LINE] == pytest.approx(2 * want[OVEN_LINE])
    driver = _driver(monkeypatch, meters)
    assert driver.accept()[0] == 200
    got = _lines(driver)
    assert got == pytest.approx({BOILER_LINE: want[BOILER_LINE]})  # the second record waits for its own review
    assert driver.recalculated()["awaiting_review"]
    driver.accept_others(items_of(meters))
    assert _lines(driver) == pytest.approx(want)


@pytest.mark.parametrize("plan", [SPLIT, _plan(stationary__natural_gas=[_named("Boilers", "GM-1", "GM-2")]), None])
def test_records_on_one_line_stay_one_total(monkeypatch: pytest.MonkeyPatch, plan: Any) -> None:
    meters = [Meter("GM-1", 100), Meter("GM-3" if plan is SPLIT else "GM-2", 50)]
    want = _one_by_one(monkeypatch, meters, plan)
    assert len(want) == 1
    driver = _driver(monkeypatch, meters, plan)
    assert driver.show()["record"] and len(driver.recalculated()["awaiting_review"]) == 2
    assert driver.accept()[0] == 200
    assert _lines(driver) == pytest.approx(want)
    assert not driver.recalculated()["awaiting_review"]


def test_a_total_accepted_before_the_split_waits_for_review_again(monkeypatch: pytest.MonkeyPatch) -> None:
    meters = [Meter("GM-1", 100), Meter("GM-2", 50)]
    driver = _driver(monkeypatch, meters, None)
    assert driver.accept()[0] == 200 and _lines(driver) and driver.tree()["to_review"] == 0
    driver.engagement["settings"][line_plan.SETTINGS_KEY] = SPLIT
    assert _lines(driver) == {}  # never moved whole onto one line
    assert driver.tree()["to_review"] > 0 and driver.recalculated()["awaiting_review"]


def test_a_fuel_logs_trucks_in_two_named_lines_are_not_one_total() -> None:
    plan = line_plan.read_plan({line_plan.SETTINGS_KEY: _plan(mobile__diesel_fuel=[
        _named("Vans", "V-1", kind="vehicle"), _named("Trucks", "T-1", kind="vehicle")])})
    placing = dt.Placing(default_emission_factor_reference, plan=plan)

    def log(*vehicles: str) -> str:
        items = [one for index, vehicle in enumerate(vehicles) for one in
                 _log_items(index, vehicle)]
        return dt.shape({"document_id": DOC}, MOBILE, items, [], placing)

    assert log("V-1", "T-1") == dt.SEPARATE
    assert log("V-1", "V-1") == dt.TOTAL
    assert log("X-9", "X-8") == dt.TOTAL  # on neither named line: the same no line


def _log_items(index: int, vehicle: str) -> list[dict[str, Any]]:
    from backend.tests.added_values_support import item

    return [item(name, value, unit, record_index=index) for name, value, unit in (
        ("fuel_type", "diesel", None), ("activity_quantity", 10, "gal"), ("vehicle_or_equipment_id", vehicle, None),
        ("transaction_date", f"2025-03-0{index + 1}", None))]


@pytest.mark.parametrize("seed", range(40))
def test_random_bills_accepted_as_a_record_match_their_values_accepted_one_by_one(
        monkeypatch: pytest.MonkeyPatch, seed: int) -> None:
    pick = random.Random(seed)
    meters = [Meter(f"GM-{n}", pick.choice([10, 50, 100, 250])) for n in pick.sample([1, 2, 3, 4], pick.randint(2, 4))]
    plan = pick.choice([SPLIT, SPLIT, None])
    want = _one_by_one(monkeypatch, meters, plan)
    driver = _driver(monkeypatch, meters, plan)
    assert driver.accept()[0] == 200
    got = _lines(driver)
    for key, value in got.items():  # what counts is right; a line may still wait
        assert value <= want[key] * (1 + 1e-9), (key, meters)
    one_line = plan is None or len({1 if m.key in ("GM-1", "GM-3") else 2 for m in meters}) == 1
    if one_line:
        assert got == pytest.approx(want), meters
    else:
        assert driver.recalculated()["awaiting_review"], meters
        driver.accept_others(items_of(meters))
        assert _lines(driver) == pytest.approx(want), meters


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_total_on_a_named_line_stays_one_total_when_its_document_is_moved(
        monkeypatch: pytest.MonkeyPatch, when: str) -> None:
    meters = [Meter("GM-1", 100), Meter("GM-3", 50)]
    want = _one_by_one(monkeypatch, meters)[BOILER_LINE]
    driver = _driver(monkeypatch, meters)
    move = {"placements": [{"from": BOILER_LINE, "to": OVEN_LINE}]}
    if when == "before":
        driver.payload = {"documentId": DOC, **move}
    assert driver.accept()[0] == 200
    driver.payload = {**driver.payload, "documentId": DOC, **move}
    assert _lines(driver) == pytest.approx({OVEN_LINE: want})
    assert not driver.recalculated()["awaiting_review"]


def test_a_suggestion_leaves_the_fuel_of_an_accepted_total_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """So a run never splits an accepted total: only a person's own change can."""

    driver = _driver(monkeypatch, [Meter("GM-1", 100), Meter("GM-2", 50)], None)
    assert driver.accept()[0] == 200
    document = driver.store.documents[0]
    kept = levels_of_work(driver.engagement["settings"], [], [(
        document, driver.store.results[DOC], driver.decisions(), driver.payload)], default_emission_factor_reference())
    assert "stationary:natural-gas" in kept
