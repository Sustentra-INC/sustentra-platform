# ruff: noqa: F811
"""Inquiry through the real app and Postgres RLS: suggest, edit, send once (also two at once), coverage from real
document rows, roles, other organizations and engagements, archived engagements, and that no total moves. Invented data.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import create_engine

from backend.app.api import documents as documents_api
from backend.app.api import reviews as reviews_api
from backend.app.core.db import to_sync_url
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.repositories.extraction_result_repository import PostgresExtractionResultRepository
from backend.app.repositories.pipeline_repository import PostgresPipelineRunRepository
from backend.app.repositories.review_repository import PostgresReviewDecisionRepository
from backend.app.services import evidence_cache
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.review_decision_service import ReviewDecisionService
from backend.tests.db._evidence_scale import _insert
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_ADMIN,
    A_MEMBER,
    ADMIN_URL,
    APP_URL,
    BASE,
    ORG_A,
    _admin,
    _call,
    asyncpg,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.services.test_calculation_lines import KC, STL, _gas

CONTACT = {"name": "Marta Ibarra", "email": "marta@client.test", "title": "Finance"}
NO_EMAIL = {"id": "0" * 32, "name": "Leo Fenn"}  # only old stored data has a contact with no address


@pytest.fixture(autouse=True)
def stores() -> Iterator[None]:
    """Documents, extraction results and review decisions in Postgres, as the deployed app has them."""

    engine = create_engine(to_sync_url(APP_URL or ""), pool_size=2, max_overflow=0)
    original = (documents_api.current_upload_service(), documents_api.current_pipeline_service(),
                reviews_api.current_service())
    documents_api.configure_services(
        upload_service=DocumentUploadService(document_repository=PostgresDocumentRepository(engine)),
        pipeline_service=PipelineOrchestrationService(
            pipeline_repository=PostgresPipelineRunRepository(engine),
            extraction_result_repository=PostgresExtractionResultRepository(engine)))
    reviews_api.configure_service(ReviewDecisionService(repository=PostgresReviewDecisionRepository(engine)))
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    yield
    documents_api.configure_services(upload_service=original[0], pipeline_service=original[1])
    reviews_api.configure_service(original[2])
    engine.dispose()


def add_bill(engagement_id: str, start: str, end: str, *, accepted: bool, quantity: float = 100,
             plant: str | None = None) -> str:
    """A gas bill at Kansas City as the pipeline stores one; ``accepted``: a person accepted its values."""

    document_id = f"DOC-{uuid.uuid4().hex[:10]}"
    items, decisions = [], []
    for name, (value, unit) in _gas(quantity, start, end, **({"plant": plant} if plant else {})).items():
        item = {"candidate_id": f"{document_id}:1:{name}", "field_name": name, "normalized_value": value, "unit": unit,
                "source_reference": {"document_id": document_id, "page_number": 1}}
        items.append(item)
        if accepted:
            decisions.append({
                "review_decision_id": f"rd-{item['candidate_id']}", "candidate_id": item["candidate_id"],
                "evidence_id": f"EV-{document_id}", "document_id": document_id, "field_name": name,
                "decision": "accepted", "reviewed_value": value, "reviewed_unit": unit, "reviewer_id": "r@acme.test",
                "reviewed_at": "2025-06-01T00:00:00Z", "candidate_snapshot": item, "org_id": str(ORG_A)})
    shared = {"document_id": document_id, "evidence_id": f"EV-{document_id}", "org_id": str(ORG_A)}
    engine = create_engine(to_sync_url(ADMIN_URL or ""))
    with engine.begin() as c:
        _insert(c, "s1_documents", ("document_id", "engagement_id", "evidence_id", "processing_status", "batch_id"),
                [{**shared, "engagement_id": engagement_id, "file_name": f"{document_id}.pdf",
                  "processing_status": "processed", "uploaded_at": "2025-05-01T00:00:00+00:00",
                  "mime_type": "application/pdf", "storage_uri": f"mem://{document_id}",
                  "document_role": "source_evidence"}])
        _insert(c, "s1_extraction_results", ("pipeline_run_id", "document_id", "evidence_id"),
                [{**shared, "pipeline_run_id": f"run-{document_id}", "canonical_type_id": "CT-S1-FUELQTY",
                  "status": "completed", "items": items, "created_at": "2025-05-01T00:00:00+00:00"}])
        if decisions:
            _insert(c, "s1_review_decisions",
                    ("review_decision_id", "candidate_id", "evidence_id", "document_id", "field_name"), decisions)
    engine.dispose()
    return document_id


def make(token: str = "a_member", **fields: Any) -> tuple[str, dict[str, str]]:
    made = create(token, settings={"facilities": [KC, STL], "clientContacts": [CONTACT]},
                  reporting_period_start="2025-01-01", reporting_period_end="2025-12-31", **fields)
    asyncio.run(_admin("UPDATE engagements SET settings = jsonb_set(settings, '{clientContacts}', "
                       "(settings->'clientContacts') || $2::jsonb) WHERE id = $1::uuid", made["id"],
                       json.dumps([NO_EMAIL])))
    ids = {c["name"]: c["id"] for c in made["settings"]["clientContacts"]}
    return made["id"], {**ids, NO_EMAIL["name"]: NO_EMAIL["id"]}


def url(engagement_id: str, *rest: str) -> str:
    return "/".join([f"{BASE}/{engagement_id}/inquiry", *rest])


def page(engagement_id: str, token: str = "a_member") -> dict[str, Any]:
    response = call("GET", url(engagement_id), token)
    assert response.status_code == 200, response.text
    return response.json()


def add(engagement_id: str, contact_id: str | None, **fields: Any) -> dict[str, Any]:
    body = {"document": "Gas bills", "category": "Natural gas", "categoryKey": "stationary:natural-gas",
            "facility": "Kansas City Plant", "period": "Jan to Dec 2025", "contactId": contact_id,
            "message": "Please send the Gas bills.", **fields}
    response = call("POST", url(engagement_id, "lines"), "a_member", body)
    assert response.status_code == 201, response.text
    return response.json()["line"]


def act(engagement_id: str, line: dict[str, Any], action: str, token: str = "a_member") -> Any:
    return call("POST", url(engagement_id, "lines", line["id"], action), token)


def test_add_edit_send_once_and_track() -> None:
    engagement, people = make()
    line = add(engagement, people["Marta Ibarra"], message="", due="2026-01-15")
    assert line["status"] == "draft" and line["draftMessage"] == (
        "Please send the Gas bills for Kansas City Plant, Jan to Dec 2025.")
    assert line["to"] == {"id": people["Marta Ibarra"], "name": "Marta Ibarra", "title": "Finance", "initials": "MI"}
    assert line["source"]["suggested"] is False and line["source"]["addedBy"]

    refused = act(engagement, line, "send")
    assert (refused.status_code, refused.json()) == (422, {"detail": "message_required"})
    patched = call("PATCH", url(engagement, "lines", line["id"]), "a_member",
                   {"message": line["draftMessage"], "version": line["version"]})
    assert patched.status_code == 200, patched.text
    stale = call("PATCH", url(engagement, "lines", line["id"]), "a_member",
                 {"document": "Other", "version": line["version"]})
    assert (stale.status_code, stale.json()) == (409, {"detail": "line_changed"})

    sent = act(engagement, line, "send")
    assert sent.status_code == 200, sent.text
    assert sent.json()["email"] == {"sent": False, "result": "not_sent", "note": "No email was sent."}
    assert sent.json()["line"]["status"] == "sent" and sent.json()["line"]["missing"] == "Jan to Dec 2025"
    again = act(engagement, line, "send")
    assert (again.status_code, again.json()) == (409, {"detail": "already_sent"})
    assert call("DELETE", url(engagement, "lines", line["id"])).status_code == 409
    assert call("PATCH", url(engagement, "lines", line["id"]), "a_member", {"document": "x"}).status_code == 409
    moved = call("PATCH", url(engagement, "lines", line["id"]), "a_member", {"due": "2026-02-01"})
    assert moved.json()["line"]["due"] == "2026-02-01"

    nothing = act(engagement, line, "complete")
    assert (nothing.status_code, nothing.json()) == (409, {"detail": "nothing_received"})
    bill = add_bill(engagement, "2025-01-01", "2025-03-31", accepted=False)
    body = page(engagement)
    assert body["build"]["lines"] == [] and body["notDone"] == 1 and body["track"]["toCome"] == 1
    [tracked] = body["track"]["groups"][0]["lines"]
    assert tracked["missing"] == "Apr to Dec 2025" and [r["documentId"] for r in tracked["received"]] == [bill]

    marked = act(engagement, line, "complete").json()["line"]
    assert marked["status"] == "done" and marked["completed"]["by"] and marked["missing"] is None
    back = act(engagement, line, "uncomplete").json()["line"]
    assert back["status"] == "sent" and back["missing"] == "Apr to Dec 2025"
    again = act(engagement, line, "complete", "a_admin").json()["line"]
    assert again["status"] == "done"
    assert act(engagement, line, "uncomplete").status_code == 200
    [kept] = asyncio.run(_admin("SELECT completion_history FROM inquiry_lines WHERE id = $1::uuid", line["id"]))
    history = json.loads(kept["completion_history"])
    assert [(h["completedBy"], h["unmarkedBy"]) for h in history] == [
        (str(A_MEMBER), str(A_MEMBER)), (str(A_ADMIN), str(A_MEMBER))]
    assert history[0]["completedByInitials"] == marked["completed"]["by"] and history[0]["completedAt"]
    assert history[0]["unmarkedAt"]
    add_bill(engagement, "2025-04-01", "2025-12-31", accepted=False)
    [tracked] = page(engagement)["track"]["groups"][0]["lines"]
    assert tracked["status"] == "done" and tracked["coversPeriod"] and page(engagement)["track"]["toCome"] == 0


def test_send_needs_a_document_and_a_contact_with_an_address() -> None:
    engagement, people = make()
    for fields, contact, code in (
            ({"document": ""}, "Marta Ibarra", "document_required"), ({}, None, "contact_required"),
            ({}, "Leo Fenn", "contact_email_required")):
        response = act(engagement, add(engagement, people.get(contact or ""), **fields), "send")
        assert (response.status_code, response.json()) == (422, {"detail": code})
    assert page(engagement)["track"]["groups"] == []


def test_two_auditors_sending_at_once_one_wins() -> None:
    engagement, people = make()
    line = add(engagement, people["Marta Ibarra"])

    async def both() -> list[Any]:
        path = url(engagement, "lines", line["id"], "send")
        return list(await asyncio.gather(_call("POST", path, "a_member"), _call("POST", path, "a_admin")))

    assert sorted(r.status_code for r in asyncio.run(both())) == [200, 409]


def test_suggest_adds_once_and_never_touches_a_persons_line() -> None:
    engagement, _ = make()
    add_bill(engagement, "2025-01-01", "2025-01-31", accepted=True)
    first = call("POST", url(engagement, "suggest")).json()
    assert first["added"] == len(first["build"]["lines"]) > 0
    gas = next(line for line in first["build"]["lines"] if line["document"] == "Gas bills")
    assert gas["source"] == {"suggested": True, "addedBy": None} and gas["period"] == "Jan to Dec 2025"
    assert call("PATCH", url(engagement, "lines", gas["id"]), "a_member", {"document": "Mine"}).status_code == 200
    second = call("POST", url(engagement, "suggest")).json()
    assert second["added"] == 0
    assert next(line for line in second["build"]["lines"] if line["id"] == gas["id"])["document"] == "Mine"
    assert call("DELETE", url(engagement, "lines", gas["id"])).status_code == 204
    third = call("POST", url(engagement, "suggest")).json()
    assert third["added"] == 0 and gas["id"] not in [line["id"] for line in third["build"]["lines"]]
    kept = asyncio.run(_admin("SELECT removed_by FROM inquiry_lines WHERE id = $1::uuid", gas["id"]))
    assert kept[0]["removed_by"] == A_MEMBER  # marked, not deleted


def test_one_sites_bills_do_not_finish_a_company_wide_line() -> None:
    engagement, people = make()  # two facilities
    line = add(engagement, people["Marta Ibarra"], facility="Company-wide")
    assert act(engagement, line, "send").status_code == 200
    add_bill(engagement, "2025-01-01", "2025-12-31", accepted=False)
    [tracked] = page(engagement)["track"]["groups"][0]["lines"]
    assert tracked["status"] == "sent" and not tracked["coversPeriod"] and tracked["missing"] is None
    assert act(engagement, line, "complete").json()["line"]["status"] == "done"


def totals(engagement_id: str) -> str:
    evidence_cache.LOADED.clear()
    evidence_cache.RECALCULATION.clear()
    response = call("GET", f"{BASE}/{engagement_id}/recalculation")
    assert response.status_code == 200, response.text
    return json.dumps(response.json()["scope_totals"], sort_keys=True)


def test_no_emission_total_changes_because_a_line_exists_or_a_file_arrives() -> None:
    engagement, people = make()
    add_bill(engagement, "2025-01-01", "2025-01-31", accepted=True, quantity=310)
    before = totals(engagement)
    line = add(engagement, people["Marta Ibarra"])
    assert call("POST", url(engagement, "suggest")).status_code == 200
    assert act(engagement, line, "send").status_code == 200
    assert totals(engagement) == before
    add_bill(engagement, "2025-02-01", "2025-12-31", accepted=False, quantity=900)
    assert page(engagement)["track"]["groups"][0]["lines"][0]["status"] == "done"
    assert totals(engagement) == before


def test_other_organizations_engagements_roles_and_archived() -> None:
    engagement, people = make()
    other, _ = make()
    line = add(engagement, people["Marta Ibarra"])

    for method, path in (("GET", url(engagement)), ("POST", url(engagement, "suggest")),
                         ("POST", url(engagement, "lines", line["id"], "send"))):
        response = call(method, path, "b_member")
        assert (response.status_code, response.json()) == (404, {"detail": "engagement_not_found"})
    # another engagement of the same organization cannot reach the line by its id
    for method, path in (("PATCH", url(other, "lines", line["id"])), ("DELETE", url(other, "lines", line["id"])),
                         ("POST", url(other, "lines", line["id"], "send"))):
        response = call(method, path, "a_member", {} if method == "PATCH" else None)
        assert (response.status_code, response.json()) == (404, {"detail": "line_not_found"})
    assert page(other)["build"]["lines"] == []
    assert call("DELETE", url(engagement, "lines", "not-an-id%00")).json() == {"detail": "line_not_found"}

    assert call("GET", url(engagement), "provider").status_code == 200
    assert call("POST", url(engagement, "lines"), "provider", {}).status_code == 403
    assert call("GET", url(engagement), None).status_code == 401
    assert call("POST", url(engagement, "lines"), "a_member", {"state": "sent"}).status_code == 422
    for bad in ({"due": "soon"}, {"document": "x" * 201}, {"document": "a\x00b"}, {"contactId": "nobody"},
                {"categoryKey": "nonsense:gas"}):
        assert call("POST", url(engagement, "lines"), "a_member", bad).status_code == 422

    asyncio.run(_admin("UPDATE engagements SET status = 'archived' WHERE id = $1::uuid", engagement))
    assert page(engagement)["build"]["documents"] == 1  # still readable
    archived = act(engagement, line, "send")
    assert (archived.status_code, archived.json()) == (409, {"detail": "engagement_archived"})


def test_the_app_role_cannot_delete_and_sees_only_its_organization() -> None:
    engagement, people = make()
    add(engagement, people["Marta Ibarra"])

    async def run() -> None:
        conn = await asyncpg.connect(APP_URL)
        try:
            assert await conn.fetchval("SELECT count(*) FROM inquiry_lines") == 0  # no organization set: nothing
            for statement in ("DELETE FROM inquiry_lines", "TRUNCATE inquiry_lines"):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute(statement)
        finally:
            await conn.close()

    asyncio.run(run())


def test_one_listed_site_and_two_sites_of_one_name_through_the_real_rows() -> None:
    made = create("a_member", settings={"facilities": [KC], "clientContacts": [CONTACT]},
                  reporting_period_start="2025-01-01", reporting_period_end="2025-12-31")
    engagement, contact = made["id"], made["settings"]["clientContacts"][0]["id"]
    line = add(engagement, contact, facility="Company-wide")
    assert act(engagement, line, "send").status_code == 200
    add_bill(engagement, "2025-01-01", "2025-06-30", accepted=False)
    other = add_bill(engagement, "2025-07-01", "2025-12-31", accepted=False, plant="Boise Depot")
    [tracked] = page(engagement)["track"]["groups"][0]["lines"]
    assert (tracked["status"], tracked["missing"], len(tracked["received"])) == ("sent", "Jul to Dec 2025", 2)

    assert act(engagement, line, "complete").status_code == 200
    for document in [r["documentId"] for r in tracked["received"]]:
        asyncio.run(_admin(
            "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
            "VALUES ($1, $2::uuid, 'document', $3, $4::jsonb)", ORG_A, engagement, document,
            json.dumps({"documentId": document, "disposition": "withdrawn"})))
    evidence_cache.LOADED.clear()
    [tracked] = page(engagement)["track"]["groups"][0]["lines"]
    assert (tracked["status"], tracked["received"], tracked["coversPeriod"]) == ("done", [], False) and other

    twins = create("a_member", settings={"facilities": [KC, {**STL, "name": KC["name"]}], "clientContacts": [CONTACT]},
                   reporting_period_start="2025-01-01", reporting_period_end="2025-12-31")
    mine = add(twins["id"], twins["settings"]["clientContacts"][0]["id"])
    assert act(twins["id"], mine, "send").status_code == 200
    bill = add_bill(twins["id"], "2025-01-01", "2025-12-31", accepted=False)
    asyncio.run(_admin(  # a person places it on one of the two
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "VALUES ($1, $2::uuid, 'document', $3, $4::jsonb)", ORG_A, twins["id"], bill,
        json.dumps({"documentId": bill, "facilityId": KC["facilityId"]})))
    evidence_cache.LOADED.clear()
    [tracked] = page(twins["id"])["track"]["groups"][0]["lines"]
    assert tracked["status"] == "sent" and tracked["received"] != []
