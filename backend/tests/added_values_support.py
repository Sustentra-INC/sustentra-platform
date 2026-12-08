"""Shared fictional fixtures for the B-1 tests (the highlighter's route): a gas bill whose quantity the read did not
find, its read items as the pipeline stores them, and small real files (a PDF, a workbook, a CSV, a text file) to
check a place against. Fictional data only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

EVIDENCE = "EV-HL"
DOCUMENT = "DOC-HL"
RUN = "RUN-HL"


def item(field_name: str, value: Any, unit: str | None, *, record_index: int | None = None, flags: list[str] | None = None,
         document_id: str = DOCUMENT, evidence_id: str = EVIDENCE) -> dict[str, Any]:
    """One candidate of the read, with every key the review screen and the review route need."""

    suffix = "" if record_index is None else f"::r{record_index}"
    return {
        "candidate_id": f"candidate::{evidence_id}::{document_id}::{field_name}{suffix}",
        "evidence_id": evidence_id, "document_id": document_id, "field_name": field_name,
        "display_label": field_name.replace("_", " ").capitalize(), "raw_value": value, "normalized_value": value,
        "unit": unit, "confidence": 0.9 if value is not None else 0.2,
        "source_reference": {"document_id": document_id, "page_number": 1 if value is not None else None},
        "validation_flags": flags if flags is not None else ([] if value is not None else ["field_not_found"]),
        "record_index": record_index,
    }


def gas_bill_items(quantity: Any = None, *, record_index: int | None = None, document_id: str = DOCUMENT,
                   evidence_id: str = EVIDENCE, plant: str = "Kent Cannery") -> list[dict[str, Any]]:
    """A natural gas bill for January 2025 at ``plant``. ``quantity`` None: the read did not find it."""

    def one(name: str, value: Any, unit: str | None = None, flags: list[str] | None = None) -> dict[str, Any]:
        return item(name, value, unit, record_index=record_index, flags=flags, document_id=document_id,
                    evidence_id=evidence_id)

    return [
        one("fuel_type", "natural_gas"),
        one("activity_quantity", quantity, "MMBtu" if quantity is not None else None),
        one("activity_unit", "MMBtu"),
        one("service_period_start", "2025-01-01"),
        one("service_period_end", "2025-01-31"),
        one("facility_name", plant),
    ]


def extraction_result(items: list[dict[str, Any]], org_id: str, *, canonical_type_id: str = "CT-S1-FUELQTY",
                      document_id: str = DOCUMENT, evidence_id: str = EVIDENCE) -> dict[str, Any]:
    return {"document_id": document_id, "evidence_id": evidence_id, "org_id": org_id, "pipeline_run_id": RUN,
            "canonical_type_id": canonical_type_id, "items": items, "created_at": "2026-01-01T00:00:00+00:00"}


def make_pdf(path: Path, pages: int = 2) -> Path:
    import fitz  # PyMuPDF, the app's own PDF library

    pdf = fitz.open()
    for number in range(1, pages + 1):
        page = pdf.new_page()
        page.insert_text((72, 72), f"Fictional gas bill, page {number}")
    pdf.save(path)
    pdf.close()
    return path


def make_workbook(path: Path) -> Path:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Fuel log"
    sheet["A1"] = "Month"
    sheet["B1"] = "MMBtu"
    sheet["A2"] = "January"
    sheet["B2"] = 100
    sheet["A3"] = "February"
    sheet["B3"] = 120
    book.save(path)
    return path


def make_csv(path: Path) -> Path:
    path.write_text("Month,MMBtu\nJanuary,100\nFebruary,120\n", encoding="utf-8")
    return path


def make_text(path: Path) -> Path:
    path.write_text("Fictional gas bill\nTotal usage 100 MMBtu\nService period January 2025\n", encoding="utf-8")
    return path
