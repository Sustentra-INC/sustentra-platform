from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Engine
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.app.domain.document import Document
from backend.app.repositories.s1_postgres import S1Table, upload_lock

DEFAULT_JSONL_PATH = "local-data/documents/documents.jsonl"
ORIGINAL_INDEX = "uq_s1_documents_one_original_per_content"  # migration 0059


class OriginalTaken(Exception):
    """Another document of the engagement already holds these bytes as the original (B6): the document being saved
    must be saved as its exact copy instead. Raised by ``save`` of the Postgres store when the unique index says so."""


class AttachmentAlreadyAdded(Exception):
    """The email already has a document for this attachment (B7): the same ``parent_document_id`` and
    ``parent_attachment_key``. In Postgres the unique index says so; the file stores check before they append."""


ATTACHMENT_INDEX = "ux_s1_documents_parent_attachment"


def _latest_versions(records: Iterable[dict]) -> list[dict]:
    """The store is append-only (a status change appends a new version): keep the
    newest version of each document, in upload order."""

    latest: dict[str, dict] = {}
    for record in records:
        latest[str(record.get("document_id"))] = record  # first insert fixes the order; later ones update
    return list(latest.values())


def _to_dict(document: Document | dict) -> dict[str, Any]:
    if isinstance(document, Document):
        return document.model_dump()
    if isinstance(document, dict):
        return copy.deepcopy(document)
    raise TypeError("document must be a Document or dict.")


def _same_owner(a: Any, b: Any) -> bool:
    return (None if a in (None, "") else str(a).lower()) == (None if b in (None, "") else str(b).lower())


class _BaseDocumentRepository:
    def _records(self) -> list[dict]:  # pragma: no cover - abstract
        raise NotImplementedError

    def save(self, document: Document | dict) -> dict:  # pragma: no cover - abstract
        raise NotImplementedError

    def list_all(self) -> list[dict]:
        return list(self._records())

    def list_by_engagement(self, engagement_id: str) -> list[dict]:
        return _latest_versions(r for r in self._records() if r.get("engagement_id") == engagement_id)

    def list_by_evidence(self, evidence_id: str) -> list[dict]:
        return _latest_versions(r for r in self._records() if r.get("evidence_id") == evidence_id)

    def list_by_batch(self, batch_id: str) -> list[dict]:
        return _latest_versions(r for r in self._records() if r.get("batch_id") == batch_id)

    def _refuse_second_attachment(self, record: dict) -> None:
        key = record.get("parent_attachment_key")
        if not key:
            return
        for other in self.list_by_parent(str(record.get("parent_document_id"))):
            if other.get("parent_attachment_key") == key and other.get("document_id") != record.get("document_id"):
                raise AttachmentAlreadyAdded(key)

    def list_by_parent(self, parent_document_id: str) -> list[dict]:
        """The documents split off one file (``parent_document_id``), oldest first."""

        return _latest_versions(r for r in self._records() if r.get("parent_document_id") == parent_document_id)

    def engagement_stamp(self, engagement_id: str) -> str:
        """Changes whenever a document of the engagement is added or replaced (a new status, a new file name)."""

        rows = self.list_by_engagement(engagement_id)
        return hashlib.md5(json.dumps(rows, sort_keys=True, default=str).encode("utf-8"), usedforsecurity=False).hexdigest()

    def get_by_id(self, document_id: str) -> dict | None:
        for record in reversed(self._records()):
            if record.get("document_id") == document_id:
                return record
        return None

    def get_latest_by_evidence(self, evidence_id: str) -> dict | None:
        matches = self.list_by_evidence(evidence_id)
        return matches[-1] if matches else None

    def get_by_client_upload_id(self, engagement_id: str, org_id: str | None, client_upload_id: str) -> dict | None:
        """The document this organization's engagement already stored for that upload id, if any.
        Never matches another organization's or engagement's document."""

        for record in self.list_by_engagement(engagement_id):
            if (record.get("client_upload_id") == client_upload_id and _same_owner(record.get("org_id"), org_id)
                    and not record.get("upload_discarded")):
                return record
        return None

    def find_original_by_content(self, engagement_id: str, org_id: str | None, content_sha256: str) -> dict | None:
        """The first document of this organization's engagement stored with exactly these bytes that is not itself a
        copy (the original), or None. Never matches another organization's or engagement's document."""

        for record in self.list_by_engagement(engagement_id):
            if (record.get("content_sha256") == content_sha256 and not record.get("exact_duplicate_of")
                    and _same_owner(record.get("org_id"), org_id)):
                return record
        return None

    def exact_copies(self, engagement_id: str) -> dict[str, str]:
        """document id -> the document it is a byte-identical copy of, for the engagement's documents (B6)."""

        return {str(r["document_id"]): ("retired:" if r.get("split_retired") else "") + str(r["exact_duplicate_of"])
                for r in self.list_by_engagement(engagement_id) if r.get("exact_duplicate_of")}

    def update_processing_status(self, document_id: str, processing_status: str) -> dict:
        """Set the status and nothing else: a read still running on a part that was retired meanwhile cannot write its old
        copy of the record back over the retirement."""

        return self.patch(document_id, {"processing_status": processing_status})

    def patch(self, document_id: str, fields: dict[str, Any]) -> dict:
        """Set only ``fields`` on a document, leaving every other field as it now stands. Raises ``KeyError`` when the
        document is not there. (The Postgres store does it in one statement; the others read and save.)"""

        existing = self.get_by_id(document_id)
        if existing is None:
            raise KeyError(f"Document not found: {document_id}")
        return self.save({**copy.deepcopy(existing), **fields})


class InMemoryDocumentRepository(_BaseDocumentRepository):
    def __init__(self) -> None:
        self._store: list[dict] = []

    def _records(self) -> list[dict]:
        return [copy.deepcopy(record) for record in self._store]

    def save(self, document: Document | dict) -> dict:
        record = _to_dict(document)
        self._refuse_second_attachment(record)
        self._store.append(copy.deepcopy(record))
        return record


class JsonlDocumentRepository(_BaseDocumentRepository):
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

    def save(self, document: Document | dict) -> dict:
        record = _to_dict(document)
        self._refuse_second_attachment(record)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record


# Where a read, a value, a decision, a note, a sign-off or a request link of a document is kept.
_TABLES_NAMING_A_DOCUMENT = (
    "s1_processing_runs", "s1_pipeline_runs", "s1_extraction_results", "s1_review_decisions", "s1_approved_evidence",
    "s1_document_type_confirmations", "workpaper_items", "tasks", "engagement_signoffs", "request_replies",
    "inquiry_uploads",
)


class PostgresDocumentRepository(_BaseDocumentRepository):
    """s1_documents: one row per document, replaced by each save (a status change), so it
    keeps its place in upload order. ``list_all`` gives each document once."""

    def __init__(self, engine: Engine | None = None) -> None:
        self._table = S1Table("s1_documents", unique="document_id", engine=engine)

    def _records(self) -> list[dict]:
        return self._table.select()

    def save(self, document: Document | dict) -> dict:
        record = _to_dict(document)
        try:
            self._table.insert(record)
        except IntegrityError as exc:
            if ORIGINAL_INDEX in str(exc.orig):
                raise OriginalTaken from exc
            if ATTACHMENT_INDEX in str(exc):
                raise AttachmentAlreadyAdded(record.get("parent_attachment_key")) from exc
            raise
        return record

    def list_by_engagement(self, engagement_id: str) -> list[dict]:
        return self._table.select(engagement_id=engagement_id)

    def engagement_stamp(self, engagement_id: str) -> str:
        return self._table.engagement_stamp(engagement_id)

    def list_by_evidence(self, evidence_id: str) -> list[dict]:
        return self._table.select(evidence_id=evidence_id)

    def list_by_batch(self, batch_id: str) -> list[dict]:
        return self._table.select(batch_id=batch_id)

    def list_by_parent(self, parent_document_id: str) -> list[dict]:
        return self._table.select(parent_document_id=parent_document_id)

    def patch(self, document_id: str, fields: dict[str, Any]) -> dict:
        if not self._table.patch(document_id, fields):
            raise KeyError(f"Document not found: {document_id}")
        found = self.get_by_id(document_id)
        if found is None:  # pragma: no cover - the row was there a moment ago
            raise KeyError(f"Document not found: {document_id}")
        return found

    def get_by_id(self, document_id: str) -> dict | None:
        return self._table.latest(document_id=document_id)

    def upload_guard(self, key: str) -> Any:
        return upload_lock(key, self._table.engine)

    def exact_copies(self, engagement_id: str) -> dict[str, str]:
        return self._table.exact_copies(engagement_id)

    def find_original_by_content(self, engagement_id: str, org_id: str | None, content_sha256: str) -> dict | None:
        for record in self._table.select(engagement_id=engagement_id, content_sha256=content_sha256):
            if not record.get("exact_duplicate_of") and _same_owner(record.get("org_id"), org_id):
                return record
        return None

    def never_read_or_used(self, document_id: str) -> bool:
        """True only when nothing anywhere names this document: no read was started, and it holds no value, decision,
        note, sign-off or link to a request."""

        named = " OR ".join(f"EXISTS (SELECT 1 FROM {table} t WHERE strpos(to_jsonb(t)::text, :id) > 0)"
                            for table in _TABLES_NAMING_A_DOCUMENT)
        with self._table._transaction() as conn:
            return not conn.execute(text(f"SELECT {named}"), {"id": document_id}).scalar_one()

    def get_by_client_upload_id(self, engagement_id: str, org_id: str | None, client_upload_id: str) -> dict | None:
        found = self._table.find_in_record(
            "client_upload_id", client_upload_id, engagement_id=engagement_id, org_id=org_id
        )  # the newest: a discarded one is only newest when nothing was stored since
        return None if found is None or found.get("upload_discarded") else found

    def get_latest_by_evidence(self, evidence_id: str) -> dict | None:
        return self._table.latest(evidence_id=evidence_id)
