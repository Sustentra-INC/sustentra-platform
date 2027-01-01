"""An edit of the record takes back every accept of a value the boxes no longer say (open flag 218): values accepted one
at a time before the record's Accept existed, and meters accepted one by one under an accepted total. Fictional data."""

from __future__ import annotations

from typing import Any

import pytest

from backend.tests.api.test_document_total_lines import _driver, _lines
from backend.tests.api.test_document_total_sequences import MemoryDriver
from backend.tests.document_total_model import Meter, items_of


PARTLY = ("activity_quantity", "fuel_type", "service_period_start", "service_period_end")  # not the account


def _total(driver: MemoryDriver) -> float:
    return sum(ln["results"]["total_co2e_t"] or 0 for ln in driver.recalculated()["calculation_lines"])


def _type(driver: MemoryDriver, **quantity: Any) -> None:
    shown = driver.show()
    record = shown["record"]
    record["quantity"] = {**record["quantity"], **quantity}
    assert driver.save(record, shown["version"])[0] == 200
    assert driver.show()["record"]["quantity"]["number"] == quantity["number"]


def _accept(driver: MemoryDriver, items: list[dict[str, Any]], *fields: str) -> None:
    driver.accept_others([one for one in items if one["field_name"] in fields])


@pytest.mark.parametrize("meters", [[Meter("GM-1", 150)], [Meter("GM-1", 100), Meter("GM-2", 50)]])
def test_a_quantity_accepted_value_by_value_stops_counting_when_the_box_is_edited(
        monkeypatch: pytest.MonkeyPatch, meters: list[Meter]) -> None:
    driver = _driver(monkeypatch, meters, None)
    _accept(driver, items_of(meters), *PARTLY)
    before = _total(driver)
    assert before > 0
    _type(driver, number=200)
    assert _total(driver) == 0  # nothing counts until the record is accepted
    assert driver.accept()[0] == 200
    assert _total(driver) == pytest.approx(before * 200 / 150)


def test_meters_accepted_one_by_one_under_a_total_stop_counting_when_the_total_is_edited(
        monkeypatch: pytest.MonkeyPatch) -> None:
    meters = [Meter("GM-1", 100), Meter("GM-2", 50)]
    driver = _driver(monkeypatch, meters, None)
    driver.accept_others(items_of(meters))
    before = _total(driver)
    assert driver.accept()[0] == 200 and _total(driver) == pytest.approx(before)
    _type(driver, number=200)
    assert _total(driver) == 0
    assert driver.accept()[0] == 200
    assert _total(driver) == pytest.approx(before * 200 / 150)


def test_an_edit_of_a_value_nobody_accepted_takes_nothing_back(monkeypatch: pytest.MonkeyPatch) -> None:
    meters = [Meter("GM-1", 150)]
    driver = _driver(monkeypatch, meters, None)
    _accept(driver, items_of(meters), *PARTLY)
    before, written = _total(driver), len(driver.decisions())
    shown = driver.show()
    assert driver.save({**shown["record"], "description": "Boiler room"}, shown["version"])[0] == 200
    assert len(driver.decisions()) == written and _total(driver) == pytest.approx(before)


def test_a_total_accepted_as_200_and_then_described_leaves_no_meter_counting(monkeypatch: pytest.MonkeyPatch) -> None:
    meters = [Meter("GM-1", 100), Meter("GM-2", 50)]
    driver = _driver(monkeypatch, meters, None)
    driver.accept_others(items_of(meters))
    _type(driver, number=200)  # no total yet: the edit takes the meters' quantities back
    assert driver.accept()[0] == 200
    shown = driver.show()
    assert driver.save({**shown["record"], "description": "Both meters"}, shown["version"])[0] == 200
    assert _total(driver) == 0
