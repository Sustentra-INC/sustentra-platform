"""One year of gas with June left blank, through the real app on Postgres: upload, the rule readers, "Accept all",
the recalculation. Before, the read stopped at June and the year counted five months with nothing said."""

from __future__ import annotations

import asyncio
import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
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

DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
CSV = "Facility,Fuel,Start date,End date,Quantity,Unit\n" + "".join(
    f"Kent Cannery,Natural Gas,2025-{m:02d}-01,2025-{m:02d}-{d},{'' if m == 6 else 100 + m},therms\n"
    for m, d in enumerate(DAYS, start=1))
# 101 + 102 + ... + 112 = 1278 therms; less June's 106 = 1172 therms = 117.2 MMBtu; x 53.06 kg CO2/MMBtu (EPA, natural gas)
THERMS_READ, CO2_TONNES = 1172, 117.2 * 53.06 / 1000


async def _run() -> dict[str, Any]:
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
                "name": "FY2025", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                "settings": {"facilities": [{"facilityId": "F1", "name": "Kent Cannery"}]}}))["id"]
            await world._accept_methodology(eng)
            doc = (await api.ok("POST", f"{world.BASE}/{eng}/documents/upload",
                                files={"file": ("gas.csv", CSV.encode(), "text/csv")}))["document_id"]
            await api.ok("POST", f"/api/v1/documents/{doc}/processing-runs", json={})
            read = await api.ok("GET", f"/api/v1/documents/{doc}/extraction-result/latest")
            accepted = await api.ok("POST", f"{world.BASE}/{eng}/documents/{doc}/accept-all", json={})
            record = await api.ok("GET", f"{world.BASE}/{eng}/documents/{doc}/record")
            refused = await api.call("POST", f"{world.BASE}/{eng}/documents/{doc}/record/accept", json={})
            recalculation = await api.ok("GET", f"{world.BASE}/{eng}/recalculation")
            [line] = recalculation["calculation_lines"]  # no plan: the one Company-wide line
            return {"read": read, "accepted": accepted, "record": record, "refused": (refused.status_code, refused.json()),
                    "schedule": await api.ok("GET", f"{world.BASE}/{eng}/calculation-lines/{line['key']}/schedule"),
                    "recalculation": recalculation}
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
def year() -> dict[str, Any]:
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
        return asyncio.run(_run())
    finally:
        documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                         storage_service=original[2], run_repository=original[3])
        sync_engine.dispose()


def test_all_twelve_months_are_read_and_june_is_empty(year: dict[str, Any]) -> None:
    quantities = [c for c in year["read"]["items"] if c["field_name"] == "activity_quantity"]
    assert len(quantities) == 12
    assert round(sum(c["normalized_value"] or 0 for c in quantities), 6) == THERMS_READ / 10
    june = quantities[5]
    assert june["normalized_value"] is None and "field_not_found" in june["validation_flags"]
    assert "2025-06-01 to 2025-06-30" in june["display_label"]


def test_accept_all_leaves_junes_quantity_and_the_record_asks_for_it(year: dict[str, Any]) -> None:
    assert [s["field"] for s in year["accepted"]["skipped"] if s["reason"] == "empty"] != []
    assert year["record"]["record"]["quantity"]["number"] is None
    assert year["record"]["quantity_gap"] == "number_missing"
    assert year["refused"] == (422, {"detail": "record_incomplete", "missing": ["quantity.number"]})


def test_the_lines_schedule_shows_junes_row_with_no_quantity(year: dict[str, Any]) -> None:
    rows = year["schedule"]["rows"]
    assert len(rows) == 12
    june = rows[5]
    assert (june["date"]["start"], june["date"]["end"]) == ("2025-06-01", "2025-06-30")
    assert june["activity_quantity"]["value"] is None and june["decision"] == "not_reviewed"


def test_the_recalculation_counts_the_eleven_months_and_names_junes_record(year: dict[str, Any]) -> None:
    result = year["recalculation"]
    assert result["scope_totals"]["scope1"]["mass_t"]["CO2"] == pytest.approx(CO2_TONNES)
    assert [(a["record"], a["fields"]) for a in result["awaiting_review"]] == [("gas.csv (record 6)", ["activity_quantity"])]
    june = result["rollup"]["categories"]["stationary_combustion"]
    assert (june["status"], june["open_items"]) == ("partial", 1)
