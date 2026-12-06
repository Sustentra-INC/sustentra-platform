"""Which S1 document stores the app uses, from S1_STORE (``Settings.s1_store``):

    jsonl           JSONL files and the uploads folder on the server's disk
    postgres+jsonl  Postgres, with every write also made to the files, so switching back to
                    jsonl loses nothing (the cutover's safety net)
    postgres        Postgres only

Services take these as their default stores; tests still inject their own.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable
from typing import Any

from backend.app.core.config import get_settings
from backend.app.repositories.document_repository import JsonlDocumentRepository, PostgresDocumentRepository
from backend.app.repositories.evidence_repository import (
    JsonlApprovedEvidenceRepository,
    PostgresApprovedEvidenceRepository,
)
from backend.app.repositories.extraction_result_repository import (
    JsonlExtractionResultRepository,
    PostgresExtractionResultRepository,
)
from backend.app.repositories.pipeline_repository import JsonlPipelineRunRepository, PostgresPipelineRunRepository
from backend.app.repositories.review_repository import JsonlReviewDecisionRepository, PostgresReviewDecisionRepository
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.postgres_file_store import PostgresFileStore

logger = logging.getLogger("sustentra.s1_store")


class MirroredRepository:
    """Reads from Postgres; every save is also appended to the JSONL file. A failed file
    write is logged, not raised: Postgres already holds the record and is what is read."""

    def __init__(self, primary: Any, mirror: Any) -> None:
        self._primary = primary
        self._mirror = mirror

    def save(self, record: Any, **kwargs: Any) -> dict:
        saved = self._primary.save(record, **kwargs)
        try:
            self._mirror.save(saved)
        except Exception:
            logger.exception("S1 mirror write to %s failed", getattr(self._mirror, "path", "the JSONL file"))
        return saved

    def save_many(self, records: list[Any], **kwargs: Any) -> list[dict]:
        saved = self._primary.save_many(records, **kwargs)
        for record in saved:
            try:
                self._mirror.save(record)
            except Exception:
                logger.exception("S1 mirror write to %s failed", getattr(self._mirror, "path", "the JSONL file"))
        return saved

    def run_locked(self, document_id: str, decide: Callable[[list[dict]], tuple[list[dict], list[dict], Any]]) -> Any:
        added: list[dict] = []

        def tracked(decisions: list[dict]) -> tuple[list[dict], list[dict], Any]:
            records, events, answer = decide(decisions)
            added.extend(records)
            return records, events, answer

        answer = self._primary.run_locked(document_id, tracked)
        for record in added:
            try:
                self._mirror.save(record)
            except Exception:
                logger.exception("S1 mirror write to %s failed", getattr(self._mirror, "path", "the JSONL file"))
        return answer

    def update_processing_status(self, document_id: str, processing_status: str) -> dict:
        existing = self._primary.get_by_id(document_id)
        if existing is None:
            raise KeyError(f"Document not found: {document_id}")
        updated = copy.deepcopy(existing)
        updated["processing_status"] = processing_status
        return self.save(updated)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._primary, name)


class MirroredFileStore:
    """Files in Postgres; each upload is also written to the uploads folder under the same
    storage URI. As with the records, a failed disk write is logged, not raised."""

    def __init__(self, primary: PostgresFileStore, mirror: LocalStorageService) -> None:
        self._primary = primary
        self._mirror = mirror

    def save_upload(self, **kwargs: Any) -> dict:
        result = self._primary.save_upload(**kwargs)
        try:
            path = self._mirror.resolve_storage_uri(result["storage_uri"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(bytes(kwargs["content"]))
        except Exception:
            logger.exception("S1 mirror write of %s to disk failed", result["storage_uri"])
        return result

    def delete_upload(self, storage_uri: str) -> None:
        self._primary.delete_upload(storage_uri)
        try:
            self._mirror.delete_upload(storage_uri)
        except Exception:
            logger.exception("S1 mirror delete of %s from disk failed", storage_uri)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._primary, name)


def _pick(jsonl: Callable[[], Any], postgres: Callable[[], Any]) -> Any:
    store = get_settings().s1_store
    if store == "jsonl":
        return jsonl()
    if store == "postgres":
        return postgres()
    return MirroredRepository(postgres(), jsonl())


def documents() -> Any:
    return _pick(JsonlDocumentRepository, PostgresDocumentRepository)


def pipeline_runs() -> Any:
    return _pick(JsonlPipelineRunRepository, PostgresPipelineRunRepository)


def extraction_results() -> Any:
    return _pick(JsonlExtractionResultRepository, PostgresExtractionResultRepository)


def review_decisions() -> Any:
    return _pick(JsonlReviewDecisionRepository, PostgresReviewDecisionRepository)


def approved_evidence() -> Any:
    return _pick(JsonlApprovedEvidenceRepository, PostgresApprovedEvidenceRepository)


def parsed_texts() -> Any:
    """The kept parser outputs (migration 0027). Not mirrored: it is a cache, rebuilt by reading again."""

    from backend.app.repositories.parsed_text_repository import (
        JsonlParsedTextRepository,
        PostgresParsedTextRepository,
    )

    return JsonlParsedTextRepository() if get_settings().s1_store == "jsonl" else PostgresParsedTextRepository()


def type_confirmations() -> Any:
    """A person's confirmations of a document's type (migration 0055). Not mirrored: it follows Postgres, or the file."""

    from backend.app.repositories.type_confirmation_repository import (
        JsonlTypeConfirmationRepository,
        PostgresTypeConfirmationRepository,
    )

    if get_settings().s1_store == "jsonl":
        return JsonlTypeConfirmationRepository()
    return PostgresTypeConfirmationRepository()


def files() -> Any:
    store = get_settings().s1_store
    if store == "jsonl":
        return LocalStorageService()
    if store == "postgres":
        return PostgresFileStore()
    return MirroredFileStore(PostgresFileStore(), LocalStorageService())
