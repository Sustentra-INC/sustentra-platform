"""Reviewer decisions on calculation lines through the app: roles, orgs, hostile ids, the actions, the audit trail
and what the trace endpoint shows. The engine runs for real on a fake store; the decision rows live in a list that
behaves like the add-only table (the SQL has its own tests, ``tests/db/test_calc_line_review_db.py``)."""

from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi import Depends, HTTPException
from fastapi.testclient import TestClient

from backend.app.reference.emission_factor_loader import default_emission_factor_reference
from backend.app.api import calculation_line_review as review_api
from backend.app.api import engagements as engagements_api
from backend.app.api.s1_access import s1_writer
from backend.app.core.auth import CurrentUser
from backend.app.main import app
from backend.app.services import calc_line_review, comment_service
from backend.app.services.review_field import ReviewConflict
from backend.tests.api.conftest import ORG_A, ORG_B
from backend.tests.api.test_recalculation import ENGAGEMENT, wired  # noqa: F401 - the fixture
from backend.tests.services.test_engagement_recalculation_service import FakeStore


def without_ids(audit_rows: object) -> str:
    """The rows as text without their random ids, which can hold any digits."""
    return re.sub(r"[0-9a-f]{8}-?(?:[0-9a-f]{4}-?){3}[0-9a-f]{12}", "", repr(audit_rows))

BASE = "/v1/engagements/ENG-1/calculation-lines"


class Rows:
    """The add-only table: events appended, the highest ``seq`` of a stream is current."""

    status: dict[str, str]

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.audit: list[dict[str, Any]] = []

    async def current(self, db: Any, engagement_id: Any, line_key: str | None = None, *,
                      company: bool = False) -> list[dict[str, Any]]:
        latest: dict[tuple[str, str], dict[str, Any]] = {}
        for e in self.events:
            if (e.get("target") == "company") != company:  # BE-11c: the company column's rows are read apart
                continue
            if line_key is None or e["line_key"] == line_key:
                latest[(e["line_key"], e["stream"])] = e
        return list(latest.values())

    async def company_events(self, db: Any, engagement_id: Any) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("target") == "company"]

    async def first_signed(self, db: Any, engagement_id: Any) -> dict[str, str]:
        return {}

    async def all_events(self, db: Any, engagement_id: Any, line_key: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["line_key"] == line_key]

    async def append(self, db: Any, **kw: Any) -> dict[str, Any]:
        seq = kw["previous_seq"] + 1
        if any(e["line_key"] == kw["line_key"] and e["stream"] == kw["stream"] and e["seq"] == seq
               for e in self.events):
            raise ReviewConflict("This decision was changed by someone else a moment ago.")
        event = {k: kw[k] for k in ("line_key", "stream", "target", "target_id", "side", "record")} | {"seq": seq}
        self.events.append(event)
        return event

    async def lock(self, *args: Any) -> None:
        return None

    async def audit_event(self, db: Any, event_type: str, **kw: Any) -> None:
        self.audit.append({"event_type": event_type, **kw})


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch, wired: FakeStore) -> Rows:  # noqa: F811
    store = Rows()

    async def visible(db: Any, engagement_id: str, user: Any) -> dict[str, Any]:
        if engagement_id != "ENG-1" or (not user.is_provider and user.org_id != ORG_A):
            raise HTTPException(status_code=404, detail="Engagement not found.")
        return {**ENGAGEMENT, "status": "active"}

    status = {"value": "active"}

    async def open_engagement(engagement_id: str, user: CurrentUser = Depends(s1_writer)) -> dict[str, Any]:
        # what ``require_open_engagement`` does (the API tests' autouse override replaces it with a stub)
        row = await visible(None, engagement_id, user)
        if status["value"] != "active":
            raise HTTPException(status_code=409, detail="Engagement is archived.")
        return row

    app.dependency_overrides[engagements_api.require_open_engagement] = open_engagement
    store.status = status
    monkeypatch.setattr(review_api, "_visible", visible)
    monkeypatch.setattr(calc_line_review, "current", store.current)
    monkeypatch.setattr(calc_line_review, "append", store.append)
    monkeypatch.setattr(calc_line_review, "all_events", store.all_events)
    monkeypatch.setattr(calc_line_review, "company_events", store.company_events)
    monkeypatch.setattr(calc_line_review, "first_signed", store.first_signed)
    monkeypatch.setattr(calc_line_review, "lock", store.lock)
    monkeypatch.setattr(review_api, "write_audit_event", store.audit_event)

    async def no_notes(db: Any, engagement_id: Any, line_key: str) -> dict[str, int]:  # BE-11j: no database here
        return {}

    monkeypatch.setattr(comment_service, "box_note_counts", no_notes)
    return store


def trace_of(client: TestClient) -> tuple[str, dict[str, Any]]:
    lines = client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
    key = lines[0]["key"]
    return key, client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]


def test_choose_the_default_edit_an_input_and_see_both_on_the_trace(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, before = trace_of(client)
        choice = before["choices"][0]
        assert "decision" not in choice
        chosen = client.post(f"{BASE}/{key}/choices/{choice['id']}",
                             json={"action": "choose", "option_id": choice["chosen"]})
        assert chosen.status_code == 200, chosen.text
        assert chosen.json()["decision"]["status"] == "edited" and chosen.json()["decision"]["by"] == "org_member.aaaaaaaa@example.com"

        unit = before["inputs"]["activity.total"]["recomputed"]["unit"]
        edited = client.post(f"{BASE}/{key}/inputs/activity.total/recomputed",
                             json={"action": "edit", "value": 1300, "unit": unit, "reason": "Corrected from invoice"})
        assert edited.status_code == 200, edited.text
        assert edited.json()["decision"]["kind"] == "reviewer_entered" and edited.json()["seq"] == 1

        fetched = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()
        again = fetched["trace"]
        assert again["choices"][0]["decision"]["value"] == choice["chosen"]
        assert again["inputs"]["activity.total"]["recomputed"]["decision"]["value"] == 1300
        # applied: the recomputed side is worked with the edited activity, the chosen (default) route unchanged
        assert again["inputs"]["activity.total"]["recomputed"]["value"] == 1300
        assert again["inputs"]["activity.total"]["recomputed"]["status"] == "edited"
        old = before["inputs"]["activity.total"]["recomputed"]["value"]
        assert again["result"]["recomputed"] == pytest.approx(before["result"]["recomputed"] * 1300 / old, rel=1e-9)
        assert again["choices"][0]["chosen"] == choice["chosen"] and again["choices"][0]["chosen_by"] == "reviewer"
        assert {(d["id"], d["status"]) for d in fetched["decisions"]["applied"]} == {
            (choice["id"], "edited"), ("activity.total", "edited")}
        # the decision endpoints still check against the automatic working: choosing the default needs no reason
        assert client.post(f"{BASE}/{key}/choices/{choice['id']}",
                           json={"action": "choose", "option_id": choice["chosen"]}).status_code == 200
    assert [a["metadata"]["action"] for a in rows.audit] == ["choose", "edit", "choose"]
    assert all(a["event_type"] == "calc_line_decision" and a["target_id"] == "ENG-1" for a in rows.audit)
    blob = without_ids(rows.audit)
    assert "Corrected from invoice" not in blob and "1300" not in blob  # never a value or reason


def test_row_inputs_and_revert_and_a_duplicate_submit(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        row = t["inputs"]["activity.total"]["rows"][0]["id"]
        path = f"{BASE}/{key}/inputs/activity.total/{row}/recomputed"
        body = {"action": "edit", "value": 5, "unit": t["inputs"]["activity.total"]["recomputed"]["unit"],
                "reason": "typo"}
        assert client.post(path, json=body).status_code == 200
        assert client.post(path, json={**body, "value": 6}).status_code == 200
        reverted = client.post(path, json={"action": "revert"})
        assert reverted.status_code == 200 and reverted.json()["decision"]["value"] == 5
        assert reverted.json()["seq"] == 3
        client.post(path, json={"action": "revert"})  # back to pending
        assert client.post(path, json={"action": "revert"}).status_code == 409  # a double click: already pending
        accepted_twice = f"{BASE}/{key}/inputs/activity.total/company"
        assert client.post(accepted_twice, json={"action": "edit", "value": 7}).status_code == 200
        assert client.post(accepted_twice, json={"action": "accept"}).status_code == 409
        shown = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]
        assert shown["inputs"]["activity.total"]["rows"][0]["recomputed"]["decision"]["status"] == "pending"
        assert shown["inputs"]["activity.total"]["company"]["decision"]["kind"] == "company_input"


def test_refusals_are_409_and_422_with_sentences_and_write_nothing(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        choice = t["choices"][0]["id"]
        no_reason = client.post(f"{BASE}/{key}/inputs/activity.total/recomputed", json={"action": "edit", "value": 5})
        assert no_reason.status_code == 422 and "reason is required" in no_reason.json()["detail"]
        assert client.post(f"{BASE}/{key}/choices/{choice}", json={"action": "choose"}).status_code == 422
        unknown_option = client.post(f"{BASE}/{key}/choices/{choice}", json={"action": "choose", "option_id": "zzz",
                                                                              "reason": "x"})
        assert unknown_option.status_code == 422
        nothing = client.post(f"{BASE}/{key}/choices/{choice}", json={"action": "accept"})
        assert nothing.status_code == 409 and "nothing to accept" in nothing.json()["detail"]
        for value in (True, "abc", 1e30, "nan", [1]):
            bad = client.post(f"{BASE}/{key}/inputs/activity.total/recomputed",
                              json={"action": "edit", "value": value, "reason": "r"})
            assert bad.status_code == 422, value
        wrong_unit = client.post(f"{BASE}/{key}/inputs/activity.total/recomputed",
                                 json={"action": "edit", "value": 5, "unit": "furlongs", "reason": "r"})
        assert wrong_unit.status_code == 422 and "enter the value in" in wrong_unit.json()["detail"]
    assert rows.events == [] and rows.audit == []


def test_hostile_ids_and_bodies(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        choice = t["choices"][0]["id"]
        ok_body = {"action": "revert"}
        # a malformed line key is a 422 (never reaches the engine), a well-formed one the engagement lacks is a 404
        for bad_key in ("has space", "a" * 201, "é", "-leading", ".dot", "a%00b", "semi;colon"):
            assert client.post(f"{BASE}/{bad_key}/choices/{choice}", json=ok_body).status_code == 422, bad_key
            assert client.post(f"{BASE}/{bad_key}/inputs/activity.total/company", json=ok_body).status_code == 422
        assert client.post(f"{BASE}/s1:stationary:nope:none/choices/{choice}", json=ok_body).status_code == 404
        assert client.post(f"{BASE}/{'a' * 200}/choices/{choice}", json=ok_body).status_code == 404
        # ids the line does not have
        assert client.post(f"{BASE}/{key}/choices/nope", json=ok_body).status_code == 404
        assert client.post(f"{BASE}/{key}/choices/{'c' * 1500}", json=ok_body).status_code == 422
        assert client.post(f"{BASE}/{key}/choices/%00", json=ok_body).status_code == 422
        assert client.post(f"{BASE}/{key}/inputs/nope/company", json=ok_body).status_code == 404
        assert client.post(f"{BASE}/{key}/inputs/activity.total/not-a-row/company", json=ok_body).status_code == 404
        assert client.post(f"{BASE}/{key}/inputs/activity.total/both", json=ok_body).status_code == 422
        # bodies
        path = f"{BASE}/{key}/choices/{choice}"
        assert client.post(path, json={"action": "choose", "option_id": "x", "extra": 1}).status_code == 422
        assert client.post(path, json={"action": "delete"}).status_code == 422
        assert client.post(path, json={}).status_code == 422
        assert client.post(path, json={"action": "reject", "reason": "r" * 2001}).status_code == 422
        assert client.post(f"{BASE}/{key}/inputs/activity.total/company",
                           json={"action": "edit", "value": 1, "by": "someone else"}).status_code == 422
    assert rows.events == []


def test_roles_orgs_and_sessions(act_as, rows: Rows) -> None:  # noqa: ANN001
    with TestClient(app) as client:
        path = f"{BASE}/x/choices/method"
        inputs = f"{BASE}/x/inputs/activity.total/company"
        act_as("provider_admin")  # support reads, never writes
        assert client.post(path, json={"action": "revert"}).status_code == 403
        assert client.post(inputs, json={"action": "revert"}).status_code == 403
        assert client.get(f"{BASE}/decisions").status_code == 200
        act_as("org_member", ORG_B)  # another org's engagement is a 404, even with a malformed line key
        assert client.post(path, json={"action": "revert"}).status_code == 404
        assert client.post(f"{BASE}/has space/choices/method", json={"action": "revert"}).status_code == 404
        assert client.get(f"{BASE}/decisions").status_code == 404
        act_as(None)
        assert client.post(path, json={"action": "revert"}).status_code == 401
        assert client.get(f"{BASE}/decisions").status_code == 401
    assert rows.events == []


def test_an_archived_engagement_takes_no_decision(act_as, rows: Rows) -> None:  # noqa: ANN001
    rows.status["value"] = "archived"
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        assert client.post(f"{BASE}/x/choices/method", json={"action": "revert"}).status_code == 409


def test_a_decision_on_a_line_that_is_gone_is_kept_and_listed_as_orphaned(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        path = f"{BASE}/{key}/inputs/activity.total/recomputed"
        unit = t["inputs"]["activity.total"]["recomputed"]["unit"]
        assert client.post(path, json={"action": "edit", "value": 9, "unit": unit, "reason": "r"}).status_code == 200
        listed = client.get(f"{BASE}/decisions").json()
        assert [d["line_key"] for d in listed["decisions"]] == [key] and listed["orphaned_decisions"] == []
        # the line is renamed: its key changes, the stored decision stays where it was
        rows.events[0]["line_key"] = "s2:purchased_energy:electricity:old-name"
        listed = client.get(f"{BASE}/decisions").json()
        assert listed["decisions"] == []
        [orphan] = listed["orphaned_decisions"]
        assert orphan["line_key"] == "s2:purchased_energy:electricity:old-name" and orphan["decision"]["value"] == 9
        # and it is not shown on, nor applied to, the line that exists now
        shown = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]
        assert "decision" not in shown["inputs"]["activity.total"]["recomputed"]
        assert shown["result"] == t["result"]
        # the recalculation reports it as orphaned
        report = client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_line_decisions"]
        assert [o["line_key"] for o in report["orphaned"]] == ["s2:purchased_energy:electricity:old-name"]


def test_a_value_that_would_reach_the_arithmetic_is_checked_first(act_as, rows: Rows) -> None:  # noqa: ANN001
    """Zero, a negative value, NaN or infinity as text, or a value in another unit: 422, nothing written. An input set
    for the whole engagement (a GWP, the share, the unit conversion): 409. The company's side may be 0."""

    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        unit = t["inputs"]["activity.total"]["recomputed"]["unit"]
        row = t["inputs"]["activity.total"]["rows"][0]["id"]
        for path in (f"{BASE}/{key}/inputs/activity.total/recomputed", f"{BASE}/{key}/inputs/ef.CO2/recomputed",
                     f"{BASE}/{key}/inputs/activity.total/{row}/recomputed"):
            for value in (0, -1, -0.0, "0", "-5", "NaN", "nan", "Infinity", "-inf"):
                if path.endswith(f"/{row}/recomputed") and value in (-1, "-5"):
                    continue  # BE-11k: one record of Step 1 may be negative (a credit); see the test after this one
                bad = client.post(path, json={"action": "edit", "value": value, "unit": "x", "reason": "r"})
                assert bad.status_code == 422, (path, value)
                assert ("above 0" in bad.json()["detail"] or "between" in bad.json()["detail"]
                        or "not 0" in bad.json()["detail"]), bad.json()
        wrong = client.post(f"{BASE}/{key}/inputs/activity.total/recomputed",
                            json={"action": "edit", "value": 5, "unit": "kWh" if unit != "kWh" else "therm",
                                  "reason": "r"})
        assert wrong.status_code == 422 and "enter the value in" in wrong.json()["detail"]
        for input_id in ("gwp.CO2", "share", "unit_conversion"):
            refused = client.post(f"{BASE}/{key}/inputs/{input_id}/recomputed",
                                  json={"action": "edit", "value": 2, "reason": "r"})
            assert refused.status_code == 409, input_id
            assert "can't be changed for one line" in refused.json()["detail"]
        assert rows.events == [] and rows.audit == []
        # the company's side is never an operand: a company that reported 0 can be recorded as such
        company = client.post(f"{BASE}/{key}/inputs/activity.total/company", json={"action": "edit", "value": 0})
        assert company.status_code == 200, company.text


def test_a_step1_record_may_be_edited_to_a_negative_value_but_not_the_total(  # noqa: ANN001
        act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: F811
    """BE-11k: a credit or a correction is a negative record (operator "-"). Zero is still refused, and so is an
    edit that leaves the line's net at 0 or below (nothing is written)."""

    from backend.tests.services.test_engagement_recalculation_service import _elec
    wired.add_document("BILL-B", "CT-S2-ELEC", [_elec(800, "Facility A", "Albany, NY")], org_id=str(ORG_A))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        unit = t["inputs"]["activity.total"]["recomputed"]["unit"]
        small = next(r["id"] for r in t["inputs"]["activity.total"]["rows"] if r["recomputed"]["value"] == 800)
        big = next(r["id"] for r in t["inputs"]["activity.total"]["rows"] if r["recomputed"]["value"] == 1200)
        body = {"action": "edit", "unit": unit, "reason": "Credit note"}
        ok = client.post(f"{BASE}/{key}/inputs/activity.total/{small}/recomputed", json={**body, "value": -5})
        assert ok.status_code == 200, ok.text  # 1,200 - 5 = 1,195 MWh
        zero = client.post(f"{BASE}/{key}/inputs/activity.total/{big}/recomputed", json={**body, "value": 0})
        assert zero.status_code == 422 and "not 0" in zero.json()["detail"]
        total = client.post(f"{BASE}/{key}/inputs/activity.total/recomputed", json={**body, "value": -5})
        assert total.status_code == 422 and "above 0" in total.json()["detail"]
        events = len(rows.events)
        net_zero = client.post(f"{BASE}/{key}/inputs/activity.total/{big}/recomputed", json={**body, "value": -900})
        assert net_zero.status_code == 409 and len(rows.events) == events  # -900 - 5 < 0: refused, nothing written


def test_a_hand_written_row_that_slips_past_the_checks_never_reaches_a_total(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        before = client.get("/v1/engagements/ENG-1/recalculation").json()
        rows.events.append({"line_key": key, "stream": "input|activity.total|recomputed", "target": "input",
                            "target_id": "activity.total", "side": "recomputed", "seq": 1, "record": {"decision": {
                                "status": "edited", "value": -40, "by": {"name": "x"}, "at": "now"}}})
        after = client.get("/v1/engagements/ENG-1/recalculation").json()
        line = next(ln for ln in after["calculation_lines"] if ln["key"] == key)
        assert [n["reason"] for n in line["decisions"]["not_applied"]] == ["invalid_value"]
        assert after["categories"] == before["categories"] and after["scope_totals"] == before["scope_totals"]


def test_edit_then_revert_through_the_api_moves_the_totals_and_puts_them_back(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        before = client.get("/v1/engagements/ENG-1/recalculation").json()
        old = t["inputs"]["activity.total"]["recomputed"]
        path = f"{BASE}/{key}/inputs/activity.total/recomputed"
        edited = client.post(path, json={"action": "edit", "value": old["value"] * 2, "unit": old["unit"],
                                         "reason": "Second meter"})
        assert edited.status_code == 200, edited.text
        stored = rows.events[-1]["record"]["decision"]
        assert '"value":' in stored["basis"] and str(old["unit"]) in stored["basis"]  # what it replaced, kept
        moved = client.get("/v1/engagements/ENG-1/recalculation").json()
        location = "purchased_electricity_location_based"
        assert moved["categories"][location]["total_co2e"] == pytest.approx(
            2 * before["categories"][location]["total_co2e"], rel=1e-9)
        assert client.post(path, json={"action": "revert"}).status_code == 200  # the F2 revert: back to pending
        back = client.get("/v1/engagements/ENG-1/recalculation").json()
        for part in ("categories", "scope_totals", "comparisons", "rollup"):
            assert back[part] == before[part], part


@pytest.mark.methodology_gate
def test_a_step1_edit_saves_and_moves_the_line_while_the_gate_is_closed(act_as, rows: Rows) -> None:  # noqa: ANN001
    """17 Dec: the panel is editable before Methodology review accepts anything. The Step 1 edit saves through the
    same decision endpoint, the refetched recalculation carries the new activity on the line (the CO2e stays empty),
    and a revert puts it back."""

    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        before = client.get("/v1/engagements/ENG-1/recalculation").json()
        assert before["methodology_gate"]["awaiting"]  # the gate is closed
        key, t = trace_of(client)
        line = next(item for item in before["calculation_lines"] if item["key"] == key)
        assert line["results"]["total_co2e_t"] is None and line["recomputed_awaiting"]["reason"] == "methodology_not_accepted"
        old = t["inputs"]["activity.total"]["recomputed"]
        path = f"{BASE}/{key}/inputs/activity.total/recomputed"
        edited = client.post(path, json={"action": "edit", "value": old["value"] * 2, "unit": old["unit"], "reason": "Second meter"})
        assert edited.status_code == 200, edited.text
        moved = client.get("/v1/engagements/ENG-1/recalculation").json()
        line_after = next(item for item in moved["calculation_lines"] if item["key"] == key)
        assert line_after["step1"]["total"]["quantity"] == pytest.approx(2 * line["step1"]["total"]["quantity"], rel=1e-9)
        assert line_after["results"]["total_co2e_t"] is None  # still waiting for Accept
        assert client.post(path, json={"action": "revert"}).status_code == 200
        back = client.get("/v1/engagements/ENG-1/recalculation").json()
        line_back = next(item for item in back["calculation_lines"] if item["key"] == key)
        assert line_back["step1"]["total"]["quantity"] == pytest.approx(line["step1"]["total"]["quantity"], rel=1e-9)


def test_a_decision_the_working_cannot_take_is_refused_up_front_with_a_code(act_as, rows: Rows,  # noqa: ANN001
                                                                             wired: FakeStore) -> None:  # noqa: F811
    """409 ``{detail, code}`` and nothing written, instead of 200 and a refusal later in the totals."""

    plant = {"facility_name": ("Facility A", None), "service_period_start": ("2025-01-01", None),
             "service_period_end": ("2025-01-31", None), "fuel_type": ("natural_gas", None)}
    wired.add_document("GAS-1", "CT-S1-FUELQTY", [{**plant, "activity_quantity": (100, "MMBtu"),
                                                   "activity_unit": ("MMBtu", None)}], org_id=str(ORG_A))
    wired.add_document("GAS-2", "CT-S1-FUELQTY", [{**plant, "activity_quantity": (1000, "scf"),
                                                   "activity_unit": ("scf", None)}], org_id=str(ORG_A))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        lines = client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
        mixed = next(ln for ln in lines if "mixed_units_or_fuels" in ln["flags"])
        trace = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{mixed['key']}/trace").json()["trace"]
        # PRO-128: each part has its own factor, and the line has none that stands for both
        own = [i for i in trace["inputs"] if i.startswith("ef.CO2#")]
        assert len(own) == 2 and "ef.CO2" not in trace["inputs"] and all(trace["inputs"][i]["decidable"] for i in own)
        refused = client.post(f"{BASE}/{mixed['key']}/inputs/ef.CO2/recomputed",
                              json={"action": "edit", "value": 50, "unit": "kg/MMBtu", "reason": "r"})
        assert refused.status_code == 404, refused.text
        key = next(ln["key"] for ln in lines if ln["counts_toward"] == "purchased_energy")
        gwp = client.post(f"{BASE}/{key}/inputs/gwp.CH4/recomputed", json={"action": "edit", "value": 30,
                                                                              "unit": "t CO2e/t", "reason": "r"})
        assert gwp.status_code == 409 and gwp.json()["code"] == "not_decidable"
        no_unit = client.post(f"{BASE}/{key}/inputs/activity.total/recomputed",
                              json={"action": "edit", "value": 5, "reason": "r"})
        assert no_unit.status_code == 422 and "enter the unit" in no_unit.json()["detail"]
    assert rows.events == [] and rows.audit == []


def test_a_post_runs_the_engine_once_off_the_event_loop_and_locks_only_to_write(  # noqa: ANN001
        act_as, rows: Rows, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from backend.app.api import recalculation as recalculation_api

    make_service = recalculation_api._service
    runs: list[int] = []  # the thread each engine run was on
    order: list[str] = []
    loop: list[int] = []  # the event loop's thread (the lock is awaited on it)

    def counted() -> Any:
        service = make_service()
        inner = service.recalculate

        def recalculate(*args: Any, **kw: Any) -> dict:
            runs.append(threading.get_ident())
            order.append("engine")
            return inner(*args, **kw)

        service.recalculate = recalculate  # type: ignore[method-assign]
        return service

    async def lock(*args: Any) -> None:
        order.append("lock")
        loop.append(threading.get_ident())

    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        unit = t["inputs"]["activity.total"]["recomputed"]["unit"]
        monkeypatch.setattr(recalculation_api, "_service", counted)
        monkeypatch.setattr(calc_line_review, "lock", lock)
        done = client.post(f"{BASE}/{key}/inputs/activity.total/recomputed",
                           json={"action": "edit", "value": 9, "unit": unit, "reason": "r"})
        assert done.status_code == 200, done.text
    assert len(runs) == 1 and order == ["engine", "lock"]  # one run, and the lock only after it
    assert runs[0] != loop[0]  # the engine ran in a worker thread, not on the event loop


def test_a_double_click_lands_twice_and_a_move_that_no_longer_fits_is_state_changed(  # noqa: ANN001
        act_as, rows: Rows, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stream another request wrote between this one's check and its write: the move is made again on the new
    state and lands when it still fits (two edits: both land, one after the other); one that no longer fits (a revert
    of a decision someone else just reverted) is 409 ``state_changed``. Never both refused."""

    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        unit = t["inputs"]["activity.total"]["recomputed"]["unit"]
        path = f"{BASE}/{key}/inputs/activity.total/recomputed"
        real_lock = calc_line_review.lock
        first_done: list[int] = []

        async def the_other_click_lands_first(*args: Any) -> None:
            if not first_done:
                first_done.append(1)
                rows.events.append({"line_key": key, "stream": "input|activity.total|recomputed", "target": "input",
                                    "target_id": "activity.total", "side": "recomputed", "seq": 1, "record": {
                                        **calc_line_review.new_record("input|activity.total|recomputed"),
                                        "decision": {"status": "edited", "value": 8.0, "unit": unit,
                                                     "by": {"name": "x"}, "at": "t"}}})
            await real_lock(*args)

        monkeypatch.setattr(calc_line_review, "lock", the_other_click_lands_first)
        second = client.post(path, json={"action": "edit", "value": 9, "unit": unit, "reason": "r"})
        assert second.status_code == 200, second.text
        assert second.json()["seq"] == 2 and second.json()["decision"]["value"] == 9
        assert [e["seq"] for e in rows.events] == [1, 2]

        async def someone_reverted_first(*args: Any) -> None:
            rows.events.append({**rows.events[-1], "seq": 3,
                                "record": calc_line_review.new_record("input|activity.total|recomputed")})
            await real_lock(*args)

        monkeypatch.setattr(calc_line_review, "lock", someone_reverted_first)
        late = client.post(path, json={"action": "revert"})
        assert late.status_code == 409 and late.json()["code"] == "state_changed", late.text
        assert "already pending" in late.json()["detail"]
    assert [e["seq"] for e in rows.events] == [1, 2, 3]


def test_a_blend_the_hub_lacks_is_counted_once_its_component_gwps_are_entered_through_the_api(  # noqa: ANN001
        act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """C4: R-448A is blocked while a component has no GWP (every HFC has one, so two are taken out here); each GWP entered (with its source) is saved even while the line still
    waits, the last one makes the line count, and what a line cannot decide is refused up front."""

    for name in ("hfc-32", "hfc-134a"):
        monkeypatch.delitem(default_emission_factor_reference()._gwp, name)
    wired.add_document("R448", "CT-S1-REFRSVC", [{
        "refrigerant_type": ("R-448A", None), "service_date": ("2025-04-01", None), "service_type": ("service", None),
        "refrigerant_added": (10, "lb"), "facility_name": ("Facility A", None)}], org_id=str(ORG_A))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        lines = client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
        key = next(ln["key"] for ln in lines if ln["counts_toward"] == "fugitive")
        trace = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]
        assert trace["state"] == "blocked" and trace["inputs"]["component_gwp.HFC-32"]["decidable"] is True
        share = client.post(f"{BASE}/{key}/inputs/share.HFC-125/recomputed",
                            json={"action": "edit", "value": 0.3, "reason": "r"})
        assert share.status_code == 409 and share.json()["code"] == "not_decidable", share.text
        zero = client.post(f"{BASE}/{key}/inputs/component_gwp.HFC-32/recomputed",
                           json={"action": "edit", "value": 0, "unit": "t CO2e/t", "reason": "SDS"})
        assert zero.status_code == 422
        for name, value in (("HFC-32", 700), ("HFC-134a", 1400)):
            saved = client.post(f"{BASE}/{key}/inputs/component_gwp.{name}/recomputed",
                                json={"action": "edit", "value": value, "unit": "t CO2e/t",
                                      "reason": "Safety data sheet, section 12"})
            assert saved.status_code == 200, saved.text
        after = client.get("/v1/engagements/ENG-1/recalculation").json()
        blend = 0.26 * 700 + 0.26 * 3170 + 0.21 * 1400
        assert after["categories"]["fugitive_refrigerants"]["total_co2e"] == pytest.approx(
            10 * 0.45359237 / 1000 * blend, rel=1e-12)
        assert not any(n["kind"] == "refrigerant_gwp" for n in after["needs_input"])
        shown = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]
        assert shown["state"] == "complete"
        assert shown["inputs"]["component_gwp.HFC-32"]["recomputed"]["decision"]["reason"] == \
            "Safety data sheet, section 12"
    assert len(rows.events) == 2


def test_two_lines_of_one_refrigerant_can_be_given_a_component_gwp_one_after_the_other(  # noqa: ANN001
        act_as, rows: Rows, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """One line's value cannot count until the other has it too, and only one line is edited at a time: the first edit
    is saved and waits (a 409 there would leave both lines unable to ever take it)."""

    facilities = [{"facilityId": "fac-a", "name": "Facility A"}, {"facilityId": "fac-b", "name": "Facility B"}]
    monkeypatch.setitem(ENGAGEMENT, "settings", {**ENGAGEMENT["settings"], "facilities": facilities})
    wired.add_document("R402", "CT-S1-REFRSVC", [{
        "refrigerant_type": ("R-402A", None), "service_date": ("2025-04-01", None), "service_type": ("service", None),
        "refrigerant_added": (1000, "lb"), "facility_name": (f["name"], None)} for f in facilities], org_id=str(ORG_A))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        lines = client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
        keys = [ln["key"] for ln in lines if ln["counts_toward"] == "fugitive"]
        assert len(keys) == 2

        def total() -> float:
            response = client.get("/v1/engagements/ENG-1/recalculation").json()
            return response["categories"]["fugitive_refrigerants"]["total_co2e"]

        t = 1000 * 0.45359237 / 1000
        for key, expected in zip(keys, (2 * t * 0.60 * 3170, 2 * t * 0.60 * 4000), strict=True):
            saved = client.post(f"{BASE}/{key}/inputs/component_gwp.HFC-125/recomputed",
                                json={"action": "edit", "value": 4000, "unit": "t CO2e/t", "reason": "SDS"})
            assert saved.status_code == 200, saved.text
            assert total() == pytest.approx(expected, rel=1e-12)
    assert len(rows.events) == 2


def test_line_history_is_empty_for_a_line_never_decided(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, _ = trace_of(client)
        got = client.get(f"{BASE}/{key}/history")
        assert got.status_code == 200 and got.json() == {"line_key": key, "history": []}


def test_line_history_lists_every_decision_newest_first_with_a_revert_chain(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        unit = t["inputs"]["activity.total"]["recomputed"]["unit"]
        path = f"{BASE}/{key}/inputs/activity.total/recomputed"
        choice = t["choices"][0]
        assert client.post(path, json={"action": "edit", "value": 5, "unit": unit, "reason": "typo"}).status_code == 200
        assert client.post(path, json={"action": "edit", "value": 6, "unit": unit, "reason": "again"}).status_code == 200
        assert client.post(path, json={"action": "revert"}).status_code == 200  # back to 5
        assert client.post(path, json={"action": "revert"}).status_code == 200  # nothing detected here: back to pending
        assert client.post(f"{BASE}/{key}/choices/{choice['id']}",
                           json={"action": "choose", "option_id": choice["chosen"]}).status_code == 200
        history = client.get(f"{BASE}/{key}/history").json()["history"]
    assert history[0]["target"] == "choice" and history[0]["new_value"] == choice["chosen"]
    chain = [h for h in history if h["target"] == "input"]  # newest first
    assert [h["seq"] for h in chain] == [4, 3, 2, 1]
    assert [h["action"] for h in chain] == ["revert", "revert", "edit", "edit"]
    assert [(h["old_value"], h["new_value"]) for h in chain] == [(5, None), (6, 5), (5, 6), (None, 5)]
    assert [h["new_status"] for h in chain] == ["pending", "edited", "edited", "edited"]
    assert [h.get("restored") for h in chain] == ["empty", "previous", None, None]
    assert chain[3]["old_status"] is None and chain[3]["reason"] == "typo" and chain[2]["reason"] == "again"
    assert all(h["by"] == "org_member.aaaaaaaa@example.com" and h["at"] for h in history)
    assert all(h["side"] == "recomputed" and h["id"] == "activity.total" for h in chain)


def test_line_history_is_that_lines_only_and_is_not_cut_at_fifty(act_as, rows: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        key, t = trace_of(client)
        unit = t["inputs"]["activity.total"]["recomputed"]["unit"]
        path = f"{BASE}/{key}/inputs/activity.total/recomputed"
        for n in range(1, 56):
            assert client.post(path, json={"action": "edit", "value": n, "unit": unit, "reason": "r"}).status_code == 200
        rows.events.append({"line_key": "s1:other:line", "stream": "choice|method|", "target": "choice",
                            "target_id": "method", "side": None, "seq": 1,
                            "record": {"decision": {"status": "edited", "value": "x"}, "history": []}})
        history = client.get(f"{BASE}/{key}/history").json()["history"]
    assert len(history) == 55 and history[0]["new_value"] == 55 and history[-1]["new_value"] == 1


def test_line_history_roles_orgs_and_malformed_keys(act_as, rows: Rows) -> None:  # noqa: ANN001
    with TestClient(app) as client:
        act_as("org_member", ORG_A)
        assert client.get(f"{BASE}/has space/history").status_code == 422
        act_as("provider_admin")  # support reads
        assert client.get(f"{BASE}/x/history").status_code == 200
        act_as("org_member", ORG_B)  # another org's engagement: 404, rows never read
        assert client.get(f"{BASE}/x/history").status_code == 404
        assert client.get(f"{BASE}/has space/history").status_code == 404
        act_as(None)
        assert client.get(f"{BASE}/x/history").status_code == 401


def _event(stream: str, target: str, seq: int, decision: dict[str, Any] | None, history: list[dict[str, Any]]) -> dict[str, Any]:
    return {"line_key": "L", "stream": stream, "target": target, "target_id": stream.split("|")[1], "side": target if target == "company" else None,
            "seq": seq, "record": {"decision": decision, "history": history}}


def test_history_lists_company_values_once_even_when_a_locate_rerun_copies_the_row() -> None:
    by = {"name": "Dana", "login": "d@x"}
    edit = {"at": "2026-12-16T10:00:00.000Z", "by": by, "action": "edit", "to": 5}
    decision = {"status": "edited", "value": 5, "unit": "therm", "by": by, "at": edit["at"]}
    events = [
        _event("company|activity.total|", "company", 1, decision, [edit]),
        _event("company|activity.total|", "company", 2, decision, [edit]),  # a rerun copied seq 1
    ]
    [entry] = calc_line_review.line_history(events)
    assert entry["target"] == "company" and entry["seq"] == 1 and entry["old_value"] is None and entry["new_value"] == 5


def test_history_shows_a_rejection_with_no_new_value_and_its_reason() -> None:
    by = {"name": "Dana", "login": "d@x"}
    reject = {"at": "2026-12-16T11:00:00.000Z", "by": by, "action": "reject"}
    decision = {"status": "rejected", "value": None, "reason": "Not our bill", "by": by, "at": reject["at"]}
    [entry] = calc_line_review.line_history([_event("input|a|company", "input", 1, decision, [reject])])
    assert (entry["action"], entry["new_status"], entry["new_value"], entry["reason"]) == ("reject", "rejected", None, "Not our bill")
    assert entry["old_status"] is None and entry["by"] == "Dana"


def test_a_step1_records_operator_is_switched_audited_and_reverted_through_the_route(
        act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    """PRO-112: ``inputs/activity.total/<record>/operator``: a reason is required, only + or −, the total follows and a
    revert goes back to the record's own sign. The audit event says what moved, never the reason."""

    from backend.tests.services.test_calculation_lines import _gas as gas_record

    wired.add_document("GAS-1", "CT-S1-FUELQTY", [gas_record(1000, "2025-01-01", "2025-01-31", plant="Facility A")],
                       org_id=str(ORG_A))
    wired.add_document("GAS-2", "CT-S1-FUELQTY", [gas_record(200, "2025-02-01", "2025-02-28", plant="Facility A")],
                       org_id=str(ORG_A))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        lines = client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
        key = next(ln["key"] for ln in lines if ":stationary:" in ln["key"])
        t = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]
        item = t["inputs"]["activity.total"]
        row = item["rows"][1]["id"]
        path = f"{BASE}/{key}/inputs/activity.total/{row}/operator"
        assert [r["operator"] for r in item["rows"]] == ["+", "+"]
        no_reason = client.post(path, json={"action": "edit", "value": "−"})
        assert no_reason.status_code == 422 and "reason is required" in no_reason.json()["detail"]
        assert client.post(path, json={"action": "edit", "value": "×", "reason": "x"}).status_code == 422
        assert client.post(path, json={"action": "accept"}).status_code == 422
        assert rows.events == []
        done = client.post(path, json={"action": "edit", "value": "-", "reason": "It is a credit memo"})
        assert done.status_code == 200, done.text
        assert done.json()["side"] == "operator" and done.json()["decision"]["value"] == "−"
        assert done.json()["decision"]["by"] and done.json()["decision"]["at"]
        shown = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]
        record = shown["inputs"]["activity.total"]["rows"][1]
        assert record["operator"] == "−" and record["operator_decision"]["reason"] == "It is a credit memo"
        reverted = client.post(path, json={"action": "revert"})
        assert reverted.status_code == 200 and reverted.json()["decision"]["status"] == "pending"
        again = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]
        assert [r["operator"] for r in again["inputs"]["activity.total"]["rows"]] == ["+", "+"]
        assert again["result"]["recomputed"] == t["result"]["recomputed"]
        assert shown["inputs"]["activity.total"]["recomputed"]["value"] < item["recomputed"]["value"]  # 1,000 − 200
        history = client.get(f"/v1/engagements/ENG-1/calculation-lines/{key}/history").json()["history"]
        assert [h["action"] for h in history if h["side"] == "operator"] == ["revert", "edit"]
    assert [(a["metadata"]["side"], a["metadata"]["action"]) for a in rows.audit] == [("operator", "edit"),
                                                                                       ("operator", "revert")]
    assert "credit memo" not in repr(rows.audit)


def test_a_record_edited_while_switched_goes_back_to_its_own_sign_when_the_switch_is_reverted(
        act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    """PRO-112: switch to −, edit the value (typed with the sign the row shows), revert the switch: a + record again."""

    from backend.tests.services.test_calculation_lines import _gas as gas_record

    for doc, amount, start, end in (("GAS-1", 1000, "2025-01-01", "2025-01-31"), ("GAS-2", 200, "2025-02-01", "2025-02-28")):
        wired.add_document(doc, "CT-S1-FUELQTY", [gas_record(amount, start, end, plant="Facility A")], org_id=str(ORG_A))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        lines = client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
        key = next(ln["key"] for ln in lines if ":stationary:" in ln["key"])

        def step1() -> tuple[list[str], float]:
            item = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]["inputs"]["activity.total"]
            return [r["operator"] for r in item["rows"]], item["recomputed"]["value"]

        row = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]["inputs"]["activity.total"]["rows"][1]["id"]
        path = f"{BASE}/{key}/inputs/activity.total/{row}"
        assert client.post(f"{path}/operator", json={"action": "edit", "value": "−", "reason": "A credit memo"}).status_code == 200
        edited = {"action": "edit", "value": -180, "unit": "MMBtu", "reason": "Read again"}
        preview = client.post(f"/v1/engagements/ENG-1/recalculation/lines/{key}/preview", json={"changes": [
            {"target": "input", "id": f"activity.total/{row}", "side": "recomputed", **edited}]})
        assert preview.status_code == 200, preview.text
        assert client.post(f"{path}/recomputed", json=edited).status_code == 200
        assert step1() == (["+", "−"], 820)
        assert client.post(f"{path}/operator", json={"action": "revert"}).status_code == 200
        assert step1() == (["+", "+"], 1180)


def test_a_line_with_one_record_is_marked_a_credit_and_set_back_through_the_route(
        act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    """The line nets below 0, so it counts nowhere; its working is still served, so the reviewer can undo it."""

    from backend.tests.services.test_calculation_lines import _gas as gas_record

    wired.add_document("GAS-1", "CT-S1-FUELQTY", [gas_record(1000, "2025-01-01", "2025-01-31", plant="Facility A")],
                       org_id=str(ORG_A))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        lines = client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
        key = next(ln["key"] for ln in lines if ":stationary:" in ln["key"])
        trace_path = f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace"
        before = client.get(trace_path).json()["trace"]
        row = before["inputs"]["activity.total"]["rows"][0]["id"]
        path = f"{BASE}/{key}/inputs/activity.total/{row}/operator"
        assert client.post(path, json={"action": "edit", "value": "−", "reason": "A credit memo"}).status_code == 200
        shown = client.get(trace_path).json()["trace"]
        assert shown["inputs"]["activity.total"]["recomputed"]["value"] == \
            -before["inputs"]["activity.total"]["recomputed"]["value"]
        assert shown["result"]["recomputed"] == pytest.approx(-before["result"]["recomputed"], rel=1e-12)
        assert shown["inputs"]["activity.total"]["rows"][0]["operator_decision"]["reason"] == "A credit memo"
        assert client.post(path, json={"action": "revert"}).status_code == 200
        assert client.get(trace_path).json()["trace"]["result"] == before["result"]


def test_a_gwp_and_the_share_are_changed_on_a_stationary_line_through_the_route(
        act_as, rows: Rows, wired: FakeStore) -> None:  # noqa: ANN001, F811
    """PRO-114: "All fields stay editable, so the user can change a GWP value on a line"."""

    from backend.tests.services.test_calculation_lines import _gas as gas_record

    wired.add_document("GAS-1", "CT-S1-FUELQTY", [gas_record(1000, "2025-01-01", "2025-01-31", plant="Facility A")],
                       org_id=str(ORG_A))
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        lines = client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
        key = next(ln["key"] for ln in lines if ":stationary:" in ln["key"])
        trace_path = f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace"
        inputs = client.get(trace_path).json()["trace"]["inputs"]
        for input_id, value in (("gwp.CH4", 25), ("share", 40)):
            done = client.post(f"{BASE}/{key}/inputs/{input_id}/recomputed", json={
                "action": "edit", "value": value, "unit": inputs[input_id]["recomputed"]["unit"],
                "reason": "Per the methodology memo"})
            assert done.status_code == 200, done.text
        after = client.get("/v1/engagements/ENG-1/recalculation").json()
        line = next(ln for ln in after["calculation_lines"] if ln["key"] == key)
        mass = line["results"]["mass_t"]
        assert line["consolidated_share_pct"] == 40
        assert line["results"]["gas_co2e_t"]["CH4"] == pytest.approx(mass["CH4"] * 25, rel=1e-12)
        assert after["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(
            line["results"]["sum_co2e_t"] * 0.4, rel=1e-12)
