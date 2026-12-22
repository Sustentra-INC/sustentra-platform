"""MVP-441: the adversarial documents of the 9 Dec reviews (#587 fuel statements, #588 utility bills / facility placement,
#589 packaging), run through the real reading pipeline with AI and Textract off, so the failures those reviews found
cannot be merged again.

Three kinds of case, all listed in ``fixtures/attack_9dec/manifest.json`` (see the README next to it):

* ``documents``: a file read end to end (parse, classify, rule reader, "Accept all", facility placement over the
  manifest's Setup facilities). Per document: no record on a wrong facility, no wrong category, no extra or
  double-counted record, and a held document produces no counted record.
* ``text_probes``: a piece of bill text handed straight to the electricity or gas reader.
* ``placement_probes``: a name / address / account number placed on a set of Setup facilities.

The expectation is the CORRECT behaviour. Where staging is still wrong the manifest says so (``known_gap``) and the test
is ``xfail(strict=True)`` with that id, like ``test_halvorsen_e2e``: when someone fixes the gap the test XPASSes and fails,
and the fix removes the ``known_gap`` entry. Never loosen an expectation to make a change pass.

No database, no network, no AI: it runs in the normal backend-tests shard in a few seconds.
"""

from __future__ import annotations

import json
import mimetypes
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.services import electricity_extractor as elec
from backend.app.services import stationary_combustion_extractor as gas
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.review_bulk_service import plan_accept_all
from backend.app.services.reviewed_evidence import place_on_facility
from backend.tools.accuracy.runner import build_service

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "attack_9dec"
MANIFEST: dict[str, Any] = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))

CATEGORY_OF_TYPE = {
    "CT-S1-MOBFUEL": "mobile_combustion",
    "CT-S1-FUELQTY": "stationary_combustion",
    "CT-S2-ELEC": "purchased_electricity",
    "CT-S1-REFRSVC": "fugitive_refrigerant",
}
KIND_OF_TYPE = {"CT-S1-MOBFUEL": "mobile", "CT-S1-FUELQTY": "stationary", "CT-S2-ELEC": "electricity", "CT-S2-THERMAL": "thermal"}
ORG = "org-attack"


class _Store:
    """The three seams the recalculation service reads: one document, its extraction result, its review decisions."""

    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []
        self.results: dict[str, list[dict[str, Any]]] = {}
        self.reviews: dict[str, list[dict[str, Any]]] = {}

    def list_documents(self, engagement_id: str) -> list[dict[str, Any]]:
        return list(self.documents)

    def list_extraction_results_by_document(self, document_id: str) -> list[dict[str, Any]]:
        return self.results.get(document_id, [])

    def list_by_document(self, document_id: str) -> list[dict[str, Any]]:
        return self.reviews.get(document_id, [])

    def latest_runs_by_document(self, engagement_id: str) -> dict[str, Any]:
        return {}

    def latest_run_for_document(self, document: dict[str, Any]) -> dict[str, Any] | None:
        return None


def _facilities() -> list[dict[str, Any]]:
    return [{"facilityId": f["id"], "name": f["name"], "address": f["address"],
             "accountNumbers": list(f.get("accounts") or []), "meterNumbers": []}
            for f in MANIFEST["engagement"]["facilities"]]


def read_document(service: Any, org_id: str | None, path: Path) -> dict[str, Any]:
    """What the product does with one uploaded file: the pipeline, then "Accept all" (flagged values included, the most a
    reviewer can accept), then the Setup facility each record lands on. Returns the document's type and its COUNTED records
    (a record with a quantity); a typed document whose quantity was not found has none."""

    name = path.name
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    document_id, evidence_id, label = f"doc::{name}", f"ev::{name}", "attack-9dec"
    out = service.process_local_document(local_file_path=str(path), engagement_id=label, evidence_id=evidence_id,
                                         document_id=document_id, file_name=name, mime_type=mime,
                                         persist_run=False, org_id=org_id)
    run = out["pipeline_run"]
    type_id = run.get("canonical_type_id")
    result: dict[str, Any] = {"type_id": type_id, "halt": (run.get("halt_reason") or {}).get("code"), "records": []}
    extraction = out.get("extraction_result")
    if not extraction or not type_id:
        return result
    item_result = {"document_id": document_id, "org_id": ORG, "canonical_type_id": type_id, "items": extraction["items"]}
    store = _Store()
    store.documents.append({"document_id": document_id, "engagement_id": label, "org_id": ORG, "file_name": name,
                            "evidence_id": evidence_id})
    store.results[document_id] = [item_result]
    plan = plan_accept_all([item_result], [], include_flagged=True, document_id=document_id, evidence_id=evidence_id)
    store.reviews[document_id] = [
        {"candidate_id": c["candidate_id"], "decision": "accepted", "org_id": ORG, "document_id": document_id,
         "field_name": c["field_name"], "candidate_snapshot": c, "reviewed_value": c["normalized_value"],
         "reviewed_unit": c["unit"]} for c in plan.accept]
    recalculation = EngagementRecalculationService(store, store, store)
    facilities, company = _facilities(), MANIFEST["engagement"]["company"]
    for record in recalculation.reviewed_records(label, lambda _doc: True):
        quantity = record.best("activity_quantity")
        if quantity is None:
            continue
        placement = place_on_facility(facilities, {}, record.document_id, record, company)
        field = record.fields.get("activity_quantity")
        result["records"].append({
            "category": CATEGORY_OF_TYPE.get(record.canonical_type_id, record.canonical_type_id),
            "qty": float(quantity), "unit": field.unit if field else None,
            "facility": placement.facility.get("name") if placement.facility else None,
            "chose": bool(placement.ambiguous or placement.conflict or placement.note)})
    result["records"].sort(key=lambda r: (r["qty"], str(r["unit"])))
    return result


@pytest.fixture(scope="module")
def reader() -> Iterator[tuple[Any, str | None]]:
    mp = pytest.MonkeyPatch()
    mp.setenv("TEXTRACT_ENABLED", "false")
    mp.setenv("AI_SUGGESTIONS_ENABLED", "false")
    try:
        yield build_service()
    finally:
        mp.undo()


def _param(case: dict[str, Any]) -> Any:
    gap = case.get("known_gap")
    marks = [pytest.mark.xfail(strict=True, reason=f"{gap['id']}: {gap['reason']}")] if gap else []
    return pytest.param(case, id=case["id"], marks=marks)


def _same_quantity(a: float, b: float) -> bool:
    return abs(a - b) <= max(1e-6, 1e-4 * abs(b))


def problems_with(case: dict[str, Any], got: dict[str, Any]) -> list[str]:
    """Everything wrong with what a document produced, against what it should produce."""

    expect = case["expect"]
    kind = expect["type"]
    records = got["records"]
    wrong: list[str] = []
    if kind == "held":
        if records:
            wrong.append(f"a held document produced counted records: {[(r['qty'], r['unit'], r['category']) for r in records]}")
        if got["type_id"] == "CT-S1-MOBFUEL" and "CT-S1-MOBFUEL" not in case.get("held_typed_ok", []):
            wrong.append("a held document was typed as fleet fuel (a wrong category is worse than a halt)")
        return wrong
    if not records:
        # a hold is never wrong (a missed read is the scorer gate's business); unless the review says this one must be read
        return ["not read: nothing counted, the review says it must be read"] if case.get("must_read") else []
    if KIND_OF_TYPE.get(got["type_id"] or "") != kind:
        wrong.append(f"type {got['type_id']}, expected {kind}")
    want = sorted(expect["quantities"], key=lambda q: (q["qty"], str(q["unit"])))
    if len(records) != len(want):
        wrong.append(f"{len(records)} counted records, expected {len(want)} (extra or missing): {[(r['qty'], r['unit']) for r in records]}")
    else:
        for record, quantity in zip(records, want, strict=True):
            if not _same_quantity(record["qty"], quantity["qty"]) or record["unit"] != quantity["unit"]:
                wrong.append(f"quantity {record['qty']} {record['unit']}, expected {quantity['qty']} {quantity['unit']}")
    for record in records:
        if record["category"] != expect["category"]:
            wrong.append(f"wrong category {record['category']}, expected {expect['category']}")
        wanted = None if expect["facility"] in ("unplaced", "choose") else expect["facility"]
        if record["facility"] != wanted:
            wrong.append(f"record {record['qty']} placed on {record['facility']!r}, expected {wanted!r}")
        if expect["facility"] == "choose" and not record["chose"]:
            wrong.append("expected a placement that asks a person to choose; got no flag")
    return wrong


DOCUMENTS = [_param(c) for c in MANIFEST["documents"]]


@pytest.mark.parametrize("case", DOCUMENTS)
def test_document(case: dict[str, Any], reader: tuple[Any, str | None]) -> None:
    service, org_id = reader
    path = FIXTURES / case["path"]
    assert path.is_file(), f"fixture missing: {case['path']}"
    got = read_document(service, org_id, path)
    assert not problems_with(case, got), f"{case['id']} (found by {case['found_by']}): {problems_with(case, got)}"


# ------------------------------------------------------------------------------------------------ text probes
_TARGETS = ExtractionTargetService()


def read_text(kind: str, text: str) -> list[dict[str, Any]]:
    """Bill text straight into the electricity ("e") or gas ("g") reader: its records, each with a quantity."""

    extractor, type_id = ((elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID) if kind == "e"
                          else (gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID))
    parsed = {"document_id": "D", "pages": [{"page_number": 1, "text": text}],
              "text_blocks": [{"block_id": "b1", "page_number": 1, "text": text, "confidence": None,
                               "bounding_box": None, "source_reference_id": None}],
              "tables": [], "key_value_pairs": [], "source_references": []}
    outcome = extractor.extract(parsed, _TARGETS.get_targets_for_canonical_type(type_id), "EV")
    by_record: dict[Any, dict[str, Any]] = {}
    for c in outcome.candidates:
        by_record.setdefault(c["record_index"], {})[c["field_name"]] = c
    out = []
    for fields in by_record.values():
        q = fields.get("activity_quantity")
        value = (q or {}).get("normalized_value")
        if value is None:
            continue
        out.append({"qty": float(value), "unit": (q or {}).get("unit"),
                    "start": (fields.get("service_period_start") or {}).get("normalized_value"),
                    "end": (fields.get("service_period_end") or {}).get("normalized_value")})
    out.sort(key=lambda r: (r["qty"], str(r["start"])))
    return out


def probe_problems(case: dict[str, Any], got: list[dict[str, Any]]) -> list[str]:
    expect = case["expect"]
    if "total" in expect:  # how a bill splits into records is open; what it adds up to is not (and never twice)
        if not got:
            return []
        total = sum(r["qty"] for r in got)
        return [] if _same_quantity(total, expect["total"]) else [f"records add up to {total}, expected {expect['total']}: {[r['qty'] for r in got]}"]
    want = sorted(expect["records"], key=lambda r: (r["qty"], str(r.get("start"))))
    if not got and want and not case.get("must_read"):
        return []  # held: never wrong
    if len(got) != len(want):
        return [f"{len(got)} records, expected {len(want)}: {[(r['qty'], r['unit'], r['start'], r['end']) for r in got]}"]
    wrong = []
    for record, wanted in zip(got, want, strict=True):
        if not _same_quantity(record["qty"], wanted["qty"]):
            wrong.append(f"quantity {record['qty']}, expected {wanted['qty']}")
        for part in ("start", "end"):
            if part in wanted and record[part] != wanted[part]:
                wrong.append(f"{part} {record[part]}, expected {wanted[part]}")
    return wrong


@pytest.mark.parametrize("case", [_param(c) for c in MANIFEST["text_probes"]])
def test_text_probe(case: dict[str, Any]) -> None:
    got = read_text(case["reader"], case["text"])
    assert not probe_problems(case, got), f"{case['id']} (found by {case['found_by']}): {probe_problems(case, got)}"


# ------------------------------------------------------------------------------------------------ placement probes
def place(case: dict[str, Any]) -> str | None:
    facilities = [{"facilityId": f["id"], "name": f["name"], "address": f["address"],
                   **({"accountNumbers": [f["account"]]} if f.get("account") else {})} for f in case["facilities"]]
    values = {"facility_name": case.get("name"), "service_address": case.get("address"), "account_number": case.get("account")}
    record = SimpleNamespace(for_placement=lambda key: values.get(key))
    placement = place_on_facility(facilities, {}, "D", record, case["company"])  # type: ignore[arg-type]
    return str(placement.facility["facilityId"]) if placement.facility else None


@pytest.mark.parametrize("case", [_param(c) for c in MANIFEST["placement_probes"]])
def test_placement_probe(case: dict[str, Any]) -> None:
    got = place(case)
    want = case["expect"]  # a facility id, or null: left for a person to choose (leaving it for a person is never wrong)
    assert got is None or got == want, f"{case['id']} (found by {case['found_by']}): placed on {got!r}, expected {want!r}"


def test_manifest_is_complete() -> None:
    """Every fixture file is listed once, every listed file exists, ids are unique, and every gap has an id and a reason."""

    listed = [c["path"] for c in MANIFEST["documents"]]
    on_disk = sorted(str(p.relative_to(FIXTURES)) for p in (FIXTURES / "docs").rglob("*") if p.is_file())
    assert sorted(listed) == on_disk
    ids = [c["id"] for kind in ("documents", "text_probes", "placement_probes") for c in MANIFEST[kind]]
    assert len(ids) == len(set(ids))
    for kind in ("documents", "text_probes", "placement_probes"):
        for c in MANIFEST[kind]:
            assert c["found_by"]
            if c.get("known_gap"):
                assert c["known_gap"]["id"] and c["known_gap"]["reason"]
