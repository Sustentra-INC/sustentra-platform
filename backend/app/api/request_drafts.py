"""Sustentra's AI drafts a request's message or the reason of its conclusion (docs/api-contracts/requests.md).

* GET    /v1/engagements/{id}/request-drafts                       ``{available}``: whether to draw the buttons (s1_writer)
* POST   /v1/engagements/{id}/requests/{ask_id}/draft              ``{kind: improve|chaser|reason, text?}`` -> ``{text}``

For auditors who can edit; a client gets 404. Nothing is saved or sent. It runs under the app's AI settings
(``ai_suggestions_enabled``, ``get_llm``), the organization's monthly limit and the usage ledger (``ai_usage``, feature
``request_draft``). A draft with anything that is not in the conversation is refused (``services/request_drafts``).

No ``from __future__ import annotations``: FastAPI resolves these at runtime.
"""

import asyncio
import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.adapters.llm.base import LlmRequestRejected
from backend.app.api import request_replies as rr
from backend.app.api import requests as requests_api
from backend.app.api.assistant import LIMIT_CODE, new_client
from backend.app.api.engagement_access import register_coded_errors
from backend.app.api.s1_access import s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.core.config import get_settings
from backend.app.core.db import get_db_session, get_sessionmaker_dependency, set_tenant
from backend.app.services import ai_usage
from backend.app.services import client_portal_service as portal
from backend.app.services import request_drafts as drafts
from backend.app.services import request_notification_service as notifications
from backend.app.services import request_reply_service as replies
from backend.app.services import request_service as rs
from backend.app.services.audit_log import write_audit_event

logger = logging.getLogger("sustentra.request_drafts")
register_coded_errors(__name__)
router = APIRouter(prefix="/v1", tags=["requests"])

EVENTS = {drafts.IMPROVE: "request_message_drafted", drafts.CHASER: "request_message_drafted",
          drafts.REASON: "request_conclusion_drafted"}
_in_flight: set[str] = set()  # one draft at a time per person (per process)


class DraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["improve", "chaser", "reason"]
    text: str | None = Field(default=None, max_length=drafts.MAX_INPUT)


@router.get("/engagements/{engagement_id}/request-drafts", response_model=dict[str, Any])
async def drafts_available(
    engagement_id: str,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    await rr._engagement(db, engagement_id, user, write=True)
    settings = get_settings()
    return {"available": bool(settings.ai_suggestions_enabled and new_client(settings) is not None)}


@router.post("/engagements/{engagement_id}/requests/{ask_id}/draft", response_model=dict[str, Any],
             dependencies=[Depends(requests_api.refuse_unstorable_text)])
async def draft_text(
    engagement_id: str,
    ask_id: str,
    body: DraftBody,
    request: Request,
    user: CurrentUser = Depends(s1_writer),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
) -> dict[str, Any]:
    engagement = await rr._engagement(db, engagement_id, user, write=True)
    try:
        ask, thread = await replies.thread(db, engagement, ask_id)
    except replies.ReplyError as exc:
        raise rr._fail(exc) from exc
    text = (body.text or "").strip() if body.kind == drafts.IMPROVE else ""
    if ask.get("state") not in (rs.NOT_YET_SENT, rs.REQUESTED):
        raise HTTPException(status_code=409, detail="request_closed")
    if body.kind != drafts.IMPROVE and ask.get("state") != rs.REQUESTED:
        raise HTTPException(status_code=409, detail="request_not_sent")
    if body.kind == drafts.IMPROVE and not text:
        raise HTTPException(status_code=422, detail="text_required")
    names = notifications.contact_names(engagement)
    tagged = [c for c in notifications.contacts_of(ask) if c in names]
    if body.kind != drafts.REASON:  # words for the client: nothing of another contact's may end up in them
        thread = await portal.for_the_contact(db, engagement, thread, tagged)
    found = drafts.conversation(ask, thread, [names[c] for c in tagged])
    settings = get_settings()
    if not settings.ai_suggestions_enabled:
        raise HTTPException(status_code=503, detail="ai_off")
    client = new_client(settings)
    if client is None:
        raise HTTPException(status_code=503, detail="ai_not_configured")
    if ai_usage.cap_reached(await ai_usage.month_spend_microusd(db, engagement["org_id"]), settings.ai_monthly_cap_usd):
        raise HTTPException(status_code=409, detail=LIMIT_CODE)
    firm = await notifications.org_name_of(db, engagement["org_id"])
    await db.commit()  # no transaction is held while the model answers
    key = str(user.id)
    if key in _in_flight:
        raise HTTPException(status_code=429, detail="draft_busy", headers={"Retry-After": "5"})
    _in_flight.add(key)

    async def call_and_record() -> Any:  # shielded: a call that started is recorded even if the page goes away
        try:
            reply = await asyncio.to_thread(client.structured, system=drafts.system_prompt(body.kind),
                                            content=drafts.content(found, text or None), output_type=drafts.Draft,
                                            max_tokens=drafts.MAX_TOKENS)
            async with sessions() as session, session.begin():
                await set_tenant(session, engagement["org_id"])
                await ai_usage.record(session, org_id=engagement["org_id"], engagement_id=engagement["id"],
                                      feature=drafts.FEATURE, provider=client.provider, reply=reply, user_id=user.id)
            return reply
        finally:
            _in_flight.discard(key)

    task = asyncio.ensure_future(call_and_record())
    task.add_done_callback(lambda t: t.cancelled() or t.exception())
    try:
        reply = await asyncio.shield(task)
    except LlmRequestRejected as exc:
        logger.warning("request draft: rejected (%s) status=%s", type(exc).__name__, exc.status_code)
        raise HTTPException(status_code=502, detail="ai_misconfigured") from exc
    except Exception as exc:  # noqa: BLE001 - network, timeout, rate limit; never the prompt or the reply
        logger.warning("request draft: call failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=502, detail="ai_unavailable") from exc
    if reply.outcome != "ok" or reply.output is None:
        raise HTTPException(status_code=502, detail="ai_unavailable")
    draft = reply.output.text.replace("\x00", "").encode("utf-8", "ignore").decode().strip()
    own = [user.full_name or "", firm or ""]
    wrong = "empty" if not draft else "long" if len(draft) > drafts.MAX_OUTPUT[body.kind] else drafts.unsupported(
        draft, found, text or None, own)
    if wrong:
        logger.info("request draft refused: %s", wrong)  # the kind of thing only, never the text
        raise HTTPException(status_code=422, detail="draft_unsupported")
    async with sessions() as session, session.begin():
        await set_tenant(session, engagement["org_id"])
        await write_audit_event(  # Sustentra's AI's own row in the activity log: no person as actor, never the text
            session, EVENTS[body.kind], org_id=engagement["org_id"], actor_role="system", target_type="engagement",
            target_id=str(engagement["id"]), request_id=getattr(request.state, "request_id", None),
            metadata={"ask_id": ask_id})
    return {"text": draft}
