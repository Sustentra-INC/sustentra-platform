"""PRO-161: a bill in thousands of kWh ("1,250" under "'000 kWh") is stored as 1,250 MWh with "kWh" as the unit's word,
so the server sends no printed unit (1,250 kWh is not 1,250 MWh) and the card corrects it in MWh. The real reader, the
real review route and the recalculation's Step 1. Fictional data only."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import electricity_extractor as electricity
from backend.app.services.printed_values import with_printed_units
from backend.tests.added_values_support import EVIDENCE
from backend.tests.api.test_as_printed_figures import POWER, store
from backend.tests.api.test_document_total_sequences import MemoryDriver
from backend.tests.document_total_model import DOC, KENT
from backend.tests.services.test_electricity_reader_gaps import HEAD, TARGETS, text_bill

BILLS = {
    "column heading": "Meter\tPeriod\t'000 kWh\nM-1\tJan\t1,250\n",
    "unit column": "Meter\tUsage\tUnit\nM-1\t1,250\t'000 kWh\n",
    "note": "All usage in thousands of kWh\nMeter\tPeriod\tUsage (kWh)\nM-1\tJan\t1,250\n",
}


def step_1(page: MemoryDriver) -> list[tuple[float, str]]:
    return [(line["step1"]["total"]["quantity"], line["step1"]["total"]["unit"])
            for line in page.recalculated()["calculation_lines"] if line["step1"]["rows"]]


@pytest.mark.parametrize("text", BILLS.values(), ids=BILLS.keys())
def test_a_figure_in_thousands_is_corrected_in_mwh(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    page = MemoryDriver(monkeypatch)
    page.setup([{"facilityId": "F1", "name": KENT, "egridSubregion": "NWPP"}])
    parsed: dict[str, Any] = {**text_bill(f"Facility: {KENT}\n" + HEAD + text), "document_id": DOC}
    items = electricity.ElectricityExtractor().extract(parsed, TARGETS, EVIDENCE).candidates
    store(page, items, POWER)
    quantity = next(i for i in with_printed_units(items) if i["field_name"] == "activity_quantity")
    assert (quantity["raw_value"], quantity["normalized_value"], quantity["unit"]) == ("1,250", 1250.0, "MWh")
    assert "printed_unit" not in quantity  # so the card opens, and saves, the stored figure and unit
    page.accept_others([i for i in items if i is not items[0] and i["field_name"] != "activity_quantity"
                        and i["normalized_value"] is not None])
    status, answer = page.decide(next(i for i in items if i["field_name"] == "activity_quantity"), "edited", "1300",
                                 "MWh")
    assert status == 200, answer
    assert step_1(page) == [(1300.0, "MWh")]
