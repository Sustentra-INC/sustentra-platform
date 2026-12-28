"""PRO-97 with PRO-124, Claire 24 Dec: a fuel log accepted as the document's record holds its total, and CH4 and N2O
still take vehicle type and model year from each accepted record. Fictional data only."""

from __future__ import annotations

import random
from typing import Any, NamedTuple

import pytest

from backend.app.api import document_record as record_api
from backend.tests.added_values_support import extraction_result, item
from backend.tests.api.test_document_total_sequences import ORG, MemoryDriver
from backend.tests.document_total_model import DOC, SETUPS

HEAVY, CAR, GEAR = "Medium- and Heavy-Duty Vehicles", "Passenger Cars", "Industrial/Commercial Equipment"


class Trip(NamedTuple):
    gallons: float
    vehicle: str | None = HEAVY
    year: int | None = 2018
    miles: float | None = 1000


def _items(trips: list[Trip]) -> list[dict[str, Any]]:
    out = []
    for index, trip in enumerate(trips):
        for name, value, unit in (
                ("fuel_type", "diesel", None), ("activity_quantity", trip.gallons, "gal"), ("activity_unit", "gal", None),
                ("transaction_date", f"2025-03-{index + 1:02d}", None), ("facility_name", SETUPS["one"][0]["name"], None),
                ("vehicle_type", trip.vehicle, None), ("model_year", trip.year, None), ("distance", trip.miles, "mi")):
            if value is not None:
                out.append(item(name, value, unit, record_index=index, document_id=DOC))
    return out


def _driver(monkeypatch: pytest.MonkeyPatch, trips: list[Trip]) -> MemoryDriver:
    driver = MemoryDriver(monkeypatch)
    driver.engagement = {**driver.engagement, "settings": {"facilities": SETUPS["one"]}}
    driver.store.results[DOC] = [extraction_result(_items(trips), str(ORG), canonical_type_id="CT-S1-MOBFUEL",
                                                   document_id=DOC)]
    return driver


def _figures(driver: MemoryDriver) -> dict[str, Any]:
    result = driver.recalculated()
    category = result["categories"]["mobile_combustion"]
    assert category is not None, result["needs_input"]
    return {**category["total_mass_t"], "co2e": category["total_co2e"]}


def _open(driver: MemoryDriver) -> list[str]:
    return [i["message"] for i in driver.recalculated()["needs_input"] if i["kind"] == "vehicle_data"]


def _one_by_one(monkeypatch: pytest.MonkeyPatch, trips: list[Trip]) -> tuple[dict[str, Any], list[str]]:
    driver = _driver(monkeypatch, trips)
    driver.accept_others(_items(trips))
    return _figures(driver), _open(driver)


def _as_record(monkeypatch: pytest.MonkeyPatch, trips: list[Trip]) -> MemoryDriver:
    driver = _driver(monkeypatch, trips)
    status, body = driver.accept()
    assert status == 200, body
    return driver


def _same(got: dict[str, Any], want: dict[str, Any]) -> None:
    assert got.keys() == want.keys()
    for name, value in want.items():
        assert got[name] == (None if value is None else pytest.approx(value, rel=1e-9)), name


MIXED = [Trip(100, HEAVY, 2018, 800), Trip(300, CAR, 2015, 9000), Trip(50, GEAR, None, None)]


def test_a_mixed_log_accepted_as_its_record_matches_its_values_accepted_one_by_one(
        monkeypatch: pytest.MonkeyPatch) -> None:
    want, said = _one_by_one(monkeypatch, MIXED)
    driver = _as_record(monkeypatch, MIXED)
    _same(_figures(driver), want)
    assert want["CH4"] > 0 and _open(driver) == said == []


@pytest.mark.parametrize("lacking", [Trip(70, None, 2018, 500), Trip(70, HEAVY, None, 500)])
def test_a_record_without_a_type_or_year_is_named_as_one_by_one(
        monkeypatch: pytest.MonkeyPatch, lacking: Trip) -> None:
    trips = [Trip(100, HEAVY, 2018, 800), Trip(300, CAR, 2015, 9000), lacking]
    want, said = _one_by_one(monkeypatch, trips)
    driver = _as_record(monkeypatch, trips)
    _same(_figures(driver), want)
    assert _open(driver) == said and len(said) == 1 and "(record 2)" in said[0]


def _changed(monkeypatch: pytest.MonkeyPatch, trips: list[Trip], **change: Any) -> MemoryDriver:
    """The reviewer changes the record, saves and accepts it."""

    driver = _driver(monkeypatch, trips)
    shown = driver.show()
    record = {k: v for k, v in shown["record"].items() if k in record_api.RecordIn.model_fields and k != "version"}
    for name, value in change.items():
        if name == "quantity":
            record["quantity"] = {**record["quantity"], "number": value}
        else:
            record["other_values"] = [*[o for o in record["other_values"] if o["type"] != name],
                                      {"type": name, "value": value}]
    status, body = driver.save(record, shown["version"])
    assert status == 200, body
    status, body = driver.accept()
    assert status == 200, body
    return driver


def test_a_changed_total_has_no_ch4_and_n2o_and_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    driver = _changed(monkeypatch, MIXED, quantity=500)
    got = _figures(driver)
    assert got["CH4"] is None and got["N2O"] is None and got["CO2"] > 0
    [message] = _open(driver)
    assert message.startswith("Diesel Fuel: 1 record has no CH₄ or N₂O in the total.")
    assert "no longer equals its records" in message and "Add to each" not in message and "vehicle type" not in message


def test_a_type_the_reviewer_typed_on_the_record_applies_to_the_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    trips = [Trip(100, HEAVY, 2018, 800), Trip(300, CAR, 2018, 900)]
    all_heavy, _ = _one_by_one(monkeypatch, [t._replace(vehicle=HEAVY) for t in trips])
    driver = _changed(monkeypatch, trips, vehicle_type=HEAVY)
    _same(_figures(driver), all_heavy)
    assert not _open(driver)


@pytest.mark.parametrize("seed", range(60))
def test_random_logs_accepted_as_a_record_match_their_values_accepted_one_by_one(
        monkeypatch: pytest.MonkeyPatch, seed: int) -> None:
    pick = random.Random(seed)
    trips = [Trip(pick.choice([10, 75, 300]), pick.choice([HEAVY, CAR, GEAR, None]), pick.choice([2015, 2018, None]),
                  pick.choice([200, 5000, None])) for _ in range(pick.randint(2, 5))]
    want, said = _one_by_one(monkeypatch, trips)
    driver = _as_record(monkeypatch, trips)
    _same(_figures(driver), want)
    assert _open(driver) == said, trips
