"""PRO-101 through the real app, Postgres and RLS: one record per document with one Accept (the Record and Reference
information boxes). The record is built on the read and the review decisions; Accept writes the decisions a
field-by-field accept writes, so the totals are the same. Fictional data only.

Hand-worked: natural gas is 53.06 kg CO2 per MMBtu, so 100 MMBtu is 100 x 53.06 / 1000 = 5.306 t CO2.
"""

from __future__ import annotations

import asyncio
import copy
import json
import threading
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import anyio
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
from backend.tests.db.test_engagements import BASE, ORG_A, _admin, _call, _seed, call, pytestmark  # noqa: F401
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
    """The stationary CO2 of the recalculation, with the engagement's Setup as it is saved."""

    settings = call("GET", f"{BASE}/{engagement_id}", "a_member").json()["settings"]
    with scoped(S1Scope.tenant(ORG_A)):
        result = _service(store).recalculate({**_engagement(), "id": engagement_id, "settings": settings}, lambda record: True)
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
    assert set(signed) == {"by", "initials", "at"} and signed["by"] and signed["initials"] and signed["at"].endswith("Z")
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


def test_the_activity_list_shows_an_undo_accept_as_one_line_and_the_export_keeps_every_event(
        store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    feed_url = f"{BASE}/{engagement_id}/activity"
    added = call("POST", f"/api/v1/documents/{DOC}/added-values", "a_member", {
        "field_name": "heat_content", "value": 1.03, "unit": "MMBtu/Mcf", "note": "checked"})
    assert added.status_code == 201, added.text
    assert call("DELETE", f"/api/v1/documents/{DOC}/added-values/{added.json()['review_decision_id']}",
                "a_member").status_code == 200  # removed by hand: keeps its own line
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200

    def listed(query: str) -> list[dict]:
        out, cursor = [], ""
        while True:
            page = call("GET", f"{feed_url}{query}{cursor}", "a_member").json()
            out += page["items"]
            if not page["next_cursor"]:
                return out
            assert len(page["items"]) == 2  # a page is full after the taken-back rows are left out
            cursor = f"&cursor={page['next_cursor']}"

    stored = asyncio.run(_admin("SELECT count(*) AS n FROM audit_logs WHERE engagement_id = $1::uuid "
                                "AND event_type = 'review_value_removed'", engagement_id))[0]["n"]
    assert stored == 7  # the one by hand and six written by the Undo, all still stored
    shown = listed("?limit=2")
    assert [i["id"] for i in shown] == [i["id"] for i in listed("?limit=200")]
    assert shown[0]["summary"].endswith("undid the Accept of the record of bill.pdf")
    assert [i["event_type"] for i in shown].count("review_value_removed") == 1
    assert [i["event_type"] for i in listed("?limit=2&types=review_value_removed")] == ["review_value_removed"]
    assert [i["summary"] for i in listed(f"?limit=200&target_type=document&target_id={DOC}")] == [
        i["summary"] for i in shown if i["target"]["type"] == "document"]
    exported = call("GET", f"{feed_url}/export.csv", "a_member").text
    assert exported.count("removed an added value") == 7 and "undid the Accept of the record" in exported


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


# 1: an Accept is one write: its decisions, its sign-off and its audit events are saved together or not at all
def broken_write(monkeypatch: pytest.MonkeyPatch, *, after: bool = False) -> Any:
    """The next write of review decisions fails: before anything is saved, or (``after``) once it is committed, as when the
    process dies before it can answer. Returns a function that repairs it."""

    real = PostgresReviewDecisionRepository.run_locked

    def fails(self: Any, document_id: str, decide: Any) -> Any:
        from fastapi import HTTPException

        if after:
            real(self, document_id, decide)
        raise HTTPException(status_code=503, detail="process_died")

    monkeypatch.setattr(PostgresReviewDecisionRepository, "run_locked", fails)
    return lambda: monkeypatch.setattr(PostgresReviewDecisionRepository, "run_locked", real)


def test_an_accept_saves_nothing_else_so_it_does_not_depend_on_the_saved_draft(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)

    async def never(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("an Accept writes review decisions only")

    monkeypatch.setattr(record_api, "_save", never)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert record_of(engagement_id)["accepted"] and co2(store, engagement_id) == total_co2(100)
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    assert record_of(engagement_id)["accepted"] is None and co2(store, engagement_id) == pytest.approx(0)


def test_an_accept_whose_audit_event_cannot_be_written_saves_nothing(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.repositories import review_repository

    engagement_id = make_engagement()
    add_document(store, engagement_id)
    real = review_repository.write_audit_event_sync

    def fails(connection: Any, **event: Any) -> None:
        if event["event_type"] == "document_record_accepted":  # the last one: every decision is already inserted
            raise ValueError("no audit")
        real(connection, **event)

    monkeypatch.setattr(review_repository, "write_audit_event_sync", fails)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 400
    assert decisions() == [] and record_of(engagement_id)["accepted"] is None


def test_an_edit_whose_save_fails_leaves_the_record_not_accepted_and_the_values_waiting(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    engagement_id = make_engagement()
    add_document(store, engagement_id)
    call("POST", url(engagement_id, "/accept"), "a_member")

    async def fails(*args: Any, **kwargs: Any) -> None:
        raise HTTPException(status_code=409, detail="busy_try_again")

    original = record_api._save
    monkeypatch.setattr(record_api, "_save", fails)
    assert put(engagement_id, {**record_of(engagement_id)["record"], "description": "x"}).status_code == 409
    monkeypatch.setattr(record_api, "_save", original)
    assert record_of(engagement_id)["accepted"] is None and co2(store, engagement_id) == pytest.approx(0)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert co2(store, engagement_id) == total_co2(100)


def test_an_edit_too_large_to_save_is_refused_before_anything_is_taken_back(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import workpaper_item_service

    engagement_id = make_engagement()
    add_document(store, engagement_id)
    signed = call("POST", url(engagement_id, "/accept"), "a_member").json()["accepted"]
    monkeypatch.setattr(workpaper_item_service, "MAX_PAYLOAD_BYTES", 100)
    response = put(engagement_id, {**record_of(engagement_id)["record"], "description": "x"})
    assert response.status_code == 409 and response.json() == {"detail": "too_many_saved_changes"}
    assert record_of(engagement_id)["accepted"] == signed and co2(store, engagement_id) == total_co2(100)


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


def _values_of(engagement_id: str) -> dict:
    tree = call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member")
    assert tree.status_code == 200, tree.text
    return next(s["counts"] for s in tree.json()["blocks"]["supporting"]["scopes"] if s["counts"]["documents"])


def test_a_value_cleared_before_accept_counts_nowhere_and_comes_back_on_undo(store: FakeStore) -> None:
    """Nobody had decided the meter number the read found: cleared from the record, it is not used, not waiting, and
    Accept all does not take it. Undo accept puts it back to review."""
    engagement_id = make_engagement()
    items = add_document(store, engagement_id)
    meter = {**copy.deepcopy(next(i for i in items if i["field_name"] == "facility_name")), "field_name": "meter_number",
             "candidate_id": f"candidate::{EVIDENCE}::{DOC}::meter_number", "normalized_value": "GM-55102"}
    store.results[DOC][-1]["items"].append(meter)
    before = _values_of(engagement_id)
    record = record_of(engagement_id)["record"]
    assert "ref-meter_number" in {p["id"] for p in record["reference"]}
    record["reference"] = [p for p in record["reference"] if p["id"] != "ref-meter_number"]
    put(engagement_id, record)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    counts = _values_of(engagement_id)
    assert counts["to_review"] == 0 and counts["accepted"] == counts["values"] > 0
    assert "meter_number" not in {d["field_name"] for d in decisions()}
    preview = call("GET", f"{BASE}/{engagement_id}/documents/{DOC}/accept-all/preview", "a_member").json()
    assert preview["would_accept"] == 0 and preview["held"] == {"already_decided": 6}
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    assert _values_of(engagement_id) == before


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


def test_a_failed_accept_takes_no_decision_back(store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    other_accepts(store, "facility_name")
    remove_facility(engagement_id)
    repair = broken_write(monkeypatch)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 503
    repair()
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


def items_of(store: FakeStore, index: int) -> list[dict]:
    return [i for i in store.results[DOC][-1]["items"] if i["record_index"] == index]


def accept_values(store: FakeStore, index: int) -> None:
    """Every value of one read record accepted one by one."""

    with scoped(S1Scope.tenant(ORG_A)):
        for one in items_of(store, index):
            reviews_api.current_service().submit_decision(candidate_of(one), "accepted", "member@acme.test",
                                                          org_id=str(ORG_A))


def accept_all(engagement_id: str) -> Any:
    response = call("POST", f"{BASE}/{engagement_id}/documents/{DOC}/accept-all", "a_member", {})
    assert response.status_code == 200, response.text
    return response.json()


def undo(engagement_id: str) -> Any:
    response = call("POST", url(engagement_id, "/undo-accept"), "a_member")
    assert response.status_code == 200, response.text
    return response.json()


def out_of_date(engagement_id: str) -> list[str]:
    """The Accept is refused once; the names of the values that changed."""

    response = call("POST", url(engagement_id, "/accept"), "a_member")
    assert response.status_code == 409 and response.json()["detail"] == "record_out_of_date", response.text
    return response.json()["fields"]


def reread(store: FakeStore, engagement_rows: list[dict[str, Any]]) -> None:
    """The document is read again: ``engagement_rows`` as ``rows_of`` takes them."""

    before = store.results[DOC]
    document = store.documents.pop()
    rows_of(store, document["engagement_id"], engagement_rows)
    again = {**store.results[DOC][0], "created_at": datetime.now(UTC).isoformat()}
    store.results[DOC] = [*before, again]


def test_the_total_is_kept_apart_from_the_reads_records(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    with scoped(S1Scope.tenant(ORG_A)):  # the reviewer's own decision on the first meter, before the Accept
        reviews_api.current_service().submit_decision(candidate_of(items_of(store, 0)[1]), "accepted",
                                                      "member@acme.test", org_id=str(ORG_A))
    before = decisions()
    shown = accept(engagement_id)
    assert shown["counted_in_total"] == [0, 1]
    written = decisions()[len(before):]
    assert len({d["accept_id"] for d in written}) == 1 and all(d["accept_id"] and d["document_total"] for d in written)
    assert not {d["candidate_id"] for d in written} & {i["candidate_id"] for i in store.results[DOC][0]["items"]}
    assert [d["accept"] is not None for d in written] == [True] + [False] * (len(written) - 1)
    assert {d["decision"] for d in written} == {"accepted"}  # as the read adds up
    with scoped(S1Scope.tenant(ORG_A)):
        (only,) = _service(store).reviewed_records(engagement_id, lambda record: True)
    assert only.holds_total and only.reviewed("activity_quantity") == 150.3
    shown = undo(engagement_id)
    assert shown["counted_in_total"] == [] and shown["can_undo_accept"] is False
    assert [d["review_decision_id"] for d in without_retracted(decisions())] == [before[0]["review_decision_id"]]


def test_undo_gives_every_meter_back_and_accept_counts_the_total_again(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    undo(engagement_id)
    assert co2(store, engagement_id) == pytest.approx(0)
    assert record_of(engagement_id)["record"]["quantity"]["number"] == 150.3
    accept_values(store, 1)  # the second meter is a record of its own again
    assert co2(store, engagement_id) == total_co2(50.2)
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(150.3)


@pytest.mark.parametrize("second", [meter(5, "GM-2", unit="therms"), meter(5, "GM-2", unit="CCF")])
def test_units_that_cannot_be_added_leave_the_quantity_for_the_reviewer(store: FakeStore, second: dict) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100, "GM-1"), second])
    record = record_of(engagement_id)["record"]
    assert record["quantity"]["number"] is None and record["quantity"]["unit"] is None
    response = call("POST", url(engagement_id, "/accept"), "a_member")
    assert response.status_code == 422 and {"quantity.number", "quantity.unit"} <= set(response.json()["missing"])
    assert decisions() == []


def test_two_fuels_are_never_totalled_even_when_one_names_no_fuel_of_the_tables(store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100, "GM-1"), meter(5, "GM-2", fuel="fuel_oil")])
    assert record_of(engagement_id)["record"]["quantity"]["number"] == 100  # the first record's own
    assert accept(engagement_id)["counted_in_total"] == []
    assert co2(store, engagement_id) == total_co2(100)


def test_two_facilities_only_sustentras_ai_read_are_never_totalled(store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100, "GM-1"), {**meter(50, "GM-2"), "facility_name": "Boise Depot"}])
    for one in store.results[DOC][0]["items"]:
        one["validation_flags"] = ["ai_suggested"]
    assert record_of(engagement_id)["record"]["quantity"]["number"] == 100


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


def test_a_value_cleared_from_a_distance_only_record_stays_uncounted_until_undo(store: FakeStore) -> None:
    """There is no decision on a quantity to keep what was left out: it is on the Accept's first decision, and an Accept
    made again after another edit still says so."""

    engagement_id = make_engagement()
    mobile_rows(store, engagement_id, [{"fuel_type": "diesel", "distance": (420, "mi"), "transaction_date": "2025-03-01",
                                        "merchant_or_supplier": "Cardlock"}])
    before = _values_of(engagement_id)
    record = record_of(engagement_id)["record"]
    record["reference"] = [p for p in record["reference"] if p["value"] != "Cardlock"]
    for description in (None, "Second look"):
        assert put(engagement_id, {**record, "description": description}).status_code == 200
        accept(engagement_id)
        counts = _values_of(engagement_id)
        assert counts["to_review"] == 0 and counts["accepted"] == counts["values"] == before["values"] - 1
        assert "merchant_or_supplier" not in {d["field_name"] for d in decisions() if d["decision"] != "retracted"}
        preview = call("GET", f"{BASE}/{engagement_id}/documents/{DOC}/accept-all/preview", "a_member").json()
        assert preview["would_accept"] == 0
    assert call("POST", url(engagement_id, "/undo-accept"), "a_member").status_code == 200
    assert _values_of(engagement_id) == before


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
    asyncio.run(_admin("UPDATE workpaper_items SET payload = payload #- '{documentRecord,level2}' "
                       "#- '{documentRecord,shape}' WHERE item_key = $1", DOC))
    shown = record_of(engagement_id)["record"]
    assert shown["quantity"]["number"] == 150.3 and shown["period_end"] == "2025-02-14"
    assert shown["description"] == "kept"
    assert "quantity.number" in out_of_date(engagement_id)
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
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(150.3)


def test_a_bill_for_two_facilities_is_never_added_up(store: FakeStore) -> None:
    engagement_id = make_engagement()
    boise = {**meter(50, "GM-2"), "facility_name": "Boise Depot"}  # a site Setup does not know
    rows_of(store, engagement_id, [meter(100, "GM-1"), boise])
    record = record_of(engagement_id)["record"]
    assert record["quantity"]["number"] == 100 and record["fuel"] == "Natural gas"
    assert [p["value"] for p in record["reference"]] == ["Kent Cannery", "GM-1"]
    accept(engagement_id)
    assert not [d for d in decisions() if d["document_total"]]
    assert co2(store, engagement_id) == total_co2(100)
    accept_values(store, 1)
    save_facilities(engagement_id, [KENT, {"facilityId": "F2", "name": "Boise Depot"}])
    assert co2(store, engagement_id) == total_co2(150)  # each site's own figure
    assert record_of(engagement_id)["accepted"] is not None


def test_a_value_in_the_total_is_logged_as_counted_in_it_and_accept_all_leaves_it(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    found = asyncio.run(_admin("SELECT event_type FROM audit_logs WHERE target_id = $1", engagement_id))
    types = [r["event_type"] for r in found]
    assert types.count("review_values_counted_in_total") == 1 and "review_value_rejected" not in types
    feed = call("GET", f"{BASE}/{engagement_id}/activity", "a_member")
    assert feed.status_code == 200 and "counted 2 records on" in feed.text and "in the document's total" in feed.text
    with scoped(S1Scope.tenant(ORG_A)):
        register = _service(store).evidence_register(engagement_id, lambda record: True)
    assert activity_log.EVENT_LABELS["review_values_counted_in_total"] == "Counted in the document's total"
    words = [v["decision"] for v in register["values"]]
    assert words.count("Counted in the document's total") == 14 and "rejected" not in words  # both meters' values
    assert words.count("accepted") == len(words) - 14 == 7  # the total's own
    with scoped(S1Scope.tenant(ORG_A)):
        saved = reviews_api.current_service().list_by_document(DOC)
    plan = plan_accept_all(store.results[DOC], saved, document_id=DOC, evidence_id=EVIDENCE)
    assert not [c for c in plan.accept if c.get("record_index") == 1]
    assert plan.accept == [] and plan.values == 7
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


def review(engagement_id: str, one: dict, value: Any, unit: str | None, decision: str = "edited") -> Any:
    return call("PUT", f"/api/v1/evidence/{EVIDENCE}/fields/{one['field_name']}/review", "a_member", {
        "candidate": candidate_of(one), "decision": decision, "reviewed_value": value, "reviewed_unit": unit,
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


def standing(field_name: str, record_index: int = 0) -> list[Any]:
    """The values that stand on a field of a read record: decisions not taken back."""

    live = [d for d in without_retracted(decisions()) if d["field_name"] == field_name
            and str(d["candidate_id"]).endswith(f"::r{record_index}")]
    return [float(d["reviewed_value"]) if field_name == "activity_quantity" else d["reviewed_value"] for d in live]


def totals() -> list[float]:
    """The quantity of every total that is not taken back (never more than one)."""

    return [float(d["reviewed_value"]) for d in without_retracted(decisions())
            if d["document_total"] and d["field_name"] == "activity_quantity"]


def edited_quantity(engagement_id: str, number: float) -> dict:
    shown = record_of(engagement_id)["record"]
    response = put(engagement_id, {**shown, "quantity": {**shown["quantity"], "number": number}})
    assert response.status_code == 200, response.text
    return response.json()


def test_a_refused_accept_can_still_be_undone(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    reread(store, [meter(100.1, "GM-1"), meter(60, "GM-2", "2025-01-15", "2025-02-14")])
    assert out_of_date(engagement_id) == ["quantity.number"]
    shown = record_of(engagement_id)
    assert shown["accepted"] is None and shown["can_undo_accept"] is True
    assert shown["record"]["quantity"]["number"] == 160.1 and totals() == [150.3]
    shown = undo(engagement_id)
    assert shown["can_undo_accept"] is False and totals() == [] and co2(store, engagement_id) == pytest.approx(0)
    accept(engagement_id)
    assert totals() == [160.1] and co2(store, engagement_id) == total_co2(160.1)


def test_an_accept_after_a_refused_one_replaces_the_earlier_accept_so_undo_leaves_no_total(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    reread(store, [meter(100.1, "GM-1"), meter(60, "GM-2", "2025-01-15", "2025-02-14")])
    out_of_date(engagement_id)
    accept(engagement_id)
    assert totals() == [160.1] and co2(store, engagement_id) == total_co2(160.1)
    undo(engagement_id)
    assert totals() == [] and co2(store, engagement_id) == pytest.approx(0)
    accept_values(store, 1)  # the second meter on its own counts its own figure, once
    assert co2(store, engagement_id) == total_co2(60)


def test_an_accept_of_one_record_after_a_refused_one_keeps_what_the_first_accept_removed_for_undo_to_give_back(
        store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_document(store, engagement_id)
    other_accepts(store, "facility_name")
    remove_facility(engagement_id)
    accept(engagement_id)  # the facility is no longer on the record: its decision is taken back
    assert not other_counts("facility_name")
    first = next(i for i in store.results[DOC][0]["items"] if i["field_name"] == "activity_quantity")
    assert review(engagement_id, first, 155, "MMBtu").status_code == 200
    assert out_of_date(engagement_id) == ["quantity.number"]
    accept(engagement_id)  # replaces the first Accept, and takes the facility back again itself
    # the line the reviewer removed places the bill no longer, and nothing else on the record names a facility
    assert not other_counts("facility_name") and co2(store, engagement_id) == pytest.approx(0)
    undo(engagement_id)
    assert other_counts("facility_name") and record_of(engagement_id)["can_undo_accept"] is False
    # the reviewer's own 155 is the only quantity left standing
    assert [d["reviewed_value"] for d in without_retracted(decisions()) if d["field_name"] == "activity_quantity"] == [155]


def test_an_accept_of_the_first_record_is_left_as_it_is_under_a_total(store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100.1, "GM-1")])
    accept(engagement_id)
    reread(store, [meter(100.1, "GM-1"), meter(50.2, "GM-2")])
    shown = record_of(engagement_id)  # the record is the document's total now, not yet accepted; the first meter still counts
    assert shown["accepted"] is None and shown["record"]["quantity"]["number"] == 150.3
    assert co2(store, engagement_id) == total_co2(100.1)
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(150.3)
    undo(engagement_id)
    assert standing("activity_quantity") == [100.1] and co2(store, engagement_id) == total_co2(100.1)
    undo(engagement_id)
    assert co2(store, engagement_id) == pytest.approx(0) and record_of(engagement_id)["can_undo_accept"] is False


def two_accounts(store: FakeStore) -> str:
    """Two meters on two accounts, with no facility printed: Setup's account numbers decide whether they are one site."""

    engagement_id = make_engagement()
    rows = [{**meter(100, "GM-1"), "account_number": "11111111"}, {**meter(50, "GM-2"), "account_number": "22222222"}]
    for row in rows:
        del row["facility_name"]
    rows_of(store, engagement_id, rows)
    return engagement_id


def save_facilities(engagement_id: str, facilities: list[dict[str, Any]]) -> None:
    """Setup saved with these facilities, naming the version of the list it was made from when the engagement has one."""

    rev = call("GET", f"{BASE}/{engagement_id}", "a_member").json().get("facilities_rev")
    changed = call("PATCH", f"{BASE}/{engagement_id}", "a_member", {
        "settings": {"facilities": facilities}, **({} if rev is None else {"facilities_rev": rev})})
    assert changed.status_code == 200, changed.text


def set_facilities(engagement_id: str, *accounts: list[str]) -> None:
    facilities = [{**KENT, "accountNumbers": accounts[0]}]
    if len(accounts) > 1:
        facilities.append({"facilityId": "F2", "name": "Boise Depot", "accountNumbers": accounts[1]})
    save_facilities(engagement_id, facilities)


def test_an_accepted_total_stops_counting_when_setup_parts_its_records(store: FakeStore) -> None:
    engagement_id = two_accounts(store)
    set_facilities(engagement_id, ["11111111", "22222222"])
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(150)
    set_facilities(engagement_id, ["11111111"], ["22222222"])
    assert record_of(engagement_id)["accepted"] is None and co2(store, engagement_id) == pytest.approx(0)
    assert "quantity.number" in out_of_date(engagement_id)
    assert record_of(engagement_id)["record"]["quantity"]["number"] == 100
    accept(engagement_id)
    assert totals() == [] and co2(store, engagement_id) == total_co2(100)
    accept_values(store, 1)
    assert co2(store, engagement_id) == total_co2(150)  # each site's own


def test_a_total_whose_records_are_read_again_as_two_fuels_stops_counting(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    reread(store, [meter(100.1, "GM-1"), meter(50.2, "GM-2", "2025-01-15", "2025-02-14", fuel="propane")])
    assert record_of(engagement_id)["accepted"] is None and co2(store, engagement_id) == pytest.approx(0)
    out_of_date(engagement_id)
    record = record_of(engagement_id)["record"]
    assert record["quantity"]["number"] == 100.1 and record["fuel"] == "Natural gas"
    accept(engagement_id)
    assert totals() == [] and co2(store, engagement_id) == total_co2(100.1)


# --- the failures the reviewer reproduced on the fold marks (e77ba992) ---------------------------------------------------
def test_failure_1_a_total_edited_accepted_again_undone_then_accept_all_counts_each_meter_once(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    edited_quantity(engagement_id, 155)
    assert co2(store, engagement_id) == pytest.approx(0)  # un-accepted until Accept is clicked again
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(155)
    undo(engagement_id)
    assert accept_all(engagement_id)["accepted"] == 0  # the 155 is an edit nobody accepted: the document is left
    assert co2(store, engagement_id) == pytest.approx(0)
    edited_quantity(engagement_id, 150.3)
    accept_all(engagement_id)
    assert co2(store, engagement_id) == total_co2(150.3)  # was 205.2


@pytest.mark.parametrize("undone", [False, True])
def test_failure_2_a_total_saved_or_undone_before_a_second_facility_appears(store: FakeStore, undone: bool) -> None:
    engagement_id = two_accounts(store)
    set_facilities(engagement_id, ["11111111", "22222222"])
    record = record_of(engagement_id)["record"]
    assert record["quantity"]["number"] == 150
    put(engagement_id, {**record, "description": "checked"})
    if undone:
        accept(engagement_id)
        undo(engagement_id)
    set_facilities(engagement_id, ["11111111"], ["22222222"])
    assert "quantity.number" in out_of_date(engagement_id)
    shown = record_of(engagement_id)["record"]
    assert shown["quantity"]["number"] == 100 and shown["description"] == "checked"
    accept(engagement_id)
    accept_all(engagement_id)
    assert co2(store, engagement_id) == total_co2(150)  # was 200


def test_failure_3_a_draft_saved_as_two_facilities_that_are_then_merged_in_setup(store: FakeStore) -> None:
    engagement_id = two_accounts(store)
    set_facilities(engagement_id, ["11111111"], ["22222222"])
    record = record_of(engagement_id)["record"]
    assert record["quantity"]["number"] == 100
    put(engagement_id, {**record, "description": "checked"})
    set_facilities(engagement_id, ["11111111", "22222222"])
    assert "quantity.number" in out_of_date(engagement_id)
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(150)  # was 100


@pytest.mark.parametrize("undone", [False, True])
@pytest.mark.parametrize("again, total", [
    ([(100.1, "GM-1"), (50.2, "GM-2"), (7, "GM-3")], 157.3), ([(100.1, "GM-1"), (60, "GM-2")], 160.1),
    ([(100.1, "GM-1")], 100.1)])
def test_failure_4_a_total_saved_or_undone_before_a_re_read_changes_the_meters(
        store: FakeStore, undone: bool, again: list[tuple[float, str]], total: float) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100.1, "GM-1"), meter(50.2, "GM-2")])
    put(engagement_id, {**record_of(engagement_id)["record"], "description": "checked"})
    if undone:
        accept(engagement_id)
        undo(engagement_id)
    reread(store, [meter(quantity, number) for quantity, number in again])
    assert "quantity.number" in out_of_date(engagement_id)
    assert record_of(engagement_id)["record"]["quantity"]["number"] == total
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(total)  # was 150.3


@pytest.mark.parametrize("committed", [False, True])
def test_failure_5_an_accept_cut_off_at_its_write_counts_each_figure_once_whatever_comes_after(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch, committed: bool) -> None:
    engagement_id = two_meters(store)
    repair = broken_write(monkeypatch, after=committed)
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 503
    repair()
    shown = record_of(engagement_id)  # all of the Accept was saved or none of it
    assert (shown["accepted"] is not None) is committed and shown["can_undo_accept"] is committed
    assert co2(store, engagement_id) == (total_co2(150.3) if committed else pytest.approx(0))
    accept(engagement_id)
    assert totals() == [150.3] and co2(store, engagement_id) == total_co2(150.3)
    undo(engagement_id)
    accept_values(store, 1)
    assert co2(store, engagement_id) == total_co2(50.2)  # was 200.5


def test_failure_6_an_undone_accept_leaves_no_figure_of_the_total_on_a_meter(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    first = next(i for i in items_of(store, 0) if i["field_name"] == "activity_quantity")
    refused = review(engagement_id, first, 155, "MMBtu")  # the total is not a figure of the first meter
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "counted_in_total"
    edited_quantity(engagement_id, 155)
    accept(engagement_id)
    undo(engagement_id)
    assert standing("activity_quantity") == [] and standing("activity_quantity", 1) == [] and totals() == []
    accept_values(store, 0)
    accept_values(store, 1)
    assert co2(store, engagement_id) == total_co2(150.3)


def test_a_save_or_accept_of_a_version_the_document_has_left_behind_is_refused(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    seen = record_of(engagement_id)
    reread(store, [meter(100.1, "GM-1"), meter(50.2, "GM-2", "2025-01-15", "2025-02-14"), meter(7, "GM-3")])
    stale = {**seen["record"], "description": "checked", "version": seen["version"]}
    for response in (put(engagement_id, stale), call("POST", url(engagement_id, "/accept"), "a_member",
                                                     {"version": seen["version"]})):
        assert response.status_code == 409 and response.json() == {"detail": "record_out_of_date", "fields": []}
    now = record_of(engagement_id)
    assert now["record"]["quantity"]["number"] == 157.3 and now["record"]["description"] is None and decisions() == []
    assert put(engagement_id, {**now["record"], "description": "checked", "version": now["version"]}).status_code == 200


def test_a_record_a_reviewer_adds_ends_the_accepted_total_until_it_is_accepted_with_it(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    added = call("POST", f"/api/v1/documents/{DOC}/added-values", "a_member", {
        "field_name": "activity_quantity", "record_index": "new", "value": 7, "unit": "MMBtu", "note": "a third meter",
        "more": [{"field_name": n, "value": v} for n, v in meter(7, "GM-3").items()
                 if n not in ("activity_quantity",)]})
    assert added.status_code == 201, added.text
    assert record_of(engagement_id)["accepted"] is None and co2(store, engagement_id) == total_co2(7)
    assert "quantity.number" in out_of_date(engagement_id)
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(157.3)


def test_the_totals_own_value_is_not_decided_on_its_own(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    total = next(d["candidate_snapshot"] for d in decisions() if d["field_name"] == "activity_quantity")
    refused = review(engagement_id, {**total, "record_index": None}, 1, "MMBtu")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "counted_in_total"


def test_the_tree_the_schedule_and_the_accepted_values_have_the_total_as_one_record(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    with scoped(S1Scope.tenant(ORG_A)):
        service = tree_api._service()
        engagement = {**_engagement(), "id": engagement_id, "settings": {"facilities": [KENT]}}
        loaded = service.load(engagement, lambda record: True)
        (doc,) = loaded.docs
        (slot,) = doc.slots
        schedule = service.schedule(engagement, lambda record: True, slot.target)
    assert [r.reviewed("activity_quantity") for r in doc.records] == [150.3]
    assert cl.tally(doc.records) == {**cl.tally(doc.records), "values": 7, "accepted": 7, "to_review": 0}
    assert schedule is not None and [r["quantity"] for r in schedule["values"]] == [150.3] and len(schedule["rows"]) == 1
    (row,) = schedule["accepted_values"]["rows"]
    assert row["activity_quantity"][0]["number"] == 150.3 and row["accepted_by"]["name"]


def test_the_activity_log_counts_only_the_records_the_total_adds_up(store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100.1, "GM-1"), meter(50.2, "GM-2"), meter(7, "GM-3")])
    turned_down = next(i for i in items_of(store, 2) if i["field_name"] == "activity_quantity")
    assert review(engagement_id, turned_down, None, None, "rejected").status_code == 200
    accept(engagement_id)
    (event,) = asyncio.run(_admin("SELECT metadata FROM audit_logs WHERE event_type = 'review_values_counted_in_total'"))
    assert json.loads(event["metadata"])["count"] == 2 and co2(store, engagement_id) == total_co2(150.3)


def test_accept_all_waits_for_the_documents_lock_without_stopping_every_other_request(store: FakeStore) -> None:
    """A request holds the document's lock for a second and a half: the event loop goes on answering the others."""

    engagement_id = two_meters(store)
    held, gaps = threading.Event(), []

    def holds_the_lock() -> None:
        with scoped(S1Scope.tenant(ORG_A)):
            PostgresReviewDecisionRepository().run_locked(DOC, lambda stored: (held.set(), time.sleep(1.5), ([], [], None))[2])

    async def both() -> Any:
        other = asyncio.create_task(asyncio.to_thread(holds_the_lock))
        await asyncio.to_thread(held.wait, 10)
        waiting = asyncio.create_task(_call("POST", f"{BASE}/{engagement_id}/documents/{DOC}/accept-all", "a_member", {}))
        await asyncio.sleep(0)  # _call builds the whole app before it first waits: the test's set-up, not a held request
        while not waiting.done():
            before = time.monotonic()
            await asyncio.sleep(0.02)
            gaps.append(time.monotonic() - before)
        await other
        return await waiting

    assert asyncio.run(both()).status_code == 200
    assert max(gaps) < 1, max(gaps)


def test_nothing_waits_for_the_event_loop_while_it_holds_the_documents_lock(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    locked: list[bool] = []
    real_lock, real_run = PostgresReviewDecisionRepository.run_locked, anyio.from_thread.run

    def run_locked(repository: Any, document_id: str, decide: Any) -> Any:
        def under_lock(stored: list[dict]) -> Any:
            locked.append(True)
            try:
                return decide(stored)
            finally:
                locked.pop()
        return real_lock(repository, document_id, under_lock)

    def run(*args: Any, **kwargs: Any) -> Any:
        assert not locked, "waits for the event loop with the document's lock held"
        return real_run(*args, **kwargs)

    monkeypatch.setattr(PostgresReviewDecisionRepository, "run_locked", run_locked)
    monkeypatch.setattr(anyio.from_thread, "run", run)
    figure = next(i for i in items_of(store, 0) if i["field_name"] == "activity_quantity")
    assert review(engagement_id, figure, 90, "MMBtu").status_code == 409
    added = call("POST", f"/api/v1/documents/{DOC}/added-values", "a_member", {
        "field_name": "activity_quantity", "record_index": "new", "value": 7, "unit": "MMBtu", "note": "a third meter",
        "more": [{"field_name": n, "value": v} for n, v in meter(7, "GM-3").items() if n != "activity_quantity"]})
    assert added.status_code == 201, added.text
    one = next(d for d in decisions() if d.get("reviewer_entered") and d["field_name"] == "activity_quantity")
    removed = call("DELETE", f"/api/v1/documents/{DOC}/added-values/{one['review_decision_id']}", "a_member")
    assert removed.status_code == 200, removed.text
    accept_all(engagement_id)


def test_a_total_that_is_a_credit_can_be_edited_after_accept(store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100, "GM-1"), meter(-150, "GM-2")])
    record = accept(engagement_id)["record"]
    saved = put(engagement_id, {**record, "description": "a credit note"})
    assert saved.status_code == 200 and saved.json()["record"]["quantity"]["number"] == -50
    assert accept(engagement_id)["accepted"] is not None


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


@pytest.mark.parametrize("meters", [1, 2])
def test_a_value_decided_while_an_accept_is_under_way_is_not_accepted_over(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch, meters: int) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100.1, "GM-1"), meter(50.2, "GM-2")][:meters])
    real = record_api._accept

    def late(loaded: Any, *rest: Any) -> None:  # another reviewer's edit is saved after the record was worked out
        one = next(i for i in items_of(store, 0) if i["field_name"] == "activity_quantity")
        reviews_api.current_service().submit_decision(candidate_of(one), "edited", "other@acme.test", 90, "MMBtu", "checked",
                                                      str(ORG_A))
        real(loaded, *rest)

    monkeypatch.setattr(record_api, "_accept", late)
    refused = call("POST", url(engagement_id, "/accept"), "a_member")
    assert refused.status_code == 409 and refused.json() == {"detail": "busy_try_again"}
    monkeypatch.setattr(record_api, "_accept", real)
    shown = record_of(engagement_id)
    assert shown["accepted"] is None and shown["record"]["quantity"]["number"] == [90, 140.2][meters - 1]
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2([90, 140.2][meters - 1])


def signed_off_before(store: FakeStore, engagement_id: str) -> dict[str, Any]:
    """The document's record as it was accepted before PRO-124: the decisions carry no Accept id, and the sign-off names
    them on the document's saved decision."""

    record = record_of(engagement_id)["record"]
    accept_values(store, 0)
    saved = {"by": "Ana Reyes", "user_id": "u1", "at": "2026-12-20T10:00:00.000Z",
             "decision_ids": [d["review_decision_id"] for d in decisions()], "removed_ids": []}
    basis = {d["field_name"]: "" for d in decisions()}
    store_draft(engagement_id, record)
    asyncio.run(_admin("UPDATE workpaper_items SET payload = jsonb_set(jsonb_set(payload, '{documentRecord,accepted}', "
                       "$2::jsonb), '{documentRecord,basis}', $3::jsonb) WHERE item_key = $1",
                       DOC, json.dumps(saved), json.dumps(basis)))
    return saved


def test_a_record_accepted_before_this_release_stays_accepted_and_can_be_undone_or_edited(store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100, "GM-1")])
    saved = signed_off_before(store, engagement_id)
    shown = record_of(engagement_id)
    assert shown["accepted"] == {"by": saved["by"], "initials": "AR", "at": saved["at"]} and shown["can_undo_accept"]
    assert accept(engagement_id)["accepted"]["by"] == "Ana Reyes" and co2(store, engagement_id) == total_co2(100)
    shown = undo(engagement_id)
    assert shown["accepted"] is None and shown["can_undo_accept"] is False and co2(store, engagement_id) == pytest.approx(0)
    accept(engagement_id)
    edited_quantity(engagement_id, 120)
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(120)


def test_a_first_meter_accepted_before_this_release_counts_alone_until_the_total_is_accepted(store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100, "GM-1")])
    signed_off_before(store, engagement_id)
    reread(store, [meter(100, "GM-1"), meter(50, "GM-2")])
    assert record_of(engagement_id)["accepted"] is None and co2(store, engagement_id) == total_co2(100)
    assert "quantity.number" in out_of_date(engagement_id)
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(150)
    undo(engagement_id)
    assert co2(store, engagement_id) == total_co2(100)  # the first meter as it was
    accept_all(engagement_id)
    assert co2(store, engagement_id) == total_co2(150)


def test_a_total_saved_before_a_person_chooses_the_other_quantity_of_a_bill_is_out_of_date(store: FakeStore) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [{**meter(q, n, unit="therms"), "alternate_quantity": (a, "MMBtu"), "quantity_basis": "primary"}
                                   for q, n, a in ((1000, "GM-1", 100), (500, "GM-2", 50))])
    put(engagement_id, {**record_of(engagement_id)["record"], "description": "checked"})
    with scoped(S1Scope.tenant(ORG_A)):
        for index in (0, 1):
            one = next(i for i in items_of(store, index) if i["field_name"] == "quantity_basis")
            reviews_api.current_service().submit_decision(candidate_of(one), "edited", "member@acme.test", "alternate", None,
                                                          None, str(ORG_A))
    assert {"quantity.number", "quantity.unit"} <= set(out_of_date(engagement_id))
    shown = record_of(engagement_id)["record"]
    assert (shown["quantity"]["number"], shown["quantity"]["unit"], shown["description"]) == (150, "MMBtu", "checked")
    assert (shown["quantity_second"]["number"], shown["quantity_second"]["unit"]) == (1500, "therms")
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(150)


def test_a_meter_turned_down_after_the_total_was_saved_gives_it_neither_its_figure_nor_its_dates(store: FakeStore) -> None:
    engagement_id = two_meters(store)
    put(engagement_id, {**record_of(engagement_id)["record"], "description": "checked"})
    one = next(i for i in items_of(store, 1) if i["field_name"] == "activity_quantity")
    with scoped(S1Scope.tenant(ORG_A)):
        reviews_api.current_service().submit_decision(candidate_of(one), "rejected", "member@acme.test", org_id=str(ORG_A))
    assert {"quantity.number", "period_end"} <= set(out_of_date(engagement_id))
    shown = record_of(engagement_id)["record"]
    assert shown["quantity"]["number"] == 100.1 and shown["period_end"] == "2025-01-31"
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(100.1)
    undo(engagement_id)
    assert co2(store, engagement_id) == pytest.approx(0)


def test_a_re_read_that_lands_while_an_edit_is_being_saved_is_not_saved_over(
        store: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    engagement_id = two_meters(store)
    accept(engagement_id)
    shown = record_of(engagement_id)["record"]
    real = record_api._take_back_edited  # the write an edit of an accepted record makes

    def and_read_again(*args: Any) -> Any:
        after = real(*args)
        reread(store, [meter(100.1, "GM-1"), meter(50.2, "GM-2", "2025-01-15", "2025-02-14"), meter(7, "GM-3")])
        return after

    monkeypatch.setattr(record_api, "_take_back_edited", and_read_again)
    assert put(engagement_id, {**shown, "description": "checked"}).status_code == 200
    monkeypatch.setattr(record_api, "_take_back_edited", real)
    assert "quantity.number" in out_of_date(engagement_id)
    accept(engagement_id)
    assert co2(store, engagement_id) == total_co2(157.3)


@pytest.mark.parametrize("meters", [1, 2])
def test_a_fuel_the_reviewer_typed_is_kept_when_the_accepted_record_is_edited(store: FakeStore, meters: int) -> None:
    engagement_id = make_engagement()
    rows_of(store, engagement_id, [meter(100, "GM-1"), meter(50, "GM-2")][:meters])
    put(engagement_id, {**record_of(engagement_id)["record"], "fuel": "Kerosene"})
    accept(engagement_id)
    shown = record_of(engagement_id)["record"]
    assert shown["fuel"] == "Kerosene"
    assert put(engagement_id, {**shown, "description": "checked"}).json()["record"]["fuel"] == "Kerosene"
    accept(engagement_id)
    with scoped(S1Scope.tenant(ORG_A)):
        (only,) = _service(store).reviewed_records(engagement_id, lambda record: True)
    assert only.reviewed("fuel_type") == "Kerosene" and only.reviewed("activity_quantity") == [100, 150][meters - 1]


def test_an_accepted_total_whose_fuel_the_reviewer_typed_keeps_its_level_2(store: FakeStore) -> None:
    """PRO-97: the read found no fuel, so only the records that count (the accepted total) name the Level 2."""

    from backend.app.reference.emission_factor_loader import default_emission_factor_reference
    from backend.app.services import lines_before_0062

    engagement_id = make_engagement()
    rows_of(store, engagement_id, [{k: v for k, v in meter(quantity, number).items() if k != "fuel_type"}
                                   for quantity, number in ((100, "GM-1"), (50.3, "GM-2"))])
    record = record_of(engagement_id)["record"]
    assert put(engagement_id, {**record, "fuel": "Natural gas"}).status_code == 200
    accept(engagement_id)
    kept = lines_before_0062.levels_of_work(
        {}, [], [(store.documents[0], store.results[DOC], decisions(), None)], default_emission_factor_reference())
    assert kept == ["stationary:natural-gas"]


def test_a_split_document_with_a_total_keeps_both_rules(store: FakeStore) -> None:
    """The second bill's first quantity is turned down, so its second waits beside the total; only Sustentra's AI read
    where it is, so it is filed under General, and that folder is moved to the Summary documents."""

    engagement_id = make_engagement()
    second = {**meter(40, "GM-2", unit="ccf"), ALTERNATE_FIELD: (41, "MMBtu"), "quantity_basis": "primary"}
    rows_of(store, engagement_id, [meter(100, "GM-1"), second])
    next(i for i in items_of(store, 1) if i["field_name"] == "facility_name")["validation_flags"] = ["ai_suggested"]
    ids = {(n, i["field_name"]): i["candidate_id"] for n in (0, 1) for i in items_of(store, n)}
    turned_down = next(i for i in items_of(store, 1) if i["field_name"] == "activity_quantity")
    assert review(engagement_id, turned_down, None, None, "rejected").status_code == 200
    accept(engagement_id)

    def preview(*named: str) -> dict:
        response = call("GET", f"{BASE}/{engagement_id}/documents/{DOC}/accept-all/preview"
                               + "".join(f"{'&' if n else '?'}field_keys={k}" for n, k in enumerate(named)), "a_member")
        assert response.status_code == 200, response.text
        return response.json()

    offered = preview()["fields"]
    assert ids[(1, ALTERNATE_FIELD)] in offered and not {k for (n, _), k in ids.items() if n == 0} & set(offered)
    tree = call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member").json()
    accepted = tree["value_totals"]["accepted"]
    assert tree["value_totals"]["to_review"] > 0

    moved = call("POST", f"{BASE}/{engagement_id}/documents/{DOC}/placements", "a_member",
                 {"from": "stationary:general", "to": "block:summary"})
    assert moved.status_code == 200, moved.text
    named = (ids[(0, "activity_quantity")], ids[(1, ALTERNATE_FIELD)])
    assert preview()["fields"] == preview(*named)["fields"] == []
    reasons = {s["field"]: s["reason"] for s in preview(*named)["skipped"]}
    assert (reasons[named[0]], reasons[named[1]]) == ("counted_in_total", "reference_document")
    tree = call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member").json()
    assert tree["value_totals"] == {"accepted": accepted, "to_review": 0}
    assert [row["summary_record_indexes"] for row in tree["blocks"]["summary"]] == [[1]]
    assert co2(store, engagement_id) == total_co2(100)


def test_the_record_names_the_documents_records_it_does_not_hold(store: FakeStore) -> None:
    """PRO-101: a document of several sites shows its first record; the answer says which others there are."""

    engagement_id = make_engagement()
    set_sites(engagement_id, [KENT, {"facilityId": "F2", "name": "Erie Depot"}])
    add_document(store, engagement_id)
    assert record_of(engagement_id)["other_records"] == [] and record_of(engagement_id)["quantity_gap"] is None
    items = [*gas_bill_items(100, record_index=1, document_id=DOC),
             *(i for n in (2, 4) for i in gas_bill_items(250, record_index=n, document_id=DOC, plant="Erie Depot"))]
    store.results[DOC] = [extraction_result(items, str(ORG_A), canonical_type_id="CT-S1-FUELQTY", document_id=DOC)]
    shown = record_of(engagement_id)
    assert shown["other_records"] == [2, 4]
    assert shown["record"]["quantity"]["number"] == 100
    saved = put(engagement_id, {**shown["record"], "description": "Kent only"})
    assert saved.status_code == 200 and saved.json()["other_records"] == [2, 4]


# --- a document split between Block 1 (reference only) and a calculation line --------------------------------------------
def split_document(store: FakeStore) -> str:
    """Record 1 (Kent Cannery, 100) and record 2 (Erie Depot, 250), each on its own site's line."""

    engagement_id = make_engagement()
    set_sites(engagement_id, [KENT, {"facilityId": "F2", "name": "Erie Depot"}])
    add_document(store, engagement_id)
    items = [*gas_bill_items(100, record_index=1, document_id=DOC),
             *gas_bill_items(250, record_index=2, document_id=DOC, plant="Erie Depot")]
    store.results[DOC] = [extraction_result(items, str(ORG_A), canonical_type_id="CT-S1-FUELQTY", document_id=DOC)]
    return engagement_id


def set_sites(engagement_id: str, facilities: list[dict]) -> None:
    asyncio.run(_admin("UPDATE engagements SET settings = jsonb_set(settings, '{facilities}', $2::jsonb) WHERE id = $1",
                       engagement_id, json.dumps(facilities)))


def lines_of(engagement_id: str) -> dict[str, str]:
    """Facility -> the key of the line its record sits on."""

    tree = call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member").json()
    return {n["line"]["facility_id"]: n["line"]["key"] for s in tree["blocks"]["supporting"]["scopes"] for c in s["categories"]
            for level2 in c["level2s"] for n in level2["lines"] if n["documents"]}


def value_totals(engagement_id: str) -> dict[str, int]:
    return call("GET", f"{BASE}/{engagement_id}/evidence-tree", "a_member").json()["value_totals"]


def move(engagement_id: str, source: str, target: str) -> None:
    moved = call("POST", f"{BASE}/{engagement_id}/documents/{DOC}/placements", "a_member", {"from": source, "to": target})
    assert moved.status_code == 200, moved.text


@pytest.mark.parametrize(("inside", "outside", "quantity"), [("F1", 2, 250), ("F2", 1, 100)])
def test_a_split_documents_record_is_the_one_outside_block_1_and_only_that_is_accepted(
        store: FakeStore, inside: str, outside: int, quantity: int) -> None:
    engagement_id = split_document(store)
    assert record_of(engagement_id)["other_records"] == [2]
    move(engagement_id, lines_of(engagement_id)[inside], "block:summary")
    shown = record_of(engagement_id)
    assert shown["other_records"] == []
    assert shown["record"]["quantity"]["number"] == quantity
    waiting = value_totals(engagement_id)["to_review"]
    edited = put(engagement_id, {**shown["record"], "description": "One site", "quantity": {"number": 77, "unit": "MMBtu"}})
    assert edited.status_code == 200, edited.text
    accepted = call("POST", url(engagement_id, "/accept"), "a_member")
    assert accepted.status_code == 200 and accepted.json()["accepted"], accepted.text
    assert record_of(engagement_id)["accepted"] is not None and record_of(engagement_id)["record"]["quantity"]["number"] == 77
    assert {d["candidate_snapshot"]["record_index"] for d in decisions()} == {outside}
    counts = value_totals(engagement_id)  # only the record outside Block 1 is counted, and all of it is accepted
    assert counts["to_review"] == 0 and 0 < counts["accepted"] <= waiting + 1
    undone = call("POST", url(engagement_id, "/undo-accept"), "a_member")
    assert undone.status_code == 200 and undone.json()["accepted"] is None
    assert undone.json()["record"]["description"] == "One site"
    assert value_totals(engagement_id) == {"accepted": 0, "to_review": waiting}
    assert {d["candidate_snapshot"]["record_index"] for d in decisions()} == {outside}


def test_a_document_that_is_whole_in_block_1_is_still_refused(store: FakeStore) -> None:
    engagement_id = split_document(store)
    shown = record_of(engagement_id)["record"]
    for line in lines_of(engagement_id).values():
        move(engagement_id, line, "block:summary")
    for refused in (put(engagement_id, {**shown, "description": "x"}), call("POST", url(engagement_id, "/accept"), "a_member")):
        assert (refused.status_code, refused.json()["detail"]) == (409, "reference_document")
    assert decisions() == []


def test_a_draft_of_the_record_moved_to_block_1_is_never_accepted_on_the_other(store: FakeStore) -> None:
    engagement_id = split_document(store)
    record = record_of(engagement_id)["record"]
    assert put(engagement_id, {**record, "quantity": {"number": 999, "unit": "MMBtu"}}).status_code == 200
    kent = lines_of(engagement_id)["F1"]
    move(engagement_id, kent, "block:summary")
    assert record_of(engagement_id)["record"]["quantity"]["number"] == 250
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    assert {(d["candidate_snapshot"]["record_index"], d["decision"]) for d in decisions()} == {(2, "accepted")}


def test_a_record_whose_new_facility_is_on_a_line_in_block_1_is_not_accepted(store: FakeStore) -> None:
    engagement_id = split_document(store)
    lines = lines_of(engagement_id)
    move(engagement_id, lines["F1"], "block:summary")
    shown = record_of(engagement_id)["record"]
    site = next(r for r in shown["reference"] if r["id"] == "ref-facility_name")
    moved = {**shown, "reference": [{**r, "value": "Kent Cannery"} if r is site else r for r in shown["reference"]]}
    assert put(engagement_id, moved).status_code == 200
    refused = call("POST", url(engagement_id, "/accept"), "a_member")
    assert (refused.status_code, refused.json()["detail"]) == (409, "reference_document")
    assert decisions() == []


def test_a_decision_taken_back_in_block_1_does_not_refuse_the_accept(monkeypatch: pytest.MonkeyPatch) -> None:
    """After a re-read the record of an earlier Accept can sit in Block 1: only what is being saved is refused there."""

    from types import SimpleNamespace

    from fastapi import HTTPException

    from backend.app.api import added_values, evidence_tree

    in_block_1 = SimpleNamespace(fields={"q": SimpleNamespace(each=lambda: [SimpleNamespace(candidate_id="old")])})
    monkeypatch.setattr(evidence_tree, "_service",
                        lambda: SimpleNamespace(summary_block_records=lambda *_: [in_block_1]))
    place = SimpleNamespace(engagement={}, decision={"placements": [{"to": "block:summary"}]})

    def entry(candidate: str, decision: str) -> dict[str, Any]:
        return {"candidate": {"candidate_id": candidate, "field_name": "activity_quantity"}, "decision": decision,
                "reviewed_value": None, "reviewed_unit": None, "extra": {}}

    def check(*entries: dict[str, Any]) -> None:
        added_values._refuse_if_filed_in_summary_block(place, {"document_id": DOC}, [], [], list(entries))  # type: ignore[arg-type]

    check(entry("old", "retracted"), entry("new", "accepted"))
    with pytest.raises(HTTPException) as refused:
        check(entry("old", "accepted"))
    assert refused.value.detail == "reference_document"


@pytest.mark.parametrize(("counts", "edit", "mmbtu"), [
    ("alternate", None, 103.7), ("alternate", {"quantity": {"number": "104", "unit": "MMBtu"}}, 104.0),
    ("primary", None, None), ("primary", {"quantity": {"number": "1,040", "unit": "ccf"}}, None)])
def test_each_quantity_of_a_bill_with_two_counts_as_it_is_shown(
        store: FakeStore, counts: str, edit: dict[str, Any] | None, mmbtu: float | None) -> None:
    """"Usage 1,000 CCF" and "Billed Therms 1,037" (kept as 103.7 MMBtu): an unedited Accept and an edit of each."""

    engagement_id = make_engagement()
    rows_of(store, engagement_id, [{**meter(1000, "GM-1", unit="ccf"), "alternate_quantity": (103.7, "MMBtu"),
                                    "quantity_basis": counts}])
    record = record_of(engagement_id)["record"]
    shown = [(1000, "ccf"), (103.7, "MMBtu")]  # the one that counts is the main box's (PRO-131)
    assert [(record[n]["number"], record[n]["unit"]) for n in ("quantity", "quantity_second")] \
        == (shown[::-1] if counts == "alternate" else shown)
    if edit:
        boxes = {"second_in_main": counts == "alternate"}
        assert put(engagement_id, {**record, **boxes, **edit}).status_code == 200
    accept(engagement_id)
    tonnes = co2(store, engagement_id)
    if mmbtu is not None:
        assert tonnes == pytest.approx(mmbtu * 53.06 / 1000, rel=1e-6)
    else:  # 0.05444 kg CO2 per scf, 100 scf a ccf
        assert tonnes == pytest.approx((1040 if edit else 1000) * 100 * 0.05444 / 1000, rel=1e-3)


# --- two sites with one name (PRO-121 lists each with its address) -----------------------------------------------------
MILL, DOCK = "10 Mill Rd, Kent, WA 98032", "5 Dock St, Reno, NV 89501"


def twin_sites(store: FakeStore, *addresses: str) -> str:
    """Two meters of "Kent Cannery" at these addresses, and two facilities with that name."""

    engagement_id = make_engagement()
    save_facilities(engagement_id, [{"facilityId": f"F-{a[:1]}", "name": f"Kent Cannery ({a})", "address": a, "street": a.split(", ")[0]}
                                    for a in (MILL, DOCK)])
    rows_of(store, engagement_id, [{**meter(quantity, f"GM-{n}"), "service_address": address}
                                   for n, (quantity, address) in enumerate(zip((100, 50), addresses), 1)])
    return engagement_id


def counted_at(engagement_id: str) -> dict[str, float]:
    """Facility id -> the natural gas counted on its line, as Verification asks for it (the reviewer's moves too)."""

    result = call("GET", f"{BASE}/{engagement_id}/recalculation", "a_member")
    assert result.status_code == 200, result.text
    return {line["facility_id"]: line["step1"]["total"]["quantity"] for line in result.json()["calculation_lines"]
            if line["step1"]["rows"]}


def test_a_total_stays_with_its_own_site_when_two_sites_share_a_name(store: FakeStore) -> None:
    engagement_id = twin_sites(store, DOCK, DOCK)
    assert record_of(engagement_id)["record"]["quantity"]["number"] == 150
    assert list(lines_of(engagement_id)) == ["F-5"]
    accept(engagement_id)
    assert counted_at(engagement_id) == {"F-5": 150} and co2(store, engagement_id) == total_co2(150)
    move(engagement_id, lines_of(engagement_id)["F-5"], lines_of(engagement_id)["F-5"].replace("f-5", "f-1"))
    assert list(lines_of(engagement_id)) == ["F-1"]
    assert counted_at(engagement_id) == {"F-1": 150} and record_of(engagement_id)["accepted"] is not None
    undo(engagement_id)
    assert counted_at(engagement_id) == {} and list(lines_of(engagement_id)) == ["F-1"]
    accept(engagement_id)
    assert counted_at(engagement_id) == {"F-1": 150} and co2(store, engagement_id) == total_co2(150)


def test_two_sites_with_one_name_are_never_totalled(store: FakeStore) -> None:
    engagement_id = twin_sites(store, MILL, DOCK)
    shown = record_of(engagement_id)
    assert shown["record"]["quantity"]["number"] == 100 and shown["other_records"] == [1]
    accept(engagement_id)
    assert counted_at(engagement_id) == {"F-1": 100}
    accept_values(store, 1)
    assert counted_at(engagement_id) == {"F-1": 100, "F-5": 50}


def test_pro_76_the_stamp_carries_the_initials_setup_gives_the_signer(store: FakeStore) -> None:
    """Found by the signer's e-mail, so a team row under another spelling of the name still counts."""

    engagement_id = make_engagement()
    asyncio.run(_admin("UPDATE engagements SET settings = jsonb_set(settings, '{engagementTeam}', $2::jsonb) WHERE id = $1",
                       engagement_id, json.dumps([{"name": "M. Member", "email": "member@acme.test", "initials": "ZQ"}])))
    add_document(store, engagement_id)
    signed = accept(engagement_id)["accepted"]
    assert signed["initials"] == "ZQ" and record_of(engagement_id)["accepted"] == signed


# PRO-176: one printed date is a Date; Accept keeps it on both ends of the period the calculation reads
def add_ticket(store: FakeStore, engagement_id: str) -> None:
    add_document(store, engagement_id)
    for one in store.results[DOC][-1]["items"]:
        if str(one["field_name"]).startswith("service_period"):
            one["raw_value"] = one["normalized_value"] = "2025-01-15"
            one["source_reference"] = {"document_id": DOC, "page_number": 1,
                                       "bounding_box": {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.02}}


def test_a_one_date_record_accepts_as_a_date_on_both_ends(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_ticket(store, engagement_id)
    record = record_of(engagement_id)["record"]
    assert (record["date_kind"], record["date"]) == ("date", "2025-01-15")
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    kept = {d["field_name"]: d["reviewed_value"] for d in decisions() if d["field_name"].startswith("service_period")}
    assert kept == {"service_period_start": "2025-01-15", "service_period_end": "2025-01-15"}
    assert record_of(engagement_id)["accepted"]


def test_a_one_day_period_saved_before_stays_accepted(store: FakeStore) -> None:
    engagement_id = make_engagement()
    add_ticket(store, engagement_id)
    record = record_of(engagement_id)["record"]
    before = {**record, "date_kind": "period", "period_start": "2025-01-15", "period_end": "2025-01-15", "date": None,
              "date_location": None}
    assert put(engagement_id, before).status_code == 200
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code == 200
    shown = record_of(engagement_id)
    assert shown["accepted"] and shown["record"]["date_kind"] == "period"
    assert shown["record"]["period_start"] == shown["record"]["period_end"] == "2025-01-15"


@pytest.mark.parametrize("edit", ["edited", "rejected"])
def test_a_colleagues_end_date_is_never_lost_under_a_saved_one_date_record(store: FakeStore, edit: str) -> None:
    engagement_id = make_engagement()
    add_ticket(store, engagement_id)
    put(engagement_id, {**record_of(engagement_id)["record"], "description": "x"})
    if edit == "edited":
        decided(store, engagement_id, "service_period_end", "2025-03-31")
    else:
        item = next(i for i in store.results[DOC][-1]["items"] if i["field_name"] == "service_period_end")
        with scoped(S1Scope.tenant(ORG_A)):
            reviews_api.current_service().submit_decision(candidate_of(item), "rejected", "other@acme.test",
                                                          org_id=str(ORG_A))
    assert call("POST", url(engagement_id, "/accept"), "a_member").status_code != 200
    shown = record_of(engagement_id)["record"]
    assert (shown["date_kind"], shown["period_end"]) == ("period", "2025-03-31" if edit == "edited" else None)
