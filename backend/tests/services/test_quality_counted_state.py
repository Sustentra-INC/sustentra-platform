"""The data quality checks say a bill is counted in full only when it contributed to a total (``detail.counted``)."""

from __future__ import annotations

from backend.app.services import calculation_lines as cl
from backend.tests.services.test_calculation_lines import GAS_STL, _gas
from backend.tests.services.test_unassigned_not_counted import _run, _store, _total


def _found(result: dict, check: str) -> list[dict]:
    return [c for c in result["quality_checks"] if c["check"] == check]


def test_an_accepted_bill_on_a_line_outside_the_period_is_not_counted() -> None:
    old = _gas(300, "2023-02-01", "2023-02-28", plant="St Louis Plant")
    result = _run(_store(("GAS-KC", [_gas(30000, "2025-01-01", "2025-01-31")]), ("OLD-STL", [old])))
    [found] = _found(result, "Q-005")
    assert found["detail"]["counted"] == "not_counted" and found["detail"]["not_counted_reason"] == "outside_period"
    assert "so it is not counted, although it was accepted" in found["message"]


def test_an_accepted_bill_on_no_line_is_not_said_to_be_counted() -> None:
    elsewhere = {"plant": "Somewhere Else Ltd"}
    undated = {**_gas(77, **elsewhere), "service_period_start": (None, None), "service_period_end": (None, None)}
    result = _run(_store(("GAS-KC", [_gas(30000, "2025-01-01", "2025-01-31")]),
                         ("OLD-ELSEWHERE", [_gas(200, "2023-02-01", "2023-02-28", plant="Somewhere Else Ltd")]),
                         ("NODATE-ELSEWHERE", [undated])))
    [outside] = _found(result, "Q-005")
    [missing] = _found(result, "N-003")
    assert outside["detail"]["records_outside"] == 1 and outside["detail"]["first_date"] == "2023-02-01"
    assert outside["detail"]["last_date"] == "2023-02-28"
    for found in (outside, missing):
        assert found["detail"] == {"counted": "not_counted", "not_counted_reason": "off_line", **{
            k: v for k, v in found["detail"].items()
            if k.startswith("days_") or k in ("records_outside", "first_date", "last_date")}}
        assert "counted in full" not in found["message"]
        assert "It is accepted but not counted: it is not on a calculation line." in found["message"]


def test_a_bill_moved_off_its_line_is_not_said_to_be_counted() -> None:
    store = _store(("GAS-KC", [_gas(30000, "2025-01-01", "2025-01-31")]),
                   ("GAS-STL", [_gas(500, "2024-12-15", "2025-01-14", plant="St Louis Plant")]))
    base = _total(_run(store))
    [counted] = _found(_run(store), "Q-005")
    assert counted["detail"]["counted"] == "in_full"
    moved = _run(store, {"GAS-STL": {"placements": [{"from": GAS_STL, "to": cl.BLOCK_UNASSIGNED}]}})
    [found] = _found(moved, "Q-005")
    assert found["detail"]["counted"] == "not_counted" and found["detail"]["not_counted_reason"] == "off_line"
    assert _total(moved) < base  # the totals follow the placement, as before: only the wording changed
