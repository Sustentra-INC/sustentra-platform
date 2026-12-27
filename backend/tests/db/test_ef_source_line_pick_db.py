"""PRO-116: with two sources accepted, a reviewer's pick on an electricity line through the real app and Postgres.

The engine is the real one, over a small in-memory set of documents; the session, checks and inserts are real.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user); skipped locally without them.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.methodology_gate_support import HUB
from backend.tests.services.calc_trace.recalc_scenarios import mixed_store
from backend.tests.services.test_no_default_source import HUB24, run


@pytest.fixture(autouse=True)
def engine(monkeypatch: pytest.MonkeyPatch) -> None:
    async def real(db: Any, engagement: dict, user: Any, **kw: Any) -> dict:
        events = kw.get("line_decisions")
        if not isinstance(events, list):
            events = await recalculation_api.calc_line_review.current(db, engagement["id"])
        return run(s2=(HUB, HUB24), store=mixed_store(), events=events, proposal=kw.get("proposal"))

    monkeypatch.setattr(recalculation_api, "run_recalculation", real)


def test_an_electricity_line_pick_is_posted_and_then_calculated_on() -> None:
    eid = create()["id"]
    before = run(s2=(HUB, HUB24))
    key = next(ln["key"] for ln in before["calculation_lines"] if ln["key"].startswith("s2:purchased_energy:electricity:"))
    posted = call("POST", f"{BASE}/{eid}/calculation-lines/{key}/choices/ef_source", "a_member",
                  {"action": "choose", "option_id": HUB, "reason": "The company's invoices use it"})
    assert posted.status_code == 200, posted.text
    assert posted.json()["decision"]["value"] == HUB and posted.json()["seq"] == 1
    stored = call("GET", f"{BASE}/{eid}/calculation-lines/decisions", "a_member").json()["decisions"]
    after = run(s2=(HUB, HUB24), events=[{"line_key": d["line_key"], "stream": f"choice|{d['id']}|",
                                          "record": {"decision": d["decision"]}} for d in stored])
    line = next(ln for ln in after["calculation_lines"] if ln["key"] == key)
    assert line["ef_source"]["id"] == HUB and line["results"]["total_co2e_t"] > 0
    refused = call("POST", f"{BASE}/{eid}/calculation-lines/{key}/choices/ef_source", "a_member",
                   {"action": "choose", "option_id": "egrid_2023", "reason": "Not accepted"})
    assert refused.status_code in (404, 409, 422), refused.text
