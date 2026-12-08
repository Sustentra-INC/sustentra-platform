# ruff: noqa: F811
"""R-5: sending requests emails the message as the sender edited it. The subject, body and recipients are kept on
every request of the send, emailed through the notification pipeline (here the test sender, which captures what
would reach SES / Mailpit), and the response says per request whether an email was queued. Real Postgres + RLS.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from urllib.parse import parse_qs, urlparse

from backend.tests.db.test_client_portal import (  # noqa: F401 - `clear_mail` and `seeded` are autouse fixtures
    BASE,
    DANA,
    MAIL_FAILS,
    MAILS,
    SAM,
    clear_mail,
    engagement_with_contacts,
    invited_client,
    pytestmark,
    req,
    rows,
    seeded,
)

SOURCE = {"origin": "requests_tab", "itemLabel": "August gap"}
SUBJECT = "Kent Cannery: 2025 emissions verification"
BODY = "Hi Dana,\n\nCould you send the August gas bill?\n\n1. Gas bill, Aug 2025 <urgent> & more\n\nBest,\nJo"


def draft(engagement: str, ask_id: str, **people: Any) -> None:
    made = req("POST", f"{BASE}/{engagement}/requests", "a_member",
               body={"id": ask_id, "type": "clarify", "whatIsNeeded": "Please explain the August gap",
                     "source": SOURCE, **people})
    assert made.status_code == 201, made.text


def send(engagement: str, ask_ids: list[str], **extra: Any) -> Any:
    return req("POST", f"{BASE}/{engagement}/requests/send", "a_member", body={"askIds": ask_ids, **extra})


def messages() -> list[tuple[str, str, dict[str, Any]]]:
    return [m for m in MAILS if m[0] == "request_message"]


def set_contact_email(engagement: str, contact: str, email: str) -> None:
    """Setup validates addresses, so a contact with none (an old record) is written straight to the row."""
    current = rows("SELECT settings FROM engagements WHERE id = $1", engagement)[0]["settings"]
    current = json.loads(current) if isinstance(current, str) else current
    for entry in current["clientContacts"]:
        if entry["id"] == contact:
            entry["email"] = email
    rows("UPDATE engagements SET settings = $2::jsonb WHERE id = $1", engagement, json.dumps(current))


def test_edited_subject_body_and_recipient_are_emailed_and_kept() -> None:
    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    MAILS.clear()
    draft(engagement, "ASK-1")
    sent = send(engagement, ["ASK-1"], subject=SUBJECT, body=BODY, recipients=[{"contactId": ids[DANA["email"]]}])
    assert sent.status_code == 200, sent.text
    out = sent.json()

    # exactly one email: the sender's own, not also the standard notice to the same person
    assert [(t, to) for t, to, _ in MAILS] == [("request_message", DANA["email"])]
    _, _, variables = messages()[0]
    assert variables["email_subject"] == SUBJECT and variables["message"] == BODY
    link = urlparse(variables["link"])
    assert link.path == "/portal" and parse_qs(link.query) == {"e": [engagement], "ask": ["ASK-1"]}

    # what the request keeps
    kept = out["asks"][0]["sentMessage"]
    assert (kept["subject"], kept["body"]) == (SUBJECT, BODY)
    assert kept["recipients"] == [{"contactId": ids[DANA["email"]], "name": DANA["name"], "email": DANA["email"]}]
    stored = rows("SELECT payload FROM workpaper_items WHERE kind = 'ask' AND item_key = 'ASK-1'")[0]["payload"]
    stored = json.loads(stored) if isinstance(stored, str) else stored
    assert stored["sentMessage"]["body"] == BODY and stored["client_contacts"] == [ids[DANA["email"]]]

    # what the response says
    assert out["emails_queued"] == 1 and out["unreached_ask_ids"] == [] and out["warning"] is None
    assert out["email_results"] == [{
        "ask_id": "ASK-1", "queued": True, "reason": None,
        "recipients": [{"contact_id": ids[DANA["email"]], "name": DANA["name"], "kind": "message", "status": "queued",
                        "portal_access": True}]}]

    # the notification row of the portal user records the message's delivery
    assert rows("SELECT email_status FROM notifications WHERE kind = 'request_sent'")[0]["email_status"] == "sent"


def test_the_rendered_email_carries_the_text_as_written_and_the_portal_link() -> None:
    from backend.app.services.otp_delivery import render_email

    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    MAILS.clear()
    draft(engagement, "ASK-1")
    sent = send(engagement, ["ASK-1"], subject=SUBJECT + "\nBcc: x@evil.test", body=BODY,
                recipients=[{"contactId": ids[DANA["email"]]}])
    assert sent.status_code == 200, sent.text
    _, _, variables = messages()[0]
    rendered = render_email("request_message", variables)
    assert rendered.subject == SUBJECT + " Bcc: x@evil.test"  # one line: no header injection
    assert BODY in rendered.text_body and "/portal?" in rendered.text_body
    assert "&lt;urgent&gt; &amp; more" in rendered.html_body and "<urgent>" not in rendered.html_body  # escaped


def test_a_contact_without_portal_access_is_emailed_with_the_portal_link_and_says_so() -> None:
    engagement, ids = engagement_with_contacts()
    draft(engagement, "ASK-1")
    sent = send(engagement, ["ASK-1"], subject="S", body="B", recipients=[{"email": SAM["email"].upper()}])
    assert sent.status_code == 200, sent.text
    assert [(t, to) for t, to, _ in MAILS] == [("request_message", SAM["email"])]
    out = sent.json()
    assert out["emails_queued"] == 1 and out["unreached_ask_ids"] == []
    assert out["email_results"][0]["recipients"][0]["portal_access"] is False
    # no portal link they could not use: the email says a secure link will follow, naming the firm
    variables = messages()[0][2]
    org = rows("SELECT name FROM organizations WHERE id = (SELECT org_id FROM engagements WHERE id = $1)", engagement)[0]["name"]
    assert variables["link"] == "" and variables["reply_note"] == f"{org} will share a secure link to reply."
    from backend.app.services.otp_delivery import render_email

    rendered = render_email("request_message", variables)
    assert "/portal" not in rendered.text_body and "/portal" not in rendered.html_body
    assert variables["reply_note"] in rendered.text_body and variables["reply_note"] in rendered.html_body
    assert out["asks"][0]["client_contacts"] == [ids[SAM["email"]]]  # tagged, so visible once invited


def test_no_email_for_a_recipient_without_an_address() -> None:
    engagement, ids = engagement_with_contacts()
    set_contact_email(engagement, ids[SAM["email"]], "")
    draft(engagement, "ASK-1")
    sent = send(engagement, ["ASK-1"], subject="S", body="B", recipients=[{"contactId": ids[SAM["email"]]}])
    assert sent.status_code == 200, sent.text  # the send itself still goes through
    out = sent.json()
    assert MAILS == [] and out["emails_queued"] == 0
    assert out["email_results"] == [{
        "ask_id": "ASK-1", "queued": False, "reason": "no_address",
        "recipients": [{"contact_id": ids[SAM["email"]], "name": SAM["name"], "kind": "message", "status": "no_address",
                        "portal_access": False}]}]
    assert out["unreached_ask_ids"] == ["ASK-1"]
    assert "Nothing was emailed to Sam Ortiz" in out["warning"] and "nobody to notify" in out["warning"]
    assert rows("SELECT 1 FROM audit_logs WHERE event_type IN ('request_message_sent', 'request_message_failed')") == []


def test_one_recipient_with_an_address_and_one_without_emails_only_the_first() -> None:
    engagement, ids = engagement_with_contacts()
    set_contact_email(engagement, ids[SAM["email"]], "")
    draft(engagement, "ASK-1")
    sent = send(engagement, ["ASK-1"], subject="S", body="B",
                recipients=[{"contactId": ids[SAM["email"]]}, {"contactId": ids[DANA["email"]]}])
    out = sent.json()
    assert [to for _, to, _ in MAILS] == [DANA["email"]] and out["emails_queued"] == 1
    assert [r["status"] for r in out["email_results"][0]["recipients"]] == ["no_address", "queued"]
    assert out["email_results"][0]["queued"] is True and "Nothing was emailed to Sam Ortiz" in out["warning"]


def test_one_email_per_recipient_for_several_requests() -> None:
    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    MAILS.clear()
    for key in ("ASK-1", "ASK-2"):
        draft(engagement, key)
    sent = send(engagement, ["ASK-1", "ASK-2"], subject="S", body="B", recipients=[{"contactId": ids[DANA["email"]]}])
    out = sent.json()
    assert len(messages()) == 1 and out["emails_queued"] == 1
    link = urlparse(messages()[0][2]["link"])
    assert parse_qs(link.query) == {"e": [engagement]}  # several requests: the engagement's list, not one request
    assert [r["queued"] for r in out["email_results"]] == [True, True]
    assert all(a["sentMessage"]["body"] == "B" for a in out["asks"])


def test_the_audit_events_say_what_was_sent_never_the_text_or_the_address() -> None:
    engagement, ids = engagement_with_contacts()
    draft(engagement, "ASK-1")
    sent = send(engagement, ["ASK-1"], subject=SUBJECT, body=BODY, recipients=[{"contactId": ids[DANA["email"]]}])
    assert sent.status_code == 200
    events = rows("SELECT event_type, metadata FROM audit_logs WHERE event_type LIKE 'request_%' ORDER BY id")
    kinds = [e["event_type"] for e in events]
    assert "request_sent" in kinds and kinds.count("request_message_sent") == 1
    meta = {e["event_type"]: (json.loads(e["metadata"]) if isinstance(e["metadata"], str) else e["metadata"])
            for e in events}
    assert meta["request_sent"]["recipient_contact_ids"] == [ids[DANA["email"]]]
    assert meta["request_sent"]["message_emails_queued"] == 1 and meta["request_sent"]["emails_queued"] == 1
    assert meta["request_message_sent"] == {"request_number": 1, "contact_id": ids[DANA["email"]], "ask_ids": ["ASK-1"]}
    dump = json.dumps(meta)
    assert "gas bill" not in dump and DANA["email"] not in dump and "Kent" not in dump


def test_a_failed_delivery_is_recorded_and_never_fails_the_send() -> None:
    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    MAILS.clear()
    MAIL_FAILS["on"] = True
    draft(engagement, "ASK-1")
    sent = send(engagement, ["ASK-1"], subject="S", body="B", recipients=[{"contactId": ids[DANA["email"]]}])
    assert sent.status_code == 200, sent.text
    assert rows("SELECT 1 FROM audit_logs WHERE event_type = 'request_message_failed'")
    assert rows("SELECT email_status FROM notifications WHERE kind = 'request_sent'")[0]["email_status"] == "failed"


def test_without_a_message_the_standard_notice_goes_as_before_and_is_reported() -> None:
    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    MAILS.clear()
    draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])
    draft(engagement, "ASK-2")
    out = send(engagement, ["ASK-1", "ASK-2"]).json()
    assert [(t, to) for t, to, _ in MAILS] == [("request_notice", DANA["email"])]
    assert "sentMessage" not in out["asks"][0]
    assert out["emails_queued"] == 1 and out["unreached_ask_ids"] == ["ASK-2"]
    first, second = out["email_results"]
    assert first["queued"] is True and first["recipients"][0]["kind"] == "notice"
    assert (second["queued"], second["reason"], second["recipients"]) == (False, "no_recipients", [])


def test_a_tagged_contact_without_portal_access_and_no_message_says_no_portal_access() -> None:
    engagement, ids = engagement_with_contacts()
    draft(engagement, "ASK-1", client_contacts=[ids[SAM["email"]]])
    out = send(engagement, ["ASK-1"]).json()
    assert MAILS == [] and out["emails_queued"] == 0
    assert out["email_results"][0]["reason"] == "no_portal_access" and out["email_results"][0]["queued"] is False


def test_only_setup_contacts_can_be_written_to() -> None:
    engagement, ids = engagement_with_contacts()
    draft(engagement, "ASK-1")
    for recipients in ([{"email": "stranger@elsewhere.test"}], [{"contactId": "nope"}],
                       [{"contactId": ids[DANA["email"]], "email": SAM["email"]}]):
        refused = send(engagement, ["ASK-1"], subject="S", body="B", recipients=recipients)
        assert refused.status_code == 422 and refused.json()["detail"] == "unknown_recipient", refused.text
    for bad in ([{}], [{"email": "a@b.test, c@d.test"}], [{"contactId": "x", "phone": "1"}]):
        assert send(engagement, ["ASK-1"], recipients=bad).status_code == 422
    assert send(engagement, ["ASK-1"], subject="x" * 161).status_code == 422
    assert send(engagement, ["ASK-1"], body="x" * 6001).status_code == 422
    assert MAILS == []
    state = rows("SELECT payload->>'state' AS s FROM workpaper_items WHERE item_key = 'ASK-1'")[0]["s"]
    assert state == "not_yet_sent"  # every refusal left the request as it was


def test_another_orgs_engagement_cannot_be_written_to() -> None:
    engagement, ids = engagement_with_contacts()
    draft(engagement, "ASK-1")
    out = req("POST", f"{BASE}/{engagement}/requests/send", "b_member",
              body={"askIds": ["ASK-1"], "subject": "S", "body": "B", "recipients": [{"contactId": ids[DANA["email"]]}]})
    assert out.status_code == 404 and MAILS == []


def test_one_email_per_address_when_the_portal_account_address_differs_from_setup() -> None:
    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])  # the portal account is dana@client.test
    MAILS.clear()
    set_contact_email(engagement, ids[DANA["email"]], "dana.new@client.test")  # Setup now holds another address
    draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])
    out = send(engagement, ["ASK-1"], subject="S", body="B", recipients=[{"contactId": ids[DANA["email"]]}]).json()
    assert [(t, to) for t, to, _ in MAILS] == [("request_message", "dana.new@client.test")]  # no second, standard notice
    assert out["emails_queued"] == 1 and out["email_results"][0]["recipients"][0]["kind"] == "message"
    assert rows("SELECT email_status FROM notifications WHERE kind = 'request_sent'")[0]["email_status"] == "sent"


def limit(monkeypatch: pytest.MonkeyPatch, **limits: int) -> None:
    from backend.app.core.config import get_settings
    from backend.app.services import request_notification_service as service

    changed = get_settings().model_copy(update=limits)
    monkeypatch.setattr(service, "get_settings", lambda: changed)


def test_typed_emails_are_limited_per_person_and_refused_before_anything_is_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    limit(monkeypatch, request_message_user_per_hour=2)
    engagement, ids = engagement_with_contacts()
    for key in ("ASK-1", "ASK-2", "ASK-3"):
        draft(engagement, key)
    both = [{"contactId": ids[DANA["email"]]}, {"contactId": ids[SAM["email"]]}]
    assert send(engagement, ["ASK-1"], subject="S", body="B", recipients=both).status_code == 200  # 2 of 2 used
    assert len(messages()) == 2
    over = send(engagement, ["ASK-2"], subject="S", body="B", recipients=[both[0]])
    assert over.status_code == 429 and over.json()["detail"] == "too_many_emails", over.text
    assert 60 <= int(over.headers["retry-after"]) <= 3600
    assert len(messages()) == 2  # the stub got nothing more
    state = rows("SELECT payload->>'state' AS s, payload ? 'sentMessage' AS kept FROM workpaper_items "
                 "WHERE item_key = 'ASK-2'")[0]
    assert (state["s"], state["kept"]) == ("not_yet_sent", False)  # nothing saved, no number used
    assert rows("SELECT count(*) AS n FROM audit_logs WHERE event_type = 'request_sent'")[0]["n"] == 1
    # a send with no typed email is not limited
    assert send(engagement, ["ASK-3"]).status_code == 200


def test_typed_emails_are_limited_per_org(monkeypatch: pytest.MonkeyPatch) -> None:
    limit(monkeypatch, request_message_org_per_hour=1, request_message_user_per_hour=50)
    engagement, ids = engagement_with_contacts()
    for key in ("ASK-1", "ASK-2"):
        draft(engagement, key)
    one = [{"contactId": ids[DANA["email"]]}]
    assert send(engagement, ["ASK-1"], subject="S", body="B", recipients=one).status_code == 200
    # another member of the same org shares the org budget
    other = req("POST", f"{BASE}/{engagement}/requests/send", "a_admin",
                body={"askIds": ["ASK-2"], "subject": "S", "body": "B", "recipients": one})
    assert other.status_code == 429 and len(messages()) == 1


def test_typed_text_without_recipients_is_refused() -> None:
    engagement, ids = engagement_with_contacts()
    draft(engagement, "ASK-1")
    for extra in ({"subject": "S"}, {"body": "B"}, {"subject": "S", "body": "B", "recipients": []}):
        refused = send(engagement, ["ASK-1"], **extra)
        assert refused.status_code == 422 and refused.json()["detail"] == "recipients_required", refused.text
    assert MAILS == []
    assert rows("SELECT payload->>'state' AS s FROM workpaper_items WHERE item_key = 'ASK-1'")[0]["s"] == "not_yet_sent"


def test_every_message_names_the_firm_in_both_parts() -> None:
    from backend.app.services.otp_delivery import render_email

    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    MAILS.clear()
    draft(engagement, "ASK-1")
    send(engagement, ["ASK-1"], subject="S", body="B",
         recipients=[{"contactId": ids[DANA["email"]]}, {"contactId": ids[SAM["email"]]}])
    org = rows("SELECT name FROM organizations WHERE id = (SELECT org_id FROM engagements WHERE id = $1)", engagement)[0]["name"]
    assert len(messages()) == 2
    for _, _, variables in messages():
        rendered = render_email("request_message", variables)
        assert f"Sent by {org} through Sustentra." in rendered.text_body
        assert f"Sent by {org} through Sustentra." in rendered.html_body


def test_a_portal_contact_without_a_setup_address_got_the_standard_notice_and_the_response_says_so() -> None:
    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    MAILS.clear()
    set_contact_email(engagement, ids[DANA["email"]], "")
    draft(engagement, "ASK-1")
    out = send(engagement, ["ASK-1"], subject="S", body="B", recipients=[{"contactId": ids[DANA["email"]]}]).json()
    assert [(t, to) for t, to, _ in MAILS] == [("request_notice", DANA["email"])]
    result = out["email_results"][0]
    assert out["emails_queued"] == 1 and result["queued"] is True and result["reason"] is None
    assert [(r["kind"], r["status"], r["name"]) for r in result["recipients"]] == [
        ("message", "no_address", DANA["name"]), ("notice", "queued", DANA["name"])]
    assert "Nothing was emailed" not in out["warning"] and "standard notice" in out["warning"]


def test_the_same_address_is_never_emailed_twice_in_one_send() -> None:
    engagement, ids = engagement_with_contacts()
    set_contact_email(engagement, ids[SAM["email"]], DANA["email"].upper())  # a legacy row sharing the address
    draft(engagement, "ASK-1")
    out = send(engagement, ["ASK-1"], subject="S", body="B",
               recipients=[{"contactId": ids[DANA["email"]]}, {"contactId": ids[SAM["email"]]}]).json()
    assert [to for _, to, _ in MAILS] == [DANA["email"]] and out["emails_queued"] == 1
