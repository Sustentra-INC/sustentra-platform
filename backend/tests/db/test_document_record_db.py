"""PRO-101 through the real app, Postgres and RLS: one record per document with one Accept (the Record and Reference
information boxes). The record is built on the read and the review decisions; Accept writes the decisions a
field-by-field accept writes, so the totals are the same. Fictional data only.

Hand-worked: natural gas is 53.06 kg CO2 per MMBtu, so 100 MMBtu is 100 x 53.06 / 1000 = 5.306 t CO2.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from backend.app.api import added_values
from backend.app.api import documents as documents_api
from backend.app.api import document_record as record_api
from backend.app.api import evidence_tree as tree_api
from backend.app.api import reviews as reviews_api
from backend.app.core.rate_limit import limiter
from backend.app.core.s1_scope import S1Scope, scoped
from backend.app.repositories.review_repository import PostgresReviewDecisionRepository
from backend.app.services import activity_log
from backend.app.services import calculation_lines as cl
from backend.app.services.audit_log import write_audit_event_in_own_transaction
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.app.services.bill_alternate import ALTERNATE_FIELD
from backend.app.services.review_bulk_service import candidate_of, plan_accept_all
from backend.app.services.reviewed_evidence import without_retracted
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
        "fuel": "Natural gas", "date_kind": "period", "period_start": "2025-01-01", "period_end": "2025-01-31",
        "date": None, "fuel_location": None, "period_location": None, "date_location": None,
        "quantity": {"number": 100, "unit": "MMBtu", "number_location": None, "unit_location": None},
        "quantity_second": None, "other_values": [], "description": None,
        "reference": [{"id": "ref-facility_name", "label": "Facility or site name", "value": "Kent Cannery",
                       "location": None}]}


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
    assert body["quantity_second"] == {"number": 1037, "unit": "therms", "number_location": None, "unit_location": None}
    heat, peak, rate = body["other_values"]
    assert heat["label"] == "Heat content (HHV)" and heat["number"] == 1.026 and heat["unit"] == "MMBtu/Mcf"
    assert peak["label"] == "Peak demand" and peak["number"] == 12 and peak["unit"] == "kW" and peak["value"] is None
    assert rate["value"] == "GS-2" and rate["number"] is None and rate["unit"] is None
    assert {p["label"]: p["value"] for p in body["reference"]} == {"Facility or site name": "Kent Cannery", "Meter number": "GM-55102"}
    assert all(item["id"] for item in [*body["other_values"], *body["reference"]])
    assert record_of(engagement_id)["record"] == body  # what was saved is what is read
    assert decisions() == []  # a draft is no decision: nothing counts until Accept


def test_a_value_that_is_not_a_number_or_a_date_is_refused(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    for change in ({"quantity": {"number": "lots", "unit": "MMBtu"}}, {"period_start": "01/02/2025"},
                   {"quantity": {"number": "1,5", "unit": "MMBtu"}}, {"quantity": {"number": "-40", "unit": "MMBtu"}},
                   {"quantity": {"number": -40, "unit": "MMBtu"}}, {"quantity": {"number": "$1 000", "unit": "MMBtu"}},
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


# --- highlight locations (PRO-102) -------------------------------------------------------------------------------------
BOX = {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.05}
NUMBER_AT = {"kind": "page", "page": 1, "region": BOX}
UNIT_AT = {"kind": "page", "page": 2, "region": {**BOX, "x": 0.5}}


def place_of(location: dict) -> dict:
    return {"kind": "page", "page_number": location["page"], "bounding_box": location["region"]}


def test_a_pairs_number_and_unit_keep_their_own_locations_and_a_new_one_replaces_the_old(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    record["fuel_location"] = NUMBER_AT
    record["period_location"] = UNIT_AT
    record["quantity"] = {**record["quantity"], "number_location": NUMBER_AT, "unit_location": UNIT_AT}
    record["quantity_second"] = {"number": 1037, "unit": "therms", "number_location": UNIT_AT, "unit_location": None}
    record["other_values"] = [
        {"type": "carbon_content", "number": 14, "unit": "kg/MMBtu", "number_location": NUMBER_AT, "unit_location": UNIT_AT},
        {"type": "other_value", "label": "Rate class", "value": "GS-2", "location": {"kind": "page", "page": 1, "region": BOX}}]
    record["reference"][0]["location"] = UNIT_AT
    saved = put(engagement_id, record)
    assert saved.status_code == 200, saved.text
    body = saved.json()["record"]
    assert body["fuel_location"] == NUMBER_AT and body["period_location"] == UNIT_AT and body["date_location"] is None
    assert body["quantity"] == {"number": 100, "unit": "MMBtu", "number_location": NUMBER_AT, "unit_location": UNIT_AT}
    assert body["quantity_second"]["number_location"] == UNIT_AT and body["quantity_second"]["unit_location"] is None
    carbon, rate = body["other_values"]
    assert (carbon["number_location"], carbon["unit_location"], carbon["location"]) == (NUMBER_AT, UNIT_AT, None)
    assert (rate["location"], rate["number_location"]) == (NUMBER_AT, None)
    assert body["reference"][0]["location"] == UNIT_AT
    assert record_of(engagement_id)["record"] == body  # what was saved is what is read
    assert decisions() == []
    replaced = {**body, "quantity": {**body["quantity"], "number_location": UNIT_AT}}  # picked again: the old one goes
    assert put(engagement_id, replaced).json()["record"]["quantity"]["number_location"] == UNIT_AT
    cleared = {**replaced, "quantity": {**replaced["quantity"], "unit_location": None}}
    assert record_of(engagement_id)["record"]["quantity"]["unit_location"] == UNIT_AT
    assert put(engagement_id, cleared).json()["record"]["quantity"] == {
        "number": 100, "unit": "MMBtu", "number_location": UNIT_AT, "unit_location": None}


def test_a_location_the_file_does_not_have_or_that_is_not_a_location_is_refused(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    before = record_of(engagement_id)["record"]
    refused = [
        ({"kind": "page", "page": 9, "region": BOX}, 404, "page_not_found"),  # the bill has two pages
        ({"kind": "page", "page": 1, "region": {**BOX, "width": 0.95}}, 422, "location_invalid"),
        ({"kind": "cell", "sheet": "S", "cell": "A1"}, 422, "location_invalid"),  # a cell is not a place in a PDF
        ({"kind": "line", "line": 1}, 422, "location_invalid")]
    for location, status, code in refused:
        response = put(engagement_id, {**record, "fuel_location": location})
        assert (response.status_code, response.json()["detail"]) == (status, code), (location, response.text)
    for location in ({"kind": "page", "page": 1}, {"kind": "circle"}, {"x": 1}, "page 1"):
        assert put(engagement_id, {**record, "quantity": {**record["quantity"], "unit_location": location}}).status_code == 422
    assert record_of(engagement_id)["record"] == before


def test_accept_gives_each_decision_the_location_of_its_value_and_keeps_the_rest_on_the_record(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    record["fuel_location"] = NUMBER_AT
    record["period_location"] = UNIT_AT
    record["quantity"] = {**record["quantity"], "number_location": NUMBER_AT, "unit_location": UNIT_AT}
    record["reference"][0]["location"] = UNIT_AT
    record["quantity_second"] = {"number": 1037, "unit": "therms", "number_location": NUMBER_AT, "unit_location": UNIT_AT}
    record["other_values"] = [
        {"type": "heat_content", "number": 1.026, "unit": "MMBtu/Mcf", "number_location": UNIT_AT, "unit_location": NUMBER_AT},
        {"type": "carbon_content", "number": 14, "unit": "kg/MMBtu", "number_location": NUMBER_AT, "unit_location": UNIT_AT}]
    assert put(engagement_id, record).status_code == 200
    accepted = call("POST", url(engagement_id, "/accept"), "a_member")
    assert accepted.status_code == 200, accepted.text
    placed = {d["field_name"]: d for d in decisions() if d["decision"] != "retracted"}
    assert placed["fuel_type"]["reviewed_location"] == place_of(NUMBER_AT)
    assert placed["service_period_start"]["reviewed_location"] == place_of(UNIT_AT) == placed["service_period_end"]["reviewed_location"]
    assert placed["activity_quantity"]["reviewed_location"] == place_of(NUMBER_AT)  # the number
    assert placed["activity_unit"]["reviewed_location"] == place_of(UNIT_AT)  # the unit, on its own
    assert placed["facility_name"]["reviewed_location"] == place_of(UNIT_AT)
    assert placed["heat_content"]["reviewed_location"] == place_of(UNIT_AT)  # no read candidate: made by the server, with the place
    assert placed["heat_content"]["candidate_snapshot"]["source_reference"]["page_number"] == 2
    assert {d["decision"] for d in placed.values()} == {"accepted", "edited"}
    assert [name for name, d in placed.items() if d["decision"] == "accepted"] == [
        "fuel_type", "service_period_start", "service_period_end", "activity_quantity", "activity_unit", "facility_name"]
    assert ALTERNATE_FIELD in placed and placed[ALTERNATE_FIELD]["reviewed_location"] == place_of(NUMBER_AT)
    shown = record_of(engagement_id)
    assert shown["accepted"] and shown["record"]["quantity_second"]["unit_location"] == UNIT_AT  # kept on the record
    carbon = shown["record"]["other_values"][1]  # carbon content has no read field: no decision, the record holds its places
    assert "carbon_content" not in placed and (carbon["number_location"], carbon["unit_location"]) == (NUMBER_AT, UNIT_AT)


def test_a_location_replaced_or_edited_after_accept_un_accepts_and_undo_keeps_the_locations(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    record["quantity"] = {**record["quantity"], "number_location": NUMBER_AT}
    put(engagement_id, record)
    call("POST", url(engagement_id, "/accept"), "a_member")
    assert co2(store, engagement_id) == pytest.approx(100 * KG_PER_MMBTU / 1000, rel=1e-12)
    assert put(engagement_id, record_of(engagement_id)["record"]).json()["accepted"]  # nothing changed: still accepted
    edited = record_of(engagement_id)["record"]
    edited["quantity"] = {**edited["quantity"], "number": 120}  # an edit keeps the highlight
    response = put(engagement_id, edited)
    assert response.json()["accepted"] is None and response.json()["record"]["quantity"]["number_location"] == NUMBER_AT
    call("POST", url(engagement_id, "/accept"), "a_member")
    moved = record_of(engagement_id)["record"]
    moved["quantity"] = {**moved["quantity"], "number_location": UNIT_AT}  # a replace moves it: the record is un-accepted
    response = put(engagement_id, moved)
    assert response.json()["accepted"] is None and response.json()["record"]["quantity"]["number_location"] == UNIT_AT
    call("POST", url(engagement_id, "/accept"), "a_member")
    assert [d for d in decisions() if d["field_name"] == "activity_quantity"][-1]["reviewed_location"] == place_of(UNIT_AT)
    before = record_of(engagement_id)["record"]
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").json()["record"] == before
    assert co2(store, engagement_id) == pytest.approx(0)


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


def decided(store: FakeStore, engagement_id: str, field: str, value: Any, unit: str | None = None,
            place: dict | None = None) -> None:
    """A decision made one by one on a field of the record (the per-field review route's decision)."""

    items = store.results[DOC][0]["items"]
    item = next(i for i in items if i["field_name"] == field)
    with scoped(S1Scope.tenant(ORG_A)):
        reviews_api.current_service().submit_decision(candidate_of(item), "edited", "member@acme.test", value, unit,
                                                      "checked on the bill", str(ORG_A),
                                                      extra={"reviewed_location": place} if place else None)


def test_plain_numbers_are_kept_and_others_are_refused(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    for text, number in (("1,036", 1036), ("5130.5", 5130.5), ("0", 0)):
        saved = put(engagement_id, {**record, "quantity": {"number": text, "unit": "MMBtu"}})
        assert saved.status_code == 200 and saved.json()["record"]["quantity"]["number"] == number, text


# 1: the decisions and the sign-off are never left apart
def test_a_sign_off_that_cannot_be_saved_takes_the_decisions_back(store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    engagement_id = make_engagement()
    add_document(store, engagement_id)

    async def fails(*args: Any, **kwargs: Any) -> None:
        raise HTTPException(status_code=409, detail="too_many_saved_changes")

    original = record_api._save
    monkeypatch.setattr(record_api, "_save", fails)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 409
    saved = decisions()
    assert [d["decision"] for d in saved].count("accepted") == 6 and [d["decision"] for d in saved].count("retracted") == 6
    assert co2(store, engagement_id) == pytest.approx(0)
    monkeypatch.setattr(record_api, "_save", original)
    assert record_of(engagement_id)["accepted"] is None
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert co2(store, engagement_id) == pytest.approx(100 * KG_PER_MMBTU / 1000, rel=1e-12)


def test_an_undo_whose_save_fails_leaves_the_record_not_accepted_and_the_values_not_counting(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    engagement_id = make_engagement()
    add_document(store, engagement_id)
    call("POST", url(engagement_id, "/accept"), "a_member")

    async def fails(*args: Any, **kwargs: Any) -> None:
        raise HTTPException(status_code=409, detail="too_many_saved_changes")

    original = record_api._save
    monkeypatch.setattr(record_api, "_save", fails)
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 409
    monkeypatch.setattr(record_api, "_save", original)
    assert record_of(engagement_id)["accepted"] is None  # the sign-off holds only while its decisions stand
    assert co2(store, engagement_id) == pytest.approx(0)
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200  # and it can be cleared


# 2: a field decided one by one after the draft
def test_accept_refuses_a_draft_older_than_a_decision_made_one_by_one(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    record["quantity"]["number"] = 250
    put(engagement_id, record)
    decided(store, engagement_id, "activity_quantity", 300, "MMBtu")
    response = call("POST", url(engagement_id, "/accept"), "a_member")
    assert response.status_code == 409 and response.json() == {"detail": "record_out_of_date", "fields": ["quantity.number"]}
    assert [d["decision"] for d in decisions()] == ["edited"]  # nothing of the record was written
    assert record_of(engagement_id)["record"]["quantity"] == {"number": 300, "unit": "MMBtu", "number_location": None,
                                                              "unit_location": None}  # the page reloads this
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert co2(store, engagement_id) == pytest.approx(300 * KG_PER_MMBTU / 1000, rel=1e-12)


# 3: any change to a field of an accepted record un-accepts it
def test_a_decision_made_one_by_one_on_an_accepted_record_un_accepts_it(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    call("POST", url(engagement_id, "/accept"), "a_member")
    assert record_of(engagement_id)["accepted"]
    decided(store, engagement_id, "activity_quantity", 120, "MMBtu")
    shown = record_of(engagement_id)
    assert shown["accepted"] is None and shown["record"]["quantity"]["number"] == 120
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200  # its other decisions go too
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert co2(store, engagement_id) == pytest.approx(120 * KG_PER_MMBTU / 1000, rel=1e-12)


# 4: a value taken out of the record stops counting
def test_a_value_removed_from_the_record_is_taken_back_when_it_is_accepted_again(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    record["other_values"] = [{"type": "heat_content", "number": 1.026, "unit": "MMBtu/Mcf"}]
    record["reference"].append({"id": "ref-meter_number", "label": "Meter number", "value": "GM-55102"})
    put(engagement_id, record)
    call("POST", url(engagement_id, "/accept"), "a_member")
    heat = next(d for d in decisions() if d["field_name"] == "heat_content")
    record = record_of(engagement_id)["record"]
    record["other_values"] = []
    record["reference"] = [p for p in record["reference"] if p["id"] != "ref-meter_number"]
    put(engagement_id, record)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    gone = {d["retracts_review_decision_id"] for d in decisions() if d["decision"] == "retracted"}
    assert heat["review_decision_id"] in gone
    standing = [d for d in decisions() if d["decision"] != "retracted" and d["review_decision_id"] not in gone]
    assert not {d["field_name"] for d in standing} & {"heat_content", "meter_number"}


def test_a_period_turned_into_a_date_takes_back_the_end_date(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    call("POST", url(engagement_id, "/accept"), "a_member")
    end = next(d for d in decisions() if d["field_name"] == "service_period_end")
    record = record_of(engagement_id)["record"]
    put(engagement_id, {**record, "date_kind": "date", "date": "2025-01-15"})
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    gone = {d["retracts_review_decision_id"] for d in decisions() if d["decision"] == "retracted"}
    assert end["review_decision_id"] in gone


# 6: saving what is already saved changes nothing
def test_saving_the_same_record_does_not_un_accept_it(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    signed = call("POST", url(engagement_id, "/accept"), "a_member").json()["accepted"]
    before = decisions()
    response = put(engagement_id, record_of(engagement_id)["record"])
    assert response.status_code == 200 and response.json()["accepted"] == signed
    assert decisions() == before
    assert [e["event_type"] for e in events(engagement_id)] == ["document_record_accepted"]


# 7: an unchanged date and a unit kept on the unit field are accepted, not edited
def test_unchanged_dates_and_units_are_accepted_as_read(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    for item in store.results[DOC][0]["items"]:
        if item["field_name"] == "service_period_start":
            item["normalized_value"] = "2025-01-01T00:00:00"
        if item["field_name"] == "activity_quantity":
            item["unit"] = None
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert {d["decision"] for d in decisions()} == {"accepted"}


def other_accepts(store: FakeStore, field: str) -> None:
    """Another reviewer accepts one field one by one (the per-field review route's decision)."""

    item = next(i for i in store.results[DOC][0]["items"] if i["field_name"] == field)
    with scoped(S1Scope.tenant(ORG_A)):
        reviews_api.current_service().submit_decision(candidate_of(item), "accepted", "other@acme.test", org_id=str(ORG_A))


def other_counts(field: str) -> bool:
    from backend.app.services.reviewed_evidence import without_retracted

    with scoped(S1Scope.tenant(ORG_A)):
        stored = reviews_api.current_service().list_by_document(DOC)
    return any(d["field_name"] == field and d["reviewer_id"] == "other@acme.test" for d in without_retracted(stored))


def remove_facility(engagement_id: str) -> None:
    record = record_of(engagement_id)["record"]
    record["reference"] = [p for p in record["reference"] if p["id"] != "ref-facility_name"]
    assert put(engagement_id, record).status_code == 200


def test_undo_accept_gives_back_a_decision_that_accepting_took_back_for_a_removed_value(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    other_accepts(store, "facility_name")
    remove_facility(engagement_id)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert not other_counts("facility_name")  # the removed value stops counting
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    assert other_counts("facility_name")  # and the other reviewer's accept counts again
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 409  # nothing is given back twice
    assert [d["reviewer_id"] for d in decisions() if d["decision"] == "accepted" and d["field_name"] == "facility_name"] == [
        "other@acme.test"]  # given back by undoing the removal, not written again as if the other reviewer acted


def other_decides(store: FakeStore, field: str, decision: str) -> None:
    item = next(i for i in store.results[DOC][0]["items"] if i["field_name"] == field)
    with scoped(S1Scope.tenant(ORG_A)):
        reviews_api.current_service().submit_decision(candidate_of(item), decision, "other@acme.test", org_id=str(ORG_A))


def test_undo_gives_back_an_accept_made_after_a_reject_and_the_history_shows_the_undo(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    other_decides(store, "facility_name", "rejected")
    other_decides(store, "facility_name", "accepted")
    remove_facility(engagement_id)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    from backend.app.services.reviewed_evidence import without_retracted

    with scoped(S1Scope.tenant(ORG_A)):
        stored = reviews_api.current_service().list_by_document(DOC)
    facility = [d for d in without_retracted(stored) if d["field_name"] == "facility_name"]
    assert [(d["decision"], d["reviewer_id"]) for d in facility] == [
        ("rejected", "other@acme.test"), ("accepted", "other@acme.test")]  # the accept stands again, the latest
    history = [d for d in decisions() if d["field_name"] == "facility_name"]
    assert [(d["decision"], d["reviewer_id"]) for d in history] == [
        ("rejected", "other@acme.test"), ("accepted", "other@acme.test"),
        ("retracted", "member@acme.test"), ("retracted", "member@acme.test")]  # Accept removed it, A undid that
    assert history[3]["retracts_review_decision_id"] == history[2]["review_decision_id"]


def test_a_decision_made_after_the_accept_still_wins_after_undo(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    other_decides(store, "facility_name", "accepted")
    remove_facility(engagement_id)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    other_decides(store, "facility_name", "rejected")
    call("POST", url(engagement_id, "/undo-accept"), "a_member")
    from backend.app.services.reviewed_evidence import without_retracted

    with scoped(S1Scope.tenant(ORG_A)):
        stored = reviews_api.current_service().list_by_document(DOC)
    facility = [d["decision"] for d in without_retracted(stored) if d["field_name"] == "facility_name"]
    assert facility[-1] == "rejected"  # latest decision wins


def test_a_failed_accept_gives_back_the_decision_it_took_back(store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    engagement_id = make_engagement()
    add_document(store, engagement_id)
    other_accepts(store, "facility_name")
    remove_facility(engagement_id)

    async def fails(*args: Any, **kwargs: Any) -> None:
        raise HTTPException(status_code=409, detail="too_many_saved_changes")

    original = record_api._save
    monkeypatch.setattr(record_api, "_save", fails)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 409
    monkeypatch.setattr(record_api, "_save", original)
    assert other_counts("facility_name") and co2(store, engagement_id) == pytest.approx(0)


def test_the_rebase_replaces_only_the_value_that_was_decided_one_by_one(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    record["period_end"] = "2025-02-28"
    record["quantity"]["number"] = 250
    put(engagement_id, record)
    decided(store, engagement_id, "service_period_start", "2025-01-05")
    response = call("POST", url(engagement_id, "/accept"), "a_member")
    assert response.status_code == 409 and response.json() == {"detail": "record_out_of_date", "fields": ["period_start"]}
    kept = record_of(engagement_id)["record"]
    assert kept == {**record, "period_start": "2025-01-05"}  # the end date and the 250 are still the reviewer's
    assert kept["period_location"] is None  # the decision has no place: the same pick as a record with no draft makes
    decided(store, engagement_id, "activity_unit", "therms")
    again = call("POST", url(engagement_id, "/accept"), "a_member")
    assert again.json() == {"detail": "record_out_of_date", "fields": ["quantity.unit"]}
    assert record_of(engagement_id)["record"] == {**kept, "quantity": {"number": 250, "unit": "therms", "number_location": None,
                                                                          "unit_location": None}}
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200


def test_a_value_decided_one_by_one_brings_its_own_location_to_the_record_and_to_accept(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    put(engagement_id, {**record, "fuel_location": NUMBER_AT, "quantity": {**record["quantity"], "number_location": NUMBER_AT}})
    decided(store, engagement_id, "fuel_type", "propane", place=place_of(UNIT_AT))  # picked on page 2 in the old screen
    decided(store, engagement_id, "activity_quantity", "250", "MMBtu")  # no place given: the old highlight is not this value's
    assert call("POST", url(engagement_id, "/accept"), "a_member").json()["detail"] == "record_out_of_date"
    shown = record_of(engagement_id)["record"]
    assert shown["fuel"] == "Propane" and shown["fuel_location"] == UNIT_AT  # the decision's page 2, not the draft's page 1
    assert shown["quantity"]["number"] == 250 and shown["quantity"]["number_location"] is None
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    fuel = [d for d in decisions() if d["field_name"] == "fuel_type" and d["decision"] != "retracted"][-1]
    assert fuel["reviewed_value"] == "propane" and fuel["reviewed_location"] == place_of(UNIT_AT)


def test_a_record_with_no_draft_shows_the_places_of_the_decisions_that_stand(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    decided(store, engagement_id, "fuel_type", "propane", place=place_of(UNIT_AT))
    decided(store, engagement_id, "activity_unit", "therms", place=place_of(NUMBER_AT))
    decided(store, engagement_id, "service_period_start", "2025-01-05", place=place_of(NUMBER_AT))
    shown = record_of(engagement_id)["record"]
    assert (shown["fuel_location"], shown["period_location"], shown["quantity"]["unit_location"]) == (UNIT_AT, NUMBER_AT, NUMBER_AT)
    assert shown["quantity"]["number_location"] is None and shown["date_location"] is None


def test_a_location_in_a_locked_or_archived_document_gives_its_lock_code_before_the_file_is_read(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    reads: list[str] = []
    monkeypatch.setattr(added_values, "stored_file", lambda *a: reads.append("read") or (_ for _ in ()).throw(AssertionError))
    store.documents[0]["processing_status"] = "in_progress"
    response = put(engagement_id, {**record, "fuel_location": NUMBER_AT})
    assert response.status_code == 409 and response.json() == {"detail": "document_processing"} and reads == []


def test_several_locations_in_one_put_read_the_file_once(store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import file_renderer

    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    counted: list[int] = []
    real = file_renderer.pages
    monkeypatch.setattr(file_renderer, "pages", lambda *a, **k: counted.append(1) or real(*a, **k))
    saved = put(engagement_id, {**record, "fuel_location": NUMBER_AT, "period_location": UNIT_AT,
                                "quantity": {**record["quantity"], "number_location": NUMBER_AT, "unit_location": UNIT_AT}})
    assert saved.status_code == 200 and len(counted) == 1


def test_a_change_to_a_value_the_draft_does_not_hold_does_not_refuse_the_accept(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    put(engagement_id, {**record, "date_kind": "date", "date": "2025-01-15"})
    decided(store, engagement_id, "service_period_end", "2025-03-31")
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200


# --- PRO-103: fields by emission category ---------------------------------------------------------------------------
def add_mobile_document(store: FakeStore, engagement_id: str) -> None:
    from backend.tests.added_values_support import item

    items = [item("fuel_type", "diesel", None, document_id=DOC), item("activity_quantity", 50, "gal", document_id=DOC),
             item("activity_unit", "gal", None, document_id=DOC),
             item("service_period_start", "2025-01-01", None, document_id=DOC),
             item("service_period_end", "2025-01-31", None, document_id=DOC),
             item("vehicle_type", "Box truck", None, document_id=DOC), item("model_year", "2019", None, document_id=DOC)]
    store.documents.append({"document_id": DOC, "engagement_id": engagement_id, "org_id": str(ORG_A),
                            "evidence_id": EVIDENCE, "file_name": "bill.pdf", "mime_type": "application/pdf",
                            "processing_status": "completed"})
    store.results[DOC] = [extraction_result(items, str(ORG_A), canonical_type_id="CT-S1-MOBFUEL", document_id=DOC)]
    store.reviews[DOC] = []


def test_the_record_serves_its_categorys_labels_and_options(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    fields = record_of(engagement_id)["fields"]
    assert fields["category"] == "Stationary Combustion" and fields["quantity_label"] == "Fuel quantity"
    assert [o["type"] for o in fields["add_a_value"]] == [
        "quantity_second", "heat_content", "carbon_content", "other_value", "other_value_unit"]
    assert fields["reference_labels"][4] == "Meter number"
    add_document(store, engagement_id, document_id="DOC-ELEC", canonical="CT-S2-ELEC")
    elec = call("GET", url(engagement_id, document_id="DOC-ELEC"), "a_member").json()["fields"]
    assert elec["quantity_label"] == "Electricity quantity"
    assert [o["type"] for o in elec["add_a_value"]] == ["quantity_second", "other_value", "other_value_unit"]


def test_a_mobile_record_holds_vehicle_type_and_model_year_as_other_values_and_accepts_them(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_mobile_document(store, engagement_id)
    shown = record_of(engagement_id)
    assert shown["fields"]["category"] == "Mobile Combustion"
    assert [(o["type"], o["label"], o["value"]) for o in shown["record"]["other_values"]] == [
        ("vehicle_type", "Vehicle type", "Box truck"), ("model_year", "Model year", "2019")]
    assert shown["record"]["reference"] == []
    record = shown["record"]
    record["other_values"].append({"type": "distance", "number": 1200, "unit": "mi"})
    assert put(engagement_id, record).status_code == 200
    accepted = call("POST", url(engagement_id, "/accept"), "a_member")
    assert accepted.status_code == 200, accepted.text
    assert {d["field_name"] for d in decisions() if d.get("decision") in ("accepted", "edited")} >= {
        "vehicle_type", "model_year"}


def test_a_category_refuses_other_values_it_does_not_offer(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    refused = put(engagement_id, {**record, "other_values": [{"type": "vehicle_type", "value": "Truck"}]})
    assert refused.status_code == 422 and refused.json() == {"detail": "value_invalid"}
    ok = put(engagement_id, {**record, "other_values": [{"type": "carbon_content", "number": 2, "unit": "kg/gal"}]})
    assert ok.status_code == 200


def store_draft(engagement_id: str, draft: dict, document_id: str = DOC) -> None:
    """A saved version written by hand, as an earlier release (PRO-101) left it."""

    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) VALUES "
        "($1::uuid, $2::uuid, 'document', $3, $4::jsonb) ON CONFLICT (engagement_id, kind, item_key) "
        "DO UPDATE SET payload = EXCLUDED.payload", str(ORG_A), engagement_id, document_id,
        json.dumps({"documentId": document_id, "documentRecord": {"draft": draft}})))


def test_a_mobile_draft_saved_before_shows_vehicle_type_and_model_year_as_other_values_and_accepts_them(
        store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_mobile_document(store, engagement_id)
    legacy = record_of(engagement_id)["record"]
    legacy["other_values"] = []
    legacy["reference"] = [{"id": "ref-vehicle_type", "label": "Vehicle type", "value": "Box truck"},
                           {"id": "ref-model_year", "label": "Model year", "value": "2019"},
                           {"id": "r-1", "label": "Fleet", "value": "North"}]
    store_draft(engagement_id, legacy)
    shown = record_of(engagement_id)["record"]
    assert [(o["id"], o["type"], o["label"], o["value"]) for o in shown["other_values"]] == [
        ("other-vehicle_type", "vehicle_type", "Vehicle type", "Box truck"), ("other-model_year", "model_year", "Model year", "2019")]
    assert shown["reference"] == [{"id": "r-1", "label": "Fleet", "value": "North", "location": None}]
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    written = {d["field_name"] for d in decisions() if d.get("decision") in ("accepted", "edited")}
    assert {"vehicle_type", "model_year"} <= written


def test_accepting_a_mobile_draft_saved_before_retracts_nothing_it_already_counted(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_mobile_document(store, engagement_id)
    decided(store, engagement_id, "vehicle_type", "Box truck")
    decided(store, engagement_id, "model_year", "2019")
    legacy = record_of(engagement_id)["record"]
    legacy["other_values"] = []
    legacy["reference"] = [{"id": "ref-vehicle_type", "label": "Vehicle type", "value": "Box truck"},
                           {"id": "ref-model_year", "label": "Model year", "value": "2019"}]
    store_draft(engagement_id, legacy)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert [d for d in decisions() if d.get("decision") == "retracted"] == []
    shown = record_of(engagement_id)
    assert [o["type"] for o in shown["record"]["other_values"]] == ["vehicle_type", "model_year"]
    assert shown["record"]["reference"] == [] and shown["accepted"] is not None


def test_a_value_type_already_in_the_saved_version_is_kept_and_new_ones_follow_the_category(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id, canonical="CT-S2-ELEC")
    held = record_of(engagement_id)["record"]
    held["other_values"] = [{"id": "other-heat_content", "type": "heat_content", "label": "Heat content (HHV)",
                             "number": 1, "unit": "MMBtu/Mcf", "value": None}]
    store_draft(engagement_id, held)
    kept = put(engagement_id, {**held, "description": "checked"})
    assert kept.status_code == 200, kept.text
    assert kept.json()["record"]["other_values"][0]["type"] == "heat_content"
    new = put(engagement_id, {**held, "other_values": [*held["other_values"], {"type": "carbon_content"}]})
    assert new.status_code == 422 and new.json() == {"detail": "value_invalid"}
    gone = put(engagement_id, {**held, "other_values": []})  # removing it is allowed, and then it is no longer kept
    assert gone.status_code == 200
    again = put(engagement_id, {**held})
    assert again.status_code == 422


# --- PRO-124: one record per document, the total; Level 2; one Reference list; distance; four-digit year ----------------
def rows_of(store: FakeStore, engagement_id: str, rows: list[dict[str, Any]], canonical: str = "CT-S1-FUELQTY") -> None:
    """A document the read split into several records: each row is {field name: value or (value, unit)}."""

    from backend.tests.added_values_support import item

    items = []
    for index, row in enumerate(rows):
        for name, held in row.items():
            value, unit = held if isinstance(held, tuple) else (held, None)
            items.append(item(name, value, unit, record_index=index, document_id=DOC))
    store.documents.append({"document_id": DOC, "engagement_id": engagement_id, "org_id": str(ORG_A),
                            "evidence_id": EVIDENCE, "file_name": "bill.pdf", "mime_type": "application/pdf",
                            "processing_status": "completed"})
    store.results[DOC] = [extraction_result(items, str(ORG_A), canonical_type_id=canonical, document_id=DOC)]
    store.reviews[DOC] = []


def meter(quantity: Any, number: str, start: str = "2025-01-01", end: str = "2025-01-31", unit: str = "MMBtu",
          fuel: str = "natural_gas") -> dict[str, Any]:
    return {"fuel_type": fuel, "activity_quantity": (quantity, unit), "activity_unit": unit,
            "service_period_start": start, "service_period_end": end, "facility_name": "Kent Cannery",
            "meter_number": number}


def two_meters(store: FakeStore) -> str:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100.1, "GM-1"), meter(50.2, "GM-2", "2025-01-15", "2025-02-14")])
    return engagement_id


def total_co2(mmbtu: float) -> Any:
    return pytest.approx(mmbtu * KG_PER_MMBTU / 1000, rel=1e-12)


def accept(engagement_id: str) -> Any:
    response = call("POST", url(engagement_id, "/accept"), "a_member")
    assert response.status_code == 200, response.text
    return response.json()


def test_a_two_meter_bill_is_one_record_holding_the_total_counted_once(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    record = record_of(engagement_id)["record"]
    assert record["quantity"]["number"] == 150.3 and record["quantity"]["unit"] == "MMBtu"
    assert (record["period_start"], record["period_end"]) == ("2025-01-01", "2025-02-14")
    assert [(p["id"], p["value"]) for p in record["reference"]] == [
        ("ref-facility_name", "Kent Cannery"), ("ref-meter_number", "GM-1"), ("ref-meter_number-r2", "GM-2")]
    signed = accept(engagement_id)
    assert signed["accepted"] is not None
    assert co2(store, engagement_id) == total_co2(150.3)
    assert record_of(engagement_id)["accepted"] == signed["accepted"]
    assert accept(engagement_id)["accepted"] == signed["accepted"]
    with scoped(S1Scope.tenant(ORG_A)):
        result = _service(store).recalculate({**_engagement(), "id": engagement_id}, lambda record: True)
    assert not [a for a in result["awaiting_review"] if a["document_id"] == DOC]


def test_undo_gives_every_meter_back_and_accept_folds_them_again(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    assert co2(store, engagement_id) == pytest.approx(0)
    assert record_of(engagement_id)["record"]["quantity"]["number"] == 150.3
    second = [i for i in store.results[DOC][0]["items"] if i["record_index"] == 1]
    with scoped(S1Scope.tenant(ORG_A)):  # the second meter is a record of its own again
        for one in second:
            reviews_api.current_service().submit_decision(candidate_of(one), "accepted", "member@acme.test",
                                                          org_id=str(ORG_A))
    assert co2(store, engagement_id) == total_co2(50.2)
    assert call("POST", url(engagement_id, "/accept"), "a_member").json()["detail"] == "record_out_of_date"
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(150.3)


def test_the_total_edited_one_by_one_after_accept_is_the_records_quantity(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    decided_on = next(i for i in store.results[DOC][0]["items"]
                      if i["record_index"] == 0 and i["field_name"] == "activity_quantity")
    with scoped(S1Scope.tenant(ORG_A)):
        reviews_api.current_service().submit_decision(candidate_of(decided_on), "edited", "member@acme.test", 155,
                                                      "MMBtu", "checked", str(ORG_A))
    shown = record_of(engagement_id)
    assert shown["accepted"] is None and shown["record"]["quantity"]["number"] == 155
    refused = call("POST", url(engagement_id, "/accept"), "a_member")
    assert refused.status_code == 409 and refused.json()["detail"] == "record_out_of_date"
    assert co2(store, engagement_id) == total_co2(155)
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(155)


@pytest.mark.parametrize("second", [meter(5, "GM-2", unit="therms"), meter(5, "GM-2", fuel="fuel_oil")])
def test_units_or_fuels_that_cannot_be_added_leave_the_quantity_for_the_reviewer(store: FakeStore, second: dict) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100, "GM-1"), second])
    record = record_of(engagement_id)["record"]
    assert record["quantity"]["number"] is None and record["quantity"]["unit"] is None
    response = call("POST", url(engagement_id, "/accept"), "a_member")
    assert response.status_code == 422 and {"quantity.number", "quantity.unit"} <= set(response.json()["missing"])
    assert decisions() == []


def test_a_meter_with_no_figure_leaves_the_total_empty(store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100, "GM-1"), meter(None, "GM-2")])
    assert record_of(engagement_id)["record"]["quantity"]["number"] is None


def test_an_electricity_record_has_no_level_2_field_keeps_the_energy_type_and_shows_the_shared_reference_list(
        store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [{
        "energy_type": "electricity", "activity_quantity": (10, "MWh"), "activity_unit": "MWh",
        "service_period_start": "2025-01-01", "service_period_end": "2025-01-31", "supplier_name": "Puget Power",
        "account_number": "A-77", "meter_number": "E-9"}], canonical="CT-S2-ELEC")
    shown = record_of(engagement_id)
    assert shown["record"]["fuel"] is None and shown["fields"]["level2"] is False
    assert len(shown["fields"]["reference_labels"]) == 10
    assert {p["id"]: p["value"] for p in shown["record"]["reference"]} == {
        "ref-supplier_name": "Puget Power", "ref-account_number": "A-77", "ref-meter_number": "E-9"}
    assert put(engagement_id, {**shown["record"], "fuel": "typed"}).json()["record"]["fuel"] is None
    accept(engagement_id)
    energy = [d for d in decisions() if d["field_name"] == "energy_type"]
    assert [d["decision"] for d in energy] == ["accepted"]


def test_the_level_2_follows_the_folder_name_and_left_as_filled_keeps_the_read_fuel(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    renamed = call("PATCH", f"{BASE}/{engagement_id}/evidence-fuels/stationary/natural-gas", "a_member",
                   {"name": "Boiler gas"})
    assert renamed.status_code == 200, renamed.text
    assert record_of(engagement_id)["record"]["fuel"] == "Boiler gas"
    accept(engagement_id)
    fuel = [d for d in decisions() if d["field_name"] == "fuel_type"]
    assert [d["decision"] for d in fuel] == ["accepted"]
    assert co2(store, engagement_id) == total_co2(100)


def mobile_rows(store: FakeStore, engagement_id: str, rows: list[dict[str, Any]]) -> None:
    rows_of(store, engagement_id, rows, canonical="CT-S1-MOBFUEL")


def test_a_fuel_log_totals_its_purchases_and_is_dated_by_its_period_not_its_first_purchase(store: FakeStore) -> None:
    engagement_id = make_engagement()
    mobile_rows(store, engagement_id, [
        {"fuel_type": "diesel", "activity_quantity": (10, "gal"), "transaction_date": "2025-03-01",
         "vehicle_type": "Box truck", "merchant_or_supplier": "Cardlock", "distance": (100, "mi")},
        {"fuel_type": "diesel", "activity_quantity": (15, "gal"), "transaction_date": "2025-04-02",
         "vehicle_type": "Van", "merchant_or_supplier": "Cardlock", "distance": (50, "mi")}])
    record = record_of(engagement_id)["record"]
    assert record["quantity"]["number"] == 25 and (record["period_start"], record["period_end"]) == ("2025-03-01", "2025-04-02")
    assert [(o["type"], o["number"], o["unit"]) for o in record["other_values"]] == [("distance", 150, "mi")]
    assert [p["value"] for p in record["reference"]] == ["Cardlock"]  # the two vehicle types differ: left empty
    accept(engagement_id)
    with scoped(S1Scope.tenant(ORG_A)):
        (only,) = _service(store).reviewed_records(engagement_id, lambda record: True)
    assert only.period_dated and only.missing_dates() == [] and only.reviewed("activity_quantity") == 25
    assert cl.counting_period(only) == (date(2025, 3, 1), date(2025, 4, 2))


def test_a_mobile_record_with_distance_only_is_accepted(store: FakeStore) -> None:
    engagement_id = make_engagement()
    mobile_rows(store, engagement_id, [{"fuel_type": "diesel", "distance": (420, "mi"), "transaction_date": "2025-03-01"}])
    record = record_of(engagement_id)["record"]
    assert [(o["type"], o["label"], o["number"], o["unit"]) for o in record["other_values"]] == [
        ("distance", "Distance", 420, "mi")]
    assert record["quantity"]["number"] is None and record["fuel"] == "Diesel Fuel"
    accept(engagement_id)
    assert [float(d["reviewed_value"]) for d in decisions() if d["field_name"] == "distance"] == [420.0]


def test_a_model_year_is_four_digits(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_mobile_document(store, engagement_id)
    record = record_of(engagement_id)["record"]
    for year in ("22", "20222", "abcd"):
        others = [{**o, "value": year} if o["type"] == "model_year" else o for o in record["other_values"]]
        response = put(engagement_id, {**record, "other_values": others})
        assert (response.status_code, response.json()["detail"]) == (422, "value_invalid"), year


def test_a_draft_saved_before_with_the_first_meters_figure_takes_the_total(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    record = record_of(engagement_id)["record"]
    old = {**record, "quantity": {**record["quantity"], "number": 100.1}, "period_end": "2025-01-31",
           "description": "kept"}
    assert put(engagement_id, old).status_code == 200
    asyncio.run(_admin("UPDATE workpaper_items SET payload = payload #- '{documentRecord,level2}' WHERE item_key = $1",
                       DOC))
    shown = record_of(engagement_id)["record"]
    assert shown["quantity"]["number"] == 150.3 and shown["period_end"] == "2025-02-14"
    assert shown["description"] == "kept"
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(150.3)


def test_a_re_read_of_an_accepted_two_meter_bill_shows_and_counts_the_total_once(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    read = store.results[DOC][0]
    later = datetime.now(UTC).isoformat()  # read as another type and back: the decisions before no longer apply
    store.results[DOC] += [{**read, "canonical_type_id": "CT-S1-MOBFUEL", "created_at": later},
                           {**read, "created_at": later}]
    shown = record_of(engagement_id)
    assert shown["accepted"] is None and shown["record"]["quantity"]["number"] == 150.3
    if call("POST", url(engagement_id, "/accept"), "a_member").status_code == 409:
        accept(engagement_id)  # the second click after record_out_of_date goes through
    assert co2(store, engagement_id) == total_co2(150.3)


def test_a_bill_for_two_facilities_is_never_added_up(store: FakeStore) -> None:
    engagement_id = make_engagement()
    boise = {**meter(50, "GM-2"), "facility_name": "Boise Depot"}  # a site Setup does not know
    rows_of(store, engagement_id, [meter(100, "GM-1"), boise])
    record = record_of(engagement_id)["record"]
    assert record["quantity"]["number"] == 100 and record["fuel"] == "Natural gas"
    assert [p["value"] for p in record["reference"]] == ["Kent Cannery", "GM-1"]
    accept(engagement_id)
    assert not [d for d in decisions() if d.get("folded_into_total")]
    assert co2(store, engagement_id) == total_co2(100)
    second = [i for i in store.results[DOC][0]["items"] if i["record_index"] == 1]
    with scoped(S1Scope.tenant(ORG_A)):
        for one in second:
            reviews_api.current_service().submit_decision(candidate_of(one), "accepted", "member@acme.test",
                                                          org_id=str(ORG_A))
    assert co2(store, engagement_id) == total_co2(150)  # each site's own figure
    assert record_of(engagement_id)["accepted"] is not None


def test_a_folded_value_is_logged_as_counted_in_the_total_and_accept_all_leaves_it(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    found = asyncio.run(_admin("SELECT event_type FROM audit_logs WHERE target_id = $1", engagement_id))
    types = [r["event_type"] for r in found]
    assert "review_value_folded_into_total" in types and "review_value_rejected" not in types
    with scoped(S1Scope.tenant(ORG_A)):
        register = _service(store).evidence_register(engagement_id, lambda record: True)
    assert activity_log.EVENT_LABELS["review_value_folded_into_total"] == "Counted in the document's total"
    words = [v["decision"] for v in register["values"]]
    assert words.count("Counted in the document's total") == 1 and "rejected" not in words
    with scoped(S1Scope.tenant(ORG_A)):
        saved = reviews_api.current_service().list_by_document(DOC)
    plan = plan_accept_all(store.results[DOC], saved, document_id=DOC, evidence_id=EVIDENCE)
    assert not [c for c in plan.accept if c.get("record_index") == 1]
    folded = [i["candidate_id"] for i in store.results[DOC][0]["items"] if i["record_index"] == 1]
    named = plan_accept_all(store.results[DOC], saved, document_id=DOC, evidence_id=EVIDENCE,
                            field_keys=[folded[0], f"candidate:{folded[1]}"])
    left = [e for e in named.skipped if e["reason"] == "counted_in_total"]
    assert named.accept == [] and left == [{"field": folded[0], "reason": "counted_in_total"},
                                           {"field": folded[1], "reason": "counted_in_total"}]
    assert named.values == plan.values  # named or not, a value counted in the total is not one of the values
    preview = call("GET", f"{BASE}/{engagement_id}/documents/{DOC}/accept-all/preview?field_keys={folded[0]}", "a_member")
    assert preview.status_code == 200, preview.text
    assert preview.json()["would_accept"] == 0 and preview.json()["held"].get("counted_in_total") == 1


def review(engagement_id: str, one: dict, value: Any, unit: str | None) -> Any:
    return call("PUT", f"/api/v1/evidence/{EVIDENCE}/fields/{one['field_name']}/review", "a_member", {
        "candidate": candidate_of(one), "decision": "edited", "reviewed_value": value, "reviewed_unit": unit,
        "reviewer_note": "checked"})


def test_a_value_counted_in_the_total_cannot_be_decided_until_the_accept_is_undone(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    signed = accept(engagement_id)["accepted"]
    second = next(i for i in store.results[DOC][0]["items"]
                  if i["record_index"] == 1 and i["field_name"] == "activity_quantity")
    detail = {"code": "counted_in_total",
              "message": "This value is counted in the document's total. Undo accept to change it."}
    refused = review(engagement_id, second, 60, "MMBtu")
    assert refused.status_code == 409 and refused.json()["detail"] == detail, refused.text
    added = call("POST", f"/api/v1/documents/{DOC}/added-values", "a_member", {
        "field_name": "activity_quantity", "record_index": 1, "value": 60, "unit": "MMBtu", "note": "checked"})
    assert added.status_code == 409 and added.json()["detail"] == detail, added.text
    assert co2(store, engagement_id) == total_co2(150.3)
    assert record_of(engagement_id)["accepted"] == signed
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    assert review(engagement_id, second, 60, "MMBtu").status_code == 200


def test_a_value_added_to_a_record_counted_in_the_total_cannot_be_removed_until_the_accept_is_undone(
        store: FakeStore) -> None:
    engagement_id = two_meters(store)
    added = call("POST", f"/api/v1/documents/{DOC}/added-values", "a_member", {
        "field_name": "heat_content", "record_index": 1, "value": 1.03, "unit": "MMBtu/Mcf", "note": "checked"})
    assert added.status_code == 201, added.text
    accept(engagement_id)
    held = decisions()
    removed = call("DELETE", f"/api/v1/documents/{DOC}/added-values/{added.json()['review_decision_id']}", "a_member")
    assert removed.status_code == 409 and removed.json()["detail"]["code"] == "counted_in_total", removed.text
    assert decisions() == held
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    removed = call("DELETE", f"/api/v1/documents/{DOC}/added-values/{added.json()['review_decision_id']}", "a_member")
    assert removed.status_code == 200, removed.text


def test_a_refused_accept_can_still_be_undone(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    first = next(i for i in store.results[DOC][0]["items"]
                 if i["record_index"] == 0 and i["field_name"] == "activity_quantity")
    assert review(engagement_id, first, 155, "MMBtu").status_code == 200
    assert call("POST", url(engagement_id, "/accept"), "a_member").json()["detail"] == "record_out_of_date"
    shown = record_of(engagement_id)
    assert shown["accepted"] is None and shown["can_undo_accept"] is True
    assert shown["record"]["quantity"]["number"] == 155
    signed = accept(engagement_id)  # the second click goes through: the first Accept is taken back in it
    assert signed["accepted"] is not None and signed["can_undo_accept"] is True
    # one standing decision per value: the reviewer's 155 (the record's total now), the second Accept's fuel, one fold
    assert standing("activity_quantity") == [155.0] and standing("activity_quantity", 1) == []
    assert standing("fuel_type") == ["natural_gas"] and len(live_marks()) == 1
    assert co2(store, engagement_id) == total_co2(155)
    undone = call("POST", url(engagement_id, "/undo-accept"), "a_member")
    assert undone.status_code == 200 and undone.json()["can_undo_accept"] is False
    assert not live_marks()
    assert standing("activity_quantity") == [155.0]  # the reviewer's own decision; nothing either Accept wrote
    assert standing("fuel_type") == [] and standing("activity_quantity", 1) == []
    assert co2(store, engagement_id) == pytest.approx(0)
    second = [i for i in store.results[DOC][0]["items"] if i["record_index"] == 1]
    with scoped(S1Scope.tenant(ORG_A)):  # the second meter on its own counts its own figure, once
        for one in second:
            reviews_api.current_service().submit_decision(candidate_of(one), "accepted", "member@acme.test",
                                                          org_id=str(ORG_A))
    assert standing("activity_quantity", 1) == [50.2]
    assert co2(store, engagement_id) == total_co2(50.2)


def test_undo_right_after_a_refused_accept_takes_the_first_accept_back(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    first = next(i for i in store.results[DOC][0]["items"]
                 if i["record_index"] == 0 and i["field_name"] == "activity_quantity")
    assert review(engagement_id, first, 155, "MMBtu").status_code == 200
    assert call("POST", url(engagement_id, "/accept"), "a_member").json()["detail"] == "record_out_of_date"
    undone = call("POST", url(engagement_id, "/undo-accept"), "a_member")
    assert undone.status_code == 200 and undone.json()["can_undo_accept"] is False
    assert not live_marks()
    assert standing("activity_quantity") == [155.0]  # the reviewer's own decision; nothing Accept wrote
    assert standing("fuel_type") == [] and co2(store, engagement_id) == pytest.approx(0)


def standing(field_name: str, record_index: int = 0) -> list[Any]:
    """The values that stand on a field of a record: decisions not taken back, folding marks left out."""

    live = [d for d in without_retracted(decisions()) if not d.get("folded_into_total") and d["field_name"] == field_name
            and str(d["candidate_id"]).endswith(f"::r{record_index}")]
    return [float(d["reviewed_value"]) if d["decision"] == "edited" and field_name == "activity_quantity"
            else d.get("reviewed_value") or d["candidate_snapshot"].get("normalized_value") for d in live]


def test_an_accept_after_a_refused_one_takes_the_first_accept_back_so_undo_counts_each_value_once(
        store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    gm1 = next(i for i in store.results[DOC][0]["items"]
               if i["record_index"] == 0 and i["field_name"] == "meter_number")
    assert review(engagement_id, gm1, "GM-1A", None).status_code == 200
    refused = call("POST", url(engagement_id, "/accept"), "a_member")
    assert refused.status_code == 409 and refused.json() == {"detail": "record_out_of_date",
                                                             "fields": ["ref-meter_number"]}
    shown = record_of(engagement_id)
    assert shown["accepted"] is None and shown["can_undo_accept"] is True
    signed = accept(engagement_id)
    assert signed["accepted"] is not None and signed["can_undo_accept"] is True
    # one standing decision per value: the first Accept's are taken back, the second Accept's stand
    assert standing("activity_quantity") == [150.3]
    assert standing("fuel_type") == ["natural_gas"]
    assert standing("meter_number") == ["GM-1A", "GM-1A"]  # the reviewer's, and the second Accept's
    assert len(live_marks()) == 1
    assert co2(store, engagement_id) == total_co2(150.3)
    undone = call("POST", url(engagement_id, "/undo-accept"), "a_member")
    assert undone.status_code == 200 and undone.json()["can_undo_accept"] is False
    # nothing either Accept wrote stands; the reviewer's own decision does
    assert standing("activity_quantity") == [] and standing("fuel_type") == [] and not live_marks()
    assert standing("meter_number") == ["GM-1A"]
    assert co2(store, engagement_id) == pytest.approx(0)
    second = [i for i in store.results[DOC][0]["items"] if i["record_index"] == 1]
    with scoped(S1Scope.tenant(ORG_A)):  # the second meter on its own counts its own figure, once
        for one in second:
            reviews_api.current_service().submit_decision(candidate_of(one), "accepted", "member@acme.test",
                                                          org_id=str(ORG_A))
    assert co2(store, engagement_id) == total_co2(50.2)


def test_an_accept_after_one_un_accepted_by_a_decision_takes_the_first_accept_back(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    start = next(i for i in store.results[DOC][0]["items"]
                 if i["record_index"] == 0 and i["field_name"] == "service_period_start")
    assert review(engagement_id, start, "2025-01-02", None).status_code == 200
    assert record_of(engagement_id)["accepted"] is None
    accept(engagement_id)  # not refused: the record does not hold the date apart from the decision
    assert standing("activity_quantity") == [150.3] and len(live_marks()) == 1
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    assert standing("activity_quantity") == [] and standing("fuel_type") == [] and not live_marks()
    assert co2(store, engagement_id) == pytest.approx(0)


def test_an_accept_after_a_refused_one_keeps_what_the_first_accept_removed_for_undo_to_give_back(
        store: FakeStore) -> None:
    engagement_id = two_meters(store)
    gm1 = next(i for i in store.results[DOC][0]["items"]
               if i["record_index"] == 0 and i["field_name"] == "meter_number")
    with scoped(S1Scope.tenant(ORG_A)):  # decided one by one before the record
        reviews_api.current_service().submit_decision(candidate_of(gm1), "accepted", "member@acme.test",
                                                      org_id=str(ORG_A))
    record = record_of(engagement_id)["record"]
    kept = [p for p in record["reference"] if p["id"] != "ref-meter_number"]
    assert put(engagement_id, {**record, "reference": kept}).status_code == 200
    accept(engagement_id)  # GM-1 is no longer on the record: its decision is taken back
    assert standing("meter_number") == []
    first = next(i for i in store.results[DOC][0]["items"]
                 if i["record_index"] == 0 and i["field_name"] == "activity_quantity")
    assert review(engagement_id, first, 155, "MMBtu").status_code == 200
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 409
    accept(engagement_id)  # takes the first Accept back (GM-1 given back), then takes GM-1 back again itself
    assert standing("meter_number") == [] and co2(store, engagement_id) == total_co2(155)
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    assert standing("meter_number") == ["GM-1"]  # given back as it was decided
    assert standing("activity_quantity") == [155.0] and standing("fuel_type") == [] and not live_marks()


def test_a_fold_made_before_setup_listed_two_facilities_shows_out_of_date_and_is_redone(store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows = [{**meter(100, "GM-1"), "account_number": "11111111"}, {**meter(50, "GM-2"), "account_number": "22222222"}]
    for row in rows:
        del row["facility_name"]
    rows_of(store, engagement_id, rows)
    accept(engagement_id)
    changed = call("PATCH", f"{BASE}/{engagement_id}", "a_member", {"settings": {"facilities": [
        {**KENT, "accountNumbers": ["11111111"]},
        {"facilityId": "F2", "name": "Boise Depot", "accountNumbers": ["22222222"]}]}})
    assert changed.status_code == 200, changed.text
    assert record_of(engagement_id)["accepted"] is None
    refused = call("POST", url(engagement_id, "/accept"), "a_member")
    assert refused.status_code == 409 and refused.json()["detail"] == "record_out_of_date", refused.text
    assert record_of(engagement_id)["record"]["quantity"]["number"] == 100
    accept(engagement_id)
    assert not live_marks() and co2(store, engagement_id) == total_co2(100)


def test_a_fold_whose_records_are_read_again_as_two_fuels_shows_out_of_date_and_is_redone(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    read = store.results[DOC][0]
    items = [{**i, "normalized_value": "propane", "raw_value": "propane"}
             if i["record_index"] == 1 and i["field_name"] == "fuel_type" else i for i in read["items"]]
    store.results[DOC].append({**read, "items": items, "created_at": datetime.now(UTC).isoformat()})
    assert record_of(engagement_id)["accepted"] is None
    refused = call("POST", url(engagement_id, "/accept"), "a_member")
    assert refused.status_code == 409 and refused.json()["detail"] == "record_out_of_date", refused.text
    record = record_of(engagement_id)["record"]
    assert record["quantity"]["number"] == 100.1 and record["fuel"] == "Natural gas"
    assert not live_marks()
    accept(engagement_id)
    assert not live_marks() and co2(store, engagement_id) == total_co2(100.1)


def test_a_fuel_log_total_that_crosses_the_reporting_period_says_so_on_its_line(store: FakeStore) -> None:
    engagement_id = make_engagement()
    mobile_rows(store, engagement_id, [
        {"fuel_type": "diesel", "activity_quantity": (10, "gal"), "transaction_date": "2024-12-20"},
        {"fuel_type": "diesel", "activity_quantity": (15, "gal"), "transaction_date": "2025-04-02"}])
    accept(engagement_id)
    with scoped(S1Scope.tenant(ORG_A)):
        result = _service(store).recalculate({**_engagement(), "id": engagement_id}, lambda record: True)
    (line,) = result["categories"]["mobile_combustion"]["lines"]
    assert "crosses_reporting_period" in line["flags"]


def live_marks() -> list[dict]:
    found = decisions()
    gone = {str(d.get("retracts_review_decision_id")) for d in found if d.get("decision") == "retracted"}
    return [d for d in found if d.get("folded_into_total") and str(d["review_decision_id"]) not in gone]
