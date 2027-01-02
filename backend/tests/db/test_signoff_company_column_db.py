"""A signed calculation line asks again when its company column changes (``line_signoff_basis``): the workbook
withdrawn, restored, replaced, marked a duplicate or read for the first time. Through the real app on Postgres with
nothing replaced: upload, the rule readers and the workbook read by itself. Fictional data only."""

from __future__ import annotations

import asyncio
import os
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from openpyxl import Workbook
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
from backend.app.services import line_signoff_basis
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.postgres_file_store import PostgresFileStore
from backend.app.services.sessions import SESSION_COOKIE
from backend.tests.db import _halvorsen_world as world
from backend.tests.db.test_company_side_real_app_db import XLSX, pytestmark  # noqa: F401

PROPANE, GAS = "propane", "natural-gas"
BILLS = ("Facility,Fuel,Start date,End date,Quantity,Unit\n"
         "Kent Cannery,Propane,2025-01-01,2025-12-31,385,gallons\n"
         "Kent Cannery,Natural gas,2025-01-01,2025-12-31,1000,therms\n")
NAME, SECOND = "Kent Foods GHG inventory 2025.xlsx", "Kent Foods GHG inventory 2025 v2.xlsx"


def workbook(*rows: tuple[str, int, str], gwp: bool = True) -> bytes:
    """rows: (fuel, quantity, unit)"""

    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    for row in (["Kent Foods: 2025 Scope 1 and 2 GHG inventory"], [], ["Reporting period", "01/01/2025 to 12/31/2025"],
                ["Organizational boundary", "Operational control"], *([["GWP set", "IPCC AR5"]] if gwp else []),
                ["Scope 1 and Scope 2 emissions are stated in metric tons CO2e"]):
        summary.append(row)
    facilities = book.create_sheet("Facility List")
    for row in (["US facilities in the 2025 reporting boundary"], [], ["Facility ID", "Facility name"],
                ["F1", "Kent Cannery"]):
        facilities.append(row)
    sheet = book.create_sheet("Stationary Combustion")
    for row in (["Scope 1 stationary combustion, 2025"], [], ["Facility", "Fuel", "Annual quantity", "Unit"],
                *(["Company-wide", *row] for row in rows)):
        sheet.append(row)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def both(propane: int = 385, gas: int = 1000) -> bytes:
    return workbook(("Propane", propane, "gal"), ("Natural gas", gas, "therm"))


class Screens:
    def __init__(self, api: world.Api, engagement_id: str) -> None:
        self.api, self.id, self.base = api, engagement_id, f"{world.BASE}/{engagement_id}"
        self.keys: dict[str, str] = {}

    async def get(self, path: str) -> Any:
        return await self.api.ok("GET", f"{self.base}/{path}")

    async def upload(self, name: str, content: bytes, mime: str = XLSX) -> str:
        done = await self.api.ok("POST", f"{self.base}/documents/upload", files={"file": (name, content, mime)})
        await self.api.ok("POST", f"/api/v1/documents/{done['document_id']}/processing-runs", json={})
        return str(done["document_id"])

    async def column(self, fuel: str) -> dict[str, tuple[str, Any]]:
        """The values the line's panel shows in its company column."""

        trace = (await self.get(f"recalculation/lines/{self.keys[fuel]}/trace"))["trace"]
        return {v["id"]: (v["status"], v["value"] if v["status"] in ("accepted", "edited")
                          else v["suggestion"]["value"])
                for v in trace["company_values"] if v["status"] not in ("not_found", "not_searched")}

    async def shows(self, fuel: str, quantity: float | None) -> None:
        """Waits for the automatic read: the line's activity total in the company column."""

        for _ in range(200):
            await self.get("recalculation")
            found = await self.column(fuel)
            if found.get("activity.total", (None, None))[1] == quantity:
                return
            await asyncio.sleep(0.05)
        raise AssertionError((fuel, quantity, found))

    async def read(self, name: str, content: bytes, fuel: str = PROPANE, quantity: float = 385) -> str:
        document = await self.upload(name, content)
        await self.shows(fuel, quantity)
        return document

    async def company(self, fuel: str, value_id: str, action: str) -> None:
        await self.api.ok("POST", f"{self.base}/company-workbook/values/{value_id}",
                          json={"line_key": self.keys[fuel], "action": action})

    async def mark(self, document: str, **decision: Any) -> None:
        await self.api.ok("PUT", f"{self.base}/workpaper-items/document/{document}",
                          json={"payload": {"documentId": document, **decision}})

    async def sign(self, fuel: str, action: str = "sign") -> Any:
        return await self.api.call("POST", f"{self.base}/signoffs",
                                   json={"target_type": "calc_line", "target_key": self.keys[fuel], "action": action})

    async def sign_both(self) -> None:
        for fuel in (PROPANE, GAS):
            done = await self.sign(fuel)
            assert done.status_code == 201, done.text
        assert await self.stale() == set()

    async def state(self, fuel: str) -> dict[str, Any]:
        return next(s for s in (await self.get("signoffs"))["items"] if s["target_key"] == self.keys[fuel])

    async def stale(self) -> set[str]:
        return {fuel for fuel in (PROPANE, GAS) if (await self.state(fuel))["stale"]}


Work = Callable[[Screens], Awaitable[None]]


async def _run(work: Work) -> None:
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
            bills = await screens.upload("bills.csv", BILLS.encode(), "text/csv")
            await api.ok("POST", f"{screens.base}/documents/{bills}/accept-all", json={})
            lines = (await screens.get("recalculation"))["calculation_lines"]
            screens.keys = {fuel: next(ln["key"] for ln in lines if f":{fuel}:" in ln["key"]) for fuel in (PROPANE, GAS)}
            await work(screens)
    finally:
        await engine.dispose()


def in_the_app(work: Work) -> None:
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
        asyncio.run(_run(work))
    finally:
        documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                         storage_service=original[2], run_repository=original[3])
        sync_engine.dispose()


def test_the_workbook_withdrawn_and_restored() -> None:
    async def work(s: Screens) -> None:
        book = await s.read(NAME, both())
        await s.sign_both()
        await s.mark(book, disposition="withdrawn")
        assert await s.column(PROPANE) == {}
        assert await s.stale() == {PROPANE, GAS}
        assert (await s.state(PROPANE))["stale_parts"] == ["values"]
        await s.mark(book)
        await s.shows(PROPANE, 385)
        assert await s.stale() == set()
        await s.mark(book, disposition="withdrawn")  # and with nothing read in between
        await s.mark(book)
        assert await s.stale() == set()

    in_the_app(work)


def test_a_second_workbook_and_the_first_withdrawn() -> None:
    async def work(s: Screens) -> None:
        first = await s.read(NAME, both())
        await s.sign_both()
        await s.upload(SECOND, both(propane=400, gas=1200))
        await s.shows(PROPANE, 385)  # of two workbooks neither is chosen by itself
        assert await s.stale() == set()
        await s.mark(first, disposition="withdrawn")
        await s.shows(PROPANE, 400)
        assert await s.stale() == {PROPANE, GAS}

    in_the_app(work)


@pytest.mark.parametrize("kind", ["superseded_by", "duplicate"])
def test_the_workbook_replaced_or_marked_a_duplicate(kind: str) -> None:
    async def work(s: Screens) -> None:
        first = await s.read(NAME, both())
        second = await s.upload(SECOND, both(propane=400, gas=1200))
        await s.sign_both()
        await s.mark(first, relationships=[{"kind": kind, "otherDocumentId": second}])
        await s.shows(PROPANE, 400)
        assert await s.stale() == {PROPANE, GAS}

    in_the_app(work)


def test_company_values_accepted_before_signing() -> None:
    """The accepted value stays after a withdrawal, marked as from a withdrawn file: the column changed."""

    async def work(s: Screens) -> None:
        book = await s.read(NAME, both())
        await s.company(PROPANE, "activity.total", "accept")
        await s.sign_both()
        await s.mark(book, disposition="withdrawn")
        assert await s.column(PROPANE) == {"activity.total": ("accepted", 385)}
        assert PROPANE in await s.stale()
        await s.mark(book)
        await s.shows(PROPANE, 385)
        assert await s.stale() == set()

    in_the_app(work)


def test_a_workbook_read_for_the_first_time_after_signing() -> None:
    async def work(s: Screens) -> None:
        await s.sign_both()
        assert await s.column(PROPANE) == {}
        await s.read(NAME, both())
        assert await s.stale() == {PROPANE, GAS}
        assert (await s.state(GAS))["stale_parts"] == ["values"]

    in_the_app(work)


def test_a_workbook_that_touches_only_another_line() -> None:
    async def work(s: Screens) -> None:
        await s.sign_both()
        # no GWP set in it: that would be every line's
        await s.read(NAME, workbook(("Natural gas", 1000, "therm"), gwp=False), GAS, 1000)
        assert await s.column(PROPANE) == {}
        assert await s.stale() == {GAS}
        await s.sign(GAS)
        await s.company(GAS, "activity.total", "accept")
        assert await s.stale() == {GAS}

    in_the_app(work)


def test_a_line_cannot_be_signed_with_no_gwp_set_and_no_total() -> None:
    async def work(s: Screens) -> None:
        await world._admin("UPDATE workpaper_items SET payload = jsonb_set(payload, '{decision}', 'null'), "
                           "updated_at = now() WHERE engagement_id = $1::uuid AND item_key = 'gwp'", s.id)
        result = await s.get("recalculation")
        assert (result["gwp_set"], result["gwp_blocked"]) == (None, None)
        line = next(ln for ln in result["calculation_lines"] if ln["key"] == s.keys[PROPANE])
        assert line["results"]["total_co2e_t"] is None
        refused = await s.sign(PROPANE)
        assert (refused.status_code, refused.json()) == (503, {"detail": "figure_unavailable"})

    in_the_app(work)


def test_one_line_that_cannot_be_compared_fails_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    async def work(s: Screens) -> None:
        await s.sign_both()
        real = line_signoff_basis._working

        def fails_on_gas(line: Any) -> Any:
            if line["key"] == s.keys[GAS]:
                raise ValueError("a record nothing can read")
            return real(line)

        monkeypatch.setattr(line_signoff_basis, "_working", fails_on_gas)
        assert await s.stale() == {GAS}
        refused = await s.sign(GAS)
        assert (refused.status_code, refused.json()) == (503, {"detail": "figure_unavailable"})
        assert (await s.state(GAS))["signed"]
        assert (await s.sign(PROPANE, "cancel")).status_code == 201
        assert (await s.sign(PROPANE)).status_code == 201
        assert await s.stale() == {GAS}

    in_the_app(work)
