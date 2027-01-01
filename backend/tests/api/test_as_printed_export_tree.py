"""Open flag 180: the export and the line's history show the figure and unit the document prints, as the record does.
The stored figures and every total are as they were. Fictional data only."""

from __future__ import annotations

import pytest

from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.app.services.workpaper_export_service import _source_rows, _value_rows
from backend.tests.api.test_as_printed_figures import FUEL, KENT, MONTHS, read, store
from backend.tests.api.test_document_total_sequences import MemoryDriver
from backend.tests.document_total_model import DOC


def everything(monkeypatch: pytest.MonkeyPatch) -> tuple[dict, dict, dict]:
    driver = MemoryDriver(monkeypatch)
    driver.setup([{"facilityId": "F1", "name": KENT, "egridSubregion": "NWPP", "address": "1 Mill Road, Kent, WA 98032"}])
    store(driver, read(FUEL, "therm", MONTHS[:1]), FUEL)
    assert driver.accept()[0] == 200
    service = EngagementRecalculationService(driver.store, driver.store, driver.store)
    decisions = {DOC: driver.payload}
    recalculation = service.recalculate(driver.engagement, lambda r: True, decisions, with_traces=True)
    register = service.evidence_register(driver.engagement["id"], lambda r: True)
    tree = EvidenceTreeService(driver.store, driver.store, driver.store)
    line = recalculation["calculation_lines"][0]["key"]
    schedule = tree.schedule(driver.engagement, lambda r: True, line, decisions)
    assert schedule is not None
    [doc] = tree.load(driver.engagement, lambda r: True, decisions).docs
    history = [h for record in doc.records for h in tree._decision_entries(doc, record, str)]  # noqa: SLF001
    return recalculation, register, history


def test_the_export_and_the_schedule_say_what_the_document_prints(monkeypatch: pytest.MonkeyPatch) -> None:
    recalculation, register, history = everything(monkeypatch)
    [source] = [r for r in _source_rows(recalculation, register) if r[4] is not None]
    assert source[4:7] == [1284.0, "therms", 1284.0]
    value = next(r for r in _value_rows(register) if r[2] and "quantity" in str(r[2]).lower())
    assert (value[3], value[4], value[6], value[7]) == (1284.0, "therms", 1284.0, "therms")
    [said] = [h for h in history if "quantity" in h["field"].lower()]  # the schedule folds a bulk Accept into one line
    assert (said["value"], said["unit"]) == ("1,284.0", "therms")
    assert recalculation["calculation_lines"][0]["step1"]["total"]["unit"] == "MMBtu"  # nothing stored or worked moved
