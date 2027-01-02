"""Ask Sustentra (B-8): the assistant answers a question about one engagement from its own live data.

POST /v1/engagements/{engagement_id}/assistant/ask   {question, history?}  ->  the answer, its sources, an optional draft

A reader of the engagement (org_admin, org_member on it, provider_admin; a client user is refused by the guard) may ask,
on an active or an archived engagement. The route reads only: it never saves, sends or changes anything (a drafted
request is returned as an object). It goes through the deployment's AI settings (``get_llm``: provider, model and key
come from the settings, never from here), refuses before every model call when the organization's monthly limit
(``ai_monthly_cap_usd``, AI and scans together) is reached, records every call in the usage ledger (``ai_usage``,
feature ``ask_sustentra``) and writes one audit event per question with lengths, lookup names and token counts, never
the question or the answer. The loop, its checks and the lookups are in ``services/ask_sustentra.py`` and
``services/ask_tools.py``. The model is never named in a response.

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import asyncio
import logging
import time
from collections import deque
from typing import Annotated, Any, Literal, TypeVar

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.adapters.llm.base import LlmClient, LlmNotConfigured, LlmRequestRejected, StructuredReply
from backend.app.adapters.llm.factory import get_llm
from backend.app.api.engagements import _visible
from backend.app.api.s1_access import s1_reader
from backend.app.core.auth import CurrentUser
from backend.app.core.config import Settings, get_settings
from backend.app.core.db import get_db_session, get_sessionmaker_dependency, set_tenant
from backend.app.services import ai_usage
from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools, engagement_setup
from backend.app.services.audit_log import write_audit_event

Reply = TypeVar("Reply", bound=BaseModel)
logger = logging.getLogger("sustentra.ask")

router = APIRouter(prefix="/v1", tags=["assistant"])
LIMIT_CODE = "ai_limit_reached"
TARGET = "engagement_assistant"  # not "engagement": the event is for spend and audit, not for the engagement's Activity feed
MAX_PER_MINUTE = 20

# One question in flight per person, and at most MAX_PER_MINUTE a minute (per process: the app runs one worker per
# container, and the monthly limit is the ceiling across them).
_in_flight: set[str] = set()
_background: set[asyncio.Future[Any]] = set()  # slot-freeing waiters, kept so they are not collected while pending
_recent: dict[str, deque[float]] = {}


def reset_throttle() -> None:
    _in_flight.clear()
    _recent.clear()


def _throttle(user: CurrentUser) -> JSONResponse | None:
    key, now = str(user.id), time.monotonic()
    if key in _in_flight:
        return _busy("ask_busy", "You already have a question being answered. Wait for it to finish.", 5)
    stamps = _recent.setdefault(key, deque())
    while stamps and now - stamps[0] >= 60:
        stamps.popleft()
    if len(stamps) >= MAX_PER_MINUTE:
        return _busy("ask_rate_limited", "That is a lot of questions in a minute. Try again shortly.",
                     max(1, int(60 - (now - stamps[0])) + 1))
    stamps.append(now)
    if len(_recent) > 5000:
        _recent.clear()
    return None


def _busy(code: str, detail: str, wait: int) -> JSONResponse:
    return JSONResponse(status_code=429, content={"detail": detail, "code": code}, headers={"Retry-After": str(wait)})


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=ask.MAX_TURN)]


class AskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=ask.MAX_QUESTION)]
    history: list[Turn] = Field(default_factory=list, max_length=ask.MAX_HISTORY_TURNS)


def new_client(settings: Settings, timeout_s: float | None = None) -> LlmClient | None:
    """The AI client, or None when this deployment has none set up (tests replace this). ``timeout_s``: the longest
    one call may take (the time left for the question); no retries then, so it is the call's whole time."""

    try:
        if timeout_s is None:
            return get_llm(settings)
        return get_llm(settings, timeout_s=timeout_s, max_retries=0)
    except LlmNotConfigured:
        return None


def _meta(base: dict[str, Any], outcome: str, used: list[str], calls: int, tokens: dict[str, int],
          **more: Any) -> dict[str, Any]:
    """An audit event's metadata: lengths, lookup names, counts, token totals and, for each refused answer, the fixed
    names of the rules it broke with their counts."""

    return {**base, "outcome": outcome, "tools_used": used, "model_calls": calls,
            "input_tokens": tokens["input"], "output_tokens": tokens["output"], **more}


def _refuse(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


async def _audit(sessions: async_sessionmaker[AsyncSession], request: Request, user: CurrentUser,
                 engagement: dict[str, Any], metadata: dict[str, Any]) -> None:
    """One event per question: lengths, lookup names, counts and tokens. Best effort: the answer is not lost to it."""

    try:
        async with sessions() as session, session.begin():
            await set_tenant(session, engagement["org_id"])
            await write_audit_event(
                session, ask.EVENT, org_id=engagement["org_id"], actor_user_id=user.id, actor_role=user.role,
                target_type=TARGET, target_id=str(engagement["id"]),
                request_id=getattr(request.state, "request_id", None),
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"), metadata=metadata)
    except Exception as exc:  # noqa: BLE001
        logger.error("ask_sustentra: audit not written (%s)", type(exc).__name__)


@router.post("/engagements/{engagement_id}/assistant/ask", response_model=dict[str, Any])
async def ask_sustentra(
    engagement_id: str,
    body: AskBody,
    request: Request,
    user: CurrentUser = Depends(s1_reader),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
) -> Any:
    """Answer ``question`` about this engagement from its own data, citing every source. ``history`` is the
    conversation so far (context only)."""

    engagement = await _visible(db, engagement_id, user)
    limited = _throttle(user)
    if limited is not None:
        await db.commit()
        return limited
    key = str(user.id)
    _in_flight.add(key)
    calls: list[asyncio.Task[Any]] = []
    try:
        return await _answer(engagement, body, request, user, db, sessions, calls)
    finally:
        # the slot is freed when the last model call ends, even one still running after a timeout answered
        live = [t for t in calls if not t.done()]
        if live:
            waiter = asyncio.ensure_future(asyncio.wait(live))
            _background.add(waiter)

            def freed(done: asyncio.Future[Any]) -> None:
                _in_flight.discard(key)
                _background.discard(done)

            waiter.add_done_callback(freed)
        else:
            _in_flight.discard(key)


async def _answer(engagement: dict[str, Any], body: AskBody, request: Request, user: CurrentUser, db: AsyncSession,
                  sessions: async_sessionmaker[AsyncSession], calls: list[asyncio.Task[Any]]) -> Any:
    settings = get_settings()
    org_id = engagement["org_id"]
    meta: dict[str, Any] = {"question_chars": len(body.question), "history_turns": len(body.history)}
    totals = {"input": 0, "output": 0, "calls": 0}

    client = new_client(settings) if settings.ai_suggestions_enabled else None
    await db.commit()  # no transaction is held while the model answers
    if client is None:  # switched off, or no key: refused before anything is read or paid for
        code, detail = ("ai_off", ask.OFF) if not settings.ai_suggestions_enabled else (
            "ai_not_configured", ask.NOT_CONFIGURED)
        await _audit(sessions, request, user, engagement, _meta(meta, code, [], 0, totals))
        return _refuse(503, code, detail)

    async def check_limit() -> None:  # before every call, the first included
        async with sessions() as session, session.begin():
            await set_tenant(session, org_id)
            spent_now = await ai_usage.month_spend_microusd(session, org_id)
        if ai_usage.cap_reached(spent_now, settings.ai_monthly_cap_usd):
            raise ask.LimitReached

    deadline = time.monotonic() + ask.MAX_SECONDS

    async def call_and_record(system: str, content: str, left: float,
                              output_type: type[Reply]) -> StructuredReply[Reply]:
        """One model call and its ledger row, as one task that is shielded from the question's timeout: a call that
        has started is always recorded, even after the 504 went back."""

        sized = new_client(settings, timeout_s=left) or client  # this call may take at most the time left
        reply = await asyncio.to_thread(sized.structured, system=system, content=content,
                                        output_type=output_type, max_tokens=ask.MAX_STEP_TOKENS)
        totals["input"] += reply.usage.prompt_tokens
        totals["output"] += reply.usage.output_tokens
        async with sessions() as session, session.begin():  # whatever its outcome
            await set_tenant(session, org_id)
            await ai_usage.record(session, org_id=org_id, engagement_id=engagement["id"], feature=ask.FEATURE,
                                  provider=client.provider, reply=reply, user_id=user.id)
        return reply

    async def call_model(system: str, content: str, output_type: type[Reply]) -> Reply:
        left = deadline - time.monotonic()
        judge = output_type is ask.Judgement
        if left < (ask.JUDGE_MIN_SECONDS if judge else ask.CALL_SECONDS):  # not enough time for a call to finish in
            raise TimeoutError
        totals["calls"] += 1
        task = asyncio.ensure_future(call_and_record(
            system, content, left if judge else max(left - ask.JUDGE_RESERVE, left / 2), output_type))
        task.add_done_callback(lambda t: t.cancelled() or t.exception())  # never an unretrieved exception
        calls.append(task)
        reply: StructuredReply[Reply] | None = None
        try:
            reply = await asyncio.shield(task)
        except LlmRequestRejected as exc:
            logger.warning("ask_sustentra: model request rejected (%s) status=%s", type(exc).__name__, exc.status_code)
            raise ask.ModelFailed("misconfigured") from exc
        except Exception as exc:  # noqa: BLE001 - network, timeout, rate limit; never the prompt or the reply
            logger.warning("ask_sustentra: model call failed (%s)", type(exc).__name__)
            raise ask.ModelFailed("unavailable") from exc
        if reply.outcome in ("invalid", "incomplete"):  # asked again by the loop
            logger.warning("ask_sustentra: model reply unusable outcome=%s", reply.outcome)
            raise ask.BadReply(reply.outcome)
        if reply.outcome != "ok" or reply.output is None:  # refused
            logger.warning("ask_sustentra: model reply unusable outcome=%s", reply.outcome)
            raise ask.ModelFailed("unavailable")
        return reply.output

    async def ask_model(system: str, content: str) -> ask.Step:
        return await call_model(system, content, ask.Step)

    async def ask_judge(system: str, content: str) -> ask.Judgement:
        return await call_model(system, content, ask.Judgement)

    async def ask_isolated(system: str, content: str) -> ask.GeneralReply:
        return await call_model(system, content, ask.GeneralReply)

    context = ask_tools.Context(engagement, user, sessions)

    async def look(call: ask.ToolCall, evidence: ask.Evidence) -> str:
        return await ask_tools.look(context, call, evidence)

    history = [{"role": t.role, "text": t.text} for t in body.history]
    trail: list[dict[str, int]] = []  # why answers were refused: also kept when the question then failed
    contacts = ask.Contacts.of(engagement_setup.present_settings(engagement.get("settings"), engagement["id"]))
    try:
        outcome = await asyncio.wait_for(ask.run(
            body.question, history, ask=ask_model, look=look, check_limit=check_limit, contacts=contacts,
            category_ok=ask_tools.category_checker(engagement), standing=ask_tools.STANDING,
            own_names=lambda: ask_tools.own_names(context), records=lambda: ask_tools.records(context),
            ask_isolated=ask_isolated, judge=ask_judge, own_sentences=ask_tools.OWN_SENTENCES,
            trail=trail), timeout=ask.MAX_SECONDS)
    except TimeoutError:
        await _audit(sessions, request, user, engagement, _meta(meta, "ask_timeout", [], totals["calls"], totals,
                                                            refused_for=trail))
        return _refuse(504, "ask_timeout", ask.TIMEOUT)
    except ask.LimitReached:
        await _audit(sessions, request, user, engagement, _meta(meta, LIMIT_CODE, [], totals["calls"], totals,
                                                            refused_for=trail))
        return _refuse(409, LIMIT_CODE, ask.LIMIT_REACHED)
    except ask.ModelFailed as exc:
        await _audit(sessions, request, user, engagement,
                     _meta(meta, f"ai_{exc.code}", [], totals["calls"], totals, refused_for=trail))
        if exc.code == "misconfigured":
            return _refuse(502, "ai_misconfigured", ask.MISCONFIGURED)
        return _refuse(502, "ai_unavailable", ask.UNAVAILABLE)
    await _audit(sessions, request, user, engagement, _meta(
        meta, outcome.status, outcome.tools_used, outcome.model_calls, totals, tool_calls=outcome.tool_calls,
        citations=len(outcome.citations), draft_request=outcome.draft_request is not None,
        refused_for=trail))
    return {"status": outcome.status, "answer": outcome.answer, "citations": outcome.citations,
            "draft_request": outcome.draft_request, "tools_used": outcome.tools_used}
