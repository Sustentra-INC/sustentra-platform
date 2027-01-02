"""PRO-97 meeting PRO-131 and PRO-134: a bill that prints two quantities, a unit read by its name and a record left open
while the line plan changes, each with a document's records on planned lines. Fictional data only."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import document_record as record_api
from backend.app.services import line_plan
from backend.tests.api.test_document_total_lines import BOILER_LINE, OVEN_LINE, SPLIT, _lines, _named
from backend.tests.api.test_document_total_sequences import MemoryDriver
from backend.tests.api.test_document_total_vehicles import CAR, HEAVY, Trip, _driver as _fleet, _figures, _items, _open
from backend.tests.document_total_model import DOC, SETUPS, Meter, items_of
from backend.tests.services.test_line_plan import _plan

ENGAGEMENT_UNIT = "therm"  # energy, the second quantity's kind: the read's own choice is the first, in ccf


def _driver(monkeypatch: pytest.MonkeyPatch, meters: list[Meter], plan: Any = SPLIT,
            units: dict[str, str] | None = None) -> MemoryDriver:
    driver = MemoryDriver(monkeypatch)
    driver.engagement = {**driver.engagement, "settings": _settings(plan, units)}
    driver.read_again(items_of(meters))
    return driver


def _settings(plan: Any, units: dict[str, str] | None = None) -> dict[str, Any]:
    return {"facilities": SETUPS["one"], **({line_plan.SETTINGS_KEY: plan} if plan else {}),
            **({"recalculation": {"company_units": units}} if units else {})}


def _one_by_one(monkeypatch: pytest.MonkeyPatch, meters: list[Meter], plan: Any = SPLIT,
                units: dict[str, str] | None = None) -> dict[str, float]:
    driver = _driver(monkeypatch, meters, plan, units)
    driver.accept_others(_values(meters))
    return _lines(driver)


def _values(meters: list[Meter]) -> list[dict[str, Any]]:
    """What a person accepts value by value without choosing which quantity counts."""

    return [i for i in items_of(meters) if i["field_name"] != "quantity_basis"]


def _accept(driver: MemoryDriver, version: str) -> tuple[int, Any]:
    body = record_api.AcceptIn(version=version)
    return driver.run(record_api.accept_record, driver.engagement["id"], DOC, driver.request, body, driver.user, {}, None)


def _save(driver: MemoryDriver, shown: dict[str, Any], **changed: Any) -> tuple[int, Any]:
    return driver.save({**shown["record"], "second_in_main": shown["second_in_main"], **changed}, shown["version"])


# two meters, each bill line printing ccf and therms, so the figure says which one counted
TWO = [Meter("GM-1", 100, "ccf", second=990), Meter("GM-2", 50, "ccf", second=490)]


@pytest.mark.parametrize("units", [None, {OVEN_LINE: ENGAGEMENT_UNIT}, {BOILER_LINE: ENGAGEMENT_UNIT},
                                   {BOILER_LINE: ENGAGEMENT_UNIT, OVEN_LINE: ENGAGEMENT_UNIT}])
def test_a_two_quantity_bill_on_two_lines_counts_each_lines_own_quantity(
        monkeypatch: pytest.MonkeyPatch, units: dict[str, str] | None) -> None:
    want = _one_by_one(monkeypatch, TWO, units=units)
    assert set(want) == {BOILER_LINE, OVEN_LINE}
    driver = _driver(monkeypatch, TWO, units=units)
    shown = driver.show()
    in_therms = bool(units and BOILER_LINE in units)
    assert shown["second_in_main"] == in_therms and shown["record"]["quantity"]["number"] == (990 if in_therms else 100)
    status, body = _accept(driver, shown["version"])
    assert status == 200, body
    assert body["record"]["quantity"]["number"] == shown["record"]["quantity"]["number"]
    assert _lines(driver) == pytest.approx({BOILER_LINE: want[BOILER_LINE]})
    driver.accept_others(_values(TWO))
    assert _lines(driver) == pytest.approx(want)


@pytest.mark.parametrize("units", [None, {BOILER_LINE: ENGAGEMENT_UNIT}])
def test_a_two_quantity_bill_on_one_named_line_is_one_total_in_the_lines_unit(
        monkeypatch: pytest.MonkeyPatch, units: dict[str, str] | None) -> None:
    meters = [Meter("GM-1", 100, "ccf", second=990), Meter("GM-3", 50, "ccf", second=490)]
    want = _one_by_one(monkeypatch, meters, units=units)
    driver = _driver(monkeypatch, meters, units=units)
    shown = driver.show()
    assert shown["record"]["quantity"]["number"] == pytest.approx(1480 if units else 150)
    status, body = _accept(driver, shown["version"])
    assert status == 200, body
    assert _lines(driver) == pytest.approx(want) and not driver.recalculated()["awaiting_review"]


def test_the_company_wide_lines_unit_decides_which_quantity_is_in_the_main_box(monkeypatch: pytest.MonkeyPatch) -> None:
    """No plan: the unit the company counts in is kept for the one Company-wide line."""

    line = "s1:stationary:natural-gas:company"
    units = {line: ENGAGEMENT_UNIT}
    want = _one_by_one(monkeypatch, TWO, None, units)
    assert set(want) == {line}
    driver = _driver(monkeypatch, TWO, None, units)
    shown = driver.show()
    assert shown["second_in_main"] is True and shown["record"]["quantity"]["number"] == 1480
    assert _accept(driver, shown["version"])[0] == 200
    assert _lines(driver) == pytest.approx(want)


@pytest.mark.parametrize("unit", ["Therms", "THERM", "therms", "MMBTU"])
def test_a_unit_read_by_its_name_inside_a_total_counts_as_one_by_one(
        monkeypatch: pytest.MonkeyPatch, unit: str) -> None:
    meters = [Meter("GM-1", 1000, unit), Meter("GM-3", 500, unit)]
    want = _one_by_one(monkeypatch, meters)
    assert set(want) == {BOILER_LINE}
    driver = _driver(monkeypatch, meters)
    shown = driver.show()
    assert _accept(driver, shown["version"])[0] == 200
    assert any(d.get("unit_by_name") for d in driver.decisions())
    assert _lines(driver) == pytest.approx(want)


def test_a_unit_typed_on_a_total_counts_by_its_name(monkeypatch: pytest.MonkeyPatch) -> None:
    meters = [Meter("GM-1", 100), Meter("GM-3", 50)]
    want = _one_by_one(monkeypatch, meters)
    driver = _driver(monkeypatch, meters)
    shown = driver.show()
    status, saved = _save(driver, shown, quantity={**shown["record"]["quantity"], "number": 1500, "unit": "Therms"})
    assert status == 200, saved
    assert _accept(driver, saved["version"])[0] == 200
    assert _lines(driver) == pytest.approx(want)


LOG = [Trip(100, HEAVY, 2018, 800), Trip(300, CAR, 2015, 9000), Trip(50, HEAVY, 2020, 300)]


@pytest.mark.parametrize("name, value, unit", [("activity_quantity", 420, "gal"), ("activity_quantity", 420, "Gallons"),
                                               ("distance", 1200, "mi")])
def test_a_fleet_log_with_one_record_edited_counts_as_one_by_one(
        monkeypatch: pytest.MonkeyPatch, name: str, value: float, unit: str) -> None:
    def edit(driver: MemoryDriver) -> None:
        one = next(i for i in _items(LOG) if i["record_index"] == 1 and i["field_name"] == name)
        status, body = driver.decide(one, "edited", value, unit)
        assert status == 200, body

    driver = _fleet(monkeypatch, LOG)
    edit(driver)
    driver.accept_others([i for i in _items(LOG) if not (i["record_index"] == 1 and i["field_name"] == name)])
    want, said = _figures(driver), _open(driver)

    driver = _fleet(monkeypatch, LOG)
    edit(driver)
    shown = driver.show()
    status, body = _accept(driver, shown["version"])
    assert status == 200, body
    got = _figures(driver)
    assert got.keys() == want.keys()
    for gas, figure in want.items():
        assert got[gas] == pytest.approx(figure, rel=1e-9), gas
    assert _open(driver) == said == []


# --- a record left open while the line plan changes -------------------------------------------------------------

def _left_open(monkeypatch: pytest.MonkeyPatch, meters: list[Meter], plan: Any, after: Any,
               units: dict[str, str] | None = None) -> tuple[MemoryDriver, dict[str, Any]]:
    driver = _driver(monkeypatch, meters, plan, units)
    shown = driver.show()
    driver.engagement["settings"] = _settings(after, units)
    return driver, shown


def test_a_plan_that_splits_an_open_total_refuses_its_save_and_accept(monkeypatch: pytest.MonkeyPatch) -> None:
    meters = [Meter("GM-1", 100), Meter("GM-2", 50)]
    driver, shown = _left_open(monkeypatch, meters, None, SPLIT)
    assert shown["record"]["quantity"]["number"] == 150
    for status, body in (_save(driver, shown, description="typed"), _accept(driver, shown["version"])):
        assert status == 409 and body["detail"] == "record_out_of_date", body
    assert driver.decisions() == []


def test_a_plan_that_joins_two_lines_refuses_the_open_records_accept(monkeypatch: pytest.MonkeyPatch) -> None:
    meters = [Meter("GM-1", 100), Meter("GM-2", 50)]
    driver, shown = _left_open(monkeypatch, meters, SPLIT, None)
    assert shown["record"]["quantity"]["number"] == 100
    status, body = _accept(driver, shown["version"])  # the record is now the total of both
    assert status == 409 and body["detail"] == "record_out_of_date", body
    assert driver.decisions() == []


def test_a_plan_that_leaves_the_companys_unit_behind_refuses_the_open_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """The company's unit is kept for a line: on a new line the other quantity is in the main box."""

    meters = [Meter("GM-1", 100, "ccf", second=990), Meter("GM-3", 50, "ccf", second=490)]
    other = _plan(stationary__natural_gas=[_named("Plant", "GM-1", "GM-3")])
    driver, shown = _left_open(monkeypatch, meters, SPLIT, other, units={BOILER_LINE: ENGAGEMENT_UNIT})
    assert shown["second_in_main"] is True
    for status, body in (_save(driver, shown, description="typed"), _accept(driver, shown["version"])):
        assert status == 409 and body["detail"] == "record_out_of_date", body
    assert driver.decisions() == [] and driver.show()["second_in_main"] is False


def test_a_plan_change_that_moves_no_value_leaves_the_open_record_usable(monkeypatch: pytest.MonkeyPatch) -> None:
    meters = [Meter("GM-1", 100), Meter("GM-3", 50)]
    driver, shown = _left_open(monkeypatch, meters, SPLIT, None)
    status, body = _accept(driver, shown["version"])
    assert status == 200 and body["record"]["quantity"]["number"] == 150, body


def test_accept_all_never_overrides_a_quantity_a_person_turned_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """The read's first quantity (100 ccf) is rejected and the 990 therms accepted by hand: Accept all leaves which
    quantity counts open, and the accepted 990 therms stays in the total."""

    meters = [Meter("GM-1", 100, "ccf", second=990)]
    driver = _driver(monkeypatch, meters, plan=None)
    first = next(i for i in items_of(meters) if i["field_name"] == "activity_quantity")
    status, body = driver.decide(first, "rejected", None, None)
    assert status == 200, body
    second = next(i for i in items_of(meters) if i["field_name"] == "alternate_quantity")
    status, body = driver.decide(second, "accepted", None, None)
    assert status == 200, body
    status, body = driver.accept_all()
    assert status == 200, body
    assert _lines(driver) and list(_lines(driver).values()) == list(_one_by_one(monkeypatch, [
        Meter("GM-1", 990, "therms")], plan=None).values())
