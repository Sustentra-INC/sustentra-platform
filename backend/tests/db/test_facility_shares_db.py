"""PRO-20: the facility share list's one Accept and the share column on Methodology review, through the API.

Facilities and their shares save through the engagement PATCH (``settings.facilities[].sharePct``); the list's Accept is
its own route and the only writer of ``settings.facilityShares`` (a Setup save never drops or rewrites it).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.app.core.security_primitives import hash_token
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    ORG_A,
    ORG_B,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.db.test_methodology_review import SUGGESTION, act, no_known_values, review, suggest  # noqa: F401 - no_known_values is an autouse fixture

from backend.tests.services.test_engagement_recalculation_service import FakeStore, _elec, _service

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


def test_the_accept_route_keeps_the_name_of_who_accepted_the_list() -> None:
    eid = create(settings={"facilities": FACILITIES})["id"]
    approach(eid, "Operational Control")
    done = accept(eid).json()
    who = call("GET", f"{BASE}/{eid}/methodology-review", "a_member").json()
    by = next(f["decision"]["by"] for f in who["fields"] if f["field_id"] == "consolidation_approach")
    for view in (done, who["facility_shares"]):
        assert (view["accepted_by_name"], view["accepted_by_login"]) == (by["name"], by["login"])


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


OLD_ZERO = [{"facilityId": "facility-hill", "name": "Hill Office", "address": "12 Hill Rd, Kent, WA 98032", "gridRegion": "NWPP",
             "sharePct": 0}]


@pytest.fixture
def total(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Scope 2 of the recalculation route, for one 827 MWh bill of Hill Office."""

    def read(eid: str) -> float:
        store = FakeStore()
        store.add_document("D1", "CT-S2-ELEC", [_elec(827, "Hill Office", "12 Hill Rd, Kent, WA 98032")], eid, str(ORG_A))
        monkeypatch.setattr(recalculation_api, "_service", lambda: _service(store))
        answer = call("GET", f"{BASE}/{eid}/recalculation", "a_member")
        assert answer.status_code == 200, answer.text
        return float(answer.json()["scope_totals"]["scope2_location"]["total_co2e"])

    return read


def hill_office(**stored: float) -> str:
    eid = create(settings={"facilities": [{**OLD_ZERO[0], **stored}]})["id"]
    assert call("PATCH", f"{BASE}/{eid}", "a_member", {
        "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31"}).status_code == 200
    return str(eid)


def choose(eid: str, **changes: Any) -> None:
    """A change of the one facility, saved as the page saves it."""

    now = call("GET", f"{BASE}/{eid}", "a_member").json()
    sent = {**now["settings"], "facilities": [{**now["settings"]["facilities"][0], **changes}]}
    assert call("PATCH", f"{BASE}/{eid}", "a_member", {"settings": sent, "facilities_rev": now["facilities_rev"]}).status_code == 200


def row(eid: str) -> tuple[Any, Any]:
    view = shares_of(eid)
    return view["rows"][0]["share_pct"], view["state"]


def old_accept(eid: str, approach: str, shares: dict[str, float]) -> None:
    """The record an Accept from before this release left."""

    record = {"approach": approach, "shares": shares, "original": shares, "by": "u1", "at": "2026-12-20T10:00:00.000Z"}
    asyncio.run(_admin("UPDATE engagements SET settings = jsonb_set(settings, '{facilityShares}', $2::jsonb) WHERE id = $1::uuid",
                       eid, json.dumps(record)))


@pytest.mark.parametrize(("value", "stored"), [("Operational Control", {"sharePct": 0}),
                                               ("Financial Control", {"sharePct": 0}),
                                               ("Financial Control", {"sharePct": 40, "jointVenturePct": 40})])
@pytest.mark.parametrize("before", [None, "Equity Share", "the same approach"])
def test_a_share_nobody_chose_under_a_control_approach_never_counts(total: Any, value: str, stored: dict[str, float], before: str | None) -> None:
    eid = hill_office(**stored)
    full = total(eid)
    assert full > 0
    approach(eid, value)
    if before is not None:  # a list accepted before this release: under Equity Share with that share, or at 100
        equity = before == "Equity Share"
        old_accept(eid, before if equity else value, {"facility-hill": float(stored["sharePct"]) if equity else 100.0})
    assert total(eid) == pytest.approx(full)
    assert row(eid) == (100.0, "accepted" if before == "the same approach" else "pending")
    assert accept(eid).status_code == 200  # records what the row shows
    assert total(eid) == pytest.approx(full) and row(eid) == (100.0, "accepted")


@pytest.mark.parametrize(("value", "pct"), [("Operational Control", 0), ("Financial Control", 0), ("Financial Control", 40)])
def test_a_share_chosen_under_a_control_approach_counts_once_accepted_and_only_under_it(total: Any, value: str, pct: int) -> None:
    eid = hill_office(sharePct=25, jointVenturePct=40)
    full = total(eid)
    approach(eid, value)
    assert accept(eid).status_code == 200
    choose(eid, controlShare={"approach": value, "pct": pct})
    assert total(eid) == pytest.approx(full) and row(eid) == (100.0, "pending")
    assert accept(eid).status_code == 200
    assert total(eid) == pytest.approx(full * pct / 100) and row(eid) == (float(pct), "accepted")
    approach(eid, "Equity Share")  # its own share, as entered, before and after the Accept
    assert total(eid) == pytest.approx(full * 0.25)
    assert accept(eid).status_code == 200 and total(eid) == pytest.approx(full * 0.25)
    for back in ("Operational Control", "Financial Control"):  # and back: nobody chose it under the approach in force now
        approach(eid, back)
        assert total(eid) == pytest.approx(full) and row(eid) == (100.0, "pending")
        assert accept(eid).status_code == 200 and total(eid) == pytest.approx(full)


def test_a_share_under_a_control_approach_must_be_well_formed() -> None:
    eid = create(settings={"facilities": OLD_ZERO})["id"]
    now = call("GET", f"{BASE}/{eid}", "a_member").json()
    for bad in (0, {"approach": "Equity Share", "pct": 0}, {"approach": "Operational Control", "pct": 101}, {"pct": 0}, {"approach": [], "pct": 0}):
        sent = {**now["settings"], "facilities": [{**OLD_ZERO[0], "controlShare": bad}]}
        assert call("PATCH", f"{BASE}/{eid}", "a_member", {"settings": sent, "facilities_rev": now["facilities_rev"]}).status_code == 422
