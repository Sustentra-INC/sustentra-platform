"""Review decision persistence (PR7).

Provides in-memory and JSONL file-backed repositories for ``review_decision``
records. The JSONL repository writes one JSON object per line under the ignored
``local-data/`` tree. No database, ORM, or ``.env`` access is used.
"""

from __future__ import annotations

import copy
import json
import threading
from collections.abc import Callable
from contextlib import contextmanager
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Engine

from backend.app.domain.review import ReviewDecision
from backend.app.services.audit_log import write_audit_event_sync
from backend.app.repositories.s1_postgres import S1Table

DEFAULT_JSONL_PATH = "local-data/review-decisions/review_decisions.jsonl"


_DOCUMENT_LOCKS: dict[str, threading.RLock] = {}
_DOCUMENT_LOCKS_GUARD = threading.Lock()


def lock_key(document_id: str) -> str:
    """The key of the lock every writer of a document's decisions takes (the single Accept and accept-all)."""

    return f"review-decisions:{document_id}"


@contextmanager
def _document_lock(document_id: str):  # noqa: ANN202 - the stores that are not Postgres: one process, one lock
    with _DOCUMENT_LOCKS_GUARD:
        lock = _DOCUMENT_LOCKS.setdefault(document_id, threading.RLock())
    with lock:
        yield


def _to_dict(decision: ReviewDecision | dict) -> dict[str, Any]:
    if isinstance(decision, ReviewDecision):
        return decision.model_dump()
    if isinstance(decision, dict):
        return copy.deepcopy(decision)
    raise TypeError("decision must be a ReviewDecision or dict.")


class _BaseReviewDecisionRepository:
    """Shared query behavior expressed in terms of ``_records()``.

    Decisions are only ever added: a changed mind is a new decision, and the latest one wins.
    ``audits_atomically`` says whether ``save(decision, audit=...)`` writes the audit event in the
    same transaction as the decision (Postgres); stores that cannot (the files) ignore ``audit`` and
    the caller writes the event after the decision is saved.
    """

    audits_atomically = False

    def _records(self) -> list[dict]:  # pragma: no cover - abstract
        raise NotImplementedError

    def save(
        self, decision: ReviewDecision | dict, audit: dict[str, Any] | None = None
    ) -> dict:  # pragma: no cover - abstract
        raise NotImplementedError

    def save_many(
        self, decisions: Sequence[ReviewDecision | dict], audits: list[dict[str, Any]] | None = None
    ) -> list[dict]:
        """Save several decisions as one unit. Stores that audit atomically (Postgres) write the decisions and
        every event in one transaction: all or nothing. The others save one by one (``audits`` is ignored, the
        caller writes the events after, as for ``save``)."""

        return [self.save(decision) for decision in decisions]

    def run_locked(self, document_id: str, decide: Callable[[list[dict]], tuple[list[dict], list[dict], Any]]) -> Any:
        """Under the document's lock: read its decisions, let ``decide(decisions)`` say which records to add, which
        audit events go with them and what to answer (``(records, events, answer)``), add the records, answer. Nobody
        else adds a decision to the document between the read and the add. Postgres does it in one transaction with
        the events (see its override); these stores ignore ``events``: the caller writes them after, as for ``save``."""

        with _document_lock(document_id):
            records, _events, answer = decide(self.list_by_document(document_id))
            if records:
                self.save_many(records)
            return answer

    def list_all(self) -> list[dict]:
        return list(self._records())

    def list_by_evidence(self, evidence_id: str) -> list[dict]:
        return [r for r in self._records() if r.get("evidence_id") == evidence_id]

    def list_by_document(self, document_id: str) -> list[dict]:
        return [r for r in self._records() if r.get("document_id") == document_id]

    def list_by_candidate(self, candidate_id: str) -> list[dict]:
        return [r for r in self._records() if r.get("candidate_id") == candidate_id]

    def list_by_documents(self, document_ids: list[str]) -> dict[str, list[dict]]:
        """The decisions of many documents in one read, oldest first, by document id (every id is a key)."""

        wanted = set(document_ids)
        grouped: dict[str, list[dict]] = {document_id: [] for document_id in document_ids}
        for record in self._records():
            if record.get("document_id") in wanted:
                grouped[record["document_id"]].append(record)
        return grouped

    def engagement_stamp(self, engagement_id: str) -> str:
        """Changes whenever a decision is added (decisions are only ever added). The file stores do not index by
        engagement, so this counts every decision: a change elsewhere only costs a recalculation."""

        return str(len(self._records()))

    def get_latest_by_candidate(self, candidate_id: str) -> dict | None:
        matches = self.list_by_candidate(candidate_id)
        return matches[-1] if matches else None

    def get_latest_by_field(self, evidence_id: str, field_name: str) -> dict | None:
        matches = [
            r
            for r in self._records()
            if r.get("evidence_id") == evidence_id and r.get("field_name") == field_name
        ]
        return matches[-1] if matches else None


class InMemoryReviewDecisionRepository(_BaseReviewDecisionRepository):
    """Non-persistent repository, primarily for tests and transient use."""

    def __init__(self) -> None:
        self._store: list[dict] = []

    def _records(self) -> list[dict]:
        return [copy.deepcopy(record) for record in self._store]

    def save(self, decision: ReviewDecision | dict, audit: dict[str, Any] | None = None) -> dict:
        record = _to_dict(decision)
        with _document_lock(str(record.get("document_id"))):
            self._store.append(copy.deepcopy(record))
        return record


class JsonlReviewDecisionRepository(_BaseReviewDecisionRepository):
    """File-backed repository writing one review decision JSON per line."""

    def __init__(self, path: str | Path = DEFAULT_JSONL_PATH) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def _records(self) -> list[dict]:
        if not self._path.exists():
            return []
        records: list[dict] = []
        for line in self._path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                records.append(json.loads(stripped))
        return records

    def save(self, decision: ReviewDecision | dict, audit: dict[str, Any] | None = None) -> dict:
        record = _to_dict(decision)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with _document_lock(str(record.get("document_id"))), self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record


class PostgresReviewDecisionRepository(_BaseReviewDecisionRepository):
    """The app role may only SELECT and INSERT on this table (migration 0025): there is no update
    or delete here, and none to add."""

    audits_atomically = True

    def __init__(self, engine: Engine | None = None) -> None:
        self._table = S1Table("s1_review_decisions", engine=engine)

    def _records(self) -> list[dict]:
        return self._table.select()

    def save(self, decision: ReviewDecision | dict, audit: dict[str, Any] | None = None) -> dict:
        """Insert the decision; with ``audit`` (keyword arguments of ``write_audit_event_sync``) the
        event commits in the same transaction, so neither is saved without the other."""

        record = _to_dict(decision)
        also = None if audit is None else (lambda connection: write_audit_event_sync(connection, **audit))
        self._table.insert(record, also=also, lock_key=lock_key(str(record.get("document_id"))))
        return record

    def run_locked(self, document_id: str, decide: Callable[[list[dict]], tuple[list[dict], list[dict], Any]]) -> Any:
        """One transaction: take the document's lock, read its decisions, ``decide``, insert the records and write
        the events, all or nothing."""

        with self._table.locked(lock_key(document_id)) as connection:
            records, events, answer = decide(self._table.select_on(connection, document_id=document_id))
            if records:
                def write_events(c: Any) -> None:
                    for event in events:
                        write_audit_event_sync(c, **event)

                self._table.insert_many_on(connection, records, also=write_events)
            return answer

    def save_many(
        self, decisions: Sequence[ReviewDecision | dict], audits: list[dict[str, Any]] | None = None
    ) -> list[dict]:
        """Insert every decision and write every event in one transaction: neither is saved without the others."""

        records = [_to_dict(decision) for decision in decisions]
        events = list(audits or [])

        def write_events(connection: Any) -> None:
            for event in events:
                write_audit_event_sync(connection, **event)

        self._table.insert_many(records, also=write_events)
        return records

    def list_by_evidence(self, evidence_id: str) -> list[dict]:
        return self._table.select(evidence_id=evidence_id)

    def list_by_document(self, document_id: str) -> list[dict]:
        return self._table.select(document_id=document_id)

    def list_by_candidate(self, candidate_id: str) -> list[dict]:
        return self._table.select(candidate_id=candidate_id)

    def list_by_documents(self, document_ids: list[str]) -> dict[str, list[dict]]:
        return self._table.select_grouped("document_id", document_ids)

    def engagement_stamp(self, engagement_id: str) -> str:
        return self._table.engagement_stamp(engagement_id)

    def get_latest_by_candidate(self, candidate_id: str) -> dict | None:
        return self._table.latest(candidate_id=candidate_id)

    def get_latest_by_field(self, evidence_id: str, field_name: str) -> dict | None:
        return self._table.latest(evidence_id=evidence_id, field_name=field_name)
