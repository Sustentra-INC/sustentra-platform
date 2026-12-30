# ruff: noqa: F811
"""Through the real app on Postgres: a bill whose quantity the reviewer types as 0 and accepts counts 0, and the other
site's electricity on the same Company-wide line stays counted.

eGRID NYUP 240.99, 0.011 and 0.001 lb per MWh; AR5 CH4 28, N2O 265."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import recalculation as recalculation_api
from backend.tests.added_values_support import EVIDENCE, extraction_result, item
from backend.tests.db.test_document_record_db import seeded, store, url  # noqa: F401
from backend.tests.db.test_engagements import BASE, ORG_A, call, pytestmark  # noqa: F401
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _service

KC_100_MWH = 100 * (240.99 + 0.011 * 28 + 0.001 * 265) / 2204.62
SITES = [{"facilityId": "F1", "name": "Kent Cannery", "gridRegion": "NYUP"},
         {"facilityId": "F2", "name": "Tacoma Yard", "gridRegion": "RFCE"}]


def add_bill(store: FakeStore, engagement_id: str, document_id: str, evidence_id: str, site: str, mwh: int) -> None:
    def one(name: str, value: Any, unit: str | None = None) -> dict[str, Any]:
        return item(name, value, unit, document_id=document_id, evidence_id=evidence_id)

    items = [one("energy_type", "electricity"), one("activity_quantity", mwh, "MWh"), one("activity_unit", "MWh"),
             one("service_period_start", "2025-01-01"), one("service_period_end", "2025-12-31"),
             one("facility_name", site)]
    store.documents.append({"document_id": document_id, "engagement_id": engagement_id, "org_id": str(ORG_A),
                            "evidence_id": evidence_id, "file_name": f"{document_id}.pdf", "mime_type": "application/pdf",
                            "processing_status": "completed"})
    store.results[document_id] = [extraction_result(items, str(ORG_A), canonical_type_id="CT-S2-ELEC",
                                                    document_id=document_id, evidence_id=evidence_id)]
    store.reviews[document_id] = []


def test_a_bill_typed_as_0_and_accepted_leaves_the_other_site_counted(store: FakeStore,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    created = call("POST", BASE, "a_member", {"name": "FY2025", "reporting_period_start": "2025-01-01",
                                              "reporting_period_end": "2025-12-31", "settings": {"facilities": SITES}})
    assert created.status_code == 201, created.text
    engagement_id = created.json()["id"]
    monkeypatch.setattr(recalculation_api, "_service", lambda: _service(store))
    add_bill(store, engagement_id, "DOC-KENT", EVIDENCE, "Kent Cannery", 100)
    add_bill(store, engagement_id, "DOC-TACOMA", f"{EVIDENCE}-2", "Tacoma Yard", 900)
    for document_id in ("DOC-KENT", "DOC-TACOMA"):
        page = call("GET", url(engagement_id, document_id=document_id), "a_member").json()
        record = page["record"]
        if document_id == "DOC-TACOMA":
            record["quantity"] = {**record["quantity"], "number": 0}
        saved = call("PUT", url(engagement_id, document_id=document_id), "a_member",
                     {**record, "version": page["version"]})
        assert saved.status_code == 200, saved.text
        accepted = call("POST", url(engagement_id, "/accept", document_id=document_id), "a_member",
                        {"version": saved.json()["version"]})
        assert accepted.status_code == 200, accepted.text

    answer = call("GET", f"{BASE}/{engagement_id}/recalculation", "a_member")
    assert answer.status_code == 200, answer.text
    response = answer.json()
    (company,) = response["calculation_lines"]
    assert company["label"] == "Company-wide"
    assert [r["counted_quantity"] for r in company["step1"]["rows"]] == [100, 0]
    assert company["results"]["total_co2e_t"] == pytest.approx(KC_100_MWH, rel=1e-12)
    for scope in ("scope2_location", "scope2_market"):
        assert response["scope_totals"][scope]["total_co2e"] == pytest.approx(KC_100_MWH, rel=1e-12)
    assert [i for i in response["needs_input"] if i["kind"] == "negative_activity_total"] == []
