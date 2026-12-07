"""No customer sees what Sustentra's AI or scans cost, the monthly limit or the model; Sustentra staff still do."""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from typing import Any

import pytest

from backend.app.api import methodology_review as api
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
