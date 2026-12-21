"""AI-first reads that stop part-way keep the parts already read, and the next reader pass goes on from the first unread
part (RD-1, ``s1_ai_reads`` feature ``ai_first``).

Fake client and in-memory store only: no network, no paid call, no database. Every document here is fictional."""

from __future__ import annotations

import time
from typing import Any

from backend.app.repositories.ai_read_repository import COMPLETE, READING, STOPPED, InMemoryAiReadRepository
from backend.app.services import ai_first_extraction as af
from backend.app.services import ai_read_progress as progress
from backend.app.services import document_parts as dp
from backend.app.services.ai_extraction import AiExtraction, AssistOutcome
from backend.tests.services.test_ai_first_extraction import (
    GAS,
    ORG,
    FakeAI,
    by,
    gas_reply,
    gas_statement,
    pdf,
    rules,
    settings,
    targets,
)
from backend.tests.services.test_ai_routing import FakeLedger

ROWS = gas_statement(pages=10)  # ten pages; two to a part: five parts
MONTHS = [range(0, 3), range(3, 5), range(5, 7), range(7, 10), range(10, 12)]  # what each part's reply holds


def replies(first: int = 0, last: int = 5) -> list[dict[str, Any]]:
    """Parts ``first``..``last`` (0-based) of the five."""

    return [gas_reply(ROWS, months=MONTHS[n], doc_values=n == 0) for n in range(first, last)]


class Ticking(FakeAI):
    """A FakeAI that moves a fake clock past the run's budget after ``stop_after`` calls (this pass's)."""

    def __init__(self, *replies: dict[str, Any], clock: list[float], stop_after: int | None = None,
                 fail_at: int | None = None, invalid_at: int | None = None) -> None:
        super().__init__(*replies, fail_at=fail_at)
        self.clock, self.stop_after, self.invalid_at = clock, stop_after, invalid_at

    def structured(self, **kwargs: Any) -> Any:
        if self.invalid_at == len(self.calls):
            self.calls.append(kwargs)
            from backend.app.adapters.llm.base import StructuredReply, TokenUsage

            return StructuredReply(outcome="invalid", output=None, model=self.model,
                                   usage=TokenUsage(input_tokens=900, output_tokens=4000), cost_microusd=7_000,
                                   request_id="bad", stop_reason="end_turn")
        reply = super().structured(**kwargs)
        if self.stop_after is not None and len(self.calls) >= self.stop_after:
            self.clock[0] += 10_000.0  # the run's budget is over before the next part
        return reply


class Pass:
    """One reader pass over ROWS against a shared store and ledger."""

    def __init__(self, store: InMemoryAiReadRepository, ledger: FakeLedger, run_id: str = "RUN-1",
                 rows: list[tuple[int, str]] | None = None, **over: Any) -> None:
        self.store, self.ledger, self.run_id, self.over = store, ledger, run_id, over
        self.rows = rows or ROWS

    def go(self, ai: FakeAI, clock: list[float] | None = None, use_store: bool = True) -> af.AiFirstOutcome:
        parser_output = pdf(self.rows)
        rule_result = rules(GAS, parser_output)
        now = clock if clock is not None else [0.0]
        extraction = AiExtraction(settings=settings(ai_window_pages=2, **self.over), client_factory=lambda s: ai,
                                  ledger=self.ledger, clock=lambda: now[0])
        scope = progress.ReadScope(self.store, ORG, "ENG-1", self.run_id, "DOC-1") if use_store else None
        return af.AiFirstExtraction(extraction).run(
            parser_output=parser_output, rule_result=rule_result, targets=targets(GAS), canonical_type_id=GAS,
            file_name="statement.pdf", org_id=ORG, engagement_id="ENG-1", started=0.0,
            fallback=lambda: AssistOutcome(rule_result), progress=scope)


def full_read() -> af.AiFirstOutcome:
    """The one-shot read the resumed one must equal: all five parts in one pass, no saved progress."""

    return Pass(InMemoryAiReadRepository(), FakeLedger()).go(Ticking(*replies(), clock=[0.0]), use_store=False)


def quantities(outcome: af.AiFirstOutcome) -> dict[Any, Any]:
    return {i: item["raw_value"] for i, item in by(outcome.outcome.result["items"], "activity_quantity").items()}


def test_stop_after_part_two_keeps_both_parts_and_names_the_unread_pages() -> None:
    store, ledger, clock = InMemoryAiReadRepository(), FakeLedger(), [0.0]
    ai = Ticking(*replies(), clock=clock, stop_after=2)
    outcome = Pass(store, ledger).go(ai, clock)
    assert len(ai.calls) == 2 and outcome.outcome.windows_read == 2
    # the values of parts 1 and 2 (January to May) are in the result now, not the rules' alone
    assert [q for i, q in sorted(quantities(outcome).items()) if i <= 5] == ["1,840", "1,620", "1,410", "980", "620"]
    assert outcome.outcome.not_read and outcome.outcome.reading  # a queued read goes on in the next pass
    assert any(w.startswith(dp.READING) and outcome.outcome.not_read in w for w in outcome.outcome.warnings)
    saved = store.get("RUN-1", progress.AI_FIRST)
    assert saved is not None and saved.parts_done == 2 and saved.status == READING


def test_a_read_without_saved_progress_keeps_its_parts_too_and_says_read_in_part() -> None:
    clock = [0.0]
    ai = Ticking(*replies(), clock=clock, stop_after=2)
    outcome = Pass(InMemoryAiReadRepository(), FakeLedger()).go(ai, clock, use_store=False)  # an inline read
    assert outcome.outcome.windows_read == 2 and not outcome.outcome.reading
    assert any(w.startswith(dp.READ_IN_PART) and dp.TIME_REASON in w for w in outcome.outcome.warnings)
    assert quantities(outcome)[5] == "620"


def test_the_next_pass_calls_only_the_unread_parts_and_merges_as_one_full_read() -> None:
    store, ledger, clock = InMemoryAiReadRepository(), FakeLedger(), [0.0]
    Pass(store, ledger).go(Ticking(*replies(), clock=clock, stop_after=2), clock)
    second = Ticking(*replies(2, 5), clock=[0.0])
    resumed = Pass(store, ledger).go(second)
    assert len(second.calls) == 3
    assert "Part 3 of 5" in second.calls[0]["content"] and "Part 5 of 5" in second.calls[2]["content"]
    whole = full_read()
    assert resumed.outcome.result == whole.outcome.result
    assert resumed.outcome.warnings == whole.outcome.warnings
    assert resumed.outcome.dropped == whole.outcome.dropped
    assert resumed.outcome.cost_microusd == whole.outcome.cost_microusd == 45_000  # each part paid once
    assert resumed.outcome.windows_read == 5 and not resumed.outcome.not_read and not resumed.outcome.reading
    assert len(ledger.rows) == 5  # the spend is recorded once per part called, none twice
    saved = store.get("RUN-1", progress.AI_FIRST)
    assert saved is not None and saved.status == COMPLETE and saved.parts_done == 5


def test_a_changed_document_or_prompt_reuses_no_saved_part() -> None:
    for changed in ({"rows": [(p, t.replace("12 Elm Street", "14 Elm Street")) for p, t in ROWS]},
                    {"ai_model": "another-model"}):
        store, ledger, clock = InMemoryAiReadRepository(), FakeLedger(), [0.0]
        Pass(store, ledger).go(Ticking(*replies(), clock=clock, stop_after=2), clock)
        ai = Ticking(*replies(), clock=[0.0])
        Pass(store, ledger, **changed).go(ai)
        assert len(ai.calls) == 5  # from part 1: nothing of the old read was reused
        assert "Part 1 of 5" in ai.calls[0]["content"]


def test_an_invalid_reply_on_part_three_keeps_parts_one_and_two() -> None:
    store, ledger = InMemoryAiReadRepository(), FakeLedger()
    ai = Ticking(*replies(), clock=[0.0], invalid_at=2)
    outcome = Pass(store, ledger).go(ai)
    assert len(ai.calls) == 3 and outcome.outcome.windows_read == 2
    assert quantities(outcome)[5] == "620"  # part 2's last month is kept
    assert any(w.startswith(af.UNAVAILABLE) and "part 3" in w for w in outcome.outcome.warnings)
    assert any(w.startswith(dp.READ_IN_PART) for w in outcome.outcome.warnings) and outcome.outcome.not_read
    assert not outcome.outcome.reading  # a failed read is an ending, not a pause
    saved = store.get("RUN-1", progress.AI_FIRST)
    assert saved is not None and saved.parts_done == 2 and saved.status == STOPPED and saved.stop_reason == "failed"
    assert [r["outcome"] for r in ledger.rows] == ["ok", "ok", "invalid"]  # the bad call was paid and is recorded once
    # a later pass of the same run does not pay for parts 1-2 or ask again: the read is over
    again = Ticking(*replies(), clock=[0.0])
    later = Pass(store, ledger).go(again)
    assert again.calls == [] and later.outcome.windows_read == 2 and quantities(later)[5] == "620"
    assert len(ledger.rows) == 3


def test_a_failed_call_on_part_three_keeps_parts_one_and_two() -> None:
    store, ledger = InMemoryAiReadRepository(), FakeLedger()
    outcome = Pass(store, ledger).go(Ticking(*replies(), clock=[0.0], fail_at=2))
    assert outcome.outcome.windows_read == 2 and quantities(outcome)[5] == "620"
    assert len(ledger.rows) == 2  # a call that raised has no reply and no row
    saved = store.get("RUN-1", progress.AI_FIRST)
    assert saved is not None and saved.parts_done == 2 and saved.stop_reason == "failed"


def test_the_monthly_limit_keeps_the_parts_read_and_ends_the_read() -> None:
    store, ledger = InMemoryAiReadRepository(), FakeLedger()
    ai = Ticking(*replies(), clock=[0.0])
    outcome = Pass(store, ledger, ai_monthly_cap_usd=0.02).go(ai)  # 20,000 micro-USD: three calls of 9,000
    assert len(ai.calls) == 3 and outcome.outcome.windows_read == 3 and len(ledger.rows) == 3
    assert any(w.startswith(dp.READ_IN_PART) and dp.LIMIT_REASON in w for w in outcome.outcome.warnings)
    saved = store.get("RUN-1", progress.AI_FIRST)
    assert saved is not None and saved.parts_done == 3 and saved.stop_reason == "limit"


def test_unusable_saved_parts_are_not_merged_and_the_read_starts_again() -> None:
    store, ledger, clock = InMemoryAiReadRepository(), FakeLedger(), [0.0]
    Pass(store, ledger).go(Ticking(*replies(), clock=clock, stop_after=2), clock)
    row = store._rows[("RUN-1", progress.AI_FIRST)]
    row.state = type(row.state)(**{**row.state.__dict__, "parts": ({"junk": True}, row.state.parts[1])})
    ai = Ticking(*replies(), clock=[0.0])
    Pass(store, ledger).go(ai)
    assert len(ai.calls) == 5


def test_a_saved_part_replays_to_the_values_it_was_made_from() -> None:
    values = [af.Value("activity_quantity", "1,840", 184, "MMBtu", {"page_number": 1, "bounding_box": None}, 0.9, True,
                       "therm", True)]
    entry = af._roundtrip(af._pack(("natural_gas_bill", "q", "L1"), values, [values, []], {"invalid_date": 2}, 5))
    saved = af._unpack(entry)
    assert saved.document == values and saved.records == [values, []] and saved.dropped == {"invalid_date": 2}
    assert saved.checked == 5 and saved.kinds == [("natural_gas_bill", "q", "L1")]


# --- a rules-halted document whose AI-first read stops for time goes on in the next pass ------------------------------

LONG_UNSEEN = [(1, "Northwind Statement"), (1, "Month | Dth used"), (1, "January 2025 | 1,840"),
               (2, "February 2025 | 1,620"), (3, "March 2025 | 1,410")]  # no fuel named: the gas rules halt it


def _unseen_part(month: str, number: str, first: bool, kind: str = "natural_gas_bill") -> dict[str, Any]:
    from backend.tests.services.test_ai_first_extraction import aliases, rd

    at = aliases(LONG_UNSEEN)
    start = {"January": "01/01/2025", "February": "02/01/2025", "March": "03/01/2025"}[month]
    end = {"January": "01/31/2025", "February": "02/28/2025", "March": "03/31/2025"}[month]
    return {"document_kind": kind, "kind_quote": "Dth used", "kind_line": at["Dth used"], "document_values": [],
            "records": [{"readings": [rd("service_period_start", start, f"{month} 2025", at[f"{month} 2025"]),
                                      rd("service_period_end", end, f"{month} 2025", at[f"{month} 2025"]),
                                      rd("activity_quantity", number, number, at[number], "dth")]}]}


def _halted_pass(tmp_path: Any, store: InMemoryAiReadRepository, ai: FakeAI, clock: list[float],
                 monkeypatch: Any, kind_ok: bool = True) -> dict[str, Any]:
    from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
    from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
    from backend.tests.services.test_pipeline_orchestration_service import (
        FakeClassificationService,
        FakeParserService,
        _write_temp_text_file,
    )

    monkeypatch.setattr(progress, "resumable", lambda s: True)
    classified = {"status": "classified", "primary_canonical_type_id": GAS, "candidate_matches": [],
                  "confidence": 0.9, "threshold": 0.5}
    service = PipelineOrchestrationService(
        parser_service=FakeParserService(pdf(LONG_UNSEEN)), classification_service=FakeClassificationService(classified),
        pipeline_repository=InMemoryPipelineRunRepository(),
        ai_extraction=AiExtraction(settings=settings(ai_window_pages=1), client_factory=lambda s: ai,
                                   ledger=FakeLedger(), clock=lambda: clock[0]),
        ai_progress_store=store, clock=lambda: "2026-12-21T00:00:00+00:00",
        id_factory=lambda prefix, seed: f"{prefix}::{seed}")
    return service.process_local_document(local_file_path=_write_temp_text_file(tmp_path), engagement_id="ENG-1",
                                          org_id=ORG, persist_run=True, resume=True, document_id="DOC-1",
                                          processing_run_id="RUN-H")


def test_a_halted_document_whose_read_stops_for_time_is_queued_again_and_the_next_pass_lifts_the_halt(
        tmp_path: Any, monkeypatch: Any) -> None:
    store, clock = InMemoryAiReadRepository(), [time.monotonic()]  # the pipeline's own start is the real clock
    parts = [_unseen_part("January", "1,840", True), _unseen_part("February", "1,620", False),
             _unseen_part("March", "1,410", False)]
    first_ai = Ticking(*parts, clock=clock, stop_after=1)
    first = _halted_pass(tmp_path, store, first_ai, clock, monkeypatch)
    assert len(first_ai.calls) == 1
    assert first["pipeline_run"]["halt_reason"]["code"] == "unsupported_document"  # the halt stands for now
    assert first.get("ai_reading") is True  # ... and the run is queued again, no attempt used
    assert any(str(w).startswith(dp.READING) for w in first["pipeline_run"]["warnings"])
    assert "facility_suggestion" not in first["extraction_result"]  # no facility read or agreement check meanwhile
    second_ai = Ticking(*parts[1:], clock=[time.monotonic()])
    second = _halted_pass(tmp_path, store, second_ai, [time.monotonic()], monkeypatch)
    assert len(second_ai.calls) == 2 and "Part 2 of 3" in second_ai.calls[0]["content"]  # parts 2-3 only
    assert not second["pipeline_run"].get("halt_reason") and not second.get("ai_reading")
    assert len(by(second["extraction_result"]["items"], "activity_quantity")) == 3


def test_a_halted_document_the_ai_does_not_confirm_ends_normally_with_no_false_reading_warning(
        tmp_path: Any, monkeypatch: Any) -> None:
    store, clock = InMemoryAiReadRepository(), [time.monotonic()]  # the pipeline's own start is the real clock
    parts = [_unseen_part("January", "1,840", True, "other"), _unseen_part("February", "1,620", False, "other"),
             _unseen_part("March", "1,410", False, "other")]
    first = _halted_pass(tmp_path, store, Ticking(*parts, clock=clock, stop_after=1), clock, monkeypatch)
    assert first.get("ai_reading") is True
    second = _halted_pass(tmp_path, store, Ticking(*parts[1:], clock=[time.monotonic()]), [time.monotonic()],
                         monkeypatch)
    assert second["pipeline_run"]["halt_reason"]["code"] == "unsupported_document"  # the AI did not confirm the kind
    assert not second.get("ai_reading")
    assert not any(str(w).startswith(dp.READING) for w in second["pipeline_run"]["warnings"])


def test_an_invalid_reply_adds_its_cost_to_the_row() -> None:
    store, ledger = InMemoryAiReadRepository(), FakeLedger()
    Pass(store, ledger).go(Ticking(*replies(), clock=[0.0], invalid_at=2))
    saved = store.get("RUN-1", progress.AI_FIRST)
    assert saved is not None and saved.cost_microusd == 18_000 + 7_000  # two parts and the paid call that gave nothing
