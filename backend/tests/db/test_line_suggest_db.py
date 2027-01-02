"""PRO-97: the line suggestion through the real app and Postgres RLS, with a fake AI and the parser replaced: the
first run happens once, later ones only when asked, saved work keeps its lines, and no response holds what was read or
checked.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from backend.app.api import line_suggest as api
from backend.app.api import methodology_review as review
from backend.app.core import db
from backend.app.services.postgres_file_store import PostgresFileStore
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.repositories.pipeline_repository import PostgresPipelineRunRepository
from backend.app.repositories.extraction_result_repository import PostgresExtractionResultRepository
from backend.app.repositories.processing_run_repository import ProcessingRunRepository
from backend.app.core.db import to_sync_url
from backend.app.api import documents as documents_api
from backend.app.services import methodology_prefill as mp
from backend.tests.db.test_engagements import (  # noqa: F401
    APP_URL, BASE, ORG_A, ORG_B, _admin, call, create, pytestmark, seeded)
from backend.tests.db.test_methodology_prefill_db import run_now
from backend.tests.services.test_line_suggest import FakeClient, level, line, settings, workbook

ON = settings()
GAS = "stationary:natural-gas"
SHEETS = {"Plant 1": [["Natural gas therms", "100"]], "Plant 2": [["Natural gas therms", "250"]],
          "Summary": [["Natural gas total", "350"]]}
FACILITIES = [{"name": "Plant 1"}, {"name": "Plant 2"}]


def _reply(docs: list[Any], split: str = "facility") -> list[dict[str, Any]]:
    lines = [line(docs, "Plant 1", ("100", "therms | 100")), line(docs, "Plant 2", ("250", "therms | 250"))]
    return [level(docs, split, lines if split == "facility" else [], shows="Sheet tab: Plant 1",
                  total=("350", "total | 350"))]


@pytest.fixture(autouse=True)
def stores(tmp_path: Path) -> Iterator[None]:
    """The documents and their reads from Postgres, as deployed (the tests' default is local files)."""

    engine = create_engine(to_sync_url(APP_URL or ""), pool_size=4, max_overflow=0)
    files = PostgresFileStore(cache_dir=tmp_path, engine=engine)
    original = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service,
                documents_api.current_run_repository())
    documents_api.configure_services(
        upload_service=DocumentUploadService(storage_service=files,
                                             document_repository=PostgresDocumentRepository(engine)),
        pipeline_service=PipelineOrchestrationService(
            pipeline_repository=PostgresPipelineRunRepository(engine),
            extraction_result_repository=PostgresExtractionResultRepository(engine)),
        storage_service=files, run_repository=ProcessingRunRepository(engine))
    try:
        yield
    finally:
        documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                         storage_service=original[2], run_repository=original[3])
        engine.dispose()


@pytest.fixture
def ai(monkeypatch: pytest.MonkeyPatch) -> FakeClient:
    docs = [workbook(SHEETS)]
    fake = FakeClient(_reply(docs))
    monkeypatch.setattr(review, "new_client", lambda s: fake)
    monkeypatch.setattr(review, "_start_background", run_now)
    monkeypatch.setattr(review, "get_settings", lambda: ON)
    monkeypatch.setattr(api, "get_settings", lambda: ON)
    monkeypatch.setattr(mp, "read_documents", lambda candidates, **kw: [
        dataclasses.replace(docs[0], document_id=str(c["document_id"])) for c in candidates])
    return fake


def put_document(engagement_id: str, document_id: str, org: Any = ORG_A) -> None:
    """A summary document that has been read: in Block 1."""

    record = {"document_id": document_id, "evidence_id": document_id, "engagement_id": engagement_id,
              "org_id": str(org), "file_name": f"{document_id}.xlsx", "content_sha256": f"sha-{document_id}",
              "processing_status": "processed"}
    result = {"document_id": document_id, "evidence_id": document_id, "org_id": str(org),
              "pipeline_run_id": f"run-{document_id}", "canonical_type_id": "CT-GHG-WORKBOOK", "items": []}
    asyncio.run(_admin(
        "INSERT INTO s1_documents (org_id, document_id, engagement_id, evidence_id, processing_status, content_sha256, "
        "record) VALUES ($1, $2, $3, $2, 'processed', $4, $5::jsonb)", org, document_id, engagement_id,
        record["content_sha256"], json.dumps(record)))
    asyncio.run(_admin(
        "INSERT INTO s1_extraction_results (org_id, pipeline_run_id, document_id, evidence_id, record) "
        "VALUES ($1, $2, $3, $3, $4::jsonb)", org, f"run-{document_id}", document_id, json.dumps(result)))


def automatic(engagement_id: str) -> str | None:
    async def go() -> str | None:
        engine = db.create_engine(APP_URL or "", pool_size=4, max_overflow=2)
        try:
            return await api.run_automatic(str(ORG_A), engagement_id, db.build_sessionmaker(engine), ON)
        finally:
            await engine.dispose()

    return asyncio.run(go())


def new_engagement() -> str:
    return create(settings={"facilities": FACILITIES, "assuranceLevel": "Limited"})["id"]


def stored(engagement_id: str) -> dict[str, Any]:
    rows = asyncio.run(_admin("SELECT settings::text AS s FROM engagements WHERE id = $1", engagement_id))
    return json.loads(rows[0]["s"])


def anchors(engagement_id: str) -> list[str]:
    return [ln["anchor_id"] for ln in stored(engagement_id)["calculationLines"]["levels"][GAS]["lines"]]


def tree(engagement_id: str) -> dict[str, Any]:
    response = call("GET", f"{BASE}/{engagement_id}/evidence-tree")
    assert response.status_code == 200, response.text
    return response.json()


def test_the_first_run_happens_once_and_later_ones_only_when_asked(ai: FakeClient) -> None:
    eid = new_engagement()
    put_document(eid, "DOC-1")
    assert "line_suggestion" not in tree(eid)  # nothing has run: nothing to ask
    assert automatic(eid) == "ok"
    plan = stored(eid)["calculationLines"]
    assert len(anchors(eid)) == 2 and plan["ran_at"] and plan["read_documents"] == ["sha-DOC-1"]
    assert automatic(eid) is None and len(ai.calls) == 1
    checks = asyncio.run(_admin("SELECT payload::text AS p FROM workpaper_items WHERE engagement_id = $1 "
                                "AND kind = 'line_plan' AND item_key = 'run'", eid))
    assert "level_total" in checks[0]["p"]
    for path in (f"{BASE}/{eid}", f"{BASE}/{eid}/evidence-tree", f"{BASE}/{eid}/workpaper"):
        answer = call("GET", path).text
        assert "level_total" not in answer and "line_totals" not in answer and '"checks"' not in answer
    assert "line_suggestion" not in tree(eid)

    put_document(eid, "DOC-2")
    assert tree(eid)["line_suggestion"] == {"state": "ask"}
    assert call("POST", f"{BASE}/{eid}/evidence-lines/suggest/dismiss").status_code == 200
    assert "line_suggestion" not in tree(eid) and stored(eid)["calculationLines"]["dismissed"] == ["sha-DOC-2"]

    put_document(eid, "DOC-3")
    assert tree(eid)["line_suggestion"] == {"state": "ask"}
    asked = call("POST", f"{BASE}/{eid}/evidence-lines/suggest")
    assert asked.status_code == 200 and asked.json() == {"state": "started"}, asked.text
    assert "line_suggestion" not in tree(eid) and len(ai.calls) == 2
    assert "sha-DOC-3" in stored(eid)["calculationLines"]["read_documents"]


def test_a_level_2_with_reviewer_work_keeps_its_lines_on_a_later_run(ai: FakeClient) -> None:
    eid = new_engagement()
    put_document(eid, "DOC-1")
    assert automatic(eid) == "ok"
    before = stored(eid)["calculationLines"]["levels"]
    key = f"s1:stationary:natural-gas:{anchors(eid)[0]}"
    asyncio.run(_admin("INSERT INTO engagement_signoffs (org_id, engagement_id, target_type, target_key, action, "
                       "seq_no, name, initials) VALUES ($1, $2, 'calc_line', $3, 'signed', 1, 'R', 'R')",
                       ORG_A, eid, key))
    ai.replies = [_reply([workbook(SHEETS)], "company")]
    assert call("POST", f"{BASE}/{eid}/evidence-lines/suggest").json() == {"state": "started"}
    assert len(ai.calls) == 2 and stored(eid)["calculationLines"]["levels"] == before
    asyncio.run(_admin("TRUNCATE engagement_signoffs"))
    assert call("POST", f"{BASE}/{eid}/evidence-lines/suggest").json() == {"state": "started"}
    assert anchors(eid) == ["company"]  # with no work left it is an ordinary plan


def test_an_automatic_run_never_moves_a_level_2_an_existing_engagement_keeps(ai: FakeClient) -> None:
    eid = new_engagement()
    put_document(eid, "DOC-1")
    asyncio.run(_admin("UPDATE engagements SET lines_before_0062 = jsonb_build_array($2::text) WHERE id = $1", eid, GAS))
    assert automatic(eid) == "ok"
    assert GAS not in stored(eid)["calculationLines"]["levels"]
    assert "linesBefore0062" not in stored(eid)  # its own column: saving the plan neither copies nor drops it


def test_the_switch_off_a_foreign_document_and_a_failed_read_write_no_plan(ai: FakeClient) -> None:
    eid = new_engagement()
    put_document(eid, "DOC-OTHER", ORG_B)  # another organization's row under this engagement is never read
    assert automatic(eid) == "nothing_to_read" and not ai.calls
    put_document(eid, "DOC-1")
    ai.replies = [RuntimeError("down")]
    assert automatic(eid) == "failed" and "calculationLines" not in stored(eid)
    asyncio.run(_admin("UPDATE organizations SET auto_read_summaries = false WHERE id = $1", ORG_A))
    assert automatic(eid) is None and len(ai.calls) == 1


# --- PRO-199: who asked, and what Sustentra's AI did ------------------------------------------------------------------
def test_the_activity_log_says_a_person_asked_and_finds_the_ai_under_who(ai: FakeClient) -> None:
    from backend.tests.db.test_activity_log_page import page

    engagement_id = new_engagement()
    put_document(engagement_id, "DOC-1")
    assert automatic(engagement_id) == "ok"
    put_document(engagement_id, "DOC-3")
    assert call("POST", f"{BASE}/{engagement_id}/evidence-lines/suggest").status_code == 200
    got = [r for r in page(engagement_id, "?who=ai")["items"] if "calculation line" in r["action"]]
    assert [(r["who"]["kind"], r["action"][:5]) for r in got] == [("team", "Asked"), ("system", "Sugge")], got
    assert got[0]["action"] == "Asked Sustentra's AI to suggest calculation lines"
    asyncio.run(_admin("UPDATE audit_logs SET metadata = metadata || '{\"outcome\": \"failed\"}' "
                       "WHERE event_type = 'line_suggestion' AND actor_user_id IS NOT NULL"))
    top = page(engagement_id, "?who=ai")["items"][0]
    assert top["action"] == "Asked Sustentra's AI to suggest calculation lines"
    assert top["detail"].startswith("Could not finish calculation line suggestions")
