"""No customer sees what Sustentra's AI or scans cost, the monthly limit or the model; Sustentra staff still do."""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from typing import Any

import pytest

from types import SimpleNamespace

from backend.app.adapters.llm.base import LlmProviderError, LlmRequestRejected, LlmUnavailable
from backend.app.api import documents as documents_api
from backend.app.api import methodology_review as api
from backend.app.api import reviews as reviews_api
from backend.app.services import methodology_prefill as prefill
from backend.app.core.auth import CurrentUser
from backend.app.core.config import Settings
from backend.app.services import ai_facility, ai_usage, audit_query, methodology_explanation
from backend.app.services import methodology_review as rules
from backend.app.services.ai_extraction import _summary

SPEND = {"month_spend_usd", "scan_spend_usd", "scan_pages", "cap_usd", "model", "provider"}
OFF = Settings(environment="test", git_sha="t", ALLOWED_ORIGINS="http://localhost", ai_suggestions_enabled=False)  # type: ignore[call-arg]


def user(role: str) -> CurrentUser:
    return CurrentUser(id=uuid.uuid4(), email=f"{role}@example.test", first_name=None, last_name=None, full_name=None,
                       role=role, org_id=uuid.uuid4(), org_slug="acme", session_id=uuid.uuid4())


@pytest.fixture(autouse=True)
def ledger(monkeypatch: pytest.MonkeyPatch) -> None:
    async def breakdown(db: Any, org_id: Any) -> tuple[int, int, int]:
        return 1_500_000, 250_000, 3

    monkeypatch.setattr(ai_usage, "month_breakdown", breakdown)


def status_for(role: str) -> dict[str, Any]:
    return asyncio.run(api.ai_status(None, {"org_id": uuid.uuid4(), "id": uuid.uuid4()}, user(role), OFF))  # type: ignore[arg-type]


@pytest.mark.parametrize("role", ["org_admin", "org_member"])
def test_customers_get_no_spend_fields_and_no_model(role: str) -> None:
    status = status_for(role)
    assert status == {"enabled": False, "reason_code": "off", "reason": status["reason"]}
    assert not SPEND & set(status)


def test_provider_admin_still_gets_them() -> None:
    status = status_for("provider_admin")
    assert status["month_spend_usd"] == pytest.approx(1.5, rel=1e-12)
    assert status["scan_spend_usd"] == pytest.approx(0.25, rel=1e-12)
    assert status["scan_pages"] == 3 and status["cap_usd"] == OFF.ai_monthly_cap_usd
    assert status["model"] == OFF.ai_model and status["provider"] == OFF.ai_provider


def test_the_cap_sentences_carry_no_amount(monkeypatch: pytest.MonkeyPatch) -> None:
    for sentence in (api.CAP_REACHED_SENTENCE, api.CAP_WOULD_BE_PASSED_SENTENCE):
        assert "$" not in sentence and not any(c.isdigit() for c in sentence)
    on = Settings(environment="test", git_sha="t", ALLOWED_ORIGINS="http://localhost",  # type: ignore[call-arg]
                  ai_suggestions_enabled=True, ai_monthly_cap_usd=25.0)
    monkeypatch.setattr(api, "new_client", lambda settings: object())
    code, reason = api._gate(on, 25_000_000, [{"document_id": "d"}])
    assert code == "cap_reached" and reason is not None and "$" not in reason


def test_a_stored_suggestion_never_shows_its_model() -> None:
    record = {"field_id": "consolidation_approach",
              "suggestion": {"value": "Operational Control", "model": "model-x", "request_id": "r"}}
    shown = rules.public(record)
    assert "model" not in shown["suggestion"] and shown["suggestion"]["value"] == "Operational Control"
    assert record["suggestion"]["model"] == "model-x"  # the stored record keeps it


def test_the_explanations_carry_no_model() -> None:
    found = {"quote": "Kent plant bill", "source": "file_name", "model": "model-x"}
    assert "model" not in ai_facility.explanation(found, "Kent", "kent.pdf", "doc-1")
    assert "model" not in methodology_explanation.explain(
        {"field_id": "consolidation_approach", "label": "Approach"},
        {"value": "Operational Control", "quote": "operational control", "model": "model-x", "document_id": "d"})


def test_audit_metadata_shown_to_an_org_admin_has_no_cost_or_model() -> None:
    shown = audit_query._metadata({"outcome": "ok", "suggested": 6, "cost_usd": 0.4, "model": "model-x"})
    assert shown == {"outcome": "ok", "suggested": 6}


def test_a_run_warning_states_no_cost() -> None:
    assert "$" not in _summary(Counter(suggested=1), Counter(), 123_400, 2, 2)


# Realistic provider errors: what a customer is told never names the vendor or the model, nor billing or token counts.
PROVIDER_ERRORS = [
    LlmRequestRejected("BadRequestError: HTTP 400", cause_name="BadRequestError", status_code=400,
                       error_type="invalid_request_error",
                       message="Your credit balance is too low to access the Anthropic API. Please go to Plans & "
                               "Billing to upgrade or purchase credits."),
    LlmRequestRejected("NotFoundError: HTTP 404", cause_name="NotFoundError", status_code=404,
                       error_type="not_found_error", message="model: model-x-2026"),
    LlmUnavailable("RateLimitError: HTTP 429", cause_name="RateLimitError", status_code=429, error_type="rate_limit_error",
                   message="This request would exceed the rate limit for your organization of 50,000 input tokens "
                           "per minute. Anthropic"),
    LlmUnavailable("APITimeoutError", cause_name="APITimeoutError"),
    LlmUnavailable("APIConnectionError", cause_name="APIConnectionError"),
    LlmUnavailable("OverloadedError: HTTP 529", cause_name="OverloadedError", status_code=529,
                   error_type="overloaded_error", message="Overloaded"),
    LlmProviderError("boom", cause_name="InternalServerError", status_code=500, error_type="api_error",
                     message="Internal error at claude-sonnet-5-5 costing $0.04"),
]
FORBIDDEN = ("anthropic", "claude", "model", "$", "credit", "billing", "token", "50,000", "2026", "0.04")


@pytest.mark.parametrize("error", PROVIDER_ERRORS)
def test_a_provider_error_is_reduced_to_a_neutral_word(error: LlmProviderError) -> None:
    word = api._reason(error)
    assert word in {"busy", "rate limited", "refused", "timed out", "not available", "failed"}
    assert not any(bad in word.lower() for bad in FORBIDDEN)


def test_the_expected_kinds() -> None:
    assert [api._reason(e) for e in PROVIDER_ERRORS] == [
        "not available", "not available", "rate limited", "timed out", "not available", "busy", "failed"]
    assert api._reason(RuntimeError("secret model-x $1")) == "failed"


@pytest.mark.parametrize("error", PROVIDER_ERRORS)
def test_failed_sections_and_the_details_carry_no_provider_text(error: LlmProviderError) -> None:
    part = next(iter(prefill.PART_LABELS))
    reply, failed = api._combine([prefill.PartResult(part=part, reply=None, error=error)])
    assert reply is None
    shown = " ".join([failed[0]["reason"], f"{api._CONFIG[:-1]} ({api._reason(error)}).",
                      f"Sustentra's AI could not be reached. Try again in a moment. ({api._reason(error)})"]).lower()
    assert not any(bad in shown for bad in FORBIDDEN)


def test_an_older_done_marker_shows_no_cost_or_model() -> None:
    now = api._now()
    marker = {"state": "done", "file_names": ["a.pdf"], "reason": None, "at": api.stamp(now), "not_read": [],
              "result": {"suggested": 2, "dropped": {}, "documents_read": [], "cost_usd": 0.0412, "model": "model-x",
                         "failed_sections": [], "read_at": "2026-12-06T10:00:00.000Z", "dropped_detail": []}}
    view = api.auto_read_view(marker, None, now)
    assert view is not None and set(view["result"]) == {
        "suggested", "dropped", "documents_read", "failed_sections", "read_at", "dropped_detail"}


def test_the_latest_extraction_result_strips_the_model_from_the_facility_suggestion(monkeypatch: pytest.MonkeyPatch) -> None:
    run = {"evidence_id": "e", "document_id": "d", "pipeline_run_id": "r", "canonical_type_id": "CT-S1-FUELQTY",
           "status": "completed", "candidate_count": 0, "items": [], "created_at": "2026-12-06T10:00:00Z",
           "facility_suggestion": {"facility_id": "f1", "quote": "Kent plant", "model": "model-x", "read_at": "t"}}
    monkeypatch.setattr(documents_api, "_upload_service", SimpleNamespace(get_document=lambda _id: {"document_id": "d"}))
    monkeypatch.setattr(documents_api, "_pipeline_service",
                        SimpleNamespace(list_extraction_results_by_document=lambda _id: [run]))
    monkeypatch.setattr(documents_api, "require_visible", lambda record, user, message: record)
    monkeypatch.setattr(documents_api, "visible", lambda records, user: records)
    monkeypatch.setattr(documents_api, "mark_reread_items", lambda items, reviews, canonical: items)
    monkeypatch.setattr(documents_api, "reviews_for_latest_type", lambda results, reviews: [])
    monkeypatch.setattr(reviews_api, "current_service", lambda: SimpleNamespace(list_by_document=lambda _id: []))
    shown = documents_api.latest_extraction_result("d", user("org_member"))
    assert shown["facility_suggestion"] == {"facility_id": "f1", "quote": "Kent plant", "read_at": "t"}
    assert run["facility_suggestion"]["model"] == "model-x"  # the stored run keeps it
