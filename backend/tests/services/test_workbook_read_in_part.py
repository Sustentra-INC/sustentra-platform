"""RD-2: a workbook the parser read in part is never shown as read whole.

The pipeline adds the existing "Read in part" warning (``ai_read_in_part``, MVP-237's wording) with what was not
read, and the run is ``partial``, never ``completed``. A workbook read whole runs exactly as before.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

import backend.app.adapters.parsers.excel_parser as excel_parser
from backend.app.services import document_parts as dp
from backend.app.services.halt_text import plain_note
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.services.test_pipeline_orchestration_service import _build_service

BILL = [["Facility Name", "Demo Plant"], ["Fuel Type", "Natural Gas"], ["Total Usage", "28,100 MMBtu"],
        ["Service Period", "10/01/2023 - 10/31/2023"], ["Supplier", "Demo Utility"], ["Account Number", "123456"]]


def _bill_workbook(tmp_path: Path) -> str:
    book = Workbook()
    sheet = book.active
    sheet.title = "Bill"
    for row in BILL:
        sheet.append(row)
    log = book.create_sheet("Log")
    for day in range(1, 31):
        log.append([f"2023-10-{day:02d}", day * 10])
    path = tmp_path / "bill.xlsx"
    book.save(path)
    return str(path)


def _run(service: PipelineOrchestrationService, path: str) -> dict[str, Any]:
    return service.process_local_document(local_file_path=path, engagement_id="ENG-1", persist_run=False,
                                          canonical_type_id_override="CT-S1-FUELQTY")


def test_a_workbook_past_the_cap_is_a_partial_run_with_the_read_in_part_warning(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(excel_parser, "MAX_XLSX_CELLS", 14)  # the bill sheet (12 cells) and 1 row of the log
    result = _run(_build_service(), _bill_workbook(tmp_path))
    run = result["pipeline_run"]
    assert result["parser_output"]["partial"] is True
    assert result["parser_output"]["skipped_counts"] == {"sheets": 0, "rows": 29, "cells": 58}
    assert run["status"] == "partial" and run["parser_status"] == "partial"
    note = ("ai_read_in_part: Read in part: 58 filled cells (29 rows) not read because the workbook is too large "
            "to read whole.")
    assert note in run["warnings"]
    assert plain_note(note) == note  # shown to the reviewer as written


def test_the_same_workbook_under_the_cap_runs_exactly_as_before(tmp_path: Path) -> None:
    result = _run(_build_service(), _bill_workbook(tmp_path))
    run = result["pipeline_run"]
    assert "partial" not in result["parser_output"]
    assert not any(str(w).startswith(dp.READ_IN_PART) for w in run["warnings"])
    assert run["status"] == "completed"


def _output(**extra: Any) -> dict[str, Any]:
    return {"status": "partial", "warnings": [], **extra}


@pytest.mark.parametrize(("output", "expected"), [
    (_output(partial=True, read_counts={"sheets": 1, "rows": 18_750, "cells": 225_000},
             skipped_counts={"sheets": 0, "rows": 131_251, "cells": 1_575_012}),
     "ai_read_in_part: Read in part: 1,575,012 filled cells (131,251 rows) not read because the workbook is too "
     "large to read whole."),
    (_output(partial=True, read_counts={"sheets": 63, "rows": 18_750, "cells": 225_000},
             skipped_counts={"sheets": 937, "rows": 281_250, "cells": 3_375_000}),
     "ai_read_in_part: Read in part: 3,375,000 filled cells (281,250 rows, 937 sheets) not read because the "
     "workbook is too large to read whole."),
    (_output(partial=True, read_counts={"sheets": 1, "rows": 2, "cells": 7}, skipped_counts=None),
     "ai_read_in_part: Read in part: the end of the workbook not read because the workbook is too large to read "
     "whole."),
    # An .xls the parser stopped in (it has its own caps, and no counts).
    (_output(warnings=[{"code": "workbook_truncated", "message": "Reading stopped after 100000 filled cells."}]),
     "ai_read_in_part: Read in part: the end of the workbook not read because the workbook is too large to read "
     "whole."),
])
def test_the_warning_says_what_was_not_read(output: dict[str, Any], expected: str) -> None:
    assert dp.workbook_read_in_part(output) == expected


@pytest.mark.parametrize("output", [
    {"status": "parsed", "warnings": []},
    {"status": "partial", "warnings": [{"code": "empty_page_text", "message": "Page 2 has no text."}]},
    {"status": "parsed"},
    {"status": "parsed", "warnings": None, "partial": False},
])
def test_an_output_read_whole_has_no_warning(output: dict[str, Any]) -> None:
    assert dp.workbook_read_in_part(output) is None
