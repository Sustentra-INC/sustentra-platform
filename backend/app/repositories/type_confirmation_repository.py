"""A person's confirmation of a document's type (migration 0055, ``s1_document_type_confirmations``).

When Sustentra's AI double-check read another type than the rules did, the document's values wait (flag
``type_unconfirmed``) until a person confirms the type. One row per (organization, document, canonical type): a re-read
as the same type stays confirmed, a re-read as another type does not. Rows are only added: a second confirmation of the
same type changes nothing and is reported as not created.

Three implementations with the same interface, as the other S1 stores: ``PostgresTypeConfirmationRepository`` (in the
organization's own scope, RLS), ``JsonlTypeConfirmationRepository`` (an append-only file) and
``InMemoryTypeConfirmationRepository`` (tests).
"""

from __future__ import annotations

import copy
import json
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.app.core.db import get_sync_engine, tenant_transaction
from backend.app.core.s1_scope import S1Scope

DEFAULT_JSONL_PATH = "local-data/type-confirmations/type_confirmations.jsonl"

Pair = tuple[str, str]  # (document id, canonical type id)


def _record(org_id: str, engagement_id: str, document_id: str, canonical_type_id: str, confirmed_by: str,
            confirmed_at: str) -> dict[str, Any]:
    return {"org_id": str(org_id).lower(), "engagement_id": engagement_id, "document_id": document_id,
            "canonical_type_id": canonical_type_id, "confirmed_by": confirmed_by, "confirmed_at": confirmed_at}


class InMemoryTypeConfirmationRepository:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._lock = threading.Lock()

    def confirm(self, *, org_id: str, engagement_id: str, document_id: str, canonical_type_id: str,
                confirmed_by: str) -> tuple[dict[str, Any], bool]:
        key = (str(org_id).lower(), document_id, canonical_type_id)
        with self._lock:
            if key in self._rows:
                return copy.deepcopy(self._rows[key]), False
            row = _record(org_id, engagement_id, document_id, canonical_type_id, confirmed_by,
                          datetime.now(UTC).isoformat())
            self._rows[key] = row
            return copy.deepcopy(row), True

    def get(self, org_id: str, document_id: str, canonical_type_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._rows.get((str(org_id).lower(), document_id, canonical_type_id))
            return copy.deepcopy(row)

    def confirmed_pairs(self, org_id: str, document_ids: list[str]) -> set[Pair]:
        wanted = set(document_ids)
        with self._lock:
            return {(d, t) for (o, d, t) in self._rows if o == str(org_id).lower() and d in wanted}


class JsonlTypeConfirmationRepository:
    """An append-only file: the first line for a key is the confirmation, later lines for it are never written."""

    def __init__(self, path: str | Path = DEFAULT_JSONL_PATH) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def _records(self) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        out: list[dict[str, Any]] = []
        for line in self._path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a damaged line is skipped, not fatal
            if isinstance(row, dict):
                out.append(row)
        return out

    def get(self, org_id: str, document_id: str, canonical_type_id: str) -> dict[str, Any] | None:
        with self._lock:
            for row in self._records():
                if (str(row.get("org_id", "")).lower(), row.get("document_id"), row.get("canonical_type_id")) \
                        == (str(org_id).lower(), document_id, canonical_type_id):
                    return row
        return None

    def confirm(self, *, org_id: str, engagement_id: str, document_id: str, canonical_type_id: str,
                confirmed_by: str) -> tuple[dict[str, Any], bool]:
        with self._lock:
            existing = None
            for row in self._records():
                if (str(row.get("org_id", "")).lower(), row.get("document_id"), row.get("canonical_type_id")) \
                        == (str(org_id).lower(), document_id, canonical_type_id):
                    existing = row
                    break
            if existing is not None:
                return existing, False
            row = _record(org_id, engagement_id, document_id, canonical_type_id, confirmed_by,
                          datetime.now(UTC).isoformat())
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            return row, True

    def confirmed_pairs(self, org_id: str, document_ids: list[str]) -> set[Pair]:
        wanted = set(document_ids)
        with self._lock:
            return {(r["document_id"], r["canonical_type_id"]) for r in self._records()
                    if str(r.get("org_id", "")).lower() == str(org_id).lower() and r.get("document_id") in wanted}


_INSERT = text(
    "INSERT INTO s1_document_type_confirmations (org_id, engagement_id, document_id, canonical_type_id, confirmed_by) "
    "VALUES (:org_id, :engagement_id, :document_id, :canonical_type_id, :confirmed_by) "
    "ON CONFLICT (org_id, document_id, canonical_type_id) DO NOTHING RETURNING confirmed_at"
)
_GET = text(
    "SELECT org_id, engagement_id, document_id, canonical_type_id, confirmed_by, confirmed_at "
    "FROM s1_document_type_confirmations "
    "WHERE org_id = :org_id AND document_id = :document_id AND canonical_type_id = :canonical_type_id"
)
_PAIRS = text(
    "SELECT document_id, canonical_type_id FROM s1_document_type_confirmations "
    "WHERE org_id = :org_id AND document_id = ANY(:ids)"
)


def _row(row: Any) -> dict[str, Any]:
    values = dict(row._mapping)
    return _record(str(values["org_id"]), values["engagement_id"], values["document_id"], values["canonical_type_id"],
                   values["confirmed_by"], values["confirmed_at"].isoformat())


class PostgresTypeConfirmationRepository:
    """``s1_document_type_confirmations``, in the organization's own scope: every call is one short transaction."""

    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine

    def _of(self, org_id: str) -> Any:
        return tenant_transaction(S1Scope.tenant(org_id), self._engine or get_sync_engine())

    def confirm(self, *, org_id: str, engagement_id: str, document_id: str, canonical_type_id: str,
                confirmed_by: str) -> tuple[dict[str, Any], bool]:
        key = {"org_id": uuid.UUID(str(org_id)), "document_id": document_id, "canonical_type_id": canonical_type_id}
        with self._of(org_id) as connection:
            created = connection.execute(_INSERT, {**key, "engagement_id": engagement_id,
                                                   "confirmed_by": confirmed_by}).first() is not None
            row = connection.execute(_GET, key).first()
        assert row is not None
        return _row(row), created

    def get(self, org_id: str, document_id: str, canonical_type_id: str) -> dict[str, Any] | None:
        with self._of(org_id) as connection:
            row = connection.execute(_GET, {"org_id": uuid.UUID(str(org_id)), "document_id": document_id,
                                            "canonical_type_id": canonical_type_id}).first()
        return _row(row) if row is not None else None

    def confirmed_pairs(self, org_id: str, document_ids: list[str]) -> set[Pair]:
        if not document_ids:
            return set()
        with self._of(org_id) as connection:
            rows = connection.execute(_PAIRS, {"org_id": uuid.UUID(str(org_id)), "ids": list(document_ids)}).all()
        return {(r.document_id, r.canonical_type_id) for r in rows}
