"""PRO-144: what the rule reader makes of a multi-figure document, as the one record a reviewer sees (PRO-124)."""

from __future__ import annotations

import io
from typing import Any

import openpyxl
import pytest

from backend.app.api import document_record as record_api
from backend.app.services import electricity_extractor as elec
from backend.app.services import stationary_combustion_extractor as gas
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.tests.added_values_support import extraction_result
from backend.tests.api.test_document_total_sequences import ENGAGEMENT, EVIDENCE, ORG, MemoryDriver
from backend.tests.document_total_model import DOC
from backend.tests.services.test_meter_tables import HEAD, SITE_A, SITE_B
from backend.tests.services.test_utility_bill_layouts import _output

METERS = ("Lakeside Power\nAccount Number: 550-1200-7710\nService period\t02/01/2025 to 02/28/2025\n"
          "Meter\tPrevious read\tCurrent read\tMultiplier\tkWh used\n"
          "LP-1001\t100\t200\t100\t10,000\nLP-1002\t300\t350\t100\t5,000\nTotal, both meters\t15,000\n"
          "Description\tQuantity\tRate\tAmount\nGeneration service\t15,000 kWh\t$0.05\t$750.00\n"
          "Usage history\nPeriod\tkWh\nDec 2024\t14,100\nJan 2025\t14,500\nFeb 2025\t15,000\n")


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> MemoryDriver:
    driver = MemoryDriver(monkeypatch)
    driver.setup([{"facilityId": "F1", "name": "Alder Works", "accountNumbers": ["550-1200-7710"]},
                  {"facilityId": "F2", "name": "Birch Depot", "accountNumbers": ["8800-34001"]}])
    return driver


def _stored(page: MemoryDriver, extractor: Any, type_id: str, parsed: dict[str, Any]) -> dict[str, Any]:
    """The read's candidates, stored as the document's read, and the record the page is then served."""

    parsed["document_id"] = DOC
    targets = ExtractionTargetService().get_targets_for_canonical_type(type_id)
    items = extractor.extract(parsed, targets, EVIDENCE).candidates
    page.store.results[DOC] = [extraction_result(items, str(ORG), document_id=DOC, evidence_id=EVIDENCE,
                                                 canonical_type_id=type_id)]
    status, body = page.run(record_api.get_record, ENGAGEMENT, DOC, page.user, None)
    assert status == 200, body
    return body


def _workbook() -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Usage 2025"
    for row in (["Harbor Gas Cooperative"], ["Service address", "Alder Works, 40 Kiln Lane, Brookfield, OH 44001"], [],
                ["Billing month", "Period start", "Period end", "CCF used", "Therms per CCF", "Therms billed"]):
        sheet.append(row)
    for month in range(1, 13):
        sheet.append([f"2025-{month:02d}", f"2025-{month:02d}-01", f"2025-{month:02d}-28", 100 * month, 1.05,
                      105 * month])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_two_meters_and_a_history_table_are_one_record_of_this_periods_total(page: MemoryDriver) -> None:
    record = _stored(page, elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, _output(METERS))["record"]
    assert (record["quantity"]["number"], record["quantity"]["unit"]) == (15, "MWh")
    assert (record["period_start"], record["period_end"]) == ("2025-02-01", "2025-02-28")


def test_twelve_months_in_therms_and_ccf_are_one_record_that_counts_one_of_them(page: MemoryDriver, tmp_path: Any) -> None:
    path = tmp_path / "usage.xlsx"
    path.write_bytes(_workbook())
    parsed = ParserService().parse_document(path, document_id=DOC, processing_run_id="R")
    record = _stored(page, gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, parsed)["record"]
    therms = sum(105 * m for m in range(1, 13))
    assert (record["quantity"]["number"], record["quantity"]["unit"]) == (therms / 10, "MMBtu")
    assert (record["quantity_second"]["number"], record["quantity_second"]["unit"]) == (therms / 105 * 100, "ccf")
    assert (record["period_start"], record["period_end"]) == ("2025-01-01", "2025-12-28")
    assert page.accept()[0] == 200
    assert sum(page.lines().values()) == pytest.approx(therms / 10)  # one quantity counted, never both


def test_a_statement_for_two_sites_adds_nothing_up(page: MemoryDriver) -> None:
    body = _stored(page, elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, _output(HEAD + SITE_A + SITE_B))
    assert body["record"]["quantity"]["number"] == 10  # the first meter's own, as PRO-124 shows records on two sites
    assert body["other_records"] == [2, 3]  # reviewed one by one beside it, as before
    assert page.accept()[0] == 200
    assert list(page.accepted_rows().values()) == [[10.0]]
