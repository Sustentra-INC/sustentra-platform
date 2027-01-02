"""Ask Sustentra's lookups carry the agreement check (``ai_value_check``) through the real app and Postgres RLS.

No AI call is made: the scripted fake of test_ask_sustentra_db stands in for the model. What is proved: a lookup of a
document's values returns each value's ``ai_check`` (and, on a disagreement, what Sustentra's AI read), the tree and the
schedule lookups carry the counts, the prompt says what the states mean, nothing names a vendor or a model, and with the
check off none of it changes.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from backend.app.core import config
from backend.app.services import ask_sustentra as ask
from backend.tests.db.test_ask_sustentra_db import (  # noqa: F401
    FakeModel,
    ask_it,
    engagement,
    fact,
    final,
    fresh_throttle,
    ref_of,
    tools,
    use,
    wired,
)
from backend.tests.db.test_engagements import pytestmark  # noqa: F401
from backend.tests.db.test_evidence_actions import seeded, store  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore

LINE = "s1:stationary:natural-gas:f1"
VENDORS = ("claude", "anthropic", "sonnet", "opus", "haiku", "bedrock", "openai")


class SpyModel(FakeModel):
    """The scripted model that keeps the system prompt it was given."""

    def __init__(self, *replies: Any) -> None:
        super().__init__(*replies)
        self.systems: list[str] = []
        self.answer = ""

    def structured(self, *, system: str, content: str, output_type: Any, max_tokens: int) -> Any:
        self.systems.append(system)
        return super().structured(system=system, content=content, output_type=output_type, max_tokens=max_tokens)


@pytest.fixture
def check_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("AI_AGREEMENT_CHECK_ENABLED", "true")
    config.get_settings.cache_clear()
    yield
    monkeypatch.delenv("AI_AGREEMENT_CHECK_ENABLED")
    config.get_settings.cache_clear()


def _disagreeing_store(store: FakeStore) -> None:  # noqa: F811
    """D0's quantity is unreviewed and Sustentra's AI read another value there; its fuel type agrees."""

    store.reviews["D0"] = []
    for item in store.results["D0"][0]["items"]:
        if item["field_name"] == "activity_quantity":
            item["ai_check"] = {"v": 1, "state": "disagree", "kind": "other_quantity", "ai_value": 6939.6,
                                "ai_unit": "therm"}
            item["validation_flags"] = ["ai_disagrees"]
            item["ai_alternative"] = {"value": 6939.6, "unit": "therm", "source_reference": {"page_number": 1}}
        elif item["field_name"] == "fuel_type":
            item["ai_check"] = {"v": 1, "state": "agree"}


def _ask_all(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> SpyModel:  # noqa: F811
    eid = engagement(wired, docs=1)
    _disagreeing_store(wired)

    def second(content: str) -> dict[str, Any]:
        return tools(("get_line_schedule", {"line_key": LINE}), ("get_document_values", {"document_id": "D0"}))

    def pick(refs: list[str]) -> list[dict[str, Any]]:
        return [fact(ref_of(refs, "doc:D0#p"), "value", "Activity quantity")]

    model = SpyModel(tools(("get_evidence_tree", {})), second, final(pick))
    use(monkeypatch, model)
    response = ask_it(eid)
    assert response.status_code == 200 and response.json()["status"] == "answered", response.text
    model.answer = response.json()["answer"]
    return model


def test_the_lookups_return_the_state_and_the_other_value(wired: FakeStore, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
                                                          check_on: None) -> None:
    model = _ask_all(wired, monkeypatch)
    seen = model.contents[-1]
    assert '"ai_check":"disagree"' in seen and '"ai_read":6939.6' in seen and '"ai_read_unit":"therm"' in seen
    assert '"ai_check":"agree"' in seen  # the fuel type
    assert '"ai_disagrees_open":1' in seen  # the tree's document row
    assert '"ai_disagrees_by_month":{"2025-01":1}' in seen  # the schedule's month
    assert model.answer.startswith("Activity quantity in “gas-bill-0.pdf”: 310 MMBtu (not accepted yet; a second reading by Sustentra's AI read 6,939.6 therms)")
    assert "ai_check" in model.systems[0] and "not an acceptance" in model.systems[0]


def test_nothing_the_model_sees_names_a_vendor_or_a_model(wired: FakeStore, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
                                                          check_on: None) -> None:
    model = _ask_all(wired, monkeypatch)
    heard = (" ".join(model.systems) + " ".join(model.contents)).lower()
    assert not any(v in heard for v in VENDORS)


def test_with_the_check_off_no_lookup_and_no_prompt_changes(wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    config.get_settings.cache_clear()
    model = _ask_all(wired, monkeypatch)
    heard = " ".join(model.systems) + " ".join(model.contents)
    assert "ai_check" not in heard and "ai_read" not in heard and "ai_disagrees_open" not in heard
    assert model.systems[0] == ask.system_prompt()  # the prompt is the same text it always was
