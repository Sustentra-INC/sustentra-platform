"""A statement that labels its Scope 1 row "Scope 1, direct emissions" has that total read. All text is invented."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.reported_totals import _DIRECT_ROWS, ReportedTotalsExtractor, scope_row


@pytest.mark.parametrize("label", ["Scope 1, direct emissions", "Scope 1 direct emissions", "Scope 1 (direct)",
                                   "Scope 1 - Direct GHG emissions", "SCOPE 1: DIRECT EMISSIONS TOTAL"])
def test_the_word_direct_names_scope_1_only_as_the_fallback(label: str) -> None:
    assert scope_row(label) is None
    token = _DIRECT_ROWS.set(True)
    try:
        assert scope_row(label) == "s1"
    finally:
        _DIRECT_ROWS.reset(token)


@pytest.mark.parametrize("label", ["Scope 2, direct emissions", "Scope 3 direct", "Scope 1 direct reductions",
                                   "Scope 1 indirect emissions", "Direct emissions"])
def test_other_labels_stay_unread(label: str) -> None:
    assert scope_row(label) is None


def test_both_totals_of_a_statement_table(tmp_path: Path) -> None:
    pdf = pymupdf.open()
    page = pdf.new_page()
    lines = [(60, 60, "Orrery Foundry Ltd"), (60, 80, "Reporting year 2023"), (60, 140, "Emissions"), (330, 140, "Metric tons CO2e"),
             (60, 180, "Scope 1 (direct emissions)"), (330, 180, "1,204.5"),
             (60, 215, "Scope 2 (market-based)"), (330, 215, "88.1")]
    for x, y, text in lines:
        page.insert_text((x, y), text)
    path = tmp_path / "statement.pdf"
    pdf.save(path)
    parsed = ParserService().parse_document(path, document_id="DOC-1", processing_run_id="RUN-1")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-GHG-WORKBOOK")
    items = ReportedTotalsExtractor().extract(parsed, targets, "EV-1").candidates
    read = {c["field_name"]: c["normalized_value"] for c in items
            if c["normalized_value"] is not None and c["field_name"] != "reporting_year"}
    assert read == {"scope1_total": 1204.5, "scope2_market_total": 88.1}
