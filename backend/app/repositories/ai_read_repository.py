"""Saved progress of Sustentra's AI reads of a document, across reader passes (migration 0041, ``s1_ai_reads``).

One row per (processing run, feature): which parts are read, what each verified to, the carried header, the cost so
far, and whether the read is still going (``reading``), whole (``complete``) or ended early (``stopped``, with the
reason). See ``services/ai_read_progress.py`` for how the reads use it.

Two implementations with the same interface: ``AiReadRepository`` (Postgres, on the sync engine, in the run's own
organization scope) and ``InMemoryAiReadRepository`` (the same rules, for tests).

The rules both keep:

* ``open`` creates the row, or returns it; a row whose input digest or part count differs, or whose saved parts are unusable (``reset``), is started again
  (empty), and the discard is audited (best effort, in a savepoint).
* ``claim_part``, ``commit_part`` and ``finish`` are all fenced on the digest the caller opened the row with: a pass
  of an older version that overlaps a newer one changes nothing.
* ``claim_part(index)`` succeeds only for the next part (``parts_done == index - 1``) and only when nobody holds a live
  claim on the row: one worker at a time pays for a part. The claim is a lease (``claim_expires_at``).
* ``commit_part`` is fenced on that claim: it appends the part and clears the claim, or does nothing (returns False)
  when the caller no longer holds it. A part is committed at most once.
* ``finish`` ends a ``reading`` row as ``complete`` or ``stopped``; a row that is not ``reading`` is never changed.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.app.core.db import get_sync_engine, tenant_transaction
from backend.app.core.s1_scope import S1Scope, current_scope

logger = logging.getLogger("sustentra.ai_read_repository")

READING, COMPLETE, STOPPED = "reading", "complete", "stopped"


@dataclass(frozen=True)
class ReadState:
    run_id: str
    feature: str
    org_id: str
    engagement_id: str
    document_id: str
    input_digest: str
    parts_total: int
    parts_done: int = 0
    status: str = READING
    stop_reason: str | None = None
    cost_microusd: int = 0
    passes: int = 0
    header: str | None = None
    parts: tuple[dict[str, Any], ...] = ()
    created_at: datetime | None = None
    updated_at: datetime | None = None


_COLUMNS = ("run_id", "feature", "org_id", "engagement_id", "document_id", "input_digest", "parts_total", "parts_done",
            "status", "stop_reason", "cost_microusd", "passes", "header", "parts", "created_at", "updated_at")


def _state(row: Any) -> ReadState:
    values = dict(row._mapping)
    parts = values.get("parts")
    parts = json.loads(parts) if isinstance(parts, str) else parts
    # Kept as saved, whatever its shape: a corrupt row is caught by ``ai_read_progress.open_log`` and started again.
    values["parts"] = tuple(parts) if isinstance(parts, list) else ()
    values["org_id"] = str(values["org_id"])
    return ReadState(**{name: values[name] for name in _COLUMNS})


_INSERT = text(
    "INSERT INTO s1_ai_reads (run_id, feature, org_id, engagement_id, document_id, input_digest, parts_total, header) "
    "VALUES (:run_id, :feature, :org_id, :engagement_id, :document_id, :input_digest, :parts_total, :header) "
    "ON CONFLICT (run_id, feature) DO NOTHING"
)
_LOCK = text("SELECT * FROM s1_ai_reads WHERE run_id = :run_id AND feature = :feature FOR UPDATE")
_RESET = text(
    "UPDATE s1_ai_reads SET input_digest = :input_digest, parts_total = :parts_total, parts_done = 0, "
    "parts = '[]'::jsonb, cost_microusd = 0, status = 'reading', stop_reason = NULL, header = :header, "
    "claim_index = NULL, claim_by = NULL, claim_expires_at = NULL, updated_at = now() "
    "WHERE run_id = :run_id AND feature = :feature"
)
_PASS = text("UPDATE s1_ai_reads SET passes = passes + 1, updated_at = now() "
             "WHERE run_id = :run_id AND feature = :feature RETURNING *")
_CLAIM = text(
    "UPDATE s1_ai_reads SET claim_index = :index, claim_by = :worker, "
    "claim_expires_at = now() + make_interval(secs => :ttl), updated_at = now() "
    "WHERE run_id = :run_id AND feature = :feature AND status = 'reading' AND parts_done = :index - 1 "
    "AND :index <= parts_total AND input_digest = :digest "
    "AND (claim_by IS NULL OR claim_expires_at < now() OR claim_by = :worker) RETURNING parts_done"
)
_COMMIT = text(
    "UPDATE s1_ai_reads SET parts = parts || jsonb_build_array(CAST(:payload AS jsonb)), "
    "parts_done = parts_done + 1, cost_microusd = cost_microusd + :cost, "
    "status = CASE WHEN parts_done + 1 >= parts_total THEN 'complete' ELSE status END, "
    "claim_index = NULL, claim_by = NULL, claim_expires_at = NULL, updated_at = now() "
    "WHERE run_id = :run_id AND feature = :feature AND status = 'reading' AND parts_done = :index - 1 "
    "AND input_digest = :digest AND claim_by = :worker AND claim_index = :index "
    "RETURNING parts_done, parts_total, passes, status"
)
_FINISH = text(
    "UPDATE s1_ai_reads SET status = :status, stop_reason = :reason, cost_microusd = cost_microusd + :cost, "
    "claim_index = NULL, claim_by = NULL, "
    "claim_expires_at = NULL, updated_at = now() "
    "WHERE run_id = :run_id AND feature = :feature AND status = 'reading' AND input_digest = :digest "
    "AND (claim_by IS NULL OR claim_expires_at < now() OR claim_by = :worker) "
    "RETURNING parts_done, parts_total, passes"
)
_END = text(
    "UPDATE s1_ai_reads SET status = 'stopped', stop_reason = :reason, claim_index = NULL, claim_by = NULL, "
    "claim_expires_at = NULL, updated_at = now() WHERE run_id = :run_id AND status = 'reading'"
)
_BY_RUNS = text("SELECT * FROM s1_ai_reads WHERE run_id = ANY(:ids) ORDER BY run_id, feature")
# A document shows the reads of its newest processing run only: a newer run that kept none leaves the field out
# rather than showing an older run's progress.
_BY_DOCUMENTS = text(
    "SELECT r.* FROM s1_ai_reads r WHERE r.document_id = ANY(:ids) AND r.run_id = ("
    "SELECT p.run_id FROM s1_processing_runs p WHERE p.document_id = r.document_id AND p.org_id = r.org_id "
    "ORDER BY p.created_at DESC, p.run_id DESC LIMIT 1) ORDER BY r.document_id, r.feature"
)


def _audit(connection: Any, event_type: str, state: ReadState, metadata: dict[str, Any]) -> None:
    """An audit event in the same transaction: ids and counts only (no engagement id, so it stays out of the
    engagement's activity feed)."""

    from backend.app.services.audit_log import write_audit_event_sync

    try:
        with connection.begin_nested():  # a savepoint: a failed audit insert never rolls back the part just committed
            write_audit_event_sync(connection, event_type, org_id=state.org_id, target_type="document",
                                   target_id=state.document_id,
                                   metadata={"run_id": state.run_id, "feature": state.feature, **metadata})
    except Exception as exc:  # best effort: the read's own record matters more than its audit line
        logger.warning("ai read audit not written (%s)", type(exc).__name__)


class AiReadRepository:
    """``s1_ai_reads`` in Postgres. Every call is one short transaction."""

    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine

    def _of(self, org_id: str) -> Any:
        return tenant_transaction(S1Scope.tenant(org_id), self._engine or get_sync_engine())

    def open(self, *, org_id: str, engagement_id: str, run_id: str, document_id: str, feature: str, digest: str,
             parts_total: int, header: str | None, reset: bool = False) -> ReadState:
        """``reset``: start the row again whatever it holds (its saved parts were found unusable)."""

        key = {"run_id": run_id, "feature": feature}
        with self._of(org_id) as connection:
            connection.execute(_INSERT, {**key, "org_id": uuid.UUID(str(org_id)), "engagement_id": engagement_id,
                                         "document_id": document_id, "input_digest": digest,
                                         "parts_total": parts_total, "header": header})
            row = connection.execute(_LOCK, key).first()
            assert row is not None
            current = _state(row)
            if reset or current.input_digest != digest or current.parts_total != parts_total:
                connection.execute(_RESET, {**key, "input_digest": digest, "parts_total": parts_total,
                                            "header": header})
                if current.parts_done:  # saved parts were thrown away: say so (ids and counts only)
                    _audit(connection, "ai_read_restarted", current,
                           {"reason": "unusable" if reset else "changed", "parts_discarded": current.parts_done,
                            "parts_total": parts_total})
            row = connection.execute(_PASS, key).first()
        assert row is not None
        return _state(row)

    def claim_part(self, state: ReadState, index: int, worker: str, ttl_seconds: float) -> bool:
        with self._of(state.org_id) as connection:
            row = connection.execute(_CLAIM, {"run_id": state.run_id, "feature": state.feature, "index": index,
                                              "worker": worker, "ttl": ttl_seconds,
                                              "digest": state.input_digest}).first()
        return row is not None

    def commit_part(self, state: ReadState, index: int, worker: str, payload: dict[str, Any],
                    cost_microusd: int) -> bool:
        with self._of(state.org_id) as connection:
            row = connection.execute(_COMMIT, {
                "run_id": state.run_id, "feature": state.feature, "index": index, "worker": worker,
                "payload": json.dumps(payload, ensure_ascii=False, default=str),
                "cost": int(cost_microusd), "digest": state.input_digest}).first()
            if row is not None and row.status == COMPLETE and row.passes > 1:
                _audit(connection, "ai_read_resumed_completed", state,
                       {"parts_total": row.parts_total, "passes": row.passes})
        return row is not None

    def finish(self, state: ReadState, worker: str, status: str, reason: str | None, cost_microusd: int = 0) -> bool:
        with self._of(state.org_id) as connection:
            row = connection.execute(_FINISH, {"run_id": state.run_id, "feature": state.feature, "status": status,
                                               "reason": reason, "worker": worker,
                                               "cost": int(cost_microusd), "digest": state.input_digest}).first()
            if row is not None and status == COMPLETE and row.passes > 1:
                _audit(connection, "ai_read_resumed_completed", state,
                       {"parts_total": row.parts_total, "passes": row.passes})
        return row is not None

    def end_reading(self, org_id: str, run_id: str, reason: str) -> int:
        """Close every read of the run that is still ``reading`` (the run is over). Returns how many."""

        with self._of(org_id) as connection:
            return int(connection.execute(_END, {"run_id": run_id, "reason": reason}).rowcount or 0)

    def summaries_by_runs(self, run_ids: list[str]) -> dict[str, list[ReadState]]:
        """Each run's reads (in the bound request scope: RLS keeps them to the caller's organization)."""

        grouped: dict[str, list[ReadState]] = {}
        if not run_ids:
            return grouped
        with tenant_transaction(current_scope(), self._engine or get_sync_engine()) as connection:
            rows = connection.execute(_BY_RUNS, {"ids": list(run_ids)}).all()
        for row in rows:
            state = _state(row)
            grouped.setdefault(state.run_id, []).append(state)
        return grouped

    def summaries_by_documents(self, document_ids: list[str]) -> dict[str, list[ReadState]]:
        """Each document's reads of its latest run (bound request scope)."""

        grouped: dict[str, list[ReadState]] = {}
        if not document_ids:
            return grouped
        with tenant_transaction(current_scope(), self._engine or get_sync_engine()) as connection:
            rows = connection.execute(_BY_DOCUMENTS, {"ids": list(document_ids)}).all()
        for row in rows:
            state = _state(row)
            grouped.setdefault(state.document_id, []).append(state)
        return grouped


@dataclass
class _Row:
    state: ReadState
    claim_index: int | None = None
    claim_by: str | None = None
    claim_expires_at: datetime | None = None
    seq: int = field(default=0)


class InMemoryAiReadRepository:
    """The same rules in memory. ``clock`` stands in for the database's now()."""

    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._rows: dict[tuple[str, str], _Row] = {}
        self._seq = 0
        self._lock = threading.RLock()

    def open(self, *, org_id: str, engagement_id: str, run_id: str, document_id: str, feature: str, digest: str,
             parts_total: int, header: str | None, reset: bool = False) -> ReadState:
        with self._lock:
            now = self._clock()
            row = self._rows.get((run_id, feature))
            if row is None:
                self._seq += 1
                row = _Row(ReadState(run_id, feature, str(org_id), engagement_id, document_id, digest, parts_total,
                                     header=header, created_at=now, updated_at=now), seq=self._seq)
                self._rows[(run_id, feature)] = row
            elif reset or row.state.input_digest != digest or row.state.parts_total != parts_total:
                row.state = replace(row.state, input_digest=digest, parts_total=parts_total, parts_done=0, parts=(),
                                    cost_microusd=0, status=READING, stop_reason=None, header=header, updated_at=now)
                row.claim_index = row.claim_by = row.claim_expires_at = None
            row.state = replace(row.state, passes=row.state.passes + 1, updated_at=now)
            return row.state

    def _row(self, state: ReadState) -> _Row | None:
        row = self._rows.get((state.run_id, state.feature))
        return row if row is not None and row.state.org_id == state.org_id else None

    def claim_part(self, state: ReadState, index: int, worker: str, ttl_seconds: float) -> bool:
        with self._lock:
            row = self._row(state)
            now = self._clock()
            if row is None or row.state.status != READING or row.state.parts_done != index - 1 \
                    or index > row.state.parts_total or row.state.input_digest != state.input_digest:
                return False
            if row.claim_by not in (None, worker) and row.claim_expires_at is not None and row.claim_expires_at >= now:
                return False
            row.claim_index, row.claim_by = index, worker
            row.claim_expires_at = now + timedelta(seconds=ttl_seconds)
            return True

    def commit_part(self, state: ReadState, index: int, worker: str, payload: dict[str, Any],
                    cost_microusd: int) -> bool:
        with self._lock:
            row = self._row(state)
            if row is None or row.state.status != READING or row.state.parts_done != index - 1 \
                    or row.claim_by != worker or row.claim_index != index \
                    or row.state.input_digest != state.input_digest:
                return False
            current = row.state
            done = current.parts_done + 1
            row.state = replace(current, parts=(*current.parts, json.loads(json.dumps(payload, default=str))),
                                parts_done=done, cost_microusd=current.cost_microusd + int(cost_microusd),
                                status=COMPLETE if done >= current.parts_total else READING,
                                updated_at=self._clock())
            row.claim_index = row.claim_by = row.claim_expires_at = None
            return True

    def finish(self, state: ReadState, worker: str, status: str, reason: str | None, cost_microusd: int = 0) -> bool:
        with self._lock:
            row = self._row(state)
            if row is None or row.state.status != READING or row.state.input_digest != state.input_digest:
                return False
            if row.claim_by not in (None, worker) and row.claim_expires_at is not None \
                    and row.claim_expires_at >= self._clock():
                return False
            row.state = replace(row.state, status=status, stop_reason=reason,
                                cost_microusd=row.state.cost_microusd + int(cost_microusd), updated_at=self._clock())
            row.claim_index = row.claim_by = row.claim_expires_at = None
            return True

    def end_reading(self, org_id: str, run_id: str, reason: str) -> int:
        with self._lock:
            closed = 0
            for (rid, _feature), row in self._rows.items():
                if rid == run_id and row.state.org_id == str(org_id) and row.state.status == READING:
                    row.state = replace(row.state, status=STOPPED, stop_reason=reason, updated_at=self._clock())
                    row.claim_index = row.claim_by = row.claim_expires_at = None
                    closed += 1
            return closed

    def get(self, run_id: str, feature: str) -> ReadState | None:
        with self._lock:
            row = self._rows.get((run_id, feature))
            return row.state if row else None

    def summaries_by_runs(self, run_ids: list[str]) -> dict[str, list[ReadState]]:
        with self._lock:
            grouped: dict[str, list[ReadState]] = {}
            for (run_id, _feature), row in sorted(self._rows.items()):
                if run_id in run_ids:
                    grouped.setdefault(run_id, []).append(row.state)
            return grouped

    def summaries_by_documents(self, document_ids: list[str]) -> dict[str, list[ReadState]]:
        # Picks the document's newest progress row, not its newest processing run (it knows no runs), so "a newer run
        # that kept none hides an older run's progress" is covered only by the database test (``_BY_DOCUMENTS``).
        with self._lock:
            latest: dict[str, tuple[int, str]] = {}
            for (run_id, _feature), row in self._rows.items():
                doc = row.state.document_id
                if doc in document_ids and (doc not in latest or row.seq > latest[doc][0]):
                    latest[doc] = (row.seq, run_id)
            grouped: dict[str, list[ReadState]] = {}
            for (run_id, _feature), row in sorted(self._rows.items()):
                if latest.get(row.state.document_id, (0, ""))[1] == run_id:
                    grouped.setdefault(row.state.document_id, []).append(row.state)
            return grouped
