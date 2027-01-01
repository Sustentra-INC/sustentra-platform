"""Shared email sender and auth/invite adapters (EMAIL-001 / MVP-16).

Auth flows depend on these stable adapters (FastAPI dependency seams):

    deliver_login_otp(to, code)         # AUTH-005, via get_otp_sender()
    deliver_password_reset(to, link)    # AUTH-006, via get_reset_sender()

Environment behavior:

- local/test: SMTP multipart (plain + HTML) to Mailpit
- staging/prod: SESv2 SendEmail multipart (plain + HTML)

`send_email(template, to, variables)` is the shared implementation used by
all adapters. Rendering/transport errors are contained and logged by adapter
boundaries so auth requests never fail because email delivery failed.

MVP-19 invitation flow is not wired yet; this module exposes `deliver_invite`
and `get_invite_sender` as adapter contracts for future integration.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import logging
import os
import re
import smtplib
from collections.abc import Callable
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Literal

from jinja2 import Environment, FileSystemLoader, StrictUndefined, UndefinedError

from ..core.config import Settings, get_settings

logger = logging.getLogger("sustentra.email")

OTP_TTL_MINUTES = 10
RESET_TTL_MINUTES = 15
INVITE_TTL_HOURS = 24
SENDER_NAME = "Sustentra Team"

EmailTemplateName = Literal["login_otp", "invite", "client_invite", "password_reset", "task_assigned", "task_completed",
                              "request_notice", "request_message"]


@dataclass(frozen=True)
class _TemplateSpec:
    subject: str
    text_template: str
    html_template: str


TEMPLATE_SPECS: dict[str, _TemplateSpec] = {
    "login_otp": _TemplateSpec(
        subject="Your Sustentra sign-in code",
        text_template="login_otp.txt.j2",
        html_template="login_otp.html.j2",
    ),
    "invite": _TemplateSpec(
        subject="You are invited to Sustentra",
        text_template="invite.txt.j2",
        html_template="invite.html.j2",
    ),
    # BE-8: the client portal invitation. Wording for a client contact; no engagement name, no values.
    "client_invite": _TemplateSpec(
        subject="Your audit team has invited you to Sustentra",
        text_template="client_invite.txt.j2",
        html_template="client_invite.html.j2",
    ),
    "password_reset": _TemplateSpec(
        subject="Reset your Sustentra password",
        text_template="password_reset.txt.j2",
        html_template="password_reset.html.j2",
    ),
    # Task emails: the subject carries the task title, passed as variables["email_subject"].
    "task_assigned": _TemplateSpec(
        subject="A task was assigned to you in Sustentra",
        text_template="task_assigned.txt.j2",
        html_template="task_assigned.html.j2",
    ),
    "task_completed": _TemplateSpec(
        subject="A task was completed in Sustentra",
        text_template="task_completed.txt.j2",
        html_template="task_completed.html.j2",
    ),
    # BE-10: request notices (assigned, sent, replied, follow-up, client finished). One template: the sentence, an
    # optional request title (client emails only), the link and the footer come in as variables.
    "request_notice": _TemplateSpec(
        subject="You have an update in Sustentra",
        text_template="request_notice.txt.j2",
        html_template="request_notice.html.j2",
    ),
    # R-5: the message a team member wrote (subject and body as edited) when sending requests to client contacts,
    # followed by the portal link. The only email that carries text a person typed.
    "request_message": _TemplateSpec(
        subject="Your audit team has sent you a request",
        text_template="request_message.txt.j2",
        html_template="request_message.html.j2",
    ),
}

_TEMPLATE_DIR = Path(__file__).resolve().parent / "email_templates"

OtpSender = Callable[[str, str], None]  # (to, code)
ResetSender = Callable[[str, str], None]  # (to, link)
InviteSender = Callable[[str, str], None]  # (to, invite_link)
TaskEmailSender = Callable[[str, str, dict[str, Any]], bool]  # (template, to, variables) -> delivered?
MAX_SUBJECT_CHARS = 160


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    text_body: str
    html_body: str
    reply_to: str | None = None


@lru_cache(maxsize=1)
def _template_environment() -> Environment:
    def _autoescape(template_name: str | None) -> bool:
        if template_name is None:
            return False
        return template_name.endswith((".html", ".htm", ".xml", ".html.j2"))

    return Environment(
        loader=FileSystemLoader(str(_TEMPLATE_DIR)),
        autoescape=_autoescape,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def mask_email(address: str) -> str:
    """Mask local part and domain for logs.

    We intentionally hide the whole domain to keep recipient details minimal.
    """

    local, _, domain = address.partition("@")
    if not local or not domain:
        return "***"
    return f"{local[:1]}***@***"


def _template_spec(template: str) -> _TemplateSpec:
    spec = TEMPLATE_SPECS.get(template)
    if spec is None:
        raise ValueError(f"Unsupported email template '{template}'.")
    return spec


def render_email(template: str, variables: dict[str, Any]) -> RenderedEmail:
    spec = _template_spec(template)
    environment = _template_environment()
    text_body = environment.get_template(spec.text_template).render(**variables)
    html_body = environment.get_template(spec.html_template).render(**variables)
    reply_to = str(variables.get("reply_to") or "") if template == "request_message" else ""
    return RenderedEmail(subject=_subject(spec, variables), text_body=text_body, html_body=html_body,
                         reply_to=reply_to if usable_reply_to(reply_to) else None)


# One bare address and nothing else: no display name, no list, no space or control character (no header injection).
_ADDRESS = re.compile(r"[^@\s,;:<>()\[\]\"\\\x00-\x1f\x7f]+@[^@\s,;:<>()\[\]\"'\\\x00-\x1f\x7f]+\.[A-Za-z0-9\-]{2,}")


def usable_reply_to(address: str) -> bool:
    return len(address) <= 320 and address.isascii() and _ADDRESS.fullmatch(address) is not None


def _subject(spec: _TemplateSpec, variables: dict[str, Any]) -> str:
    """The template's subject, or variables["email_subject"] as ONE line (no header injection)."""
    custom = variables.get("email_subject")
    if not custom:
        return spec.subject
    line = " ".join(str(custom).split())  # newlines, tabs and runs of spaces -> single spaces
    if len(line) > MAX_SUBJECT_CHARS:
        line = line[: MAX_SUBJECT_CHARS - 1].rstrip() + "\u2026"
    return line or spec.subject


def _from_header(settings: Settings) -> str:
    sender_address = settings.ses_from_address or "no-reply@localhost"
    return f"{SENDER_NAME} <{sender_address}>"


def _send_smtp(settings: Settings, to: str, email: RenderedEmail) -> None:
    message = EmailMessage()
    message["From"] = _from_header(settings)
    message["To"] = to
    message["Subject"] = email.subject
    if email.reply_to:
        message["Reply-To"] = email.reply_to
    message.set_content(email.text_body, subtype="plain", charset="utf-8")
    message.add_alternative(email.html_body, subtype="html", charset="utf-8")
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        smtp.send_message(message)


def _send_ses(settings: Settings, to: str, email: RenderedEmail) -> None:
    """SES transport using the SESv2 SendEmail payload shape.

    Mapping requirements to SESv2:

    - Sender identity -> FromEmailAddress
    - Recipient(s) -> Destination.ToAddresses
    - Subject/body (plain + HTML) -> Content.Simple.Subject / Content.Simple.Body
    """

    import boto3  # imported lazily: not needed for local SMTP paths

    if not settings.ses_from_address:
        raise RuntimeError("SES_FROM_ADDRESS is required for staging/prod email sending")

    # The containers get AWS_REGION, but boto3 only reads AWS_DEFAULT_REGION by itself;
    # without a region every send fails with NoRegionError before reaching SES.
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    boto3.client("sesv2", **({"region_name": region} if region else {})).send_email(
        FromEmailAddress=settings.ses_from_address,
        Destination={"ToAddresses": [to]},
        **({"ReplyToAddresses": [email.reply_to]} if email.reply_to else {}),
        Content={
            "Simple": {
                "Subject": {"Data": email.subject, "Charset": "UTF-8"},
                "Body": {
                    "Text": {"Data": email.text_body, "Charset": "UTF-8"},
                    "Html": {"Data": email.html_body, "Charset": "UTF-8"},
                },
            }
        },
    )


def send_email(template: str, to: str, variables: dict[str, Any]) -> None:
    settings = get_settings()
    rendered = render_email(template, variables)
    if settings.is_production_like:
        _send_ses(settings, to, rendered)
        return
    _send_smtp(settings, to, rendered)


def _deliver(template: str, to: str, variables: dict[str, Any]) -> bool:
    """Send one email. Runs in a background task; never raises. True when it was handed to the transport."""
    try:
        send_email(template, to, variables)
        return True
    except Exception as exc:  # noqa: BLE001 - delivery must never crash the request
        response = getattr(exc, "response", None)
        error_code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
        error_type = type(exc).__name__
        if isinstance(exc, UndefinedError):
            error_type = "UndefinedError"
        logger.error(
            "email send failed",
            extra={
                "template": template,
                "error_type": error_type,
                "ses_error_code": error_code,
                "recipient": mask_email(to),
            },
        )
        return False


def deliver_login_otp(to: str, code: str) -> None:
    _deliver(
        "login_otp",
        to,
        {
            "code": code,
            "expires_minutes": OTP_TTL_MINUTES,
            "sender_name": SENDER_NAME,
        },
    )


def deliver_password_reset(to: str, link: str) -> None:
    _deliver(
        "password_reset",
        to,
        {
            "reset_link": link,
            "expires_minutes": RESET_TTL_MINUTES,
            "sender_name": SENDER_NAME,
        },
    )


def deliver_invite(to: str, link: str) -> None:
    """Invitation email adapter contract for MVP-19 integration."""

    _deliver(
        "invite",
        to,
        {
            "invite_link": link,
            "expires_hours": INVITE_TTL_HOURS,
            "sender_name": SENDER_NAME,
        },
    )


def deliver_client_invite(to: str, link: str) -> None:
    """Client portal invitation (BE-8): the link accepts the invite (first time) or opens the portal sign-in."""

    _deliver(
        "client_invite",
        to,
        {
            "invite_link": link,
            "expires_hours": INVITE_TTL_HOURS,
            "sender_name": SENDER_NAME,
        },
    )


def deliver_task_email(template: str, to: str, variables: dict[str, Any]) -> bool:
    """Task and request notice emails. Returns whether it was sent; never raises."""
    if template not in ("task_assigned", "task_completed", "request_notice", "request_message"):
        raise ValueError(f"Not a task email template: {template!r}")
    return _deliver(template, to, {**variables, "sender_name": SENDER_NAME})


def get_task_email_sender() -> TaskEmailSender:
    """FastAPI dependency; tests override it to capture task emails (or to fail them)."""
    return deliver_task_email


def get_otp_sender() -> OtpSender:
    """FastAPI dependency; tests override it to capture codes."""
    return deliver_login_otp


def get_reset_sender() -> ResetSender:
    """FastAPI dependency; tests override it to capture reset links."""
    return deliver_password_reset


def get_client_invite_sender() -> InviteSender:
    """FastAPI dependency for the client portal invitation; tests override it to capture the link."""

    return deliver_client_invite


def get_invite_sender() -> InviteSender:
    """FastAPI dependency seam for future invitation-flow integration."""

    return deliver_invite
