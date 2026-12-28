"""BE-4: POST /v1/engagements/{id}/documents/{doc_id}/accept-all.

The stores are in memory and the engagement lock is stubbed (the lock itself and the Postgres transaction are
covered in tests/db/test_review_bulk_db.py).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.api import documents as documents_api
from backend.app.api import evidence as evidence_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import review_bulk
from backend.app.api import reviews as reviews_api
from backend.app.core.db import get_db_session
from backend.app.main import app
from backend.app.repositories.document_repository import InMemoryDocumentRepository
from backend.app.repositories.evidence_repository import InMemoryApprovedEvidenceRepository
from backend.app.repositories.extraction_result_repository import InMemoryExtractionResultRepository
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.repositories.review_repository import InMemoryReviewDecisionRepository
from backend.app.services.approved_evidence_service import ApprovedEvidenceService
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.review_decision_service import ReviewDecisionService
from backend.tests.api.conftest import ORG_A, ORG_B, make_user

ENG = "ENG-1"
URL = "/v1/engagements/ENG-1/documents/{doc}/accept-all"
FUEL = "CT-S1-FUELQTY"
WORKBOOK = "CT-GHG-WORKBOOK"
FIELDS = ("fuel_type", "activity_quantity", "activity_unit", "service_period_start", "service_period_end",
          "facility_name")


class _Audit:
    """Stands in for the audit writer of a store that cannot write the event in the decision's transaction."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def __call__(self, event: dict[str, Any]) -> None:
        self.events.append(event)


class _CountingRepository(InMemoryReviewDecisionRepository):
    def __init__(self) -> None:
        super().__init__()
        self.saves = 0
        self.bulk_saves = 0

    def save(self, decision: Any, audit: Any = None) -> dict:
        self.saves += 1
        return super().save(decision, audit)

    def save_many(self, decisions: Any, audits: Any = None) -> list[dict]:
        self.bulk_saves += 1
        return super().save_many(decisions, audits)


def _item(doc: str, field_name: str, value: Any, index: int = 1, flags: list[str] | None = None,
          unit: str | None = None, label: str | None = None) -> dict[str, Any]:
    return {
        "candidate_id": f"candidate::EV-1::{doc}::{field_name}::r{index}", "evidence_id": "EV-1", "document_id": doc,
        "field_name": field_name, "display_label": label or field_name, "raw_value": None, "normalized_value": value,
        "unit": unit, "confidence": 0.9, "validation_flags": flags or [], "record_index": index,
        "source_reference": {"document_id": doc, "page_number": 1, "text_snippet": f"{field_name} {value}"}}


def _bill(doc: str, records: int = 1) -> list[dict[str, Any]]:
    values: dict[str, Any] = {"fuel_type": "natural_gas", "activity_quantity": 310.5, "activity_unit": "MMBtu",
                              "service_period_start": "2025-01-01", "service_period_end": "2025-01-31",
                              "facility_name": "Müller Käserei – Zürich"}
    return [_item(doc, f, v, index=i, unit="MMBtu" if f == "activity_quantity" else None)
            for i in range(1, records + 1) for f, v in values.items()]


@pytest.fixture
def env(tmp_path: Path, act_as, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    storage = LocalStorageService(tmp_path / "uploads")
    documents = InMemoryDocumentRepository()
    uploads = DocumentUploadService(storage_service=storage, document_repository=documents,
                                    clock=lambda: "2026-01-01T00:00:00+00:00")
    results = InMemoryExtractionResultRepository()
    pipeline = PipelineOrchestrationService(pipeline_repository=InMemoryPipelineRunRepository(),
                                            extraction_result_repository=results)
    repository = _CountingRepository()
    audit = _Audit()
    service = ReviewDecisionService(repository=repository, audit_writer=audit,
                                    clock=lambda: "2026-01-01T00:00:00+00:00")
    originals = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service,
                 reviews_api._service, evidence_api._service)
    documents_api.configure_services(upload_service=uploads, pipeline_service=pipeline, storage_service=storage)
    reviews_api.configure_service(service)
    evidence_api.configure_service(ApprovedEvidenceService(
        review_repository=repository, approved_repository=InMemoryApprovedEvidenceRepository(),
        clock=lambda: "2026-01-01T00:00:00+00:00"))
    decisions: dict[str, dict[str, Any]] = {}  # the reviewers' per-document decisions (set aside, placements)

    async def lock(db: Any, engagement_id: str) -> dict[str, Any]:
        return {"id": engagement_id, "org_id": ORG_A, "status": "active", "settings": {}}

    async def document_decisions(db: Any, engagement: Any) -> dict[str, dict[str, Any]]:
        return decisions

    async def no_stamp(self: Any, db: Any, engagement: Any, *, fresh: bool = False) -> None:
        return None

    async def no_db() -> Iterator[None]:
        yield None

    async def shared_guard_open(*args: Any) -> dict[str, Any]:  # stands in for the Postgres lookup
        return await lock(None, args[0] if isinstance(args[0], str) else args[1])

    monkeypatch.setattr(review_bulk, "_lock_engagement", lock)
    monkeypatch.setattr(review_bulk, "_visible", shared_guard_open)
    monkeypatch.setattr(review_bulk, "require_open_engagement", shared_guard_open)
    monkeypatch.setattr(tree_api, "document_decisions", document_decisions)
    monkeypatch.setattr(EvidenceTreeService, "cache_stamp", no_stamp)
    app.dependency_overrides[get_db_session] = no_db
    act_as("org_member", ORG_A)

    def add_document(doc: str, items: list[dict[str, Any]] | None, *, org: uuid.UUID = ORG_A, type_id: str = FUEL,
                     status: str = "completed", run: str | None = "RUN-1") -> str:
        documents.save({
            "document_id": doc, "engagement_id": ENG, "evidence_id": "EV-1", "file_name": f"{doc}.pdf",
            "mime_type": "application/pdf", "storage_uri": f"local-data/uploads/{org}/ENG-1/EV-1/{doc}.pdf",
            "document_role": "source_evidence", "document_type": None, "uploaded_by": "seed@example.com",
            "uploaded_at": "2026-01-01T00:00:00+00:00", "processing_status": status, "org_id": str(org)})
        if items is not None:
            results.save({"document_id": doc, "evidence_id": "EV-1", "canonical_type_id": type_id,
                          "org_id": str(org), "candidate_count": len(items), "items": items,
                          "created_at": "2026-01-01T00:00:00+00:00", **({"pipeline_run_id": run} if run else {})})
        return doc

    def decide(doc: str, candidate_id: str, decision: str = "accepted") -> None:
        item = next(i for i in results.list_by_document(doc)[-1]["items"] if i["candidate_id"] == candidate_id)
        repository.save({
            "review_decision_id": f"rd-{candidate_id}", "candidate_id": candidate_id, "evidence_id": "EV-1",
            "document_id": doc, "field_name": item["field_name"], "decision": decision,
            "reviewed_value": item["normalized_value"] if decision == "accepted" else None,
            "reviewed_unit": item["unit"] if decision == "accepted" else None, "reviewer_id": "earlier@example.com",
            "reviewed_at": "2026-01-02T00:00:00+00:00", "reviewer_note": "x" if decision == "rejected" else None,
            "candidate_snapshot": dict(item), "source_reference": item["source_reference"], "org_id": str(ORG_A)})

    try:
        yield {"client": TestClient(app), "add": add_document, "decide": decide, "repository": repository,
               "audit": audit, "decisions": decisions, "act_as": act_as}
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        documents_api.configure_services(upload_service=originals[0], pipeline_service=originals[1],
                                         storage_service=originals[2])
        reviews_api.configure_service(originals[3])
        evidence_api.configure_service(originals[4])


def _post(env: dict[str, Any], doc: str, body: dict[str, Any] | None = None, *, raw: Any = None):
    return env["client"].post(URL.format(doc=doc), json=raw if raw is not None else (body or {}))


# --- which values are accepted ---------------------------------------------------------------------------
def test_a_mixed_document_accepts_only_the_values_with_no_decision_and_no_warning(env: dict[str, Any]) -> None:
    items = [
        _item("D", "activity_quantity", 310.5, unit="MMBtu"),                       # normal
        _item("D", "fuel_type", "natural_gas"),                                       # normal
        _item("D", "activity_unit", "MMBtu"),                                         # already decided
        _item("D", "facility_name", None),                                            # empty
        _item("D", "service_period_start", "  "),                                     # blank text: empty
        _item("D", "service_period_end", "2025-01-31", flags=["unit_converted"]),     # informational flag: accepted
        _item("D", "meter_number", "M-9", flags=["estimated_read"]),                  # flagged
        _item("D", "account_number", "A-1", flags=["field_not_found", "unit_missing", "unit_missing"]),
        _item("D", "heat_content", "1036", flags=["ai_suggested"]),                   # Sustentra's AI: never in bulk
        _item("D", "statement_date", "2025-02-01"),                                   # no place in the record: no value
        _item("D", "supplier_name", "Acme", flags=["some_flag_added_later"]),         # unknown flag: held back
        _item("D", "service_address", "1 Main St", flags=["ai_disagrees"]),
    ]
    env["add"]("D", items)
    env["decide"]("D", "candidate::EV-1::D::activity_unit::r1")
    response = _post(env, "D")
    assert response.status_code == 200
    body = response.json()
    assert body["document_id"] == "D" and body["accepted"] == 3
    assert body["accepted_fields"] == [
        "candidate::EV-1::D::activity_quantity::r1", "candidate::EV-1::D::fuel_type::r1",
        "candidate::EV-1::D::service_period_end::r1"]
    by_field = {s["field"].split("::")[-2]: s for s in body["skipped"]}
    assert by_field["activity_unit"] == {"field": "candidate::EV-1::D::activity_unit::r1", "reason": "already_decided"}
    assert by_field["facility_name"]["reason"] == "empty" and by_field["service_period_start"]["reason"] == "empty"
    assert "warning_codes" not in by_field["facility_name"]
    assert by_field["meter_number"] == {"field": "candidate::EV-1::D::meter_number::r1", "reason": "flagged",
                                        "warning_codes": ["estimated_read"]}
    assert by_field["account_number"]["warning_codes"] == ["unit_missing"]  # informational one left out, no repeats
    assert by_field["heat_content"] == {"field": "candidate::EV-1::D::heat_content::r1", "reason": "ai_reading",
                                        "warning_codes": ["ai_suggested"]}
    assert "statement_date" not in by_field
    assert by_field["supplier_name"]["warning_codes"] == ["some_flag_added_later"]
    assert by_field["service_address"] == {"field": "candidate::EV-1::D::service_address::r1", "reason": "ai_disagrees",
                                           "warning_codes": ["ai_disagrees"]}  # its own reason, never lifted
    assert len(body["skipped"]) == 8
    # the decisions exist, as the review screen reads them
    stored = env["client"].get("/v1/documents/D/reviews").json()
    mine = [r for r in stored if r["reviewer_id"] == make_user().email]
    assert sorted(r["candidate_id"] for r in mine) == sorted(body["accepted_fields"])
    assert all(r["decision"] == "accepted" and r["org_id"] == str(ORG_A) for r in mine)


def test_each_value_is_recorded_exactly_as_a_click_on_accept_records_it(env: dict[str, Any]) -> None:
    env["add"]("BULK", _bill("BULK"))
    env["add"]("CLICK", _bill("CLICK"))
    assert _post(env, "BULK").json()["accepted"] == 6
    for item in _bill("CLICK"):
        candidate = {k: item[k] for k in ("candidate_id", "evidence_id", "document_id", "field_name", "display_label",
                                           "normalized_value", "unit", "confidence", "source_reference",
                                           "validation_flags")}
        candidate["raw_value"] = item["normalized_value"]  # what the review screen's token carries
        candidate["read_at"] = "2026-01-01T00:00:00+00:00"  # served with the item, sent back by the page
        response = env["client"].put(f"/v1/evidence/EV-1/fields/{item['field_name']}/review",
                                     json={"candidate": candidate, "decision": "accepted"})
        assert response.status_code == 200, response.text
    stored = env["repository"].list_all()
    bulk = {r["field_name"]: r for r in stored if r["document_id"] == "BULK"}
    click = {r["field_name"]: r for r in stored if r["document_id"] == "CLICK"}
    assert set(bulk) == set(click) == set(FIELDS)
    for name in FIELDS:
        a, b = bulk[name], click[name]
        assert set(a) == set(b)
        for key in ("decision", "reviewed_value", "reviewed_unit", "reviewer_id", "reviewed_at", "reviewer_note",
                    "evidence_id", "field_name", "org_id"):
            assert a[key] == b[key], (name, key)
        assert a["candidate_snapshot"] == {**b["candidate_snapshot"], "document_id": "BULK",
                                           "candidate_id": a["candidate_id"],
                                           "source_reference": a["candidate_snapshot"]["source_reference"]}
        assert a["review_decision_id"].startswith(f"review::{a['candidate_id']}::")


def test_include_flagged_also_accepts_the_values_a_warning_held_back(env: dict[str, Any]) -> None:
    items = [_item("D", "activity_quantity", 5, flags=["estimated_read"]),
             _item("D", "meter_number", "M", flags=["ai_suggested"]),
             _item("D", "fuel_type", "natural_gas")]
    env["add"]("D", items)
    body = _post(env, "D", {"include_flagged": True}).json()
    # Sustentra's AI reading is never swept in, whatever include_flagged says
    assert body["accepted"] == 2
    assert body["skipped"] == [{"field": "candidate::EV-1::D::meter_number::r1", "reason": "ai_reading",
                                "warning_codes": ["ai_suggested"]}]
    # an empty value or an earlier decision still count: include_flagged lifts the warning rule only
    env["add"]("E", [_item("E", "activity_quantity", None, flags=["estimated_read"]),
                     _item("E", "fuel_type", "gas", flags=["unit_missing"])])
    env["decide"]("E", "candidate::EV-1::E::fuel_type::r1", "rejected")
    body = _post(env, "E", {"include_flagged": True}).json()
    assert body["accepted"] == 0
    assert {s["reason"] for s in body["skipped"]} == {"empty", "already_decided"}


def test_a_rejected_value_and_one_needing_more_evidence_count_as_decided(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    env["decide"]("D", "candidate::EV-1::D::fuel_type::r1", "rejected")
    env["decide"]("D", "candidate::EV-1::D::activity_unit::r1", "needs_more_evidence")
    env["decide"]("D", "candidate::EV-1::D::facility_name::r1", "edited")
    body = _post(env, "D").json()
    assert body["accepted"] == 3
    reasons = {s["field"].split("::")[-2]: s["reason"] for s in body["skipped"]}
    assert reasons == {"fuel_type": "already_decided", "activity_unit": "awaiting_evidence",
                       "facility_name": "already_decided"}
    before = len(env["repository"].list_all())
    assert before == 3 + 3  # nothing of theirs was replaced: add-only, the earlier decisions are all still there


def test_a_decision_a_reread_made_void_leaves_the_value_to_accept_again(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    env["decide"]("D", "candidate::EV-1::D::activity_quantity::r1")
    # a re-read: the same record, another quantity: the earlier accept applies to no value any more
    changed = [{**i, "normalized_value": 999.0} if i["field_name"] == "activity_quantity" else i for i in _bill("D")]
    documents_api.current_pipeline_service()._extraction_result_repository.save({
        "document_id": "D", "evidence_id": "EV-1", "canonical_type_id": FUEL, "org_id": str(ORG_A),
        "candidate_count": 6, "items": changed, "created_at": "2026-01-03T00:00:00+00:00"})
    body = _post(env, "D").json()
    assert body["accepted"] == 6 and body["skipped"] == []
    accepted = [r for r in env["repository"].list_all() if r["reviewer_id"] != "earlier@example.com"]
    assert next(r for r in accepted if r["field_name"] == "activity_quantity")["reviewed_value"] == 999.0


def test_several_records_each_value_by_its_own_candidate_id(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D", records=3))
    body = _post(env, "D").json()
    assert body["accepted"] == 18 and len(set(body["accepted_fields"])) == 18


def test_field_keys_limits_which_values_are_accepted(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    keys = ["candidate::EV-1::D::fuel_type::r1", "candidate:candidate::EV-1::D::activity_quantity::r1",
            "candidate::EV-1::D::not-a-value::r9", "candidate::EV-1::OTHER::fuel_type::r1"]
    body = _post(env, "D", {"field_keys": keys}).json()
    assert sorted(body["accepted_fields"]) == ["candidate::EV-1::D::activity_quantity::r1",
                                               "candidate::EV-1::D::fuel_type::r1"]
    assert body["accepted"] == 2 and len(body["skipped"]) == 4
    # the second call: the two chosen are decided, the rest are not selected
    again = _post(env, "D", {"field_keys": keys}).json()
    assert again["accepted"] == 0
    assert sorted({s["reason"] for s in again["skipped"]}) == ["already_decided", "not_selected"]
    # a selected value that is flagged stays held back unless include_flagged is also given
    env["add"]("F", [_item("F", "fuel_type", "gas", flags=["unit_missing"]), _item("F", "activity_unit", "MMBtu")])
    only = _post(env, "F", {"field_keys": ["candidate::EV-1::F::fuel_type::r1"]}).json()
    assert only["accepted"] == 0
    assert {s["reason"] for s in only["skipped"]} == {"flagged", "not_selected"}


def test_an_empty_allow_list_selects_nothing(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    body = _post(env, "D", {"field_keys": []}).json()
    assert body["accepted"] == 0 and {s["reason"] for s in body["skipped"]} == {"not_selected"}
    assert env["repository"].list_all() == [] and env["audit"].events == []


# --- expected_count --------------------------------------------------------------------------------------
def test_expected_count_that_differs_accepts_nothing_and_says_the_current_count(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    response = _post(env, "D", {"expected_count": 5})
    assert response.status_code == 409
    assert response.json() == {"detail": "count_changed", "current_count": 6}
    assert env["repository"].list_all() == [] and env["audit"].events == []
    # the right number goes through
    assert _post(env, "D", {"expected_count": 6}).json()["accepted"] == 6
    # the count is of the values that would be accepted with this request's other settings
    env["add"]("E", _bill("E") + [_item("E", "meter_number", "M", flags=["unit_missing"])])
    assert _post(env, "E", {"expected_count": 7}).status_code == 409
    assert _post(env, "E", {"expected_count": 7, "include_flagged": True}).json()["accepted"] == 7


def test_expected_count_zero_matches_a_document_with_nothing_left(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    assert _post(env, "D").json()["accepted"] == 6
    response = _post(env, "D", {"expected_count": 0})
    assert response.status_code == 200 and response.json()["accepted"] == 0


# --- refusals --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("disposition", ["withdrawn"])
def test_a_document_set_aside_is_refused(env: dict[str, Any], disposition: str) -> None:
    env["add"]("D", _bill("D"))
    env["decisions"]["D"] = {"documentId": "D", "disposition": disposition}
    response = _post(env, "D")
    assert response.status_code == 409 and response.json() == {"detail": "document_set_aside"}
    assert env["repository"].list_all() == []


def test_a_duplicate_and_a_superseded_document_are_refused_too(env: dict[str, Any]) -> None:
    env["add"]("DUP", _bill("DUP"))
    env["add"]("OLD", _bill("OLD"))
    env["add"]("NEW", _bill("NEW"))
    env["decisions"]["DUP"] = {"documentId": "DUP", "relationships": [{"kind": "duplicate", "otherDocumentId": "NEW"}]}
    env["decisions"]["NEW"] = {"documentId": "NEW", "relationships": [{"kind": "supersedes", "otherDocumentId": "OLD"}]}
    assert _post(env, "DUP").json() == {"detail": "document_set_aside"}
    assert _post(env, "OLD").json() == {"detail": "document_set_aside"}
    assert _post(env, "NEW").status_code == 200
    assert {r["document_id"] for r in env["repository"].list_all()} == {"NEW"}


def test_a_block_1_summary_document_is_refused(env: dict[str, Any]) -> None:
    env["add"]("WB", [_item("WB", "reported_total", 500, unit="t")], type_id=WORKBOOK)
    response = _post(env, "WB")
    assert response.status_code == 409 and response.json() == {"detail": "reference_document"}
    assert env["repository"].list_all() == []


@pytest.mark.parametrize("status", ["queued", "in_progress", "QUEUED"])
def test_a_document_still_being_read_is_refused(env: dict[str, Any], status: str) -> None:
    env["add"]("D", _bill("D"), status=status)
    response = _post(env, "D")
    assert response.status_code == 409 and response.json() == {"detail": "document_processing"}
    assert env["repository"].list_all() == []


def test_another_orgs_document_is_a_404_and_nothing_is_written(env: dict[str, Any]) -> None:
    env["add"]("THEIRS", _bill("THEIRS"), org=ORG_B)
    response = _post(env, "THEIRS")
    assert response.status_code == 404
    assert env["repository"].list_all() == [] and env["audit"].events == []
    assert _post(env, "NO-SUCH-DOCUMENT").status_code == 404


def test_both_routes_go_through_the_shared_engagement_guards(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    env["add"]("D", _bill("D"))

    async def not_theirs(*args: Any) -> None:
        raise HTTPException(status_code=404, detail="Engagement not found.")

    monkeypatch.setattr(review_bulk, "require_open_engagement", not_theirs)
    monkeypatch.setattr(review_bulk, "_visible", not_theirs)
    response = _post(env, "D")
    assert response.status_code == 404 and response.json() == {"detail": "engagement_not_found"}
    preview = env["client"].get("/v1/engagements/ENG-1/documents/D/accept-all/preview")
    assert preview.status_code == 404 and preview.json() == {"detail": "engagement_not_found"}
    assert env["repository"].list_all() == []


def test_an_archived_engagement_is_a_409_with_a_code(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    env["add"]("D", _bill("D"))

    async def archived_guard(*args: Any) -> None:
        raise HTTPException(status_code=409, detail="Engagement is archived.")

    async def archived_row(*args: Any) -> dict[str, Any]:
        return {"id": "ENG-1", "org_id": ORG_A, "status": "archived", "settings": {}}

    async def archived_lock(db: Any, engagement_id: str) -> None:
        raise review_bulk._refuse(409, "engagement_archived")

    monkeypatch.setattr(review_bulk, "require_open_engagement", archived_guard)
    assert _post(env, "D").json() == {"detail": "engagement_archived"}
    monkeypatch.setattr(review_bulk, "_visible", archived_row)
    preview = env["client"].get("/v1/engagements/ENG-1/documents/D/accept-all/preview")
    assert preview.status_code == 409 and preview.json() == {"detail": "engagement_archived"}
    monkeypatch.undo()
    # archived between the check and the lock
    monkeypatch.setattr(review_bulk, "_lock_engagement", archived_lock)

    async def open_guard(*args: Any) -> dict[str, Any]:
        return {"id": "ENG-1", "org_id": ORG_A, "status": "active", "settings": {}}

    monkeypatch.setattr(review_bulk, "require_open_engagement", open_guard)
    assert _post(env, "D").json() == {"detail": "engagement_archived"}
    assert env["repository"].list_all() == []


def test_a_document_of_another_engagement_is_a_404(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    response = env["client"].post("/v1/engagements/ENG-2/documents/D/accept-all", json={})
    assert response.status_code == 404 and env["repository"].list_all() == []


def test_only_org_writers_may_accept(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    env["act_as"]("provider_admin")
    assert _post(env, "D").status_code == 403
    env["act_as"](None)
    assert _post(env, "D").status_code == 401
    assert env["repository"].list_all() == []
    env["act_as"]("org_admin", ORG_A)
    assert _post(env, "D").status_code == 200


# --- double submit, nothing to accept -------------------------------------------------------------------
def test_a_double_submit_accepts_nothing_the_second_time_and_is_still_a_200(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    first = _post(env, "D").json()
    second = _post(env, "D")
    assert first["accepted"] == 6
    assert second.status_code == 200
    body = second.json()
    assert body["accepted"] == 0 and body["accepted_fields"] == []
    assert {s["reason"] for s in body["skipped"]} == {"already_decided"} and len(body["skipped"]) == 6
    assert len(env["repository"].list_all()) == 6  # no duplicate decisions
    summaries = [e for e in env["audit"].events if e["event_type"] == "review_values_bulk_accepted"]
    assert len(summaries) == 1  # nothing changed the second time, so nothing is logged


def test_a_document_with_no_values_accepts_none(env: dict[str, Any]) -> None:
    env["add"]("NOREAD", None)  # never read: no extraction result
    env["add"]("NONE", [])
    env["add"]("BLANK", [_item("BLANK", "fuel_type", None), _item("BLANK", "activity_unit", "")])
    for doc in ("NOREAD", "NONE", "BLANK"):
        response = _post(env, doc)
        assert response.status_code == 200, doc
        assert response.json()["accepted"] == 0 and response.json()["accepted_fields"] == []
    assert len(_post(env, "BLANK").json()["skipped"]) == 2
    assert env["repository"].list_all() == [] and env["audit"].events == []


# --- audit -----------------------------------------------------------------------------------------------
def test_one_event_per_value_and_one_summary_with_ids_and_the_count_only(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    _post(env, "D")
    events = env["audit"].events
    per_value = [e for e in events if e["event_type"] == "review_value_accepted"]
    summary = [e for e in events if e["event_type"] == "review_values_bulk_accepted"]
    assert len(per_value) == 6 and len(summary) == 1 and len(events) == 7
    assert summary[0]["metadata"] == {"document_id": "D", "engagement_id": ENG, "count": 6, "include_flagged": False,
                                   "held_ai_disagrees": 0}
    assert summary[0]["target_type"] == "engagement" and summary[0]["target_id"] == ENG
    assert summary[0]["actor_user_id"] == make_user().id and summary[0]["org_id"] == str(ORG_A)
    assert per_value[0]["metadata"]["engagement_id"] == ENG and per_value[0]["metadata"]["pipeline_run_id"] == "RUN-1"
    text = repr(events)
    assert "Müller" not in text and "310.5" not in text and "D.pdf" not in text  # never a value or a file name


# --- hostile data ---------------------------------------------------------------------------------------
def test_hostile_values_never_make_a_500(env: dict[str, Any]) -> None:
    huge = "ü" * 200_000
    items = [
        _item("D", "fuel_type", huge, label="💥" * 1000),                       # huge, unicode: accepted as is
        _item("D", "activity_quantity", [1, 2, 3]),                              # not a value a decision can hold
        _item("D", "activity_unit", {"a": 1}),
        {"candidate_id": "candidate::EV-1::D::no-source", "field_name": "x", "normalized_value": 1, "unit": None},
        {"field_name": "no-id", "normalized_value": 1},                          # no candidate id at all
        {"candidate_id": "candidate::EV-1::D::flags-not-a-list", "field_name": "y", "normalized_value": 2,
         "validation_flags": "unit_missing", "source_reference": "text"},
        _item("D", "meter_number", "\x00\u202e'; --", flags=["<script>"]),
        _item("D", "account_number", True),
        _item("D", "heat_content", 0, unit="kWh"),
        _item("D", "service_period_start", "2025-01-01"),                        # the record is dated (BE-15d)
    ]
    env["add"]("D", items)
    response = _post(env, "D")
    assert response.status_code == 200, response.text
    body = response.json()
    accepted = set(body["accepted_fields"])
    assert "candidate::EV-1::D::fuel_type::r1" in accepted and "candidate::EV-1::D::heat_content::r1" in accepted
    assert "candidate::EV-1::D::account_number::r1" in accepted  # False/True are values, as is a zero
    invalid = {s["field"] for s in body["skipped"] if s["reason"] == "invalid"}
    assert {"candidate::EV-1::D::activity_quantity::r1", "candidate::EV-1::D::activity_unit::r1"} <= invalid
    assert len(env["repository"].list_all()) == body["accepted"]
    # a second submit is still clean
    assert _post(env, "D").status_code == 200


@pytest.mark.parametrize("body", [
    {"include_flagged": "maybe"}, {"include_flagged": None}, {"expected_count": -1}, {"expected_count": "six"},
    {"expected_count": 1.5}, {"field_keys": "candidate::x"}, {"field_keys": [1, 2]}, {"field_keys": [None]},
    {"field_keys": ["k" * 601]}, {"field_keys": ["k"] * 20001}, {"surprise": True}, ["not", "an", "object"],
])
def test_a_bad_body_is_a_422_and_writes_nothing(env: dict[str, Any], body: Any) -> None:
    env["add"]("D", _bill("D"))
    response = env["client"].post(URL.format(doc="D"), json=body)
    assert response.status_code == 422
    assert env["repository"].list_all() == []


def test_unicode_and_odd_ids_in_the_path_are_a_clean_404(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    for doc in ("Zürich-Rechnung", "%00", "a" * 5000, "..%2F..%2Fetc", "' OR 1=1 --"):
        response = env["client"].post(f"/v1/engagements/ENG-1/documents/{doc}/accept-all", json={})
        assert response.status_code in (404, 400), (doc, response.status_code)


# --- scale -----------------------------------------------------------------------------------------------
def test_three_hundred_values_are_one_bulk_save_not_three_hundred(env: dict[str, Any]) -> None:
    items = [_item("BIG", "activity_quantity", float(n), index=n, unit="MMBtu") for n in range(1, 151)]
    items += [_item("BIG", "service_period_start", "2025-01-01", index=n) for n in range(1, 151)]  # dated (BE-15d)
    assert len(items) == 300
    env["add"]("BIG", items)
    started = time.perf_counter()
    response = _post(env, "BIG", {"expected_count": 300})
    elapsed = time.perf_counter() - started
    print(f"accept-all of 300 values (in-memory stores, request included): {elapsed:.3f}s")
    assert response.status_code == 200 and response.json()["accepted"] == 300
    repo = env["repository"]
    assert repo.bulk_saves == 1 and repo.saves == 300  # one unit; the in-memory store keeps each row through save()
    assert len(env["audit"].events) == 301
    assert len(_post(env, "BIG").json()["skipped"]) == 300
    assert elapsed < 5


# --- what a click would refuse is never coerced ----------------------------------------------------------
def test_values_a_click_would_refuse_are_invalid_and_flags_that_cannot_be_read_are_a_warning(env: dict[str, Any]) -> None:
    good = _item("D", "fuel_type", "natural_gas")
    items = [
        good,
        {**_item("D", "activity_quantity", 5), "source_reference": None},
        {**_item("D", "activity_unit", "MMBtu"), "source_reference": "page 3"},
        {**_item("D", "facility_name", "Kent"), "candidate_id": "candidate::EV-1::D::other_field::r1"},
        {**_item("D", "meter_number", "M"), "candidate_id": "wrong::EV-1::D::meter_number::r1"},
        {**_item("D", "account_number", "A"), "evidence_id": "EV-OTHER"},
        {**_item("D", "statement_date", "2025-01-01"), "document_id": "ANOTHER-DOC"},
        {k: v for k, v in _item("D", "service_address", "1 Main St").items() if k != "display_label"},
        {k: v for k, v in _item("D", "supplier_name", "Acme").items() if k != "unit"},
        {**_item("D", "service_period_start", "2025-01-01"), "validation_flags": "unit_missing"},
        {**_item("D", "activity_quantity", 9, index=2), "validation_flags": {"estimated_read": True}},
    ]
    env["add"]("D", items)
    body = _post(env, "D").json()
    assert body["accepted"] == 1 and body["accepted_fields"] == ["candidate::EV-1::D::fuel_type::r1"]
    reasons = {s["field"].split("::")[-2] + s["field"].split("::")[-1]: s for s in body["skipped"]}
    assert reasons["activity_quantityr1"]["reason"] == "invalid"
    assert reasons["activity_unitr1"]["reason"] == "invalid"
    assert reasons["other_fieldr1"]["reason"] == "invalid"
    assert all(s["reason"] == "invalid" for k, s in reasons.items()
               if k.startswith(("meter_number", "account_number", "statement_date", "service_address", "supplier_name")))
    assert reasons["service_period_startr1"] == {"field": "candidate::EV-1::D::service_period_start::r1",
                                                 "reason": "flagged", "warning_codes": ["invalid_flags"]}
    assert reasons["activity_quantityr2"]["warning_codes"] == ["estimated_read"]


# --- preview ---------------------------------------------------------------------------------------------
def test_the_preview_says_exactly_what_the_post_does_and_writes_nothing(env: dict[str, Any]) -> None:
    items = _bill("D") + [_item("D", "meter_number", "M", flags=["estimated_read"]),
                          _item("D", "heat_content", "1036", flags=["ai_suggested"]),
                          _item("D", "account_number", None)]
    env["add"]("D", items)
    env["decide"]("D", "candidate::EV-1::D::fuel_type::r1", "needs_more_evidence")
    client = env["client"]
    url = "/v1/engagements/ENG-1/documents/D/accept-all/preview"
    before = len(env["repository"].list_all())
    for query, body in (("", {}), ("?include_flagged=true", {"include_flagged": True}),
                        ("?field_keys=candidate::EV-1::D::activity_unit::r1&field_keys=nope",
                         {"field_keys": ["candidate::EV-1::D::activity_unit::r1", "nope"]})):
        preview = client.get(url + query)
        assert preview.status_code == 200, preview.text
        shown = preview.json()
        assert len(env["repository"].list_all()) == before and env["audit"].events == []
        done = _post(env, "D", {**body, "expected_count": shown["would_accept"]})
        assert done.status_code == 200
        assert done.json()["accepted"] == shown["would_accept"]
        assert done.json()["accepted_fields"] == shown["fields"]
        assert done.json()["skipped"] == shown["skipped"]
        assert shown["document_id"] == "D"
        env["repository"]._store[:] = env["repository"]._store[:before]  # undo, to ask the next question afresh
        env["audit"].events.clear()
    first = client.get(url).json()
    assert first["would_accept"] == 5 and len(first["fields"]) == 5
    # a blank account number is no value (nothing there to decide), so it is neither accepted nor left: no "empty"
    assert {s["reason"] for s in first["skipped"]} == {"awaiting_evidence", "flagged", "ai_reading"}
    assert first["values"] == first["would_accept"] + len(first["skipped"])  # every value is taken or left, with a reason


def test_the_preview_has_the_same_refusals_and_a_reader_may_ask(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    env["add"]("A", _bill("A"))
    env["add"]("P", _bill("P"), status="queued")
    env["add"]("T", _bill("T"), org=ORG_B)
    env["decisions"]["A"] = {"documentId": "A", "disposition": "withdrawn"}
    client = env["client"]
    base = "/v1/engagements/ENG-1/documents/{}/accept-all/preview"
    assert client.get(base.format("A")).json() == {"detail": "document_set_aside"}
    assert client.get(base.format("P")).json() == {"detail": "document_processing"}
    assert client.get(base.format("T")).status_code == 404
    assert client.get(base.format("D") + "?include_flagged=maybe").status_code == 422
    env["act_as"]("provider_admin")
    assert client.get(base.format("D")).json()["would_accept"] == 6
    env["act_as"](None)
    assert client.get(base.format("D")).status_code == 401


# --- a lock wait that ran out is a 409, nothing else is swallowed ----------------------------------------
class _PgError(Exception):
    def __init__(self, pgcode: str) -> None:
        super().__init__("db error")
        self.pgcode = pgcode


def _db_error(pgcode: str) -> Exception:
    from sqlalchemy.exc import OperationalError

    return OperationalError("SELECT pg_advisory_xact_lock", {}, _PgError(pgcode))  # type: ignore[arg-type]


def test_is_lock_timeout_is_only_lock_not_available() -> None:
    from backend.app.repositories.s1_postgres import is_lock_timeout

    assert is_lock_timeout(_db_error("55P03"))
    assert not is_lock_timeout(_db_error("40001"))  # a serialization failure
    assert not is_lock_timeout(_db_error("23505"))  # a unique violation
    assert not is_lock_timeout(ValueError("55P03"))


def test_a_lock_timeout_is_a_409_busy_try_again_on_both_paths(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    env["add"]("D", _bill("D"))
    service = reviews_api.current_service()

    def timed_out(*args: Any, **kwargs: Any) -> None:
        raise _db_error("55P03")

    monkeypatch.setattr(service, "accept_document", timed_out)
    response = _post(env, "D")
    assert response.status_code == 409 and response.json() == {"detail": "busy_try_again"}
    monkeypatch.setattr(service, "submit_locked", timed_out)
    item = _bill("D")[0]
    keys = ("candidate_id", "evidence_id", "document_id", "field_name", "display_label", "normalized_value", "unit",
            "confidence", "source_reference", "validation_flags")
    candidate = {**{k: item[k] for k in keys}, "raw_value": item["normalized_value"]}
    put = env["client"].put(f"/v1/evidence/EV-1/fields/{item['field_name']}/review",
                            json={"candidate": candidate, "decision": "accepted"})
    assert put.status_code == 409 and put.json() == {"detail": "busy_try_again"}

    def broken(*args: Any, **kwargs: Any) -> None:
        raise _db_error("23505")

    monkeypatch.setattr(service, "accept_document", broken)  # any other database error is not hidden
    with pytest.raises(Exception, match="pg_advisory"):
        _post(env, "D")
