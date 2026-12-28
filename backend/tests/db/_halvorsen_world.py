"""The Halvorsen FY2025 engagement, built through the real app on Postgres: used by test_halvorsen_e2e.

``build_world()`` creates an organization, a member, one engagement (company, FY2025, three facilities), uploads
every file of ``tests/fixtures/halvorsen_fy2025/documents`` through the upload route, runs the real rule readers (no
AI, no Textract), presses "Accept all" on every document the way a reviewer would, then reads what the app itself
serves: the document list, each document's latest extraction result, the Evidence tree and the recalculation. It
returns those as plain dicts (everything the tests assert on), so the whole set is read once per test module.

Optionally a second snapshot, ``hand_placed``, is taken after a reviewer has placed given documents on a facility by
hand (``POST /documents/{id}/facility``): it shows what the totals do once placement is not in the way.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import tempfile
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import httpx
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.core import db
from backend.app.core.config import Settings
from backend.app.core.db import to_sync_url
from backend.app.core.rate_limit import limiter
from backend.app.core.security_primitives import hash_token
from backend.app.main import create_app
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.repositories.extraction_result_repository import PostgresExtractionResultRepository
from backend.app.repositories.pipeline_repository import PostgresPipelineRunRepository
from backend.app.repositories.processing_run_repository import ProcessingRunRepository
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.postgres_file_store import PostgresFileStore
from backend.app.services.sessions import SESSION_COOKIE

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")
ORIGIN = "https://app.sustentra.test"
ORG = uuid.UUID("aaaaaaaa-0000-0000-0000-0000000ba1e1")
USER = uuid.UUID("aaaaaaaa-2222-0000-0000-0000000ba1e1")
TOKEN = "halvorsen-member"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "halvorsen_fy2025"
DOCUMENTS = FIXTURES / "documents"
BASE = "/api/v1/engagements"

COMPANY = "Halvorsen Cold Storage Inc."
SETUP: dict[str, Any] = {
    "facilities": [
        {"facilityId": "F-FRESNO", "name": "Halvorsen Fresno DC", "address": "4410 E Harlan Ave, Fresno, CA",
         "gridRegion": "CAMX", "meterNumbers": ["OVP-E1066284"]},
        {"facilityId": "F-RENO", "name": "Halvorsen Reno Plant", "address": "900 Sierra Gate Rd, Reno, NV",
         "gridRegion": "NWPP"},
        {"facilityId": "F-BOISE", "name": "Halvorsen Boise Depot", "address": "72 Ridgeview Ln, Boise, ID",
         "gridRegion": "NWPP"},
    ],
    "assuranceLevel": "Limited",
    # The fleet's vehicle groups: a mobile record is counted only once a group exists for its fuel.
    "recalculation": {"vehicle_groups": [
        {"group_id": "vg-diesel", "fuel": "Diesel Fuel", "vehicle_type": "Medium- and Heavy-Duty Vehicles",
         "factor_fuel_type": "Diesel", "on_road": True, "label": "Diesel trucks"},
        {"group_id": "vg-gasoline", "fuel": "Motor Gasoline", "vehicle_type": "Gasoline Passenger Cars",
         "factor_fuel_type": "Gasoline", "on_road": True, "label": "Gasoline trucks"},
    ]},
}


async def _admin(sql: str, *args: Any) -> Any:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def _seed() -> None:
    await _admin("TRUNCATE sessions, auth_tokens, users, organizations CASCADE")
    await _admin("TRUNCATE s1_documents, s1_document_files, s1_pipeline_runs, s1_extraction_results, "
                 "s1_processing_runs")
    await _admin("INSERT INTO organizations (id, name, slug) VALUES ($1, 'Halvorsen Test', 'halvorsen-e2e')", ORG)
    now = datetime.now(UTC)
    await _admin("INSERT INTO users (id, org_id, email, role) VALUES ($1, $2, 'member@halvorsen.test', 'org_member')",
                 USER, ORG)
    await _admin("INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
                 "VALUES ($1, $2, $3, $4, $5, $4)", USER, ORG, hash_token(TOKEN), now, now + timedelta(days=1))


class Api:
    """One app and one client for the whole build (an app per call would cost minutes)."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def call(self, method: str, path: str, **kwargs: Any) -> Any:
        return await self.client.request(method, path, headers={"Origin": ORIGIN}, **kwargs)

    async def ok(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self.call(method, path, **kwargs)
        assert response.status_code in (200, 201), (method, path, response.status_code, response.text[:500])
        return response.json()


ACCEPTED_METHODOLOGY = {  # Claire's Q2: figures show once the GWP set and both factor sources are accepted
    "gwp": {"set": "AR5", "horizon": "100-year"},
    "factor:scope1:halvorsen": {"database": "EPA GHG Emission Factors Hub", "edition": "2025",
                                "source_id": "epa_ghg_hub_2025"},
    "factor:scope2:halvorsen": {"database": "EPA GHG Emission Factors Hub", "edition": "2025",
                                "source_id": "epa_ghg_hub_2025"},
}


async def _accept_methodology(eng: str) -> None:
    """The reviewer accepts AR5 and Hub 2025 on Methodology review (the values the engine used before Accept was
    required, so every hand-worked number below is unchanged)."""

    for key, value in ACCEPTED_METHODOLOGY.items():
        await _admin(
            "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
            "SELECT org_id, id, 'methodology', $2, $3::jsonb FROM engagements WHERE id = $1::uuid",
            eng, key, json.dumps({"field_id": key, "suggestion": None, "history": [], "decision": {
                "status": "accepted", "value": value, "by": {"name": "Reviewer", "login": "member@halvorsen.test"},
                "at": "2026-12-16T10:00:00.000Z"}}))


async def _accept_approach(eng: str, approach: str) -> None:
    key = "consolidation_approach"
    await _admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "SELECT org_id, id, 'methodology', $2, $3::jsonb FROM engagements WHERE id = $1::uuid "
        "ON CONFLICT (engagement_id, kind, item_key) DO UPDATE SET payload = EXCLUDED.payload, updated_at = now()",
        eng, key, json.dumps({"field_id": key, "suggestion": None, "history": [], "decision": {
            "status": "accepted", "value": approach, "by": {"name": "Reviewer", "login": "member@halvorsen.test"},
            "at": "2026-12-16T10:00:00.000Z"}}))


async def _snapshot(api: Api, eng: str) -> dict[str, Any]:
    return {"tree": await api.ok("GET", f"{BASE}/{eng}/evidence-tree"),
            "recalculation": await api.ok("GET", f"{BASE}/{eng}/recalculation")}


async def _accept_all(api: Api, eng: str, document_id: str) -> dict[str, Any]:
    """"Accept all" as a reviewer presses it, then the one judgement a reviewer makes on the Reno bills: the unit
    warning on a CCF quantity ("unit_ambiguous") is confirmed. Nothing else flagged is accepted: a bill with no service
    period stays held (``date_missing``), as the button holds it."""

    response = await api.call("POST", f"{BASE}/{eng}/documents/{document_id}/accept-all", json={})
    if response.status_code == 409 and "document_set_aside" in response.text:
        # An exact copy is set aside at upload (B6, #584): there is nothing to accept, as for a reviewer.
        return {"accepted": 0, "skipped": [], "set_aside": True}
    assert response.status_code in (200, 201), ("accept-all", document_id, response.status_code, response.text[:500])
    done = response.json()
    unit_confirmed = [s["field"] for s in done["skipped"]
                      if s.get("reason") == "flagged" and set(s.get("warning_codes", [])) == {"unit_ambiguous"}]
    if unit_confirmed:
        again = await api.ok("POST", f"{BASE}/{eng}/documents/{document_id}/accept-all",
                             json={"include_flagged": True, "field_keys": unit_confirmed})
        done = {**done, "accepted": done["accepted"] + again["accepted"], "unit_confirmed": again["accepted"]}
    return done


async def _build(hand_placement: dict[str, str] | None, approaches: tuple[str, ...], setup: dict[str, Any]
                 ) -> dict[str, Any]:
    engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
    app = create_app(Settings(environment="test", git_sha="t", ALLOWED_ORIGINS=ORIGIN))  # type: ignore[call-arg]
    sessionmaker = db.build_sessionmaker(engine)

    async def session_dep() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session, session.begin():
            yield session

    app.dependency_overrides[db.get_db_session] = session_dep
    app.dependency_overrides[db.get_sessionmaker_dependency] = lambda: sessionmaker
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver",
                                     cookies={SESSION_COOKIE: TOKEN}) as client:
            api = Api(client)
            created = await api.call("POST", BASE, json={
                "name": "Halvorsen FY2025 GHG inventory", "client_name": COMPANY,
                "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31", "settings": setup})
            assert created.status_code == 201, created.text
            eng = created.json()["id"]
            await _accept_methodology(eng)
            uploaded: dict[str, dict] = {}
            for path in sorted(DOCUMENTS.iterdir()):
                mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                uploaded[path.name] = await api.ok("POST", f"{BASE}/{eng}/documents/upload",
                                                   files={"file": (path.name, path.read_bytes(), mime)})
                time.sleep(0.01)  # distinct upload times
            reads: dict[str, dict] = {}
            for name, doc in uploaded.items():  # the real rule readers: one processing run per document
                document_id = doc["document_id"]
                run = await api.ok("POST", f"/api/v1/documents/{document_id}/processing-runs", json={})
                latest = await api.call("GET", f"/api/v1/documents/{document_id}/extraction-result/latest")
                reads[name] = {"run": run, "result": latest.json() if latest.status_code == 200 else {"items": []}}
            # A file that holds other files (an e-mail with an attachment) is split: each part is a document of its
            # own, read like any other.
            children: dict[str, dict] = {}
            for item in (await api.ok("GET", f"{BASE}/{eng}/documents"))["items"]:
                if item["file_name"] not in uploaded:
                    children[item["file_name"]] = item
                    document_id = item["document_id"]
                    run = await api.ok("POST", f"/api/v1/documents/{document_id}/processing-runs", json={})
                    latest = await api.call("GET", f"/api/v1/documents/{document_id}/extraction-result/latest")
                    reads[item["file_name"]] = {"run": run, "result": latest.json() if latest.status_code == 200
                                                else {"items": []}}
            everything = {**uploaded, **children}
            accepted = {name: await _accept_all(api, eng, doc["document_id"])
                        for name, doc in everything.items() if reads[name]["result"].get("items")}
            world: dict[str, Any] = {
                "engagement_id": eng, "uploaded": uploaded, "children": children, "reads": reads,
                "accepted": accepted,
                "documents": await api.ok("GET", f"{BASE}/{eng}/documents"), **await _snapshot(api, eng)}
            if hand_placement:
                placed = {}
                for name, facility_id in hand_placement.items():
                    done = await api.call("POST", f"{BASE}/{eng}/documents/{uploaded[name]['document_id']}/facility",
                                          json={"facility_id": facility_id})
                    placed[name] = done.status_code
                world["hand_placed"] = {"http": placed, **await _snapshot(api, eng)}
            # A snapshot under each consolidation approach, accepted on Methodology review one after another.
            for approach in approaches:
                await _accept_approach(eng, approach)
                world.setdefault("approaches", {})[approach] = await _snapshot(api, eng)
            return world
    finally:
        await engine.dispose()


def build_world(hand_placement: dict[str, str] | None = None, approaches: tuple[str, ...] = (),
                setup: dict[str, Any] | None = None) -> dict[str, Any]:
    limiter.reset()
    asyncio.run(_seed())
    sync_engine = create_engine(to_sync_url(APP_URL or ""), pool_size=4, max_overflow=0)
    files = PostgresFileStore(cache_dir=Path(tempfile.mkdtemp(prefix="halvorsen-cache-")), engine=sync_engine)
    uploads = DocumentUploadService(storage_service=files, document_repository=PostgresDocumentRepository(sync_engine))
    pipeline = PipelineOrchestrationService(
        pipeline_repository=PostgresPipelineRunRepository(sync_engine),
        extraction_result_repository=PostgresExtractionResultRepository(sync_engine))
    original = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service,
                documents_api.current_run_repository())
    documents_api.configure_services(upload_service=uploads, pipeline_service=pipeline, storage_service=files,
                                     run_repository=ProcessingRunRepository(sync_engine))
    try:
        return asyncio.run(_build(hand_placement, approaches, setup or SETUP))
    finally:
        documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                         storage_service=original[2], run_repository=original[3])
        sync_engine.dispose()
