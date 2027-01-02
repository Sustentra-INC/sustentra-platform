# ruff: noqa: F811
"""The same bytes in one engagement are one group with one counting document, whatever fails and in any order: totals
through the real app and Postgres RLS. Invented data.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from backend.app.api import documents as documents_api
from backend.app.api import reviews as reviews_api
from backend.app.core.db import to_sync_url
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.repositories.extraction_result_repository import PostgresExtractionResultRepository
from backend.app.repositories.pipeline_repository import PostgresPipelineRunRepository
from backend.app.repositories.processing_run_repository import ProcessingRunRepository
from backend.app.repositories.review_repository import PostgresReviewDecisionRepository
from backend.app.services import client_portal_service as portal_service
from backend.app.services import evidence_cache
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.postgres_file_store import PostgresFileStore
from backend.app.services.review_decision_service import ReviewDecisionService
from backend.tests.db._evidence_scale import _insert
from backend.tests.db.test_client_portal import (  # noqa: F401 - `clear_mail` and `seeded` are autouse fixtures
    BASE,
    DANA,
    PORTAL,
    _send,
    _upload_once,
    clear_mail,
    engagement_with_contacts,
    invited_client,
    pytestmark,
    req,
    rows,
    seeded,
)
from backend.tests.db.test_engagements import ADMIN_URL, APP_URL, ORG_A
from backend.tests.db.test_request_replies import pdf_file
from backend.tests.services.test_calculation_lines import KC, _gas
from backend.tests.services.test_split_mixed_tables import WIDE_MERGES, XLSX, wide_rows, workbook

ONE = pytest.approx(5.31145)  # the one gas bill, in tonnes CO2e
SHA = hashlib.sha256(pdf_file("bill.pdf")[1]).hexdigest()


@pytest.fixture(autouse=True)
def stores(tmp_path: Path) -> Iterator[None]:
    engine = create_engine(to_sync_url(APP_URL or ""), pool_size=8, max_overflow=0)
    original = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service,
                documents_api.current_run_repository(), reviews_api.current_service())
    rows("TRUNCATE s1_documents, s1_document_files, s1_extraction_results, s1_review_decisions, s1_pipeline_runs, "
         "s1_processing_runs")
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    files = PostgresFileStore(cache_dir=tmp_path / "cache", engine=engine)
    documents_api.configure_services(
        upload_service=DocumentUploadService(storage_service=files,
                                             document_repository=PostgresDocumentRepository(engine)),
        pipeline_service=PipelineOrchestrationService(
            pipeline_repository=PostgresPipelineRunRepository(engine),
            extraction_result_repository=PostgresExtractionResultRepository(engine)),
        storage_service=files, run_repository=ProcessingRunRepository(engine))
    reviews_api.configure_service(ReviewDecisionService(repository=PostgresReviewDecisionRepository(engine)))
    yield
    documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                     storage_service=original[2], run_repository=original[3])
    reviews_api.configure_service(original[4])
    engine.dispose()


def setup() -> tuple[str, str]:
    engagement, ids = engagement_with_contacts()
    token = invited_client(engagement, ids[DANA["email"]])
    rows("UPDATE engagements SET reporting_period_start='2025-01-01', reporting_period_end='2025-12-31', "
         "settings = settings || $2::jsonb WHERE id=$1::uuid", engagement, json.dumps({"facilities": [KC]}))
    line = req("POST", f"{BASE}/{engagement}/evidence-lines", body={
        "category": "stationary", "level2": "natural-gas", "level2_label": "Natural gas", "anchor_kind": "facility",
        "anchor_id": "fac-kc01", "label": "Kansas City Plant"})
    assert line.status_code == 201, line.text
    return engagement, token


def files_of(engagement: str) -> list[Any]:
    return rows("SELECT document_id AS id, exact_duplicate_of AS of, processing_status AS status, content_sha256 AS "
                "sha FROM s1_documents WHERE engagement_id=$1 ORDER BY seq", engagement)


def counting(engagement: str) -> list[str]:
    return [f["id"] for f in files_of(engagement) if not f["of"]]


def total(engagement: str) -> float | None:
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    response = req("GET", f"{BASE}/{engagement}/recalculation")
    assert response.status_code == 200, response.text
    return ((response.json()["scope_totals"] or {}).get("scope1") or {}).get("total_co2e")


def team(engagement: str, token: str = "a_member") -> str:
    response = req("POST", f"{BASE}/{engagement}/documents/upload", token, files=[pdf_file("bill.pdf")],
                   file_field="file")
    assert response.status_code == 200, response.text
    return response.json()["document_id"]


def client(engagement: str, token: str) -> str:
    response = _upload_once(engagement, token, str(uuid.uuid4()))
    assert response.status_code == 201, response.text
    return response.json()["items"][0]["id"]


def place(engagement: str, document: str) -> None:
    """A reviewer moves a file the client sent onto the gas line."""

    if rows("SELECT 1 FROM workpaper_items WHERE engagement_id=$1::uuid AND kind='document' AND item_key=$2",
            engagement, document):
        req("POST", f"{BASE}/{engagement}/documents/{document}/placements",
            body={"from": "supporting:client_uploads", "to": "s1:stationary:natural-gas:fac-kc01"})


def values(engagement: str, document: str, therms: int = 100) -> None:
    """The file is read and a person accepts its figures: the same figures for every file, as the bytes are the same."""

    found = rows("SELECT evidence_id, org_id FROM s1_documents WHERE document_id=$1", document)[0]
    shared = {"document_id": document, "evidence_id": found["evidence_id"], "org_id": str(found["org_id"])}
    items, decisions = [], []
    for name, (value, unit) in _gas(therms, "2025-01-01", "2025-12-31").items():
        item = {"candidate_id": f"{document}:1:{name}", "field_name": name, "normalized_value": value, "unit": unit,
                "source_reference": {"document_id": document, "page_number": 1}}
        items.append(item)
        decisions.append({**shared, "review_decision_id": f"rd-{item['candidate_id']}",
                          "candidate_id": item["candidate_id"], "field_name": name, "decision": "accepted",
                          "reviewed_value": value, "reviewed_unit": unit, "reviewer_id": "r@acme.test",
                          "reviewed_at": "2026-06-01T00:00:00Z", "candidate_snapshot": item})
    engine = create_engine(to_sync_url(ADMIN_URL or ""))
    with engine.begin() as c:
        _insert(c, "s1_extraction_results", ("pipeline_run_id", "document_id", "evidence_id"),
                [{**shared, "pipeline_run_id": f"run-{document}", "canonical_type_id": "CT-S1-FUELQTY",
                  "status": "completed", "items": items, "created_at": "2026-05-01T00:00:00+00:00"}])
        _insert(c, "s1_review_decisions",
                ("review_decision_id", "candidate_id", "evidence_id", "document_id", "field_name"), decisions)
    engine.dispose()
    place(engagement, document)


def withdraw(engagement: str, document: str) -> None:
    found = rows("SELECT payload::text AS p FROM workpaper_items WHERE engagement_id=$1::uuid AND kind='document' "
                 "AND item_key=$2", engagement, document)
    payload = json.loads(found[0]["p"]) if found else {}
    response = req("PUT", f"{BASE}/{engagement}/workpaper-items/document/{document}",
                   body={"payload": {**payload, "disposition": "withdrawn", "documentId": document}})
    assert response.status_code == 200, response.text


def read_again(document: str) -> None:
    response = req("POST", f"/api/v1/documents/{document}/processing-runs", body={})
    assert response.status_code in (200, 202), response.text


def filing_fails(monkeypatch: pytest.MonkeyPatch, before: Any = None) -> None:
    """The next client upload stores its file and then fails; ``before`` runs while it is stored and not yet undone."""

    real = portal_service.file_in_client_inbox

    async def fail(*args: Any, **kwargs: Any) -> None:
        monkeypatch.setattr(portal_service, "file_in_client_inbox", real)
        if before:
            await before()
        raise RuntimeError("filing failed")

    monkeypatch.setattr(portal_service, "file_in_client_inbox", fail)


def failed_upload(engagement: str, token: str, monkeypatch: pytest.MonkeyPatch) -> str:
    filing_fails(monkeypatch)
    assert _upload_once(engagement, token, str(uuid.uuid4())).status_code == 503
    return files_of(engagement)[-1]["id"]


def as_before_this_version(document: str) -> None:
    """A failed upload as staging stored it: marked failed, its hash kept, no discard mark."""

    rows("UPDATE s1_documents SET processing_status='failed', record = (record - 'upload_discarded') || "
         "'{\"processing_status\":\"failed\"}' WHERE document_id=$1", document)


@pytest.mark.parametrize("old", [False, True], ids=["discarded", "older-data"])
def test_a_failed_upload_sent_again_is_one_document_with_one_figure(monkeypatch: pytest.MonkeyPatch, old: bool) -> None:
    engagement, token = setup()
    failed = failed_upload(engagement, token, monkeypatch)
    assert files_of(engagement)[0]["sha"] == SHA  # kept
    if old:
        as_before_this_version(failed)
    again = client(engagement, token)
    values(engagement, again)
    assert again == failed and len(files_of(engagement)) == 1
    assert total(engagement) == ONE
    read_again(failed)  # the failed file read later is this same document
    assert counting(engagement) == [failed] and total(engagement) in (ONE, None)  # None while it is being read


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
def test_older_data_with_a_copy_of_a_failed_file_counts_once_in_any_withdraw_order(order: tuple[int, ...]) -> None:
    engagement, token = setup()
    first, second = team(engagement), team(engagement)
    as_before_this_version(first)
    values(engagement, second)
    assert total(engagement) == ONE  # the copy holds the only accepted figure, the failed file nothing
    third = client(engagement, token)
    assert third == first
    values(engagement, first)
    other = team(engagement)
    values(engagement, other)
    assert counting(engagement) == [first] and total(engagement) == ONE
    documents = [first, second, other]
    for index in order:
        assert total(engagement) in (ONE, None)
        withdraw(engagement, documents[index])
    assert total(engagement) is None
    read_again(first)  # read again after every withdrawal: still nothing twice
    assert total(engagement) is None


def test_a_copy_stored_while_the_upload_was_failing_becomes_the_counting_document(
        monkeypatch: pytest.MonkeyPatch) -> None:
    engagement, token = setup()
    theirs: list[str] = []

    async def teammate() -> None:
        response = await _send("POST", f"{BASE}/{engagement}/documents/upload", "a_member",
                               files=[pdf_file("bill.pdf")], file_field="file")
        theirs.append(response.json()["document_id"])

    filing_fails(monkeypatch, teammate)
    assert _upload_once(engagement, token, str(uuid.uuid4())).status_code == 503
    failed = files_of(engagement)[0]["id"]
    assert counting(engagement) == theirs
    values(engagement, theirs[0])
    assert total(engagement) == ONE
    values(engagement, client(engagement, token))  # the client tries again: a copy
    values(engagement, failed)
    read_again(failed)
    assert counting(engagement) == theirs and total(engagement) == ONE
    withdraw(engagement, failed)
    assert total(engagement) == ONE


@pytest.mark.parametrize("unused", [True, False], ids=["failed-upload", "failed-read-with-figures"])
def test_three_people_send_the_same_file_at_once(monkeypatch: pytest.MonkeyPatch, unused: bool) -> None:
    engagement, token = setup()
    if unused:
        first = failed_upload(engagement, token, monkeypatch)
    else:
        first = client(engagement, token)
        values(engagement, first)
        as_before_this_version(first)

    async def all_three() -> list[int]:
        def upload(who: str, path: str, **kw: Any) -> Any:
            return _send("POST", path, who, files=[pdf_file("bill.pdf")], **kw)

        answers = await asyncio.gather(
            upload("a_member", f"{BASE}/{engagement}/documents/upload", file_field="file"),
            upload("a_admin", f"{BASE}/{engagement}/documents/upload", file_field="file"),
            upload(token, f"{PORTAL}/engagements/{engagement}/uploads", data={"client_upload_id": str(uuid.uuid4())}))
        return [a.status_code for a in answers]

    assert asyncio.run(all_three()) == [200, 200, 201]
    assert counting(engagement) == [first]
    for found in files_of(engagement):
        if found["id"] != first or unused:
            values(engagement, found["id"])
    assert total(engagement) == ONE


def test_a_take_over_that_dies_leaves_everything_as_it_was(monkeypatch: pytest.MonkeyPatch) -> None:
    engagement, token = setup()
    failed_upload(engagement, token, monkeypatch)
    before = [dict(f) for f in files_of(engagement)]

    def dies(*args: Any) -> bool:
        raise RuntimeError("database")

    monkeypatch.setattr("backend.app.repositories.document_repository._used", dies)
    assert _upload_once(engagement, token, str(uuid.uuid4())).status_code == 503
    assert [dict(f) for f in files_of(engagement)] == before


@pytest.mark.parametrize("what", ["comment", "signoff-note", "decision-note", "task"])
def test_a_failed_file_that_a_person_wrote_on_stays_the_original(monkeypatch: pytest.MonkeyPatch, what: str) -> None:
    engagement, token = setup()
    failed = failed_upload(engagement, token, monkeypatch)
    org = rows("SELECT org_id FROM engagements WHERE id=$1::uuid", engagement)[0]["org_id"]
    if what == "comment":
        rows("INSERT INTO engagement_comments (org_id, engagement_id, target_type, target_key, body, author_name) "
             "VALUES ($1, $2::uuid, 'document', $3, 'Wrong meter?', 'R')", org, engagement, failed)
    elif what == "decision-note":
        response = req("PUT", f"{BASE}/{engagement}/workpaper-items/document/{failed}",
                       body={"payload": {"documentId": failed, "note": "Wrong meter?"}})
        assert response.status_code == 200, response.text
    elif what == "task":
        rows("INSERT INTO tasks (org_id, engagement_id, title, note, link, assignee_user_id, requested_by_user_id) "
             "SELECT $1, $2::uuid, 'Look', 'note', $3, id, id FROM users WHERE email='member@acme.test'",
             org, engagement, f"/documents/{failed}")
    else:
        rows("INSERT INTO engagement_signoffs (org_id, engagement_id, target_type, target_key, action, role, seq_no, "
             "name, initials, note) VALUES ($1, $2::uuid, 'summary_document', $3, 'signed', 'reviewer', 1, 'R', 'R', "
             "'seen')", org, engagement, failed)
    assert client(engagement, token) != failed
    assert counting(engagement) == [failed]


def read_without_accepting(engagement: str, document: str) -> None:
    """The file is read; nobody has accepted anything."""

    values(engagement, document)
    rows("DELETE FROM s1_review_decisions WHERE document_id=$1", document)
    rows("UPDATE s1_documents SET processing_status='processed', record = record || "
         "'{\"processing_status\":\"processed\"}' WHERE document_id=$1", document)


STEPS = ("withdraw-first", "send-again", "read-failed-again")


@pytest.mark.parametrize("order", list(itertools.permutations(STEPS)), ids=lambda order: ">".join(order))
@pytest.mark.parametrize("old", [False, True], ids=["discarded", "older-data"])
def test_a_failed_copy_never_takes_the_figure_away(monkeypatch: pytest.MonkeyPatch, order: tuple[str, ...],
                                                   old: bool) -> None:
    engagement, token = setup()
    first = team(engagement)
    values(engagement, first)
    failed = failed_upload(engagement, token, monkeypatch)
    if old:
        as_before_this_version(failed)
    withdrawn = sent_again = False
    for step in order:
        if step == "withdraw-first":
            withdraw(engagement, first)
            withdrawn = True
        elif step == "send-again":
            values(engagement, team(engagement))
            sent_again = True
        else:
            read_without_accepting(engagement, failed)
        # nothing counts only while the one accepted figure is withdrawn
        assert total(engagement) == (None if withdrawn and not sent_again else ONE), step
    assert total(engagement) == ONE


def test_a_teammates_file_withdrawn_and_sent_again_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    engagement, token = setup()
    theirs: list[str] = []

    async def teammate() -> None:
        response = await _send("POST", f"{BASE}/{engagement}/documents/upload", "a_member",
                               files=[pdf_file("bill.pdf")], file_field="file")
        theirs.append(response.json()["document_id"])

    filing_fails(monkeypatch, teammate)
    assert _upload_once(engagement, token, str(uuid.uuid4())).status_code == 503
    values(engagement, theirs[0])
    withdraw(engagement, theirs[0])
    assert total(engagement) is None
    values(engagement, team(engagement))
    assert total(engagement) == ONE


def test_a_late_retry_does_not_mark_the_document_that_took_its_place(monkeypatch: pytest.MonkeyPatch) -> None:
    engagement, token = setup()
    failed = failed_upload(engagement, token, monkeypatch)
    stale = rows("SELECT record->>'storage_uri' AS uri FROM s1_documents WHERE document_id=$1", failed)[0]["uri"]
    assert team(engagement) == failed  # the teammate's upload takes its place
    before = [dict(f) for f in files_of(engagement)]
    service = documents_api.current_upload_service()
    with scoped(S1Scope.tenant(ORG_A)):
        assert service.discard_upload(failed, stale) is False
    assert [dict(f) for f in files_of(engagement)] == before


def part_of(engagement: str, parent: str) -> str:
    """A document split off ``parent``, as a cut of its pages is stored: its own id and no content hash."""

    part = team(engagement)
    rows("UPDATE s1_documents SET content_sha256=NULL, exact_duplicate_of=NULL, parent_document_id=$2::text, record="
         "(record - 'content_sha256' - 'exact_duplicate_of') || jsonb_build_object('parent_document_id', $2::text) "
         "WHERE document_id=$1", part, parent)
    rows("UPDATE s1_documents SET record = record || '{\"split_parts\":2}' WHERE document_id=$1", parent)
    return part


@pytest.mark.parametrize("depth", [1, 2], ids=["parts", "parts-of-an-attachment"])
def test_the_figures_of_a_split_files_parts_are_the_files_own(depth: int) -> None:
    engagement, _ = setup()
    first, copy = team(engagement), team(engagement)
    holder = part_of(engagement, first) if depth == 2 else first
    for _ in range(2):
        values(engagement, part_of(engagement, holder))
    assert total(engagement) == pytest.approx(2 * 5.31145)
    values(engagement, copy)  # the copy's one figure repeats the file: it stays out
    assert total(engagement) == pytest.approx(2 * 5.31145)


@pytest.mark.parametrize("how", ["withdrawn", "rejected"])
def test_a_part_a_person_took_out_keeps_its_file_the_one_that_counts(how: str) -> None:
    engagement, _ = setup()
    first, copy = team(engagement), team(engagement)
    part, _other = part_of(engagement, first), part_of(engagement, first)
    values(engagement, part)
    if how == "withdrawn":
        withdraw(engagement, part)
    else:
        rows("UPDATE s1_review_decisions SET record = record || '{\"decision\":\"rejected\"}' WHERE document_id=$1",
             part)
    values(engagement, copy)
    assert total(engagement) is None  # a person decided on this file: a copy does not bring the figure back


def test_a_split_file_with_nothing_accepted_gives_way_to_a_copy_that_has_a_figure() -> None:
    engagement, _ = setup()
    first, copy = team(engagement), team(engagement)
    part_of(engagement, first)
    values(engagement, copy)
    assert total(engagement) == ONE


def test_a_restored_copy_with_figures_does_not_make_another_copy_count_too() -> None:
    engagement, _ = setup()
    first, second, third = team(engagement), team(engagement), team(engagement)
    values(engagement, second)
    values(engagement, third)
    assert total(engagement) == ONE
    response = req("PUT", f"{BASE}/{engagement}/workpaper-items/document/{third}", body={"payload": {
        "documentId": third, "relationships": [{"kind": "not_duplicate", "otherDocumentId": first}]}})
    assert response.status_code == 200, response.text
    assert total(engagement) == ONE


def scope_totals(engagement: str) -> dict[str, float]:
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    found = req("GET", f"{BASE}/{engagement}/recalculation").json()["scope_totals"] or {}
    return {scope: one["total_co2e"] for scope, one in found.items()
            if isinstance(one, dict) and one.get("total_co2e") is not None}


def log_of_two_kinds(engagement: str, data: bytes, **read: Any) -> str:
    """A spreadsheet of electricity and gas, uploaded and read."""

    response = req("POST", f"{BASE}/{engagement}/documents/upload", "a_member", files=[("log.xlsx", data, XLSX)],
                   file_field="file")
    assert response.status_code == 200, response.text
    document = response.json()["document_id"]
    started = req("POST", f"/api/v1/documents/{document}/processing-runs", body=read)
    assert started.status_code in (200, 202), started.text
    return document


def accept_what_was_read(*documents: str) -> None:
    for document in documents:
        found = rows("SELECT d.evidence_id AS evidence, x.record->>'items' AS items FROM s1_documents d JOIN "
                     "s1_extraction_results x ON x.document_id = d.document_id WHERE d.document_id=$1", document)[0]
        for item in json.loads(found["items"]):
            if item.get("normalized_value") is None:
                continue
            response = req("PUT", f"/api/v1/evidence/{found['evidence']}/fields/{item['field_name']}/review", body={
                "candidate": {**item, "evidence_id": found["evidence"], "document_id": document},
                "decision": "accepted"})
            assert response.status_code == 200, response.text


def accept_the_parts(parent: str) -> None:
    parts = rows("SELECT document_id AS id FROM s1_documents WHERE parent_document_id=$1 ORDER BY seq", parent)
    assert len(parts) == 2
    accept_what_was_read(*(part["id"] for part in parts))


@pytest.mark.parametrize("split", ["original", "copy"])
def test_a_spreadsheet_read_split_counts_the_parts_whichever_file_was_split(split: str) -> None:
    engagement, _ = setup()
    data = workbook({"Kansas City Plant": wide_rows("Kansas City Plant - utility log H1 2025")}, WIDE_MERGES)
    whole = {"canonical_type_id_override": "CT-S1-FUELQTY"}  # read as one file, and nothing of it accepted
    first = log_of_two_kinds(engagement, data, **({} if split == "original" else whole))
    if split == "original":
        accept_the_parts(first)
        before = scope_totals(engagement)
        accept_what_was_read(log_of_two_kinds(engagement, data, **whole))
    else:
        before = None
        accept_the_parts(log_of_two_kinds(engagement, data))
    found = scope_totals(engagement)
    assert set(found) == {"scope1", "scope2_location", "scope2_market"}
    assert before is None or found == before
