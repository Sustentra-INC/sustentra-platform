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

    class _Db:  # no database here: only the savepoint the export takes around the schedule reads
        def begin_nested(self) -> Any:
            return _Nested()

    class _Nested:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *exc: Any) -> bool:
            return False

    async def fake_db() -> Any:
        yield _Db()

    from backend.app.core.db import get_db_session

    app.dependency_overrides[get_db_session] = fake_db
    memory = InMemoryWorkpaperCopyStore()
    monkeypatch.setattr(recalculation_api, "_visible", visible)
    monkeypatch.setattr(recalculation_api, "write_audit_event", no_audit)
    monkeypatch.setattr(recalculation_api, "copy_store", lambda db: memory)
    monkeypatch.setattr(recalculation_api.comment_service, "box_note_counts", no_notes)
    monkeypatch.setattr(recalculation_api.calc_line_review, "current", no_line_decisions)
    monkeypatch.setattr(recalculation_api.workpaper_item_service, "list_items", no_items)

    async def no_replies(db, engagement_id):  # noqa: ANN001, ANN202 - the export's request statuses
        return {}

    monkeypatch.setattr(recalculation_api.request_reply_service, "activity", no_replies)
    return wired


def test_a_real_download_has_the_monthly_sheet_with_the_bill_split_by_days(act_as, exporting: FakeStore) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        response = client.get(URL)
    assert response.status_code == 200
    sheet = load_workbook(io.BytesIO(response.content))["Monthly"]
    rows = {(r[1].value, r[2].value): [c.value for c in r] for r in sheet.iter_rows(min_row=3)}
    line = "Natural gas, Kansas City Plant"
    assert len(rows) == 6  # January to March, the engagement's period, then the three rows that tie to the total
    assert rows[(line, "Line total (activity, before ownership share)")][3] == pytest.approx(310, rel=1e-12)  # the one bill
    # the reviewed bill is 310 MMBtu for 16 Jan to 15 Feb, 31 days: 16 days in January, 15 in February
    jan, feb, mar = rows[(line, "2025-01")], rows[(line, "2025-02")], rows[(line, "2025-03")]
    assert jan[3] == pytest.approx(310 * 16 / 31, rel=1e-12) and jan[3] == pytest.approx(160, rel=1e-12)
    assert feb[3] == pytest.approx(310 * 15 / 31, rel=1e-12) and feb[3] == pytest.approx(150, rel=1e-12)
    assert (jan[4], jan[5], feb[5], mar[5], mar[3]) == ("MMBtu", "Counted in part", "Counted in part",
                                                       "No document", None)


def _add_reviewed(store: FakeStore, name: str, quantity: float, start: str | None, end: str | None) -> None:
    from backend.tests.services.test_calculation_lines import _gas

    store.add_document(name, "CT-S1-FUELQTY", [_gas(quantity, start, end)], org_id=str(ORG_A))
    store.reviews[name] = [{**r, "reviewer_id": "ana@example.com", "reviewed_at": "2025-04-02T10:00:00Z"}
                           for r in store.reviews[name]]


def test_the_export_does_not_change_the_schedule_the_evidence_screen_shows(act_as, exporting: FakeStore) -> None:
    _add_reviewed(exporting, "G7", 1.0, "2025-01-31", "2025-02-02")  # 1/3 in January, 2/3 in February
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        download = client.get(URL)
        coverage = client.get(f"/v1/engagements/ENG-1/calculation-lines/{GAS_KC}/schedule").json()["coverage"]
    january = 160 + 1 / 3  # G1's 16 of 31 days of 310, plus a third of 1
    assert coverage[0]["quantity"] == 160.3333  # the Evidence schedule is still rounded to 4 places
    sheet = load_workbook(io.BytesIO(download.content))["Monthly"]
    exported = next(r[3].value for r in sheet.iter_rows(min_row=3) if r[2].value == "2025-01")
    assert exported == pytest.approx(january, rel=1e-14) and exported != 160.3333  # the workpaper is not


def test_the_months_and_the_rows_after_them_add_up_to_the_line_total_that_sources_shows(
        act_as, exporting: FakeStore) -> None:
    _add_reviewed(exporting, "G2", 300, "2025-03-15", "2025-04-13")  # 30 days: 17 in March, 13 in April
    _add_reviewed(exporting, "G3", 100, "2025-05-01", "2025-05-31")  # wholly outside the period (Jan to Mar)
    _add_reviewed(exporting, "G6", 40, None, None)  # no dates
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        book = load_workbook(io.BytesIO(client.get(URL).content))
    rows = {(r[2].value): [c.value for c in r] for r in book["Monthly"].iter_rows(min_row=3)}
    jan, feb, mar = (rows[m][3] for m in ("2025-01", "2025-02", "2025-03"))
    # G1: 310 over 31 days, 16 in January, 15 in February; G2: 300 x 17/30 = 170 in March
    assert (jan, feb, mar) == (pytest.approx(160, rel=1e-12), pytest.approx(150, rel=1e-12),
                               pytest.approx(170, rel=1e-12))
    outside = rows["Outside the reporting period"][3]
    assert outside == pytest.approx(300 * 13 / 30 + 100, rel=1e-12) and outside == pytest.approx(230, rel=1e-12)
    assert rows["No dates on the bill"][3] == pytest.approx(40, rel=1e-12)
    total = rows["Line total (activity, before ownership share)"][3]
    assert total == pytest.approx(750, rel=1e-12)  # 310 + 300 + 100 + 40
    assert 750 == pytest.approx(480 + 270, rel=1e-12) and total == pytest.approx(jan + feb + mar + outside + 40,
                                                                                 rel=1e-12)
    assert rows["Line total (activity, before ownership share)"][4] == "MMBtu"
    sources = book["Sources"]
    counted = sum(r[6].value for r in sources.iter_rows(min_row=3)
                  if str(r[1].value).startswith("Natural gas, Kansas City") and isinstance(r[6].value, (int, float)))
    assert counted == pytest.approx(total, rel=1e-12)  # the Sources sheet counts the same 750


def test_a_bill_in_a_unit_that_cannot_be_added_has_its_own_row_and_the_total_lists_it(
        act_as, exporting: FakeStore) -> None:
    from backend.tests.services.test_calculation_lines import _gas

    for name, quantity, start, end in (("C1", 1000, "2025-01-05", "2025-01-20"), ("C2", 250, None, None)):
        exporting.add_document(name, "CT-S1-FUELQTY", [{**_gas(quantity, start, end), "activity_quantity": (quantity, "ccf"),
                                                         "activity_unit": ("ccf", None)}], org_id=str(ORG_A))
        exporting.reviews[name] = [{**r, "reviewer_id": "ana@example.com", "reviewed_at": "2025-04-02T10:00:00Z"}
                                   for r in exporting.reviews[name]]
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        book = load_workbook(io.BytesIO(client.get(URL).content))
    rows = {r[2].value: [c.value for c in r] for r in book["Monthly"].iter_rows(min_row=3)}
    # the MMBtu bill is as before: 160 + 150 + 0 in the months, nothing outside, nothing undated
    assert rows["2025-01"][3] == pytest.approx(160, rel=1e-12) and rows["2025-02"][3] == pytest.approx(150, rel=1e-12)
    assert rows["Outside the reporting period"][3] == 0 and rows["No dates on the bill"][3] == 0
    other = rows["In another unit (not added): ccf"]  # 1,000 dated in January + 250 undated
    assert (other[3], other[4]) == (pytest.approx(1250, rel=1e-12), "ccf")
    total = rows["Line total (activity, before ownership share)"]
    assert (total[3], total[4]) == (pytest.approx(310, rel=1e-12), "MMBtu")  # the main unit; the ccf is beside it
    assert "ccf" in total[7] and "1250" not in total[7] and "1250" not in str(other[2])
    counted = {}
    for r in book["Sources"].iter_rows(min_row=3):
        if str(r[1].value).startswith("Natural gas, Kansas City") and isinstance(r[4].value, (int, float)):
            counted[r[5].value] = counted.get(r[5].value, 0) + r[4].value
    assert counted == {"MMBtu": pytest.approx(310), "ccf": pytest.approx(1250)}  # Sources counts both units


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


def test_the_main_unit_is_the_lines_own_unit_whichever_bill_loads_first() -> None:
    ccf_first = [cl.Covered(date(2025, 1, 5), date(2025, 1, 20), 1000.0, "ccf", True, "d1"),
                 cl.Covered(date(2025, 1, 16), date(2025, 2, 15), 310.0, "MMBtu", True, "d2"),
                 cl.Covered(None, None, 0.1, "MMBtu", True, "d3")]
    period = (date(2025, 1, 1), date(2025, 3, 31))
    assert cl.main_unit(ccf_first, "MMBtu") == "MMBtu"  # the line's unit wins over the first bill
    assert cl.main_unit(ccf_first, None) == "ccf"  # no line unit: the most quantity (1,000 ccf over 310.1 MMBtu)
    assert cl.main_unit(ccf_first, "therms") == "ccf"  # a line unit no bill has: the most quantity again
    months = {m["month"]: m for m in cl.month_coverage(period, ccf_first, exact=True, unit="MMBtu")}
    assert months["2025-02"]["quantity"] == pytest.approx(310 * 15 / 31, rel=1e-12) and months["2025-02"]["unit"] == "MMBtu"
    totals = cl.coverage_totals(period, ccf_first, unit="MMBtu")
    assert totals is not None and totals["unit"] == "MMBtu"
    assert totals["line_total"] == pytest.approx(310.1, rel=1e-12) and totals["undated"] == pytest.approx(0.1, rel=1e-12)
    assert totals["other_units"] == {"ccf": 1000.0}
    default = cl.coverage_totals(period, ccf_first)
    assert default is not None and default["unit"] == "ccf"  # the old rule, for anything else that asks
