"""RD-1 through the pipeline: a pass that leaves Sustentra's AI still reading a long document is marked so the reader
queues the run again; the facility read waits for the values; every part is paid once across the passes. Fakes only."""

from __future__ import annotations

import time
import uuid
from typing import Any

from backend.app.repositories.ai_read_repository import InMemoryAiReadRepository
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.services import document_parts as dp
from backend.app.services.ai_extraction import AiExtraction
from backend.app.services.ai_routing import RoutingResult
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.services.test_ai_extraction import TYPE, candidate, result, settings
from backend.tests.services.test_pipeline_orchestration_service import (
    FakeClassificationService,
    FakeExtractionService,
    FakeParserService,
    _write_temp_text_file,
)
from backend.tests.services.test_resume_long_reads import LINES, ORG, Scripted, answer
from backend.tests.services.test_whole_document_reads import Ledger, _Targets, parsed


class _QueuedRouting:
    shadow = False
    settings = settings()  # queued: the background reader

    def suggest(self, *args: Any, **kwargs: Any) -> RoutingResult:
        return RoutingResult("off")


class _CountingFacility:
    def __init__(self) -> None:
        self.calls = 0

    def suggest(self, **kwargs: Any) -> None:
        self.calls += 1
        return None


def _pass(tmp_path: Any, store: Any, facility: _CountingFacility, ledger: Ledger, runs: Any, parts: int
          ) -> dict[str, Any]:
    claude = Scripted(answer)

    def clock() -> float:
        return time.monotonic() + (0.0 if len(claude.calls) < parts else 10_000.0)

    extraction = AiExtraction(settings=settings(ai_window_pages=5, ai_monthly_cap_usd=1.0),
                              client_factory=lambda s: claude, ledger=ledger, clock=clock)
    service = PipelineOrchestrationService(
        parser_service=FakeParserService(parsed(LINES)),
        classification_service=FakeClassificationService({"status": "classified", "primary_canonical_type_id": TYPE,
                                                          "candidate_matches": [], "confidence": 0.9,
                                                          "threshold": 0.5}),
        target_service=_Targets(), extraction_service=FakeExtractionService(result(candidate("activity_quantity"))),
        pipeline_repository=runs, clock=lambda: "2026-01-01T00:00:00+00:00",
        id_factory=lambda prefix, seed: f"{prefix}::{seed}::{uuid.uuid4().hex[:6]}", ai_extraction=extraction,
        ai_routing=_QueuedRouting(), ai_facility=facility, ai_progress_store=store)
    return service.process_local_document(local_file_path=_write_temp_text_file(tmp_path), engagement_id="ENG-1",
                                          org_id=ORG, document_id="DOC-1", processing_run_id="RUN-1",
                                          persist_run=True)


def _values(done: dict[str, Any]) -> list[Any]:
    return [i["normalized_value"] for i in done["extraction_result"]["items"] if i["field_name"] == "activity_quantity"]


def test_a_pass_that_left_the_ai_reading_is_marked_and_the_facility_read_waits(tmp_path: Any) -> None:
    runs, ledger = InMemoryPipelineRunRepository(), Ledger()
    store, facility = InMemoryAiReadRepository(), _CountingFacility()
    first = _pass(tmp_path, store, facility, ledger, runs, parts=2)
    assert first["ai_reading"] is True and first["pipeline_run"]["status"] == "partial"
    assert any(w.startswith(dp.READING) for w in first["pipeline_run"]["warnings"])
    assert not any(w.startswith(dp.READ_IN_PART) for w in first["pipeline_run"]["warnings"])  # not an ending
    assert facility.calls == 0  # the facility read waits for the values to be read
    assert _values(first) == [48200]  # what was read so far is already a suggestion

    last = first
    for _ in range(5):
        last = _pass(tmp_path, store, facility, ledger, runs, parts=2)
        if not last.get("ai_reading"):
            break
    assert "ai_reading" not in last and last["pipeline_run"]["status"] == "completed"
    assert not any(w.startswith((dp.READING, dp.READ_IN_PART)) for w in last["pipeline_run"]["warnings"])
    assert facility.calls == 1
    assert _values(last) == [48200, 51000]
    assert len(ledger.rows) == 6  # every part paid once, across all the passes
    assert {r["processing_run_id"] for r in runs.list_all()} == {"RUN-1"}


def test_with_no_progress_store_the_pipeline_reads_in_one_pass_as_before(tmp_path: Any) -> None:
    runs, ledger = InMemoryPipelineRunRepository(), Ledger()
    done = _pass(tmp_path, None, _CountingFacility(), ledger, runs, parts=2)
    assert "ai_reading" not in done and done["pipeline_run"]["status"] == "partial"
    assert any(w.startswith(dp.READ_IN_PART) for w in done["pipeline_run"]["warnings"])  # honest, and final
