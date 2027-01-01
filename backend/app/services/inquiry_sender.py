"""The one place an Inquiry line's email leaves from: a request email (the ``request_message`` template), behind
``REQUEST_EMAIL_FALLBACK_ENABLED`` (off by default), and only when a person presses Send.

``POST .../inquiry/lines/{id}/send`` calls the sender once, after the line is locked as sent, and stores what it answers
in ``inquiry_lines.email_result``: ``not_sent``, or ``queued`` (it leaves after the commit, and the result then becomes
``sent`` or ``failed``).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import BackgroundTasks, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.auth import CurrentUser
from backend.app.core.db import get_sessionmaker_dependency, set_tenant
from backend.app.services import request_notification_service as notifications
from backend.app.services.otp_delivery import TaskEmailSender, get_task_email_sender

logger = logging.getLogger("sustentra.inquiry")

NOT_SENT = "not_sent"
QUEUED = "queued"


@dataclass(frozen=True)
class InquiryMail:
    line_id: str
    org_id: str
    to: str
    variables: dict[str, object]  # ``request_notification_service.inquiry_email``
    sender: CurrentUser  # who pressed Send: the email's Reply-To where the contact has no portal access


InquirySender = Callable[[BackgroundTasks, InquiryMail], str]


async def _deliver(sessions: async_sessionmaker[AsyncSession], send_email: TaskEmailSender, mail: InquiryMail) -> None:
    """After the commit. Never raises."""

    try:
        variables = notifications.answerable_by_email(mail.variables, mail.sender)
        delivered = bool(await asyncio.to_thread(send_email, "request_message", mail.to, variables))
    except Exception:  # noqa: BLE001 - an email problem must never break the send it follows
        logger.error("inquiry email failed")
        delivered = False
    try:
        async with sessions() as session, session.begin():
            await set_tenant(session, uuid.UUID(mail.org_id))
            await session.execute(text("UPDATE inquiry_lines SET email_result = :r WHERE id::text = :id"),
                                  {"r": "sent" if delivered else "failed", "id": mail.line_id})
    except Exception:  # noqa: BLE001
        logger.error("could not record the inquiry email result")


def get_inquiry_sender(
    sessions: async_sessionmaker[AsyncSession] = Depends(get_sessionmaker_dependency),
    send_email: TaskEmailSender = Depends(get_task_email_sender),
) -> InquirySender:
    def send(background: BackgroundTasks, mail: InquiryMail) -> str:
        if not notifications.email_fallback_on():
            return NOT_SENT
        background.add_task(_deliver, sessions, send_email, mail)
        return QUEUED

    return send
