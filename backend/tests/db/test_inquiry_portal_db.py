# ruff: noqa: F811
"""Inquiry's client side and the due-date hand-over through the real app and Postgres RLS: one draft per gap, also for
two syncs at once; an edited draft kept; an untouched one taken back; uploads tied to a line; what a client sees; Send
with the email setting on and off; the reader's tick. Invented data.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import create_engine, text

from backend.app.api import documents as documents_api
from backend.app.api import reviews as reviews_api
from backend.app.core.config import get_settings
from backend.app.core.db import to_sync_url
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.repositories.extraction_result_repository import PostgresExtractionResultRepository
from backend.app.repositories.pipeline_repository import PostgresPipelineRunRepository
from backend.app.repositories.review_repository import PostgresReviewDecisionRepository
from backend.app.services import evidence_cache, inquiry_handover
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.review_decision_service import ReviewDecisionService
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.workers import inquiry_tick
from backend.tests.db.test_client_portal import (  # noqa: F401 - `clear_mail` and `seeded` are autouse fixtures
    APP_URL,
    BASE,
    MAILS,
    PORTAL,
    _send,
    clear_mail,
    invited_client,
    pytestmark,
    req,
    rows,
    seeded,
)
from backend.tests.db.test_engagements import create
from backend.tests.db.test_inquiry_db import ADMIN_URL, CONTACT, add, add_bill, make, totals, url
from backend.tests.db.test_request_replies import pdf_file
from backend.tests.services.test_calculation_lines import KC, STL

MARTA = "marta@client.test"
SECRET = "Only Ivo may read this."


@pytest.fixture(autouse=True)
def stores(tmp_path: Any) -> Iterator[None]:
    engine = create_engine(to_sync_url(APP_URL or ""), pool_size=2, max_overflow=0)
    original = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service,
                reviews_api.current_service())
    documents_api.configure_services(
        upload_service=DocumentUploadService(storage_service=LocalStorageService(tmp_path / "uploads"),
                                             document_repository=PostgresDocumentRepository(engine)),
        pipeline_service=PipelineOrchestrationService(
            pipeline_repository=PostgresPipelineRunRepository(engine),
            extraction_result_repository=PostgresExtractionResultRepository(engine)))
    reviews_api.configure_service(ReviewDecisionService(repository=PostgresReviewDecisionRepository(engine)))
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    yield
    documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                     storage_service=original[2])
    reviews_api.configure_service(original[3])
    engine.dispose()


@pytest.fixture()
def email_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("REQUEST_EMAIL_FALLBACK_ENABLED", "true")
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("REQUEST_EMAIL_FALLBACK_ENABLED")
    get_settings.cache_clear()


def ended() -> date:
    """The latest Due date that is over for everyone."""

    return inquiry_handover.today() - timedelta(days=1)


def send_line(engagement: str, line: dict[str, Any]) -> dict[str, Any]:
    response = req("POST", url(engagement, "lines", line["id"], "send"))
    assert response.status_code == 200, response.text
    return response.json()


def sent_line(engagement: str, contact: str, due_in: int, **fields: Any) -> dict[str, Any]:
    due = (inquiry_handover.today() + timedelta(days=due_in)).isoformat()
    return send_line(engagement, add(engagement, contact, due=due, **fields))["line"]


def sync(engagement: str) -> dict[str, Any]:
    response = req("POST", url(engagement, "sync"))
    assert response.status_code == 200, response.text
    return response.json()


def tracked(body: dict[str, Any], line: dict[str, Any]) -> dict[str, Any]:
    return next(x for g in body["track"]["groups"] for x in g["lines"] if x["id"] == line["id"])


def asks(engagement: str) -> list[dict[str, Any]]:
    response = req("GET", f"{BASE}/{engagement}/requests/list")
    assert response.status_code == 200, response.text
    return response.json()["items"]


def due_now(engagement: str, line: dict[str, Any]) -> None:
    changed = req("PATCH", url(engagement, "lines", line["id"]),
                  body={"due": ended().isoformat()})
    assert changed.status_code == 200, changed.text


def upload(engagement: str, token: str, line_id: str | None, name: str = "fleet.pdf") -> Any:
    return req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token,
               data={"inquiry_line_id": line_id} if line_id else None, files=[pdf_file(name)], multipart=True)


def test_a_due_date_ends_when_it_has_ended_in_the_westernmost_us_time_zone() -> None:
    evening_before = datetime(2027, 1, 5, 4, tzinfo=UTC)  # 4 January, 8 pm in Los Angeles
    assert inquiry_handover.today(evening_before) == date(2027, 1, 4)
    assert inquiry_handover.today(datetime(2027, 1, 6, 10, 59, tzinfo=UTC)) == date(2027, 1, 5)  # due 5 Jan: not yet
    assert inquiry_handover.today(datetime(2027, 1, 6, 11, tzinfo=UTC)) == date(2027, 1, 6)  # now it has ended


def test_one_draft_after_the_due_date_also_for_two_syncs_at_once() -> None:
    engagement, people = make()
    line = sent_line(engagement, people["Marta Ibarra"], 0)
    add_bill(engagement, "2025-01-01", "2025-08-31", accepted=False)
    assert sync(engagement)["draftsMade"] == 0 and asks(engagement) == []  # the due date itself: not ended yet
    due_now(engagement, line)

    async def both() -> list[Any]:
        return list(await asyncio.gather(*[_send("POST", url(engagement, "sync"), "a_member") for _ in range(2)]))

    answers = asyncio.run(both())
    assert [a.status_code for a in answers] == [200, 200], answers[0].text
    assert sorted(a.json()["draftsMade"] for a in answers) == [0, 1]
    assert sync(engagement)["draftsMade"] == 0
    key = f"ASK-INQ-{line['id']}"
    [ask] = asks(engagement)
    assert (ask["id"], ask["status"], ask["from"], ask["title"], ask["text"], ask["period"]) == (
        key, "draft", "inquiry", "Gas bills, Sep to Dec 2025",
        "Please send the Gas bills for Kansas City Plant, Sep to Dec 2025.", "Sep to Dec 2025")
    assert tracked(sync(engagement), line)["requestId"] == key
    assert MAILS == []  # no email leaves from a send with the setting off, or from a sync

    add_bill(engagement, "2025-09-01", "2025-10-31", accepted=False)  # a late document shrinks what is asked
    sync(engagement)
    assert asks(engagement)[0]["period"] == "Nov to Dec 2025"
    before = totals(engagement)
    add_bill(engagement, "2025-11-01", "2025-12-31", accepted=False)
    assert sync(engagement)["draftsRemoved"] == 1
    assert asks(engagement) == [] and totals(engagement) == before
    after = tracked(sync(engagement), line)
    assert after["status"] == "done" and after["requestId"] is None
    assert len(rows("SELECT 1 FROM workpaper_items WHERE item_key = $1", key)) == 1  # kept


def test_documents_first_no_draft_an_edited_draft_is_kept_and_mark_complete_removes_it() -> None:
    engagement, people = make()
    marta = people["Marta Ibarra"]
    whole = sent_line(engagement, marta, -1)
    add_bill(engagement, "2025-01-01", "2025-12-31", accepted=False)
    assert sync(engagement)["draftsMade"] == 0
    assert tracked(sync(engagement), whole)["requestId"] is None

    edited = sent_line(engagement, marta, -1, facility="St Louis Plant")
    other = sent_line(engagement, marta, -1, facility="St Louis Plant", document="Delivery notes")
    assert sync(engagement)["draftsMade"] == 2
    changed = req("PATCH", f"{BASE}/{engagement}/requests/ASK-INQ-{edited['id']}", body={"whatIsNeeded": "My words"})
    assert changed.status_code == 200, changed.text
    add_bill(engagement, "2025-01-01", "2025-03-31", accepted=False)
    assert req("POST", url(engagement, "lines", other["id"], "complete")).status_code == 409  # nothing for St Louis
    assert [a["text"] for a in asks(engagement) if a["id"].endswith(edited["id"])] == ["My words"]

    add_bill(engagement, "2025-01-01", "2025-03-31", accepted=False, plant="St Louis Plant")
    assert req("POST", url(engagement, "lines", edited["id"], "complete")).status_code == 200
    sync(engagement)
    assert [a["text"] for a in asks(engagement) if a["id"].endswith(edited["id"])] == ["My words"]

    kansas = sent_line(engagement, marta, -1, period="Jan 2025 to Jan 2026")
    assert sync(engagement)["draftsMade"] == 1
    done = req("POST", url(engagement, "lines", kansas["id"], "complete"))
    assert done.status_code == 200, done.text
    assert done.json()["line"]["requestId"] is None
    assert not [a for a in asks(engagement) if a["id"].endswith(kansas["id"])]
    assert req("POST", url(engagement, "lines", kansas["id"], "uncomplete")).status_code == 200
    assert sync(engagement)["draftsMade"] == 0  # the same draft comes back, never a second
    assert [a for a in asks(engagement) if a["id"].endswith(kansas["id"])]


def test_what_a_client_sees_and_an_upload_tied_to_a_line() -> None:
    engagement, people = make()
    token = invited_client(engagement, people["Marta Ibarra"], MARTA)
    fleet = sent_line(engagement, people["Marta Ibarra"], 30, document="Vehicle list", category="",
                      categoryKey="", facility="Company-wide", period="")
    gas = sent_line(engagement, people["Marta Ibarra"], -1)
    draft = add(engagement, people["Marta Ibarra"], message="Not sent yet.")
    assert req("PATCH", url(engagement, "lines", gas["id"]), body={"message": "A later edit"}).status_code == 409
    with_access = req("PATCH", f"{BASE}/{engagement}", body={"settings": {"clientContacts": [
        {"id": people["Marta Ibarra"], "name": "Marta Ibarra", "email": MARTA},
        {"name": "Ivo Brandt", "email": "ivo@client.test"}]}})
    assert with_access.status_code == 200, with_access.text
    ivo = next(c["id"] for c in with_access.json()["settings"]["clientContacts"] if c["name"] == "Ivo Brandt")
    sent_line(engagement, ivo, 30, document="Delivery notes", message=SECRET)

    def seen() -> dict[str, Any]:
        response = req("GET", f"{PORTAL}/engagements/{engagement}/inquiry", token)
        assert response.status_code == 200, response.text
        return {i["id"]: i for i in response.json()["items"]}

    items = seen()
    assert set(items) == {fleet["id"], gas["id"]}
    assert items[gas["id"]] == {"id": gas["id"], "title": "Gas bills, Kansas City Plant", "period": "Jan to Dec 2025",
                                "due": ended().isoformat(), "files": [],
                                "message": "Please send the Gas bills."}

    # another contact's line, its message included, is not there
    assert SECRET not in req("GET", f"{PORTAL}/engagements/{engagement}/inquiry", token).text
    stored = "SELECT count(*) AS n FROM s1_documents WHERE engagement_id = $1"
    other, others = make()
    for wrong in (draft["id"], sent_line(other, others["Marta Ibarra"], -1)["id"], "nonsense"):
        refused = upload(engagement, token, wrong)
        assert (refused.status_code, refused.json()) == (404, {"detail": "line_not_found"})
    assert rows(stored, engagement)[0]["n"] == 0

    before = totals(engagement)
    made = upload(engagement, token, fleet["id"], "Fleet list March.pdf")
    assert made.status_code == 201 and [i["name"] for i in made.json()["items"]] == ["Fleet list March.pdf"]
    [file] = seen()[fleet["id"]]["files"]
    assert file["name"] == "Fleet list March.pdf" and file["uploadedAt"]
    body = req("GET", url(engagement)).json()
    assert tracked(body, fleet)["status"] == "done" and len(tracked(body, fleet)["received"]) == 1
    assert tracked(body, gas)["received"] == []
    assert [r["fileName"] for r in tracked(body, fleet)["received"]] == ["Fleet list March.pdf"]
    assert rows("SELECT count(*) AS n FROM inquiry_uploads")[0]["n"] == 1
    assert totals(engagement) == before

    assert sync(engagement)["draftsMade"] == 1
    key = f"ASK-INQ-{gas['id']}"
    sent = req("POST", f"{BASE}/{engagement}/requests/send", body={"askIds": [key]})
    assert sent.status_code == 200, sent.text
    assert [a["status"] for a in asks(engagement)] == ["sent"]
    assert upload(engagement, token, gas["id"], "march.pdf").status_code == 201
    assert [(a["status"], a["lastReplyKind"]) for a in asks(engagement)] == [("pending", "client")]
    thread = req("GET", f"{PORTAL}/engagements/{engagement}/requests/{key}/thread", token).json()
    assert [(r["body"], r["files"]) for r in thread["replies"]] == [("Uploaded by client: march.pdf", [])]
    assert tracked(req("GET", url(engagement)).json(), gas)["noDates"] is False  # not read yet: received only
    assert req("GET", f"{PORTAL}/engagements/{engagement}/inquiry", "a_member").status_code == 404


def test_send_emails_only_with_the_setting_on(email_on: None) -> None:
    engagement, people = make()
    body = send_line(engagement, add(engagement, people["Marta Ibarra"]))
    assert body["email"] == {"sent": True, "result": "queued", "note": None}
    [(template, to, variables)] = MAILS
    assert (template, to, variables["message"], variables["link"]) == (
        "request_message", MARTA, "Please send the Gas bills.", "")
    assert variables["reply_to"] == "member@acme.test"
    assert rows("SELECT email_result FROM inquiry_lines")[0]["email_result"] == "sent"


def test_the_readers_tick_makes_the_draft() -> None:
    engagement, people = make()
    covered = sent_line(engagement, people["Marta Ibarra"], -1)
    line = sent_line(engagement, people["Marta Ibarra"], -1, facility="St Louis Plant")
    add_bill(engagement, "2025-01-01", "2025-12-31", accepted=False)  # the tick must read what has arrived
    assert inquiry_tick.run() == 1 and inquiry_tick.run() == 0
    assert covered["id"] != line["id"]
    assert [a["id"] for a in asks(engagement)] == [f"ASK-INQ-{line['id']}"]
    assert MAILS == []


def test_a_failed_read_keeps_a_persons_figure_when_the_file_is_sent_again() -> None:
    engagement, people = make()
    token = invited_client(engagement, people["Marta Ibarra"], MARTA)
    content = pdf_file("bill.pdf")[1]
    original = add_bill(engagement, "2025-01-01", "2025-01-31", accepted=True)
    engine = create_engine(to_sync_url(ADMIN_URL or ""))
    with engine.begin() as c:  # typed and accepted by hand, then reading the stored file failed
        c.execute(text("""UPDATE s1_review_decisions SET record = jsonb_set(record, '{decision}', '"edited"')
                          WHERE document_id = :d"""), {"d": original})
        c.execute(text("UPDATE s1_documents SET processing_status = 'failed', content_sha256 = :h, record = record || "
                       "jsonb_build_object('processing_status', 'failed', 'content_sha256', CAST(:h AS text)) "
                       "WHERE document_id = :d"), {"d": original, "h": hashlib.sha256(content).hexdigest()})
    engine.dispose()
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    before = totals(engagement)

    teammate = req("POST", f"{BASE}/{engagement}/documents/upload", files=[pdf_file("bill.pdf")], file_field="file")
    assert teammate.status_code == 200, teammate.text
    assert teammate.json()["exact_duplicate_of"] == original
    assert upload(engagement, token, None, "bill.pdf").status_code == 201

    copies = rows("SELECT record->>'exact_duplicate_of' AS of FROM s1_documents WHERE engagement_id = $1 "
                  "AND document_id <> $2", engagement, original)
    assert [row["of"] for row in copies] == [original] * 2
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    assert totals(engagement) == before


def test_one_contact_never_gets_anothers_message_file_name_or_file() -> None:
    made = create("a_member", settings={"facilities": [KC, STL], "clientContacts": [
        CONTACT, {"name": "Jo Hale", "email": "jo@client.test", "title": "Ops"}]},
                  reporting_period_start="2025-01-01", reporting_period_end="2025-12-31")
    engagement, people = made["id"], {c["name"]: c["id"] for c in made["settings"]["clientContacts"]}
    marta, jo = people["Marta Ibarra"], people["Jo Hale"]
    marta_token = invited_client(engagement, marta, MARTA)
    jo_token = invited_client(engagement, jo, "jo@client.test")
    line = sent_line(engagement, marta, -2, message="For Marta only")
    add(engagement, marta, message="NOT SENT YET")

    def listed(token: str) -> str:
        response = req("GET", f"{PORTAL}/engagements/{engagement}/inquiry", token)
        assert response.status_code == 200, response.text
        return response.text

    assert "For Marta only" in listed(marta_token) and "NOT SENT" not in listed(marta_token)
    assert "missing" not in listed(marta_token) and listed(jo_token) == '{"items":[]}'

    assert sync(engagement)["draftsMade"] == 1
    key = f"ASK-INQ-{line['id']}"
    assert req("POST", f"{BASE}/{engagement}/requests/send", body={"askIds": [key]}).status_code == 200
    assert upload(engagement, marta_token, line["id"], "marta-upload.pdf").status_code == 201
    replies = f"{PORTAL}/engagements/{engagement}/requests/{key}/replies"
    for body in ("See attached", ""):
        sent = req("POST", replies, marta_token, data={"body": body}, files=[pdf_file("marta-reply.pdf")],
                   multipart=True)
        assert sent.status_code == 201, sent.text

    def thread(token: str) -> list[dict[str, Any]]:
        return req("GET", f"{PORTAL}/engagements/{engagement}/requests/{key}/thread", token).json()["replies"]

    own = thread(marta_token)
    assert [(r["body"], [f["name"] for f in r["files"]]) for r in own] == [
        ("Uploaded by client: marta-upload.pdf", []), ("See attached", ["marta-reply.pdf"]), ("", ["marta-reply.pdf"])]
    assert [(r["body"], r["files"]) for r in thread(jo_token)] == [("See attached", [])]
    team = req("GET", f"{BASE}/{engagement}/requests/{key}/thread").text
    assert "marta-upload.pdf" in team and "marta-reply.pdf" in team

    reply = own[1]
    at = f"{replies}/{reply['id']}/files/{reply['files'][0]['id']}"
    for tail in ("/download", "/preview", "/pages/1/image"):
        refused = req("GET", at + tail, jo_token)
        assert (refused.status_code, refused.json()) == (404, {"detail": "file_not_found"}), tail
    assert req("GET", at + "/download", marta_token).status_code == 200


def two_contacts() -> tuple[str, str, str, str, str]:
    made = create("a_member", settings={"facilities": [KC, STL], "clientContacts": [
        CONTACT, {"name": "Jo Hale", "email": "jo@client.test", "title": "Ops"}]},
                  reporting_period_start="2025-01-01", reporting_period_end="2025-12-31")
    engagement, people = made["id"], {c["name"]: c["id"] for c in made["settings"]["clientContacts"]}
    return engagement, people["Marta Ibarra"], people["Jo Hale"], "Marta Ibarra", "Jo Hale"


def raised(engagement: str, contacts: list[str]) -> str:
    made = req("POST", f"{BASE}/{engagement}/requests", body={
        "id": "ASK-1", "type": "clarify", "whatIsNeeded": "Please send the August figures.",
        "source": {"origin": "requests_tab", "itemLabel": "August gap"}, "client_contacts": contacts})
    assert made.status_code == 201, made.text
    assert req("POST", f"{BASE}/{engagement}/requests/send", body={"askIds": ["ASK-1"]}).status_code == 200
    return f"{PORTAL}/engagements/{engagement}/requests/ASK-1"


def counts(engagement: str, token: str) -> tuple[int, int]:
    got = req("GET", f"{PORTAL}/engagements/{engagement}/requests", token)
    assert got.status_code == 200, got.text
    view = got.json()["groups"][0]["requests"][0]
    one = req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread", token).json()["request"]
    assert (one["replyCount"], one["fileCount"]) == (view["replyCount"], view["fileCount"])
    return view["replyCount"], view["fileCount"]


def test_a_clients_counts_hold_only_what_they_can_see() -> None:
    engagement, marta, jo, *_ = two_contacts()
    marta_token = invited_client(engagement, marta, MARTA)
    jo_token = invited_client(engagement, jo, "jo@client.test")
    base = raised(engagement, [marta, jo])
    for body in ("See attached", ""):
        sent = req("POST", f"{base}/replies", marta_token, data={"body": body}, files=[pdf_file("marta.pdf")],
                   multipart=True)
        assert sent.status_code == 201, sent.text
    assert counts(engagement, marta_token) == (2, 2)
    assert counts(engagement, jo_token) == (1, 0)


def test_a_file_recorded_from_a_contacts_own_email_is_theirs_to_see(email_on: None) -> None:
    engagement, marta, jo, *_ = two_contacts()
    base = raised(engagement, [marta, jo])
    saved = req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies",
                data={"body": "", "receivedByEmailFrom": marta}, files=[pdf_file("by-mail.pdf")], multipart=True)
    assert saved.status_code == 201, saved.text
    marta_token = invited_client(engagement, marta, MARTA)  # invited after the answer was recorded
    jo_token = invited_client(engagement, jo, "jo@client.test")

    def thread(token: str) -> list[dict[str, Any]]:
        return req("GET", f"{base}/thread", token).json()["replies"]

    [own] = thread(marta_token)
    assert [f["name"] for f in own["files"]] == ["by-mail.pdf"] and thread(jo_token) == []
    assert (counts(engagement, marta_token), counts(engagement, jo_token)) == ((1, 1), (0, 0))
    at = f"{base}/replies/{own['id']}/files/{own['files'][0]['id']}/download"
    assert req("GET", at, marta_token).status_code == 200 and req("GET", at, jo_token).status_code == 404
    # no record of the sender's address (an answer recorded before this was kept): it stays hidden
    rows("UPDATE audit_logs SET metadata = metadata - 'contact_email_sha256' WHERE event_type = 'request_reply_added'")
    assert thread(marta_token) == [] and req("GET", at, marta_token).status_code == 404
