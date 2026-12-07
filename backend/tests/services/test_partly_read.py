"""C-1: a document Sustentra's AI read only in part. The one definition (``services/partly_read``), how a "reviewed as
is" is bound to the read it was made for, and the proof that marking totals ``incomplete`` changes no number: the
existing recalculation fixtures give the same answer, key for key, with every document read in part (the added
``incomplete`` fields and ``partly_read_documents`` aside)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import partly_read
from backend.app.services.document_parts import LIMIT_REASON, read_in_part, reading
from backend.tests.services.test_engagement_recalculation_service import (
    FakeStore,
    _elec,
    _engagement,
    _gas,
    _mobile_store,
    _own,
    _service,
    _workbook_example_store,
)

CUT = read_in_part("pages 12-40", LIMIT_REASON)


def run(run_id: str = "RUN-1", *warnings: str) -> dict[str, Any]:
    return {"pipeline_run_id": run_id, "status": "partial", "warnings": list(warnings)}


# --- the definition --------------------------------------------------------------------------------------
@pytest.mark.parametrize("warning", [
    CUT,                                                      # an AI read that stopped (limit, key, passes, time, line cut)
    "pages_unread: Pages 4-6 were not read.",                 # pages the parser or the OCR page cap left
    "scan_cap_reached: Not read: this month's AI and scan limit is reached. It can be read later.",
    "ai_pages_skipped: pages 3-5",                            # words older runs saved
    "ai_time_budget: the time for one read ran out",
])
def test_every_ending_that_leaves_part_of_a_document_unread_is_partly_read(warning: str) -> None:
    assert partly_read.is_partly_read(run("R", warning))
    assert partly_read.reasons_of(run("R", warning))[0]  # a plain sentence, the code removed
    assert not partly_read.reasons_of(run("R", warning))[0].startswith(("ai_read_in_part", "pages_unread"))


def test_a_read_that_is_still_going_or_read_whole_or_unreadable_is_not_partly_read() -> None:
    assert not partly_read.is_partly_read(run("R", reading("pages 9-12")))            # still reading: not an ending
    assert not partly_read.is_partly_read(run("R", "No values were read from this document as X."))
    assert not partly_read.is_partly_read(run("R"))
    assert not partly_read.is_partly_read(None)
    assert not partly_read.is_partly_read({"warnings": "ai_read_in_part: not a list"})
    assert not partly_read.is_partly_read({"warnings": None})


def test_the_sentence_says_what_was_not_read_and_never_names_the_vendor() -> None:
    (sentence,) = partly_read.reasons_of(run("R", CUT))
    assert sentence == "Read in part: pages 12-40 not read because this month's limit on Sustentra's AI and scans is reached."
    assert "Claude" not in sentence


# --- resolved by "reviewed as is", for that read only ------------------------------------------------------------
def test_a_reviewed_as_is_belongs_to_the_read_it_was_made_for() -> None:
    mark = {"pipeline_run_id": "RUN-1", "by": "ann@example.com", "at": "2026-12-06T10:00:00+00:00", "note": "cover pages"}
    decision = {partly_read.DECISION_KEY: mark}
    assert partly_read.resolution_of(run("RUN-1", CUT), decision) == {
        "by": "ann@example.com", "at": "2026-12-06T10:00:00+00:00", "note": "cover pages"}
    assert partly_read.blocks(run("RUN-1", CUT), decision) is False
    # a re-read that stops again is a new read: it needs its own decision
    assert partly_read.resolution_of(run("RUN-2", CUT), decision) is None
    assert partly_read.blocks(run("RUN-2", CUT), decision) is True
    # nothing recorded, or a mark with no run: not resolved
    assert partly_read.blocks(run("RUN-1", CUT), {}) is True
    assert partly_read.blocks(run("RUN-1", CUT), {partly_read.DECISION_KEY: {"by": "x"}}) is True
    assert partly_read.blocks(run("RUN-1", CUT), None) is True


def test_a_full_re_read_resolves_it_because_the_latest_read_no_longer_stops() -> None:
    assert partly_read.blocks(run("RUN-1", CUT), None)
    assert not partly_read.blocks(run("RUN-2"), None)


def test_unresolved_lists_each_open_document_and_leaves_out_resolved_set_aside_and_split_parents() -> None:
    docs = [{"document_id": "A", "file_name": "b-bill.pdf"}, {"document_id": "B", "file_name": "a-bill.pdf"},
            {"document_id": "C", "file_name": "c.pdf"}, {"document_id": "D", "file_name": "d.pdf"},
            {"document_id": "P", "file_name": "bundle.pdf"},
            {"document_id": "P1", "file_name": "bundle part 1.pdf", "parent_document_id": "P"},
            {"document_id": "E", "file_name": "whole.pdf"}]
    runs = {"A": run("RA", CUT), "B": run("RB", CUT), "C": run("RC", CUT), "D": run("RD", CUT), "P": run("RP", CUT),
            "P1": run("RP1"), "E": run("RE")}
    decisions = {"C": {partly_read.DECISION_KEY: {"pipeline_run_id": "RC", "by": "x", "at": "t", "note": "n"}}}
    found = partly_read.unresolved(docs, runs, decisions, {"D": "withdrawn"})
    assert [d["document_id"] for d in found] == ["B", "A"]            # by file name; C resolved, D withdrawn, P split
    assert found[0] == {"document_id": "B", "file_name": "a-bill.pdf",
                        "reason": "Read in part: pages 12-40 not read because this month's limit on Sustentra's AI and scans is reached."}


# --- no number changes: the existing recalculation fixtures -------------------------------------------------------
ADDED = ("incomplete", "incomplete_documents", "partly_read_documents")


def strip(value: Any) -> Any:
    """The answer without what C-1 adds."""

    if isinstance(value, dict):
        return {k: strip(v) for k, v in value.items() if k not in ADDED}
    if isinstance(value, list):
        return [strip(v) for v in value]
    return value


def electricity() -> tuple[FakeStore, dict]:
    settings = {"recalculation": {
        "grid_regions": {"Facility A": "NYUP", "Facility B": "RFCE"},
        "certificates": [{"label": "REC retirement report 1", "mwh": 400}, {"label": "REC retirement report 2", "mwh": 200}],
        "reported": {"scope2_location_total": 348.14, "scope2_market_total": 243.70}}}
    return _workbook_example_store(), _engagement(**settings)


def mobile() -> tuple[FakeStore, dict]:
    groups = [{"fuel": "Diesel Fuel", "vehicle_type": "Medium- and Heavy-Duty Vehicles", "factor_fuel_type": "Diesel",
               "on_road": True, "model_year": 2018, "distance": 10000, "distance_unit": "mi", "label": "4 heavy trucks"},
              {"fuel": "Diesel Fuel", "vehicle_type": "Industrial/Commercial Equipment", "factor_fuel_type": "Diesel",
               "on_road": False, "fuel_quantity": 200, "fuel_unit": "gal", "label": "3 forklifts"}]
    return _mobile_store(), _engagement(recalculation={"vehicle_groups": groups})


def stationary_and_electricity() -> tuple[FakeStore, dict]:
    store = FakeStore()
    store.add_document("GAS-1", "CT-S1-FUELQTY", [_gas(1000)])
    store.add_document("GAS-2", "CT-S1-FUELQTY", [_gas(500, start="2025-02-01", end="2025-02-28")])
    store.add_document("GAS-PENDING", "CT-S1-FUELQTY", [_gas(5000)], decision=None)   # never reaches a number
    store.add_document("ELEC-1", "CT-S2-ELEC", [_elec(1200, "Facility A", "Albany, NY")])
    return store, _engagement(recalculation={"grid_regions": {"Facility A": "NYUP"}})


SCENARIOS = {"electricity": electricity, "mobile": mobile, "stationary_and_electricity": stationary_and_electricity}


def partly(store: FakeStore, documents: set[str] | None = None) -> None:
    store.runs = {d["document_id"]: run(f"RUN-{d['document_id']}", CUT) for d in store.documents
                  if documents is None or d["document_id"] in documents}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_reading_documents_in_part_changes_no_number_in_any_existing_fixture(name: str) -> None:
    store, engagement = SCENARIOS[name]()
    baseline = _service(store).recalculate(engagement, _own)
    assert baseline["partly_read_documents"] == []
    assert not [k for k in _marked(baseline)]
    partly(store)
    marked = _service(store).recalculate(engagement, _own)
    assert marked["partly_read_documents"], "the documents are listed"
    assert _marked(marked), "and the totals that hold their accepted values say incomplete"
    assert strip(marked) == strip(baseline)    # every number, status, flag and order as it was


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_a_person_accepting_the_read_as_is_leaves_the_answer_exactly_as_before(name: str) -> None:
    store, engagement = SCENARIOS[name]()
    baseline = _service(store).recalculate(engagement, _own)
    partly(store)
    decisions = {d["document_id"]: {partly_read.DECISION_KEY: {
        "pipeline_run_id": f"RUN-{d['document_id']}", "by": "ann@example.com", "at": "t", "note": "fine"}}
        for d in store.documents}
    resolved = _service(store).recalculate(engagement, _own, decisions)
    assert resolved == baseline            # nothing is marked either: not even the additive fields differ


def _marked(value: Any, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        if value.get("incomplete") is True:
            found.append(path)
        for key, item in value.items():
            found += _marked(item, f"{path}/{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found += _marked(item, f"{path}[{index}]")
    return found


def test_only_the_categories_that_count_a_partly_read_document_are_marked_hand_worked() -> None:
    store, engagement = stationary_and_electricity()
    partly(store, {"GAS-1", "GAS-PENDING"})
    result = _service(store).recalculate(engagement, _own)
    # 1,000 + 500 MMBtu of natural gas at 53.06 kg CO2 / MMBtu: 79.59 t; the pending bill (5,000) counts nothing
    stationary = result["categories"]["stationary_combustion"]
    assert stationary["lines"][0]["mass_t"]["CO2"] == pytest.approx(1500 * 53.06 / 1000, rel=1e-12)
    # GAS-1 has accepted values that count: stationary is incomplete, named by its file. GAS-PENDING has none accepted.
    assert result["rollup"]["categories"]["stationary_combustion"]["incomplete_documents"] == ["GAS-1.pdf"]
    assert result["scope_totals"]["scope1"]["incomplete"] is True
    assert result["rollup"]["nodes"]["scope1_total"]["incomplete_documents"] == ["GAS-1.pdf"]
    assert result["rollup"]["nodes"]["inventory_location_total"]["incomplete"] is True
    assert result["calculation_lines"][0]["incomplete_documents"] == ["GAS-1.pdf"]
    # electricity is complete: its bill was read whole
    assert "incomplete" not in result["rollup"]["categories"]["purchased_electricity"]
    assert "incomplete" not in result["rollup"]["nodes"]["purchased_electricity_total"]
    assert "incomplete" not in result["scope_totals"]["scope2_location"]
    # the list names every unresolved document, the pending one too, with where its accepted values count
    assert {d["document_id"]: d["categories"] for d in result["partly_read_documents"]} == {
        "GAS-1": ["stationary"], "GAS-PENDING": []}


def test_a_withdrawn_partly_read_document_is_not_listed_and_marks_nothing() -> None:
    store, engagement = stationary_and_electricity()
    partly(store, {"GAS-1"})
    result = _service(store).recalculate(engagement, _own, {"GAS-1": {"disposition": "withdrawn"}})
    assert result["partly_read_documents"] == [] and not _marked(result)


# --- the export's Summary ------------------------------------------------------------------------------------------
def test_the_summary_names_totals_that_are_incomplete_and_each_document_a_person_accepted_as_read() -> None:
    from backend.app.services.workpaper_export_service import _partly_read_rows

    store, engagement = stationary_and_electricity()
    partly(store, {"GAS-1", "GAS-2"})
    service = _service(store)
    register = service.evidence_register("ENG-1", _own)
    flagged = {d["document_id"]: d for d in register["documents"] if d.get("partly_read")}
    assert set(flagged) == {"GAS-1", "GAS-2"} and flagged["GAS-1"]["pipeline_run_id"] == "RUN-GAS-1"
    assert "partly_read" not in next(d for d in register["documents"] if d["document_id"] == "ELEC-1")
    # nobody accepted anything yet: the totals say incomplete
    result = service.recalculate(engagement, _own)
    rows = _partly_read_rows(result, register, [])
    assert rows == [["INCOMPLETE", "Totals are incomplete: Sustentra's AI read only part of GAS-1.pdf, GAS-2.pdf, and nobody "
                                   "has accepted that yet."]]
    # GAS-1 accepted as read, for the read that stopped (GAS-2's mark belongs to an older read: not shown)
    items = [{"kind": "document", "item_key": "GAS-1", "payload": {"documentId": "GAS-1", partly_read.DECISION_KEY: {
                 "pipeline_run_id": "RUN-GAS-1", "by": "ann@example.com", "at": "2026-12-06T10:00:00+00:00", "note": "cover"}}},
             {"kind": "document", "item_key": "GAS-2", "payload": {"documentId": "GAS-2", partly_read.DECISION_KEY: {
                 "pipeline_run_id": "OLDER", "by": "bob@example.com", "at": "t", "note": "old"}}}]
    resolved = service.recalculate(engagement, _own, {"GAS-1": items[0]["payload"]})
    rows = _partly_read_rows(resolved, register, items)
    assert [r[0] for r in rows] == ["INCOMPLETE", "Read in part, accepted as is: GAS-1.pdf"]
    assert rows[1][1] == ("ann@example.com, 2026-12-06T10:00:00+00:00: cover (Read in part: pages 12-40 not read because "
                          "this month's limit on Sustentra's AI and scans is reached.)")
    # nothing read in part: the Summary is as it was
    assert _partly_read_rows({"partly_read_documents": []}, {"documents": [{"document_id": "X"}]}, []) == []


# --- only what is in a total is marked (M2) ------------------------------------------------------------------------
def test_a_record_awaiting_its_quantity_is_listed_but_marks_no_total() -> None:
    store = FakeStore()
    store.add_document("GAS-1", "CT-S1-FUELQTY", [_gas(1000)])
    store.add_document("GAS-2", "CT-S1-FUELQTY", [_gas(500, start="2025-02-01", end="2025-02-28")])
    store.reviews["GAS-2"] = [r for r in store.reviews["GAS-2"] if not r["candidate_id"].endswith("activity_quantity")]
    partly(store, {"GAS-2"})
    result = _service(store).recalculate(_engagement(), _own)
    assert result["categories"]["stationary_combustion"]["lines"][0]["mass_t"]["CO2"] == pytest.approx(
        1000 * 53.06 / 1000, rel=1e-12)                                       # GAS-2's 500 MMBtu counts nothing
    assert [d["document_id"] for d in result["partly_read_documents"]] == ["GAS-2"]   # it still blocks export and sign-off
    assert result["partly_read_documents"][0]["categories"] == [] and not _marked(result)


def test_a_record_kept_on_its_line_but_in_no_total_marks_nothing() -> None:
    store = FakeStore()
    store.add_document("P-GAL", "CT-S1-FUELQTY", [_gas(1000, "gal", fuel="propane")])
    store.add_document("P-LB", "CT-S1-FUELQTY", [_gas(2000, "lb", fuel="propane")])    # G1: on the line, in no total
    partly(store, {"P-LB"})
    assert not _marked(_service(store).recalculate(_engagement(), _own))
    partly(store, {"P-GAL"})
    marked = _service(store).recalculate(_engagement(), _own)
    assert marked["calculation_lines"][0]["incomplete_documents"] == ["P-GAL.pdf"]


def test_a_reported_figure_from_a_partly_read_summary_document_marks_the_comparison_it_feeds() -> None:
    from backend.tests.services.test_reported_totals import comparison, summary_store
    from backend.tests.services.recalc_store import recalculate

    store = summary_store("accepted")
    store.latest_runs_by_document = lambda engagement_id: {"sum": run("RUN-SUM", CUT)}  # type: ignore[attr-defined]
    result = recalculate(store)
    assert comparison(result, "scope1_total")["incomplete_documents"] == ["statement.pdf"]
    assert comparison(result, "scope1_ch4")["incomplete"] is True
    assert "incomplete" not in comparison(result, "scope2_location_total")
    outputs = {o["key"]: o for o in result["rollup"]["final_outputs"]}
    assert outputs["scope1_total"]["incomplete_documents"] == ["statement.pdf"]
    assert [d["document_id"] for d in result["partly_read_documents"]] == ["sum"]
    # no number: the answer is the baseline's once the marks are removed
    store.latest_runs_by_document = lambda engagement_id: {}  # type: ignore[attr-defined]
    assert strip(result) == strip(recalculate(store))


# --- runs saved before C-1 (R2) ----------------------------------------------------------------------------------------
OLD_CUT = "ai_extraction: Some lines of a long record were not shown to Sustentra's AI (lines 41-240 in record 1)."
OLD_CAP = ("ai_cap_reached: this month's limit on Sustentra's AI and scans is reached, so the values were not read by "
           "Sustentra's AI.")


def test_runs_saved_before_c1_still_count_as_partly_read() -> None:
    assert partly_read.is_partly_read(run("R", OLD_CUT)) and partly_read.is_partly_read(run("R", OLD_CAP))
    assert partly_read.reasons_of(run("R", OLD_CAP)) == [OLD_CAP.split(": ", 1)[1]]


def test_the_bare_ai_cap_reached_code_of_type_routing_is_never_matched() -> None:
    routing = ("ai_cap_reached: this month's limit on Sustentra's AI and scans is reached, so the type was not read by "
               "Sustentra's AI.")
    assert not partly_read.is_partly_read(run("R", routing))
    assert not partly_read.is_partly_read(run("R", "ai_cap_reached:"))
    assert not partly_read.is_partly_read(run("R", "ai_extraction: records not asked by Sustentra's AI: 2 with no rows."))


# --- a part is marked when it is made (R3) -------------------------------------------------------------------------------
def test_a_part_is_written_with_its_unread_pages_before_any_read_is_asked_for() -> None:
    from backend.app.services import document_split as split
    from backend.app.services.document_processing_service import DocumentProcessingService

    order: list[str] = []
    saved: list[dict] = []

    class Uploads:
        def upload_document(self, **kw: object) -> dict:
            order.append("made")
            saved.append(kw)
            return {"document_id": "C1", "engagement_id": "ENG-1"}

    service = DocumentProcessingService.__new__(DocumentProcessingService)
    service._uploads = Uploads()  # type: ignore[attr-defined]
    service._runs = type("Runs", (), {"latest_per_document": lambda self, engagement: []})()  # type: ignore[attr-defined]
    service._ask_read = lambda child, run: order.append("read asked")  # type: ignore[method-assign]
    service._ensure_reads = lambda run, existing: None  # type: ignore[method-assign]
    old_pdf = split.pdf_part_bytes
    split.pdf_part_bytes = lambda path, first, last: b"%PDF"  # type: ignore[assignment]
    try:
        plan = split.SplitPlan(page_count=300, children=(split.Segment("T1", 1, 3, split.EVIDENCE),), other=(),
                               left_out=(split.Segment("T2", 290, 295, split.EVIDENCE),))
        run_ = type("R", (), {"org_id": "o", "requested_by": "u"})()
        service._make_children(run_, {"document_id": "P", "engagement_id": "ENG-1", "file_name": "f.pdf"}, "p", plan, [])  # type: ignore[arg-type]
    finally:
        split.pdf_part_bytes = old_pdf
    assert order == ["made", "read asked"] and saved[0]["pages_not_added"] == "pages 290-295"


def test_the_upload_service_stores_the_unread_pages_on_the_new_part(tmp_path: Any) -> None:
    from backend.app.repositories.document_repository import InMemoryDocumentRepository
    from backend.app.services.document_upload_service import DocumentUploadService
    from backend.app.services.local_storage_service import LocalStorageService

    uploads = DocumentUploadService(storage_service=LocalStorageService(tmp_path / "u"),
                                    document_repository=InMemoryDocumentRepository())
    made = uploads.upload_document(engagement_id="ENG-1", file_name="p.pdf", content=b"%PDF", mime_type="application/pdf",
                                   document_role="source_evidence", uploaded_by="x", parent_document_id="P",
                                   parent_pages={"from": 1, "to": 3}, pages_not_added="pages 290-295")
    assert uploads.get_document(made["document_id"])[partly_read.NOT_ADDED_KEY] == "pages 290-295"
    plain = uploads.upload_document(engagement_id="ENG-1", file_name="q.pdf", content=b"%PDF", mime_type="application/pdf",
                                    document_role="source_evidence", uploaded_by="x")
    assert partly_read.NOT_ADDED_KEY not in plain
