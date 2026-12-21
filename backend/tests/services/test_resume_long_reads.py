"""RD-1: Sustentra's AI resumes a long document's reads across reader passes. A fake client, a fake ledger and the
in-memory progress store: no network, no database, no live AI call.

What is proven: a read that runs out of its pass's time goes on in the next pass without asking again for the parts
already read; one document read in one pass and in three forced passes gives identical results; a pass killed midway
resumes from the last committed part; two workers never read the same part; the monthly limit stops it mid-way and the
reason is kept; a short document is unchanged."""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from backend.app.repositories.ai_read_repository import InMemoryAiReadRepository
from backend.app.repositories.processing_run_repository import InMemoryProcessingRunRepository
from backend.app.services import ai_read_progress as arp
from backend.app.services import document_parts as dp
from backend.app.services.ai_extraction import AiExtraction, AssistOutcome
from backend.app.services.ai_facility import AiFacility
from backend.app.services.ai_routing import AiRouting
from backend.app.services.document_processing_service import (
    CONTINUE_BUSY_DELAY_SECONDS,
    DocumentProcessingService,
    Outcome,
    RunParams,
)
from backend.tests.services.test_ai_extraction import TARGETS, TYPE, candidate, read, result, settings
from backend.tests.services.test_ai_facility import COMPANY, FACILITIES, ITEMS, STATIONARY
from backend.tests.services.test_whole_document_reads import (
    COST,
    Ledger,
    Scripted,
    _log,
    _names,
    _says,
    _typed_bundle,
    bundle,
    parsed,
)

ORG = str(uuid.UUID("aaaaaaaa-0000-0000-0000-0000000000e1"))
USAGE = "Total usage 48,200 kWh this period"
OTHER = "Total usage 51,000 kWh this period"
SUMMARY = "Summary: total usage 48,200 kWh"
LINES = bundle(30, at={3: USAGE, 14: OTHER, 28: SUMMARY})  # 6 parts of 5 pages; usage on L6, L28 and L56


def answer(index: int, content: str) -> dict[str, Any]:
    readings = []
    if f"L6: {USAGE}" in content:
        readings.append(read("activity_quantity", "48,200", USAGE, "L6", "kWh"))
    if f"L28: {OTHER}" in content:
        readings.append(read("activity_quantity", "51,000", OTHER, "L28", "kWh"))
    if f"L56: {SUMMARY}" in content:
        readings.append(read("activity_quantity", "48,200", "total usage 48,200 kWh", "L56", "kWh"))
    if "L58: " in content:  # a made-up quote in the last part: dropped, and counted
        readings.append(read("activity_quantity", "7", "a line that is not there", "L58", "kWh"))
    return {"readings": readings}


class Clock:
    """The store's now(): moved by hand, so a lease can run out."""

    def __init__(self) -> None:
        self.now = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def scope(store: Any, run_id: str = "RUN-1", document_id: str = "DOC-1") -> arp.ReadScope:
    return arp.ReadScope(store, ORG, "ENG-1", run_id, document_id)


def one_pass(store: Any, lines: list[tuple[int, str]], ledger: Ledger, *, parts: int | None = None,
             on_call: Callable[[int], None] | None = None, run_id: str = "RUN-1", responder: Any = answer,
             claude: Scripted | None = None, **over: Any) -> tuple[AssistOutcome, Scripted]:
    """One reader pass over the values read. ``parts``: the pass's time allows this many parts, then the clock jumps
    past the budget. ``store`` None: the read is not resumable (a single pass, as before RD-1)."""

    def respond(index: int, content: str) -> dict[str, Any]:
        if on_call:
            on_call(index)
        return responder(index, content)

    claude = claude or Scripted(respond)
    clock = (lambda: 0.0) if parts is None else (lambda: 0.0 if len(claude.calls) < parts else 10_000.0)
    service = AiExtraction(settings=settings(ai_window_pages=5, ai_monthly_cap_usd=1.0, **over),
                           client_factory=lambda s: claude, ledger=ledger, clock=clock)
    outcome = service.assist(parser_output=parsed(lines), extraction_result=result(candidate("activity_quantity")),
                             extraction_targets=TARGETS, canonical_type_id=TYPE, file_name="bundle.pdf", org_id=ORG,
                             engagement_id="ENG-1", started=0.0,
                             progress=scope(store, run_id) if store is not None else None)
    return outcome, claude


def normal(outcome: AssistOutcome) -> str:
    """What the pipeline stores: the result and the pieces of the outcome that are saved, as JSON."""

    return json.dumps({"result": outcome.result, "warnings": outcome.warnings, "suggested": outcome.suggested,
                       "dropped": outcome.dropped, "cost": outcome.cost_microusd, "parts": outcome.windows_read,
                       "not_read": outcome.not_read}, sort_keys=True, default=str)


def items(outcome: AssistOutcome) -> list[dict[str, Any]]:
    return [i for i in outcome.result["items"] if i["field_name"] == "activity_quantity"]


# --- the merge is the same as a single pass ------------------------------------------------------------------

def test_one_pass_and_three_forced_passes_give_identical_results() -> None:
    single, single_claude = one_pass(None, LINES, Ledger())
    assert len(single_claude.calls) == 6 and single.not_read is None

    store, ledger = InMemoryAiReadRepository(), Ledger()
    first, c1 = one_pass(store, LINES, ledger, parts=2)
    second, c2 = one_pass(store, LINES, ledger, parts=2)
    third, c3 = one_pass(store, LINES, ledger, parts=2)
    assert (first.reading, second.reading, third.reading) == (True, True, False)
    assert first.not_read == "pages 11–30" and second.not_read == "pages 21–30" and third.not_read is None
    assert [len(c.calls) for c in (c1, c2, c3)] == [2, 2, 2]  # every part asked once, none again
    assert len(ledger.rows) == 6  # and paid once

    assert normal(third) == normal(single)  # the same candidates, flags, dropped counts, cost and warnings
    values = items(third)
    assert [(i["normalized_value"], i["validation_flags"]) for i in values] == [
        (48200, ["ai_suggested", "ai_conflict"]), (51000, ["ai_suggested", "ai_conflict"])]  # a conflict, flagged
    assert third.dropped == {"quote_not_on_document": 1}
    state = store.get("RUN-1", arp.EXTRACTION)
    assert (state.status, state.parts_done, state.parts_total) == ("complete", 6, 6)


@pytest.mark.parametrize("per_pass", [1, 2, 4, 5])
def test_any_split_into_passes_gives_the_single_pass_result(per_pass: int) -> None:
    single, _ = one_pass(None, LINES, Ledger())
    store, ledger = InMemoryAiReadRepository(), Ledger()
    outcome = None
    for _ in range(10):
        outcome, _ = one_pass(store, LINES, ledger, parts=per_pass)
        if not outcome.reading:
            break
    assert outcome is not None and not outcome.reading and normal(outcome) == normal(single)
    assert len(ledger.rows) == 6


def test_a_conflicting_value_read_later_never_changes_one_already_accepted() -> None:
    store, ledger = InMemoryAiReadRepository(), Ledger()
    first, _ = one_pass(store, LINES, ledger, parts=1)  # part 1: pages 1-5 holds 48,200 only
    (accepted,) = items(first)
    assert accepted["normalized_value"] == 48200 and accepted["validation_flags"] == ["ai_suggested"]
    done = first
    for _ in range(10):
        done, _ = one_pass(store, LINES, ledger, parts=1)
        if not done.reading:
            break
    first_item, second_item = items(done)
    for key in ("candidate_id", "normalized_value", "raw_value", "source_reference"):
        assert first_item[key] == accepted[key]  # the same candidate, value and place: a decision on it still applies
    assert second_item["normalized_value"] == 51000 and second_item["candidate_id"].endswith("::ai2")
    assert "ai_conflict" in first_item["validation_flags"] and "ai_conflict" in second_item["validation_flags"]


# --- a short document is unchanged -----------------------------------------------------------------------------

def test_a_short_document_is_one_pass_and_unchanged() -> None:
    short = bundle(3, at={2: USAGE})
    plain, plain_claude = one_pass(None, short, Ledger())
    store = InMemoryAiReadRepository()
    kept, kept_claude = one_pass(store, short, Ledger())
    assert len(plain_claude.calls) == len(kept_claude.calls) == 1
    assert normal(kept) == normal(plain) and not kept.reading
    state = store.get("RUN-1", arp.EXTRACTION)
    assert (state.status, state.parts_done, state.parts_total, state.stop_reason) == ("complete", 1, 1, None)
    again, again_claude = one_pass(store, short, Ledger())  # the same run asked again: replayed, nothing asked
    assert again_claude.calls == [] and normal(again) == normal(plain)


def test_a_read_with_no_store_behaves_as_before_and_says_read_in_part_when_out_of_time() -> None:
    outcome, claude = one_pass(None, LINES, Ledger(), parts=2)
    assert len(claude.calls) == 2 and outcome.not_read == "pages 11–30" and not outcome.reading
    assert dp.read_in_part("pages 11–30", dp.TIME_REASON) in outcome.warnings
    assert not any(w.startswith(dp.READING) for w in outcome.warnings)


# --- the budget, crash and two workers -------------------------------------------------------------------------

def test_a_2000_page_document_is_read_across_passes_without_asking_again() -> None:
    lines = bundle(2_000)
    store, ledger = InMemoryAiReadRepository(), Ledger()
    passes, total_calls = 0, 0
    while True:
        now = [0.0]
        claude = Scripted(lambda i, c: now.__setitem__(0, now[0] + 10.0) or {"readings": []})
        service = AiExtraction(settings=settings(ai_window_pages=5, ai_monthly_cap_usd=100.0),
                               client_factory=lambda s: claude, ledger=ledger, clock=lambda: now[0])
        outcome = service.assist(parser_output=parsed(lines), extraction_result=result(candidate("account_number")),
                                 extraction_targets=TARGETS, canonical_type_id=TYPE, file_name="b.pdf", org_id=ORG,
                                 engagement_id="ENG-1", started=0.0, progress=scope(store))
        passes += 1
        total_calls += len(claude.calls)
        if not outcome.reading:
            break
    assert passes == 6 and total_calls == 400 and len(ledger.rows) == 400  # 72 parts a pass, none read twice
    assert outcome.not_read is None and outcome.windows_read == 400 and outcome.cost_microusd == 400 * COST
    assert arp.summary([store.get("RUN-1", arp.EXTRACTION)]) == {  # type: ignore[list-item]
        "state": "complete", "parts_done": 400, "parts_total": 400, "stop_reason": None, "stop_reason_text": None,
        "features": [{"feature": "extraction", "state": "complete", "parts_done": 400, "parts_total": 400,
                      "stop_reason": None, "stop_reason_text": None}]}


class Crash(BaseException):
    """The reader process dies: not an exception the read can catch."""


def test_a_pass_killed_midway_resumes_from_the_last_committed_part() -> None:
    single, _ = one_pass(None, LINES, Ledger())
    clock = Clock()
    store, ledger = InMemoryAiReadRepository(clock), Ledger()

    def die_on_fourth(index: int) -> None:
        if index == 3:
            raise Crash

    with pytest.raises(Crash):
        one_pass(store, LINES, ledger, on_call=die_on_fourth)
    state = store.get("RUN-1", arp.EXTRACTION)
    assert state.parts_done == 3 and state.status == "reading"  # parts 1-3 are kept

    # Right after the crash the dead pass still holds part 4: the next pass leaves it, and says it is waiting.
    busy, busy_claude = one_pass(store, LINES, ledger)
    assert busy_claude.calls == [] and busy.reading and dp.BUSY_NOTE in " ".join(busy.warnings)

    clock.advance(arp.CLAIM_TTL_SECONDS + 1)  # its lease runs out
    done, claude = one_pass(store, LINES, ledger)
    assert len(claude.calls) == 3 and not done.reading  # parts 4-6 only: 1-3 were not read again
    assert len(ledger.rows) == 6 and normal(done) == normal(single)


def test_two_workers_never_read_the_same_part() -> None:
    store, ledger = InMemoryAiReadRepository(), Ledger()
    both_started = threading.Barrier(2)
    seen: list[str] = []
    lock = threading.Lock()

    def make(index: int, content: str) -> dict[str, Any]:
        with lock:
            seen.append(re.search(r"Part \d+ of \d+", content).group(0))  # type: ignore[union-attr]
        return answer(index, content)

    results: list[AssistOutcome] = []

    def worker() -> None:
        both_started.wait()
        for _ in range(12):
            outcome, _ = one_pass(store, LINES, ledger, responder=make)
            results.append(outcome)
            if not outcome.reading:
                return

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(ledger.rows) == 6 and len(seen) == 6  # six parts, each asked exactly once across both workers
    assert len(set(seen)) == 6
    assert store.get("RUN-1", arp.EXTRACTION).status == "complete"
    final = [r for r in results if not r.reading]
    single, _ = one_pass(None, LINES, Ledger())
    assert final and all(normal(r) == normal(single) for r in final)


def test_a_part_claimed_by_another_worker_is_not_read_and_the_pass_says_so() -> None:
    store, ledger = InMemoryAiReadRepository(), Ledger()
    one_pass(store, LINES, ledger, parts=1)  # part 1 committed
    state = store.get("RUN-1", arp.EXTRACTION)
    assert store.claim_part(state, 2, "pass:other", 300)  # another worker has part 2
    outcome, claude = one_pass(store, LINES, ledger)
    assert claude.calls == [] and outcome.reading and dp.BUSY_NOTE in " ".join(outcome.warnings)
    assert not store.commit_part(state, 2, "pass:somebody-else", {"found": [], "dropped": {}}, 0)  # fenced
    assert store.commit_part(state, 2, "pass:other", {"found": [], "dropped": {}}, 0)
    assert not store.commit_part(state, 2, "pass:other", {"found": [], "dropped": {}}, 0)  # a part is kept once


# --- the limit --------------------------------------------------------------------------------------------------

def test_the_monthly_limit_stops_it_mid_way_and_the_reason_is_recorded() -> None:
    store = InMemoryAiReadRepository()
    ledger = Ledger(spent=1_000_000 - 3 * COST)  # three parts' cost reaches the 1 USD limit
    first, c1 = one_pass(store, LINES, ledger, parts=2)
    assert first.reading and len(c1.calls) == 2
    second, c2 = one_pass(store, LINES, ledger, parts=2)  # reads part 3, then the limit is reached
    assert len(c2.calls) == 1 and not second.reading
    assert second.not_read == "pages 16–30"
    assert dp.read_in_part("pages 16–30") in second.warnings  # "... this month's limit ... is reached."
    state = store.get("RUN-1", arp.EXTRACTION)
    assert (state.status, state.stop_reason, state.parts_done) == ("stopped", "limit", 3)
    view = arp.summary([state])
    assert view is not None and view["state"] == "stopped" and view["stop_reason"] == "limit"
    assert view["stop_reason_text"] == "this month's limit on Sustentra's AI and scans is reached"

    again, c3 = one_pass(store, LINES, ledger)  # the same run asked again: replayed to the same end, nothing asked
    assert c3.calls == [] and normal(again) == normal(second)
    assert len(ledger.rows) == 3  # paid for three parts only


def test_a_limit_already_reached_when_a_later_pass_starts_stops_it_without_a_call() -> None:
    store, ledger = InMemoryAiReadRepository(), Ledger()
    one_pass(store, LINES, ledger, parts=2)
    ledger.spent = 1_000_000  # the limit is reached before the next pass (other reads of the organization)
    outcome, claude = one_pass(store, LINES, ledger)
    assert claude.calls == [] and not outcome.reading and outcome.not_read == "pages 11–30"
    assert len(items(outcome)) == 1 and outcome.windows_read == 2  # what was read is kept (48,200, page 3)
    state = store.get("RUN-1", arp.EXTRACTION)
    assert (state.status, state.stop_reason) == ("stopped", "limit")


def test_a_failed_call_is_a_hard_stop_with_its_reason() -> None:
    store, ledger = InMemoryAiReadRepository(), Ledger()
    claude = Scripted(answer, fail_at=1)
    outcome, _ = one_pass(store, LINES, ledger, claude=claude)
    assert not outcome.reading and outcome.not_read == "pages 6–30"
    state = store.get("RUN-1", arp.EXTRACTION)
    assert (state.status, state.stop_reason, state.parts_done) == ("stopped", "failed", 1)
    assert arp.summary([state])["stop_reason_text"] == arp.REASON_TEXT["failed"]  # type: ignore[index]


def test_a_changed_document_starts_the_read_again_rather_than_mixing_parts() -> None:
    store, ledger = InMemoryAiReadRepository(), Ledger()
    one_pass(store, LINES, ledger, parts=2)
    changed = bundle(30, at={3: USAGE, 14: OTHER, 28: SUMMARY, 29: "A new line the first read never saw."})
    outcome, claude = one_pass(store, changed, ledger)
    assert len(claude.calls) == 6 and not outcome.reading  # all six asked again: nothing of the old text is reused
    assert store.get("RUN-1", arp.EXTRACTION).passes == 2


def test_the_pass_limit_stops_a_read_that_never_ends() -> None:
    store, ledger = InMemoryAiReadRepository(), Ledger()
    for _ in range(arp.MAX_PASSES):
        outcome, _ = one_pass(store, LINES, ledger, parts=0)  # no pass has any time: it only ever passes
        assert outcome.reading
    stopped, _ = one_pass(store, LINES, ledger, parts=0)
    assert not stopped.reading
    state = store.get("RUN-1", arp.EXTRACTION)
    assert (state.status, state.stop_reason) == ("stopped", "passes")


# --- the type and the facility ---------------------------------------------------------------------------------

def routing_pass(store: Any, ledger: Ledger, parts: int | None = None, responder: Any = _says) -> Any:
    claude = Scripted(responder)
    clock_value = lambda: 0.0 if parts is None or len(claude.calls) < parts else 10_000.0  # noqa: E731
    deadline = dp.Deadline(stop_starting=720.0, hard_limit=900.0, clock=clock_value)
    service = AiRouting(settings=settings(ai_part_tokens=10_000), client_factory=lambda s: claude, ledger=ledger)
    found = service.suggest(parsed(_typed_bundle()), org_id=ORG, engagement_id="ENG-1", has_targets=lambda t: True,
                            deadline=deadline, progress=scope(store))
    return found, claude


def test_the_type_read_resumes_and_decides_only_when_every_part_is_read() -> None:
    single_ledger = Ledger()
    single = AiRouting(settings=settings(ai_part_tokens=10_000), client_factory=lambda s: Scripted(_says),
                       ledger=single_ledger).suggest(parsed(_typed_bundle()), org_id=ORG, engagement_id="ENG-1",
                                                     has_targets=lambda t: True)
    store, ledger = InMemoryAiReadRepository(), Ledger()
    first, c1 = routing_pass(store, ledger, parts=2)
    assert first.reading and first.status == "off" and first.canonical_type_id is None  # not decided yet
    assert first.notes()[0].startswith(dp.READING)
    second, c2 = routing_pass(store, ledger, parts=1)
    assert second.reading
    last, c3 = routing_pass(store, ledger)
    assert not last.reading and len(c1.calls) + len(c2.calls) + len(c3.calls) == 4 and len(ledger.rows) == 4
    assert (last.status, last.canonical_type_id, last.other_types, last.page_number, last.parts_read) == (
        single.status, single.canonical_type_id, single.other_types, single.page_number, single.parts_read)


def _two_sites(index: int, content: str) -> dict[str, Any]:
    """Fresno on L8 (the second part), Tacoma on L18 (the third)."""

    if "L8: Site: Fresno Plant" in content:
        return {"facility_id": "fac-fr", "quote": "Fresno Plant", "source": "line", "line": "L8", "reason": "named"}
    return _names(index, content)


def facility_pass(store: Any, ledger: Ledger, lines: list[tuple[int, str]], parts: int | None = None) -> Any:
    claude = Scripted(_two_sites)
    deadline = dp.Deadline(stop_starting=720.0, hard_limit=900.0,
                           clock=lambda: 0.0 if parts is None or len(claude.calls) < parts else 10_000.0)
    service = AiFacility(settings=settings(ai_part_tokens=10_000), client_factory=lambda s: claude, ledger=ledger,
                         facilities_for=lambda org, eng: (FACILITIES, COMPANY),
                         decided_for=lambda org, eng, doc: None)
    warnings: list[str] = []
    found = service.suggest(parser_output=parsed(lines), extraction_result={"items": ITEMS},
                            canonical_type_id=STATIONARY, file_name="generator-log.csv", org_id=ORG,
                            engagement_id=str(uuid.uuid4()), document_id="DOC-1", warnings=warnings, deadline=deadline,
                            progress=scope(store))
    return found, claude, warnings


def test_the_facility_read_resumes_and_decides_once_across_passes() -> None:
    lines = _log({8: "Site: Fresno Plant", 18: "Site: Tacoma Distribution Center"})
    single_found, single_claude, _ = facility_pass(None, Ledger(), lines)
    store, ledger = InMemoryAiReadRepository(), Ledger()
    first, c1, w1 = facility_pass(store, ledger, lines, parts=2)
    assert first is None and w1[0].startswith(dp.READING)  # nothing is suggested until the read is whole
    found, c2, w2 = first, None, []
    for _ in range(10):
        found, c2, w2 = facility_pass(store, ledger, lines, parts=2)
        if not w2:
            break
    assert w2 == [] and found is not None and single_found is not None
    assert found.as_record()["candidates"] == single_found.as_record()["candidates"]  # type: ignore[index]
    assert found.facility_id == single_found.facility_id and found.read_in_part is None
    assert len(ledger.rows) == len(single_claude.calls)  # each part paid once


# --- hostile: saved progress that is corrupt, or from another version of the document ---------------------------

def _damage(store: InMemoryAiReadRepository, feature: str, parts: list[Any]) -> None:
    row = store._rows[("RUN-1", feature)]  # noqa: SLF001 - the test reaches into the fake to corrupt it
    row.state = row.state.__class__(**{**row.state.__dict__, "parts": tuple(parts)})


def _poison(store: InMemoryAiReadRepository, how: str) -> None:
    """Damage the saved row of RUN-1 after two good parts, the way a bad write or an old build could."""

    bogus = {"found": [{"field": "activity_quantity", "raw": "999,999", "normalized": 999999, "unit": "kWh",
                        "source_reference": {"line": "L1"}, "confidence": 0.9}], "dropped": {}}
    parts = list(store._rows[("RUN-1", arp.EXTRACTION)].state.parts)  # noqa: SLF001
    if how == "missing_keys":
        parts[1] = {"unexpected": 1}
    elif how == "wrong_shape":
        parts[1] = {"found": "not a list", "dropped": []}
    elif how == "not_a_dict":
        parts[1] = "garbage"
    elif how == "count_mismatch":
        parts = [bogus]  # one part saved, but two said to be done
    elif how == "item_missing_value":
        parts[1] = {"found": [{"field": "activity_quantity"}], "dropped": {}}
    parts[0] = bogus  # a stale value in the part before the damage: it must not be merged either
    _damage(store, arp.EXTRACTION, parts)


@pytest.mark.parametrize("how", ["missing_keys", "wrong_shape", "not_a_dict", "count_mismatch", "item_missing_value"])
def test_corrupt_saved_parts_restart_the_read_cleanly_and_are_never_merged(how: str) -> None:
    single, _ = one_pass(None, LINES, Ledger())
    store, ledger = InMemoryAiReadRepository(), Ledger()
    one_pass(store, LINES, ledger, parts=2)
    _poison(store, how)
    outcome, claude = one_pass(store, LINES, ledger)
    assert len(claude.calls) == 6 and not outcome.reading  # nothing of the damaged row was trusted: all six asked
    assert normal(outcome) == normal(single)
    assert 999999 not in [i["normalized_value"] for i in items(outcome)]  # no stale value got in
    state = store.get("RUN-1", arp.EXTRACTION)
    assert (state.status, state.parts_done) == ("complete", 6)


def test_saved_parts_of_another_version_of_the_document_are_not_merged() -> None:
    store, ledger = InMemoryAiReadRepository(), Ledger()
    one_pass(store, LINES, ledger, parts=2)
    changed = bundle(30, at={3: "Total usage 11,111 kWh this period", 14: OTHER, 28: SUMMARY})  # same size, new text
    outcome, claude = one_pass(store, changed, ledger, responder=lambda i, c: {"readings": []})
    assert len(claude.calls) == 6
    assert outcome.suggested == 0  # the old 48,200 read of version one is not in version two's result
    assert 48200 not in [i.get("normalized_value") for i in items(outcome)]


def test_a_corrupt_routing_part_restarts_the_type_read() -> None:
    store, ledger = InMemoryAiReadRepository(), Ledger()
    routing_pass(store, ledger, parts=2)
    parts = list(store._rows[("RUN-1", arp.ROUTING)].state.parts)  # noqa: SLF001
    parts[0] = {"status": "no such status"}
    _damage(store, arp.ROUTING, parts)
    found, claude = routing_pass(store, ledger)
    assert not found.reading and len(claude.calls) == 4  # started again from part 1


def test_a_corrupt_facility_part_restarts_the_facility_read() -> None:
    lines = _log({8: "Site: Fresno Plant", 18: "Site: Tacoma Distribution Center"})
    store, ledger = InMemoryAiReadRepository(), Ledger()
    facility_pass(store, ledger, lines, parts=2)
    parts = list(store._rows[("RUN-1", arp.FACILITY)].state.parts)  # noqa: SLF001
    parts[0] = {"junk": True}
    _damage(store, arp.FACILITY, parts)
    single_found, single_claude, _ = facility_pass(None, Ledger(), lines)
    found, claude, warnings = facility_pass(store, ledger, lines)
    assert warnings == [] and found is not None and single_found is not None
    assert len(claude.calls) == len(single_claude.calls)
    assert found.as_record()["candidates"] == single_found.as_record()["candidates"]  # type: ignore[index]


# --- the run: passes, attempts, the API -----------------------------------------------------------------------

class _Pipeline:
    """A pipeline that answers 'still reading' for the first ``passes`` reads, then completes."""

    def __init__(self, passes: int, busy: bool = False) -> None:
        self.passes, self.busy, self.reads = passes, busy, 0
        self.progress_store = InMemoryAiReadRepository()

    def process_local_document(self, **kwargs: Any) -> dict[str, Any]:
        self.reads += 1
        reading = self.reads <= self.passes
        warnings = [dp.reading("pages 11–30", busy=self.busy)] if reading else []
        run = {"pipeline_run_id": f"PR-{self.reads}", "status": "partial" if reading else "completed",
               "warnings": warnings, "processing_run_id": kwargs["processing_run_id"]}
        return {"pipeline_run": run, **({"ai_reading": True, **({"ai_busy": True} if self.busy else {})}
                                        if reading else {})}

    def list_runs_by_evidence(self, evidence_id: str) -> list[dict[str, Any]]:
        return []


class _Uploads:
    def __init__(self, uploaded_by_client: bool = False) -> None:
        self.status: dict[str, str] = {}
        self.uploaded_by_client = uploaded_by_client  # BE-8: a client's upload is read by the same reader

    def get_document(self, document_id: str) -> dict[str, Any]:
        return {"document_id": document_id, "engagement_id": "ENG-1", "evidence_id": "EV-1", "file_name": "b.pdf",
                "storage_uri": "x", "mime_type": "application/pdf",
                "uploaded_by_client": self.uploaded_by_client}

    def update_processing_status(self, document_id: str, status: str) -> dict[str, Any]:
        self.status[document_id] = status
        return {}


class _Storage:
    def is_owned_by(self, uri: str, org: str) -> bool:
        return True

    def resolve_storage_uri(self, uri: str) -> Any:
        from pathlib import Path

        return Path(__file__)


def _service(pipeline: Any, runs: InMemoryProcessingRunRepository, uploads: _Uploads) -> DocumentProcessingService:
    return DocumentProcessingService(runs, uploads, pipeline, _Storage(), worker_id="reader:test")


@pytest.mark.parametrize("by_client", [False, True], ids=["reviewer_upload", "client_portal_upload"])
def test_a_run_whose_ai_is_still_reading_is_queued_again_without_using_an_attempt(by_client: bool) -> None:
    clock = Clock()
    runs, uploads, pipeline = InMemoryProcessingRunRepository(clock), _Uploads(by_client), _Pipeline(passes=3)
    service = _service(pipeline, runs, uploads)
    run, _ = service.request(document={"document_id": "DOC-1", "engagement_id": "ENG-1"}, org_id=ORG,
                             requested_by="a@b.test", params=RunParams())
    for expected_pass in (1, 2, 3):
        claimed = runs.claim("reader:test", 120)
        assert claimed is not None and claimed.run_id == run.run_id and claimed.attempts == 1  # never counts up
        finished = service.finish(claimed, service.execute(claimed), retry=True)
        assert finished.status == "queued" and finished.attempts == 0
        assert finished.pipeline_run_id == f"PR-{expected_pass}"  # the suggestions read so far
        assert uploads.status["DOC-1"] == "in_progress"
        assert runs.claim("reader:test", 120) is None  # not due yet: a few seconds' wait
        clock.advance(10)
    last = runs.claim("reader:test", 120)
    assert last is not None
    done = service.finish(last, service.execute(last), retry=True)
    assert done.status == "completed" and done.pipeline_run_id == "PR-4" and uploads.status["DOC-1"] == "completed"


def test_a_pass_that_found_the_next_part_busy_waits_longer() -> None:
    clock = Clock()
    runs, uploads = InMemoryProcessingRunRepository(clock), _Uploads()
    service = _service(_Pipeline(passes=1, busy=True), runs, uploads)
    service.request(document={"document_id": "DOC-1", "engagement_id": "ENG-1"}, org_id=ORG, requested_by="a@b.test",
                    params=RunParams())
    claimed = runs.claim("reader:test", 120)
    assert claimed is not None
    service.finish(claimed, service.execute(claimed), retry=True)
    clock.advance(CONTINUE_BUSY_DELAY_SECONDS - 1)
    assert runs.claim("reader:test", 120) is None
    clock.advance(2)
    assert runs.claim("reader:test", 120) is not None


def test_inline_there_is_no_later_pass_so_a_reading_outcome_is_the_ending() -> None:
    runs, uploads = InMemoryProcessingRunRepository(), _Uploads()
    service = _service(_Pipeline(passes=1), runs, uploads)
    run, _ = service.request(document={"document_id": "DOC-1", "engagement_id": "ENG-1"}, org_id=ORG,
                             requested_by="a@b.test", params=RunParams())
    finished, outcome = service.run_inline(run)
    assert outcome is not None and outcome.status == "continue" and finished.status == "completed"


def test_a_run_that_ends_closes_the_reads_still_marked_reading() -> None:
    runs, uploads, pipeline = InMemoryProcessingRunRepository(), _Uploads(), _Pipeline(passes=0)
    service = _service(pipeline, runs, uploads)
    run, _ = service.request(document={"document_id": "DOC-1", "engagement_id": "ENG-1"}, org_id=ORG,
                             requested_by="a@b.test", params=RunParams())
    pipeline.progress_store.open(org_id=ORG, engagement_id="ENG-1", run_id=run.run_id, document_id="DOC-1",
                                 feature=arp.EXTRACTION, digest="d", parts_total=5, header=None)
    claimed = runs.claim("reader:test", 120)
    assert claimed is not None
    service.finish(claimed, Outcome("completed", pipeline_run_id="PR-1"), retry=True)
    state = pipeline.progress_store.get(run.run_id, arp.EXTRACTION)
    assert (state.status, state.stop_reason) == ("stopped", "ended")


def test_a_recorded_pass_that_left_the_ai_reading_is_not_taken_as_the_runs_ending() -> None:
    """A later attempt after a crash must read on, not finish with the earlier pass's partial result."""

    from backend.app.services.document_processing_service import reading_on

    assert reading_on({"status": "partial", "warnings": [dp.reading("pages 5–9")]})
    assert not reading_on({"status": "partial", "warnings": [dp.read_in_part("pages 5–9")]})
    assert not reading_on({"status": "partial", "halt_reason": {"code": "x"}, "warnings": [dp.reading("pages 5–9")]})
    assert reading_on({"status": "partial", "halt_reason": {"code": "unsupported_document"},
                       "warnings": [dp.reading("pages 5–9")]})  # a halted document whose AI-first read goes on
    assert not reading_on({"status": "completed", "warnings": []})


def test_the_summary_for_the_api() -> None:
    store = InMemoryAiReadRepository()
    for feature, total in ((arp.ROUTING, 2), (arp.EXTRACTION, 8)):
        store.open(org_id=ORG, engagement_id="ENG-1", run_id="RUN-9", document_id="DOC-9", feature=feature,
                   digest="d", parts_total=total, header=None)
    view = arp.summary(store.summaries_by_runs(["RUN-9"])["RUN-9"])
    assert view is not None and view["state"] == "reading" and (view["parts_done"], view["parts_total"]) == (0, 8)
    assert [f["feature"] for f in view["features"]] == ["routing", "extraction"]
    assert arp.summary([]) is None
    assert store.summaries_by_documents(["DOC-9"])["DOC-9"][0].run_id == "RUN-9"
    assert store.summaries_by_documents(["nope"]) == {}


# --- review fixes: digest fencing, verifier version, crash before complete() ---------------------------------

def test_a_pass_of_an_older_version_cannot_claim_commit_or_finish_after_a_restart() -> None:
    store = InMemoryAiReadRepository()
    kw = dict(org_id=ORG, engagement_id="ENG-1", run_id="RUN-1", document_id="DOC-1", feature="extraction",
              parts_total=4, header=None)
    old = store.open(digest="old", **kw)
    assert store.claim_part(old, 1, "old-pass", 60)
    new = store.open(digest="new", **kw)  # a newer pass restarts the row under the new version
    assert new.parts_done == 0
    assert not store.commit_part(old, 1, "old-pass", {"found": [], "dropped": {}}, 5)  # refused: another version
    assert not store.claim_part(old, 1, "old-pass", 60)
    assert not store.finish(old, "old-pass", "stopped", "limit")
    assert store.get("RUN-1", "extraction").parts_done == 0 and store.get("RUN-1", "extraction").status == "reading"
    assert store.claim_part(new, 1, "new-pass", 60) and store.commit_part(new, 1, "new-pass", {"found": [], "dropped": {}}, 5)


def test_a_change_to_the_verifier_code_starts_the_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import ai_extraction as ax

    store, ledger = InMemoryAiReadRepository(), Ledger()
    one_pass(store, LINES, ledger, parts=2)
    monkeypatch.setattr(ax, "VERIFY_VERSION", ax.VERIFY_VERSION + 1)
    outcome, claude = one_pass(store, LINES, ledger)
    assert len(claude.calls) == 6 and not outcome.reading  # nothing read under the old checks is merged


def test_a_routing_read_decided_before_a_crash_is_recovered_as_complete(monkeypatch: pytest.MonkeyPatch) -> None:
    store, ledger = InMemoryAiReadRepository(), Ledger()

    def sure(index: int, content: str) -> dict[str, Any]:  # the first part names the type with high confidence
        return {**_says(index, content), "confidence": "high"}

    with monkeypatch.context() as crash:
        crash.setattr(arp.PartLog, "complete", lambda self: None)  # the pass dies before it can close the read
        decided, _ = routing_pass(store, ledger, responder=sure)
    assert decided.status == "suggested"
    assert store.get("RUN-1", arp.ROUTING).status == "reading"  # the crash left it open
    calls_before = len(ledger.rows)
    again, claude = routing_pass(store, ledger, responder=sure)  # the next pass replays the saved verdicts
    assert again.canonical_type_id == decided.canonical_type_id and not again.reading
    assert store.get("RUN-1", arp.ROUTING).status == "complete" and len(ledger.rows) == calls_before
    assert claude.calls == []  # nothing was asked again
