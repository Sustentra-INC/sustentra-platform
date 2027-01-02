"""Email as the fallback for contacts without portal access: who gets the text, what Reply-To can be, and the guard
that no test reaches a real mail server. No database: the three lookups the plan makes are replaced."""

from __future__ import annotations

import asyncio
import smtplib
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.core.config import get_settings
from backend.app.services import client_portal_service as portal
from backend.app.services import otp_delivery
from backend.app.services import request_notification_service as notifications

NEW_LINE = "To answer, reply to this email. You can attach files to your reply."


@pytest.fixture
def fallback_on(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("REQUEST_EMAIL_FALLBACK_ENABLED", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def actor(email: str = "jo.o'brien@firm.example.com", role: str = "org_member") -> Any:
    return SimpleNamespace(email=email, role=role)


def unlinked() -> dict[str, Any]:
    return {"email_subject": "S", "message": "Hi", "link": "", "link_label": "",
            "reply_note": "Firm will share a secure link to reply.", "footer": notifications.message_footer("Firm", False)}


def test_off_by_default_the_email_is_unchanged() -> None:
    assert get_settings().request_email_fallback_enabled is False
    assert notifications.answerable_by_email(unlinked(), actor()) == unlinked()
    rendered = otp_delivery.render_email("request_message", unlinked())
    assert rendered.reply_to is None and NEW_LINE not in rendered.text_body + rendered.html_body
    assert "will share a secure link to reply." in rendered.text_body
    assert rendered.text_body.count("Replies to this email are not read.") == 1


def test_a_contact_without_a_link_can_answer_the_sender(fallback_on: Any) -> None:
    out = notifications.answerable_by_email(unlinked(), actor())
    assert out["reply_to"] == "jo.o'brien@firm.example.com"
    rendered = otp_delivery.render_email("request_message", out)
    assert rendered.reply_to == "jo.o'brien@firm.example.com"
    for body in (rendered.text_body, rendered.html_body):
        assert NEW_LINE in body and "secure link" not in body and "not read" not in body
        assert "Sent by Firm through Sustentra." in body and "NEEDS OK" not in body


def test_a_contact_with_portal_access_keeps_todays_email(fallback_on: Any) -> None:
    linked = {**unlinked(), "link": "https://app.example.com/portal?e=1", "link_label": "Open", "reply_note": "",
              "footer": notifications.message_footer("Firm", True)}
    assert notifications.answerable_by_email(linked, actor()) == linked


@pytest.mark.parametrize("address", [
    "jo@firm.example.com\r\nBcc: x@evil.example.com", "a@x.example.com, b@x.example.com",
    "Jo <jo@firm.example.com>", "jo@firm.example.com\x00", "jo @firm.example.com", "not-an-address",
    "jo@firm.example.com\u2028Bcc:x@y.example.com", "",
])
def test_reply_to_is_one_bare_address_or_nothing(address: str, fallback_on: Any) -> None:
    assert notifications.answerable_by_email(unlinked(), actor(address)) == unlinked()
    assert otp_delivery.render_email("request_message", {**unlinked(), "reply_to": address}).reply_to is None


def test_a_client_is_never_the_reply_to(fallback_on: Any) -> None:
    assert "reply_to" not in notifications.answerable_by_email(unlinked(), actor("dana@client.example.com", "client"))


def test_a_subject_cannot_add_a_header() -> None:
    rendered = otp_delivery.render_email(
        "request_message", {**unlinked(), "email_subject": "Hello\r\nBcc: x@evil.example.com"})
    assert "\r" not in rendered.subject and "\n" not in rendered.subject


def test_only_the_request_message_takes_a_reply_to() -> None:
    notice = {"email_subject": "S", "headline": "H", "detail": "", "link": "l", "link_label": "x", "footer": "f",
              "reply_to": "jo@firm.example.com", "sender_name": "n"}
    assert otp_delivery.render_email("request_notice", notice).reply_to is None


@pytest.mark.parametrize("reply_to", ["jo@firm.example.com", None])
def test_both_transports_carry_reply_to(reply_to: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class Smtp:
        def __init__(self, *_a: Any, **_k: Any) -> None: ...
        def __enter__(self) -> "Smtp":
            return self
        def __exit__(self, *_a: Any) -> None: ...
        def send_message(self, message: Any) -> None:
            seen["smtp"] = message["Reply-To"]

    monkeypatch.setattr(otp_delivery.smtplib, "SMTP", Smtp)
    monkeypatch.setitem(__import__("sys").modules, "boto3", SimpleNamespace(
        client=lambda *_a, **_k: SimpleNamespace(send_email=lambda **kw: seen.update(ses=kw.get("ReplyToAddresses")))))
    email = otp_delivery.RenderedEmail("s", "t", "<p>h</p>", reply_to=reply_to)
    settings: Any = SimpleNamespace(smtp_host="h", smtp_port=1, ses_from_address="no-reply@sustentra.example.com")
    otp_delivery._send_smtp(settings, "dana@client.example.com", email)
    otp_delivery._send_ses(settings, "dana@client.example.com", email)
    assert seen == {"smtp": reply_to, "ses": [reply_to] if reply_to else None}


def test_the_guard_records_a_real_smtp_connection_and_a_real_ses_call(no_real_email: list[str]) -> None:
    with pytest.raises(OSError, match="must not send"):
        smtplib.SMTP("localhost", 1025)
    import boto3

    client = boto3.client("sesv2", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
    with pytest.raises(OSError, match="must not send"):
        client.send_email(FromEmailAddress="a@example.com", Destination={"ToAddresses": ["b@example.com"]},
                          Content={"Simple": {"Subject": {"Data": "s"}, "Body": {"Text": {"Data": "t"}}}})
    assert no_real_email == ["SMTP", "SES"]
    no_real_email.clear()  # this test reached them on purpose


# --- who gets a reply by email -------------------------------------------------------------------

def plan(monkeypatch: pytest.MonkeyPatch, contacts: list[dict[str, str]], *, access: dict[str, str] | None = None,
         revoked: tuple[str, ...] = (), message: str = "Any news?", ask: dict[str, Any] | None = None) -> Any:
    access = access or {}

    async def users(_db: Any, _engagement: Any, ids: Any) -> list[dict[str, Any]]:
        return [{"contact_id": i, "email": access[i], "id": uuid.uuid4()} for i in ids if i in access]

    async def statuses(_db: Any, _engagement_id: Any, ids: Any) -> dict[str, Any]:
        return {i: {"status": "revoked" if i in revoked else "none"} for i in ids}

    async def firm(_db: Any, _org: Any) -> str:
        return "Firm"

    monkeypatch.setattr(notifications, "client_users", users)
    monkeypatch.setattr(portal, "portal_statuses", statuses)
    monkeypatch.setattr(notifications, "org_name_of", firm)
    monkeypatch.setattr(notifications, "present_settings", lambda *_: {"clientContacts": contacts})
    engagement = {"id": uuid.uuid4(), "org_id": uuid.uuid4(), "settings": {}}
    ask = ask or {"id": "ASK-1", "state": "requested", "history": [{"kind": "sent"}], "sentAt": "2026-12-01",
                  "requestNumber": 1, "client_contacts": [c["id"] for c in contacts],
                  "sentMessage": {"subject": "secret"}, "source": {"itemLabel": "payroll_2025.xlsx"}}
    return asyncio.run(notifications.plan_fallback(None, engagement, ask, message, follow_up=False))  # type: ignore[arg-type]


def contact(key: str, email: str, name: str = "Dana") -> dict[str, str]:
    return {"id": key, "name": name, "email": email}


def test_the_plan_emails_each_address_once_and_says_who_was_not_emailed(
        monkeypatch: pytest.MonkeyPatch, fallback_on: Any) -> None:
    found = plan(monkeypatch, [
        contact("a", "dana@client.example.com"), contact("b", "DANA@client.example.com"),
        contact("c", "sam@client.example.com"), contact("d", ""), contact("e", "gone@client.example.com"),
        contact("f", "x@client.example.com\r\nBcc: y@evil.example.com"), contact("g", "sam@client.example.com"),
    ], access={"c": "sam@client.example.com"}, revoked=("e",))
    assert [m.to for m in found.emails] == ["dana@client.example.com"]
    assert {r["contactId"]: r["status"] for r in found.report} == {
        "a": "queued", "b": "same_address", "c": "portal", "d": "no_address", "e": "access_removed",
        "f": "no_address", "g": "same_address"}
    variables = found.emails[0].variables
    assert variables["message"] == "Any news?" and variables["link"] == ""
    assert "payroll" not in str(variables) and "secret" not in str(variables)  # only what was written


def test_files_alone_send_no_email(monkeypatch: pytest.MonkeyPatch, fallback_on: Any) -> None:
    found = plan(monkeypatch, [contact("a", "dana@client.example.com")], message="")
    assert found.emails == () and found.report[0]["status"] == "no_text"


@pytest.mark.parametrize("state", ["not_yet_sent", "withdrawn"])
def test_a_request_the_client_cannot_answer_emails_nothing(
        state: str, monkeypatch: pytest.MonkeyPatch, fallback_on: Any) -> None:
    found = plan(monkeypatch, [contact("a", "dana@client.example.com")],
                 ask={"id": "ASK-1", "state": state, "client_contacts": ["a"]})
    assert found.emails == () and found.report == ()


def test_off_the_plan_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    found = plan(monkeypatch, [contact("a", "dana@client.example.com")])
    assert found.emails == () and found.report == ()
