"""The one cheap read of a request reply's file, for the placement suggestion (BE-7).

The read is the pipeline's own (``PipelineOrchestrationService.process_local_document`` with ``persist_run=False``): parse,
classify, Sustentra's AI for the type and for a facility the bill does not name, and the extractors' period, facility and
fuel. Nothing is stored as a run or an extraction: only the facts the suggestion needs are kept, on the file's row
(``request_reply_files.read_result``), so a file is read once whoever asks and however often.

* The AI switch and the monthly cap are the pipeline's own gates (``AI_SUGGESTIONS_ENABLED``, ``ai_usage``); this module
  checks them too, so what Sustentra's AI contributed is dropped, and ``ai_used`` is false, when either says no.
* It never blocks: the read has a time budget, and no database connection is held while it runs. One worker reads a
  file: it takes a claim on the file's row first (``read_started_at``, free again after 2 minutes), and the others answer
  the structural suggestion with ``ai_pending``. A failed read is stored (``read_error``, ``read_failed_at``) and not tried
  again for 10 minutes.
* What Sustentra's AI answers is kept (``ai_read_cache``), so the document this file becomes is read without asking the AI
  again; the parsed text and any scan's Textract result are kept by the parser per (organization, file hash)
  (``s1_parsed_texts``) and are found by the document's read the same way.
* Costs are the ledger's (``ai_usage``, feature ``routing`` and ``facility``), with the file's id as the document id.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings, get_settings
from backend.app.core.db import set_tenant
from backend.app.services import ai_read_cache, ai_usage
from backend.app.services.reviewed_evidence import AI_SUGGESTED

logger = logging.getLogger("sustentra.request_file_read")

READ_BUDGET_S = 25.0  # what a suggestion waits for the read before it answers without it
MAX_ITEMS = 400  # the extracted values kept on the file's row: the suggestion needs the first record's few fields
KEPT_FIELDS = ("record_index", "field_name", "normalized_value", "unit", "validation_flags", "record_key")
_IN_FLIGHT: set[str] = set()  # files being read in this process: a second ask does not start a second read
_LATE: dict[str, dict[str, Any]] = {}  # reads that finished after their ask gave up, until the next ask keeps them
MAX_LATE = 64
CLAIM_TTL = "2 minutes"  # a claim older than this belongs to a worker that stopped
RETRY_AFTER_FAILURE = "10 minutes"


async def ai_allowed(db: AsyncSession, org_id: Any, settings: Settings | None = None) -> bool:
    """Whether Sustentra's AI may be used for this organization now: the switch is on and this month's spend is under
    the cap. A failed check says no."""

    settings = settings or get_settings()
    if not settings.ai_suggestions_enabled:
        return False
    try:
        spent = await ai_usage.month_spend_microusd(db, org_id)
    except Exception as exc:  # the ledger could not be read: no AI, never an error
        logger.warning("request file read: spend check failed (%s)", type(exc).__name__)
        return False
    return not ai_usage.cap_reached(spent, settings.ai_monthly_cap_usd)


def facts_from_result(result: Mapping[str, Any], *, allowed: bool) -> dict[str, Any]:
    """The facts kept of one pipeline result (JSON-able, bounded)."""

    run = result.get("pipeline_run") or {}
    extraction = result.get("extraction_result") or {}
    items = [{k: item[k] for k in KEPT_FIELDS if k in item and item[k] is not None}
             for item in (extraction.get("items") or [])[:MAX_ITEMS] if isinstance(item, Mapping)]
    suggestion = extraction.get("facility_suggestion") if allowed else None
    ai_used = allowed and (run.get("canonical_type_source") == "ai" or bool(run.get("ai_routing")) or bool(suggestion)
                           or any(AI_SUGGESTED in (i.get("validation_flags") or []) for i in items))
    return {"version": 1, "type_id": run.get("canonical_type_id") or extraction.get("canonical_type_id"),
            "items": items, "ai_used": bool(ai_used),
            **({"facility_suggestion": suggestion} if isinstance(suggestion, dict) else {})}


def _read_sync(pipeline: Any, path: Path, *, file: Mapping[str, Any], engagement: Mapping[str, Any]) -> Any:
    ai_read_cache.WRITE.set(str(file["id"]))  # what the AI answers here is kept for the document this file becomes
    return pipeline.process_local_document(
        local_file_path=str(path), engagement_id=str(engagement["id"]), document_id=f"request-file::{file['id']}",
        file_name=str(file["file_name"]), mime_type=str(file["content_type"]), persist_run=False,
        org_id=str(engagement["org_id"]))


def cached(file: Mapping[str, Any]) -> dict[str, Any] | None:
    value = file.get("read_result")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def take_late(file: Mapping[str, Any]) -> dict[str, Any] | None:
    """A read that finished in this process after its ask gave up: kept until the next ask stores it."""

    return _LATE.pop(str(file["id"]), None)


async def claim(db: AsyncSession, file: Mapping[str, Any], engagement: Mapping[str, Any]) -> bool:
    """Take the right to read this file: true for one worker at a time (a claim is free again after ``CLAIM_TTL``), and
    never for a file already read or one that failed in the last ``RETRY_AFTER_FAILURE``."""

    if str(file["id"]) in _IN_FLIGHT:
        return False
    got = (await db.execute(
        text("UPDATE request_reply_files SET read_started_at = now() "
             "WHERE id = :id AND engagement_id = :eid AND read_result IS NULL "
             f"AND (read_started_at IS NULL OR read_started_at < now() - interval '{CLAIM_TTL}') "
             f"AND (read_failed_at IS NULL OR read_failed_at < now() - interval '{RETRY_AFTER_FAILURE}') "
             "RETURNING id"),
        {"id": file["id"], "eid": engagement["id"]})).first()
    return got is not None


async def pending(db: AsyncSession, file: Mapping[str, Any], engagement: Mapping[str, Any]) -> bool:
    """Whether another worker is reading the file right now (so a later ask will have the read)."""

    if str(file["id"]) in _IN_FLIGHT:
        return True
    row = (await db.execute(
        text("SELECT read_result IS NULL AND read_started_at IS NOT NULL "
             f"AND read_started_at >= now() - interval '{CLAIM_TTL}' "
             f"AND (read_failed_at IS NULL OR read_failed_at < read_started_at) FROM request_reply_files "
             "WHERE id = :id AND engagement_id = :eid"),
        {"id": file["id"], "eid": engagement["id"]})).first()
    return bool(row and row[0])


async def run(file: Mapping[str, Any], engagement: Mapping[str, Any], path: Path, pipeline: Any, allowed: bool,
              budget_s: float = READ_BUDGET_S) -> tuple[dict[str, Any] | None, str | None]:
    """The read itself, holding no connection: ``(facts, None)``, or ``(None, error)`` where error is ``timeout`` (the
    read goes on in its thread and is kept for the next ask) or the type of what failed. Never raises."""

    key = str(file["id"])
    _IN_FLIGHT.add(key)

    def finished(done: asyncio.Future[Any]) -> None:
        _IN_FLIGHT.discard(key)
        if not done.cancelled() and done.exception() is None:
            _LATE[key] = facts_from_result(done.result(), allowed=allowed)
            while len(_LATE) > MAX_LATE:
                _LATE.pop(next(iter(_LATE)))

    task = asyncio.ensure_future(run_in_threadpool(_read_sync, pipeline, path, file=file, engagement=engagement))
    task.add_done_callback(finished)
    try:
        result = await asyncio.wait_for(asyncio.shield(task), timeout=budget_s)
    except TimeoutError:
        return None, "timeout"
    except Exception as exc:  # a halted or unreadable file, a failed call: the structural suggestion
        logger.warning("request file read: not read (%s)", type(exc).__name__)
        return None, type(exc).__name__
    _LATE.pop(key, None)
    return facts_from_result(result, allowed=allowed), None


async def finish(sessions: async_sessionmaker[AsyncSession], file: Mapping[str, Any], engagement: Mapping[str, Any],
                 facts: dict[str, Any] | None, error: str | None) -> None:
    """Keep what the read came to, in its own short transaction: the facts, or the failure (a timeout is neither: the
    claim just runs out and the late result is stored by the next ask)."""

    if facts is None and error == "timeout":
        return
    try:
        async with sessions() as session, session.begin():
            await set_tenant(session, engagement["org_id"])
            if facts is not None:
                await session.execute(
                    text("UPDATE request_reply_files SET read_result = CAST(:facts AS jsonb), read_at = now(), "
                         "read_error = NULL, read_failed_at = NULL, read_started_at = NULL WHERE id = :id AND engagement_id = :eid "
                         "AND read_result IS NULL"),
                    {"facts": json.dumps(facts, ensure_ascii=False), "id": file["id"], "eid": engagement["id"]})
            else:
                await session.execute(
                    text("UPDATE request_reply_files SET read_error = :err, read_failed_at = now(), read_started_at = NULL "
                         "WHERE id = :id AND engagement_id = :eid AND read_result IS NULL"),
                    {"err": (error or "failed")[:100], "id": file["id"], "eid": engagement["id"]})
    except Exception as exc:  # the answer still goes out; the claim runs out and the read is tried again later
        logger.warning("request file read: not stored (%s)", type(exc).__name__)
