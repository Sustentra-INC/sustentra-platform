"""What Sustentra's AI answered for a document's text, kept by a digest of what it was shown (migration 0036).

A request reply's file is read once for the placement suggestion, and read again when it becomes a document. Both reads
show the AI the same text, so the second must not pay again. The suggestion read writes each answer here (type
routing, facility, values); every read, the document's own first read included, looks here before it asks the AI.

* Written only while ``WRITE`` is set (the suggestion read sets it in its worker thread): an ordinary upload's or
  re-read's AI answers are never kept, so a reviewer's "read again" still reads again.
* The key is a digest of the feature, the model and provider, a cache version and exactly what the AI is shown (the
  text lines, the file name, the facilities, the values already read); a changed model, prompt version, text or Setup is a
  different key. Per organization (RLS), never shared.
* Only a whole, successful answer is kept: not a read that stopped part-way, a refusal, an unavailable AI or a reached
  cap, and nothing that costs again when it is retried is kept as a failure.
* Reads and writes are best effort: a failure here is logged by type and the AI is asked as before.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from contextvars import ContextVar
from typing import Any

from sqlalchemy import text

from backend.app.core.config import Settings
from backend.app.core.db import tenant_transaction
from backend.app.core.s1_scope import S1Scope

logger = logging.getLogger("sustentra.ai_read_cache")

VERSION = 1  # bump when a prompt or a verification rule changes what an answer means
WRITE: ContextVar[bool] = ContextVar("ai_read_cache_write", default=False)


def digest(feature: str, settings: Settings, shown: Any) -> str:
    blob = json.dumps([VERSION, feature, settings.ai_provider, settings.ai_model, shown], sort_keys=True,
                      default=str, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def lookup(org_id: str, feature: str, key: str) -> dict[str, Any] | None:
    try:
        with tenant_transaction(S1Scope.tenant(uuid.UUID(org_id))) as conn:
            row = conn.execute(text("SELECT payload FROM ai_read_cache WHERE org_id = :o AND feature = :f AND digest = :d"),
                               {"o": uuid.UUID(org_id), "f": feature, "d": key}).first()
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
    if not WRITE.get():
        return
    try:
        with tenant_transaction(S1Scope.tenant(uuid.UUID(org_id))) as conn:
            conn.execute(
                text("INSERT INTO ai_read_cache (org_id, feature, digest, payload) "
                     "VALUES (:o, :f, :d, CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"),
                {"o": uuid.UUID(org_id), "f": feature, "d": key, "p": json.dumps(payload, ensure_ascii=False, default=str)})
    except Exception as exc:
        logger.warning("ai read cache: store failed (%s)", type(exc).__name__)


def rename(payload: Any, old: dict[str, str], new: dict[str, str]) -> Any:
    """``payload`` with every id of the document that was read (``old``) replaced by the document it is used for."""

    blob = json.dumps(payload, ensure_ascii=False)
    for name, value in old.items():
        if value and new.get(name) and value != new[name]:
            blob = blob.replace(json.dumps(value, ensure_ascii=False)[1:-1], json.dumps(new[name], ensure_ascii=False)[1:-1])
    return json.loads(blob)
