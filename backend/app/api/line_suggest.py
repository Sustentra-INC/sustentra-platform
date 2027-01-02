"""PRO-97: when Sustentra's AI suggests the calculation lines, and how the answer is saved (Claire, Supporting
Documents (B3), rows 14-22).

The first suggestion runs by itself after the automatic read of the company's summary documents. Later ones only when
the reviewer asks: the Evidence tree then has ``line_suggestion: {state: "ask"}`` when a summary document arrived that no
suggestion has read, and the reviewer says yes (``POST .../evidence-lines/suggest``) or not now (``.../dismiss``).

Saving never moves saved work: a Level 2 with reviewer work (``services/lines_before_0062``) keeps its lines, and an
automatic run also leaves alone the Level 2s an existing engagement keeps. What was read, the totals and the check stay
in the ``line_plan`` workpaper item, which no response returns. The work runs on the background reader
(``services/auto_read.py``), never inside the request.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.concurrency import run_in_threadpool

from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import methodology_review as review
from backend.app.api import reviews as reviews_api
from backend.app.api.engagements import require_open_engagement
from backend.app.api.s1_access import can_see, s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.config import Settings, get_settings
from backend.app.core.db import get_db_session, get_sessionmaker_dependency, set_tenant
from backend.app.core.s1_scope import S1Scope, scoped

from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.services import ai_usage, engagement_service, line_plan, line_suggest, workpaper_item_service
from backend.app.services import calculation_lines as cl
from backend.app.services import lines_before_0062 as work_rules
from backend.app.services import methodology_prefill as prefill
from backend.app.services.ai_routing import DbLedger
from backend.app.services.audit_log import write_audit_event
from backend.app.services.parser_service import ParserService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["line-suggestion"])

KIND = "line_plan"
_CLAIM_KEY, _RUN_KEY = "claim", "run"
EVENT = "line_suggestion"

# One run of an engagement at a time, across processes: a claim renewed while the run lasts.
_CLAIM = text("""
    INSERT INTO workpaper_items AS w (org_id, engagement_id, kind, item_key, payload)
    VALUES (:org, :eid, 'line_plan', 'claim', jsonb_build_object('by', CAST(:by AS text), 'at', to_jsonb(now())))
    ON CONFLICT (engagement_id, kind, item_key) DO UPDATE SET payload = EXCLUDED.payload, updated_at = now()
     WHERE w.payload->>'by' IS NULL
        OR (w.payload->>'at')::timestamptz < now() - make_interval(secs => :ttl)
 RETURNING 1""")
_BEAT = text("""UPDATE workpaper_items SET payload = jsonb_set(payload, '{at}', to_jsonb(now()))
     WHERE engagement_id = :eid AND kind = 'line_plan' AND item_key = 'claim' AND payload->>'by' = :by""")
_RELEASE = text("""UPDATE workpaper_items SET payload = '{}'::jsonb
     WHERE engagement_id = :eid AND kind = 'line_plan' AND item_key = 'claim' AND payload->>'by' = :by""")


def document_hash(document: Mapping[str, Any]) -> str:
    return str(document.get("content_sha256") or document.get("document_id"))


def summary_hashes(loaded: Any) -> list[str]:
    """The content hashes of the documents in Block 1 (Summary documents and workbook)."""

    return sorted({document_hash(d.document) for d in loaded.docs
                   if any(slot.target == cl.BLOCK_SUMMARY for slot in d.slots)})


def state_of(settings: Any, loaded: Any) -> dict[str, str] | None:
    """``{state: "ask"}`` when a suggestion has run and a summary document arrived that it neither read nor was
    dismissed; else None."""

    plan = line_plan.read_plan(settings)
    if not plan.ran_at:
        return None
    seen = {*plan.read_documents, *plan.dismissed}
    return {"state": "ask"} if any(h not in seen for h in summary_hashes(loaded)) else None


def merged_plan(settings: Mapping[str, Any], result: line_suggest.SuggestResult, read: list[str], protected: set[str],
                run_id: str, ran_at: str) -> dict[str, Any]:
    """The ``calculationLines`` setting after a run: each suggested Level 2 takes the new lines unless it is
    ``protected``; a Level 2 the run says nothing about keeps what it had."""

    was = line_plan.read_plan(settings)
    stored = (settings.get(line_plan.SETTINGS_KEY) or {}).get("levels") or {}
    levels = {key: entry for key, entry in stored.items() if key in was.levels}
    levels.update({key: entry for key, entry in result.plan().items() if key not in protected})
    read_documents = list(dict.fromkeys([*was.read_documents, *read]))[-line_plan.MAX_HASHES:]
    return line_plan.normalize_plan({
        "ran_at": ran_at, "run_id": run_id, "read_documents": read_documents,
        "dismissed": [h for h in was.dismissed if h not in read_documents], "levels": levels})


@contextlib.asynccontextmanager
async def _short(sessions: async_sessionmaker[AsyncSession], org_id: Any) -> AsyncIterator[AsyncSession]:
    async with sessions() as db, db.begin():
        await set_tenant(db, org_id)
        yield db


async def _claim(sessions: async_sessionmaker[AsyncSession], org_id: Any, engagement_id: Any) -> str | None:
    token = uuid.uuid4().hex
    async with _short(sessions, org_id) as db:
        got = (await db.execute(_CLAIM, {"org": org_id, "eid": engagement_id, "by": token,
                                         "ttl": review.CLAIM_TTL_SECONDS})).first()
    return token if got is not None else None


async def _release(sessions: async_sessionmaker[AsyncSession], org_id: Any, engagement_id: Any, token: str) -> None:
    try:
        async with _short(sessions, org_id) as db:
            await db.execute(_RELEASE, {"eid": engagement_id, "by": token})
    except Exception as exc:  # it expires on its own
        logger.error("line suggestion: claim not released (%s)", type(exc).__name__)


async def _heartbeat(sessions: async_sessionmaker[AsyncSession], org_id: Any, engagement_id: Any, token: str) -> None:
    while True:
        await asyncio.sleep(review.HEARTBEAT_SECONDS)
        try:
            async with _short(sessions, org_id) as db:
                await db.execute(_BEAT, {"eid": engagement_id, "by": token})
        except Exception as exc:  # the run goes on; the claim just may expire
            logger.error("line suggestion: heartbeat failed (%s)", type(exc).__name__)


def _documents(engagement_id: str, sees: Callable[[dict[str, Any]], bool],
               decisions: Mapping[str, dict[str, Any]]) -> list[tuple[Any, ...]]:
    """Every document with its reads, review decisions and saved decision (``lines_before_0062.levels_of_work``)."""

    documents = [d for d in documents_api.current_upload_service().list_documents(engagement_id) if sees(d)]
    ids = [str(d["document_id"]) for d in documents]
    results = documents_api.current_pipeline_service().list_extraction_results_by_documents(ids)
    reviews = reviews_api.current_service()
    return [(d, [r for r in results.get(i) or [] if sees(r)], [r for r in reviews.list_by_document(i) if sees(r)],
             decisions.get(i)) for d, i in zip(documents, ids)]


async def _protected(db: AsyncSession, engagement: Mapping[str, Any],
                     sees: Callable[[dict[str, Any]], bool]) -> set[str]:
    """The Level 2s with reviewer work now: their lines never change."""

    eid = engagement["id"]
    items = (await db.execute(text(
        "SELECT kind, item_key, payload FROM workpaper_items WHERE engagement_id = :eid "
        "AND kind NOT IN ('line_plan', 'findings_field')"),
        {"eid": eid})).all()
    work: list[Any] = [[key, payload] for kind, key, payload in items if work_rules.counts_as_work(kind, payload)]
    for table in ("engagement_comments", "engagement_signoffs"):
        work += (await db.execute(text(f"SELECT target_key FROM {table} WHERE engagement_id = :eid"),
                                  {"eid": eid})).scalars().all()
    work += work_rules.task_links((await db.execute(
        text("SELECT link FROM tasks WHERE engagement_id = :eid"), {"eid": eid})).scalars().all())
    decisions = {key: payload for kind, key, payload in items if kind == "document"}
    documents = await run_in_threadpool(_documents, str(eid), sees, decisions)
    return set(await run_in_threadpool(
        work_rules.levels_of_work, engagement.get("settings") or {}, work, documents,
        default_emission_factor_reference(), engagement.get("client_name")))


async def _facilities(db: AsyncSession, engagement: dict[str, Any], sees: Callable[[dict[str, Any]], bool]
                      ) -> list[dict[str, Any]]:
    """Setup's facility list, else the list suggested from the documents (PRO-121)."""

    listed = (engagement.get("settings") or {}).get("facilities")
    if isinstance(listed, list) and listed:
        return [f for f in listed if isinstance(f, dict)]
    decisions = await tree_api.document_decisions(db, engagement)
    loaded = await run_in_threadpool(tree_api._service().load, engagement, sees, decisions)
    suggested = await review._suggested_facilities(db, engagement, loaded,
                                                   await review._all_records(db, engagement))
    return list(suggested.get("facilities") or [])


async def run_suggestion(sessions: async_sessionmaker[AsyncSession], org_id: Any, engagement_id: str, *,
                         token: str, user_id: uuid.UUID | None, automatic: bool,
                         settings: Settings | None = None) -> str:
    """Read the summary documents, ask Sustentra's AI and save the lines; the outcome (``SuggestResult.status``, or
    ``gone``). The caller holds the claim ``token``; it is released here."""

    settings = settings or get_settings()
    org = uuid.UUID(str(org_id))
    caller = review._Caller(org_id=org)
    beat = asyncio.ensure_future(_heartbeat(sessions, org, uuid.UUID(str(engagement_id)), token))
    try:
        with scoped(S1Scope.tenant(org)):
            async with _short(sessions, org) as db:
                engagement = await engagement_service.get_engagement(db, engagement_id)
                if engagement is None or engagement["status"] != "active":
                    return "gone"
                candidates = await review._candidates(db, engagement, caller)
                facilities = await _facilities(db, engagement, caller.can_see) if candidates else []
            if not candidates:
                return "nothing_to_read"
            storage = documents_api.current_upload_service().storage_service
            documents = await asyncio.to_thread(prefill.read_documents, candidates, storage=storage,
                                                parser=ParserService())
            result = await asyncio.to_thread(
                line_suggest.suggest, documents, facilities,
                block1_ids=[str(c["document_id"]) for c in candidates], client=review.new_client(settings),
                ledger=DbLedger(feature=line_suggest.FEATURE), settings=settings, org_id=org,
                engagement_id=engagement["id"], ref=default_emission_factor_reference())
            read = [document_hash(c) for c in candidates if str(c["document_id"]) not in result.unread]
            run_id = uuid.uuid4().hex
            async with _short(sessions, org) as db:
                locked = await engagement_service.lock_engagement(db, engagement_id)
                if locked is None or locked["status"] != "active":
                    return "gone"
                kept_lines = 0
                if result.status == "ok":
                    stored = locked.get("settings") or {}
                    protected = await _protected(db, locked, caller.can_see)
                    if automatic:
                        kept = line_plan.read_plan(stored)
                        protected |= {key for key in result.levels if kept.keeps(key)}
                    kept_lines = len(protected & set(result.levels))
                    plan = merged_plan(stored, result, read, protected, run_id, review.stamp(review._now()))
                    await engagement_service.update_engagement(
                        db, locked["id"], {"settings": {**stored, line_plan.SETTINGS_KEY: plan}})
                    await workpaper_item_service.save_item(
                        db, org_id=org, engagement_id=locked["id"], kind=KIND, item_key=_RUN_KEY,
                        payload={"run_id": run_id, "unread": list(result.unread),
                                 "checks": {key: asdict(check) for key, check in result.checks.items()}},
                        user_id=user_id)
                await write_audit_event(
                    db, EVENT, org_id=org, actor_user_id=user_id, target_type="engagement",
                    target_id=str(locked["id"]), metadata={
                        "outcome": result.status, "documents": len(read), "levels": len(result.levels),
                        "levels_left_unchanged": kept_lines, "automatic": automatic})
            return result.status
    except Exception as exc:  # no result: the type only is logged, never document text
        logger.error("line suggestion: failed (%s)", type(exc).__name__)
        return "failed"
    finally:
        beat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beat
        await _release(sessions, org, uuid.UUID(str(engagement_id)), token)


async def run_automatic(org_id: str, engagement_id: str, sessions: async_sessionmaker[AsyncSession],
                        settings: Settings | None = None) -> str | None:
    """The first suggestion, after the automatic read. None when there is nothing to do: the AI is off, the
    organization switched automatic reading off, the engagement is closed, a suggestion has already run, or another
    run holds the engagement. Never raises."""

    settings = settings or get_settings()
    try:
        if not settings.ai_suggestions_enabled:
            return None
        caller = review._Caller(org_id=uuid.UUID(str(org_id)))
        engagement, enabled = await review._auto_read_context(sessions, caller, engagement_id)
        if engagement is None or enabled is False or line_plan.read_plan(engagement.get("settings")).ran_at:
            return None
        token = await _claim(sessions, caller.org_id, engagement["id"])
        if token is None:
            return None
        return await run_suggestion(sessions, caller.org_id, str(engagement["id"]), token=token, user_id=None,
                                    automatic=True, settings=settings)
    except Exception as exc:
        logger.error("line suggestion: not started (%s)", type(exc).__name__)
        return None


@router.post("/engagements/{engagement_id}/evidence-lines/suggest")
async def suggest_lines(
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
) -> dict[str, str]:
    """The reviewer asks Sustentra's AI to suggest the lines. ``{state: "started"}``, or ``"joined"`` when a run is
    under way. 409 with a sentence when it cannot be asked."""

    settings = get_settings()
    candidates = await review._candidates(db, engagement, user)
    spent = await ai_usage.month_spend_microusd(db, engagement["org_id"])
    code, reason = review._gate(settings, spent, candidates)
    if code is not None:
        raise HTTPException(status_code=409, detail=reason)
    await db.commit()  # releases the connection before the claim's own transaction
    org_id, engagement_id, user_id = engagement["org_id"], str(engagement["id"]), user.id
    token = await _claim(sessions, org_id, engagement["id"])
    if token is None:
        return {"state": "joined"}

    async def job(job_sessions: async_sessionmaker[AsyncSession]) -> None:
        await run_suggestion(job_sessions, org_id, engagement_id, token=token, user_id=user_id, automatic=False)

    try:
        review._start_background(job)
    except Exception as exc:
        logger.error("line suggestion: not started (%s)", type(exc).__name__)
        await _release(sessions, org_id, engagement["id"], token)
        raise HTTPException(status_code=503, detail=review._NOT_STARTED) from exc
    return {"state": "started"}


@router.post("/engagements/{engagement_id}/evidence-lines/suggest/dismiss")
async def dismiss_suggestion(
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    engagement: dict[str, Any] = Depends(require_open_engagement),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, None]:
    """"Not now": the summary documents no suggestion has read are not asked about again."""

    locked = await engagement_service.lock_engagement(db, str(engagement["id"]))
    if locked is None:
        raise HTTPException(status_code=404, detail="Engagement not found.")
    decisions = await tree_api.document_decisions(db, locked)
    loaded = await run_in_threadpool(tree_api._service().load, locked, lambda r: can_see(r, user), decisions)
    stored = locked.get("settings") or {}
    plan = line_plan.read_plan(stored)
    new = [h for h in summary_hashes(loaded) if h not in plan.read_documents and h not in plan.dismissed]
    if plan.ran_at and new:
        raw = stored[line_plan.SETTINGS_KEY]
        updated = {**raw, "dismissed": [*plan.dismissed, *new][-line_plan.MAX_HASHES:]}
        await engagement_service.update_engagement(
            db, locked["id"], {"settings": {**stored, line_plan.SETTINGS_KEY: updated}})
        await write_audit_event(
            db, EVENT, org_id=locked["org_id"], actor_user_id=user.id, actor_role=user.role,
            target_type="engagement", target_id=str(locked["id"]),
            request_id=getattr(request.state, "request_id", None),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"), metadata={"outcome": "dismissed", "documents": len(new)})
    return {"line_suggestion": None}
