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


def _pass(tmp_path: Any, store: Any, facility: _CountingFacility, ledger: Ledger, runs: Any, parts: int,
          resume: bool = True, routing: Any = None, status: str = "classified") -> dict[str, Any]:
    claude = Scripted(answer)

    def clock() -> float:
        return time.monotonic() + (0.0 if len(claude.calls) < parts else 10_000.0)

    extraction = AiExtraction(settings=settings(ai_window_pages=5, ai_monthly_cap_usd=1.0),
                              client_factory=lambda s: claude, ledger=ledger, clock=clock)
    service = PipelineOrchestrationService(
        parser_service=FakeParserService(parsed(LINES)),
        classification_service=FakeClassificationService({"status": status, "primary_canonical_type_id": TYPE if status == "classified" else None,
                                                          "candidate_matches": [], "confidence": 0.9,
                                                          "threshold": 0.5}),
        target_service=_Targets(), extraction_service=FakeExtractionService(result(candidate("activity_quantity"))),
        pipeline_repository=runs, clock=lambda: "2026-01-01T00:00:00+00:00",
        id_factory=lambda prefix, seed: f"{prefix}::{seed}::{uuid.uuid4().hex[:6]}", ai_extraction=extraction,
        ai_routing=routing or _QueuedRouting(), ai_facility=facility, ai_progress_store=store)
    return service.process_local_document(local_file_path=_write_temp_text_file(tmp_path), engagement_id="ENG-1",
                                          org_id=ORG, document_id="DOC-1", processing_run_id="RUN-1",
                                          persist_run=True, resume=resume)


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


def test_an_inline_read_saves_no_progress_even_when_queued_and_says_read_in_part(tmp_path: Any) -> None:
    runs, ledger, store = InMemoryPipelineRunRepository(), Ledger(), InMemoryAiReadRepository()
    done = _pass(tmp_path, store, _CountingFacility(), ledger, runs, parts=2, resume=False)  # the request, not the reader
    assert "ai_reading" not in done and store.get("RUN-1", "extraction") is None
    assert any(w.startswith(dp.READ_IN_PART) for w in done["pipeline_run"]["warnings"])


class _ReadingRouting(_QueuedRouting):
    """The type read is unfinished on its first pass (a long document read in parts)."""

    def suggest(self, *args: Any, **kwargs: Any) -> RoutingResult:
        return RoutingResult("off", not_read="pages 11–30", reading=True, parts_read=2)


def test_an_unfinished_type_read_is_not_ended_by_the_contract_or_note_halts(tmp_path: Any, monkeypatch: Any) -> None:
    from backend.app.services import pipeline_orchestration_service as pos

    monkeypatch.setattr(pos, "looks_like_a_contract", lambda parser_output: True)  # a long lease or contract
    monkeypatch.setattr(pos, "looks_like_a_note", lambda parser_output: True)
    runs, ledger, store = InMemoryPipelineRunRepository(), Ledger(), InMemoryAiReadRepository()
    first = _pass(tmp_path, store, _CountingFacility(), ledger, runs, parts=2, routing=_ReadingRouting(),
                  status="unclassified")
    assert first["ai_reading"] is True  # the run is queued again: the read was not ended
    assert first["pipeline_run"].get("halt_reason") is None
    assert not any("contract" in w.lower() or "not evidence" in w.lower() for w in first["pipeline_run"]["warnings"])
    # Once the type read has given up (no longer reading), the halts apply as before.
    done = _pass(tmp_path, store, _CountingFacility(), ledger, runs, parts=2, routing=_QueuedRouting(),
                 status="unclassified")
    assert "ai_reading" not in done and done["pipeline_run"]["halt_reason"] is not None
