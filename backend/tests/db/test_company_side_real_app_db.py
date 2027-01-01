"""The company's workbook moving a line, through the real app on Postgres with nothing replaced: upload, the rule readers,
"Accept all", the workbook read by itself, then each Accept, Edit and Revert. Before and after every move the plain
recalculation, the Evidence tree, the line's panel, the sign-offs and the export are read as the screens read them, twice
(the second one is the kept one), in one process, and must say the same figure.

385 gal of propane. EPA Hub 2025: 5.72 kg CO2, 0.27 g CH4 and 0.05 g N2O per gal; 62.87 kg, 3 g and 0.6 g per MMBtu. AR5:
CH4 28, N2O 265."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.core import db
from backend.app.core.config import Settings
from backend.app.core.db import to_sync_url
from backend.app.core.rate_limit import limiter
from backend.app.main import create_app
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.repositories.extraction_result_repository import PostgresExtractionResultRepository
from backend.app.repositories.pipeline_repository import PostgresPipelineRunRepository
from backend.app.repositories.processing_run_repository import ProcessingRunRepository
from backend.app.services import evidence_cache
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.postgres_file_store import PostgresFileStore
from backend.app.services.sessions import SESSION_COOKIE
from backend.tests.db import _halvorsen_world as world

pytest.importorskip("asyncpg")

pytestmark = pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") and os.environ.get("TEST_APP_DATABASE_URL")),
    reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set",
)

GAL = 385
BILL = ("Facility,Fuel,Start date,End date,Quantity,Unit\n"
        f"Kent Cannery,Propane,2025-01-01,2025-12-31,{GAL},gallons\n")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def eq1(gal: float = GAL) -> float:
    return gal * (5.72 + 0.00027 * 28 + 0.00005 * 265) / 1000


def eq2(hhv: float, gal: float = GAL) -> float:
    return gal * hhv * (62.87 + 0.003 * 28 + 0.0006 * 265) / 1000


def workbook(hhv: float, gal: float) -> bytes:
    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    for row in (["Kent Foods: 2025 Scope 1 and 2 GHG inventory"], [], ["Reporting period", "01/01/2025 to 12/31/2025"],
                ["Organizational boundary", "Operational control"], ["GWP set", "IPCC AR5"],
                ["Scope 1 and Scope 2 emissions are stated in metric tons CO2e"]):
        summary.append(row)
    facilities = book.create_sheet("Facility List")
    for row in (["US facilities in the 2025 reporting boundary"], [], ["Facility ID", "Facility name"], ["F1", "Kent Cannery"]):
        facilities.append(row)
    sheet = book.create_sheet("Stationary Combustion")
    for row in (["Scope 1 stationary combustion, 2025"], [],
                ["Facility", "Fuel", "Annual quantity", "Unit", "HHV (MMBtu/gal)", "CO2 EF (kg/MMBtu)", "CH4 EF (kg/MMBtu)",
                 "N2O EF (kg/MMBtu)"],
                ["Company-wide", "Propane", gal, "gal", hhv, 62.87, 0.003, 0.0006]):
        sheet.append(row)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


class Screens:
    """What the app serves for the one engagement, and the moves a reviewer makes on its propane line."""

    def __init__(self, api: world.Api, engagement_id: str) -> None:
        self.api, self.base = api, f"{world.BASE}/{engagement_id}"
        self.key = ""

    async def get(self, path: str) -> Any:
        return await self.api.ok("GET", f"{self.base}/{path}")

    async def upload(self, name: str, content: bytes, mime: str) -> str:
        done = await self.api.ok("POST", f"{self.base}/documents/upload", files={"file": (name, content, mime)})
        await self.api.ok("POST", f"/api/v1/documents/{done['document_id']}/processing-runs", json={})
        return str(done["document_id"])

    async def line(self) -> dict[str, Any]:
        found = (await self.get("recalculation"))["calculation_lines"]
        return next(ln for ln in found if ln["key"] == self.key)

    async def trace(self) -> dict[str, Any]:
        return (await self.get(f"recalculation/lines/{self.key}/trace"))["trace"]

    async def workbook_read(self) -> None:
        """The automatic read, started by the recalculation itself on the background reader."""

        await self.get("recalculation")
        for _ in range(200):
            values = (await self.trace())["company_values"]
            if any(v["id"] == "hhv.1" and v["status"] == "suggested" for v in values):
                return
            await asyncio.sleep(0.05)
        raise AssertionError([(v["id"], v["status"]) for v in values])

    async def company(self, value_id: str, action: str, **more: Any) -> None:
        await self.api.ok("POST", f"{self.base}/company-workbook/values/{value_id}",
                          json={"line_key": self.key, "action": action, **more})

    async def decide(self, path: str, body: dict[str, Any]) -> None:
        await self.api.ok("POST", f"{self.base}/calculation-lines/{self.key}/{path}", json=body)

    async def sign(self, action: str = "sign") -> None:
        await self.api.ok("POST", f"{self.base}/signoffs",
                          json={"target_type": "calc_line", "target_key": self.key, "action": action})

    async def signed(self) -> tuple[bool, bool]:
        states = (await self.get("signoffs"))["items"]
        state = next(s for s in states if s["target_key"] == self.key)
        return state["signed"], state["stale"]

    async def show(self, total: float, company: float | None = None) -> None:
        """Every screen says ``total`` for the line and the scope, and ``company`` for the company's side."""

        def near(value: float) -> Any:
            return pytest.approx(value, rel=1e-6)

        for _ in range(2):
            result = await self.get("recalculation")
            line = next(ln for ln in result["calculation_lines"] if ln["key"] == self.key)
            assert line["results"]["total_co2e_t"] == near(total)
            assert result["scope_totals"]["scope1"]["total_co2e"] == near(total)
            assert line["results"].get("company_total_co2e_t") == (None if company is None else near(company))
            if company is not None:
                off = total - company
                assert line["results"]["difference_to_company_t"] == pytest.approx(off, abs=1e-9)
                assert sum(g["difference_to_company_t"] for g in line["step3"]["gases"]) == pytest.approx(off, abs=1e-9)
                assert sum(g["co2e_t"] for g in line["company"]["step3"]["gases"]) == near(company)
                assert line["company"]["results"]["total_co2e_t"] == near(company)
            trace = await self.trace()
            assert trace["result"]["recomputed"] == near(total)
            assert [ln["key"] for ln in (await self.get("evidence-tree"))["lines"]] == [self.key]
        sheets = await self.export()
        row = next((r for r in sheets.get("Company figures", []) if "Propane" in str(r[1])), None)
        assert (row is None) == (company is None)
        if row is not None:
            assert row[3] == pytest.approx(total, abs=1e-3) and row[7] == pytest.approx(company, abs=1e-3)
            assert row[8] == pytest.approx(total - company, abs=1e-3)
        for name in ("Summary", "Roll-up", "Final outputs", "Data points", "Working"):
            assert any(isinstance(c, float) and c == pytest.approx(total, abs=1e-3) for r in sheets[name] for c in r), name

    async def export(self) -> dict[str, list[tuple[Any, ...]]]:
        done = await self.api.call("GET", f"{self.base}/export")
        assert done.status_code == 200, done.text
        book = load_workbook(BytesIO(done.content), data_only=True)
        return {s.title: list(s.iter_rows(values_only=True)) for s in book.worksheets}


Work = Callable[[Screens], Awaitable[None]]


async def _run(work: Work, hhv: float, gal: float) -> None:
    engine = db.create_engine(os.environ["TEST_APP_DATABASE_URL"], pool_size=2, max_overflow=0)
    app = create_app(Settings(environment="test", git_sha="t", ALLOWED_ORIGINS=world.ORIGIN))  # type: ignore[call-arg]
    sessions = db.build_sessionmaker(engine)

    async def session_dep() -> AsyncIterator[AsyncSession]:
        async with sessions() as session, session.begin():
            yield session

    app.dependency_overrides[db.get_db_session] = session_dep
    app.dependency_overrides[db.get_sessionmaker_dependency] = lambda: sessions
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://testserver",
                                     cookies={SESSION_COOKIE: world.TOKEN}) as client:
            api = world.Api(client)
            eng = (await api.ok("POST", world.BASE, json={
                "name": "FY2025", "client_name": "Kent Foods", "reporting_period_start": "2025-01-01",
                "reporting_period_end": "2025-12-31",
                "settings": {"facilities": [{"facilityId": "F1", "name": "Kent Cannery"}]}}))["id"]
            await world._accept_methodology(eng)
            screens = Screens(api, eng)
            bill = await screens.upload("propane.csv", BILL.encode(), "text/csv")
            await api.ok("POST", f"{screens.base}/documents/{bill}/accept-all", json={})
            [line] = (await screens.get("recalculation"))["calculation_lines"]
            screens.key = line["key"]
            await screens.show(eq1())
            before = await screens.line()
            await screens.upload("Kent Foods GHG inventory 2025.xlsx", workbook(hhv, gal), XLSX)
            await screens.workbook_read()
            assert await screens.line() == before  # what the workbook says is offered: nothing on the line moves
            await screens.show(eq1())
            await work(screens)
    finally:
        await engine.dispose()


def in_the_app(work: Work, hhv: float = 0.18, gal: float = GAL) -> None:
    limiter.reset()
    asyncio.run(world._seed())
    sync_engine = create_engine(to_sync_url(os.environ["TEST_APP_DATABASE_URL"]), pool_size=4, max_overflow=0)
    files = PostgresFileStore(cache_dir=Path(tempfile.mkdtemp()), engine=sync_engine)
    original = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service,
                documents_api.current_run_repository())
    documents_api.configure_services(
        upload_service=DocumentUploadService(storage_service=files,
                                             document_repository=PostgresDocumentRepository(sync_engine)),
        pipeline_service=PipelineOrchestrationService(
            pipeline_repository=PostgresPipelineRunRepository(sync_engine),
            extraction_result_repository=PostgresExtractionResultRepository(sync_engine)),
        storage_service=files, run_repository=ProcessingRunRepository(sync_engine))
    try:
        asyncio.run(_run(work, hhv, gal))
    finally:
        documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                         storage_service=original[2], run_repository=original[3])
        sync_engine.dispose()


def test_each_move_on_the_heat_content_shows_everywhere_at_once() -> None:
    async def work(s: Screens) -> None:
        await s.company("hhv.1", "accept")
        await s.show(eq2(0.18))
        await s.company("hhv.1", "revert")
        await s.show(eq1())
        await s.company("hhv.1", "edit", value=0.091, unit="MMBtu/gal")
        await s.show(eq2(0.091))
        await s.company("hhv.1", "revert")
        await s.show(eq1())

    in_the_app(work)


def test_eq_2_chosen_before_the_heat_content_is_accepted_still_offers_it() -> None:
    """Until it is accepted Eq. 2 runs on the source's typical heat content (0.091), and the workbook's stays on offer."""

    async def work(s: Screens) -> None:
        async def awaits() -> set[str | None]:
            return {c.get("company_awaits") for c in (await s.trace())["choices"] if c["id"].startswith("equation:")}

        for gas in ("CO2", "CH4", "N2O"):
            await s.decide(f"choices/equation:{gas}", {"action": "choose", "option_id": "eq_2", "reason": "By energy"})
        await s.show(eq2(0.091))
        assert await awaits() == {"hhv.1"}
        await s.company("hhv.1", "accept")
        await s.show(eq2(0.18))
        assert await awaits() == {None}

    in_the_app(work)


def test_the_companys_side_is_worked_on_the_lines_own_equation() -> None:
    """The same activity on both sides is no difference, whichever equation the line is on and whoever chose it."""

    async def work(s: Screens) -> None:
        await s.company("activity.total", "accept")
        await s.show(eq1(), eq1())
        assert (await s.trace())["result"]["company"] is None  # the workbook states no total: the panel shows none (G31)
        await s.company("hhv.1", "accept")
        await s.show(eq2(0.18), eq2(0.18))
        await s.company("activity.total", "revert")
        await s.show(eq2(0.18))
        await s.company("activity.total", "edit", value=400, unit="gal")
        await s.show(eq2(0.18), eq2(0.18, 400))
        await s.company("hhv.1", "edit", value=0.091, unit="MMBtu/gal")
        await s.show(eq2(0.091), eq2(0.091, 400))
        await s.company("hhv.1", "revert")  # back to the accepted one, then to none
        await s.show(eq2(0.18), eq2(0.18, 400))
        await s.company("hhv.1", "revert")
        await s.show(eq1(), eq1(400))
        # and the same when a reviewer picks Eq. 2 and types the heat content on the line
        await s.decide("inputs/hhv/recomputed", {"action": "edit", "value": 0.18, "unit": "MMBtu/gal",
                                                 "reason": "Supplier's certificate"})
        for gas in ("CO2", "CH4", "N2O"):
            await s.decide(f"choices/equation:{gas}", {"action": "choose", "option_id": "eq_2",
                                                              "reason": "The supplier states the heat content"})
        await s.show(eq2(0.18), eq2(0.18, 400))

    in_the_app(work)


def test_a_source_with_factors_per_energy_only_takes_the_companys_activity_through_the_heat_content() -> None:
    """40 CFR Part 98 Subpart C lists propane per MMBtu only: the line is calculated in MMBtu, the company states gallons."""

    async def work(s: Screens) -> None:
        await world._admin(
            "UPDATE workpaper_items SET payload = jsonb_set(payload, '{decision,value}', $1::jsonb), updated_at = now() "
            "WHERE item_key = 'factor:scope1:halvorsen'", json.dumps({
                "database": "40 CFR Part 98, Subpart C", "edition": None, "source_id": "epa_40cfr98_subpart_c"}))
        await s.company("activity.total", "edit", value=400, unit="gal")
        await s.decide("inputs/hhv/recomputed", {"action": "edit", "value": 0.091, "unit": "MMBtu/gal",
                                                 "reason": "Supplier's certificate"})
        line = await s.line()
        own = line["results"]["total_co2e_t"]
        assert own == pytest.approx(eq2(0.091), rel=1e-2)
        await s.show(own, own * 400 / GAL)
        assert line["company"]["step2"]["result"] == {"quantity": pytest.approx(36.4), "unit": "MMBtu"}

    in_the_app(work)


def test_a_signed_line_and_its_cancelled_signature() -> None:
    async def work(s: Screens) -> None:
        await s.sign()
        assert await s.signed() == (True, False)
        await s.company("hhv.1", "accept")
        await s.show(eq2(0.18))
        assert await s.signed() == (True, True)
        await s.company("hhv.1", "revert")
        await s.show(eq1())
        await s.sign("cancel")
        await s.show(eq1())
        await s.company("hhv.1", "accept")
        await s.sign()
        await s.show(eq2(0.18))
        assert await s.signed() == (True, False)

    in_the_app(work)


def test_the_kept_recalculation_is_still_used_when_nothing_changed() -> None:
    async def work(s: Screens) -> None:
        await s.company("hhv.1", "accept")
        await s.get("recalculation")
        await asyncio.sleep(0.3)  # the automatic read that run may have started finds nothing to do
        hits, misses = evidence_cache.RECALCULATION.hits, evidence_cache.RECALCULATION.misses
        for _ in range(3):
            await s.get("recalculation")
        assert (evidence_cache.RECALCULATION.hits, evidence_cache.RECALCULATION.misses) == (hits + 3, misses)

    in_the_app(work)
