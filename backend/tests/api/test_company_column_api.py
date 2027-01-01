"""The company column through the app (BE-11c/BE-11m): locate, the values list, the reviewer's moves with the cell
check, the line's trace, roles and the audit trail. The engine runs for real on a fake store with one natural gas bill
at the Kansas City Plant; the workbook is a small invented one; the decision rows live in a list that behaves like
the add-only table. The recomputed side must not move: the trace's numbers are the same before and after."""

from __future__ import annotations

import re
import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from backend.app.api import company_column as company_api
from backend.app.api import calculation_line_review as review_api
from backend.app.api import recalculation as recalculation_api
from backend.app.main import app
from backend.tests.api.conftest import ORG_A, ORG_B
from backend.tests.api.test_calculation_line_review import Rows, rows  # noqa: F401 - the fixture
from backend.tests.api.test_recalculation import ENGAGEMENT, wired  # noqa: F401 - the fixture
from backend.tests.services.test_calculation_lines import GAS_KC, KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore


def without_ids(audit_rows: object) -> str:
    """The rows as text without their random ids, which can hold any digits."""
    return re.sub(r"[0-9a-f]{8}-?(?:[0-9a-f]{4}-?){3}[0-9a-f]{12}", "", repr(audit_rows))

BASE = "/v1/engagements/ENG-1/company-workbook"
SCHEMA = json.loads((Path(__file__).parents[3] / "contracts" / "calculation_trace.schema.json").read_text())
WITH_FACILITIES = {**ENGAGEMENT, "status": "active",
                   "settings": {**ENGAGEMENT["settings"], "facilities": [KC, STL]}}


def workbook(path: Path) -> Path:
    """An invented company workbook: the plant's natural gas on one row, a GWP table below."""

    book = Workbook()
    sheet = book.active
    sheet.title = "Calc"
    for row in (["Site", "Fuel", "Annual quantity", "Unit", "CO2e (mt, equity share)"],
                ["Kansas City Plant", "Natural gas", 1000, "MMBtu", 53.2],
                [], ["GWP (AR6)"], ["CO2", 1], ["CH4", 29.8], ["N2O", 273]):
        sheet.append(row)
    book.save(path)
    return path


@pytest.fixture
def company(monkeypatch: pytest.MonkeyPatch, wired: FakeStore, rows: Rows, tmp_path: Path) -> Rows:  # noqa: F811
    wired.add_document("G1", "CT-S1-FUELQTY", [_gas(1000, start="2025-01-01", end="2025-01-31")], org_id=str(ORG_A))
    path = workbook(tmp_path / "company.xlsx")

    async def visible(db: Any, engagement_id: str, user: Any) -> dict[str, Any]:
        if engagement_id != "ENG-1" or (not user.is_provider and user.org_id != ORG_A):
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail="Engagement not found.")
        return WITH_FACILITIES

    def stored(document_id: str, user: Any) -> tuple[dict[str, Any], Path]:
        return ({"document_id": document_id, "engagement_id": "ENG-1", "file_name": "company.xlsx",
                 "mime_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}, path)

    from backend.app.api import engagements as engagements_api

    async def open_engagement() -> dict[str, Any]:
        return WITH_FACILITIES

    app.dependency_overrides[engagements_api.require_open_engagement] = open_engagement
    monkeypatch.setattr(recalculation_api, "_visible", visible)
    monkeypatch.setattr(review_api, "_visible", visible)
    monkeypatch.setattr(company_api, "_visible", visible)
    monkeypatch.setattr(company_api.documents_api, "_stored_file", stored)
    monkeypatch.setattr(company_api, "write_audit_event", rows.audit_event)
    return rows


def numbers(trace: dict[str, Any]) -> Any:
    """Every recomputed number of a trace: the result, each input's recomputed value, each block's working. Without
    ``difference``/``differs``: those compare with the company side, which an accepted workbook value now feeds."""

    def bare(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: bare(v) for k, v in value.items() if k not in ("difference", "differs")}
        return [bare(v) for v in value] if isinstance(value, list) else value

    blocks = [(b["id"], bare(b.get("recomputed"))) for s in trace["steps"] for b in s["blocks"]]
    inputs = {k: (v.get("recomputed") or {}).get("value") for k, v in trace["inputs"].items()}
    return trace["result"]["recomputed"], inputs, blocks


def test_locate_review_and_the_trace(act_as, company: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        before = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{GAS_KC}/trace").json()["trace"]
        lines_before = {ln["key"]: ln for ln in client.get("/v1/engagements/ENG-1/recalculation").json()[
            "calculation_lines"]}
        assert {v["status"] for v in before["company_values"]} == {"not_searched"}

        located = client.post(f"{BASE}/locate", json={"document_id": "WB-1"})
        assert located.status_code == 200, located.text
        body = located.json()
        line = next(ln for ln in body["lines"] if ln["line_key"] == GAS_KC)
        assert {"identity", "activity.total", "total"} <= set(line["found"]) and "mass.CO2" in line["not_found"]
        assert {"gwp.CO2", "gwp.CH4", "gwp.N2O"} <= set(body["engagement"]["found"]) and body["ai"] == "off"
        written = len(company.events)
        assert client.post(f"{BASE}/locate", json={"document_id": "WB-1"}).status_code == 200
        assert len(company.events) == written  # the same workbook found the same: nothing new written

        listed = client.get(BASE).json()
        total = next(v for v in listed["lines"][GAS_KC] if v["id"] == "activity.total")
        assert total["status"] == "suggested" and total["suggestion"]["source"]["cell"] == "C2"
        assert listed["document_id"] == "WB-1"

        accepted = client.post(f"{BASE}/values/activity.total", json={"line_key": GAS_KC, "action": "accept"})
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["decision"]["cell"] == "C2" and accepted.json()["decision"]["kind"] == "workbook_cell"
        wrong = client.post(f"{BASE}/values/total", json={"line_key": GAS_KC, "action": "edit", "value": 99,
                                                          "document_id": "WB-1", "sheet": "Calc", "cell": "E2"})
        assert wrong.status_code == 422 and "holds" in wrong.json()["detail"]
        gwp = client.post(f"{BASE}/values/gwp.CH4", json={"action": "accept"})  # engagement-wide: no line key
        assert gwp.status_code == 200 and gwp.json()["line_key"] is None

        after = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{GAS_KC}/trace").json()["trace"]
        shown = {v["id"]: v for v in after["company_values"]}
        assert shown["activity.total"]["status"] == "accepted" and shown["activity.total"]["value"] == 1000.0
        # the bill's 1,000 MMBtu against the company's 1,000 MMBtu: no difference
        assert shown["activity.total"]["comparison"]["difference"] == 0.0
        assert shown["activity.total"]["comparison"]["status"] == "within_tolerance"
        assert shown["gwp.CH4"]["status"] == "accepted" and shown["gwp.CH4"]["level"] == "engagement"
        assert shown["mass.CO2"]["status"] == "not_found"
        assert numbers(after) == numbers(before)  # the recomputed side did not move
        lines_now = {ln["key"]: ln for ln in client.get("/v1/engagements/ENG-1/recalculation").json()[
            "calculation_lines"]}
        assert lines_now[GAS_KC]["results"]["total_co2e_t"] == lines_before[GAS_KC]["results"]["total_co2e_t"]
        assert lines_now[GAS_KC]["step1"] == lines_before[GAS_KC]["step1"]
        assert lines_now[GAS_KC]["company_source"] == "workbook"
        jsonschema.Draft202012Validator(SCHEMA).validate(after)
        decisions = client.get("/v1/engagements/ENG-1/calculation-lines/decisions").json()
        assert decisions == {"decisions": [], "orphaned_decisions": []}  # company rows are never line decisions

    assert [a["event_type"] for a in company.audit] == [
        "company_workbook_located", "company_workbook_located", "company_value_decision", "company_value_decision"]
    assert company.audit[1]["metadata"]["written"] == 0
    blob = without_ids(company.audit)
    assert "1000" not in blob and "Kansas City" not in blob  # never a value or a cell's text


def test_the_inventory_workbooks_are_named_and_no_other_spreadsheet(  # noqa: ANN001
        act_as, company: Rows, monkeypatch: pytest.MonkeyPatch) -> None:
    """C8: Read workbook starts on the engagement's inventory workbook, not on a refrigerant log."""

    act_as("org_member", ORG_A)
    runs: dict[str, dict[str, Any]] = {"LOG": {"canonical_type_id": "CT-S1-REFRIG-LOG"}, "NEW": {}}
    monkeypatch.setattr(company_api.documents_api, "latest_pipeline_runs", lambda engagement_id: runs)
    with TestClient(app) as client:
        assert client.get(BASE).json()["inventory_workbooks"] == []
        runs["WB-1"] = {"canonical_type_id": "CT-GHG-WORKBOOK"}
        assert client.get(BASE).json()["inventory_workbooks"] == ["WB-1"]


def test_refusals(act_as, company: Rows) -> None:  # noqa: ANN001
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        assert client.post(f"{BASE}/values/activity.total", json={"line_key": GAS_KC, "action": "accept"}
                           ).status_code == 409  # never located
        client.post(f"{BASE}/locate", json={"document_id": "WB-1"})
        assert client.post(f"{BASE}/values/no.such.value", json={"line_key": GAS_KC, "action": "accept"}
                           ).status_code == 404
        assert client.post(f"{BASE}/values/activity.total", json={"line_key": "bad key!", "action": "accept"}
                           ).status_code == 422
        assert client.post(f"{BASE}/values/mass.CO2", json={"line_key": GAS_KC, "action": "accept"}
                           ).status_code == 409  # nothing was found to accept
        assert client.post(f"{BASE}/values/activity.total", json={"line_key": GAS_KC, "action": "accept",
                                                                  "surprise": 1}).status_code == 422
        once = client.post(f"{BASE}/values/activity.total", json={"line_key": GAS_KC, "action": "accept"})
        assert once.status_code == 200
        assert client.post(f"{BASE}/values/activity.total", json={"line_key": GAS_KC, "action": "accept"}
                           ).status_code == 409  # already accepted
    act_as("org_member", ORG_B)
    with TestClient(app) as client:
        assert client.get(BASE).status_code == 404
    act_as("client_user", ORG_A)
    with TestClient(app) as client:
        assert client.post(f"{BASE}/locate", json={"document_id": "WB-1"}).status_code in (403, 404)


def test_a_locked_stationary_category_takes_no_locate_and_no_category_total(act_as, company: Rows) -> None:  # noqa: ANN001
    from backend.app.api import engagements as engagements_api

    locked = {**WITH_FACILITIES, "settings": {**WITH_FACILITIES["settings"], "enabledCategories": ["mobile"]}}

    async def open_locked() -> dict[str, Any]:
        return locked

    app.dependency_overrides[engagements_api.require_open_engagement] = open_locked
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        refused = client.post(f"{BASE}/locate", json={"document_id": "WB-1"})
        assert refused.status_code == 409 and "category_locked" in refused.text
        total = client.post(f"{BASE}/values/category.stationary.co2e", json={"action": "accept"})
        assert total.status_code == 409 and "category_locked" in total.text
    assert company.events == []


# --- a workbook that is withdrawn, a duplicate or replaced (review of 13371137, 3C) -------------------------------------
@pytest.mark.parametrize(("decisions", "why"), [
    ({"WB-1": {"disposition": "withdrawn"}}, "withdrawn"),
    ({"WB-1": {"relationships": [{"kind": "duplicate", "otherDocumentId": "WB-0"}]}}, "duplicate"),
    ({"WB-2": {"relationships": [{"kind": "supersedes", "otherDocumentId": "WB-1"}]}}, "superseded"),
])
def test_a_workbook_set_aside_gives_nothing_more_and_what_was_accepted_stays(  # noqa: ANN001
        act_as, company: Rows, monkeypatch: pytest.MonkeyPatch, decisions: dict[str, Any], why: str) -> None:
    from backend.app.api import evidence_tree
    from backend.app.services import evidence_cache

    act_as("org_member", ORG_A)
    aside: dict[str, Any] = {}

    async def document_decisions(db: Any, engagement: dict[str, Any]) -> dict[str, Any]:
        return dict(aside)

    monkeypatch.setattr(evidence_tree, "document_decisions", document_decisions)
    trace_url = f"/v1/engagements/ENG-1/recalculation/lines/{GAS_KC}/trace"

    def seen(client: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
        evidence_cache.RECALCULATION.clear()
        trace = client.get(trace_url).json()["trace"]
        jsonschema.validate(trace, SCHEMA)
        return trace, {v["id"]: v for v in trace["company_values"]}

    with TestClient(app) as client:
        client.post(f"{BASE}/locate", json={"document_id": "WB-1"})
        client.post(f"{BASE}/values/activity.total", json={"line_key": GAS_KC, "action": "accept"})
        before, values = seen(client)
        assert values["total"]["status"] == "suggested" and before["result"]["company"] == pytest.approx(53.2)
        assert "set_aside" not in values["activity.total"]["source"]
        aside.update(decisions)
        after, values = seen(client)
        assert values["total"]["status"] == "not_searched" and "suggestion" not in values["total"]
        assert values["gwp.CH4"]["status"] == "not_searched"  # the engagement-wide ones too
        assert after["result"]["company"] is None
        kept = values["activity.total"]
        assert (kept["status"], kept["value"]) == ("accepted", 1000.0)
        assert (kept["source"]["set_aside"], kept["source"]["file_name"]) == (why, "company.xlsx")
        line = next(ln for ln in client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
                    if ln["key"] == GAS_KC)
        assert line["company_source"] == "workbook"
        everywhere = client.get(BASE).json()["lines"][GAS_KC]
        assert next(v for v in everywhere if v["id"] == "total")["status"] == "not_searched"
        # nothing more is taken from it; what stands can still be taken back or typed over
        assert client.post(f"{BASE}/locate", json={"document_id": "WB-1"}).status_code == 409
        assert client.post(f"{BASE}/values/total", json={"line_key": GAS_KC, "action": "accept"}).status_code == 409
        linked = {"line_key": GAS_KC, "action": "edit", "value": 53.2, "document_id": "WB-1", "sheet": "Calc", "cell": "E2"}
        assert client.post(f"{BASE}/values/total", json=linked).status_code == 409
        typed = client.post(f"{BASE}/values/total", json={"line_key": GAS_KC, "action": "edit", "value": 50, "unit": "t CO2e"})
        assert typed.status_code == 200, typed.text
        assert seen(client)[1]["total"]["value"] == 50
        aside.clear()  # restored: it counts again
        assert "set_aside" not in seen(client)[1]["activity.total"]["source"]


@pytest.mark.parametrize("printed, unit", [(91000, "Btu/gal"), (0.18, "MMBtu/gal")])
def test_accepting_the_workbooks_heat_content_moves_the_line_and_nothing_else_does(  # noqa: ANN001
        act_as, company: Rows, wired: FakeStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, printed: float,  # noqa: F811
        unit: str) -> None:
    """Review of 13371137, 1B and 3B, through the routes: propane, 385 gal."""

    from backend.app.api import evidence_tree
    from backend.app.services import evidence_cache

    aside: dict[str, Any] = {}

    async def document_decisions(db: Any, engagement: dict[str, Any]) -> dict[str, Any]:
        return dict(aside)

    monkeypatch.setattr(evidence_tree, "document_decisions", document_decisions)
    key = "s1:stationary:propane:fac-kc01"
    wired.add_document("P1", "CT-S1-FUELQTY", [{
        **_gas(385, fuel="propane", start="2025-01-01", end="2025-01-31"), "activity_quantity": (385, "gal"),
        "activity_unit": ("gal", None)}], org_id=str(ORG_A))
    book = Workbook()
    for row in (["Site", "Fuel", "Annual quantity", "Unit", f"Heat content ({unit})", "CO2 EF (kg/MMBtu)",
                 "CH4 EF (kg/MMBtu)", "N2O EF (kg/MMBtu)"],
                ["Kansas City Plant", "Propane", 385, "gal", printed, 62.87, 0.003, 0.0006]):
        book.active.append(row)
    book.save(tmp_path / "company.xlsx")
    act_as("org_member", ORG_A)

    def line(client: TestClient) -> dict[str, Any]:
        evidence_cache.RECALCULATION.clear()
        lines = client.get("/v1/engagements/ENG-1/recalculation").json()["calculation_lines"]
        return next(ln for ln in lines if ln["key"] == key)["results"]

    def trace(client: TestClient) -> dict[str, Any]:
        found = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]
        jsonschema.validate(found, SCHEMA)
        return found

    def move(client: TestClient, action: str, **more: Any) -> None:
        done = client.post(f"{BASE}/values/hhv.1", json={"line_key": key, "action": action, **more})
        assert done.status_code == 200, done.text

    with TestClient(app) as client:
        plain = line(client)
        assert client.post(f"{BASE}/locate", json={"document_id": "WB-1"}).status_code == 200
        assert line(client) == plain  # read, not accepted: nothing moves, the typo's 0.18 included
        offered = {c["id"]: c for c in trace(client)["choices"]}["equation:CO2"]
        assert (offered["chosen"], offered["company"], offered["company_awaits"]) == ("eq_1", "eq_2", "hhv.1")
        value = next(v for v in trace(client)["company_values"] if v["id"] == "hhv.1")["suggestion"]
        assert (value["value"], value["unit"]) == (printed, unit)
        move(client, "accept")
        mmbtu = 0.091 if unit == "Btu/gal" else 0.18
        assert line(client)["mass_t"]["CO2"] == pytest.approx(385 * mmbtu * 62.87 / 1e3, rel=1e-12)
        taken = {c["id"]: c for c in trace(client)["choices"]}["equation:CO2"]
        assert (taken["chosen"], taken["chosen_by"]) == ("eq_2", "company") and "company_awaits" not in taken
        aside["WB-1"] = {"disposition": "withdrawn"}
        assert line(client) == plain  # its workbook was withdrawn
        aside.clear()
        move(client, "revert")
        assert line(client) == plain
        move(client, "reject", reason="Not the plant's")
        assert line(client) == plain and "company_awaits" not in {c["id"]: c for c in trace(client)["choices"]}["equation:CO2"]
