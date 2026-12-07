"""C-1: the definition of "partly read" holds for what the real producers write, not for a list of codes typed in a test.
Each case drives the code that stops a read (an AI read, the pipeline's page and scan handling, a workbook cut) and asks
``partly_read`` about the run warnings that code produced. The cases that are NOT partly read are driven the same way.

Known limits (a cut the parser makes that never reaches a run's warnings): an old Word file's ``document_truncated``, an
email's ``email_truncated`` / ``body_truncated`` (about 1 M characters). Left alone on purpose, listed in the contract."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.services import ai_read_progress as arp
from backend.app.services import partly_read
from backend.app.repositories.ai_read_repository import InMemoryAiReadRepository
from backend.tests.services.test_ai_extraction import FakeClaude, assist, candidate, read as ai_read
from backend.tests.services.test_ai_record_fill import (
    BILL_TARGETS,
    _csv_log,
    _passes,
    fuel_log,
    quantity_reading,
    run as fill_run,
)
from backend.tests.services.test_ai_routing import FakeLedger, LETTER, parsed, pipeline, read, router, said


def partly(warnings: list[str]) -> bool:
    return partly_read.is_partly_read({"pipeline_run_id": "R", "warnings": warnings})


# --- AI reads -------------------------------------------------------------------------------------------------------
def test_the_200_line_cut_of_a_long_record_is_partly_read() -> None:
    parser_output, items = _csv_log(3000)
    outcome, _ = fill_run(FakeClaude([]), parser_output, items, targets=BILL_TARGETS)
    assert outcome.warnings and partly(outcome.warnings)
    (cut,) = [w for w in outcome.warnings if "the record is longer than the lines" in w]
    assert partly_read.reasons_of({"warnings": [cut]})[0].startswith("Read in part:") and "record 1" in cut


def test_a_whole_read_of_a_short_record_is_not_partly_read() -> None:
    parser_output, items = fuel_log()
    outcome, _ = fill_run(FakeClaude([quantity_reading(parser_output, r) for r in (3, 7, 11)]), parser_output, items)
    assert not partly(outcome.warnings)


def test_the_spend_limit_reached_before_the_first_call_is_partly_read_on_the_single_record_path() -> None:
    claude = FakeClaude([ai_read("account_number", "5521-8890", "Account Number 5521-8890", "L2")])
    outcome, ledger = assist(claude, [candidate("account_number")], ledger=FakeLedger(spent=1_000_000))
    assert claude.calls == [] and partly(outcome.warnings)
    assert not any(w.startswith("ai_cap_reached") for w in outcome.warnings)        # that code stays type routing's


def test_the_spend_limit_reached_before_the_first_call_is_partly_read_on_the_multi_record_path() -> None:
    parser_output, items = fuel_log()
    outcome, _ = fill_run(FakeClaude([]), parser_output, items, ledger=FakeLedger(spent=1_000_000))
    assert partly(outcome.warnings) and not any(w.startswith("ai_cap_reached") for w in outcome.warnings)


def test_the_spend_limit_reached_before_the_first_call_of_a_saved_read_is_partly_read() -> None:
    parser_output, items = fuel_log(50, empty_quantity=tuple(range(1, 51)))
    store, claude = InMemoryAiReadRepository(), FakeClaude([])
    outcome = _passes(store, claude, parser_output, items, calls_per_pass=None, ledger=FakeLedger(spent=1_000_000), cap=1.0)
    assert claude.calls == [] and partly(outcome.warnings)
    assert store.get("RUN-1", arp.EXTRACTION).stop_reason == "limit"


def test_the_limit_mid_file_a_failed_call_and_a_slow_read_are_partly_read() -> None:
    parser_output, items = fuel_log(50, empty_quantity=tuple(range(1, 51)))
    mid = _passes(InMemoryAiReadRepository(), FakeClaude([quantity_reading(parser_output, r) for r in range(1, 51)]),
                  parser_output, items, calls_per_pass=None, ledger=FakeLedger(spent=994_000), cap=1.0)
    assert partly(mid.warnings)
    parser_output, items = fuel_log(30, empty_quantity=tuple(range(1, 31)))
    failed, _ = fill_run(FakeClaude([quantity_reading(parser_output, r) for r in range(1, 31)], fail_at=1), parser_output, items)
    assert partly(failed.warnings)


def test_a_type_routing_stopped_by_the_limit_is_not_partly_read(tmp_path: Path) -> None:
    routing, _ = router(FakeClaude(said("none", "", "")), FakeLedger(spent=1_000_000))
    run = read(pipeline(routing), tmp_path)
    assert any(w.startswith("ai_cap_reached") for w in run["warnings"])            # nothing of the document was left unread
    assert not partly_read.is_partly_read(run)


# --- the pipeline's own page and scan handling ---------------------------------------------------------------------------
def _run_with(tmp_path: Path, **kw: Any) -> dict[str, Any]:
    routing, _ = router(FakeClaude(said("none", "", "")))
    return read(pipeline(routing), tmp_path, **kw)


def _scan_warning(code: str, message: str) -> dict[str, Any]:
    return {**parsed(LETTER), "warnings": [{"code": code, "severity": "warning", "message": message}]}


@pytest.mark.parametrize("code,message", [
    ("ocr_page_limit", "Pages 60-62 are scans and were not read: only the first 50 scanned pages of a document are read."),
    ("scan_page_unread", "Page 2 is a scan with some typed text on it; the scan was not read because OCR is off."),
    ("scan_cap_reached", "Pages 2, 4 are scans and were not read because this month's limit is reached."),
    ("scan_limit_unchecked", "Pages 2, 4 are scans and were not read because the scan limit could not be checked."),
])
def test_scans_the_parser_did_not_read_make_the_run_partly_read(tmp_path: Path, code: str, message: str) -> None:
    run = _run_with(tmp_path, prebuilt_parser_output=_scan_warning(code, message))
    assert run["status"] == "partial" and partly_read.is_partly_read(run)


def test_an_image_whose_scan_limit_could_not_be_checked_is_partly_read(tmp_path: Path) -> None:
    """``scan_limit_unchecked`` means the scan was refused, not read ("It will be retried"): its pages may be unread."""

    output = {**parsed(LETTER), "warnings": [{"code": "scan_limit_unchecked", "severity": "warning",
                                              "message": "The scan limit could not be checked."}]}
    assert partly_read.is_partly_read(_run_with(tmp_path, prebuilt_parser_output=output))


def test_pages_no_chunk_could_read_make_the_run_partly_read(tmp_path: Path) -> None:
    run = _run_with(tmp_path, prebuilt_parser_output=parsed(LETTER), unread_pages=[(1, 2)])
    assert partly_read.is_partly_read(run) and any(w.startswith("pages_unread:") for w in run["warnings"])


def test_a_workbook_cut_at_its_size_limit_makes_the_run_partly_read(tmp_path: Path) -> None:
    output = {**parsed(LETTER), "partial": True, "skipped_counts": {"cells": 1200, "rows": 300, "sheets": 0},
              "warnings": [{"code": "workbook_truncated", "severity": "warning",
                            "message": "Reading stopped after row 50000 of sheet 'Data'."}]}
    run = _run_with(tmp_path, prebuilt_parser_output=output)
    assert partly_read.is_partly_read(run) and run["status"] == "partial"


def test_a_document_read_whole_is_not_partly_read(tmp_path: Path) -> None:
    assert not partly_read.is_partly_read(_run_with(tmp_path, prebuilt_parser_output=parsed(LETTER)))


# --- a file split into parts ---------------------------------------------------------------------------------------------
def test_a_part_of_a_file_with_pages_past_the_part_limit_is_partly_read() -> None:
    document = {"document_id": "P1", "parent_document_id": "P", partly_read.NOT_ADDED_KEY: "pages 130-140, page 150"}
    whole = {"pipeline_run_id": "R", "warnings": []}
    assert partly_read.is_partly_read(whole, document) and not partly_read.is_partly_read(whole, {"document_id": "P2"})
    (reason,) = partly_read.reasons_of(whole, document)
    assert reason == ("Read in part: pages 130-140, page 150 not read because the file held more documents than are "
                      "added as parts.")
    assert partly_read.blocks(whole, None, document) and not partly_read.blocks(
        whole, {partly_read.DECISION_KEY: {"pipeline_run_id": "R"}}, document)


def test_the_split_marks_every_part_when_pages_are_left_out() -> None:
    from backend.app.services import document_split as split
    from backend.app.services.document_processing_service import DocumentProcessingService

    seen: list[tuple[str, str]] = []

    class Uploads:
        def list_children(self, parent: str) -> list[dict[str, str]]:
            return [{"document_id": "C1"}, {"document_id": "C2"}]

        def mark_pages_not_added(self, document_id: str, pages: str) -> None:
            seen.append((document_id, pages))

    service = DocumentProcessingService.__new__(DocumentProcessingService)
    service._uploads = Uploads()  # type: ignore[attr-defined]
    service._mark_parts_partly_read({"document_id": "P"}, ", ".join(
        split.pages_text(s.first, s.last) for s in (split.Segment("T", 200, 205, split.EVIDENCE),)))
    assert seen == [("C1", "pages 200-205"), ("C2", "pages 200-205")]
