from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.api import evidence_tree as tree_api
from backend.app.main import app
from backend.tests.api.conftest import ORG_A, ORG_B
from backend.tests.services.test_calculation_lines import GAS_KC, KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

ENGAGEMENT = {"id": "ENG-1", "org_id": ORG_A, "name": "FY2025 GHG", "reporting_period_start": "2025-01-01",
              "reporting_period_end": "2025-03-31", "settings": {"facilities": [KC, STL]}}


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    store = FakeStore()
    store.add_document("G1", "CT-S1-FUELQTY", [_gas(310, "2025-01-16", "2025-02-15")], org_id=str(ORG_A))
    store.reviews["G1"] = [{**r, "reviewer_id": "ana@example.com", "reviewed_at": "2025-04-02T10:00:00Z"}
                           for r in store.reviews["G1"]]
    store.add_document("OTHER", "CT-S1-FUELQTY", [_gas()], org_id=str(ORG_B))  # another org's: never visible to A

    async def visible(db, engagement_id, user):  # noqa: ANN001, ANN202 - stands in for the Postgres lookup
        if engagement_id != "ENG-1" or (not user.is_provider and user.org_id != ORG_A):
            raise HTTPException(status_code=404, detail="Engagement not found.")
        return ENGAGEMENT

    async def decisions(db, engagement):  # noqa: ANN001, ANN202
        return {}

    async def names(db, org_id):  # noqa: ANN001, ANN202
        return {"ana@example.com": "Ana Reyes"}

    async def no_db():  # noqa: ANN202
        yield None

    from backend.app.core.db import get_db_session
    from backend.app.services.evidence_tree_service import EvidenceTreeService

    monkeypatch.setattr(tree_api, "_visible", visible)
    monkeypatch.setattr(tree_api, "document_decisions", decisions)
    monkeypatch.setattr(tree_api, "reviewer_names", names)

    async def creators(db, org_id):  # noqa: ANN001, ANN202
        return {}

    monkeypatch.setattr(tree_api, "creator_names", creators)

    async def no_accepts(db, engagement, user, tree):
        return None

    monkeypatch.setattr(tree_api, "_add_document_accepts", no_accepts)
    monkeypatch.setattr(tree_api, "_service", lambda: EvidenceTreeService(store, store, store))

    async def default_choice(db, engagement_id):  # noqa: ANN001, ANN202 - stands in for the Postgres lookup
        return tree_api.methodology_gwp.no_choice()

    monkeypatch.setattr(tree_api.methodology_gwp, "load_choice", default_choice)

    async def no_line_decisions(db, engagement_id, line_key=None, *, company=False):  # noqa: ANN001, ANN202 - calc_line rows
        return []

    monkeypatch.setattr(tree_api.calc_line_review, "current", no_line_decisions)

    # the schedule's recalculation is Results' (api/recalculation.run_recalculation): the same stores, no database
    from backend.app.api import recalculation as recalculation_api
    from backend.app.services.engagement_recalculation_service import EngagementRecalculationService

    async def no_items(db, engagement_id, kind=None):  # noqa: ANN001, ANN202
        return []

    monkeypatch.setattr(recalculation_api, "_service", lambda: EngagementRecalculationService(store, store, store))
    monkeypatch.setattr(recalculation_api.workpaper_item_service, "list_items", no_items)
    app.dependency_overrides[get_db_session] = no_db
    yield store
    app.dependency_overrides.pop(get_db_session, None)


def test_a_reader_gets_the_tree(act_as, wired: FakeStore) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        response = client.get("/v1/engagements/ENG-1/evidence-tree")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"blocks", "facilities", "lines", "set_aside", "vehicle_groups", "anchors_for_contractual",
                         "value_totals"}
    assert body["value_totals"] == {"accepted": 6, "to_review": 0}
    assert body["anchors_for_contractual"] == "company" and body["vehicle_groups"] == []
    assert set(body["blocks"]) == {"summary", "summary_counts", "summary_folders", "unassigned", "unassigned_counts", "supporting",
                                   "summary_pendingFromRequests", "summary_superseded", "unassigned_pendingFromRequests",
                                   "unassigned_superseded"}  # BE-7 adds the red dots and the superseded rows
    assert [ln["key"] for ln in body["lines"]] == [GAS_KC, "s1:stationary:natural-gas:fac-stl2"]
    stationary = body["blocks"]["supporting"]["scopes"][0]["categories"][0]
    row = stationary["level2s"][0]["lines"][0]["documents"][0]
    assert row["document_id"] == "G1" and row["file_name"] == "G1.pdf" and row["facility_id"] == "fac-kc01"
    assert set(row) == {"document_id", "file_name", "period_start", "period_end", "facility_id", "facility_name",
                        "facility_note", "facility_basis", "facility_candidates", "facility_suggestion", "processing_status", "halted", "halt_code", "not_evidence", "read_outcome",
                        "halt_reason", "values_from_earlier_read", "partly_read", "partly_read_reason", "partly_read_resolved", "detected_type", "also_in", "values", "accepted", "flags",
                        "placement_from", "value_family", "reread", "valuesToAccept", "fromRequest",
                        "uploaded_by_client"}
    assert row["fromRequest"] is None and row["valuesToAccept"] == 0  # not from a request: no dot, nothing waiting
    line_entry = stationary["level2s"][0]["lines"][0]
    assert line_entry["pendingFromRequests"] == 0 and line_entry["supersededDocuments"] == []
    assert stationary["pendingFromRequests"] == 0 and stationary["general"]["pendingFromRequests"] == 0
    assert body["blocks"]["supporting"]["scopes"][0]["pendingFromRequests"] == 0
    assert [f["pendingFromRequests"] for f in body["facilities"]] == [0] * len(body["facilities"])


def test_the_facility_query_filters_the_tree(act_as, wired: FakeStore) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        kc = client.get("/v1/engagements/ENG-1/evidence-tree?facility_id=fac-kc01").json()
        stl = client.get("/v1/engagements/ENG-1/evidence-tree?facility_id=fac-stl2").json()
    assert [ln["key"] for ln in kc["lines"]] == [GAS_KC] and stl["lines"][0]["facility_id"] == "fac-stl2"
    assert kc["blocks"]["supporting"]["scopes"][0]["counts"]["documents"] == 1
    assert stl["blocks"]["supporting"]["scopes"][0]["counts"]["documents"] == 0


def test_a_reader_gets_a_schedule_with_names(act_as, wired: FakeStore) -> None:
    act_as("org_admin", ORG_A)
    with TestClient(app) as client:
        response = client.get(f"/v1/engagements/ENG-1/calculation-lines/{GAS_KC}/schedule")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"line", "calculated", "calculation_blocked", "reporting_period", "coverage", "identifiers", "values", "accepted_values", "history", "rows",
                         "columns", "activity_quantity_note", "identifier_groups", "history_total"}
    assert body["rows"][0]["saved_by"]["name"] == "Ana Reyes" and body["rows"][0]["accepted"] is True
    assert body["line"]["key"] == GAS_KC and body["values"][0]["decided_by"] == "Ana Reyes"
    assert [m["status"] for m in body["coverage"]] == ["counted_in_part", "counted_in_part", "no_document"]
    assert any(h["actor_name"] == "Ana Reyes" and h["action"] == "accepted"
               for h in body["history"])
    assert body["history_total"] == len(body["history"])


@pytest.mark.parametrize("category", ["stationary", "mobile", "purchased_energy"])
def test_a_general_folder_with_nothing_in_it_has_an_empty_schedule_not_a_404(act_as, wired: FakeStore, category: str) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        response = client.get(f"/v1/engagements/ENG-1/calculation-lines/{category}:general/schedule")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["line"]["key"] == f"{category}:general" and body["line"]["label"] == "Unassigned"
    assert body["line"]["kind"] == "general" and body["line"]["feedsCalculation"] is False
    assert body["calculated"] is False and body["rows"] == [] and body["values"] == [] and body["history"] == []


def test_a_document_filed_in_a_general_folder_shows_in_its_schedule(act_as, wired: FakeStore,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    async def filed(db, engagement):  # noqa: ANN001, ANN202
        return {"G1": {"documentId": "G1", "placements": [{"from": "*", "to": "stationary:general"}]}}

    monkeypatch.setattr(tree_api, "document_decisions", filed)
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        general = client.get("/v1/engagements/ENG-1/calculation-lines/stationary:general/schedule").json()
        gas = client.get(f"/v1/engagements/ENG-1/calculation-lines/{GAS_KC}/schedule").json()
        tree = client.get("/v1/engagements/ENG-1/evidence-tree").json()
    assert [r["document_id"] for r in general["rows"]] == ["G1"] and general["calculated"] is False
    assert general["rows"][0]["activity_quantity"]["value"] == 310
    assert gas["rows"] == []  # moved off the line: it is no longer there
    folder = next(c for c in tree["blocks"]["supporting"]["scopes"][0]["categories"] if c["category"] == "stationary")["general"]
    assert folder["key"] == general["line"]["key"] and [d["document_id"] for d in folder["documents"]] == ["G1"]


def test_a_general_key_for_a_category_that_does_not_exist_is_still_404(act_as, wired: FakeStore) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        assert client.get("/v1/engagements/ENG-1/calculation-lines/nonsense:general/schedule").status_code == 404


def test_provider_support_can_read(act_as, wired: FakeStore) -> None:
    act_as("provider_admin")
    with TestClient(app) as client:
        assert client.get("/v1/engagements/ENG-1/evidence-tree").status_code == 200


def test_an_unknown_line_is_a_plain_404(act_as, wired: FakeStore) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        response = client.get("/v1/engagements/ENG-1/calculation-lines/s1:stationary:coal:fac-nowhere/schedule")
    assert response.status_code == 404
    assert response.json()["detail"] == "This calculation line does not exist in this engagement."


def test_another_orgs_engagement_is_404_and_signed_out_is_401(act_as, wired: FakeStore) -> None:
    act_as("org_member", ORG_B)
    with TestClient(app) as client:
        assert client.get("/v1/engagements/ENG-1/evidence-tree").status_code == 404
        assert client.get(f"/v1/engagements/ENG-1/calculation-lines/{GAS_KC}/schedule").status_code == 404
    act_as(None)
    with TestClient(app) as client:
        assert client.get("/v1/engagements/ENG-1/evidence-tree").status_code == 401
        assert client.get(f"/v1/engagements/ENG-1/calculation-lines/{GAS_KC}/schedule").status_code == 401


def _rows(node: object) -> list[dict]:
    """Every document row (a dict with ``document_id`` and ``halted``) anywhere in the tree answer."""

    found: list[dict] = []
    if isinstance(node, dict):
        if "document_id" in node and "halted" in node:
            found.append(node)
        for value in node.values():
            found += _rows(value)
    elif isinstance(node, list):
        for value in node:
            found += _rows(value)
    return found


def test_a_row_says_when_its_read_halted_and_a_normal_one_does_not(act_as, wired: FakeStore) -> None:
    """Documents whose read stopped with nothing to review say so (their processing_status is untouched)."""

    wired.add_document("SCAN-PDF", None, [], org_id=str(ORG_A))
    wired.add_document("SCAN-PNG", None, [], org_id=str(ORG_A))
    wired.add_document("NOFIELDS", "CT-S1-FUELQTY", [], org_id=str(ORG_A))
    for document in wired.documents:
        document["processing_status"] = "completed"
    ocr = {"code": "ocr_required", "message": "Raw: a scan without a text layer. Parser said: page 1 empty."}
    wired.runs = {
        "SCAN-PDF": {"status": "partial", "halt_reason": ocr, "warnings": [ocr["message"]]},
        "SCAN-PNG": {"status": "partial", "halt_reason": ocr, "warnings": [ocr["message"]]},
        "NOFIELDS": {"status": "partial", "halt_reason": None, "canonical_type_id": "CT-S1-FUELQTY",
                     "warnings": ["No extraction targets were generated for the resolved canonical type."]},
        "G1": {"status": "completed", "halt_reason": None, "warnings": []},
    }
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        rows = {r["document_id"]: r for r in _rows(client.get("/v1/engagements/ENG-1/evidence-tree").json())}
    for name in ("SCAN-PDF", "SCAN-PNG"):
        assert (rows[name]["halted"], rows[name]["halt_code"]) == (True, "ocr_required")
        assert rows[name]["halt_reason"].startswith("Photo or scan") and "Parser said" not in rows[name]["halt_reason"]
        assert rows[name]["processing_status"] == "completed"
    assert (rows["NOFIELDS"]["halted"], rows["NOFIELDS"]["halt_code"], rows["NOFIELDS"]["halt_reason"]) == (
        True, "no_extraction_targets", "No values could be read from this document type yet.")
    assert (rows["G1"]["halted"], rows["G1"]["halt_code"], rows["G1"]["halt_reason"]) == (False, None, None)
    assert [rows[k]["values_from_earlier_read"] for k in ("G1", "SCAN-PDF", "NOFIELDS")] == [False] * 3
    assert [rows[k]["read_outcome"] for k in ("G1", "SCAN-PDF", "SCAN-PNG", "NOFIELDS")] == [
        "read", "halted", "halted", "halted"]


def test_a_row_queued_between_ai_read_passes_says_reading(act_as, wired: FakeStore) -> None:
    from backend.app.repositories.ai_read_repository import InMemoryAiReadRepository

    wired.add_document("FRESH", "CT-S1-FUELQTY", [], org_id=str(ORG_A))
    for document in wired.documents:
        document["processing_status"] = "queued" if document["document_id"] in ("G1", "FRESH") else "completed"
    store = InMemoryAiReadRepository()
    state = store.open(org_id=str(ORG_A), engagement_id="ENG-1", run_id="RUN-1", document_id="G1", feature="extraction",
                       digest="d", parts_total=40, header=None)
    assert store.claim_part(state, 1, "w", 60) and store.commit_part(state, 1, "w", {"found": [], "dropped": {}}, 4_000)
    wired.progress_store = store  # type: ignore[attr-defined]
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        rows = {r["document_id"]: r for r in _rows(client.get("/v1/engagements/ENG-1/evidence-tree").json())}
    assert rows["G1"]["read_outcome"] == "reading" and rows["G1"]["halted"] is False
    assert rows["G1"]["processing_status"] == "queued"
    assert rows["FRESH"]["read_outcome"] == "queued"


def test_a_halted_re_read_keeps_the_earlier_values_and_says_so(act_as, wired: FakeStore) -> None:
    wired.results["G1"][0]["pipeline_run_id"] = "PR-OLD"
    wired.documents[0]["processing_status"] = "completed"
    wired.runs = {"G1": {"pipeline_run_id": "PR-NEW", "status": "partial", "warnings": [],
                         "halt_reason": {"code": "unsupported_document", "message": "raw text, CT-S1-X 0.31"}}}
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        row = next(r for r in _rows(client.get("/v1/engagements/ENG-1/evidence-tree").json())
                   if r["document_id"] == "G1")
    assert row["halted"] is True and row["values"] > 0 and row["values_from_earlier_read"] is True
    assert row["halt_reason"] == ("The latest read stopped: We couldn't tell what kind of document this is. "
                                  "Choose its type in Supporting documents. The values shown are from an earlier read.")
    assert "CT-S1" not in row["halt_reason"]


def _target_of(tree: dict, document_id: str) -> str:
    unassigned = {r["document_id"] for r in tree["blocks"]["unassigned"]}
    supporting = {r["document_id"] for r in tree["blocks"]["supporting"]["unassigned"]}
    return ("block:unassigned" if document_id in unassigned
            else "supporting:unassigned" if document_id in supporting else "elsewhere")


def test_a_document_the_pipeline_recognised_as_not_evidence_is_supporting_not_unplaced(act_as, wired: FakeStore) -> None:
    """E2E 4 Dec, problem 4: an index (and a note, a contract, a water bill) halts with no values and no type. It is
    unassigned supporting evidence flagged ``not_evidence``, not a document waiting for a type in Block 2; a document
    that simply could not be typed still waits in Block 2."""

    from backend.app.services.document_shape import INDEX_MESSAGE, WATER_BILL_MESSAGE

    for name in ("INDEX", "WATER", "MYSTERY"):
        wired.add_document(name, None, [], org_id=str(ORG_A))
    for document in wired.documents:
        document["processing_status"] = "completed"
    wired.runs = {
        "INDEX": {"status": "partial", "halt_reason": {"code": "unsupported_document", "message": INDEX_MESSAGE},
                  "warnings": [INDEX_MESSAGE]},
        "WATER": {"status": "partial", "halt_reason": {"code": "unsupported_document", "message": WATER_BILL_MESSAGE},
                  "warnings": [WATER_BILL_MESSAGE]},
        "MYSTERY": {"status": "partial", "warnings": [],
                    "halt_reason": {"code": "unsupported_document", "message": "closest match CT-S1-X 0.31"}},
    }
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        tree = client.get("/v1/engagements/ENG-1/evidence-tree").json()
    rows = {r["document_id"]: r for r in _rows(tree)}
    for name in ("INDEX", "WATER"):
        assert _target_of(tree, name) == "supporting:unassigned"
        assert rows[name]["not_evidence"] is True and rows[name]["halt_code"] == "unsupported_document"
        assert "not_evidence" in rows[name]["flags"] and rows[name]["placement_from"] == "supporting:unassigned"
        assert rows[name]["detected_type"] is None
    assert _target_of(tree, "MYSTERY") == "block:unassigned"
    assert rows["MYSTERY"]["not_evidence"] is False and "not_evidence" not in rows["MYSTERY"]["flags"]
