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
