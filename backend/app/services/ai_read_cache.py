"""What Sustentra's AI answered while a request reply's file was read, kept for the document that file becomes (0036).

A reply's file is read once for the placement suggestion, and read again when the reviewer saves it as a document. Both
reads show the AI the same text, so the second must not pay again. The suggestion read keeps each answer here (type
routing, facility, values), tied to the file; the first read of the document made from THAT file takes it.

* Tied to one file. The suggestion read writes an entry only while ``WRITE`` holds the file's id, and the entry carries
  the upload id the save and replace actions give the document they make (``request_origin.upload_id_of``). A read looks
  an entry up only for a document that carries that upload id, so an ordinary upload (another engagement, the same bytes)
  and a reviewer's "read again" never see one.
* Used once. Taking an entry marks it consumed in the same statement, so the document's second read asks the AI.
* Expires. An entry older than ``TTL`` is not used, whatever happened to the file.
* The key is a digest of the feature, the model, a version taken from the prompts and reply schemas themselves, and
  exactly what the AI is shown; a changed prompt, schema, model, text or Setup is a different key. Per organization (RLS).
* Only a whole, successful answer is kept (not a read that stopped part-way, a refusal, an unavailable AI or a reached
  cap). Reads and writes are best effort: a failure is logged by type and the AI is asked as before.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

from sqlalchemy import text

from backend.app.core.config import Settings
from backend.app.core.db import tenant_transaction
from backend.app.core.s1_scope import S1Scope
from backend.app.services.request_origin import upload_id_of

logger = logging.getLogger("sustentra.ai_read_cache")

TTL = "1 hour"
WRITE: ContextVar[str | None] = ContextVar("ai_read_cache_write", default=None)  # the reply file being read


@lru_cache(maxsize=1)
def prompt_version() -> str:
    """A hash of the prompts and reply schemas the cached answers came from: a change to any of them misses."""

    from backend.app.services import ai_extraction, ai_facility, ai_routing

    parts = [ai_routing.system_prompt(), json.dumps(ai_routing.routing_output().model_json_schema(), sort_keys=True),
             ai_facility.system_prompt(), json.dumps(ai_facility._Reply.model_json_schema(), sort_keys=True),
             ai_extraction.system_prompt((), False), ai_extraction.system_prompt((), True),
             json.dumps(ai_extraction.reading_output(("value",)).model_json_schema(), sort_keys=True)]
    return hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()[:16]


def digest(feature: str, settings: Settings, shown: Any) -> str:
    blob = json.dumps([prompt_version(), feature, settings.ai_provider, settings.ai_model, shown], sort_keys=True,
                      default=str, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _upload_id_of_document(document_id: str | None) -> str | None:
    """The upload id of a stored document (None for a document with none, or one that is not stored)."""

    if not document_id:
        return None
    try:
        from backend.app.api import documents as documents_api  # the API module owns the stores in use

        found = documents_api.current_upload_service().get_document(document_id)
    except Exception as exc:
        logger.warning("ai read cache: document not found (%s)", type(exc).__name__)
        return None
    value = found.get("client_upload_id") if isinstance(found, dict) else None
    return str(value) if value else None


def lookup(org_id: str, feature: str, key: str, document_id: str | None) -> dict[str, Any] | None:
    """The answer kept for the file this document was made from, taken (marked consumed) in the same statement; None
    for a document that was not made from a reply file, an answer already taken or expired, and anything not kept."""

    upload_id = _upload_id_of_document(document_id)
    if upload_id is None:
        return None
    try:
        with tenant_transaction(S1Scope.tenant(uuid.UUID(org_id))) as conn:
            row = conn.execute(
                text("UPDATE ai_read_cache SET consumed_at = now() WHERE org_id = :o AND upload_id = :u "
                     "AND feature = :f AND digest = :d AND consumed_at IS NULL "
                     f"AND created_at > now() - interval '{TTL}' RETURNING payload"),
                {"o": uuid.UUID(org_id), "u": upload_id, "f": feature, "d": key}).first()
    except Exception as exc:
        logger.warning("ai read cache: lookup failed (%s)", type(exc).__name__)
        return None
    payload = row[0] if row else None
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return None
    return payload if isinstance(payload, dict) else None


def store(org_id: str, feature: str, key: str, payload: dict[str, Any]) -> None:
    file_id = WRITE.get()
    if file_id is None:
        return
    try:
        with tenant_transaction(S1Scope.tenant(uuid.UUID(org_id))) as conn:
            conn.execute(
                text("INSERT INTO ai_read_cache (org_id, request_reply_file_id, upload_id, feature, digest, payload) "
                     "VALUES (:o, :file, :u, :f, :d, CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                {"o": uuid.UUID(org_id), "file": uuid.UUID(file_id), "u": upload_id_of(file_id), "f": feature,
                 "d": key, "p": json.dumps(payload, ensure_ascii=False, default=str)})
    except Exception as exc:
        logger.warning("ai read cache: store failed (%s)", type(exc).__name__)


def rename(payload: Any, old: dict[str, str], new: dict[str, str]) -> Any:
    """``payload`` with every id of the document that was read (``old``) replaced by the document it is used for."""

    blob = json.dumps(payload, ensure_ascii=False)
    for name, value in old.items():
        if value and new.get(name) and value != new[name]:
            blob = blob.replace(json.dumps(value, ensure_ascii=False)[1:-1], json.dumps(new[name], ensure_ascii=False)[1:-1])
    return json.loads(blob)
