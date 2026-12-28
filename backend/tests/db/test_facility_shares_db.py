"""PRO-20: the facility share list's one Accept and the share column on Methodology review, through the API.

Facilities and their shares save through the engagement PATCH (``settings.facilities[].sharePct``); the list's Accept is
its own route and the only writer of ``settings.facilityShares`` (a Setup save never drops or rewrites it).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from backend.app.core.security_primitives import hash_token
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    ORG_B,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.db.test_methodology_review import SUGGESTION, act, no_known_values, review, suggest  # noqa: F401 - no_known_values is an autouse fixture

FACILITIES = [{"facilityId": "F1", "name": "Kent Cannery"}, {"facilityId": "F2", "name": "Kent Plant"}]


def accept(eid: str, token: str = "a_member") -> Any:
    return call("POST", f"{BASE}/{eid}/methodology-review/facility-shares/accept", token)


def approach(eid: str, value: str) -> None:
    suggest(eid, "consolidation_approach", {**SUGGESTION, "value": value})
    assert act(eid, "consolidation_approach", "accept").status_code == 200


def save_shares(eid: str, *shares: float | None) -> Any:
    current = call("GET", f"{BASE}/{eid}", "a_member").json()
    settings = current["settings"]
    settings["facilities"] = [{**f, **({"sharePct": s} if s is not None else {})} for f, s in zip(FACILITIES, shares)]
    settings.pop("facilityShares", None)  # what the page sends never carries the Accept; it is kept anyway
    return call("PATCH", f"{BASE}/{eid}", "a_member", {"settings": settings, "facilities_rev": current["facilities_rev"]})


def shares_of(eid: str) -> dict[str, Any]:
    return review(eid).json()["facility_shares"]


def test_the_share_column_follows_the_approach_and_one_accept_covers_the_list() -> None:
    eid = create(settings={"facilities": FACILITIES})["id"]
    assert shares_of(eid)["state"] == "no_approach"
    assert accept(eid).json()["detail"]["code"] == "no_approach_confirmed"
    approach(eid, "Operational Control")
    view = shares_of(eid)
    assert view["approach"] == "Operational Control" and view["state"] == "pending"
    assert [r["share_pct"] for r in view["rows"]] == [100.0, 100.0]
    done = accept(eid)
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "accepted" and shares_of(eid)["state"] == "accepted"
    events = asyncio.run(_admin("SELECT metadata::text AS m FROM audit_logs WHERE event_type = 'facility_shares_accepted'"))
    assert [json.loads(e["m"]) for e in events] == [{"approach": "Operational Control", "facilities": 2}]
    # a Setup save keeps the Accept
    assert save_shares(eid, 40, 60).status_code == 200
    assert shares_of(eid)["state"] == "accepted"  # under control the entered shares are not read


def test_equity_share_needs_every_share_then_shows_changed_and_corrected() -> None:
    eid = create(settings={"facilities": FACILITIES})["id"]
    approach(eid, "Operational Control")
    accept(eid)
    approach(eid, "Equity Share")  # Revert-free: a new suggestion accepted again changes the approach
    assert save_shares(eid, 40, None).status_code == 200
    refused = accept(eid)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "facility_share_missing"
    assert "Kent Plant" in refused.json()["detail"]["message"]
    assert save_shares(eid, 40, 60).status_code == 200
    rows = {r["facility_id"]: r for r in shares_of(eid)["rows"]}
    assert rows["F1"]["changed_from_pct"] == 100.0 and rows["F2"]["changed_from_pct"] == 100.0
    assert accept(eid).json()["state"] == "accepted"
    assert save_shares(eid, 45, 60).status_code == 200
    rows = {r["facility_id"]: r for r in shares_of(eid)["rows"]}
    assert rows["F1"]["corrected_from_pct"] == 40.0 and rows["F1"]["changed_from_pct"] is None


def test_a_share_outside_0_to_100_is_refused_and_readers_cannot_accept() -> None:
    eid = create(settings={"facilities": FACILITIES})["id"]
    assert save_shares(eid, 140, None).status_code == 422
    approach(eid, "Operational Control")
    assert accept(eid, "b_member").status_code == 404


def test_the_header_reads_only_the_accepted_boundary_approach() -> None:
    eid = create()["id"]

    def read(token: str = "a_member") -> Any:
        return call("GET", f"{BASE}/{eid}/methodology-review/boundary-approach", token)

    assert read().json() == {"approach": None}
    suggest(eid, "consolidation_approach", {**SUGGESTION, "value": "Operational Control"})
    assert read().json() == {"approach": None}  # suggested, not accepted
    assert act(eid, "consolidation_approach", "accept").status_code == 200
    assert read().json() == {"approach": "Operational Control"}
    assert read("b_member").status_code == 404
    other_admin, token = uuid.uuid4(), "b_admin"
    asyncio.run(_admin("INSERT INTO users (id, org_id, email, role) VALUES ($1, $2, 'admin@beta.test', 'org_admin')",
                       other_admin, ORG_B))
    asyncio.run(_admin("INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
                       "VALUES ($1, $2, $3, now(), now() + interval '1 day', now())",
                       other_admin, ORG_B, hash_token(token)))
    assert read(token).status_code == 404
