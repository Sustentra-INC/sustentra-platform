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
from datetime import datetime, timezone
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


# --- the workbook read by itself, and the method it shows (28 Dec) ----------------------------------------------------
PROPANE = "s1:stationary:propane:company"


def as_app(work: Any) -> Any:
    """``work(sessions)`` on the application's own role, in the row-level security it has in the app."""

    from backend.app.core import db
    from backend.tests.db.test_engagements import APP_URL

    async def go() -> Any:
        engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
        try:
            return await work(db.build_sessionmaker(engine))
        finally:
            await engine.dispose()

    return asyncio.run(go())


def test_the_workbook_is_read_by_itself_and_its_method_counts_for_lines_not_yet_signed(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from openpyxl import Workbook

    from backend.app.api import company_column as company_api
    from backend.app.api import company_column_auto as auto
    from backend.app.api import methodology_review as review
    from backend.app.services import calc_line_review
    from backend.app.services.company_column import column, method
    from backend.app.services.company_column import values as cv
    from backend.app.services.company_column.rules import LineRef
    from backend.app.services.review_field import Actor

    book = Workbook()
    sheet = book.active
    sheet.title = "Calc"
    for row in (["Site", "Fuel", "Annual quantity", "Unit", "HHV (MMBtu/gal)", "CO2 EF (kg/MMBtu)", "CH4 EF (kg/MMBtu)",
                 "N2O EF (kg/MMBtu)", "CO2e (mt, equity share)"],
                ["Company", "Propane", 385, "gal", 0.092, 62.87, 0.003, 0.0006, 2.24]):
        sheet.append(row)
    path = tmp_path / "company.xlsx"
    book.save(path)
    monkeypatch.setattr(company_api, "_workbook", lambda document_id, user, engagement: (
        {"document_id": document_id, "engagement_id": engagement["id"], "file_name": "company.xlsx",
         "mime_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}, path))
    eid = create()["id"]
    before = basis_lines(eid)
    job = auto._Job(ORG_A, eid, (LineRef(PROPANE, "company", ("Company",), "Propane", "gal"),), ("WB-1",), frozenset())

    async def twice(sessions: Any) -> tuple[int, int]:
        return await auto.read(sessions, job), await auto.read(sessions, job)

    assert as_app(twice) == (2, 0)  # the line's and the engagement's record, once
    rows = asyncio.run(_admin("SELECT created_by FROM workpaper_items WHERE engagement_id = $1", uuid.UUID(eid)))
    assert len(rows) == 2 and all(r["created_by"] is None for r in rows)

    async def methods(sessions: Any) -> dict[str, Any]:
        async with review._short_transaction(sessions, ORG_A) as db:
            stored = await calc_line_review.current(db, uuid.UUID(eid), company=True)
            return await method.methods_of(db, uuid.UUID(eid), stored, None, aside)

    async def accept(sessions: Any) -> None:
        async with review._short_transaction(sessions, ORG_A) as db:
            stored = await calc_line_review.current(db, uuid.UUID(eid), PROPANE, company=True)
            found = next(e["record"] for e in stored if e["target_id"] == "located")
            now = datetime.now(timezone.utc)
            value = column.decide(column.seeded(None, "hhv.1", found), cv.spec("hhv.1", cv.LINE), "accept", now=now,
                                  read_cell=lambda *cell: "0.092",
                                  actor=Actor(user_id="U-1", name="Rita Reviewer", login="rita@example.test"))
            await calc_line_review.append(
                db, org_id=ORG_A, engagement_id=uuid.UUID(eid), line_key=PROPANE, stream=column.stream("hhv.1"),
                target=column.TARGET, target_id="hhv.1", side=None, previous_seq=0, record=value, user_id=None)

    aside: dict[str, str] = {}
    found = as_app(methods)[PROPANE]
    assert dict(found.equations) == dict.fromkeys(("CO2", "CH4", "N2O"), "eq_2") and found.heat.value == 0.092
    assert not found.heat.accepted and basis_lines(eid) == before  # offered only: no figure moves, no sign-off is stale
    as_app(accept)
    found = as_app(methods)[PROPANE]
    assert found.heat.accepted
    assert ":" in basis_lines(eid) and basis_lines(eid) != before  # a figure moves: a sign-off needs review again
    aside["WB-1"] = "withdrawn"
    assert as_app(methods) == {}
    aside.clear()

    def sign(ago: str) -> None:
        asyncio.run(_admin(
            "INSERT INTO engagement_signoffs (org_id, engagement_id, target_type, target_key, action, seq_no, user_id, name, "
            "initials, basis, at) VALUES ($1, $2, 'calc_line', $3, 'signed', (SELECT count(*) + 1 FROM engagement_signoffs "
            f"WHERE engagement_id = $2), $4, 'Rita Reviewer', 'RR', '{{}}'::jsonb, now() - interval '{ago}')",
            ORG_A, uuid.UUID(eid), PROPANE, A_MEMBER))

    sign("0 seconds")
    held = as_app(methods)[PROPANE]
    assert held.heat.accepted  # signed with the accepted heat content on it
    sign("1 day")
    assert as_app(methods)[PROPANE].heat.accepted  # accepted since by a reviewer: their own move on it counts


ACCEPT, REVERT, EDIT = {"action": "accept"}, {"action": "revert"}, {"action": "edit", "value": 0.091, "unit": "MMBtu/gal"}


@pytest.mark.parametrize("between", ["sign", "share", "share and sign"])
@pytest.mark.parametrize("undo, tonnes", [(REVERT, 2.21021185), (EDIT, 2.211163955)])
def test_a_wrong_heat_content_can_be_put_right_after_the_line_was_signed(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Any, between: str, undo: dict[str, Any], tonnes: float) -> None:
    """Review of e070ef95, 1 and 4, through the routes: 0.18 for 0.091 accepted, then a signature or a decision."""

    from openpyxl import Workbook

    from backend.app.api import company_column as company_api
    from backend.app.api import company_column_auto as auto
    from backend.app.api import methodology_review as review
    from backend.app.services import calc_line_review, signoff_service
    from backend.app.services.company_column import method
    from backend.app.services.company_column.rules import LineRef
    from backend.tests.services.company_column import test_company_method as worked

    book = Workbook()
    for row in (["Site", "Fuel", "Annual quantity", "Unit", "HHV (MMBtu/gal)", "CO2 EF (kg/MMBtu)", "CH4 EF (kg/MMBtu)",
                 "N2O EF (kg/MMBtu)"], ["Company", "Propane", 385, "gal", 0.18, 62.87, 0.003, 0.0006]):
        book.active.append(row)
    path = tmp_path / "company.xlsx"
    book.save(path)
    line = {"key": PROPANE, "counts_toward": "stationary", "label": "Company", "facility_id": "company", "level2": "Propane",
            "step1": {"total": {"unit": "gal"}}, "trace": copy.deepcopy(TRACE)}

    async def lines(db: Any, engagement: dict, user: Any, **kw: Any) -> dict:
        return {"calculation_lines": [copy.deepcopy(line)]}

    monkeypatch.setattr(recalculation_api, "run_recalculation", lines)

    async def known(*args: Any) -> set[str]:
        return {PROPANE}

    monkeypatch.setattr(signoff_service, "_known_line_keys", known)
    monkeypatch.setattr(recalculation_api, "traced_recalculation", lines)
    monkeypatch.setattr(company_api, "_workbook", lambda document_id, user, engagement: (
        {"document_id": document_id, "engagement_id": engagement["id"], "file_name": "company.xlsx",
         "mime_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}, path))
    eid = create()["id"]
    base = f"{BASE}/{eid}"

    def post(path_: str, body: dict[str, Any]) -> dict[str, Any]:
        done = call("POST", f"{base}/{path_}", "a_member", body)
        assert done.status_code in (200, 201), done.text
        return done.json()

    def heat(move: dict[str, Any]) -> None:
        post("company-workbook/values/hhv.1", {"line_key": PROPANE, **move})

    def sign(action: str = "sign") -> None:
        post("signoffs", {"target_type": "calc_line", "target_key": PROPANE, "action": action})

    def signed() -> tuple[bool, bool]:
        listed = call("GET", f"{base}/signoffs", "a_member").json()
        states = listed if isinstance(listed, list) else next(v for v in listed.values() if isinstance(v, list))
        state = next(s for s in states if s["target_key"] == PROPANE)
        return state["signed"], state["stale"]

    def accept_the_share() -> None:
        at = asyncio.run(_admin("SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"') AS at"))
        payload = {"line_key": PROPANE, "stream": "input|share|recomputed", "target": "input", "target_id": "share",
                   "side": "recomputed", "seq": 1, "record": {
                       "decision": {"status": "accepted", "value": 100, "at": at[0]["at"], "by": {"name": "Rita"}},
                       "history": [{"at": at[0]["at"], "action": "accept"}]}}
        asyncio.run(_admin("INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload, created_by, "
                           "updated_by) VALUES ($1, $2, 'calc_line', 'share:1', $3::jsonb, $4, $4)",
                           ORG_A, uuid.UUID(eid), json.dumps(payload), A_MEMBER))

    async def methods(sessions: Any) -> dict[str, Any]:
        async with review._short_transaction(sessions, ORG_A) as db:
            stored = await calc_line_review.current(db, uuid.UUID(eid), company=True)
            return await method.methods_of(db, uuid.UUID(eid), stored, None, {})

    def total() -> float:
        found = as_app(methods).get(PROPANE)
        return worked.line_of(worked.run(worked.propane_store(), found), worked.PROPANE)["results"]["total_co2e_t"]

    job = auto._Job(ORG_A, eid, (LineRef(PROPANE, "company", ("Company",), "Propane", "gal"),), ("WB-1",), frozenset())
    assert as_app(lambda sessions: auto.read(sessions, job)) == 2
    assert total() == pytest.approx(2.21021185, rel=1e-9)
    heat(ACCEPT)
    assert total() == pytest.approx(4.3737, abs=5e-5)
    if "share" in between:
        accept_the_share()
    if "sign" in between:
        sign()
        assert signed() == (True, False)
    post("company-workbook/values/ef.CO2", {"line_key": PROPANE, **ACCEPT})
    assert total() == pytest.approx(4.3737, abs=5e-5)  # another value: the line stays
    heat(undo)
    assert total() == pytest.approx(tonnes, rel=1e-9)
    if "sign" in between:
        assert signed() == (True, True)  # needs review again
        sign("cancel")  # the same person signs again by taking theirs back first
        assert total() == pytest.approx(tonnes, rel=1e-9)
    sign()
    assert signed() == (True, False) and total() == pytest.approx(tonnes, rel=1e-9)
    heat(REVERT if undo is EDIT else ACCEPT)  # and once more after signing again: back to 0.18
    assert total() == pytest.approx(4.3737, abs=5e-5) and signed() == (True, True)


def test_a_cancelled_signature_does_not_hold_a_line() -> None:
    from backend.app.api import methodology_review as review
    from backend.app.services import calc_line_review

    eid = uuid.UUID(create()["id"])

    def event(seq: int, action: str, minutes: int, key: str = PROPANE) -> None:
        asyncio.run(_admin(
            "INSERT INTO engagement_signoffs (org_id, engagement_id, target_type, target_key, action, seq_no, user_id, name, "
            "initials, basis, at) VALUES ($1, $2, 'calc_line', $3, $4, $5, $6, 'Rita Reviewer', 'RR', '{}'::jsonb, "
            f"timestamptz '2026-12-28 10:00Z' + interval '{minutes} minutes')", ORG_A, eid, key, action, seq, A_MEMBER))

    async def since(sessions: Any) -> dict[str, str]:
        async with review._short_transaction(sessions, ORG_A) as db:
            return await calc_line_review.signed_since(db, eid)

    event(1, "signed", 0)
    event(1, "signed", 5, LINE)
    event(2, "signed", 1)  # signed again on a line that stood signed: held since the first
    assert {k: v[11:16] for k, v in as_app(since).items()} == {PROPANE: "10:00", LINE: "10:05"}
    event(3, "cancelled", 2)
    assert set(as_app(since)) == {LINE}
    event(4, "signed", 3)
    assert as_app(since)[PROPANE][11:16] == "10:03"
