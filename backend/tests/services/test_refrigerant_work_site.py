"""A service invoice's work site and service date, not the billed company and the billing date. Invented text."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.refrigerant_extractor import RefrigerantServiceExtractor


def _read(folder: Path, lines: list[str]) -> dict[str, Any]:
    path = folder / "invoice.txt"
    path.write_text("\n".join(lines) + "\n")
    parsed = ParserService().parse_document(path, document_id="DOC-1", processing_run_id="RUN-1")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-REFRSVC")
    outcome = RefrigerantServiceExtractor().extract(parsed, targets, "EV-1")
    return {c["field_name"]: c["normalized_value"] for c in outcome.candidates}


def _invoice(*, heading: str, date_line: str) -> list[str]:
    return ["Northwind Cooling Co", "INVOICE 4410", "Date 30 June 2024", "Bill to", "Orrery Foundry Ltd",
            "9 Mint Street", "", heading, "Cedar Cold Store", "41 Dockside Road", "", date_line, "",
            "Refrigerant: R-134a", "Refrigerant added: 3.5 kg", "Equipment: Chiller 2"]


@pytest.mark.parametrize("heading", ["Work carried out at", "Job site", "Work performed at"])
@pytest.mark.parametrize("date_line", ["Service date 12 June 2024", "Date of service: 12 June 2024",
                                       "Visit date June 12, 2024"])
def test_the_work_site_and_the_work_date(tmp_path: Path, heading: str, date_line: str) -> None:
    values = _read(tmp_path, _invoice(heading=heading, date_line=date_line))
    assert values["facility_name"] == "Cedar Cold Store"
    assert values["service_date"] == "2024-06-12"


def test_a_sentence_about_the_service_date_is_not_a_date(tmp_path: Path) -> None:
    values = _read(tmp_path, _invoice(heading="Job site", date_line="Service date to be confirmed by 12 June 2024"))
    assert values["service_date"] != "2024-06-12"


def _site(tmp_path: Path, *block: str) -> str:
    lines = ["Northwind Cooling Co", "Bill to: Orrery Foundry Ltd", "9 Mint Street", "", *block, "",
             "Refrigerant: R-134a", "Refrigerant added: 3.5 kg"]
    return _read(tmp_path, lines)["facility_name"]


@pytest.mark.parametrize("block", [
    ["Work performed at customer request"],
    ["Job site", "Same as above"],
    ["Job site", "Contact: Jo Reyes", "Jo Reyes"],
    ["Job site: same as above"],
])
def test_a_sentence_a_contact_or_a_pointer_is_not_a_site(tmp_path: Path, block: list[str]) -> None:
    assert _site(tmp_path, *block) in ("Orrery Foundry Ltd", None)  # the billed company, as before, or nothing


def test_a_site_on_the_labels_line_after_a_colon(tmp_path: Path) -> None:
    assert _site(tmp_path, "Job site: Cedar Cold Store") == "Cedar Cold Store"
