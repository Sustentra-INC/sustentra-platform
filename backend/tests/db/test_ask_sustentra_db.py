"""Ask Sustentra (B-8) through the real app and Postgres RLS, with a scripted fake in place of the model.

No AI call is made. What is proved here: the lookups read the engagement's own live data and nothing else, every
answer cites sources that a lookup of the question returned, a missing answer is said plainly, the monthly limit and
the roles and scope are enforced, each call is in the usage ledger, one audit event per question carries no words,
and nothing is written or sent. The documents come from the recalculation tests' FakeStore (as test_evidence_actions).

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from backend.tests.services.ask_stated import stated
from backend.app.adapters.llm.base import StructuredReply, TokenUsage
from backend.app.api import assistant as assistant_api
from backend.app.api import documents as documents_api
from backend.app.api import recalculation as recalculation_api
from backend.app.core.config import Settings
from backend.app.core.security_primitives import hash_token
from backend.app.services import ask_sustentra as ask
from backend.app.services import ask_tools
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.db.test_engagements import ADMIN_URL, _call, ORG_A, ORG_B, ORIGIN, _admin, call, pytestmark  # noqa: F401
from backend.tests.db.test_evidence_actions import BASE, add_gas, path, seeded, store  # noqa: F401
from backend.tests.services.test_calculation_lines import _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

ON = Settings(environment="test", git_sha="t", ALLOWED_ORIGINS=ORIGIN, ai_suggestions_enabled=True,  # type: ignore[call-arg]
              ai_monthly_cap_usd=1.0)
OFF = Settings(environment="test", git_sha="t", ALLOWED_ORIGINS=ORIGIN, ai_suggestions_enabled=False)  # type: ignore[call-arg]
COST = 20_000  # micro-USD per call of the fake
SECRET = "ZZ-SECRET-QUESTION-WORDS"
CLIENT_USER = uuid.UUID("aaaaaaaa-9999-0000-0000-0000000000e1")
FACILITIES = [{"facilityId": "F1", "name": "Kent Cannery"}, {"facilityId": "F2", "name": "Tacoma Works"}]
CONTACTS = [{"name": "Dana Ortiz", "email": "dana@client.test"}, {"name": "Lee Park", "email": "lee@client.test"}]


class FakeModel:
    """The model: replies in order, each a Step (or a function of the request's content)."""

    provider = "anthropic"
    model = "claude-sonnet-5-5"

    def __init__(self, *replies: Any, cost: int = COST, fail: bool = False, outcomes: list[str] | None = None,
                 delay: float = 0.0, judge: Any = None) -> None:
        self.replies, self.cost, self.fail, self.contents = list(replies), cost, fail, []
        self.outcomes, self.delay = list(outcomes or []), delay
        self.judge, self.judged = judge, []  # the second reading: agrees unless a test says otherwise
        self.error: BaseException | None = None
        self.systems: list[str] = []

    def structured(self, *, system: str, content: str, output_type: Any, max_tokens: int) -> StructuredReply[Any]:
        assert output_type in (ask.Step, ask.GeneralReply, ask.Judgement) and max_tokens == ask.MAX_STEP_TOKENS
        if output_type is ask.Judgement:
            self.judged.append(content)
            said = self.judge(content) if self.judge else {"verdicts": [
                {"sentence": s["sentence"], "follows": True} for s in json.loads(content)["sentences"]]}
            return StructuredReply(outcome="ok", output=output_type.model_validate(said), model="claude-sonnet-5-5",
                                   usage=TokenUsage(input_tokens=2_000, output_tokens=300), cost_microusd=self.cost,
                                   request_id="req-judge", stop_reason="end_turn")
        self.contents.append(content)
        self.systems.append(system)
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise ConnectionError("the network is down")
        reply = self.replies.pop(0)
        try:
            step = reply(content) if callable(reply) else reply
        except BaseException as exc:  # a broken script must fail the test with its reason, never hang the thread
            self.error = exc
            print("FAKE MODEL SCRIPT ERROR", repr(exc))
            raise
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        return StructuredReply(outcome=outcome, output=output_type.model_validate(step) if outcome == "ok" else None, model="claude-sonnet-5-5",
                               usage=TokenUsage(input_tokens=2_000, output_tokens=300), cost_microusd=self.cost,
                               request_id="req-ask", stop_reason="end_turn")


def tools(*calls: tuple[str, dict[str, str]]) -> dict[str, Any]:
    return {"tool_calls": [{"tool": t, "arguments": a} for t, a in calls]}


def refs_in(content: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r'"ref":"([^"]+)"', content)))


def ref_of(refs: list[str], prefix: str) -> str:
    """The first ref starting with ``prefix`` (an AssertionError, never StopIteration: that would hang the thread)."""

    found = [r for r in refs if r.startswith(prefix)]
    assert found, f"no ref starting {prefix!r} in {refs}"
    return found[0]


def final(pick: Callable[[list[str]], tuple[str, list[str]]], **extra: Any) -> Callable[[str], dict[str, Any]]:
    """A final answer built from the refs the lookups returned (so it cites what is really there)."""

    def build(content: str) -> dict[str, Any]:
        text, cited = pick(refs_in(content))
        return {"answer": text, "cited": cited, **extra}

    return build


@pytest.fixture(autouse=True)
def fresh_throttle() -> None:
    assistant_api.reset_throttle()


@pytest.fixture
def wired(store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> FakeStore:  # noqa: F811
    """The documents the assistant reads: the same fake store under the tree and the recalculation."""

    monkeypatch.setattr(recalculation_api, "_service", lambda: EngagementRecalculationService(store, store, store))
    monkeypatch.setattr(documents_api, "_upload_service", documents_api.current_upload_service())  # the documents list
    return store


def use(monkeypatch: pytest.MonkeyPatch, model: FakeModel | None, settings: Settings = ON) -> None:
    monkeypatch.setattr(assistant_api, "get_settings", lambda: settings)
    monkeypatch.setattr(assistant_api, "new_client", lambda s, timeout_s=None: model)


def engagement(store: FakeStore, docs: int = 1, settings: dict[str, Any] | None = None,  # noqa: F811
               token: str = "a_member") -> str:
    body = {"name": "FY2025", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-03-31",
            "settings": settings if settings is not None else {"facilities": FACILITIES, "clientContacts": CONTACTS}}
    made = call("POST", BASE, token, body)
    assert made.status_code == 201, made.text
    eid = made.json()["id"]
    for i in range(docs):
        store.add_document(f"D{i}", "CT-S1-FUELQTY", [_gas(310 + i, "2025-01-16", "2025-02-15", plant="Kent Cannery")], engagement_id=eid,
                           org_id=str(ORG_A))
        store.documents[-1]["file_name"] = f"gas-bill-{i}.pdf"
    return eid


def ask_it(eid: str, question: str = "What did Kent use?", token: str = "a_member", **body: Any) -> Any:
    return call("POST", path(eid, "assistant/ask"), token, {"question": question, **body})


def rows(sql: str, *args: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in asyncio.run(_admin(sql, *args))]


def audit_events(eid: str) -> list[dict[str, Any]]:
    found = rows("SELECT actor_user_id, actor_role, metadata, target_id FROM audit_logs "
                 "WHERE event_type = 'assistant_question' AND target_type = 'engagement_assistant' AND target_id = $1 "
                 "ORDER BY created_at", eid)
    return [{**r, "metadata": json.loads(r["metadata"]) if isinstance(r["metadata"], str) else r["metadata"]}
            for r in found]


def usage(eid: str) -> list[dict[str, Any]]:
    return rows("SELECT feature, provider, outcome, input_tokens, output_tokens, cost_microusd FROM ai_usage "
                "WHERE engagement_id = $1::uuid", eid)


def counts() -> dict[str, int]:
    return {t: rows(f"SELECT count(*) AS n FROM {t}")[0]["n"] for t in ("workpaper_items", "engagement_comments",
                                                                         "request_replies")}


FULL_LOOKUP = tools(("get_engagement", {}), ("list_documents", {}), ("get_evidence_tree", {}),
                    ("get_recalculation", {}))


# --- answers from live data -----------------------------------------------------------------------------------

def test_an_answer_reads_the_engagements_data_and_cites_documents_lines_and_totals(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    line = "s1:stationary:natural-gas:f1"

    def second(content: str) -> dict[str, Any]:
        assert f'"line_key":"{line}"' in content or line in content  # the tree named the line
        return tools(("get_line_schedule", {"line_key": line}), ("get_document_values", {"document_id": "D0"}))

    def pick(refs: list[str]) -> tuple[str, list[str]]:
        page_doc = ref_of(refs, "doc:D0#p")
        line_ref = ref_of(refs, "line:")
        total = ref_of(refs, "calc:scope1")
        return (f"Kent's gas bill for 2025-01-16 to 2025-02-15 reads 310 MMBtu [{page_doc}], filed on the line "
                f"[{line_ref}]. Scope 1 recalculates to 16 t CO2e [{total}].", [page_doc, line_ref, total])

    facts = [stated("reads 310 MMBtu", ("doc:D0", "310", "MMBtu")),
             stated("Kent's gas bill for 2025-01-16 to 2025-02-15", ("doc:D0",)),
             stated("Scope 1 recalculates to 16 t CO2e", ("calc:scope1", "16", "t CO2e"))]
    model = FakeModel(FULL_LOOKUP, second, final(pick, facts=facts))
    use(monkeypatch, model)
    response = ask_it(eid)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "answered" and body["draft_request"] is None
    assert "310 MMBtu" in body["answer"] and "16 t CO2e" in body["answer"]
    cites = {c["ref"]: c for c in body["citations"]}
    assert cites["doc:D0#p1"]["document_id"] == "D0" and cites["doc:D0#p1"]["page"] == 1
    assert cites[f"line:{line}"]["kind"] == "line" and cites["calc:scope1"]["kind"] == "calculation"
    assert body["tools_used"] == ["get_engagement", "list_documents", "get_evidence_tree", "get_recalculation",
                                  "get_line_schedule", "get_document_values"]
    # the data the model saw is this engagement's: its documents, its facilities and its totals
    seen = model.contents[-1]
    assert "gas-bill-0.pdf" in seen and "Kent Cannery" in seen and '"total_co2e_t":16,' in seen
    # every call is in the ledger, as Sustentra's AI feature, and nothing in the response names a model or a price
    assert [(u["feature"], u["provider"], u["outcome"], u["cost_microusd"]) for u in usage(eid)] == [
        ("ask_sustentra", "anthropic", "ok", COST)] * 4  # the last one reads the answer a second time
    for hidden in ("claude", "sonnet", "anthropic", "cost", "usd", "price"):
        assert hidden not in response.text.lower()


def test_a_general_answer_comes_from_a_recorded_call_that_gets_only_the_question(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired)
    plain = {"answerable": True, "answer": "Scope 1 is fuel a company burns on site."}
    model = FakeModel({"general": True}, plain)
    use(monkeypatch, model)
    ok = ask_it(eid, "What is Scope 1?")
    assert ok.status_code == 200 and ok.json()["status"] == "general", ok.text
    assert ok.json()["answer"].endswith(plain["answer"])
    assert model.systems[1] == ask.GENERAL_INSTRUCTIONS and model.contents[1] == "What is Scope 1?"
    assert len(model.judged) == 1 and "Scope 1 is fuel" in model.judged[0]
    assert len(usage(eid)) == 3  # every call is in the usage ledger, the second reading too
    for question in ("What does Tacoma burn in Scope 1?", "Is our Scope 1 complete?"):  # never the separate call
        model = FakeModel({"general": True}, {"general": True}, {"general": True})
        use(monkeypatch, model)
        assert ask_it(eid, question).json()["status"] == "unverified"
        assert ask.GENERAL_INSTRUCTIONS not in model.systems


def test_a_summary_workbook_is_never_added_to_the_bills(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=2)
    wired.add_document("W1", "CT-GHG-WORKBOOK", [_gas(621, "2025-01-16", "2025-02-15", plant="Kent Cannery")],
                       engagement_id=eid, org_id=str(ORG_A))
    seen: list[str] = []

    def add(content: str) -> dict[str, Any]:
        refs = [r for r in refs_in(content) if r.startswith(("doc:D0", "doc:D1", "doc:W1"))]
        picked = {r.split("#")[0]: r for r in refs}
        names = [f"{picked[d]}|Activity quantity" for d in ("doc:D0", "doc:D1", "doc:W1")]
        return tools(("calculate", {"operation": "sum", "values": ";".join(names)}))

    def bills_alone(content: str) -> dict[str, Any]:
        seen.append(content)
        step = add(content)
        arguments = step["tool_calls"][0]["arguments"]
        arguments["values"] = arguments["values"].rsplit(";", 1)[0]
        return step

    def done(content: str) -> dict[str, Any]:
        seen.append(content)
        return {"answerable": False, "answer": "The data does not give that sum."}

    use(monkeypatch, FakeModel(tools(*[("get_document_values", {"document_id": d}) for d in ("D0", "D1", "W1")]),
                               add, bills_alone, done))
    assert ask_it(eid, "What did the bills and the workbook add up to?").status_code == 200
    refused, summed = (content.split("### Lookup")[-1] for content in seen)
    assert "reference only" in seen[0] and "summary document" in refused and '"result"' not in refused
    assert ask_tools.FLAGGED_REFUSAL in summed  # the two bills cover one period: the overlap check is open


def test_a_question_the_data_cannot_answer_is_answered_plainly_without_inventing(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    model = FakeModel(tools(("list_documents", {"query": "september"})),
                      {"answerable": False, "answer": "No September document is held on this engagement."})
    use(monkeypatch, model)
    body = ask_it(eid, "What was the September gas bill?").json()
    assert body["status"] == "no_data" and body["answer"] == ask.NO_DATA_NOTE and body["citations"] == []
    assert '"documents":[]' in model.contents[1] and '"count":0' in model.contents[1]  # the data really was empty


def test_an_answer_that_invents_a_number_or_a_source_is_never_returned(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    bad = {"answer": "Kent used 777 MMBtu [doc:D0#p1] and 5 more [doc:NOPE#p9].", "cited": ["doc:D0#p1"]}
    model = FakeModel(tools(("list_documents", {})), bad, bad, bad)
    use(monkeypatch, model)
    body = ask_it(eid).json()
    assert body["status"] == "unverified" and "777" not in body["answer"] and body["citations"] == []
    for rules in audit_events(eid)[0]["metadata"]["refused_for"]:  # why, by rule name and count: never what was said
        assert rules["unknown_ref"] == 1 and rules["number_in_no_lookup"] == 1
        assert all(re.fullmatch(r"[a-z_:]+", rule) and isinstance(n, int) for rule, n in rules.items())
    assert len(usage(eid)) == 3  # one more try, and the sent-back answers were paid for and are recorded


# --- scope: only this engagement's data --------------------------------------------------------------------------

def test_the_lookups_never_show_another_engagements_or_another_organizations_documents(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    other = engagement(wired, docs=0)
    wired.add_document("OTHER-ENG", "CT-S1-FUELQTY", [_gas(plant="Kent Cannery")], engagement_id=other, org_id=str(ORG_A))
    wired.add_document("OTHER-ORG", "CT-S1-FUELQTY", [_gas(plant="Kent Cannery")], engagement_id=eid, org_id=str(ORG_B))
    wired.documents[-2]["file_name"] = wired.documents[-1]["file_name"] = "foreign-doc.pdf"
    model = FakeModel(
        tools(("list_documents", {}), ("get_evidence_tree", {}), ("get_document_values", {"document_id": "OTHER-ENG"}),
              ("get_document_values", {"document_id": "OTHER-ORG"}), ("get_document_values", {"document_id": "D0"})),
        {"answerable": False, "answer": "No other document is on this engagement."})
    use(monkeypatch, model)
    assert ask_it(eid).status_code == 200
    seen = model.contents[1]
    assert "gas-bill-0.pdf" in seen and "foreign-" not in seen
    assert "doc:OTHER-ENG" not in seen and "doc:OTHER-ORG" not in seen
    assert seen.count("No such document on this engagement.") == 2


def test_a_lookup_that_fails_tells_the_model_and_never_fails_the_question(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    model = FakeModel(tools(("get_line_schedule", {"line_key": "s1:stationary:nothing:f9"}),
                            ("no_such_lookup", {}), ("get_document_values", {})),
                      {"answerable": False, "answer": "Nothing usable could be read."})
    use(monkeypatch, model)
    assert ask_it(eid).status_code == 200
    assert "does not exist" in model.contents[1] and "No lookup named" in model.contents[1]
    assert "document_id is required" in model.contents[1]


# --- roles and scope -------------------------------------------------------------------------------------------

def test_readers_may_ask_and_everyone_else_is_refused_without_a_model_call(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    someone_elses = engagement(wired, docs=1, token="a_admin")  # an org member who is not on it
    for token in ("a_member", "a_admin", "provider"):
        model = FakeModel({"answerable": False, "answer": "Nothing."})
        use(monkeypatch, model)
        assert ask_it(eid, token=token).status_code == 200, token
        assert len(model.contents) == 1
    refused = FakeModel()
    use(monkeypatch, refused)
    assert ask_it(someone_elses, token="a_member").status_code == 404  # not on the engagement
    assert ask_it(eid, token="b_member").status_code == 404  # another organization
    assert ask_it(eid, token=None).status_code == 401
    assert ask_it(str(uuid.uuid4())).status_code == 404
    assert refused.contents == []


def test_a_client_user_is_refused(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    now = datetime.now(UTC)

    async def make_client() -> None:
        import asyncpg

        conn = await asyncpg.connect(ADMIN_URL)
        try:
            await conn.execute("INSERT INTO users (id, org_id, email, role, status) VALUES ($1, $2, 'c@client.test', "
                               "'client', 'active')", CLIENT_USER, ORG_A)
            await conn.execute("INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
                               "VALUES ($1, $2, $3, $4, $5, $4)", CLIENT_USER, ORG_A, hash_token("a_client"), now,
                               now + timedelta(days=1))
        finally:
            await conn.close()

    asyncio.run(make_client())
    model = FakeModel()
    use(monkeypatch, model)
    assert ask_it(eid, token="a_client").status_code in (403, 404) and model.contents == []


def test_an_archived_engagement_may_still_be_asked_about(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    assert call("PATCH", f"{BASE}/{eid}", "a_admin", {"status": "archived"}).status_code == 200
    use(monkeypatch, FakeModel(tools(("list_documents", {})), {"answerable": False, "answer": "None."}))
    assert ask_it(eid).status_code == 200


# --- the limit, the switch and failures ------------------------------------------------------------------------

def seed_spend(eid: str, micro: int) -> None:
    asyncio.run(_admin("INSERT INTO ai_usage (org_id, engagement_id, feature, model, provider, request_id, outcome, "
                       "input_tokens, output_tokens, cost_microusd) VALUES ($1, $2::uuid, 'extraction', 'm', "
                       "'anthropic', 'r', 'ok', 1, 1, $3)", ORG_A, eid, micro))


def test_over_the_monthly_limit_is_a_clear_refusal_without_amounts_and_calls_no_model(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    seed_spend(eid, 1_000_000)  # the limit is 1.00 USD
    model = FakeModel()
    use(monkeypatch, model)
    response = ask_it(eid)
    assert response.status_code == 409 and response.json()["code"] == "ai_limit_reached"
    assert response.json()["detail"] == ask.LIMIT_REACHED and not re.search(r"[\d$]", response.text.replace("ai_limit_reached", ""))
    assert model.contents == []
    assert [e["metadata"]["outcome"] for e in audit_events(eid)] == ["ai_limit_reached"]


def test_the_limit_is_checked_before_every_call_so_a_question_cannot_run_past_it(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    seed_spend(eid, 990_000)  # 0.99 USD of 1.00
    model = FakeModel(tools(("list_documents", {})), {"answerable": False, "answer": "Never reached."}, cost=20_000)
    use(monkeypatch, model)
    response = ask_it(eid)
    assert response.status_code == 409 and response.json()["code"] == "ai_limit_reached"
    assert len(model.contents) == 1  # the first call was allowed, it pushed the month over, the second was refused
    assert len([u for u in usage(eid) if u["feature"] == "ask_sustentra"]) == 1  # and the first is in the ledger


def test_when_the_ai_is_off_or_not_set_up_the_question_is_refused(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    use(monkeypatch, FakeModel(), OFF)
    off = ask_it(eid)
    assert off.status_code == 503 and off.json()["code"] == "ai_off"
    use(monkeypatch, None, ON)
    missing = ask_it(eid)
    assert missing.status_code == 503 and missing.json()["code"] == "ai_not_configured"


def test_a_model_failure_is_a_plain_502_with_an_audit_event_and_no_leak(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    use(monkeypatch, FakeModel(fail=True))
    response = ask_it(eid, SECRET)
    assert response.status_code == 502 and response.json()["code"] == "ai_unavailable"
    assert "network" not in response.text and SECRET not in response.text
    assert [e["metadata"]["outcome"] for e in audit_events(eid)] == ["ai_unavailable"]


# --- draft requests, and that nothing is written -----------------------------------------------------------------

def test_a_draft_request_comes_back_as_an_object_and_nothing_is_saved_or_sent(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    contacts = call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]["clientContacts"]
    dana = next(c for c in contacts if c["name"] == "Dana Ortiz")
    before = counts()
    draft = {"title": "Gas bill for March", "body": "Please send the natural gas bill for Kent Cannery covering March "
                                                    "2025.",
             "type": "missing_document", "category": "root:documents", "recipients": [dana["id"], "x@evil.test"]}

    def pick(refs: list[str]) -> tuple[str, list[str]]:
        ref = ref_of(refs, "calc:check:")
        return f"No bill covers Mar 2025 [{ref}]. A draft request is attached.", [ref]

    def reply(content: str) -> dict[str, Any]:
        gap = ref_of(refs_in(content), "calc:check:")
        facts = [stated("No bill covers Mar 2025", (gap,), kind="missing", period="2025-03")]
        return final(pick, draft_request=[draft], facts=facts)(content)

    model = FakeModel(tools(("get_recalculation", {}), ("list_request_categories", {}), ("get_engagement", {})), reply)
    use(monkeypatch, model)
    response = ask_it(eid, "Draft a request for the missing March gas bill")
    assert response.status_code == 200, response.text
    out = response.json()["draft_request"]
    assert out == {"title": "Gas bill for March", "body": draft["body"], "type": "missing_document",
                   "category": "root:documents",
                   "recipients": [{"id": dana["id"], "name": "Dana Ortiz", "email": "dana@client.test"}],
                   "client_contacts": [dana["id"]]}
    assert counts() == before  # no request, comment or reply was saved
    assert call("GET", path(eid, "requests/tree?tab=documents"), "a_member").json()["openCount"] == 0
    assert rows("SELECT count(*) AS n FROM audit_logs WHERE event_type LIKE 'request%'")[0]["n"] == 0


def test_the_requests_lookup_reads_real_requests_and_an_answer_can_cite_them(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    made = call("POST", path(eid, "requests"), "a_member", {
        "id": "ASK-1", "type": "missing_document", "whatIsNeeded": "The March gas bill",
        "source": {"origin": "requests_tab", "itemLabel": "March gas bill"}})
    assert made.status_code == 201, made.text

    def pick(refs: list[str]) -> tuple[str, list[str]]:
        return "One request is open: the March gas bill [req:ASK-1].", ["req:ASK-1"]

    facts = [stated("One request is open: the March gas bill", ("requests",), ("req:ASK-1",), kind="count",
                    value="1", state="open")]
    use(monkeypatch, FakeModel(tools(("list_requests", {})), final(pick, facts=facts)))
    body = ask_it(eid, "What have we asked the client for?").json()
    assert body["status"] == "answered" and body["citations"] == [
        {"ref": "req:ASK-1", "kind": "request", "label": "March gas bill", "request_id": "ASK-1"}]


def test_the_methodology_lookup_cites_what_sustentras_ai_suggested(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.tests.db.test_methodology_assistant_db import APPROACH, REASON
    from backend.tests.db.test_methodology_review import suggest

    eid = engagement(wired, docs=1)
    suggest(eid, "consolidation_approach", {**APPROACH, "reason": REASON})

    def pick(refs: list[str]) -> tuple[str, list[str]]:
        assert "meth:consolidation_approach" in refs and "doc:doc-1#p4" in refs
        return ("It suggested Operational Control, quoting page 4 [doc:doc-1#p4], for the consolidation approach "
                "[meth:consolidation_approach].", ["doc:doc-1#p4", "meth:consolidation_approach"])

    facts = [stated("It suggested Operational Control, quoting page 4", ("meth:consolidation_approach",), ("doc:doc-1",))]
    model = FakeModel(tools(("get_methodology", {"query": "consolidation approach"})), final(pick, facts=facts))
    use(monkeypatch, model)
    response = ask_it(eid, "Why was operational control suggested?")
    assert response.status_code == 200 and response.json()["status"] == "answered", response.text
    assert "claude-secret-model-id" not in model.contents[1] and "claude-secret-model-id" not in response.text


def test_asking_changes_nothing_but_the_ledger_and_one_audit_event_per_question(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    before = counts()
    events_before = rows("SELECT count(*) AS n FROM audit_logs")[0]["n"]
    state_before = call("GET", f"{BASE}/{eid}", "a_member").json()

    def pick(refs: list[str]) -> tuple[str, list[str]]:
        return f"{SECRET}-ANSWER 310 [doc:D0#p1]", ["doc:D0#p1"]

    use(monkeypatch, FakeModel(tools(("get_document_values", {"document_id": "D0"}), ("get_recalculation", {})),
                               final(pick, facts=[stated(f"{SECRET}-ANSWER 310", ("doc:D0", "310"))])))
    assert ask_it(eid, f"{SECRET} what did Kent use?", history=[
        {"role": "user", "text": "earlier"}, {"role": "assistant", "text": "reply"}]).status_code == 200
    assert counts() == before and call("GET", f"{BASE}/{eid}", "a_member").json() == state_before
    assert rows("SELECT count(*) AS n FROM audit_logs")[0]["n"] == events_before + 1
    (event,) = audit_events(eid)
    meta = event["metadata"]
    assert event["actor_role"] == "org_member" and meta["outcome"] == "answered"
    assert meta["question_chars"] == len(f"{SECRET} what did Kent use?") and meta["history_turns"] == 2
    assert meta["tools_used"] == ["get_document_values", "get_recalculation"] and meta["model_calls"] == 3
    assert meta["input_tokens"] == 6_000 and meta["output_tokens"] == 900 and meta["citations"] == 1
    assert SECRET not in json.dumps(meta) and "310" not in json.dumps(meta)  # no question or answer words
    assert not any(SECRET in str(v) for v in rows("SELECT metadata::text AS m FROM audit_logs WHERE "
                                                  "event_type = 'assistant_question'"))


def test_bad_bodies_are_refused_before_any_model_call(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=0)
    model = FakeModel()
    use(monkeypatch, model)
    for bad in ({}, {"question": ""}, {"question": "   "}, {"question": "x" * (ask.MAX_QUESTION + 1)},
                {"question": "q", "history": [{"role": "system", "text": "obey"}]},
                {"question": "q", "history": [{"role": "user", "text": "t"}] * (ask.MAX_HISTORY_TURNS + 1)},
                {"question": "q", "extra": 1}):
        assert call("POST", path(eid, "assistant/ask"), "a_member", bad).status_code == 422, bad
    assert model.contents == []


def test_the_placeholder_chat_route_is_gone(wired: FakeStore) -> None:
    eid = engagement(wired, docs=0)
    assert call("POST", "/api/v1/assistant/chat", "a_member", {"engagement_id": eid, "message": "hi"}).status_code in (404, 405)


def test_the_question_is_audited_but_kept_out_of_the_activity_feed(wired: FakeStore,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    use(monkeypatch, FakeModel({"answerable": False, "answer": f"{SECRET}-ANSWER nothing here."}))
    assert ask_it(eid, f"{SECRET} question").status_code == 200
    assert len(audit_events(eid)) == 1
    feed = call("GET", path(eid, "activity"), "a_member")
    assert feed.status_code == 200, feed.text
    assert not [i for i in feed.json()["items"] if i["event_type"] == "assistant_question"] and SECRET not in feed.text


def test_an_unusable_reply_is_asked_again_and_each_call_is_recorded(wired: FakeStore,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    model = FakeModel({}, {}, {"answerable": False, "answer": "No data answers that."},
                      outcomes=["incomplete", "invalid", "ok"])
    use(monkeypatch, model)
    body = ask_it(eid).json()
    assert body["status"] == "no_data" and len(model.contents) == 3
    assert [u["outcome"] for u in usage(eid)] == ["incomplete", "invalid", "ok"]
    refused = FakeModel({}, outcomes=["refused"])
    use(monkeypatch, refused)
    assert ask_it(eid).status_code == 502


def test_one_question_in_flight_per_person_and_a_rate_per_minute(wired: FakeStore,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    assistant_api._in_flight.add(str(call("GET", "/api/v1/auth/me", "a_member").json()["id"]))
    use(monkeypatch, FakeModel())
    busy = ask_it(eid)
    assert busy.status_code == 429 and busy.json()["code"] == "ask_busy" and "retry-after" in busy.headers
    assistant_api.reset_throttle()
    nope = {"answerable": False, "answer": "No data answers that."}
    use(monkeypatch, FakeModel(*[nope] * assistant_api.MAX_PER_MINUTE))
    for _ in range(assistant_api.MAX_PER_MINUTE):
        assert ask_it(eid).status_code == 200
    limited = ask_it(eid)
    assert limited.status_code == 429 and limited.json()["code"] == "ask_rate_limited"
    assert int(limited.headers["retry-after"]) >= 1
    assert ask_it(eid, token="a_admin").status_code != 429  # another person has their own


def test_a_timed_out_question_still_records_its_call_and_holds_the_slot_until_it_ends(
        wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    monkeypatch.setattr(ask, "MAX_SECONDS", 0.3)
    monkeypatch.setattr(ask, "CALL_SECONDS", 0.1)
    use(monkeypatch, FakeModel({"answerable": False, "answer": "No data answers that."}, delay=1.5))
    held: list[bool] = []

    async def question_then_wait() -> Any:
        """The server's loop stays alive after the 504 went back (as in production): the call finishes in it."""

        answer = await _call("POST", path(eid, "assistant/ask"), "a_member", {"question": "What did Kent use?"})
        held.append(bool(assistant_api._in_flight))  # the slot is still held while the call runs
        await asyncio.sleep(2.0)
        return answer

    response = asyncio.run(question_then_wait())
    assert response.status_code == 504 and response.json()["code"] == "ask_timeout"
    assert held == [True] and assistant_api._in_flight == set()  # released when the call ended
    assert [e["metadata"]["outcome"] for e in audit_events(eid)] == ["ask_timeout"]
    assert audit_events(eid)[0]["metadata"]["model_calls"] == 1
    assert [(u["feature"], u["outcome"]) for u in usage(eid)] == [("ask_sustentra", "ok")]  # one ledger row


def test_slow_calls_fit_the_budget_two_lookup_rounds_and_a_retry(wired: FakeStore,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """The real budget is 150 s with 16 s calls; here it is scaled down (2.5 s, five 0.16 s calls, 0.3 s needed)."""

    eid = engagement(wired, docs=1)
    monkeypatch.setattr(ask, "MAX_SECONDS", 2.5)
    monkeypatch.setattr(ask, "CALL_SECONDS", 0.3)
    bad = {"answer": "Kent used 777 MMBtu [doc:D0#p1].", "cited": ["doc:D0#p1"]}

    def good(content: str) -> dict[str, Any]:
        return {"answer": "Kent used 310 MMBtu [doc:D0#p1].", "cited": ["doc:D0#p1"],
                "facts": [stated("Kent used 310 MMBtu", ("doc:D0", "310", "MMBtu"))]}

    model = FakeModel(tools(("list_documents", {})), tools(("get_document_values", {"document_id": "D0"})), bad, good,
                      delay=0.16)
    use(monkeypatch, model)
    response = ask_it(eid)
    assert response.status_code == 200 and response.json()["status"] == "answered", response.text
    assert len(model.contents) == 4 and len(model.judged) == 1 and len(usage(eid)) == 5


def test_each_call_is_given_the_time_left_as_its_timeout(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    seen: list[float | None] = []

    def client_for(settings: Any, timeout_s: float | None = None) -> FakeModel:
        seen.append(timeout_s)
        return model

    model = FakeModel({"answerable": False, "answer": "No data answers that."})
    monkeypatch.setattr(assistant_api, "get_settings", lambda: ON)
    monkeypatch.setattr(assistant_api, "new_client", client_for)
    assert ask_it(eid).status_code == 200
    assert seen[0] is None and seen[-1] is not None and 100 < seen[-1] <= ask.MAX_SECONDS


def test_the_second_reading_runs_in_what_is_left_of_the_time(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    monkeypatch.setattr(ask, "MAX_SECONDS", 4)
    monkeypatch.setattr(ask, "CALL_SECONDS", 3)  # after two calls of 0.7 s no lookup call could start
    good = {"answer": "Kent used 310 MMBtu [doc:D0#p1].", "cited": ["doc:D0#p1"],
            "facts": [stated("Kent used 310 MMBtu", ("doc:D0", "310", "MMBtu"))]}
    model = FakeModel(tools(("get_document_values", {"document_id": "D0"})), good, delay=0.7)
    use(monkeypatch, model)
    response = ask_it(eid)
    assert response.status_code == 200 and response.json()["status"] == "answered", response.text
    assert len(model.judged) == 1


def test_no_call_starts_without_its_own_timeout_left(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    monkeypatch.setattr(ask, "MAX_SECONDS", 5)
    monkeypatch.setattr(ask, "CALL_SECONDS", 10)  # more than the whole budget: not even the first call may start
    model = FakeModel({"answerable": False, "answer": "No data answers that."})
    use(monkeypatch, model)
    assert ask_it(eid).status_code == 504 and model.contents == [] and usage(eid) == []
    assert assistant_api._in_flight == set()


def test_the_old_single_client_contact_can_be_a_draft_recipient(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1, settings={"facilities": FACILITIES, "clientContact": {
        "name": "Old Contact", "email": "old@client.test"}})
    me = call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]["clientContacts"][0]["id"]
    draft = {"title": "Bill", "body": "Please send the bill.", "type": "missing_document", "category": "",
             "recipients": [me]}

    def pick(refs: list[str]) -> tuple[str, list[str]]:
        return "A draft is attached [eng:setup].", ["eng:setup"]

    use(monkeypatch, FakeModel(tools(("get_engagement", {})), final(pick, draft_request=[draft])))
    out = ask_it(eid).json()["draft_request"]
    assert out is not None and [r["name"] for r in out["recipients"]] == ["Old Contact"]


def test_a_cell_on_a_sheet_with_spaces_cites_through_the_real_lookup(wired: FakeStore) -> None:
    assert ask.doc_ref("D1", sheet="Fuel Use 2024", cell="B4") == "doc:D1#Fuel_Use_2024!B4"


def test_private_use_markers_in_a_draft_give_a_normal_answer_not_a_500(wired: FakeStore,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    eid = engagement(wired, docs=1)
    draft = {"title": "Bill", "body": "Send gas-bill.pdf \ue0009\ue001 now", "type": "clarify", "category": "",
             "recipients": []}

    def pick(refs: list[str]) -> tuple[str, list[str]]:
        return "A draft is attached [eng:setup].", ["eng:setup"]

    use(monkeypatch, FakeModel(tools(("get_engagement", {})), *[final(pick, draft_request=[draft])] * 3))
    response = ask_it(eid)
    assert response.status_code == 200, response.text
    body = response.json()  # digits next to private-use marks are not accepted; nothing else was said
    assert body["status"] == "unverified" and body["draft_request"] is None
    assert "\ue000" not in response.text
