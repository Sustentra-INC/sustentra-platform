from __future__ import annotations

import hashlib
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from backend.app.domain.document import Document
from backend.app.repositories import s1_stores
from backend.app.repositories.document_repository import AttachmentAlreadyAdded, OriginalTaken

_ALLOWED_PROCESSING_STATUSES = {
    "not_started",
    "queued",
    "in_progress",
    "completed",
    "failed",
}


class DocumentUploadService:
    def __init__(
        self,
        storage_service: Any | None = None,
        document_repository: Any | None = None,
        clock: Callable[[], str] | None = None,
        id_factory: Callable[[str, str], str] | None = None,
    ) -> None:
        self._storage_service = storage_service or s1_stores.files()
        self._document_repository = document_repository or s1_stores.documents()
        self._clock = clock or (lambda: datetime.now(timezone.utc).isoformat())
        self._id_factory = id_factory or self._default_id_factory

    @property
    def storage_service(self) -> Any:
        return self._storage_service

    def upload_document(
        self,
        *,
        engagement_id: str,
        file_name: str,
        content: bytes,
        mime_type: str,
        document_role: str,
        uploaded_by: str,
        evidence_id: str | None = None,
        document_type: str | None = None,
        org_id: str | None = None,
        batch_id: str | None = None,
        client_upload_id: str | None = None,
        uploaded_by_client: bool = False,
        parent_document_id: str | None = None,
        parent_pages: dict[str, int] | None = None,
        pages_not_added: str | None = None,
        parent_attachment_key: str | None = None,
    ) -> dict:
        """``parent_document_id`` and ``parent_pages`` (``{"from", "to"}``): the document is a part split off another
        file (DB-10). They are on the stored record only for such a document, so every other record is as it was."""

        self._require_non_empty(engagement_id, "engagement_id")
        self._require_non_empty(file_name, "file_name")
        self._require_non_empty(mime_type, "mime_type")
        self._require_non_empty(document_role, "document_role")
        self._require_non_empty(uploaded_by, "uploaded_by")

        resolved_evidence_id = str(evidence_id or self._new_id("evidence", engagement_id))
        document_id = self._new_id("document", engagement_id)

        upload_result = self._storage_service.save_upload(
            file_name=file_name,
            content=bytes(content),
            engagement_id=engagement_id,
            evidence_id=resolved_evidence_id,
            document_id=document_id,
            owner=org_id,
        )

        model = Document(
            document_id=document_id,
            engagement_id=engagement_id,
            evidence_id=resolved_evidence_id,
            file_name=upload_result["stored_file_name"],
            mime_type=mime_type,
            storage_uri=upload_result["storage_uri"],
            document_role=document_role,
            document_type=document_type,
            uploaded_by=uploaded_by,
            uploaded_at=self._clock(),
            processing_status="not_started",
            org_id=org_id,
            batch_id=batch_id,
            client_upload_id=client_upload_id,
            uploaded_by_client=uploaded_by_client,
        )
        record = model.model_dump()
        if parent_document_id:
            record["parent_document_id"] = parent_document_id
            record["parent_pages"] = dict(parent_pages) if parent_pages else None
            if parent_attachment_key:  # B7: which attachment of the email this is; the store refuses a second
                record["parent_attachment_key"] = parent_attachment_key
            if pages_not_added:  # C-1: written with the record, before any read of the part is asked for
                record["split_pages_not_added"] = pages_not_added
            try:
                return self._document_repository.save(record)
            except AttachmentAlreadyAdded:  # another read made it first: its file is the one kept
                delete = getattr(self._storage_service, "delete_upload", None)
                if delete is not None:
                    delete(upload_result["storage_uri"])
                raise
        return self._save_checking_for_exact_copy(record, bytes(content))

    def _save_checking_for_exact_copy(self, record: dict[str, Any], content: bytes) -> dict:
        """Save the document; when a document of the same engagement already holds exactly these bytes, save it as that
        original's copy (``exact_duplicate_of``): stored and visible, but set aside, so it counts in nothing (B6).
        The first file stored is the original. The database decides when two identical files arrive together: only
        one document per engagement and content hash may be saved without ``exact_duplicate_of`` (migration 0059), so
        the one that loses that race is saved again as the copy of the one that won."""

        digest = hashlib.sha256(content).hexdigest()
        record["content_sha256"] = digest
        find = getattr(self._document_repository, "find_original_by_content", None)
        if find is None:
            return self._document_repository.save(record)
        # An earlier upload of these bytes that failed before it was ever read or used is not the original. A file
        # whose reading failed can hold a person's figures, so it stays the original like any other.
        unused = getattr(self._document_repository, "never_read_or_used", None)
        failed: list[str] = []
        saved: dict | None = None
        for _ in range(8):
            original = find(record["engagement_id"], record.get("org_id"), digest)
            if (original is not None and unused is not None and original.get("processing_status") == "failed"
                    and unused(str(original["document_id"]))):
                failed.append(str(original["document_id"]))
                self._document_repository.patch(failed[-1], {"content_sha256": None})  # free the original's place
                continue
            record["exact_duplicate_of"] = original["document_id"] if original else None
            try:
                saved = self._document_repository.save(record)
                break
            except OriginalTaken:
                continue  # another upload of the same bytes was stored first: look again, now it is the original
        if saved is not None:
            # the failed ones become the copies, so reading one again can never count the file twice
            for document_id in failed:
                self._document_repository.patch(document_id, {
                    "content_sha256": digest,
                    "exact_duplicate_of": saved.get("exact_duplicate_of") or saved["document_id"]})
            return saved
        delete = getattr(self._storage_service, "delete_upload", None)
        if delete is not None:  # nothing keeps this file: do not leave its bytes behind
            delete(record["storage_uri"])
        raise RuntimeError("Could not decide whether this file repeats one already uploaded.")

    def mark_split(self, document_id: str, parts: int) -> dict | None:
        """Record on a file that it was split into ``parts`` documents (``split_parts``). The file is then never read as one
        document again, whatever the switch says. Saved once (the same count again changes nothing)."""

        document = self._document_repository.get_by_id(document_id)
        if document is None or document.get("split_parts") == parts:
            return document
        return self._document_repository.save({**document, "split_parts": parts})

    def retire_part(self, document_id: str, parent_id: str) -> dict | None:
        """Set a table part aside: it counts in nothing (it is saved as an exact copy of its parent, the way B6 sets a
        repeated file aside) and its key is freed, so a later cut of the file can make a part for that kind again."""

        document = self._document_repository.get_by_id(document_id)
        if document is None or document.get("split_retired"):
            return document
        key = f"retired:{document.get('parent_attachment_key')}:{document_id}"
        return self._document_repository.patch(document_id, {
            "parent_attachment_key": key, "exact_duplicate_of": parent_id, "split_retired": True})

    def mark_pages_not_added(self, document_id: str, pages: str) -> dict | None:
        """Record on a part split off a file which pages of that file were not added as documents (``split_pages_not_added``),
        so the part reads as partly read (C-1)."""

        document = self._document_repository.get_by_id(document_id)
        if document is None or document.get("split_pages_not_added") == pages:
            return document
        return self._document_repository.save({**document, "split_pages_not_added": pages})

    def list_children(self, parent_document_id: str) -> list[dict]:
        """The documents split off a file, oldest first."""

        self._require_non_empty(parent_document_id, "parent_document_id")
        return self._document_repository.list_by_parent(parent_document_id)

    def upload_guard(self, *, org_id: str | None, engagement_id: str, client_upload_id: str) -> Any:
        """A context manager that runs one upload id's look-up-and-store one at a time. The Postgres
        store holds an advisory lock; the file and in-memory stores need none (the route does the
        look-up and store without yielding, so one process cannot interleave two of them)."""

        guard = getattr(self._document_repository, "upload_guard", None)
        return guard(f"upload:{org_id}:{engagement_id}:{client_upload_id}") if guard else nullcontext()

    def discard_upload(self, document_id: str) -> None:
        """A failed upload's record: marked failed, no longer the answer to its upload id, and no longer the
        original of its bytes (so the same file sent again is a document of its own, not a copy of this one)."""

        self._document_repository.patch(
            document_id, {"processing_status": "failed", "upload_discarded": True, "content_sha256": None})

    def find_by_client_upload_id(self, *, engagement_id: str, org_id: str | None, client_upload_id: str) -> dict | None:
        """The document already stored for this upload id in this organization's engagement."""

        return self._document_repository.get_by_client_upload_id(engagement_id, org_id, client_upload_id)

    def create_document_metadata(
        self,
        *,
        engagement_id: str,
        file_name: str,
        mime_type: str,
        storage_uri: str,
        document_role: str,
        uploaded_by: str,
        evidence_id: str | None = None,
        document_type: str | None = None,
        processing_status: str = "queued",
        org_id: str | None = None,
    ) -> dict:
        self._require_non_empty(engagement_id, "engagement_id")
        self._require_non_empty(file_name, "file_name")
        self._require_non_empty(mime_type, "mime_type")
        self._require_non_empty(storage_uri, "storage_uri")
        self._require_non_empty(document_role, "document_role")
        if Path(storage_uri).is_absolute():
            raise ValueError("storage_uri must be a relative path.")
        self._require_non_empty(uploaded_by, "uploaded_by")
        self._validate_processing_status(processing_status)

        model = Document(
            document_id=self._new_id("document", engagement_id),
            engagement_id=engagement_id,
            evidence_id=str(evidence_id) if evidence_id else None,
            file_name=file_name,
            mime_type=mime_type,
            storage_uri=storage_uri,
            document_role=document_role,
            document_type=document_type,
            uploaded_by=uploaded_by,
            uploaded_at=self._clock(),
            processing_status=processing_status,
            org_id=org_id,
        )
        return self._document_repository.save(model.model_dump())

    def get_document(self, document_id: str) -> dict | None:
        self._require_non_empty(document_id, "document_id")
        return self._document_repository.get_by_id(document_id)

    def list_documents(self, engagement_id: str) -> list[dict]:
        self._require_non_empty(engagement_id, "engagement_id")
        return self._document_repository.list_by_engagement(engagement_id)

    def exact_copies(self, engagement_id: str) -> dict[str, str]:
        """document id -> the document it is a byte-identical copy of (B6), for the engagement's documents."""
        self._require_non_empty(engagement_id, "engagement_id")
        return self._document_repository.exact_copies(engagement_id)

    def documents_stamp(self, engagement_id: str) -> str:
        """Changes whenever a document of the engagement is added or replaced."""
        self._require_non_empty(engagement_id, "engagement_id")
        return self._document_repository.engagement_stamp(engagement_id)

    def list_documents_by_batch(self, batch_id: str) -> list[dict]:
        self._require_non_empty(batch_id, "batch_id")
        return self._document_repository.list_by_batch(batch_id)

    def list_documents_by_evidence(self, evidence_id: str) -> list[dict]:
        self._require_non_empty(evidence_id, "evidence_id")
        return self._document_repository.list_by_evidence(evidence_id)

    def update_processing_status(self, document_id: str, processing_status: str) -> dict:
        self._require_non_empty(document_id, "document_id")
        self._validate_processing_status(processing_status)
        return self._document_repository.update_processing_status(document_id, processing_status)

    def _new_id(self, prefix: str, engagement_id: str) -> str:
        return str(self._id_factory(prefix, engagement_id))

    @staticmethod
    def _default_id_factory(prefix: str, engagement_id: str) -> str:
        return f"{prefix}::{engagement_id}::{uuid4().hex[:12]}"

    @staticmethod
    def _require_non_empty(value: str, field_name: str) -> None:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field_name} is required.")

    @staticmethod
    def _validate_processing_status(value: str) -> None:
        if value not in _ALLOWED_PROCESSING_STATUSES:
            raise ValueError(
                f"Invalid processing_status '{value}'. Allowed: {sorted(_ALLOWED_PROCESSING_STATUSES)}."
            )
