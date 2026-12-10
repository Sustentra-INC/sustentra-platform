"""The workpaper's Summary counts, each with a hand-checked value on a small fictional engagement."""

from __future__ import annotations

import io
from typing import Any

from openpyxl import load_workbook

from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _elec, _engagement, _gas, _own, _service


def _book(store: FakeStore, items: list[dict[str, Any]], decisions: dict[str, Any]) -> Any:
    service = _service(store)
    result = service.recalculate(_engagement(), _own, decisions)
    register = service.evidence_register("ENG-1", _own)
    book = load_workbook(io.BytesIO(build_workbook(engagement={"name": "E", "settings": {}}, recalculation=result,
                                                   register=register, items=items, exported_by="x")))
    return book


def _summary(store: FakeStore, items: list[dict[str, Any]], decisions: dict[str, Any]) -> dict[str, Any]:
    return dict(_book(store, items, decisions)["Summary"].iter_rows(min_row=2, values_only=True))


def test_summary_counts_are_labelled_and_match_the_documents() -> None:
    store = FakeStore()
    store.add_document("ELEC-OK", "CT-S2-ELEC", [_elec(100, "Plant 1", "Albany, NY")])   # 7 values, accepted
    store.add_document("GAS-OK", "CT-S1-FUELQTY", [_gas(1000)])                          # 6 values, accepted
    store.add_document("GAS-NEW", "CT-S1-FUELQTY", [_gas(2000)], decision=None)          # 6 values, not reviewed
    store.add_document("GAS-NO", "CT-S1-FUELQTY", [_gas(3000)], decision="rejected")     # 6 values, rejected
    store.add_document("GAS-GONE", "CT-S1-FUELQTY", [_gas(4000)])                        # 6 values, accepted, withdrawn
    store.add_document("SCAN", "CT-S1-FUELQTY", [])                                     # read stopped: OCR needed
    store.runs = {"SCAN": {"status": "partial", "halt_reason": {"code": "ocr_required", "message": ""}}}  # type: ignore[attr-defined]
    decisions = {"GAS-GONE": {"documentId": "GAS-GONE", "disposition": "withdrawn"}}
    items = [{"kind": "document", "item_key": "GAS-GONE", "payload": decisions["GAS-GONE"]}]

    summary = _summary(store, items, decisions)

    assert summary["Documents uploaded"] == 6
    assert summary["Documents with values extracted (latest read)"] == 5  # all but SCAN
    assert summary["Documents halted: read stopped with nothing to review (see Evidence)"] == 1
    assert summary["Documents set aside (withdrawn, duplicate, exact copy or replaced)"] == 1
    # ELEC-OK, GAS-OK and GAS-NEW feed the totals (a pending one is counted, not yet fully reviewed); the rejected
    # one has no accepted value and the withdrawn one is set aside
    assert summary["Documents counted in the totals (on a calculation line)"] == 3
    assert summary["Documents counted in the totals and fully reviewed (nothing open)"] == 2
    assert summary["Values extracted (latest read, not counting suggestions)"] == 7 + 6 * 4
    assert summary["Values accepted or corrected by a reviewer"] == 7 + 6 + 6
    assert summary["Values rejected by a reviewer"] == 6
    assert summary["Values not reviewed yet"] == 6
    assert summary["Values marked as needing more evidence"] == 0
    assert "Documents read" not in summary


def test_values_the_ai_suggested_are_counted_apart_and_the_summary_matches_the_evidence_sheet() -> None:
    store = FakeStore()
    store.add_document("GAS-OK", "CT-S1-FUELQTY", [_gas(1000)])                  # 6 values, accepted
    store.add_document("GAS-AI", "CT-S1-FUELQTY", [_gas(2000)], decision=None)   # 6 values, 2 suggested by the AI
    for item in store.results["GAS-AI"][0]["items"][:2]:
        item["validation_flags"] = ["ai_suggested"]

    book = _book(store, [], {})
    summary = dict(book["Summary"].iter_rows(min_row=2, values_only=True))
    evidence = [r for r in book["Evidence"].iter_rows(min_row=2, values_only=True)]
    assert summary["Values extracted (latest read, not counting suggestions)"] == 6 + 4
    assert summary["Values suggested by Sustentra's AI (not reviewed)"] == 2
    assert summary["Values not reviewed yet"] == 4  # the suggestions are not in it
    assert summary["Values accepted or corrected by a reviewer"] == 6
    assert sum(r[4] for r in evidence) == 10  # the Evidence sheet's "Values extracted" column
    assert sum(r[5] for r in evidence) == 2   # and its suggested column


def test_a_reviewed_ai_suggestion_is_in_its_decision_bucket_not_in_the_suggested_row() -> None:
    store = FakeStore()
    store.add_document("GAS-AI", "CT-S1-FUELQTY", [_gas(2000)], decision=None)   # 6 values
    for item in store.results["GAS-AI"][0]["items"][:3]:                          # 3 suggested by the AI
        item["validation_flags"] = ["ai_suggested"]
    first, second = store.results["GAS-AI"][0]["items"][:2]
    for item, decision in ((first, "accepted"), (second, "rejected")):             # two of them then reviewed
        store.reviews["GAS-AI"].append({
            "candidate_id": item["candidate_id"], "decision": decision, "org_id": store.documents[0]["org_id"], "document_id": "GAS-AI",
            "field_name": item["field_name"], "candidate_snapshot": {k: v for k, v in item.items() if k != "record_index"},
            "reviewed_value": item["normalized_value"] if decision == "accepted" else None,
            "reviewed_unit": item["unit"] if decision == "accepted" else None})

    summary = _summary(store, [], {})
    assert summary["Values extracted (latest read, not counting suggestions)"] == 3
    assert summary["Values suggested by Sustentra's AI (not reviewed)"] == 1   # only the third
    assert summary["Values accepted or corrected by a reviewer"] == 1
    assert summary["Values rejected by a reviewer"] == 1
    assert summary["Values not reviewed yet"] == 3                              # the other three, not the suggestion


def test_boundary_approach_is_the_one_accepted_on_methodology_review_not_the_one_typed_in_setup() -> None:
    store = FakeStore()
    store.add_document("GAS-OK", "CT-S1-FUELQTY", [_gas(1000)])
    service = _service(store)
    register = service.evidence_register("ENG-1", _own)

    def approach(accepted: str | None, setup: str | None) -> Any:
        engagement = _engagement()
        engagement["settings"] = {**engagement["settings"], "boundaryApproach": setup}
        if accepted:
            engagement["methodology_consolidation"] = {"approach": accepted, "entities": []}
        result = service.recalculate(engagement, _own, {})
        book = load_workbook(io.BytesIO(build_workbook(
            engagement={"name": "E", "settings": engagement["settings"]}, recalculation=result, register=register,
            items=[], exported_by="x")))
        return dict(book["Summary"].iter_rows(min_row=2, values_only=True))["Boundary approach"]

    assert approach("Financial Control", "Equity Share") == "Financial Control"
    assert approach(None, "Equity Share") == "Not accepted yet"  # Setup's answer is not printed
    assert approach(None, None) == "Not accepted yet"
