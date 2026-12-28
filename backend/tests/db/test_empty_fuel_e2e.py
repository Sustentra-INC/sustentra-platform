"""A fleet export with one empty Fuel cell, through the real app on Postgres: the line is read with no fuel (never
the fuel of another line), waits for the reviewer, counts nothing, and counts once the reviewer enters its fuel."""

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

# The first line's fuel is gasoline: before, the empty cell of VAN-3 was read as gasoline too.
CSV = ("Date,Vehicle ID,Fuel,Gallons\n"
       "2025-01-10,VAN-1,Gasoline,10\n"
       "2025-02-10,TRK-2,Diesel,20\n"
       "2025-03-10,VAN-3,,30\n")
# EPA mobile combustion, kg CO2 per gallon: motor gasoline 8.78, diesel 10.21
CO2_BEFORE = (10 * 8.78 + 20 * 10.21) / 1000
CO2_AFTER = CO2_BEFORE + 30 * 10.21 / 1000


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
                "settings": {"facilities": [{"facilityId": "F1", "name": "Tacoma Yard"}]}}))["id"]
            await world._accept_methodology(eng)
            doc = (await api.ok("POST", f"{world.BASE}/{eng}/documents/upload",
                                files={"file": ("fleet_card.csv", CSV.encode(), "text/csv")}))["document_id"]
            await api.ok("POST", f"/api/v1/documents/{doc}/processing-runs", json={})
            read = await api.ok("GET", f"/api/v1/documents/{doc}/extraction-result/latest")
            await api.ok("POST", f"{world.BASE}/{eng}/documents/{doc}/accept-all", json={})
            before = await world._snapshot(api, eng)
            [fuel] = [c for c in read["items"] if c["field_name"] == "fuel_type" and c["record_index"] == 3]
            await api.ok("PUT", f"/api/v1/evidence/{fuel['evidence_id']}/fields/fuel_type/review",
                         json={"candidate": fuel, "decision": "edited", "reviewed_value": "diesel"})
            return {"read": read, "before": before, "after": await world._snapshot(api, eng)}
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
def fleet() -> dict[str, Any]:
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


def test_the_empty_cell_is_read_as_no_fuel(fleet: dict[str, Any]) -> None:
    fuels = [c for c in fleet["read"]["items"] if c["field_name"] == "fuel_type"]
    assert [c["normalized_value"] for c in fuels] == ["gasoline", "diesel", None]
    assert fuels[2]["raw_value"] is None and "field_not_found" in fuels[2]["validation_flags"]


def test_the_line_waits_for_its_fuel_and_counts_nothing(fleet: dict[str, Any]) -> None:
    result = fleet["before"]["recalculation"]
    assert result["scope_totals"]["scope1"]["mass_t"]["CO2"] == pytest.approx(CO2_BEFORE)
    assert [(a["record"], a["fields"]) for a in result["awaiting_review"]] == [
        ("fleet_card.csv (record 3)", ["fuel_type"])]


def test_the_line_counts_once_the_reviewer_enters_the_fuel(fleet: dict[str, Any]) -> None:
    result = fleet["after"]["recalculation"]
    assert result["scope_totals"]["scope1"]["mass_t"]["CO2"] == pytest.approx(CO2_AFTER)
    assert result["awaiting_review"] == []


def _mobile_unassigned(tree: dict[str, Any]) -> list[str]:
    [mobile] = [c for s in tree["supporting"]["scopes"] if s["scope"] == "s1" for c in s["categories"]
                if c["category"] == "mobile"]
    return [d["file_name"] for d in mobile["general"]["documents"]]


def test_the_tree_shows_the_line_as_unassigned_until_it_has_a_fuel(fleet: dict[str, Any]) -> None:
    assert _mobile_unassigned(fleet["before"]["tree"]["blocks"]) == ["fleet_card.csv"]
    assert _mobile_unassigned(fleet["after"]["tree"]["blocks"]) == []
