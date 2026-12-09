"""B6: an exact copy of a file counts in no total (the Evidence tree, the calculation line and the recalculation).

A 60-document engagement; one gas document is marked, in its own record, an exact copy of another gas document of the
same line. Its numbers must leave every total, exactly as when a reviewer marks it a duplicate by hand, and no other
number may move.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from backend.app.services import evidence_cache
from backend.tests.db import _evidence_scale as scale

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set"
)

COPY, ORIGINAL = "SC-0040", "SC-0046"  # two Kansas City gas documents on the same line


@pytest.fixture(scope="module")
def get() -> Iterator[Callable[..., Any]]:
    with scale.wired_app(APP_URL or "") as client:
        yield client


def answers(get: Callable[..., Any], engagement_id: str) -> dict[str, Any]:
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    out: dict[str, Any] = {}
    for name, path in (("tree", "/evidence-tree"), ("recalculation", "/recalculation"),
                       ("schedule", f"/calculation-lines/{scale.GAS_LINE}/schedule")):
        response = get(f"/api/v1/engagements/{engagement_id}{path}", scale.TOKEN)
        assert response.status_code == 200, response.text[:300]
        out[name] = response.json()
    return out


def mark_exact_copy(engagement_id: str) -> None:
    scale.run_admin(
        ADMIN_URL or "",
        "UPDATE s1_documents SET exact_duplicate_of = :original, "
        "record = jsonb_set(record, '{exact_duplicate_of}', to_jsonb(CAST(:original AS text))) "
        "WHERE document_id = :copy AND engagement_id = :eng", original=ORIGINAL, copy=COPY, eng=engagement_id)


def mark_duplicate_by_hand(engagement_id: str) -> None:
    scale.run_admin(
        ADMIN_URL or "",
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) VALUES "
        "(:org, :eng, 'document', :doc, CAST(:payload AS jsonb)) ON CONFLICT (engagement_id, kind, item_key) "
        "DO UPDATE SET payload = EXCLUDED.payload, updated_at = now()",
        org=scale.ORG, eng=engagement_id, doc=COPY,
        payload=json.dumps({"documentId": COPY, "relationships": [{"kind": "duplicate", "otherDocumentId": ORIGINAL}]}))


def figures(found: dict[str, Any]) -> tuple[Any, ...]:
    recalculation = found["recalculation"]
    return (recalculation["scope_totals"], recalculation["documents_considered"], recalculation["calculation_lines"],
            found["schedule"])


def without_times(value: Any) -> Any:
    """``value`` with every ``at`` and ``decided_at`` (the time a seed was written, different for each seeded
    engagement) left out."""

    if isinstance(value, dict):
        return {k: without_times(v) for k, v in value.items() if k not in ("at", "decided_at")}
    if isinstance(value, (list, tuple)):
        return [without_times(v) for v in value]
    return value


def test_an_exact_copy_counts_in_no_total_and_moves_nothing_else(get: Callable[..., Any]) -> None:
    engagement_id = scale.seed(ADMIN_URL or "", 60)
    before = answers(get, engagement_id)
    mark_exact_copy(engagement_id)
    after = answers(get, engagement_id)

    assert figures(after) != figures(before)  # the copy's numbers left the totals
    assert after["recalculation"]["documents_considered"] == before["recalculation"]["documents_considered"] - 1
    aside = [e for e in after["tree"]["set_aside"] if e["document_id"] == COPY]
    assert aside and aside[0]["reason"] == "duplicate"
    assert aside[0]["duplicate_of"] == {"document_id": ORIGINAL, "file_name": f"{ORIGINAL}.pdf", "exact": True}
    assert aside[0]["reason_text"] == f"Exact copy of {ORIGINAL}.pdf"
    assert [e["document_id"] for e in before["tree"]["set_aside"]] == []


def test_the_totals_are_those_of_a_reviewer_marking_the_same_file_a_duplicate(get: Callable[..., Any]) -> None:
    by_system, by_hand = scale.seed(ADMIN_URL or "", 60), None
    mark_exact_copy(by_system)
    system_answers = answers(get, by_system)
    by_hand = scale.seed(ADMIN_URL or "", 60)
    mark_duplicate_by_hand(by_hand)
    hand_answers = answers(get, by_hand)
    assert without_times(figures(system_answers)) == without_times(figures(hand_answers))
