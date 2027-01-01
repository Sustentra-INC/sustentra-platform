# ruff: noqa: F811
"""Drafts by Sustentra's AI through the real app and Postgres, with a stand-in for the AI (no call ever leaves), and
the activity rows of Inquiry and requests. Invented data.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from io import BytesIO
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.adapters.llm.base import LlmUnavailable, StructuredReply, TokenUsage
from backend.app.api import request_drafts as api
from backend.app.core.config import get_settings
from backend.app.services import request_conclusion
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.db.test_client_portal import (  # noqa: F401 - `clear_mail` and `seeded` are autouse fixtures
    BASE,
    PORTAL,
    clear_mail,
    invited_client,
    pytestmark,
    req,
    rows,
    seeded,
)
from backend.tests.db.test_inquiry_db import add, make, url
from backend.tests.db.test_inquiry_portal_db import (  # noqa: F401 - `stores` is an autouse fixture
    MARTA,
    due_now,
    raised,
    sent_line,
    stores,
    sync,
    two_contacts,
    upload,
)
from backend.tests.db.test_request_replies import pdf_file


class StandIn:
    provider = "anthropic"
    model = "stand-in"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.text = "Please send the August figures."
        self.fails = False

    def structured(self, *, system: str, content: str, output_type: Any, max_tokens: int) -> Any:
        self.calls.append({"system": system, "content": json.loads(content)})
        if self.fails:
            raise LlmUnavailable("no", cause_name="Timeout")
        return StructuredReply("ok", output_type(text=self.text), self.model, TokenUsage(10, 5), 7, "req-1", "end_turn")


@pytest.fixture()
def ai(monkeypatch: pytest.MonkeyPatch) -> Iterator[StandIn]:
    stand_in = StandIn()
    monkeypatch.setenv("AI_SUGGESTIONS_ENABLED", "true")
    get_settings.cache_clear()
    monkeypatch.setattr(api, "new_client", lambda settings: stand_in)
    yield stand_in
    monkeypatch.delenv("AI_SUGGESTIONS_ENABLED")
    get_settings.cache_clear()


def sent_request() -> tuple[str, str]:
    engagement, people = make()
    token = invited_client(engagement, people["Marta Ibarra"], MARTA)
    made = req("POST", f"{BASE}/{engagement}/requests", body={
        "id": "ASK-1", "type": "clarify", "whatIsNeeded": "Please send the August figures.",
        "source": {"origin": "requests_tab", "itemLabel": "August gap", "period": "Aug 2025"},
        "client_contacts": [people["Marta Ibarra"]]})
    assert made.status_code == 201, made.text
    assert req("POST", f"{BASE}/{engagement}/requests/send", body={"askIds": ["ASK-1"]}).status_code == 200
    return engagement, token


def draft(engagement: str, token: str = "a_member", ask: str = "ASK-1", **body: Any) -> Any:
    return req("POST", f"{BASE}/{engagement}/requests/{ask}/draft", token, body=body)


def summaries(engagement: str) -> list[tuple[str, str, str]]:
    got = req("GET", f"{BASE}/{engagement}/activity?limit=200")
    assert got.status_code == 200, got.text
    return [(i["label"], i["actor"]["name"], i["summary"]) for i in reversed(got.json()["items"])]


def usage() -> int:
    return rows("SELECT count(*) AS n FROM ai_usage WHERE feature = 'request_draft'")[0]["n"]


def test_a_draft_saves_and_sends_nothing_and_is_the_ais_own_row(ai: StandIn) -> None:
    engagement, _token = sent_request()
    before = rows("SELECT payload::text AS p FROM workpaper_items WHERE item_key = 'ASK-1'")[0]["p"]
    assert req("GET", f"{BASE}/{engagement}/request-drafts").json() == {"available": True}
    for kind, body in (("chaser", {}), ("improve", {"text": "send august figures"}), ("reason", {})):
        got = draft(engagement, kind=kind, **body)
        assert got.status_code == 200 and got.json() == {"text": "Please send the August figures."}, got.text
    assert ai.calls[1]["content"]["auditor_text"] == "send august figures"
    assert usage() == 3 and rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 0
    assert rows("SELECT payload::text AS p FROM workpaper_items WHERE item_key = 'ASK-1'")[0]["p"] == before
    said = [s for s in summaries(engagement) if "drafted" in s[2]]
    assert [(label, who) for label, who, _ in said] == [
        ("Message drafted", "Sustentra's AI"), ("Message drafted", "Sustentra's AI"),
        ("Conclusion drafted", "Sustentra's AI")]


def test_refusals(ai: StandIn) -> None:
    engagement, token = sent_request()
    ai.text = "Please send the 9 invoices by Friday."
    got = draft(engagement, kind="chaser")
    assert (got.status_code, got.json()) == (422, {"detail": "draft_unsupported"}) and usage() == 1
    assert draft(engagement, kind="improve").json() == {"detail": "text_required"}
    assert draft(engagement, token, kind="chaser").status_code == 404  # a client
    assert req("GET", f"{BASE}/{engagement}/request-drafts", token).status_code == 404
    assert draft(engagement, "b_member", kind="chaser").status_code == 404
    assert draft(engagement, ask="ASK-NO", kind="chaser").status_code == 404
    ai.fails = True
    assert draft(engagement, kind="chaser").json() == {"detail": "ai_unavailable"}
    calls = len(ai.calls)
    rows("UPDATE ai_usage SET cost_microusd = 1000000000")
    assert draft(engagement, kind="chaser").json() == {"detail": "ai_limit_reached"} and len(ai.calls) == calls


def test_with_the_ai_off_there_is_no_button_and_no_call() -> None:
    engagement, _token = sent_request()
    assert req("GET", f"{BASE}/{engagement}/request-drafts").json() == {"available": False}
    got = draft(engagement, kind="chaser")
    assert (got.status_code, got.json()) == (503, {"detail": "ai_off"}) and usage() == 0


def test_the_activity_words_of_inquiry_and_requests_once_each_and_the_workbook() -> None:
    engagement, people = make()
    marta = people["Marta Ibarra"]
    token = invited_client(engagement, marta, MARTA)
    spare = add(engagement, marta, document="Delivery notes")
    assert req("PATCH", url(engagement, "lines", spare["id"]), body={"period": "2025"}).status_code == 200
    assert req("PATCH", url(engagement, "lines", spare["id"]), body={"period": "2025"}).status_code == 200  # no change
    assert req("DELETE", url(engagement, "lines", spare["id"])).status_code == 204
    line = sent_line(engagement, marta, 1)
    assert upload(engagement, token, line["id"]).status_code == 201
    assert req("POST", url(engagement, "lines", line["id"], "complete")).status_code == 200
    assert req("POST", url(engagement, "lines", line["id"], "uncomplete")).status_code == 200
    due_now(engagement, line)
    assert sync(engagement)["draftsMade"] == 1
    key = f"ASK-INQ-{line['id']}"
    assert req("POST", f"{BASE}/{engagement}/requests/send", body={"askIds": [key]}).status_code == 200
    replied = req("POST", f"{PORTAL}/engagements/{engagement}/requests/{key}/replies", token,
                  data={"body": "SECRET-BODY"}, multipart=True, files=[])
    assert replied.status_code == 201, replied.text
    assert req("POST", f"{BASE}/{engagement}/requests/{key}/follow-up", body={}).status_code == 201
    closed = req("POST", f"{BASE}/{engagement}/requests/{key}/conclude",
                 body={"outcome": "no_evidence", "reason": "SECRET-REASON"})
    assert closed.status_code == 200, closed.text

    found = summaries(engagement)
    labels = [label for label, _, _ in found]
    for label in ("Inquiry: document removed", "Inquiry: document sent",
                  "Inquiry: document received", "Inquiry: marked complete", "Inquiry: unmarked",
                  "Inquiry: draft request made for a gap", "Client replied", "Follow-up sent", "Request closed"):
        assert labels.count(label) == 1, (label, labels)
    assert labels.count("Inquiry: document added") == 2 and labels.count("Inquiry: document edited") == 2 
    draft_row = next(s for s in found if s[0] == "Inquiry: draft request made for a gap")
    assert draft_row[1] == "Sustentra's AI"
    assert rows("SELECT actor_user_id FROM audit_logs WHERE event_type = 'inquiry_draft_request_made'")[0][
        "actor_user_id"] is None
    text = " ".join(s[2] for s in found)
    assert "Delivery notes" in text and "Gas bills" in text and ": No evidence" in text
    assert "SECRET" not in text and "(deleted)" not in text

    ask = json.loads(rows("SELECT payload::text AS p FROM workpaper_items WHERE item_key = $1", key)[0]["p"])
    assert request_conclusion.public(ask)
    book = load_workbook(BytesIO(build_workbook(engagement={"name": "E", "client_name": "C", "settings": {}},
                                                recalculation={}, register={}, items=[{"kind": "ask", "payload": ask}],
                                                exported_by="member@acme.test")))
    header, row = [[c.value for c in r] for r in list(book["Requests"].iter_rows())[:2]]
    assert dict(zip(header, row, strict=True))["Conclusion"] == "Evidence not obtained"
    assert dict(zip(header, row, strict=True))["Reason"] == "SECRET-REASON"


@pytest.mark.parametrize("tagged", [["Marta Ibarra"], ["Marta Ibarra", "Jo Hale"]])
def test_a_message_is_drafted_only_from_what_its_own_contact_may_see(ai: StandIn, tagged: list[str]) -> None:
    engagement, marta, jo, *_ = two_contacts()
    tokens = {"Marta Ibarra": invited_client(engagement, marta, MARTA),
              "Jo Hale": invited_client(engagement, jo, "jo@client.test")}
    people = {"Marta Ibarra": marta, "Jo Hale": jo}
    base = raised(engagement, [people[n] for n in tagged])
    for name, word in (("Marta Ibarra", "marta"), ("Jo Hale", "jo")):
        sent = req("POST", f"{base}/replies", tokens[name], data={"body": f"words of {word}"},
                   files=[pdf_file(f"file-of-{word}.pdf")], multipart=True)
        assert sent.status_code == 201, sent.text
    ai.text = "Please send the August figures."
    for kind, body in (("chaser", {}), ("improve", {"text": "send august figures"})):
        assert draft(engagement, kind=kind, **body).status_code == 200
        given = json.dumps(ai.calls[-1]["content"])
        assert "words of jo" not in given and "file-of-jo" not in given, kind
        alone = len(tagged) == 1
        assert ("words of marta" in given, "file-of-marta.pdf" in given) == (alone, alone), kind
    assert draft(engagement, kind="reason").status_code == 200  # stays in the audit file: the whole thread
    assert "words of jo" in json.dumps(ai.calls[-1]["content"])
