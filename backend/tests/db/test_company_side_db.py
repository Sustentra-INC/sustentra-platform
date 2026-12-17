"""The recalculation reads each line's confirmed workbook figures from its own engagement only (RLS and the
engagement filter): another org's company values never reach it, and another org cannot decide one on it.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user); skipped locally without them.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.app.services.company_column import company_side
from backend.tests.db.test_company_column_db import LOCATED
from backend.tests.db.test_calc_line_review_db import LINE
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_MEMBER,
    B_MEMBER,
    BASE,
    ORG_A,
    ORG_B,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)

SEEN: list[list[dict[str, Any]]] = []


class _Fake:
    async def cache_stamp(self, *_: Any, **__: Any) -> None:
        return None

    def recalculate(self, engagement: dict, *_: Any, **__: Any) -> dict:
        SEEN.append(list(engagement.get(company_side.ATTACHED) or []))
        return {"calculation_lines": []}


@pytest.fixture(autouse=True)
def fake_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    SEEN.clear()
    monkeypatch.setattr(recalculation_api, "_service", lambda: _Fake())


def _located(org: uuid.UUID, engagement_id: str, user: uuid.UUID) -> None:
    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, updated_by) "
        "VALUES ($1, $2, 'calc_line', 'company-located:1', $3::jsonb, $4, $4)",
        org, uuid.UUID(engagement_id), json.dumps(LOCATED), user))


def test_only_the_engagements_own_company_values_reach_its_recalculation() -> None:
    mine, theirs = create()["id"], create("b_member")["id"]
    _located(ORG_A, mine, A_MEMBER)
    _located(ORG_B, theirs, B_MEMBER)
    body = {"line_key": LINE, "action": "edit", "value": 99, "unit": "t CO2e"}
    assert call("POST", f"{BASE}/{theirs}/company-workbook/values/total", "b_member", body).status_code == 200
    assert call("POST", f"{BASE}/{mine}/company-workbook/values/total", "b_member", body).status_code == 404

    assert call("GET", f"{BASE}/{mine}/recalculation", "a_member").status_code == 200
    assert [e.get("target_id") for e in SEEN[-1]] == ["located"]  # its own located row, nothing of org B's

    assert call("POST", f"{BASE}/{mine}/company-workbook/values/total", "a_member", body).status_code == 200
    call("GET", f"{BASE}/{mine}/recalculation", "a_member")
    assert sorted(e.get("target_id") for e in SEEN[-1]) == ["located", "total"]
