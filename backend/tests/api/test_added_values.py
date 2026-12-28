"""B-1 phase 1: the highlighter's route. A reviewer selects a figure on the real document and saves it as the value of a
field the read has, with where it is; and takes it back. Fictional data only.

Hand-worked numbers: natural gas is 53.06 kg CO2 per MMBtu, so 1 MMBtu is 53.06 / 1000 t CO2. No database here:
the checks that need one (archived, set aside, locked category, atomic audit) are in tests/db/test_added_values_db.py.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import added_values, reviews
from backend.app.api import documents as documents_api
from backend.app.main import app
from backend.app.repositories.review_repository import InMemoryReviewDecisionRepository
from backend.app.services.review_bulk_service import candidate_of
from backend.app.services.review_decision_service import ReviewDecisionService
from backend.app.services.reviewed_evidence import (
    items_with_added,
    group_reviewed_records,
    resolve_decisions,
    reviews_for_latest_type,
)
from backend.tests.added_values_support import (
    DOCUMENT,
    EVIDENCE,
    extraction_result,
    gas_bill_items,
    make_csv,
    make_pdf,
    make_text,
    make_workbook,
)
from backend.tests.api.conftest import ORG_A, ORG_B
from backend.tests.services.test_calculation_lines import _engagement as _tree_engagement
from backend.tests.services.test_calculation_lines import _tree_service
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _engagement, _service

URL = f"/v1/documents/{DOCUMENT}/added-values"
REGION = {"x": 0.12, "y": 0.41, "width": 0.18, "height": 0.02}
PAGE = {"kind": "page", "page": 1, "region": REGION}
KG_PER_MMBTU = 53.06


class LiveStore(FakeStore):
    """The recalculation tests' store, reading its review decisions from the real service, so the totals below are
    worked out from what the route saved."""

    def __init__(self, service: ReviewDecisionService) -> None:
        super().__init__()
        self.service = service

    def list_by_document(self, document_id: str) -> list[dict]:
        return [*self.reviews.get(document_id, []), *self.service.list_by_document(document_id)]


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.events: list[dict[str, Any]] = []
        self.service = ReviewDecisionService(
            repository=InMemoryReviewDecisionRepository(), clock=lambda: "2026-01-01T00:00:00+00:00",
            audit_writer=self.events.append)
        self.store = LiveStore(self.service)
        self.tmp = tmp_path
        self.files: dict[str, Path] = {}
        self.document: dict[str, Any] = {
            "document_id": DOCUMENT, "engagement_id": "ENG-1", "evidence_id": EVIDENCE, "file_name": "bill.pdf",
            "mime_type": "application/pdf", "org_id": str(ORG_A), "processing_status": "completed"}
        self.store.documents.append(self.document)

    def read(self, items: list[dict], canonical_type_id: str = "CT-S1-FUELQTY") -> None:
        self.store.results.setdefault(DOCUMENT, []).append(
            extraction_result(items, str(ORG_A), canonical_type_id=canonical_type_id))

    def file(self, name: str, make: Any) -> None:
        path = make(self.tmp / name)
        self.files[DOCUMENT] = path
        self.document["file_name"] = name

    def accept(self, items: list[dict], skip: tuple[str, ...] = ("activity_quantity",)) -> None:
        for one in items:
            if one["field_name"] not in skip:
                self.service.submit_decision(candidate_of(one), "accepted", "member@example.com", org_id=str(ORG_A))

    def saved(self) -> list[dict]:
        return self.service.list_by_document(DOCUMENT)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    made = Env(tmp_path)
    original = reviews._service
    reviews.configure_service(made.service)

    class Uploads:
        def get_document(self, document_id: str) -> dict | None:
            return made.document if document_id == DOCUMENT else None

        def list_documents_by_evidence(self, evidence_id: str) -> list[dict]:
            return [made.document] if evidence_id == EVIDENCE else []

    for module in (documents_api, reviews):  # the review route bound these two names when it was imported
        monkeypatch.setattr(module, "current_upload_service", lambda: Uploads())
        monkeypatch.setattr(module, "current_pipeline_service", lambda: made.store)
    monkeypatch.setattr(added_values, "stored_file", lambda document_id, user: (made.document, made.files[document_id]))
    made.file("bill.pdf", make_pdf)
    items = gas_bill_items(None, plant="Kansas City Plant")
    made.read(items)
    made.accept(items)
    made.items = items  # type: ignore[attr-defined]
    try:
        yield made
    finally:
        reviews.configure_service(original)


@pytest.fixture
def client(act_as: Any) -> TestClient:
    act_as("org_member", ORG_A)
    return TestClient(app)


def add(client: TestClient, **over: Any) -> Any:
    body = {"field_name": "activity_quantity", "record_index": None, "value": "9011.3", "unit": "MMBtu",
            "location": PAGE, "note": "Bill page 1 shows this figure", **over}  # a correction needs a reason (reason_required)
    return client.post(URL, json=body)


# --- the happy path ---------------------------------------------------------------------------------------------
def test_a_value_the_read_did_not_find_is_saved_as_an_edited_decision_with_its_place(env: Env, client: TestClient) -> None:
    response = add(client, note="  read off page 1  ")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["decision"] == "edited"
    assert body["reviewed_value"] == 9011.3 and body["reviewed_unit"] == "MMBtu"
    assert body["reviewed_location"] == {"kind": "page", "page_number": 1, "bounding_box": REGION}
    assert body["reviewer_entered"] is True and body["added_by_reviewer"] is False
    assert body["reviewer_id"] == "org_member.aaaaaaaa@example.com"  # the signed-in user, never a name sent by the client
    assert body["org_id"] == str(ORG_A) and body["reviewer_note"] == "read off page 1"
    # the candidate is the read's own, stored with the read: the client sent none
    assert body["candidate_id"] == f"candidate::{EVIDENCE}::{DOCUMENT}::activity_quantity"
    assert body["candidate_snapshot"]["normalized_value"] is None and body["candidate_snapshot"]["validation_flags"] == [
        "field_not_found"]
    # GET /documents/{id}/reviews lists it with its place; a decision made before B-1 carries the keys as null
    listed = client.get(f"/v1/documents/{DOCUMENT}/reviews").json()
    mine = [d for d in listed if d.get("reviewer_entered")]
    assert [d["reviewed_location"] for d in mine] == [body["reviewed_location"]]
    older = [d for d in listed if not d.get("reviewer_entered")]
    assert older and all(d["reviewed_location"] is None and d["added_by_reviewer"] is False for d in older)


def test_the_value_counts_exactly_as_a_reviewer_correction_does_and_nothing_else_moves(env: Env, client: TestClient) -> None:
    """Hand-worked. GAS-OK accepted 1,000 MMBtu = 1000 x 53.06 / 1000 = 53.06 t CO2. The bill's quantity is added as
    100 MMBtu: + 100 x 53.06 / 1000 = 5.306 t. Corrected to 250: the bill is 13.265 t, so the total moves by the
    difference only (150 x 53.06 / 1000 = 7.959). Removed again: back, to the digit."""

    env.store.add_document("GAS-OK", "CT-S1-FUELQTY", [{
        "fuel_type": ("natural_gas", None), "activity_quantity": (1000, "MMBtu"), "activity_unit": ("MMBtu", None),
        "service_period_start": ("2025-02-01", None), "service_period_end": ("2025-02-28", None),
        "facility_name": ("Kansas City Plant", None)}], org_id=str(ORG_A))
    def total() -> float:
        result = _service(env.store).recalculate(_engagement(), lambda record: True)
        lines = result["categories"]["stationary_combustion"]["lines"]
        return sum(line["mass_t"]["CO2"] for line in lines)

    def accepted_on_the_line() -> int:
        return _accepted_on_the_line(env)

    assert total() == pytest.approx(1000 * KG_PER_MMBTU / 1000, rel=1e-12)  # the bill counts nothing yet

    first = add(client, value="100").json()
    assert total() == pytest.approx((1000 + 100) * KG_PER_MMBTU / 1000, rel=1e-12)
    records = group_reviewed_records(env.document, "CT-S1-FUELQTY", env.store.results[DOCUMENT][-1]["items"],
                                     env.saved())
    quantity = records[0].fields["activity_quantity"]
    assert (quantity.status, quantity.value, quantity.unit) == ("edited", 100.0, "MMBtu")  # the tree counts it accepted

    second = add(client, value="250").json()  # a later decision on the same candidate: never a second value
    assert second["candidate_id"] == first["candidate_id"]
    assert total() == pytest.approx((1000 + 250) * KG_PER_MMBTU / 1000, rel=1e-12)
    assert total() - (1000 + 100) * KG_PER_MMBTU / 1000 == pytest.approx(150 * KG_PER_MMBTU / 1000, rel=1e-9)

    assert client.delete(f"{URL}/{second['review_decision_id']}").status_code == 200
    assert total() == pytest.approx((1000 + 100) * KG_PER_MMBTU / 1000, rel=1e-12)  # the first applies again
    assert client.delete(f"{URL}/{first['review_decision_id']}").status_code == 200
    assert total() == pytest.approx(1000 * KG_PER_MMBTU / 1000, rel=1e-12)  # as if never added
    assert [d["decision"] for d in env.saved() if d.get("reviewer_entered") or d["decision"] == "retracted"] == [
        "edited", "edited", "retracted", "retracted"]  # nothing was deleted
    assert accepted_on_the_line() == 5  # the five accepted fields; the quantity is unreviewed again


def _accepted_on_the_line(env: Env) -> int:
    """The Evidence tree's count of accepted values on the bill's line."""

    tree = _tree_service(env.store).tree(_tree_engagement(), lambda record: True, None)
    rows = [row for scope in tree["blocks"]["supporting"]["scopes"] for category in scope["categories"]
            for level2 in category["level2s"] for line in level2["lines"] for row in line["documents"]
            if row["document_id"] == DOCUMENT]
    assert len(rows) == 1
    return int(rows[0]["accepted"])


def test_the_tree_counts_the_added_value_as_accepted_and_the_line_shows_it(env: Env, client: TestClient) -> None:
    assert _accepted_on_the_line(env) == 5  # six values on the bill; the quantity is not found
    assert add(client).status_code == 201
    assert _accepted_on_the_line(env) == 6


# --- the place --------------------------------------------------------------------------------------------------
def test_a_value_may_be_typed_with_no_place(env: Env, client: TestClient) -> None:
    response = add(client, location=None)
    assert response.status_code == 201 and response.json()["reviewed_location"] is None
    assert env.events[-1]["metadata"]["has_location"] is False


def test_a_workbook_cell_a_csv_cell_and_a_text_line(env: Env, client: TestClient) -> None:
    env.file("fuel.xlsx", make_workbook)
    cell = add(client, location={"kind": "cell", "sheet": "Fuel log", "cell": "$b$2"})
    assert cell.status_code == 201, cell.text
    assert cell.json()["reviewed_location"] == {"kind": "cell", "sheet_name": "Fuel log", "cell_or_range": "B2"}
    env.file("fuel.csv", make_csv)
    csv_cell = add(client, location={"kind": "cell", "cell": "B3"})
    assert csv_cell.status_code == 201, csv_cell.text
    assert csv_cell.json()["reviewed_location"] == {"kind": "cell", "sheet_name": None, "cell_or_range": "B3"}
    env.file("bill.txt", make_text)
    line = add(client, location={"kind": "line", "line": 2})
    assert line.status_code == 201, line.text
    assert line.json()["reviewed_location"] == {"kind": "line", "line": 2}


@pytest.mark.parametrize("region", [
    {"x": 0.9, "y": 0.1, "width": 0.2, "height": 0.1},   # runs off the right edge
    {"x": 0.1, "y": 0.95, "width": 0.1, "height": 0.1},  # runs off the bottom
    {"x": 0.1, "y": 0.1, "width": 0, "height": 0.1},     # no width
    {"x": 0.1, "y": 0.1, "width": 0.1, "height": -0.1},  # negative height
    {"x": -0.01, "y": 0.1, "width": 0.1, "height": 0.1},  # before the page
    {"x": 1.5, "y": 0.1, "width": 0.1, "height": 0.1},   # outside the page
])
def test_a_region_off_the_page_is_refused(env: Env, client: TestClient, region: dict) -> None:
    response = add(client, location={"kind": "page", "page": 1, "region": region})
    assert (response.status_code, response.json()) == (422, {"detail": "location_invalid"})
    assert env.saved() == [d for d in env.saved() if d["decision"] == "accepted"]  # nothing was saved


def test_not_a_number_regions_are_refused(env: Env, client: TestClient) -> None:
    for bad in ("NaN", "Infinity"):
        raw = ('{"field_name": "activity_quantity", "record_index": null, "value": "5", "location": {"kind": "page", '
               f'"page": 1, "region": {{"x": {bad}, "y": 0.1, "width": 0.1, "height": 0.1}}}}}}')
        response = client.post(URL, content=raw, headers={"content-type": "application/json"})
        assert (response.status_code, response.json()) == (422, {"detail": "location_invalid"}), bad


def test_a_box_that_overshoots_the_edge_by_rounding_is_taken_as_the_edge(env: Env, client: TestClient) -> None:
    response = add(client, location={"kind": "page", "page": 1, "region": {"x": 0.7, "y": 0.1, "width": 0.30000000000000004,
                                                                         "height": 0.1}})
    assert response.status_code == 201
    box = response.json()["reviewed_location"]["bounding_box"]
    assert box["x"] + box["width"] <= 1 and box["x"] == 0.7


def test_pages_cells_and_lines_the_file_does_not_have(env: Env, client: TestClient) -> None:
    for page in (0, 3, -1):  # the PDF has two pages
        refused = add(client, location={"kind": "page", "page": page, "region": REGION})
        assert (refused.status_code, refused.json()) == (404, {"detail": "page_not_found"}), page
    assert add(client, location={"kind": "page", "page": 2, "region": REGION}).status_code == 201
    # a kind that does not suit the file
    for wrong in ({"kind": "cell", "sheet": "S", "cell": "A1"}, {"kind": "line", "line": 1}):
        refused = add(client, location=wrong)
        assert (refused.status_code, refused.json()) == (422, {"detail": "location_invalid"})
    env.file("fuel.xlsx", make_workbook)
    assert add(client, location=PAGE).json() == {"detail": "location_invalid"}
    cases = [
        ({"kind": "cell", "sheet": "No such sheet", "cell": "A1"}, 404, "sheet_not_found"),
        ({"kind": "cell", "cell": "A1"}, 422, "sheet_required"),
        ({"kind": "cell", "sheet": "Fuel log", "cell": "not a cell"}, 422, "invalid_cell"),
        ({"kind": "cell", "sheet": "Fuel log", "cell": "Z999999"}, 422, "cell_not_found"),
    ]
    for location, status, code in cases:
        refused = add(client, location=location)
        assert (refused.status_code, refused.json()) == (status, {"detail": code}), location
    env.file("bill.txt", make_text)
    for line in (0, 4, 99):  # three lines
        refused = add(client, location={"kind": "line", "line": line})
        assert (refused.status_code, refused.json()) == (422, {"detail": "location_invalid"}), line
    env.file("fuel.csv", make_csv)
    assert add(client, location={"kind": "cell", "sheet": "Fuel log", "cell": "B2"}).json() == {"detail": "location_invalid"}


# --- the body ---------------------------------------------------------------------------------------------------
def test_body_refusals(env: Env, client: TestClient) -> None:
    def refused(status: int, code: str | None = None, **over: Any) -> None:
        response = add(client, **over)
        assert response.status_code == status, (over, response.text)
        if code:
            assert response.json() == {"detail": code}, over

    refused(422, "value_required", value="   ")
    refused(422, "field_not_on_type", field_name="nitrogen_content")
    refused(404, "record_not_found", record_index=3)
    refused(422, "value_invalid", value="about a hundred")  # a quantity is a number
    refused(422, "value_invalid", value="NaN")
    refused(422, "value_invalid", value="Infinity")
    refused(422, "value_invalid", value="9" * 400)
    refused(422, "value_invalid", value="1" * 201)
    refused(422, None, value=True)  # a boolean is not a value
    refused(422, None, value=None)
    refused(422, None, note="x" * 1001)
    refused(422, None, unit="u" * 41)
    refused(422, "value_invalid", field_name="service_period_start", value="sometime in January")
    assert add(client, field_name="service_period_start", value="2025-01-02", unit=None, location=None).status_code == 201
    assert client.post(URL, json={"field_name": "activity_quantity", "value": "5", "extra": 1}).status_code == 422
    assert client.post(URL, json={"field_name": "activity_quantity", "value": "5",
                                  "location": {"kind": "page", "page": 1, "region": REGION, "extra": 1}}).status_code == 422
    assert client.post(URL, json={"field_name": "activity_quantity", "value": "5",
                                  "location": {"kind": "elsewhere"}}).status_code == 422
    assert [d for d in env.saved() if d.get("reviewer_entered")] and len(
        [d for d in env.saved() if d.get("reviewer_entered")]) == 1  # only the good date was saved


def test_a_thousands_separated_number_is_stored_as_a_number(env: Env, client: TestClient) -> None:
    assert add(client, value="9,011.3").json()["reviewed_value"] == 9011.3
    assert add(client, value=12).json()["reviewed_value"] == 12


def test_a_document_that_has_not_been_read_and_one_being_read(env: Env, client: TestClient) -> None:
    env.store.results[DOCUMENT] = []
    assert add(client).json() == {"detail": "document_not_read"}
    env.read(gas_bill_items(None))
    env.document["processing_status"] = "in_progress"
    refused = add(client)
    assert (refused.status_code, refused.json()) == (409, {"detail": "document_processing"})
    assert client.delete(f"{URL}/anything").json() == {"detail": "document_processing"}


def test_the_candidate_is_the_reads_own_never_the_clients(env: Env, client: TestClient) -> None:
    response = client.post(URL, json={"field_name": "activity_quantity", "value": "5", "candidate": {"candidate_id": "x"}})
    assert response.status_code == 422  # unknown key
    ok = add(client, location=None).json()
    # a single-record bill: no record index to carry; the read it was added on is named
    assert ok["candidate_snapshot"] == {**candidate_of(env.items[1]), "read_at": "2026-01-01T00:00:00+00:00"}


# --- who may -----------------------------------------------------------------------------------------------------
def test_provider_admin_gets_403_and_another_org_gets_404(env: Env, act_as: Any) -> None:
    act_as("provider_admin", None)
    with TestClient(app) as provider:
        assert add(provider).status_code == 403
        assert provider.delete(f"{URL}/x").status_code == 403
    act_as("org_member", ORG_B)
    with TestClient(app) as other:
        refused = add(other)
        assert (refused.status_code, refused.json()) == (404, {"detail": "Document not found."})
        assert other.delete(f"{URL}/x").status_code == 404
    act_as("org_admin", ORG_A)
    with TestClient(app) as admin:
        assert add(admin).status_code == 201
    assert not env.events or all(e["event_type"] == "review_value_added" for e in env.events)


# --- audit ------------------------------------------------------------------------------------------------------
def test_one_audit_event_per_call_with_ids_only(env: Env, client: TestClient) -> None:
    env.file("fuel.xlsx", make_workbook)
    first = add(client, value="9011.3", location={"kind": "cell", "sheet": "Fuel log", "cell": "B2"}).json()
    assert len(env.events) == 1
    event = env.events[0]
    assert event["event_type"] == "review_value_added" and event["target_type"] == "engagement"
    assert event["target_id"] == "ENG-1"
    assert event["metadata"] == {
        "review_decision_id": first["review_decision_id"], "candidate_id": first["candidate_id"],
        "field_name": "activity_quantity", "document_id": DOCUMENT, "evidence_id": EVIDENCE, "engagement_id": "ENG-1",
        "pipeline_run_id": "RUN-HL", "decision": "edited", "has_location": True, "phase": 1}  # no record_index: a single record
    dumped = json.dumps(env.events, default=str)
    for secret in ("9011.3", "Fuel log", "B2", "MMBtu"):
        assert secret not in dumped, secret  # never the value, its unit, the sheet or a cell
    removed = client.delete(f"{URL}/{first['review_decision_id']}")
    assert removed.status_code == 200 and len(env.events) == 2
    assert env.events[1]["event_type"] == "review_value_removed"
    assert env.events[1]["metadata"]["removed_review_decision_id"] == first["review_decision_id"]
    assert "9011.3" not in json.dumps(env.events, default=str)
    env.file("bill.pdf", make_pdf)
    page = add(client).json()  # a page: the page number is a place, not a value
    assert env.events[2]["metadata"]["page"] == 1 and page["reviewed_location"]["page_number"] == 1


def test_the_activity_labels(env: Env, client: TestClient) -> None:
    from backend.app.services import activity_log

    assert activity_log.EVENT_LABELS["review_value_added"] == "Value added by a reviewer"
    assert activity_log.EVENT_LABELS["review_value_removed"] == "Added value removed"


# --- taking it back ------------------------------------------------------------------------------------------------
def test_removing_an_added_value(env: Env, client: TestClient) -> None:
    added = add(client).json()
    removed = client.delete(f"{URL}/{added['review_decision_id']}")
    assert removed.status_code == 200
    body = removed.json()
    assert body["decision"] == "retracted" and body["retracts_review_decision_id"] == added["review_decision_id"]
    assert body["reviewed_value"] is None and body["reviewed_location"] is None
    listed = client.get(f"/v1/documents/{DOCUMENT}/reviews").json()
    by_id = {d["review_decision_id"]: d for d in listed}
    assert by_id[added["review_decision_id"]]["removed_by_decision_id"] == body["review_decision_id"]
    assert by_id[added["review_decision_id"]]["applies_to_candidate_id"] is None  # it applies to nothing now
    # the candidate has no live decision
    assert client.get(f"/v1/candidates/{added['candidate_id']}/reviews/latest").status_code == 404
    assert client.delete(f"{URL}/{added['review_decision_id']}").json() == {"detail": "already_removed"}
    assert client.delete(f"{URL}/{body['review_decision_id']}").json() == {"detail": "added_value_not_found"}


def test_only_an_added_value_of_this_document_can_be_removed(env: Env, client: TestClient) -> None:
    put = client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review", json={
        "candidate": candidate_of(env.items[1]), "decision": "edited", "reviewed_value": 7, "reviewed_unit": "MMBtu"})
    assert put.status_code == 200
    assert put.json()["reviewer_entered"] is False if "reviewer_entered" in put.json() else True
    refused = client.delete(f"{URL}/{put.json()['review_decision_id']}")  # a plain review is not an added value
    assert (refused.status_code, refused.json()) == (404, {"detail": "added_value_not_found"})
    assert client.delete(f"{URL}/no-such-decision").json() == {"detail": "added_value_not_found"}


def test_the_review_route_cannot_write_a_retraction_or_the_new_keys(env: Env, client: TestClient) -> None:
    added = add(client).json()
    refused = client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review", json={
        "candidate": candidate_of(env.items[1]), "decision": "retracted", "retracts_review_decision_id": added["review_decision_id"]})
    assert refused.status_code == 400
    plain = client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review", json={
        "candidate": candidate_of(env.items[1]), "decision": "accepted", "reviewer_entered": True,
        "reviewed_location": {"line": 1}})
    assert plain.status_code == 200
    stored = plain.json()
    assert stored["reviewer_entered"] is False and stored["reviewed_location"] is None  # a client cannot claim them
    assert client.delete(f"{URL}/{stored['review_decision_id']}").status_code == 404


def test_rejecting_an_added_value_takes_it_out_of_the_numbers_and_a_removal_after_that_changes_nothing(
        env: Env, client: TestClient) -> None:
    added = add(client, value="100").json()
    client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review", json={
        "candidate": added["candidate_snapshot"], "decision": "rejected", "reviewer_note": "wrong figure"})
    items = env.store.results[DOCUMENT][-1]["items"]
    field = group_reviewed_records(env.document, "CT-S1-FUELQTY", items, env.saved())[0].fields["activity_quantity"]
    assert field.status == "rejected"
    assert client.delete(f"{URL}/{added['review_decision_id']}").status_code == 200  # back to what it was before it
    field = group_reviewed_records(env.document, "CT-S1-FUELQTY", items, env.saved())[0].fields["activity_quantity"]
    assert field.status == "rejected"  # the later rejection still stands


# --- a multi-record document ----------------------------------------------------------------------------------------
def test_a_record_of_a_multi_record_document(env: Env, client: TestClient) -> None:
    items = [*gas_bill_items(None, record_index=1), *gas_bill_items(80, record_index=2)]
    env.store.results[DOCUMENT] = [extraction_result(items, str(ORG_A))]
    assert add(client, record_index=None).json() == {"detail": "record_not_found"}  # which record?
    saved = add(client, record_index=1, value="60")
    assert saved.status_code == 201 and saved.json()["candidate_id"].endswith("::activity_quantity::r1")
    assert saved.json()["candidate_snapshot"]["record_index"] == 1
    assert env.events[-1]["metadata"]["record_index"] == 1
    records = group_reviewed_records(env.document, "CT-S1-FUELQTY", items, env.saved())
    by_index = {r.record_index: r.fields["activity_quantity"] for r in records}
    assert (by_index[1].status, by_index[1].value) == ("edited", 60.0)
    assert by_index[2].status == "unreviewed" and by_index[2].extracted == 80  # the other record is untouched


# --- re-reads ------------------------------------------------------------------------------------------------------
def test_an_added_value_survives_a_re_read_of_the_same_type_and_stops_applying_after_another_type(env: Env,
                                                                                                    client: TestClient) -> None:
    added = add(client, value="100").json()
    results = env.store.results[DOCUMENT]
    same = gas_bill_items(None)
    results.append({**extraction_result(same, str(ORG_A)), "created_at": "2026-01-02T00:00:00+00:00"})
    saved = env.saved()
    assert reviews_for_latest_type(results, saved) == saved
    applying = {r.decision["review_decision_id"] for r in resolve_decisions(same, saved) if r.decision}
    assert added["review_decision_id"] in applying
    # re-read as another document type: the decision is kept in the record and applies to none of the values
    other = [*results, {**extraction_result(same, str(ORG_A), canonical_type_id="CT-S2-ELEC"),
                        "created_at": "2026-01-03T00:00:00+00:00"}]
    assert added["review_decision_id"] not in {d["review_decision_id"] for d in reviews_for_latest_type(other, saved)}
    listed = client.get(f"/v1/documents/{DOCUMENT}/reviews").json()
    assert added["review_decision_id"] in {d["review_decision_id"] for d in listed}  # still listed


# === phase 2: a figure the read missed entirely (a new record) ======================================================
def _month(number: int, quantity: float | None, start: str, end: str) -> list[dict]:
    items = gas_bill_items(quantity, record_index=number, plant="Kansas City Plant")
    for one in items:
        if one["field_name"] == "service_period_start":
            one["normalized_value"] = start
        if one["field_name"] == "service_period_end":
            one["normalized_value"] = end
    return items


def _statement(env: Env) -> None:
    """A two-month statement the read got right: January 100 and February 120 MMBtu, both accepted."""

    items = [*_month(1, 100, "2025-01-01", "2025-01-31"), *_month(2, 120, "2025-02-01", "2025-02-28")]
    env.store.results[DOCUMENT] = [extraction_result(items, str(ORG_A))]
    env.service._repository._store.clear()  # type: ignore[attr-defined]
    env.accept(items, skip=())
    env.items = items  # type: ignore[attr-defined]


MISSED = [("fuel_type", "natural_gas", None), ("activity_quantity", "80", "MMBtu"), ("activity_unit", "MMBtu", None),
          ("service_period_start", "2025-03-01", None), ("service_period_end", "2025-03-31", None),
          ("facility_name", "Kansas City Plant", None)]


def _add_record(client: TestClient, record: list[tuple[str, str, str | None]], index: Any = "new",
                location: Any = None) -> list[dict]:
    """Add every field of a record the read missed: the first with ``"new"``, the rest on the index it answers."""

    saved: list[dict] = []
    for name, value, unit in record:
        answer = add(client, field_name=name, value=value, unit=unit, record_index=index, location=location)
        assert answer.status_code == 201, (name, answer.text)
        saved.append(answer.json())
        index = answer.json()["record_index"]
    return saved


def _co2(env: Env, *, others: bool = False) -> float:
    result = _service(env.store).recalculate(_engagement(), lambda record: True)
    return sum(line["mass_t"]["CO2"] for line in result["categories"]["stationary_combustion"]["lines"])


def test_a_month_the_read_missed_is_a_new_record_that_counts_once_saved(env: Env, client: TestClient) -> None:
    """Hand-worked. January 100 + February 120 MMBtu = 220 x 53.06 / 1000 = 11.6732 t CO2. March (80 MMBtu), which the read
    missed, is added by hand: 300 x 53.06 / 1000 = 15.918 t, the difference being 80 x 53.06 / 1000 = 4.2448 t."""

    _statement(env)
    assert _co2(env) == pytest.approx(220 * KG_PER_MMBTU / 1000, rel=1e-12)
    saved = _add_record(client, MISSED, location=PAGE)
    assert {d["record_index"] for d in saved} == {3}  # one more than the highest index of the read
    assert all(d["added_by_reviewer"] is True and d["reviewer_entered"] is True and d["decision"] == "edited" for d in saved)
    assert all("::added-" in d["candidate_id"] and d["candidate_snapshot"]["validation_flags"] == ["added_by_reviewer"]
               for d in saved)
    assert len({d["candidate_id"] for d in saved}) == 6
    assert saved[1]["reviewed_location"]["page_number"] == 1 and saved[1]["candidate_snapshot"]["raw_value"] is None
    assert saved[1]["candidate_snapshot"]["source_reference"]["bounding_box"] == REGION  # the place is the source
    assert _co2(env) == pytest.approx(300 * KG_PER_MMBTU / 1000, rel=1e-12)
    assert _co2(env) - 220 * KG_PER_MMBTU / 1000 == pytest.approx(80 * KG_PER_MMBTU / 1000, rel=1e-9)
    assert [e["metadata"]["phase"] for e in env.events] == [2] * 6
    assert env.events[1]["metadata"]["record_index"] == 3 and all(str(v) not in ("80", "80.0") for v in env.events[1]["metadata"].values())  # ids are random hex: compare values
    # the Evidence tree counts the new record's six values as accepted: 12 read + 6 added
    assert _accepted_on_the_line(env) == 18
    # a later add on the same field of that record is a later decision on its candidate, not a second value
    again = add(client, field_name="activity_quantity", value="90", unit="MMBtu", record_index=3, location=None).json()
    assert again["candidate_id"] == saved[1]["candidate_id"]
    assert _co2(env) == pytest.approx(310 * KG_PER_MMBTU / 1000, rel=1e-12)


def test_accepting_an_added_value_uses_the_server_candidate_and_changes_nothing(env: Env, client: TestClient) -> None:
    _statement(env)
    saved = _add_record(client, MISSED)
    quantity = saved[1]
    forged = {**quantity["candidate_snapshot"], "normalized_value": 999999, "unit": "gal"}  # the client's own version
    accepted = client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review",
                          json={"candidate": forged, "decision": "accepted"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["reviewed_value"] == 80.0 and accepted.json()["reviewed_unit"] == "MMBtu"  # the stored snapshot
    assert accepted.json()["candidate_snapshot"] == quantity["candidate_snapshot"]
    assert _co2(env) == pytest.approx(300 * KG_PER_MMBTU / 1000, rel=1e-12)
    unknown = {**quantity["candidate_snapshot"], "candidate_id": quantity["candidate_id"].replace("added-", "added-0")}
    assert client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review",
                      json={"candidate": unknown, "decision": "accepted"}).status_code == 404
    # rejecting it takes it out of the numbers
    client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review", json={
        "candidate": quantity["candidate_snapshot"], "decision": "rejected", "reviewer_note": "misread"})
    assert _co2(env) == pytest.approx(220 * KG_PER_MMBTU / 1000, rel=1e-12)


def test_removing_the_added_record_puts_every_number_back(env: Env, client: TestClient) -> None:
    _statement(env)
    saved = _add_record(client, MISSED)
    assert _co2(env) == pytest.approx(300 * KG_PER_MMBTU / 1000, rel=1e-12)
    for decision in saved:
        assert client.delete(f"{URL}/{decision['review_decision_id']}").status_code == 200
    assert _co2(env) == pytest.approx(220 * KG_PER_MMBTU / 1000, rel=1e-12)  # to the digit
    assert _accepted_on_the_line(env) == 12
    records = group_reviewed_records(env.document, "CT-S1-FUELQTY", env.store.results[DOCUMENT][-1]["items"], env.saved())
    assert sorted(r.record_index for r in records) == [1, 2]  # no record 3 any more
    assert len(env.saved()) == 12 + 12  # the read's 12 accepts, the six adds and their six removals: nothing was deleted
    assert env.events[-1]["event_type"] == "review_value_removed"


def _quality(env: Env) -> list[dict]:
    """The duplicate (Q-003) and overlap (Q-004) findings; a statement with months missing also has Q-001 findings."""

    result = _service(env.store).recalculate(_engagement(), lambda record: True)
    return [f for f in result["quality_checks"] if f["check"] in ("Q-003", "Q-004")]


def test_a_hand_added_record_that_repeats_a_read_record_is_flagged_not_hidden(env: Env, client: TestClient) -> None:
    """February (120 MMBtu) is added again by hand. It counts, as any record the checks only flag does: 340 x 53.06 / 1000 =
    18.0404 t, and Q-004 says the same days are in the document twice (``overlapping_period``). Removed: 11.6732 t."""

    _statement(env)
    assert _quality(env) == []
    repeat = [("fuel_type", "natural_gas", None), ("activity_quantity", "120", "MMBtu"), ("activity_unit", "MMBtu", None),
              ("service_period_start", "2025-02-01", None), ("service_period_end", "2025-02-28", None),
              ("facility_name", "Kansas City Plant", None)]
    saved = _add_record(client, repeat)
    assert _co2(env) == pytest.approx(340 * KG_PER_MMBTU / 1000, rel=1e-12)
    found = [f for f in _quality(env) if f["check"] == "Q-004"]
    assert [f["trigger"] for f in found] == ["overlapping_period"] and found[0]["detail"]["overlap_days"] == 28
    assert len(found[0]["record_refs"]) == 2 and found[0]["documents"] == [DOCUMENT]
    for decision in saved:
        client.delete(f"{URL}/{decision['review_decision_id']}")
    assert _quality(env) == [] and _co2(env) == pytest.approx(220 * KG_PER_MMBTU / 1000, rel=1e-12)


def test_a_hand_added_record_that_repeats_another_documents_record_is_a_duplicate_risk(env: Env, client: TestClient) -> None:
    _statement(env)
    env.store.add_document("OTHER", "CT-S1-FUELQTY", [{
        "fuel_type": ("natural_gas", None), "activity_quantity": (80, "MMBtu"), "activity_unit": ("MMBtu", None),
        "service_period_start": ("2025-03-01", None), "service_period_end": ("2025-03-31", None),
        "facility_name": ("Kansas City Plant", None)}], org_id=str(ORG_A))
    assert _co2(env) == pytest.approx(300 * KG_PER_MMBTU / 1000, rel=1e-12)
    assert _quality(env) == []
    _add_record(client, MISSED)  # March 80 MMBtu again: the same facility, source, dates and amount as OTHER
    assert _co2(env) == pytest.approx(380 * KG_PER_MMBTU / 1000, rel=1e-12)  # counted, flagged: the user decides
    found = [f for f in _quality(env) if f["check"] == "Q-003"]
    assert [f["trigger"] for f in found] == ["duplicate_counting_risk"]
    assert sorted(found[0]["documents"]) == [DOCUMENT, "OTHER"]


def test_phase_2_refusals(env: Env, client: TestClient) -> None:
    _statement(env)
    assert add(client, record_index=7).json() == {"detail": "record_not_found"}  # a record that exists nowhere
    assert add(client, record_index="newer").status_code == 422
    assert add(client, field_name="nitrogen_content", record_index="new").json() == {"detail": "field_not_on_type"}
    assert add(client, record_index="new", value="  ").json() == {"detail": "value_required"}
    assert add(client, record_index="new", value="lots").json() == {"detail": "value_invalid"}
    assert [d for d in env.saved() if d.get("reviewer_entered")] == []  # nothing was saved
    # a field the read's record lacks, on a record that exists: phase 2 on that record, not a new one
    items = env.store.results[DOCUMENT][-1]["items"]
    env.store.results[DOCUMENT][-1]["items"] = [i for i in items if not (
        i["record_index"] == 2 and i["field_name"] == "activity_quantity")]
    filled = add(client, record_index=2, value="120", location=None)
    assert filled.status_code == 201 and filled.json()["added_by_reviewer"] is True and filled.json()["record_index"] == 2


def test_a_re_read_that_makes_the_added_records_index_never_merges_two_records(env: Env, client: TestClient) -> None:
    from backend.app.services.reviewed_evidence import items_with_added

    _statement(env)
    _add_record(client, MISSED)  # record 3
    reread = [*_month(1, 100, "2025-01-01", "2025-01-31"), *_month(2, 120, "2025-02-01", "2025-02-28"),
              *_month(3, 70, "2025-03-01", "2025-03-31")]  # the re-read now finds a record 3 of its own
    merged = items_with_added(reread, env.saved())
    assert sorted({i["record_index"] for i in merged}) == [1, 2, 3, 4]  # the added record moved after the read's
    assert {i["record_index"] for i in merged if "added-" in i["candidate_id"]} == {4}
    assert items_with_added(reread, []) is reread  # no added values: the items as they are
# --- review fixes -------------------------------------------------------------------------------------------------
def test_a_highlight_never_reopens_a_settled_ai_conflict(env: Env, client: TestClient) -> None:
    """The read gave 400 and (AI) 450 for the quantity, both flagged ai_conflict. The reviewer rejected 400 and accepted
    450: 450 x 53.06 / 1000 = 23.877 t. A highlight of 460 goes on the accepted reading (a second reviewed value would
    make the field a conflict and drop the bill to 0 t): 460 x 53.06 / 1000 = 24.4076 t."""

    items = gas_bill_items(None, plant="Kansas City Plant")
    first = {**items[1], "normalized_value": 400, "unit": "MMBtu", "validation_flags": ["ai_conflict"]}
    second = {**first, "candidate_id": first["candidate_id"] + "::ai2", "normalized_value": 450}
    items = [items[0], first, second, *items[2:]]
    env.store.results[DOCUMENT] = [extraction_result(items, str(ORG_A))]
    env.service._repository._store.clear()  # type: ignore[attr-defined]
    env.accept(items, skip=("activity_quantity",))
    env.service.submit_decision(candidate_of(first), "rejected", "member@example.com", org_id=str(ORG_A))
    env.service.submit_decision(candidate_of(second), "accepted", "member@example.com", org_id=str(ORG_A))

    def total() -> float:
        result = _service(env.store).recalculate(_engagement(), lambda record: True)
        return sum(line["mass_t"]["CO2"] for line in result["categories"]["stationary_combustion"]["lines"])

    assert total() == pytest.approx(450 * KG_PER_MMBTU / 1000, rel=1e-12)
    saved = add(client, value="460", location=None)
    assert saved.status_code == 201 and saved.json()["candidate_id"] == second["candidate_id"]
    assert total() == pytest.approx(460 * KG_PER_MMBTU / 1000, rel=1e-12)  # 24.4076 t, not 0


def test_live_marks_the_decision_a_card_is_built_from(env: Env, client: TestClient) -> None:
    first, second = add(client, value="100").json(), add(client, value="250").json()
    listed = {d["review_decision_id"]: d for d in client.get(f"/v1/documents/{DOCUMENT}/reviews").json()}
    assert (listed[first["review_decision_id"]]["live"], listed[second["review_decision_id"]]["live"]) == (False, True)
    assert second["live"] is True
    client.put(f"/v1/evidence/{EVIDENCE}/fields/activity_quantity/review", json={
        "candidate": second["candidate_snapshot"], "decision": "rejected", "reviewer_note": "wrong"})
    listed = client.get(f"/v1/documents/{DOCUMENT}/reviews").json()
    assert [d["review_decision_id"] for d in listed if d["live"] and d["reviewer_entered"]] == []  # no card
    removed = client.delete(f"{URL}/{second['review_decision_id']}").json()
    listed = {d["review_decision_id"]: d for d in client.get(f"/v1/documents/{DOCUMENT}/reviews").json()}
    assert listed[removed["review_decision_id"]]["live"] is False and listed[second["review_decision_id"]]["live"] is False
    assert all(d["live"] is False for d in listed.values() if d["reviewer_entered"])
    older = [d for d in listed.values() if not d["reviewer_entered"] and d["decision"] == "accepted"]
    assert older and all(d["live"] is True for d in older)  # the accepts of the other five fields
    assert all(d["live"] is False for d in client.get(f"/v1/evidence/{EVIDENCE}/reviews").json()
               if d["review_decision_id"] in (first["review_decision_id"], second["review_decision_id"]))


def test_a_csv_cell_outside_the_data_a_date_with_trailing_words_and_odd_numbers_are_refused(env: Env,
                                                                                            client: TestClient) -> None:
    env.file("fuel.csv", make_csv)  # three rows of two columns
    for cell in ("Z999", "C1", "A4"):
        refused = add(client, location={"kind": "cell", "cell": cell})
        assert (refused.status_code, refused.json()) == (422, {"detail": "cell_not_found"}), cell
    assert add(client, location={"kind": "cell", "cell": "B3"}).status_code == 201
    env.file("bill.pdf", make_pdf)
    for text in ("2025-01-02 is not what the bill says", "2025-01-02T10:00", "Jan 2 2025"):
        refused = add(client, field_name="service_period_start", value=text, unit=None, location=None)
        assert (refused.status_code, refused.json()) == (422, {"detail": "value_invalid"}), text
    assert add(client, field_name="service_period_start", value=" 2025-01-02 ", unit=None,
               location=None).json()["reviewed_value"] == "2025-01-02"
    assert add(client, value="1_000", location=None).json() == {"detail": "value_invalid"}
    for bad, kind in (("1_000", "number"), (2024.5, "integer"), ("2024.5", "integer")):
        with pytest.raises(Exception) as caught:
            added_values._checked_value(bad, kind)
        assert getattr(caught.value, "detail", None) == "value_invalid", (bad, kind)
    assert added_values._checked_value("2024", "integer") == 2024.0 and added_values._checked_value(7, "integer") == 7


# --- review fixes (phase 2) --------------------------------------------------------------------------------------
def _one_post_record(client: TestClient, record: list[tuple[str, str, str | None]], **over: Any) -> dict:
    """A whole new record from one request: the first field and the rest in ``more``."""

    (name, value, unit), rest = record[0], record[1:]
    body = {"field_name": name, "value": value, "unit": unit, "record_index": "new", "location": None,
            "more": [{"field_name": n, "value": v, "unit": u} for n, v, u in rest], **over}
    answer = client.post(URL, json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()


def _april(quantity: str = "90") -> list[tuple[str, str, str | None]]:
    return [("fuel_type", "natural_gas", None), ("activity_quantity", quantity, "MMBtu"), ("activity_unit", "MMBtu", None),
            ("service_period_start", "2025-04-01", None), ("service_period_end", "2025-04-30", None),
            ("facility_name", "Kansas City Plant", None)]


def test_one_request_makes_one_whole_record_and_two_new_records_are_two_records(env: Env, client: TestClient) -> None:
    _statement(env)
    march, april = _one_post_record(client, MISSED), _one_post_record(client, _april())
    assert len(march["decisions"]) == 6 and len({d["candidate_id"] for d in march["decisions"]}) == 6
    assert march["added_record"] != april["added_record"] and {d["added_record"] for d in march["decisions"]} == {
        march["added_record"]}
    assert (march["record_index"], april["record_index"]) == (3, 4)
    assert _co2(env) == pytest.approx((220 + 80 + 90) * KG_PER_MMBTU / 1000, rel=1e-12)
    assert len(env.events) == 12 and all(e["metadata"]["phase"] == 2 for e in env.events)
    # a field of the record sent later goes by its identity, which a re-read never changes
    more = add(client, field_name="activity_quantity", record_index=None, record=march["added_record"], value="85",
               location=None)
    assert more.status_code == 201 and more.json()["candidate_id"] == march["decisions"][1]["candidate_id"]
    assert add(client, record=march["added_record"], record_index=3).json() == {"detail": "record_conflict"}
    assert add(client, record="added-000000000000").json() == {"detail": "record_not_found"}
    assert add(client, record_index="new", more=[{"field_name": "activity_quantity", "value": "1"}]).json() == {
        "detail": "field_repeated"}


def test_a_re_read_never_moves_a_hand_added_record_onto_another(env: Env, client: TestClient) -> None:
    """Hand-worked. January 100 + February 120 read; March 80 and April 90 added by hand: 390 MMBtu = 390 x 53.06 / 1000 =
    20.6934 t. The re-read finds the same January and February and, now, a March of its own (unreviewed, so it counts
    nothing). The added March and April stay two records, now numbered 4 and 5: still 390 MMBtu."""

    _statement(env)
    march, april = _one_post_record(client, MISSED), _one_post_record(client, _april())
    assert _co2(env) == pytest.approx(390 * KG_PER_MMBTU / 1000, rel=1e-12)
    reread = [*env.items, *_month(3, 70, "2025-03-01", "2025-03-31")]  # type: ignore[attr-defined]
    env.store.results[DOCUMENT].append(extraction_result(reread, str(ORG_A)))
    assert _co2(env) == pytest.approx(390 * KG_PER_MMBTU / 1000, rel=1e-12)  # not 310: no month is lost
    listed = client.get(f"/v1/documents/{DOCUMENT}/reviews").json()
    now = {d["added_record"]: d["record_index_now"] for d in listed if d.get("added_record")}
    assert now == {march["added_record"]: 4, april["added_record"]: 5}  # the number moved, the identity did not
    assert all(d.get("applies_to_candidate_id", d["candidate_id"]) == d["candidate_id"] for d in listed if d.get("added_record"))  # own candidate, never null
    records = group_reviewed_records(env.document, "CT-S1-FUELQTY", reread, env.saved())
    assert sorted(r.record_index for r in records) == [1, 2, 3, 4, 5]
    by_index = {r.record_index: r.fields["activity_quantity"] for r in records}
    assert (by_index[4].value, by_index[5].value) == (80.0, 90.0) and by_index[3].status == "unreviewed"
    # and the same again after a second re-read with still more records
    env.store.results[DOCUMENT].append(extraction_result(
        [*reread, *_month(4, 60, "2025-04-01", "2025-04-30")], str(ORG_A)))
    assert _co2(env) == pytest.approx(390 * KG_PER_MMBTU / 1000, rel=1e-12)


def test_filling_a_field_an_existing_record_lacks_fills_that_record(env: Env, client: TestClient) -> None:
    """February's quantity was not found: 100 MMBtu counts (January only). The reviewer fills February's 120 on record 2:
    220 x 53.06 / 1000 = 11.6732 t, and there is no record 3."""

    _statement(env)
    items = [i for i in env.items if not (i["record_index"] == 2 and i["field_name"] == "activity_quantity")]  # type: ignore[attr-defined]
    env.store.results[DOCUMENT] = [extraction_result(items, str(ORG_A))]
    assert _co2(env) == pytest.approx(100 * KG_PER_MMBTU / 1000, rel=1e-12)
    filled = add(client, record_index=2, value="120", location=None)
    assert filled.status_code == 201 and filled.json()["record_index"] == 2 and filled.json()["added_record"] is None
    assert _co2(env) == pytest.approx(220 * KG_PER_MMBTU / 1000, rel=1e-12)
    records = group_reviewed_records(env.document, "CT-S1-FUELQTY", items, env.saved())
    assert sorted(r.record_index for r in records) == [1, 2]  # no ghost record
    assert records[1].fields["activity_quantity"].status == "edited"
    again = add(client, record_index=2, value="125", location=None).json()  # a later decision on the same candidate
    assert again["candidate_id"] == filled.json()["candidate_id"]
    assert _co2(env) == pytest.approx(225 * KG_PER_MMBTU / 1000, rel=1e-12)
    # it survives a re-read that finds the same records
    env.store.results[DOCUMENT].append(extraction_result(items, str(ORG_A)))
    assert _co2(env) == pytest.approx(225 * KG_PER_MMBTU / 1000, rel=1e-12)


def test_removing_a_hand_added_record_fully_undoes_it_even_after_an_acceptance(env: Env, client: TestClient) -> None:
    _statement(env)
    saved = _add_record(client, MISSED)
    for decision in saved:  # the reviewer accepts every value of the new record
        accepted = client.put(f"/v1/evidence/{EVIDENCE}/fields/{decision['field_name']}/review",
                              json={"candidate": decision["candidate_snapshot"], "decision": "accepted"})
        assert accepted.status_code == 200, accepted.text
    assert _co2(env) == pytest.approx(300 * KG_PER_MMBTU / 1000, rel=1e-12)
    for decision in saved:
        assert client.delete(f"{URL}/{decision['review_decision_id']}").status_code == 200
    assert _co2(env) == pytest.approx(220 * KG_PER_MMBTU / 1000, rel=1e-12)  # not 300: the accepts are void too
    assert _accepted_on_the_line(env) == 12
    records = group_reviewed_records(env.document, "CT-S1-FUELQTY", env.store.results[DOCUMENT][-1]["items"], env.saved())
    assert sorted(r.record_index for r in records) == [1, 2]
    listed = client.get(f"/v1/documents/{DOCUMENT}/reviews").json()
    assert not [d for d in listed if d["live"] and d.get("added_record")]  # nothing of it is live


# --- review fixes (round 3) ---------------------------------------------------------------------------------------
def _keyed(number: int, quantity: float | None, start: str, end: str) -> list[dict]:
    """A month as a real read gives it: every value carries its record's key (index, then period)."""

    items = _month(number, quantity, start, end)
    for one in items:
        one["record_key"] = f"r{number}:{start}..{end}"
    return items


def _field(env: Env, items: list[dict], index: int, name: str) -> Any:
    records = group_reviewed_records(env.document, "CT-S1-FUELQTY", items, env.saved())
    return {r.record_index: r for r in records}[index].fields[name]


def test_a_value_filled_into_a_read_record_follows_that_record_when_a_re_read_renumbers(env: Env, client: TestClient) -> None:
    """Hand-worked (MMBtu x 53.06 / 1000). January 100 is read, February's quantity was not found and is filled with 120:
    220 MMBtu = 11.6732 t. The re-read finds December (90) first: January is now record 2 and February record 3 (still no
    quantity). The filled 120 stays on FEBRUARY (record 3), never on January (record 2). The reviewer accepts everything
    the re-read shows: December 90 + January 100 + February 120 = 310 MMBtu = 16.4486 t, and January's own 100 is not masked."""

    def lacking(items: list[dict]) -> list[dict]:  # the read made February's record with no quantity candidate at all
        return [i for i in items if i["field_name"] != "activity_quantity"]

    jan, feb = _keyed(1, 100, "2025-01-01", "2025-01-31"), lacking(_keyed(2, None, "2025-02-01", "2025-02-28"))
    env.store.results[DOCUMENT] = [extraction_result([*jan, *feb], str(ORG_A))]
    env.service._repository._store.clear()  # type: ignore[attr-defined]
    for one in [*jan, *feb]:
        env.service.submit_decision(candidate_of(one), "accepted", "member@example.com", org_id=str(ORG_A))
    assert _co2(env) == pytest.approx(100 * KG_PER_MMBTU / 1000, rel=1e-12)
    assert add(client, record_index=2, value="120", location=None).status_code == 201
    assert _co2(env) == pytest.approx(220 * KG_PER_MMBTU / 1000, rel=1e-12)

    dec = _keyed(1, 90, "2024-12-01", "2024-12-31")
    reread = [*dec, *_keyed(2, 100, "2025-01-01", "2025-01-31"), *lacking(_keyed(3, None, "2025-02-01", "2025-02-28"))]
    env.store.results[DOCUMENT].append(extraction_result(reread, str(ORG_A)))
    merged = items_with_added(reread, env.saved())
    filled = next(i for i in merged if "added-" in i["candidate_id"])
    assert (filled["record_index"], filled["record_key"]) == (3, "r3:2025-02-01..2025-02-28")  # February's, not index 2
    assert _field(env, reread, 2, "activity_quantity").status != "edited"  # January's quantity is not the fill
    assert _field(env, reread, 3, "activity_quantity").value == 120.0
    for one in reread:  # the reviewer accepts what the re-read shows (the review screen's own candidates)
        env.service.submit_decision(candidate_of(one), "accepted", "member@example.com", org_id=str(ORG_A))
    assert _field(env, reread, 2, "activity_quantity").status == "accepted" and _field(
        env, reread, 2, "activity_quantity").value == 100
    assert _co2(env) == pytest.approx((90 + 100 + 120) * KG_PER_MMBTU / 1000, rel=1e-12)
    # a re-read with no February at all: the fill applies to nothing, and is still listed
    env.store.results[DOCUMENT].append(extraction_result(dec, str(ORG_A)))
    assert items_with_added(dec, env.saved()) == dec
    assert [d for d in client.get(f"/v1/documents/{DOCUMENT}/reviews").json() if d.get("reviewer_entered")]


def test_a_highlight_goes_on_both_readings_when_both_were_reviewed_to_the_same_value(env: Env, client: TestClient) -> None:
    """The read gave 400 and 450 (AI conflict). The reviewer edited the first to 450 and accepted the second at 450:
    450 x 53.06 / 1000 = 23.877 t. A highlight of 460 is saved on both, so the field stays settled: 24.4076 t, not 0."""

    items = gas_bill_items(None, plant="Kansas City Plant")
    first = {**items[1], "normalized_value": 400, "unit": "MMBtu", "validation_flags": ["ai_conflict"]}
    second = {**first, "candidate_id": first["candidate_id"] + "::ai2", "normalized_value": 450}
    items = [items[0], first, second, *items[2:]]
    env.store.results[DOCUMENT] = [extraction_result(items, str(ORG_A))]
    env.service._repository._store.clear()  # type: ignore[attr-defined]
    env.accept(items, skip=("activity_quantity",))
    env.service.submit_decision(candidate_of(first), "edited", "member@example.com", 450.0, "MMBtu", org_id=str(ORG_A))
    env.service.submit_decision(candidate_of(second), "accepted", "member@example.com", org_id=str(ORG_A))
    assert _co2(env) == pytest.approx(450 * KG_PER_MMBTU / 1000, rel=1e-12)
    saved = add(client, value="460", location=None)
    assert saved.status_code == 201 and len(saved.json()["decisions"]) == 2
    assert {d["candidate_id"] for d in saved.json()["decisions"]} == {first["candidate_id"], second["candidate_id"]}
    assert _co2(env) == pytest.approx(460 * KG_PER_MMBTU / 1000, rel=1e-12)


# --- a correction needs a reason (E8) -------------------------------------------------------------------------------
def test_a_highlight_that_replaces_a_value_needs_a_reason_and_one_that_adds_a_value_does_not(env: Env,
                                                                                              client: TestClient) -> None:
    # the reading missed the quantity: an addition, the note stays optional (and is kept trimmed when given)
    assert add(client, note=None, location=None).status_code == 201
    # a reviewer's own value stands on it now: a second highlight replaces it and says why
    for blank in (None, "", "   "):
        refused = add(client, value="120", note=blank, location=None)
        assert (refused.status_code, refused.json()) == (422, {"detail": "reason_required"}), blank
    assert add(client, value="120", note="  the bill says 120  ", location=None).json()["reviewer_note"] == "the bill says 120"
    assert add(client, value="121", note="x" * 1000, location=None).status_code == 201  # 1000 is the longest
    assert add(client, value="122", note="x" * 1001, location=None).status_code == 422
    # a value the read HAD: replacing it needs a reason (fuel_type was read as natural_gas)
    refused = add(client, field_name="fuel_type", value="propane", unit=None, note=None, location=None)
    assert (refused.status_code, refused.json()) == (422, {"detail": "reason_required"})
    ok = add(client, field_name="fuel_type", value="propane", unit=None, note="the bill is propane", location=None)
    assert ok.status_code == 201 and ok.json()["reviewer_note"] == "the bill is propane"
    saved = [d for d in env.saved() if d.get("reviewer_entered")]
    assert [d["reviewed_value"] for d in saved].count("propane") == 1  # the refused ones wrote nothing


def test_a_new_record_and_a_field_a_record_lacks_need_no_reason_but_correcting_them_later_does(env: Env,
                                                                                               client: TestClient) -> None:
    _statement(env)
    items = [i for i in env.items if not (i["record_index"] == 2 and i["field_name"] == "activity_quantity")]  # type: ignore[attr-defined]
    env.store.results[DOCUMENT] = [extraction_result(items, str(ORG_A))]
    fill = add(client, record_index=2, value="120", note=None, location=None)  # a field the read's record lacks
    assert fill.status_code == 201
    record = _one_post_record(client, MISSED, note=None)  # a record the read missed
    assert len(record["decisions"]) == 6
    again = add(client, record_index=2, value="125", note=None, location=None)  # now a correction of a value
    assert (again.status_code, again.json()) == (422, {"detail": "reason_required"})
    again = add(client, record=record["added_record"], record_index=None, value="85", note=None, location=None)
    assert again.json() == {"detail": "reason_required"}
    assert add(client, record=record["added_record"], record_index=None, value="85", note="rechecked",
               location=None).status_code == 201


def test_a_highlight_on_two_reviewed_readings_needs_a_reason(env: Env, client: TestClient) -> None:
    items = gas_bill_items(None, plant="Kansas City Plant")
    first = {**items[1], "normalized_value": 400, "unit": "MMBtu", "validation_flags": ["ai_conflict"]}
    second = {**first, "candidate_id": first["candidate_id"] + "::ai2", "normalized_value": 450}
    env.store.results[DOCUMENT] = [extraction_result([items[0], first, second, *items[2:]], str(ORG_A))]
    refused = add(client, note=None, location=None)  # both readings have values: a replacement
    assert (refused.status_code, refused.json()) == (422, {"detail": "reason_required"})
    assert add(client, note="the bill says 460", location=None).status_code == 201


INVISIBLE_NOTES = ["\u200b", "\ufeff", "\u2060", "\u200e", "\u180e", "\u3164", "\u00a0", "\u200b \ufeff"]


@pytest.mark.parametrize("note", INVISIBLE_NOTES)
def test_an_invisible_note_is_no_reason(env: Env, client: TestClient, note: str) -> None:
    assert add(client, note=None, location=None).status_code == 201  # an addition first: the next one replaces a value
    refused = add(client, value="120", note=note, location=None)
    assert (refused.status_code, refused.json()) == (422, {"detail": "reason_required"}), repr(note)
    assert len([d for d in env.saved() if d.get("reviewer_entered")]) == 1
    env.service._repository._store.clear()  # type: ignore[attr-defined]
    again = add(client, note=note, location=None)  # on an addition the note is optional: an invisible one is no note
    assert again.status_code == 201 and again.json()["reviewer_note"] is None


def test_a_control_character_in_a_note_or_unit_is_refused_never_a_500(env: Env, client: TestClient) -> None:
    for note in ("ok\x00", "\x00", "ok\x1b", "a\rb"):
        refused = add(client, note=note, location=None)
        assert (refused.status_code, refused.json()) == (422, {"detail": "note_invalid"}), repr(note)
    assert add(client, unit="MM\x00Btu", location=None).json() == {"detail": "unit_invalid"}
    assert add(client, note=None, location=None, more=[{"field_name": "fuel_type", "value": "gas", "note": "x\x00"}]
               ).json() == {"detail": "note_invalid"}
    assert [d for d in env.saved() if d.get("reviewer_entered")] == []
    assert add(client, note="read off\npage 1\tline 2", location=None).json()["reviewer_note"] == "read off\npage 1\tline 2"


# --- the design's "second activity quantity" option (alternate_quantity, E7) ------------------------------------
def _bill_co2(env: Env) -> float:
    result = _service(env.store).recalculate(_engagement(), lambda record: True)
    return sum(line["mass_t"]["CO2"] for line in result["categories"]["stationary_combustion"]["lines"])


def test_a_second_quantity_the_read_missed_is_kept_beside_the_quantity_and_the_total_holds(env: Env,
                                                                                         client: TestClient) -> None:
    """Hand-worked. The bill's quantity is added as 100 MMBtu: 100 x 53.06 / 1000 = 5.306 t CO2. The same usage printed
    in cubic feet (97,466 scf) is added as the second quantity: it is kept beside the first and the line counts in
    energy, so the total stays 5.306 t to the digit. Taken back, nothing moves either."""

    assert add(client, value="100", unit="MMBtu").status_code == 201
    assert _bill_co2(env) == pytest.approx(100 * KG_PER_MMBTU / 1000, rel=1e-12)

    response = add(client, field_name="alternate_quantity", value="97,466", unit="scf", note=None)
    assert response.status_code == 201, response.text  # adds a value nobody had: no reason needed
    second = response.json()
    assert second["added_by_reviewer"] is True and second["decision"] == "edited"  # phase 2: the read had no candidate
    assert second["reviewed_value"] == 97466.0 and second["reviewed_unit"] == "scf"  # checked as a number
    assert second["candidate_id"].startswith(f"candidate::{EVIDENCE}::{DOCUMENT}::alternate_quantity::added-")
    assert second["candidate_snapshot"]["display_label"] == "Second quantity printed for the same usage"

    records = group_reviewed_records(env.document, "CT-S1-FUELQTY", env.store.results[DOCUMENT][-1]["items"],
                                     env.saved())
    assert len(records) == 1 and records[0].has_alternate  # beside the quantity, never a second record
    quantity = records[0].fields["activity_quantity"]
    assert (quantity.value, quantity.unit) == (100.0, "MMBtu")
    assert _bill_co2(env) == pytest.approx(100 * KG_PER_MMBTU / 1000, rel=1e-12)

    assert client.delete(f"{URL}/{second['review_decision_id']}").status_code == 200
    assert _bill_co2(env) == pytest.approx(100 * KG_PER_MMBTU / 1000, rel=1e-12)


def test_a_second_quantity_must_be_a_number(env: Env, client: TestClient) -> None:
    response = add(client, field_name="alternate_quantity", value="about a thousand", unit="scf", note=None)
    assert response.status_code == 422 and response.json() == {"detail": "value_invalid"}
