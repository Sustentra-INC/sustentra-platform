"""PRO-176: one printed date opens as Date, a printed one-day range stays a Period. Fictional data only."""

from __future__ import annotations

from typing import Any

from backend.app.services import document_record as rec
from backend.app.services import stationary_combustion_extractor as gas
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.tests.added_values_support import item
from backend.tests.services.test_utility_bill_layouts import _output


def _dated(start_line: str, end_line: str | None = None, *, places: tuple[int, int] = (3, 3)) -> list[dict[str, Any]]:
    out = []
    for name, line, place in (("service_period_start", start_line, places[0]),
                              ("service_period_end", end_line or start_line, places[1])):
        one = item(name, "2025-03-07", None)
        one["raw_value"] = "03/07/2025"
        one["source_reference"] = {"page_number": 1, "cell_or_range": f"line {place}", "text_snippet": line}
        out.append(one)
    return out


def _record(items: list[dict[str, Any]]) -> dict[str, Any]:
    return rec.derived(rec.STATIONARY, items, [])


def test_one_printed_date_is_a_date_with_its_place() -> None:
    record = _record(_dated("Delivery date 03/07/2025"))
    assert (record["date_kind"], record["date"]) == ("date", "2025-03-07")
    assert record["period_start"] is None and record["period_end"] is None
    assert record["date_location"] == {"kind": "cell", "sheet": None, "cell": "line 3"}


def test_a_printed_one_day_range_stays_a_period() -> None:
    for items in (_dated("Service period 03/07/2025 - 03/07/2025"),
                  _dated("Start 03/07/2025", "End 03/07/2025", places=(3, 4))):
        record = _record(items)
        assert (record["date_kind"], record["period_start"], record["period_end"]) == ("period", "2025-03-07", "2025-03-07")


def test_a_page_alone_or_a_delivery_range_is_not_one_printed_date() -> None:
    page_only = _dated("Delivery date 03/07/2025")
    for one in page_only:
        one["source_reference"] = {"page_number": 1}
    for items in (page_only, _dated("Delivery date 03/07/2025 - 03/07/2025")):
        assert _record(items)["date_kind"] == "period"


def test_the_date_is_kept_on_both_ends_of_a_one_date_read_only() -> None:
    record = _record(_dated("Delivery date 03/07/2025"))
    names = [n for n, *_ in rec.decision_values(rec.STATIONARY, record, one_date=True)]
    assert {"service_period_start", "service_period_end"} <= set(names)
    assert "service_period_end" not in [n for n, *_ in rec.decision_values(rec.STATIONARY, record)]


def test_a_date_and_the_same_one_day_period_are_no_change() -> None:
    now = _record(_dated("Delivery date 03/07/2025"))
    before = {**now, "date_kind": "period", "period_start": "2025-03-07", "period_end": "2025-03-07", "date": None}
    assert rec.differences(before, now) == [] and rec.differences(now, before) == []
    assert "date" in rec.differences({**before, "period_end": "2025-03-08"}, now)


def test_the_rules_read_of_a_delivery_ticket_opens_as_a_date() -> None:
    parsed = _output("Harbor Propane Co\nDelivery ticket 5521\nDelivery date: 03/07/2025\nProduct: Propane\n"
                     "Gallons delivered: 412\n")
    parsed["document_id"] = "DOC-HL"
    targets = ExtractionTargetService().get_targets_for_canonical_type(gas.CANONICAL_TYPE_ID)
    items = gas.StationaryCombustionExtractor().extract(parsed, targets, "EV-HL").candidates
    record = _record(items)
    assert (record["date_kind"], record["date"]) == ("date", "2025-03-07")
