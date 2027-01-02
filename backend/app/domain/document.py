from typing import NamedTuple

from pydantic import BaseModel


class Document(BaseModel):
    """Document metadata contract used by the pilot APIs."""

    document_id: str
    engagement_id: str
    evidence_id: str | None = None
    file_name: str
    mime_type: str
    storage_uri: str
    document_role: str
    document_type: str | None = None
    uploaded_by: str
    uploaded_at: str
    processing_status: str
    # Owning organization (SEC-001). None = recorded before org scoping; only a
    # provider_admin can see such records until they are claimed (cli claim-s1-data).
    org_id: str | None = None
    # The batch it was uploaded in (migration 0019), when it was uploaded as one of several files.
    batch_id: str | None = None
    # A random id the browser makes once per file and sends on every attempt to upload it, so a retry
    # after a dropped connection finds this document instead of storing a second copy. None = an
    # older client (or a document made some other way).
    client_upload_id: str | None = None
    # BE-8: the file came through the client portal (a client user uploaded it), not from the audit team.
    # Set by the server from the signed-in user's role, never from a request field.
    uploaded_by_client: bool = False
    # B6: the SHA-256 of the uploaded bytes (set on a file uploaded since 9 Dec 2026; older documents have None), and,
    # when a document of the same engagement already holds exactly these bytes, that original's document_id. A document
    # with ``exact_duplicate_of`` is stored and shown but counts in nothing (see ``reviewed_evidence.add_exact_copies``).
    content_sha256: str | None = None
    exact_duplicate_of: str | None = None


class Standing(NamedTuple):
    """What a file of a group of identical files holds, for choosing the one that counts."""

    judged: bool  # a person has accepted, typed or rejected a figure of it
    values: bool  # it has an accepted or typed figure
    read: bool
    failed_upload: bool  # its upload was discarded, or it failed with nothing read or judged


class ExactCopies(dict[str, str]):
    """copy document id -> the document it repeats. When the store knows it: the ``Standing`` of each group member and of
    each document split off one (a retired table part is none), and under each member the documents split off it with how
    far down they are (1: a part of the file; 2: a part of a part, an e-mail attachment's table). ``parents``: every part
    of the engagement -> the document it was split from."""

    standing: dict[str, Standing]
    parts: dict[str, list[tuple[str, int]]]
    parents: dict[str, str]
