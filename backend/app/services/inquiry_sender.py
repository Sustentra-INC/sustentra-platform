"""The one place an Inquiry line's email would leave from. Today none does.

``POST .../inquiry/lines/{id}/send`` calls the sender once, after the line is locked as sent, and stores what it answers
in ``inquiry_lines.email_result``. A later piece swaps ``get_inquiry_sender`` for one that queues the email on
``background`` (so it leaves after the commit, as the invite does) and answers ``queued``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import BackgroundTasks

NOT_SENT = "not_sent"


@dataclass(frozen=True)
class InquiryMail:
    line_id: str
    engagement_id: str
    contact_id: str
    to: str
    message: str
    sender_user_id: str


InquirySender = Callable[[BackgroundTasks, InquiryMail], str]


def _no_email(background: BackgroundTasks, mail: InquiryMail) -> str:
    return NOT_SENT


def get_inquiry_sender() -> InquirySender:
    return _no_email
