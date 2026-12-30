"""PRO-162: a stationary line's own GWP set and source, stored, taken back and signed over, through the real app and Postgres.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user); skipped locally without them.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.api import evidence_tree
from backend.app.api import recalculation as recalculation_api
from backend.tests.db.test_engagement_signoffs import audit, post, second_member, states  # noqa: F401 - an autouse fixture
from backend.tests.db.test_engagements import BASE, call, create, pytestmark, seeded  # noqa: F401 - `seeded` is an autouse fixture
from backend.tests.services.calc_trace.recalc_scenarios import mixed_store
from backend.tests.services.test_no_default_source import HUB24, run


@pytest.fixture(autouse=True)
def engine(monkeypatch: pytest.MonkeyPatch) -> None:
    async def real(db: Any, engagement: dict, user: Any, **kw: Any) -> dict:  # noqa: ANN401
        events = kw.get("line_decisions")
        if not isinstance(events, list):
            events = await recalculation_api.calc_line_review.current(db, engagement["id"])
        return run(store=mixed_store(), events=events, proposal=kw.get("proposal"))

    monkeypatch.setattr(recalculation_api, "run_recalculation", real)


@pytest.mark.parametrize(("choice", "option"), [("gwp_set", "AR6"), ("ef_source", HUB24)])
def test_a_pick_is_stored_needs_review_again_and_is_taken_back(choice: str, option: str,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    eid = create()["id"]
    key = next(ln["key"] for ln in run()["calculation_lines"] if ":stationary:" in ln["key"] and ln["results"]["total_co2e_t"])
    monkeypatch.setattr(evidence_tree, "system_line_keys", lambda *a, **k: {key})
    url = f"{BASE}/{eid}/calculation-lines/{key}/choices/{choice}"

    def stale() -> list[tuple[bool, str | None]]:
        now = states(eid)
        return [(now[t]["stale"], now[t].get("stale_reason")) for t in (("calc_line", key), ("page", "verification"))]

    assert post(eid, "calc_line", key).status_code == 201 and post(eid).status_code == 201
    assert [s for s, _ in stale()] == [False, False]
    assert call("POST", url, "a_member", {"action": "choose", "option_id": option}).status_code == 422  # no reason given
    assert [s for s, _ in stale()] == [False, False]
    posted = call("POST", url, "a_member", {"action": "choose", "option_id": option, "reason": "The company's method"})
    assert posted.status_code == 200, posted.text
    assert stale() == [(True, "calculation lines")] * 2
    stored = call("GET", f"{BASE}/{eid}/calculation-lines/decisions", "a_member").json()["decisions"]
    assert [(d["id"], d["decision"]["value"]) for d in stored] == [(choice, option)]
    assert call("POST", url, "a_member", {"action": "revert"}).status_code == 200
    history = call("GET", f"{BASE}/{eid}/calculation-lines/{key}/history", "a_member").json()
    assert [(i["new_value"], i["reason"], i["by"], bool(i["at"])) for i in history["history"]] == [
        (None, None, "member@acme.test", True), (option, "The company's method", "member@acme.test", True)]
    logged = [json.loads(a["metadata"]) for a in audit("calc_line_decision")]
    assert logged[0]["option"] == option and "The company's method" not in json.dumps(logged)
