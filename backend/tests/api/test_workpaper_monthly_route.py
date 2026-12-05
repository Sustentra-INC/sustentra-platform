"""DB-11 through the export route: a real download carries the Monthly sheet, with each month's quantity as the
schedule works it, not rounded. Fictional data; no database (the stores are in memory)."""

from __future__ import annotations

import io
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.app.api import recalculation as recalculation_api
from backend.app.main import app
from backend.app.services import calculation_lines as cl
from backend.app.services.workpaper_copy_store import InMemoryWorkpaperCopyStore
from backend.tests.api.conftest import ORG_A
from backend.tests.api.test_evidence_tree import ENGAGEMENT, wired  # noqa: F401 - the shared fixture
from backend.tests.services.test_calculation_lines import GAS_KC
from backend.tests.services.test_engagement_recalculation_service import FakeStore

URL = "/v1/engagements/ENG-1/export"


@pytest.fixture
def exporting(monkeypatch: pytest.MonkeyPatch, wired: FakeStore) -> FakeStore:  # noqa: F811
    async def visible(db, engagement_id, user):  # noqa: ANN001, ANN202
        return ENGAGEMENT

    async def no_audit(*args: Any, **kwargs: Any) -> None:
        return None

    async def no_notes(db, engagement_id, line_key):  # noqa: ANN001, ANN202
        return {}

    async def no_line_decisions(db, engagement_id, line_key=None, *, company=False):  # noqa: ANN001, ANN202
        return []

    async def no_items(db, engagement_id, kind=None):  # noqa: ANN001, ANN202
        return []

    memory = InMemoryWorkpaperCopyStore()
    monkeypatch.setattr(recalculation_api, "_visible", visible)
    monkeypatch.setattr(recalculation_api, "write_audit_event", no_audit)
    monkeypatch.setattr(recalculation_api, "copy_store", lambda db: memory)
    monkeypatch.setattr(recalculation_api.comment_service, "box_note_counts", no_notes)
    monkeypatch.setattr(recalculation_api.calc_line_review, "current", no_line_decisions)
    monkeypatch.setattr(recalculation_api.workpaper_item_service, "list_items", no_items)
    return wired


def test_a_real_download_has_the_monthly_sheet_with_the_bill_split_by_days(act_as, exporting: FakeStore) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        response = client.get(URL)
    assert response.status_code == 200
    sheet = load_workbook(io.BytesIO(response.content))["Monthly"]
    rows = {(r[1].value, r[2].value): [c.value for c in r] for r in sheet.iter_rows(min_row=3)}
    line = "Natural Gas, Kansas City Plant"
    assert len(rows) == 3  # January to March, the engagement's period
    # the reviewed bill is 310 MMBtu for 16 Jan to 15 Feb, 31 days: 16 days in January, 15 in February
    jan, feb, mar = rows[(line, "2025-01")], rows[(line, "2025-02")], rows[(line, "2025-03")]
    assert jan[3] == pytest.approx(310 * 16 / 31, rel=1e-12) and jan[3] == pytest.approx(160, rel=1e-12)
    assert feb[3] == pytest.approx(310 * 15 / 31, rel=1e-12) and feb[3] == pytest.approx(150, rel=1e-12)
    assert (jan[4], jan[5], feb[5], mar[5], mar[3]) == ("MMBtu", "Counted in part", "Counted in part",
                                                       "No document", None)


def test_the_export_does_not_change_the_schedule_the_evidence_screen_shows(act_as, exporting: FakeStore) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        client.get(URL)
        coverage = client.get(f"/v1/engagements/ENG-1/calculation-lines/{GAS_KC}/schedule").json()["coverage"]
    assert coverage[0]["quantity"] == 160.0  # still rounded to 4 places, as the contract says


def test_a_schedule_that_cannot_be_read_says_so_on_the_monthly_sheet_and_still_downloads(
        act_as, exporting: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from backend.app.api import evidence_tree

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(evidence_tree, "monthly_for_export", broken)
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        response = client.get(URL)
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content))
    assert book["Monthly"]["A1"].value == ("Monthly breakdown could not be produced for this export. "
                                           "Totals on the other sheets are unaffected.")
    assert book["Monthly"].max_row == 2  # the note and the header, no rows
    assert "Final outputs" in book.sheetnames and "Sources" in book.sheetnames


def test_the_exact_coverage_is_not_rounded_to_four_places_and_the_default_still_is() -> None:
    # 1 gal over 31 Jan to 2 Feb (3 days): 1 day in January, 2 in February
    bill = [cl.Covered(date(2025, 1, 31), date(2025, 2, 2), 1.0, "gal", True, "d1")]
    period = (date(2025, 1, 1), date(2025, 2, 28))
    rounded = {m["month"]: m["quantity"] for m in cl.month_coverage(period, bill)}
    exact = {m["month"]: m["quantity"] for m in cl.month_coverage(period, bill, exact=True)}
    assert rounded == {"2025-01": 0.3333, "2025-02": 0.6667}
    assert exact["2025-01"] == pytest.approx(1 / 3, rel=1e-12) and exact["2025-02"] == pytest.approx(2 / 3, rel=1e-12)
    assert exact["2025-01"] != 0.3333 and exact["2025-01"] + exact["2025-02"] == pytest.approx(1.0, rel=1e-12)
