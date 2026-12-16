"""Accept all reports ``agreed``: how many of the accepted values the rules and Sustentra's AI read the same (the
agreement check, ``ai_value_check``). A count only: it changes nothing about what is accepted. Absent with the check
off. (A value its AI read differently, ``ai_disagrees``, is held by Accept all's own rule.)"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest

from backend.app.core import config
from backend.tests.api.test_review_bulk import URL, _bill, _item, _post, env  # noqa: F401

PREVIEW = "/v1/engagements/ENG-1/documents/D/accept-all/preview"


@pytest.fixture
def check_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("AI_AGREEMENT_CHECK_ENABLED", "true")
    config.get_settings.cache_clear()
    yield
    monkeypatch.delenv("AI_AGREEMENT_CHECK_ENABLED")
    config.get_settings.cache_clear()


def _document() -> list[dict[str, Any]]:
    items = _bill("D")
    states = {"fuel_type": "agree", "activity_quantity": "agree", "activity_unit": "ai_silent",
              "service_period_start": "not_checked"}  # service_period_end and facility_name: no state
    for item in items:
        if item["field_name"] in states:
            item["ai_check"] = {"v": 1, "state": states[item["field_name"]]}
    return items


def test_the_preview_and_the_post_count_the_agreed_values_among_the_accepted(env: dict[str, Any],  # noqa: F811
                                                                              check_on: None) -> None:
    env["add"]("D", _document())
    preview = env["client"].get(PREVIEW)
    assert preview.status_code == 200
    shown = preview.json()
    assert shown["would_accept"] == 6 and shown["agreed"] == 2
    done = _post(env, "D", {"expected_count": 6})
    assert done.status_code == 200
    body = done.json()
    assert body["accepted"] == 6 and body["agreed"] == 2
    assert body["accepted_fields"] == shown["fields"]  # the same values: agreed is a count, it lifts nothing


def test_agreed_counts_only_what_was_accepted(env: dict[str, Any], check_on: None) -> None:  # noqa: F811
    items = _document()
    items.append({**_item("D", "meter_number", "M-9", flags=["estimated_read"]), "ai_check": {"v": 1, "state": "agree"}})
    env["add"]("D", items)
    shown = env["client"].get(PREVIEW).json()
    assert shown["agreed"] == 2 and {s["reason"] for s in shown["skipped"]} == {"flagged"}  # the agreed meter is held


def test_with_the_check_off_the_responses_have_no_agreed_key_and_are_unchanged(env: dict[str, Any]) -> None:  # noqa: F811
    config.get_settings.cache_clear()
    env["add"]("D", _document())
    shown = env["client"].get(PREVIEW).json()
    assert "agreed" not in shown and set(shown) == {"would_accept", "fields", "skipped", "held", "values", "document_id"}
    done = _post(env, "D", {})
    assert set(done.json()) == {"accepted", "accepted_fields", "skipped", "held", "values", "document_id"}
    assert "ai_check" not in json.dumps(done.json())


def test_the_states_that_are_not_flags_change_nothing_about_what_is_accepted(env: dict[str, Any],  # noqa: F811
                                                                              check_on: None) -> None:
    """The plan with the states equals the plan without them, whatever the states are."""

    plain = [{k: v for k, v in item.items() if k != "ai_check"} for item in _document()]
    env["add"]("D", _document())
    with_states = env["client"].get(PREVIEW).json()
    env["add"]("D", plain)
    without = env["client"].get(PREVIEW).json()
    assert without["agreed"] == 0 and with_states["agreed"] == 2
    assert {k: v for k, v in with_states.items() if k != "agreed"} == {k: v for k, v in without.items() if k != "agreed"}
