"""PRO-135 through the real app on Postgres: random accepts, edits, typed values, rejects, values and records added and
deleted by hand, re-reads that renumber the records and find dates elsewhere on the page, saves from a page opened
before a re-read, and "Accept all". A model that knows which row of the file each
decision was made on says what must hold after every step: each decision is on its own row, or on none while the read
does not have the row."""

from __future__ import annotations

import asyncio
import io
import json
import os
import random
import re
import tempfile
from collections import Counter
from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.core import db
from backend.app.core.config import Settings
from backend.app.core.db import to_sync_url
from backend.app.core.rate_limit import limiter
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.main import create_app
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.repositories.extraction_result_repository import PostgresExtractionResultRepository
from backend.app.repositories.pipeline_repository import PostgresPipelineRunRepository
from backend.app.repositories.processing_run_repository import ProcessingRunRepository
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services import stationary_combustion_extractor as reader
from backend.app.services.postgres_file_store import PostgresFileStore
from backend.app.services.reviewed_evidence import items_with_added
from backend.app.services.sessions import SESSION_COOKIE
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.tests.db import _halvorsen_world as world

pytest.importorskip("asyncpg")

pytestmark = pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") and os.environ.get("TEST_APP_DATABASE_URL")),
    reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set",
)

SEEDS = range(4)
STEPS = 25
FIELDS = ("activity_quantity", "fuel_type", "activity_unit", "service_period_start", "service_period_end")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NEW_READER = StationaryCombustionExtractor._is_row_without_quantity
SECOND_READ = reader.SECOND_READ_MAX_ROWS


def _workbook(rng: random.Random, dated: bool) -> bytes:
    """Two sites with the same months and, half the time, the same figures; one or two months left blank. A table of
    months, or one of dated periods (its dates have cells of their own)."""

    book = openpyxl.Workbook()
    book.remove(book.active)
    same = rng.random() < 0.5
    for number, site in enumerate(("North", "South"), start=1):
        sheet = book.create_sheet(site)
        sheet.append([*(["Start date", "End date"] if dated else ["Month"]), "Natural Gas Usage (therms)", "Cost"])
        blank = set(rng.sample(range(2, 7), rng.choice([0, 1, 1, 2]) if number == 1 else rng.choice([0, 1])))
        for month in range(1, 7):
            quantity = None if month in blank else 1000 + month if same else number * 1000 + month
            when = ([date(2025, month, 1).isoformat(), date(2025, month, 28).isoformat()] if dated
                    else [date(2025, month, 1).strftime("%B %Y")])
            sheet.append([*when, quantity, "$5.00"])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _rows(items: list[dict[str, Any]]) -> dict[str, tuple[str, int, str]]:
    """Candidate id -> (sheet, row, field): the row of the file each read item belongs to, from the record's cells."""

    cells: dict[Any, Counter[tuple[str, int]]] = {}
    for item in items:
        ref = item.get("source_reference") or {}
        found = re.fullmatch(r"[A-Z]+(\d+)", str(ref.get("cell_or_range")))
        if found and int(found[1]) > 1:  # row 1 is the header every record shares
            cells.setdefault(item.get("record_index"), Counter())[str(ref.get("sheet_name")), int(found[1])] += 1
    order: dict[str, list[Any]] = {}  # sheet -> its records as read, top to bottom
    for index, sheet in sorted({(i.get("record_index"), str(i["source_reference"]["sheet_name"]))
                                for i in items if i["field_name"] == "facility_name"}):
        order.setdefault(sheet, []).append(index)
    where: dict[Any, tuple[str, int]] = {}
    for sheet, records in order.items():
        known = {at: cells[index].most_common(1)[0][0][1] for at, index in enumerate(records) if index in cells}
        for at, index in enumerate(records):  # an empty row has no cell of its own: counted from a row that has one
            near = min(known, key=lambda k: abs(k - at))
            where[index] = sheet, known[near] + at - near
    return {str(i["candidate_id"]): (*where[i["record_index"]], str(i["field_name"])) for i in items}


EXTRACT = StationaryCombustionExtractor.extract


def _moved(fields: set[str]) -> Any:
    """The reader, finding the named values on another column of their row (a date printed twice)."""

    def extract(self: Any, parser_output: dict, targets: Any, evidence_id: str) -> Any:
        outcome = EXTRACT(self, parser_output, targets, evidence_id)
        for candidate in outcome.candidates:
            ref = candidate.get("source_reference") or {}
            found = re.fullmatch(r"[A-Z]+(\d+)", str(ref.get("cell_or_range")))
            if candidate.get("field_name") in fields and found and int(found[1]) > 1:
                candidate["source_reference"] = {**ref, "cell_or_range": f"Z{found[1]}"}
        return outcome

    return extract


class _Run:
    def __init__(self, api: Any, rng: random.Random, engagement: str) -> None:
        self.api, self.rng, self.engagement = api, rng, engagement
        self.standing: dict[tuple[str, int, str], tuple[str, Any]] = {}  # (sheet, row, field) -> the decision on it
        self.hand: dict[str, dict[str, Any]] = {}  # added record -> its quantity and decision
        self.old_reader = False
        self.done: list[str] = []
        self.opened: tuple[list[dict[str, Any]], dict[str, tuple[str, int, str]]] | None = None  # a page from before

    async def read(self) -> None:
        StationaryCombustionExtractor._is_row_without_quantity = (
            (lambda *_a, **_k: False) if self.old_reader else NEW_READER)  # the old reader skips blank rows
        reader.SECOND_READ_MAX_ROWS = 0 if self.old_reader else SECOND_READ  # and it read a file once (PRO-137)
        # one date only: an empty row has nothing else of its own, and with both moved it cannot be told
        StationaryCombustionExtractor.extract = _moved(self.rng.choice([set(), {"service_period_end"}]))
        await self.api.ok("POST", f"/api/v1/documents/{self.document}/processing-runs", json={})

    async def look(self) -> None:
        latest = await self.api.ok("GET", f"/api/v1/documents/{self.document}/extraction-result/latest")
        self.items = latest["items"]
        self.rows = _rows(self.items)
        self.reviews = await self.api.ok("GET", f"/api/v1/documents/{self.document}/reviews")
        assert "read_trail" not in json.dumps([latest, self.reviews])

    async def decide(self) -> None:
        items, rows = self.items, self.rows
        if self.opened is not None and self.rng.random() < 0.3:
            items, rows = self.opened
            self.done.append("old page:")
        item = self.rng.choice([i for i in items if i["field_name"] in FIELDS])
        field = item["field_name"]
        kind = "edited" if item.get("normalized_value") is None else self.rng.choice(["accepted", "edited", "rejected"])
        value = None
        if kind == "edited":
            value = {"activity_quantity": self.rng.randint(1, 900), "fuel_type": self.rng.choice(["diesel", "propane"]),
                     "activity_unit": "therms", "service_period_start": "2025-02-01",
                     "service_period_end": "2025-02-28"}[field]
        # a page loaded before the server named its reads: only a value with a cell of its own can then be told
        if field == "activity_quantity" and item.get("normalized_value") is not None and self.rng.random() < 0.3:
            item = {k: v for k, v in item.items() if k != "read_at"}
        response = await self.api.call(
            "PUT", f"/api/v1/evidence/{item['evidence_id']}/fields/{field}/review",
            json={"candidate": item, "decision": kind, "reviewed_value": value, "reviewer_note": "checked",
                  "reviewed_unit": item.get("unit") or ("therms" if field == "activity_quantity" else None)})
        if response.status_code == 200:
            self.standing[rows[item["candidate_id"]]] = (kind, response.json()["reviewed_value"])
            self.done.append(f"{kind} {rows[item['candidate_id']]}")

    async def add_to_a_read_record(self) -> None:
        item = self.rng.choice([i for i in self.items if i["field_name"] == "activity_quantity"])
        sheet, row, _ = self.rows[item["candidate_id"]]
        response = await self.api.call("POST", f"/api/v1/documents/{self.document}/added-values", json={
            "field_name": "meter_number", "record_index": item["record_index"], "value": f"M-{sheet}-{row}",
            "reviewer_note": "checked"})
        if response.status_code == 201:
            self.standing[sheet, row, "meter_number"] = ("edited", f"M-{sheet}-{row}")
            self.done.append(f"add meter {sheet} {row}")

    async def add_a_record(self) -> None:
        quantity = self.rng.randint(1, 900)
        saved = await self.api.ok("POST", f"/api/v1/documents/{self.document}/added-values", json={
            "field_name": "activity_quantity", "record_index": "new", "value": quantity, "unit": "therms"})
        self.hand[saved["added_record"]] = {"quantity": quantity, "id": saved["review_decision_id"]}
        self.done.append(f"add record {quantity}")

    async def delete_a_record(self) -> None:
        if self.hand:
            gone = self.hand.pop(self.rng.choice(sorted(self.hand)))
            await self.api.ok("DELETE", f"/api/v1/documents/{self.document}/added-values/{gone['id']}")
            self.done.append(f"delete record {gone['quantity']}")

    async def re_read(self) -> None:
        self.opened = self.items, self.rows
        self.old_reader = not self.old_reader
        await self.read()
        self.done.append(f"re-read old={self.old_reader}")

    async def accept_all(self) -> None:
        before = {r["review_decision_id"] for r in self.reviews}
        await self.api.ok("POST", f"{world.BASE}/{self.engagement}/documents/{self.document}/accept-all", json={})
        self.done.append("accept all")
        for new in await self.api.ok("GET", f"/api/v1/documents/{self.document}/reviews"):
            key = self.rows.get(new["candidate_id"])
            if new["review_decision_id"] not in before and key and key[2] in FIELDS:
                assert key not in self.standing, f"Accept all decided {key} again after {self.done}"
                self.standing[key] = ("accepted", new["reviewed_value"])

    def check(self) -> None:
        live = [r for r in self.reviews if r["live"]]
        got = {self.rows[cid]: (r["decision"], r["reviewed_value"]) for r in live
               if not r["added_record"] and r["field_name"] in FIELDS
               and (cid := r.get("applies_to_candidate_id", r["candidate_id"])) in self.rows}
        visible = {(sheet, row) for sheet, row, _ in self.rows.values()}
        expected = {k: v for k, v in self.standing.items() if k[:2] in visible and k[2] in FIELDS}
        assert got == expected, self.done
        hand = {r["added_record"]: r["reviewed_value"] for r in live
                if r["added_record"] and r["field_name"] == "activity_quantity"}
        assert hand == {identity: h["quantity"] for identity, h in self.hand.items()}, self.done
        with scoped(S1Scope.tenant(world.ORG)):
            read = documents_api.current_pipeline_service().list_extraction_results_by_document(self.document)[-1]
        placed = items_with_added(read["items"], self.reviews)
        where = {i["record_index"]: self.rows[i["candidate_id"]][:2] for i in self.items}
        meters = {where[i["record_index"]]: i["candidate_id"] for i in placed if i["field_name"] == "meter_number"
                  and i["record_index"] in where}
        values = {r["candidate_id"]: r["reviewed_value"] for r in live if r["field_name"] == "meter_number"}
        assert {(*at, "meter_number"): values.get(cid) for at, cid in meters.items()} == {
            k: v[1] for k, v in self.standing.items() if k[2] == "meter_number" and k[:2] in visible}, self.done


async def _play(seed: int) -> Counter[str]:
    rng = random.Random(seed)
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
            engagement = (await api.ok("POST", world.BASE, json={
                "name": "FY2025", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                "settings": {"facilities": [{"facilityId": "F1", "name": "North"}]}}))["id"]
            await world._accept_methodology(engagement)
            run = _Run(api, rng, engagement)
            run.document = (await api.ok("POST", f"{world.BASE}/{engagement}/documents/upload",
                                         files={"file": ("gas.xlsx", _workbook(rng, seed % 2 == 1), XLSX)}))["document_id"]
            run.old_reader = rng.random() < 0.5
            await run.read()
            await run.look()
            steps = (run.decide, run.add_to_a_read_record, run.add_a_record, run.delete_a_record, run.re_read,
                     run.accept_all)
            for _ in range(STEPS):
                await rng.choices(steps, weights=(12, 3, 2, 2, 3, 1))[0]()
                await run.look()
                run.check()
            await api.ok("GET", f"{world.BASE}/{engagement}/recalculation")
            return Counter(step.split()[0] for step in run.done)
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
def app_on_postgres() -> Any:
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
        yield
    finally:
        documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                         storage_service=original[2], run_repository=original[3])
        StationaryCombustionExtractor._is_row_without_quantity = NEW_READER
        reader.SECOND_READ_MAX_ROWS = SECOND_READ
        StationaryCombustionExtractor.extract = EXTRACT
        sync_engine.dispose()


@pytest.mark.parametrize("seed", SEEDS)
def test_every_decision_stays_on_its_row(app_on_postgres: Any, seed: int) -> None:
    limiter.reset()
    steps = asyncio.run(_play(seed))
    assert sum(steps.values()) > STEPS / 2  # the run did something
