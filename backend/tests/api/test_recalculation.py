from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.api import recalculation as recalculation_api
from backend.app.api.engagements import EngagementUpdate
from backend.app.main import app
from backend.app.services.workpaper_copy_store import InMemoryWorkpaperCopyStore
from backend.tests.api.conftest import ORG_A, ORG_B
from backend.tests.services.test_engagement_recalculation_service import (
    FakeStore,
    _elec,
    _service,
)

ENGAGEMENT = {"id": "ENG-1", "org_id": ORG_A, "name": "FY2025 GHG", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
              "settings": {"recalculation": {"grid_regions": {"Facility A": "NYUP"}}}}


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    store = FakeStore()
    store.add_document("BILL-A", "CT-S2-ELEC", [_elec(1200, "Facility A", "Albany, NY")], org_id=str(ORG_A))

    async def visible(db, engagement_id, user):  # noqa: ANN001, ANN202 - stands in for the Postgres lookup
        if engagement_id != "ENG-1" or user.org_id != ORG_A:
            raise HTTPException(status_code=404, detail="Engagement not found.")
        return ENGAGEMENT

    async def no_db():  # noqa: ANN202
        yield None

    from backend.app.core.db import get_db_session

    monkeypatch.setattr(recalculation_api, "_visible", visible)
    monkeypatch.setattr(recalculation_api, "_service", lambda: _service(store))

    async def no_decisions(db, engagement_id, kind=None):  # noqa: ANN001, ANN202
        return []

    monkeypatch.setattr(recalculation_api.workpaper_item_service, "list_items", no_decisions)

    async def no_line_decisions(db, engagement_id, line_key=None, *, company=False):  # noqa: ANN001, ANN202
        return []

    monkeypatch.setattr(recalculation_api.calc_line_review, "current", no_line_decisions)

    async def no_notes(db, engagement_id, line_key):  # noqa: ANN001, ANN202 - BE-11j: no database here
        return {}

    monkeypatch.setattr(recalculation_api.comment_service, "box_note_counts", no_notes)

    async def no_replies(db, engagement_id):  # noqa: ANN001, ANN202 - the export's request statuses: no database here
        return {}

    monkeypatch.setattr(recalculation_api.request_reply_service, "activity", no_replies)

    async def no_audit(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return None

    monkeypatch.setattr(recalculation_api, "write_audit_event", no_audit)
    memory = InMemoryWorkpaperCopyStore()  # no database here: the kept copies live in memory
    store.copies = memory  # type: ignore[attr-defined]
    monkeypatch.setattr(recalculation_api, "copy_store", lambda db: memory)

    async def no_methodology_choice(db, engagement_id):  # noqa: ANN001, ANN202
        return getattr(store, "gwp_choice", None) or recalculation_api.methodology_gwp.no_choice()

    monkeypatch.setattr(recalculation_api.methodology_gwp, "load_choice", no_methodology_choice)
    app.dependency_overrides[get_db_session] = no_db
    yield store
    app.dependency_overrides.pop(get_db_session, None)


def test_recalculation_for_my_engagement(act_as, wired: FakeStore) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        response = client.get("/v1/engagements/ENG-1/recalculation")
    assert response.status_code == 200
    body = response.json()
    location = body["categories"]["purchased_electricity_location_based"]
    assert location["lines"][0]["key"] == "Facility A"
    assert round(location["total_co2e"], 2) == round(1200 * (240.99 + 0.011 * 28 + 0.001 * 265) / 2204.62, 2)
    assert body["gwp_set"] == "AR5" and body["tolerance_pct"] == 5.0
    electricity = body["rollup"]["nodes"]["purchased_electricity_total"]
    assert electricity["co2e_t"] == location["total_co2e"] and electricity["status"] == "complete"


def test_line_trace_is_fetched_per_line_and_the_recalculation_carries_none(act_as, wired: FakeStore) -> None:
    act_as("org_member", ORG_A)
    key = "s2:purchased_energy:electricity:name-facility-a"
    with TestClient(app) as client:
        body = client.get("/v1/engagements/ENG-1/recalculation").json()
        assert all("trace" not in line for line in body["calculation_lines"] + body["calculation_unplaced"])
        keys = [line["key"] for line in body["calculation_lines"]]
        fetched = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{keys[0]}/trace")
        missing = client.get("/v1/engagements/ENG-1/recalculation/lines/s1:stationary:nope:none/trace")
    assert keys, key
    assert fetched.status_code == 200 and fetched.json()["line_key"] == keys[0]
    trace = fetched.json()["trace"]
    assert trace["panel"] == "electricity" and trace["state"] == "complete"
    line = body["calculation_lines"][0]
    assert trace["result"]["recomputed"] == line["results"]["total_co2e_t"]
    assert missing.status_code == 404


def test_line_trace_respects_org_and_session(act_as, wired: FakeStore) -> None:
    path = "/v1/engagements/ENG-1/recalculation/lines/x/trace"
    act_as("org_member", ORG_B)
    with TestClient(app) as client:
        assert client.get(path).status_code == 404
    act_as(None)
    with TestClient(app) as client:
        assert client.get(path).status_code == 401


def test_other_org_and_signed_out_cannot_read(act_as, wired: FakeStore) -> None:
    act_as("org_member", ORG_B)
    with TestClient(app) as client:
        assert client.get("/v1/engagements/ENG-1/recalculation").status_code == 404
    act_as(None)
    with TestClient(app) as client:
        assert client.get("/v1/engagements/ENG-1/recalculation").status_code == 401


def test_egrid_zip_lookup(act_as) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        assert client.get("/v1/reference/egrid-zip/12207").json()["subregions"] == ["NYUP"]
        assert client.get("/v1/reference/egrid-zip/10501").json()["subregions"] == ["NYCW", "NYUP"]
        assert client.get("/v1/reference/egrid-zip/99999").status_code == 404
        assert client.get("/v1/reference/egrid-zip/1220").status_code == 422
    act_as(None)
    with TestClient(app) as client:
        assert client.get("/v1/reference/egrid-zip/12207").status_code == 401


def test_reference_lists_the_input_choices(act_as) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        body = client.get("/v1/reference/recalculation").json()
    assert body["gwp_sets"] == ["AR4", "AR5", "AR6"] and "default_gwp_set" not in body
    assert len(body["egrid_subregions"]) == 28 and len(body["stationary_fuels"]) == 63
    assert body["dataset"] == "2025 GHG Emission Factors Hub"  # the base file the fuel names and vehicle types come from
    # PRO-7 A1: Claire's four sources (retired ones are not offered); edition is deprecated (the Year column is dropped), the source's year
    assert not any("default" in s for s in body["ef_sources"])
    assert [(s["id"], s["available"]) for s in body["ef_sources"]] == [
        ("epa_ghg_hub_2025", True), ("green_e_residual_mix_2025", True),
        ("egrid_2023", True), ("desnz_ghg_conversion_2026", False)]
    assert [s["edition"] for s in body["ef_sources"]] == ["2025", "2025", "2023", "2026"]  # deprecated, never empty
    hub = body["ef_sources"][0]
    assert hub["stationary_fuel_count"] == 63 and len(hub["source_sha256"]) == 64 and hub["source_file"]
    assert {"key": "scope1_total", "label": "Scope 1 (Total)", "workbook_row": 22, "unit": "t CO2e"} in \
        body["reported_data_points"]
    assert {"key": "fugitive_total", "label": "Direct emissions from fugitive sources", "workbook_row": 46,
            "unit": "t CO2e", "layer": "scope1", "requirement": "Optional", "check": "recalculated"} in body["data_points"]
    assert {"key": "purchased_steam_total", "label": "Indirect emissions from purchased steam", "workbook_row": 49,
            "unit": "t CO2e", "layer": "scope2", "requirement": "Optional",
            "check": "recalculated"} in body["data_points"]
    assert next(p for p in body["data_points"] if p["key"] == "purchased_cooling_total")["check"] == "not_recalculated"
    assert {"vehicle_type": "Medium- and Heavy-Duty Vehicles", "fuel_type": "Diesel", "on_road": True,
            "by_model_year": True, "first_model_year": 1960, "last_model_year": 2022} in body["vehicle_types"]
    assert {"vehicle_type": "Industrial/Commercial Equipment", "fuel_type": "Diesel", "on_road": False,
            "by_model_year": False, "first_model_year": None, "last_model_year": None} in body["vehicle_types"]
    layout = body["rollup_layout"]
    assert (len(layout["sources"]), len(layout["nodes"]), len(layout["final_outputs"])) == (10, 40, 34)
    assert [step["key"] for step in layout["steps"]] == ["step_1a", "step_1b", "step_2"]  # outputs: a list
    assert any(p["key"] == "purchased_cooling_total" and p["workbook_row"] == 51 for p in body["data_points"])
    assert {"key": "scope1_nf3", "label": "Scope 1 NF3", "workbook_row": 29, "unit": "t", "layer": "scope1",
            "requirement": "Required", "check": "recalculated"} in body["data_points"]


def test_engagement_settings_validate_recalculation_inputs() -> None:
    EngagementUpdate(settings={"recalculation": {"grid_regions": {"Facility A": "NYUP"}}})
    for retired in ("AR6", "AR3"):  # the GWP set is chosen in Methodology review: PATCH no longer takes it
        with pytest.raises(ValueError, match="Methodology review"):
            EngagementUpdate(settings={"recalculation": {"gwp_set": retired}})
    EngagementUpdate(settings={"outOfScopeDataPoints": ["process_total"]})
    with pytest.raises(ValueError):
        EngagementUpdate(settings={"outOfScopeDataPoints": ["not_a_data_point"]})


def test_export_is_an_excel_workpaper_of_the_same_numbers(act_as, wired: FakeStore) -> None:
    import io

    from openpyxl import load_workbook

    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        response = client.get("/v1/engagements/ENG-1/export")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert response.headers["content-disposition"].startswith("attachment;")
    book = load_workbook(io.BytesIO(response.content))
    assert book.sheetnames == ["Summary", "Final outputs", "Roll-up", "Categories", "Data points", "Warnings",
                               "Method", "Working", "Sources", "Monthly", "Evidence", "Reviewed values", "Requests", "Findings", "Notes", "Sign-offs", "Left out"]
    outputs = {row[1]: row for row in book["Final outputs"].iter_rows(min_row=2, values_only=True)}
    assert len(outputs) == 34  # Scope 2 rows 30-37 twice: location- and market-based
    electricity = outputs["Indirect emissions from purchased electricity (location-based)"]
    assert electricity[5] == pytest.approx(1200 * (240.99 + 0.011 * 28 + 0.001 * 265) / 2204.62, rel=1e-3)
    assert outputs["Indirect emissions from purchased cooling"][9] == "Out of scope (not recalculated yet)"
    rollup_lines = [row[1] for row in book["Roll-up"].iter_rows(min_row=2, values_only=True)]
    assert len(rollup_lines) == 40 and "Scope 1 (Total)" in rollup_lines
    categories = {row[0]: row for row in book["Categories"].iter_rows(min_row=2, values_only=True)}
    assert categories["Purchased electricity"][3] == "Calculated" and categories["Process sources"][3] == "Not built yet"
    summary = dict(book["Summary"].iter_rows(min_row=2, values_only=True))
    # Categories not built or without evidence count as 0 (Claire, Q5): the total is complete and
    # the Roll-up sheet says which were counted as 0.
    assert not str(summary["Inventory total, location-based (t CO2e)"]).endswith("(partial)")
    inventory = next(row for row in book["Roll-up"].iter_rows(min_row=2, values_only=True)
                     if str(row[1]).startswith("Inventory total, location-based"))
    assert "Process sources: not built yet" in inventory[8]
    location = next(row for row in book["Data points"].iter_rows(values_only=True)
                    if row[1] == "Scope 2 (Total), location-based")
    assert round(location[4], 2) == round(1200 * (240.99 + 0.011 * 28 + 0.001 * 265) / 2204.62, 2)
    assert any("Table 6" in str(row[4]) for row in book["Working"].iter_rows(values_only=True))
    assert [row[0] for row in book["Evidence"].iter_rows(min_row=2, values_only=True)] == ["BILL-A.pdf"]

    act_as("org_member", ORG_B)
    with TestClient(app) as client:
        assert client.get("/v1/engagements/ENG-1/export").status_code == 404


def test_export_separates_documents_counted_from_documents_fully_reviewed(act_as, wired: FakeStore) -> None:
    import io

    from openpyxl import load_workbook

    # BILL-A is accepted; a scanned bill is read but its values still await review.
    wired.add_document("SCAN-1", "CT-S2-ELEC", [_elec(300, "Facility A", "Albany, NY")], org_id=str(ORG_A),
                       decision=None)
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        response = client.get("/v1/engagements/ENG-1/export")
    assert response.status_code == 200
    summary = dict(load_workbook(io.BytesIO(response.content))["Summary"].iter_rows(min_row=2, values_only=True))
    assert summary["Documents counted in the totals (on a calculation line)"] == 2
    assert summary["Documents counted in the totals and fully reviewed (nothing open)"] == 1


def _choose(store: FakeStore, gwp_set: str, horizon: str) -> None:
    from backend.app.services.methodology_gwp import choice_from_record

    store.gwp_choice = choice_from_record(  # type: ignore[attr-defined]
        {"decision": {"status": "accepted", "value": {"set": gwp_set, "horizon": horizon}}})


def _workpaper_basis(content: bytes) -> str:
    import io

    from openpyxl import load_workbook

    summary = dict(load_workbook(io.BytesIO(content))["Summary"].iter_rows(min_row=2, values_only=True))
    return str(summary["GWP basis"])


def test_results_and_workpaper_state_the_methodology_gwp_set(act_as, wired: FakeStore) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        default = client.get("/v1/engagements/ENG-1/recalculation").json()
        assert default["gwp_set"] == "AR5"
        assert default["gwp_label"] == "AR5 · 100-year (Methodology review)"
        assert _workpaper_basis(client.get("/v1/engagements/ENG-1/export").content) == default["gwp_label"]

        _choose(wired, "AR6", "100-year")  # the reviewer accepts AR6 in Methodology: the next read follows it
        chosen = client.get("/v1/engagements/ENG-1/recalculation").json()
        assert chosen["gwp_set"] == "AR6" and chosen["gwp_label"] == "AR6 · 100-year (Methodology review)"
        assert chosen["gwp_blocked"] is None
        assert chosen["rollup"]["gwp_set"] == "AR6"
        assert _workpaper_basis(client.get("/v1/engagements/ENG-1/export").content) == chosen["gwp_label"]
        location = chosen["categories"]["purchased_electricity_location_based"]["gwp"]
        assert location["CH4"]["value"] == 27.0 and location["N2O"]["value"] == 273


def test_an_unsupported_horizon_blocks_results_and_the_workpaper(act_as, wired: FakeStore) -> None:
    _choose(wired, "AR5", "500-year")
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        body = client.get("/v1/engagements/ENG-1/recalculation").json()
        assert body["gwp_label"] == "AR5 500-year — not supported for calculation"
        assert "not supported for calculation" in body["gwp_blocked"]
        assert body["categories"]["purchased_electricity_location_based"] is None  # nothing calculated
        export = client.get("/v1/engagements/ENG-1/export")
    assert export.status_code == 409 and "not supported for calculation" in export.json()["detail"]


def test_results_the_trace_and_the_workpaper_follow_the_consolidation_approach_confirmed_in_methodology(
        act_as, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """BE-11b / PRO-20: Facility A's row holds 25% under Equity Share, so its one electricity line, the category, the
    scope and the Excel summary all carry 25% of the 1,200 MWh bill (NYUP: 240.99 lb CO2, 0.011 CH4, 0.001 N2O per
    MWh). No entity is involved."""

    from backend.app.services import consolidation_basis

    monkeypatch.setitem(ENGAGEMENT, "settings", {**ENGAGEMENT["settings"], "facilities": [
        {"facilityId": "fac-a", "name": "Facility A", "address": "Albany, NY", "sharePct": 25}]})
    basis = consolidation_basis.basis_from_records({
        "consolidation_approach": {"decision": {"status": "accepted", "value": "Equity Share"}}})

    async def load_basis(db, engagement_id, settings=None):  # noqa: ANN001, ANN202
        return {**basis, "facility_shares": consolidation_basis.facility_shares(settings)}

    monkeypatch.setattr(recalculation_api.consolidation_basis, "load_basis", load_basis)
    full = 1200 * (240.99 + 0.011 * 28 + 0.001 * 265) / 2204.62  # t CO2e at 100%
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        body = client.get("/v1/engagements/ENG-1/recalculation").json()
        trace = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{body['calculation_lines'][0]['key']}/trace").json()
        export = client.get("/v1/engagements/ENG-1/export")
    line = body["calculation_lines"][0]
    assert line["consolidated_share_pct"] == 25.0
    assert line["consolidated_share_source"]["kind"] == "methodology"
    assert line["consolidated_share_source"]["basis"] == "facility_share"
    assert line["results"]["sum_co2e_t"] == pytest.approx(full, rel=1e-12)
    assert line["results"]["total_co2e_t"] == pytest.approx(full * 0.25, rel=1e-12)
    assert body["categories"]["purchased_electricity_location_based"]["total_co2e"] == pytest.approx(
        full * 0.25, rel=1e-12)
    assert body["scope_totals"]["scope2_location"]["total_co2e"] == pytest.approx(full * 0.25, rel=1e-12)
    assert body["share_basis"] == "share_adjusted" and body["consolidation_approach"] == "Equity Share"
    share = trace["trace"]["inputs"]["share"]["recomputed"]
    assert share["value"] == 25.0 and share["source"]["label"] == "Equity Share: the share entered for this facility"
    import io

    from openpyxl import load_workbook

    summary = dict(load_workbook(io.BytesIO(export.content))["Summary"].iter_rows(min_row=2, values_only=True))
    assert summary["Scope 2 location-based recalculated (t CO2e)"] == pytest.approx(full * 0.25, rel=1e-12)


def test_no_reporting_period_blocks_results_and_the_workpaper(act_as, wired: FakeStore, monkeypatch) -> None:
    """BE-15a: an old engagement with no period gets no totals, an open item, and no workpaper."""

    monkeypatch.setitem(ENGAGEMENT, "reporting_period_start", None)
    monkeypatch.setitem(ENGAGEMENT, "reporting_period_end", None)
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        response = client.get("/v1/engagements/ENG-1/recalculation")
        export = client.get("/v1/engagements/ENG-1/export")
    assert response.status_code == 200
    body = response.json()
    assert body["period_blocked"] and body["status"] == "reporting_period_missing"
    assert body["categories"]["purchased_electricity_location_based"] is None
    assert body["scope_totals"]["scope2_location"] is None
    assert any(n["kind"] == "reporting_period" for n in body["needs_input"])
    assert export.status_code == 409 and export.json()["detail"]["code"] == "reporting_period_required"


# --- DB-10: the parts of a split file follow their file into the totals -------------------------------------

def _total(client: TestClient) -> float:
    body = client.get("/v1/engagements/ENG-1/recalculation").json()
    return float(body["categories"]["purchased_electricity_location_based"]["total_co2e"])


def test_the_parts_of_a_withdrawn_or_superseded_file_do_not_count_and_come_back_with_it(
        act_as, wired: FakeStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.api import documents as documents_api

    wired.add_document("PART-1", "CT-S2-ELEC", [_elec(100, "Facility A", "Albany, NY")], org_id=str(ORG_A))  # of PARENT-1
    wired.add_document("PART-2", "CT-S2-ELEC", [_elec(100, "Facility A", "Albany, NY")], org_id=str(ORG_A))  # of PARENT-2
    items: list[dict] = []

    class Uploads:
        def list_documents(self, engagement_id: str) -> list[dict]:
            return [{"document_id": "PART-1", "parent_document_id": "PARENT-1"},
                    {"document_id": "PART-2", "parent_document_id": "PARENT-2"}]

    async def list_items(db, engagement_id, kind=None):  # noqa: ANN001, ANN202
        return items if kind == "document" else []

    monkeypatch.setattr(recalculation_api.workpaper_item_service, "list_items", list_items)
    monkeypatch.setattr(documents_api, "_upload_service", Uploads())
    act_as("org_member", ORG_A)

    def item(document_id: str, **payload: object) -> dict:
        return {"item_key": document_id, "payload": {"documentId": document_id, **payload}}

    with TestClient(app) as client:
        everything = _total(client)  # nothing set aside: BILL-A and both parts count (1,400 in all)
        items[:] = [item("PARENT-1", disposition="withdrawn")]
        assert _total(client) == pytest.approx(everything * 1300 / 1400, rel=1e-12)  # PART-1 is out
        items[:] = []  # reinstated: it counts again
        assert _total(client) == pytest.approx(everything, rel=1e-12)
        # a corrected bundle supersedes the first: only the corrected file's part counts
        items[:] = [item("PARENT-2", relationships=[{"kind": "supersedes", "otherDocumentId": "PARENT-1"}])]
        assert _total(client) == pytest.approx(everything * 1300 / 1400, rel=1e-12)
        # the corrected file is withdrawn: it replaces nothing, the first file's part counts and the second's does not
        items[:] = [item("PARENT-2", disposition="withdrawn",
                         relationships=[{"kind": "supersedes", "otherDocumentId": "PARENT-1"}])]
        assert _total(client) == pytest.approx(everything * 1300 / 1400, rel=1e-12)


@pytest.mark.methodology_gate  # the gate as production runs it: nothing accepted on Methodology review
def test_with_nothing_accepted_on_methodology_review_results_and_the_trace_show_no_recomputed_figure(
        act_as, wired: FakeStore) -> None:
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        body = client.get("/v1/engagements/ENG-1/recalculation").json()
        key = body["calculation_lines"][0]["key"]
        trace = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()["trace"]
        exported = client.get("/v1/engagements/ENG-1/export")
    assert body["methodology_gate"]["awaiting"] == ["gwp_set", "ef_source_s1", "ef_source_s2"]
    assert body["categories"]["purchased_electricity_location_based"] is None
    assert body["scope_totals"]["scope2_location"] is None
    assert all(c["total"] is None and c["reason"] == "methodology_not_accepted" for c in body["rollup"]["checks"])
    assert not any(t["includes_counted_as_zero"] for t in body["totals_counted_as_zero"].values())
    assert body["calculation_lines"][0]["results"]["total_co2e_t"] is None
    assert trace["result"]["recomputed"] is None
    assert all(i["recomputed"]["value"] is None for k, i in trace["inputs"].items() if k.startswith(("ef.", "gwp.")))
    assert exported.status_code == 200
    import io

    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(exported.content))
    outputs = list(book["Final outputs"].iter_rows(min_row=2, values_only=True))
    reason = "Awaiting Accept on Methodology review (GWP set or emission factor source)"
    texts = [str(c) for row in outputs for c in row if c is not None]
    assert any(reason in t for t in texts)  # the plain reason, never a bare code
    assert not any(t == "methodology_not_accepted" for t in texts)
    scope2 = next(row for row in outputs if row and any("Scope 2" in str(c) for c in row if c))
    assert not any(isinstance(c, (int, float)) and not isinstance(c, bool) and c != 0 for c in scope2[2:4])


def test_a_gwp_row_edited_but_not_accepted_shows_no_line_or_scope_total(
        act_as, wired: FakeStore, monkeypatch) -> None:
    """Claire's Q2: a stored GWP row a reviewer edited but did not accept is not accepted; nothing is worked on AR5.
    (Review of #615: the test fixture once opened the gate for it.)"""

    edited = {"item_key": "gwp", "payload": {"field_id": "gwp", "history": [], "decision": {
        "status": "edited", "value": {"set": "AR6", "horizon": "100-year"}}}}

    async def list_items(db, engagement_id, kind=None):  # noqa: ANN001, ANN202
        return [edited] if kind == "methodology" else []

    monkeypatch.setattr(recalculation_api.workpaper_item_service, "list_items", list_items)
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        body = client.get("/v1/engagements/ENG-1/recalculation").json()
    assert body["gwp_source"] == "none" and body["methodology_gate"]["gwp_set_accepted"] is False
    assert body["calculation_lines"][0]["results"]["total_co2e_t"] is None
    assert body["scope_totals"]["scope2_location"] is None


def test_an_emission_factor_row_typed_but_not_accepted_shows_no_figure_of_its_scope(
        act_as, wired: FakeStore, monkeypatch) -> None:
    """Claire's Q2: a stored Scope 2 factor row nobody accepted is not accepted; nothing is worked on Hub 2025.
    (Re-review of #615: the test fixture once opened the gate for it.)"""

    typed = {"item_key": "factor:scope2:row1", "payload": {"history": [], "decision": {
        "status": "edited", "value": {"database": "EPA GHG Emission Factors Hub", "edition": "2025"}}}}

    async def list_items(db, engagement_id, kind=None):  # noqa: ANN001, ANN202
        return [typed] if kind == "methodology" else []

    monkeypatch.setattr(recalculation_api.workpaper_item_service, "list_items", list_items)
    act_as("org_member", ORG_A)
    with TestClient(app) as client:
        body = client.get("/v1/engagements/ENG-1/recalculation").json()
    assert body["methodology_gate"]["ef_source_accepted"]["s2"] is False
    assert body["calculation_lines"][0]["results"]["total_co2e_t"] is None
    assert body["categories"]["purchased_electricity_location_based"] is None
    assert body["scope_totals"]["scope2_location"] is None
