"""PRO-101 through the real app, Postgres and RLS: one record per document with one Accept (the Record and Reference
information boxes). The record is built on the read and the review decisions; Accept writes the decisions a
field-by-field accept writes, so the totals are the same. Fictional data only.

Hand-worked: natural gas is 53.06 kg CO2 per MMBtu, so 100 MMBtu is 100 x 53.06 / 1000 = 5.306 t CO2.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from backend.app.api import added_values
from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import reviews as reviews_api
from backend.app.core.rate_limit import limiter
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.repositories.review_repository import PostgresReviewDecisionRepository
from backend.app.services.audit_log import write_audit_event_in_own_transaction
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.app.services.review_bulk_service import candidate_of
from backend.app.services.review_decision_service import ReviewDecisionService
from backend.tests.added_values_support import EVIDENCE, extraction_result, gas_bill_items, make_pdf
from backend.tests.db.test_engagements import BASE, ORG_A, _admin, _seed, call, pytestmark  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _engagement, _service

DOC = "DOC-HL"
OTHER = "DOC-FIELDS"
KENT = {"facilityId": "F1", "name": "Kent Cannery"}
KG_PER_MMBTU = 53.06


class LiveStore(FakeStore):
    """The recalculation tests' store, reading its review decisions from the real (Postgres) service."""

    def list_by_document(self, document_id: str) -> list[dict]:
        return [*self.reviews.get(document_id, []), *reviews_api.current_service().list_by_document(document_id)]


@pytest.fixture(autouse=True)
def seeded() -> None:
    limiter.reset()
    asyncio.run(_seed())
    asyncio.run(_admin("TRUNCATE s1_review_decisions, s1_evidence_owners, workpaper_items"))


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeStore:
    fake = LiveStore()
    pdf = make_pdf(tmp_path / "bill.pdf")
    monkeypatch.setattr(tree_api, "_service", lambda: EvidenceTreeService(fake, fake, fake))
    for module in (documents_api, reviews_api):
        monkeypatch.setattr(module, "current_pipeline_service", lambda: fake)

    class Uploads:
        def get_document(self, document_id: str) -> dict | None:
            return next((d for d in fake.documents if d["document_id"] == document_id), None)

        def list_documents(self, engagement_id: str) -> list[dict]:
            return [d for d in fake.documents if d["engagement_id"] == engagement_id]

        def list_documents_by_evidence(self, evidence_id: str) -> list[dict]:
            return [d for d in fake.documents if d.get("evidence_id") == evidence_id]

    monkeypatch.setattr(documents_api, "current_upload_service", lambda: Uploads())
    monkeypatch.setattr(reviews_api, "current_upload_service", lambda: Uploads())
    monkeypatch.setattr(added_values, "stored_file", lambda document_id, user: (Uploads().get_document(document_id), pdf))
    service = ReviewDecisionService(repository=PostgresReviewDecisionRepository(),
                                    audit_writer=write_audit_event_in_own_transaction)
    monkeypatch.setattr(reviews_api, "current_service", lambda: service)
    monkeypatch.setattr(reviews_api, "_service", service)
    return fake


def make_engagement() -> str:
    response = call("POST", BASE, "a_member", {"name": "FY2024", "reporting_period_start": "2025-01-01",
                                               "reporting_period_end": "2025-12-31", "settings": {"facilities": [KENT]}})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def add_document(store: FakeStore, engagement_id: str, quantity: Any = 100, document_id: str = DOC,
                 canonical: str = "CT-S1-FUELQTY") -> list[dict]:
    items = gas_bill_items(quantity, document_id=document_id)
    store.documents.append({"document_id": document_id, "engagement_id": engagement_id, "org_id": str(ORG_A),
                            "evidence_id": EVIDENCE, "file_name": "bill.pdf", "mime_type": "application/pdf",
                            "processing_status": "completed"})
    store.results[document_id] = [extraction_result(items, str(ORG_A), canonical_type_id=canonical, document_id=document_id)]
    store.reviews[document_id] = []
    return items


def url(engagement_id: str, tail: str = "", document_id: str = DOC) -> str:
    return f"{BASE}/{engagement_id}/documents/{document_id}/record{tail}"


def record_of(engagement_id: str, token: str = "a_member") -> dict:
    response = call("GET", url(engagement_id), token)
    assert response.status_code == 200, response.text
    return response.json()


def put(engagement_id: str, record: dict, token: str = "a_member") -> Any:
    return call("PUT", url(engagement_id), token, record)


def decisions(document_id: str = DOC) -> list[dict]:
    found = asyncio.run(_admin("SELECT record FROM s1_review_decisions WHERE document_id = $1 ORDER BY seq", document_id))
    return [json.loads(r["record"]) if isinstance(r["record"], str) else r["record"] for r in found]


def events(engagement_id: str) -> list[dict]:
    found = asyncio.run(_admin("SELECT event_type, metadata FROM audit_logs WHERE target_id = $1 "
                               "AND event_type LIKE 'document_record%' ORDER BY created_at, id", engagement_id))
    return [{"event_type": r["event_type"],
             "metadata": json.loads(r["metadata"]) if isinstance(r["metadata"], str) else r["metadata"]} for r in found]


def co2(store: FakeStore, engagement_id: str) -> float:
    with scoped(S1Scope.tenant(ORG_A)):
        result = _service(store).recalculate({**_engagement(), "id": engagement_id}, lambda record: True)
    category = result["categories"].get("stationary_combustion") or {}
    return float(sum(line["mass_t"]["CO2"] for line in category.get("lines", [])))


# --- the record ------------------------------------------------------------------------------------------------------
def test_the_record_is_built_from_the_read_with_number_and_unit_apart(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    shown = record_of(engagement_id)
    assert shown["accepted"] is None
    assert shown["record"] == {
        "fuel": "natural_gas", "date_kind": "period", "period_start": "2025-01-01", "period_end": "2025-01-31",
        "date": None, "quantity": {"number": 100, "unit": "MMBtu"}, "quantity_second": None, "other_values": [],
        "description": None, "reference": [{"id": "ref-facility_name", "label": "Facility", "value": "Kent Cannery"}]}


def test_the_reviewers_changes_are_kept_whole_and_get_ids(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    record["description"] = "  Gas bill for January  "
    record["quantity_second"] = {"number": "1,037", "unit": "therms"}
    record["other_values"] = [{"type": "heat_content", "number": 1.026, "unit": "MMBtu/Mcf"},
                              {"type": "other_value_unit", "label": "Peak demand", "number": 12, "unit": "kW"},
                              {"type": "other_value", "label": "Rate class", "value": "GS-2"}]
    record["reference"].append({"label": "Meter number", "value": "GM-55102"})
    saved = put(engagement_id, record)
    assert saved.status_code == 200, saved.text
    body = saved.json()["record"]
    assert body["description"] == "Gas bill for January"
    assert body["quantity_second"] == {"number": 1037, "unit": "therms"}
    heat, peak, rate = body["other_values"]
    assert heat["label"] == "Heat content (HHV)" and heat["number"] == 1.026 and heat["unit"] == "MMBtu/Mcf"
    assert peak["label"] == "Peak demand" and peak["number"] == 12 and peak["unit"] == "kW" and peak["value"] is None
    assert rate["value"] == "GS-2" and rate["number"] is None and rate["unit"] is None
    assert {p["label"]: p["value"] for p in body["reference"]} == {"Facility": "Kent Cannery", "Meter number": "GM-55102"}
    assert all(item["id"] for item in [*body["other_values"], *body["reference"]])
    assert record_of(engagement_id)["record"] == body  # what was saved is what is read
    assert decisions() == []  # a draft is no decision: nothing counts until Accept


def test_a_value_that_is_not_a_number_or_a_date_is_refused(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    for change in ({"quantity": {"number": "lots", "unit": "MMBtu"}}, {"period_start": "01/02/2025"},
                   {"other_values": [{"type": "heat_content"}, {"type": "heat_content"}]},
                   {"fuel": "natural\u0000gas"}):
        response = put(engagement_id, {**record, **change})
        assert response.status_code == 422, (change, response.text)
    assert record_of(engagement_id)["record"] == record


# --- Accept ----------------------------------------------------------------------------------------------------------
def test_accept_refuses_while_a_required_field_is_empty_and_says_which(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id, quantity=None)
    record = record_of(engagement_id)["record"]
    record["period_end"] = None
    record["quantity_second"] = {"number": None, "unit": None}
    record["other_values"] = [{"type": "other_value_unit", "label": None, "number": 3, "unit": None}]
    assert put(engagement_id, record).status_code == 200
    response = call("POST", url(engagement_id, "/accept"), "a_member")
    assert response.status_code == 422, response.text
    other_id = record_of(engagement_id)["record"]["other_values"][0]["id"]
    assert response.json() == {"detail": "record_incomplete", "missing": [
        "period_end", "quantity.number", "quantity_second.number", "quantity_second.unit",
        f"other_values.{other_id}.label", f"other_values.{other_id}.unit"]}
    assert decisions() == [] and events(engagement_id) == []
    assert record_of(engagement_id)["accepted"] is None


def test_accept_signs_the_record_off_and_counts_it_as_the_fields_did(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    assert co2(store, engagement_id) == pytest.approx(0)  # nothing is accepted yet
    response = call("POST", url(engagement_id, "/accept"), "a_member")
    assert response.status_code == 200, response.text
    signed = response.json()["accepted"]
    assert set(signed) == {"by", "at"} and signed["by"] and signed["at"].endswith("Z")
    assert record_of(engagement_id)["accepted"] == signed
    saved = decisions()
    assert {d["field_name"] for d in saved} == {"fuel_type", "service_period_start", "service_period_end",
                                                 "activity_quantity", "activity_unit", "facility_name"}
    assert {d["decision"] for d in saved} == {"accepted"} and {d["reviewer_id"] for d in saved} == {"member@acme.test"}
    assert co2(store, engagement_id) == pytest.approx(100 * KG_PER_MMBTU / 1000, rel=1e-12)
    # a second click changes nothing and is not logged twice
    assert call("POST", url(engagement_id, "/accept"), "a_member").json()["accepted"] == signed
    assert len(decisions()) == len(saved)
    assert events(engagement_id) == [{"event_type": "document_record_accepted", "metadata": {"document_id": DOC}}]


def test_the_total_of_an_accepted_record_equals_the_total_of_its_fields_accepted_one_by_one(
        store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    by_fields = add_document(store, engagement_id, document_id=OTHER)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    once = co2(store, engagement_id)
    assert once == pytest.approx(100 * KG_PER_MMBTU / 1000, rel=1e-12)
    service = reviews_api.current_service()
    with scoped(S1Scope.tenant(ORG_A)):
        for item in by_fields:
            service.submit_decision(candidate_of(item), "accepted", "member@acme.test", org_id=str(ORG_A))
    assert co2(store, engagement_id) - once == pytest.approx(once, rel=1e-12)  # the second document adds exactly what the first did


def test_a_value_changed_in_the_box_is_accepted_as_an_edit_and_counts(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    record["quantity"]["number"] = 250
    put(engagement_id, record)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    quantity = [d for d in decisions() if d["field_name"] == "activity_quantity"]
    assert [(d["decision"], d["reviewed_value"], d["reviewed_unit"]) for d in quantity] == [("edited", 250, "MMBtu")]
    assert co2(store, engagement_id) == pytest.approx(250 * KG_PER_MMBTU / 1000, rel=1e-12)


def test_a_value_the_read_did_not_find_is_added_when_the_record_is_accepted(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id, quantity=None)
    record = record_of(engagement_id)["record"]
    record["quantity"] = {"number": 80, "unit": "MMBtu"}
    record["other_values"] = [{"type": "heat_content", "number": 1.026, "unit": "MMBtu/Mcf"}]
    put(engagement_id, record)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert co2(store, engagement_id) == pytest.approx(80 * KG_PER_MMBTU / 1000, rel=1e-12)
    added = [d for d in decisions() if d["field_name"] == "heat_content"]
    assert [(d["decision"], d["reviewed_value"], d["reviewed_unit"], d["reviewer_entered"]) for d in added] == [
        ("edited", 1.026, "MMBtu/Mcf", True)]


# --- editing and undoing -------------------------------------------------------------------------------------------
def test_editing_after_accept_un_accepts_the_record_and_it_must_be_accepted_again(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    call("POST", url(engagement_id, "/accept"), "a_member")
    record = record_of(engagement_id)["record"]
    record["reference"].append({"label": "Account number", "value": "A-77"})
    response = put(engagement_id, record)
    assert response.status_code == 200 and response.json()["accepted"] is None
    assert record_of(engagement_id)["accepted"] is None
    assert co2(store, engagement_id) == pytest.approx(0)  # taken back: the values count again only once it is accepted
    assert [d["decision"] for d in decisions()].count("retracted") == 6
    again = call("POST", url(engagement_id, "/accept"), "a_member")
    assert again.status_code == 200 and again.json()["accepted"]["at"]
    assert co2(store, engagement_id) == pytest.approx(100 * KG_PER_MMBTU / 1000, rel=1e-12)
    assert [e["event_type"] for e in events(engagement_id)] == [
        "document_record_accepted", "document_record_accept_undone", "document_record_accepted"]


def test_undo_accept_takes_the_decisions_back_and_keeps_the_record(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    call("POST", url(engagement_id, "/accept"), "a_member")
    before = record_of(engagement_id)["record"]
    response = call("POST", url(engagement_id, "/undo-accept"), "a_member")
    assert response.status_code == 200 and response.json()["accepted"] is None
    assert record_of(engagement_id)["record"] == before
    assert co2(store, engagement_id) == pytest.approx(0)
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").json() == {"detail": "not_accepted"}
    assert [d["decision"] for d in decisions()].count("retracted") == 6  # nothing deleted: the history keeps it all


# --- who may, and where ----------------------------------------------------------------------------------------------
def test_another_org_a_reader_and_an_unread_or_unsupported_document(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    assert call("GET", url(engagement_id), "b_member").status_code == 404
    assert put(engagement_id, record_of(engagement_id)["record"], "b_member").status_code == 404
    assert call("GET", url(engagement_id), "provider").status_code == 200  # support reads
    assert call("POST", url(engagement_id, "/accept"), "provider").status_code == 403
    assert call("GET", url(engagement_id, document_id="NOPE"), "a_member").status_code == 404
    store.results[DOC] = []
    assert call("GET", url(engagement_id), "a_member").json() == {"detail": "document_not_read"}
    add_document(store, engagement_id, document_id="WB", canonical="CT-GHG-WORKBOOK")
    assert call("GET", url(engagement_id, document_id="WB"), "a_member").json() == {"detail": "no_record_for_type"}


def test_an_archived_engagement_refuses_the_writes(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    call("POST", url(engagement_id, "/accept"), "a_member")
    assert call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"status": "archived"}).status_code == 200
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 409
    assert put(engagement_id, record_of(engagement_id)["record"]).status_code == 409
    assert record_of(engagement_id)["accepted"]["by"]


def test_the_generic_document_save_cannot_overwrite_the_record_or_its_sign_off(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    signed = call("POST", url(engagement_id, "/accept"), "a_member").json()["accepted"]
    saved = call("PUT", f"{BASE}/{engagement_id}/workpaper-items/document/{DOC}", "a_member",
                 {"payload": {"documentId": DOC, "documentRecord": {"accepted": {"by": "someone else"}}}})
    assert saved.status_code == 200, saved.text
    assert record_of(engagement_id)["accepted"] == signed
