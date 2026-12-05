"""The company column through the real app and Postgres (BE-11c): its rows are add-only calc_line rows with
``target: "company"``, read apart from the line decisions (never in the decisions list or the recalculation), audited,
and scoped to the org. The engine is replaced by one line with a trace, as in ``test_calc_line_review_db``.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user); skipped locally without them.
"""

from __future__ import annotations

import asyncio
import copy
import json
import uuid
from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.tests.db.test_calc_line_review_db import LINE, TRACE
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    ADMIN_URL,
    A_MEMBER,
    BASE,
    ORG_A,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)

LOCATED = {"line_key": LINE, "stream": "company|located|", "target": "company", "target_id": "located", "side": None,
           "seq": 1, "record": {"document_id": "WB-1", "file_name": "company.xlsx", "located_at": "2026-12-04T12:00:00Z",
                                "by": {"name": "Rita", "login": "r"}, "ai": "off", "read_in_part": False,
                                "found": {}, "not_found": ["activity.total"], "ambiguous": {}}}


@pytest.fixture(autouse=True)
def one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(db: Any, engagement: dict, user: Any, **kw: Any) -> dict:
        return {"calculation_lines": [{"key": LINE, "counts_toward": "stationary", "trace": copy.deepcopy(TRACE)}]}

    monkeypatch.setattr(recalculation_api, "traced_recalculation", fake)
    monkeypatch.setattr(recalculation_api, "run_recalculation", fake)


def basis_lines(engagement_id: str) -> str:
    """The sign-off fingerprint's calculation-line part, as the sign-off computes it."""

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from backend.app.services.signoff_service import compute_basis

    async def read() -> str:
        engine = create_async_engine(str(ADMIN_URL).replace("postgresql://", "postgresql+asyncpg://", 1))
        try:
            async with AsyncSession(engine) as db:
                return (await compute_basis(db, {"id": uuid.UUID(engagement_id), "settings": {}}))["lines"]
        finally:
            await engine.dispose()

    return asyncio.run(read())


def located(engagement_id: str) -> None:
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by) "
        "VALUES ($1, $2, 'calc_line', 'company-located:1', $3::jsonb, $4, $4)",
        ORG_A, uuid.UUID(engagement_id), json.dumps(LOCATED), A_MEMBER))


def test_a_company_value_is_decided_add_only_shown_on_the_trace_and_kept_out_of_line_decisions() -> None:
    eid = create()["id"]
    values = f"{BASE}/{eid}/company-workbook/values/activity.total"
    assert call("POST", values, "a_member", {"line_key": LINE, "action": "edit", "value": 640000}).status_code == 409
    before = basis_lines(eid)
    located(eid)
    assert basis_lines(eid) == before  # a locate run's suggestions leave a sign-off as it was
    edited = call("POST", values, "a_member", {"line_key": LINE, "action": "edit", "value": 640000, "unit": "therm",
                                              "reason": "From the company's email"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["decision"]["kind"] == "entered" and edited.json()["seq"] == 1
    assert basis_lines(eid) != before  # a company value decided does count
    assert call("POST", values, "a_member", {"line_key": LINE, "action": "revert"}).json()["seq"] == 2
    again = call("POST", values, "a_member", {"line_key": LINE, "action": "edit", "value": 640000, "unit": "therm"})
    assert again.json()["seq"] == 3
    assert call("POST", values, "b_member", {"line_key": LINE, "action": "revert"}).status_code == 404

    stored = asyncio.run(_admin("SELECT payload FROM workpaper_items WHERE kind = 'calc_line' AND "
                                "payload ->> 'target' = 'company' ORDER BY created_at"))
    assert [json.loads(r["payload"])["seq"] for r in stored] == [1, 1, 2, 3]  # the located row, then each move

    decisions = call("GET", f"{BASE}/{eid}/calculation-lines/decisions", "a_member").json()
    assert decisions == {"decisions": [], "orphaned_decisions": []}
    trace = call("GET", f"{BASE}/{eid}/recalculation/lines/{LINE}/trace", "a_member").json()["trace"]
    shown = {v["id"]: v for v in trace["company_values"]}["activity.total"]
    assert (shown["status"], shown["value"], shown["entered_by_reviewer"]) == ("edited", 640000.0, True)
    # 650,000 − 640,000 = 10,000 therms, 1.5625 % of the company's 640,000: within the default 5 %
    assert shown["comparison"]["difference"] == pytest.approx(10000.0, rel=1e-12)
    assert shown["comparison"]["difference_pct"] == pytest.approx(1.5625, rel=1e-12)
    assert trace["result"] == TRACE["result"]  # the recomputed side is the engine's, untouched
    listed = call("GET", f"{BASE}/{eid}/company-workbook", "a_member").json()
    assert {v["id"]: v["status"] for v in listed["lines"][LINE]}["activity.total"] == "edited"

    events = asyncio.run(_admin("SELECT metadata::text AS metadata FROM audit_logs WHERE event_type = "
                                "'company_value_decision' ORDER BY created_at"))
    assert [json.loads(e["metadata"])["action"] for e in events] == ["edit", "revert", "edit"]
    assert "640000" not in repr(events) and "email" not in repr(events)
