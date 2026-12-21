"""Migration 0041 on the real database, as ``app_user``: the saved progress of Sustentra's AI reads (``s1_ai_reads``)
isolated per organization by RLS, the claim and commit fences under real concurrency, the checks that keep a row
honest, and a long document read across several passes on the real store (no live AI call: a fake client).

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user); skipped locally without them."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import os
import threading
import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from backend.app.core.db import to_sync_url
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.repositories.ai_read_repository import AiReadRepository
from backend.app.services import ai_read_progress as arp
from backend.app.services.ai_extraction import AiExtraction
from backend.tests.services.test_ai_extraction import TARGETS, TYPE, candidate, result, settings
from backend.tests.services.test_resume_long_reads import LINES, Scripted, answer
from backend.tests.services.test_whole_document_reads import Ledger, parsed

asyncpg = pytest.importorskip("asyncpg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set"
)

ORG_A = uuid.UUID("aaaaaaaa-0000-0000-0000-0000000038a1")
ORG_B = uuid.UUID("bbbbbbbb-0000-0000-0000-0000000038b2")


def run(fn: Callable[..., Awaitable[Any]], *args: Any) -> Any:
    return asyncio.run(fn(*args))


async def _admin(sql: str, *args: Any) -> Any:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def _seed() -> None:
    await _admin("TRUNCATE users, organizations CASCADE")  # cascades to s1_ai_reads
    await _admin("INSERT INTO organizations (id, name, slug) VALUES ($1, 'Org A', 'reads-org-a'), "
                 "($2, 'Org B', 'reads-org-b')", ORG_A, ORG_B)


@pytest.fixture(autouse=True)
def seeded() -> None:
    run(_seed)


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = create_engine(to_sync_url(APP_URL or ""), pool_size=6, max_overflow=0)
    try:
        yield engine
    finally:
        engine.dispose()


def open_read(repo: AiReadRepository, org: uuid.UUID = ORG_A, run_id: str = "RUN-1", total: int = 6,
              feature: str = "extraction", digest: str = "d", document: str = "DOC-1") -> Any:
    return repo.open(org_id=str(org), engagement_id="ENG-1", run_id=run_id, document_id=document, feature=feature,
                     digest=digest, parts_total=total, header="Document header")


def test_a_read_is_opened_once_and_its_header_and_parts_are_kept(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    first = open_read(repo)
    assert (first.parts_done, first.status, first.passes, first.header) == (0, "reading", 1, "Document header")
    assert repo.claim_part(first, 1, "w1", 60)
    assert repo.commit_part(first, 1, "w1", {"found": [{"field": "a", "n": 1}], "dropped": {"x": 2}}, 4_000)
    again = open_read(repo)
    assert (again.parts_done, again.passes, again.cost_microusd) == (1, 2, 4_000)
    assert again.parts == ({"found": [{"field": "a", "n": 1}], "dropped": {"x": 2}},)


def test_only_the_next_part_can_be_claimed_and_a_live_claim_blocks_others(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    state = open_read(repo)
    assert not repo.claim_part(state, 2, "w1", 60)  # not the next part
    assert repo.claim_part(state, 1, "w1", 60)
    assert not repo.claim_part(state, 1, "w2", 60)  # held by w1
    assert repo.claim_part(state, 1, "w1", 60)  # the holder may take it again
    assert not repo.commit_part(state, 1, "w2", {}, 0)  # fenced: not w2's
    assert repo.commit_part(state, 1, "w1", {}, 0)
    assert not repo.commit_part(state, 1, "w1", {}, 0)  # kept once
    assert repo.claim_part(state, 2, "w2", 60)


def test_a_claim_that_ran_out_is_free_for_the_next_pass(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    state = open_read(repo)
    assert repo.claim_part(state, 1, "dead", 0.2)
    assert not repo.claim_part(state, 1, "alive", 60)
    run(_admin, "UPDATE s1_ai_reads SET claim_expires_at = now() - interval '1 second'")  # its lease ran out
    assert repo.claim_part(state, 1, "alive", 60)
    assert not repo.commit_part(state, 1, "dead", {}, 0)  # the dead pass can no longer commit
    assert repo.commit_part(state, 1, "alive", {}, 0)


def test_many_workers_racing_for_a_part_exactly_one_wins(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    state = open_read(repo)
    barrier, wins = threading.Barrier(6), []

    def worker(n: int) -> None:
        barrier.wait()
        if repo.claim_part(state, 1, f"w{n}", 60):
            wins.append(n)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(wins) == 1


def test_the_last_commit_completes_the_read_and_finish_never_changes_an_ended_one(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    state = open_read(repo, total=2)
    for index in (1, 2):
        assert repo.claim_part(state, index, "w", 60) and repo.commit_part(state, index, "w", {}, 1)
    done = open_read(repo, total=2)
    assert (done.status, done.parts_done) == ("complete", 2)
    assert not repo.finish(done, "w", "stopped", "limit")  # already complete
    other = open_read(repo, run_id="RUN-2", total=5)
    assert repo.finish(other, "w", "stopped", "limit")
    assert open_read(repo, run_id="RUN-2", total=5).stop_reason == "limit"
    assert not repo.claim_part(other, 1, "w", 60)  # a stopped read is never claimed again


def test_a_changed_input_starts_the_read_again(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    state = open_read(repo)
    assert repo.claim_part(state, 1, "w", 60) and repo.commit_part(state, 1, "w", {"found": []}, 5)
    changed = open_read(repo, digest="another text")
    assert (changed.parts_done, changed.parts, changed.cost_microusd, changed.status) == (0, (), 0, "reading")
    resized = open_read(repo, digest="another text", total=9)
    assert (resized.parts_done, resized.parts_total) == (0, 9)


def test_a_row_whose_saved_parts_are_corrupt_is_started_again_on_the_real_store(engine: Engine) -> None:
    from backend.app.services import ai_read_progress as arp

    repo = AiReadRepository(engine)
    scope = arp.ReadScope(repo, str(ORG_A), "ENG-1", "RUN-1", "DOC-1")
    state = open_read(repo)
    for index in (1, 2):
        assert repo.claim_part(state, index, "w", 60)
        assert repo.commit_part(state, index, "w", {"found": [], "dropped": {}}, 4_000)
    # Hostile: the database refuses a row whose parts are not an array that adds up, so the damage that can reach
    # the app is wrong content: two parts saved as strings.
    run(_admin, "UPDATE s1_ai_reads SET parts = '[\"stale\", \"stale\"]'::jsonb WHERE run_id = 'RUN-1'")
    log = arp.open_log(scope, "extraction", "d", 6, "Document header")
    assert log is not None and (log.done_at_open, log.state.parts, log.state.cost_microusd) == (0, (), 0)
    assert log.claim(1)  # it reads on from part 1 again

    # Corrupt content in one saved part: the read's own parse refuses it.
    other = open_read(repo, run_id="RUN-2")
    assert repo.claim_part(other, 1, "w", 60) and repo.commit_part(other, 1, "w", {"junk": 1}, 5)

    def strict(entry: Any) -> None:
        entry["found"]

    again = arp.open_log(arp.ReadScope(repo, str(ORG_A), "ENG-1", "RUN-2", "DOC-1"), "extraction", "d", 6,
                         "Document header", check=strict)
    assert again is not None and again.done_at_open == 0 and again.state.cost_microusd == 0


def test_a_newer_run_that_kept_no_progress_does_not_show_the_older_runs_read(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    open_read(repo, org=ORG_A, run_id="RUN-1")
    insert = ("INSERT INTO s1_processing_runs (run_id, org_id, engagement_id, document_id, requested_by, status, "
              "pipeline_run_id, created_at) VALUES ($1, $2, 'ENG-1', 'DOC-1', 'r', 'completed', 'PR', $3)")
    run(_admin, insert, "RUN-1", ORG_A, datetime.now(UTC) - timedelta(hours=1))
    with scoped(S1Scope.tenant(ORG_A)):
        assert "DOC-1" in repo.summaries_by_documents(["DOC-1"])
    run(_admin, insert, "RUN-2", ORG_A, datetime.now(UTC))  # a newer run (inline, or AI off): no progress rows
    with scoped(S1Scope.tenant(ORG_A)):
        assert repo.summaries_by_documents(["DOC-1"]) == {}


def test_an_older_version_cannot_commit_after_a_restart_on_the_real_store(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    old = open_read(repo, digest="old")
    assert repo.claim_part(old, 1, "old-pass", 60)
    new = open_read(repo, digest="new")  # the row starts again under the new version
    assert not repo.commit_part(old, 1, "old-pass", {"found": [], "dropped": {}}, 5)
    assert not repo.claim_part(old, 1, "old-pass", 60)
    assert not repo.finish(old, "old-pass", "stopped", "limit")
    assert (new.parts_done, repo.claim_part(new, 1, "new-pass", 60)) == (0, True)


def test_a_restart_and_a_resumed_completion_write_audit_events_with_ids_and_counts_only(engine: Engine) -> None:
    AUD_ID = uuid.uuid4().hex  # audit rows are append-only: a unique run id keeps reruns apart
    repo = AiReadRepository(engine)
    state = open_read(repo, total=2, run_id=AUD_ID)
    assert repo.claim_part(state, 1, "w", 60) and repo.commit_part(state, 1, "w", {"found": []}, 1)
    open_read(repo, total=2, digest="changed", run_id=AUD_ID)  # parts_done was 1: discarded, audited
    again = open_read(repo, total=2, digest="changed", run_id=AUD_ID)  # pass 3 of the row
    for index in (1, 2):
        assert repo.claim_part(again, index, "w2", 60) and repo.commit_part(again, index, "w2", {"found": []}, 1)
    rows = run(_admin, "SELECT event_type, target_id, metadata FROM audit_logs "
                       "WHERE event_type LIKE 'ai_read_%' AND metadata ->> 'run_id' = $1 ORDER BY event_type", AUD_ID)
    assert [r["event_type"] for r in rows] == ["ai_read_restarted", "ai_read_resumed_completed"]
    import json as _json
    restarted, completed = (_json.loads(r["metadata"]) if isinstance(r["metadata"], str) else r["metadata"]
                            for r in rows)
    assert restarted["reason"] == "changed" and restarted["parts_discarded"] == 1 and rows[0]["target_id"] == "DOC-1"
    assert completed["parts_total"] == 2 and completed["passes"] >= 2
    assert set(restarted) | set(completed) <= {"run_id", "feature", "reason", "parts_discarded", "parts_total", "passes"}


def test_a_failed_audit_insert_never_rolls_back_the_last_commit(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import audit_log

    def broken(connection: Any, *args: Any, **kwargs: Any) -> None:
        connection.execute(text("SELECT 1 FROM no_such_table"))  # a real SQL error inside the transaction

    monkeypatch.setattr(audit_log, "write_audit_event_sync", broken)
    repo = AiReadRepository(engine)
    state = open_read(repo, total=1, run_id="RUN-NA")
    open_read(repo, total=1, run_id="RUN-NA")  # a second pass: its completion would be audited
    assert repo.claim_part(state, 1, "w", 60)
    assert repo.commit_part(state, 1, "w", {"found": []}, 3)  # kept, whatever the audit did
    kept = open_read(repo, total=1, run_id="RUN-NA")
    assert (kept.parts_done, kept.status) == (1, "complete")


def test_the_run_ending_closes_its_open_reads(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    open_read(repo, feature="routing", total=2)
    open_read(repo, feature="extraction", total=6)
    assert repo.end_reading(str(ORG_A), "RUN-1", "ended") == 2
    assert repo.end_reading(str(ORG_A), "RUN-1", "ended") == 0
    assert repo.end_reading(str(ORG_B), "RUN-1", "ended") == 0  # another organization's call changes nothing


def test_another_organization_sees_and_changes_nothing(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    open_read(repo, org=ORG_A)
    run(_admin, "INSERT INTO s1_processing_runs (run_id, org_id, engagement_id, document_id, requested_by, status) "
                "VALUES ('RUN-1', $1, 'ENG-1', 'DOC-1', 'r', 'queued')", ORG_A)
    with scoped(S1Scope.tenant(ORG_B)):
        assert repo.summaries_by_runs(["RUN-1"]) == {}
        assert repo.summaries_by_documents(["DOC-1"]) == {}
    with scoped(S1Scope.tenant(ORG_A)):
        assert [s.run_id for s in repo.summaries_by_runs(["RUN-1"])["RUN-1"]] == ["RUN-1"]
        assert "DOC-1" in repo.summaries_by_documents(["DOC-1"])
    foreign = open_read(repo, org=ORG_A)
    from dataclasses import replace

    other_org = replace(foreign, org_id=str(ORG_B))  # a caller of another organization naming this run
    assert not repo.claim_part(other_org, 1, "w", 60)
    assert repo.claim_part(foreign, 1, "w", 60)


def test_the_database_refuses_a_row_that_says_more_than_it_has(engine: Engine) -> None:
    repo = AiReadRepository(engine)
    open_read(repo)
    for statement in ("UPDATE s1_ai_reads SET parts_done = 3",  # more parts done than kept
                      "UPDATE s1_ai_reads SET status = 'stopped'",  # stopped with no reason
                      "UPDATE s1_ai_reads SET status = 'bogus'",
                      "UPDATE s1_ai_reads SET feature = 'other'"):
        with pytest.raises(asyncpg.exceptions.CheckViolationError):
            run(_admin, statement)


def test_the_app_role_cannot_delete_or_truncate_progress(engine: Engine) -> None:
    open_read(AiReadRepository(engine))

    async def delete(conn: Any) -> None:
        await conn.execute("DELETE FROM s1_ai_reads")

    async def as_app() -> None:
        conn = await asyncpg.connect(APP_URL)
        try:
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.tenant_id', $1, true)", str(ORG_A))
                await delete(conn)
        finally:
            await conn.close()

    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
        run(as_app)


def test_a_long_document_is_read_across_passes_on_the_real_store(engine: Engine) -> None:
    repo, ledger = AiReadRepository(engine), Ledger()
    scope = arp.ReadScope(repo, str(ORG_A), "ENG-1", "RUN-1", "DOC-1")
    single = AiExtraction(settings=settings(ai_window_pages=5), client_factory=lambda s: Scripted(answer),
                          ledger=Ledger(), clock=lambda: 0.0).assist(
        parser_output=parsed(LINES), extraction_result=result(candidate("activity_quantity")),
        extraction_targets=TARGETS, canonical_type_id=TYPE, file_name="bundle.pdf", org_id=str(ORG_A),
        engagement_id="ENG-1", started=0.0)
    calls = 0
    for _ in range(10):
        claude = Scripted(answer)
        service = AiExtraction(settings=settings(ai_window_pages=5), client_factory=lambda s: claude, ledger=ledger,
                               clock=lambda: 0.0 if len(claude.calls) < 2 else 10_000.0)
        outcome = service.assist(parser_output=parsed(LINES), extraction_result=result(candidate("activity_quantity")),
                                 extraction_targets=TARGETS, canonical_type_id=TYPE, file_name="bundle.pdf",
                                 org_id=str(ORG_A), engagement_id="ENG-1", started=0.0, progress=scope)
        calls += len(claude.calls)
        if not outcome.reading:
            break
    assert calls == 6 and len(ledger.rows) == 6
    assert outcome.result == single.result and outcome.warnings == single.warnings  # JSON round trip included
    row = run(_admin, "SELECT status, parts_done, parts_total, passes FROM s1_ai_reads WHERE run_id = 'RUN-1'")[0]
    assert (row["status"], row["parts_done"], row["parts_total"], row["passes"]) == ("complete", 6, 6, 3)


def test_a_sixty_record_log_is_read_across_passes_on_the_real_store(engine: Engine) -> None:
    from backend.tests.services import test_ai_record_fill as trf
    from backend.tests.services.test_ai_extraction import FakeClaude
    from backend.tests.services.test_ai_routing import FakeLedger

    parser_output, items = trf.fuel_log(60, empty_quantity=tuple(range(1, 61)))
    answers = [[trf.quantity_reading(parser_output, r) for r in range(20 * c + 1, 20 * c + 21)] for c in range(3)]
    org = str(ORG_A)

    def read_pass(claude: Any, store: Any, per_pass: int | None) -> Any:
        start = len(claude.calls)
        clock = (lambda: 0.0) if per_pass is None else (lambda: 0.0 if len(claude.calls) - start < per_pass else 10_000.0)
        service = AiExtraction(settings=settings(ai_monthly_cap_usd=100.0), client_factory=lambda s: claude,
                               ledger=FakeLedger(), clock=clock)
        return service.assist(
            parser_output=parser_output, extraction_result={"evidence_id": "EV-1", "document_id": "DOC-1",
                                                            "candidate_count": len(items), "items": items},
            extraction_targets=trf.TARGETS, canonical_type_id="CT-S1-UNLISTED-LOG", file_name="fuel-log.xlsx", org_id=org,
            engagement_id="ENG-1", started=0.0,
            progress=arp.ReadScope(store, org, "ENG-1", "RUN-1", "DOC-1") if store is not None else None)

    single = read_pass(FakeClaude(*answers), None, None)
    repo, claude = AiReadRepository(engine), FakeClaude(*answers)
    outcome = None
    for _ in range(10):
        outcome = read_pass(claude, repo, 1)
        if not outcome.reading:
            break
    assert outcome is not None and len(claude.calls) == 3 and outcome.suggested == 60
    assert outcome.result == single.result and outcome.warnings == single.warnings  # JSON round trip included
    row = run(_admin, "SELECT status, parts_done, parts_total, passes FROM s1_ai_reads WHERE run_id = 'RUN-1'")[0]
    assert (row["status"], row["parts_done"], row["parts_total"], row["passes"]) == ("complete", 3, 3, 3)


def test_an_ai_first_read_stops_and_resumes_on_the_real_store() -> None:
    """The AI-first read (feature ``ai_first``, migration 0061) keeps its parts, and the next pass calls only the rest."""

    from backend.tests.services.test_ai_first_extraction import ORG
    from backend.tests.services.test_ai_first_resume_parts import MONTHS, Pass, Ticking, full_read, replies
    from backend.tests.services.test_ai_routing import FakeLedger

    assert len(MONTHS) == 5
    run(_admin, "INSERT INTO organizations (id, name, slug) VALUES ($1, 'Org F', 'reads-org-f')", uuid.UUID(ORG))
    engine = create_engine(to_sync_url(APP_URL or ""), pool_size=6, max_overflow=0)
    try:
        repo = AiReadRepository(engine)
        ledger, clock = FakeLedger(), [0.0]
        with scoped(S1Scope.tenant(ORG)):
            Pass(repo, ledger).go(Ticking(*replies(), clock=clock, stop_after=2), clock)  # type: ignore[arg-type]
            saved = [row for row in run(_admin, "SELECT feature, parts_done, status FROM s1_ai_reads")]
            assert [(r["feature"], r["parts_done"], r["status"]) for r in saved] == [("ai_first", 2, "reading")]
            second = Ticking(*replies(2, 5), clock=[0.0])
            resumed = Pass(repo, ledger).go(second)  # type: ignore[arg-type]
        assert len(second.calls) == 3 and len(ledger.rows) == 5
        assert resumed.outcome.result == full_read().outcome.result
        assert [(r["parts_done"], r["status"]) for r in run(_admin, "SELECT parts_done, status FROM s1_ai_reads")] \
            == [(5, "complete")]
    finally:
        engine.dispose()
