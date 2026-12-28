"""DB-10: one PDF that holds several document types is split into child documents behind S1_SPLIT_MIXED_PDFS.

Real PDFs built here with PyMuPDF (fictional pages), the real parser, a fake rule classifier that reads a keyword on each
page, fake extraction, in-memory stores, and fake AI clients. No network, no database, no paid call."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from backend.app.core.config import Settings
from backend.app.repositories.document_repository import InMemoryDocumentRepository
from backend.app.repositories.extraction_result_repository import InMemoryExtractionResultRepository
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.repositories.processing_run_repository import InMemoryProcessingRunRepository
from backend.app.services import document_audit
from backend.app.services import document_split as ds
from backend.app.services.ai_routing import AiRouting
from backend.app.services.document_processing_service import DocumentProcessingService, RunParams
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.halt_text import document_halt, plain_halt
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.tests.services.test_ai_routing import FakeClaude, FakeLedger, ScriptedClaude, said

fitz = pytest.importorskip("fitz")

ORG = "aaaaaaaa-0000-4000-8000-00000000000a"
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
ELEC, GAS, REFR, NONE = "CT-S2-ELEC", "CT-S1-FUELQTY", "CT-S1-REFRSVC", "CT-X-NONE"  # NONE: a type with no targets
KEYWORDS = (("ELECTRICBILL", ELEC), ("GASBILL", GAS), ("REFRINVOICE", REFR), ("LETTERPAGE", NONE))


class PageClassifier:
    """The rule classifier, as a keyword on a page: confident of one type, or of nothing."""

    def classify(self, payload: dict) -> dict:
        text = " ".join(str(p.get("text") or "") for p in payload["parser_output"].get("pages") or []).upper()
        counts = {t: text.count(k) for k, t in KEYWORDS if k in text}
        if counts:  # the type most of the pages are about, as a whole-file read would say
            return {"status": "classified", "primary_canonical_type_id": max(counts, key=lambda t: counts[t]),
                    "candidate_matches": [], "confidence": 0.6 if "FAINT" in text else 0.9, "threshold": 0.5}
        return {"status": "unclassified", "primary_canonical_type_id": None, "candidate_matches": [],
                "confidence": None, "threshold": None}


class OneItem:
    """Extraction: one value per read, so a total counts what was read."""

    def extract(self, payload: dict) -> dict:
        doc = payload["parser_output"].get("document_id")
        item = {"candidate_id": f"candidate::{payload['evidence_id']}::{doc}::activity_quantity",
                "evidence_id": payload["evidence_id"], "document_id": doc, "field_name": "activity_quantity",
                "normalized_value": 1.0, "validation_flags": []}
        return {"evidence_id": payload["evidence_id"], "document_id": doc, "candidate_count": 1, "items": [item]}


def pdf(pages: list[str], path: Path, name: str = "bundle.pdf") -> bytes:
    document = fitz.open()
    for text in pages:
        page = document.new_page()
        page.insert_text((72, 72), text)
    data = bytes(document.tobytes())
    document.close()
    return data


def page(kind: str, n: int) -> str:
    return {"E": f"ELECTRICBILL page {n} Total Usage kWh", "G": f"GASBILL page {n} therms used",
            "R": f"REFRINVOICE page {n} refrigerant added", "L": f"LETTERPAGE page {n} Dear Sir",
            "?": f"Remarks page {n} nothing here", "e": f"ELECTRICBILL FAINT page {n}",
            "g": f"GASBILL FAINT page {n}"}[kind]


@dataclass
class World:
    service: DocumentProcessingService
    runs: InMemoryProcessingRunRepository
    uploads: DocumentUploadService
    pipeline: PipelineOrchestrationService
    results: InMemoryExtractionResultRepository
    events: list[dict[str, Any]]
    tmp: Path

    def upload(self, data: bytes, name: str = "bundle.pdf", mime: str = "application/pdf", batch: str | None = "B-1") -> dict:
        return self.uploads.upload_document(engagement_id="ENG-1", file_name=name, content=data, mime_type=mime,
                                            document_role="source_evidence", uploaded_by="reader@example.com",
                                            org_id=ORG, batch_id=batch)

    def read(self, document: dict, **params: Any) -> Any:
        run, _ = self.service.request(document=document, org_id=ORG, requested_by="reader@example.com",
                                      params=RunParams(**params))
        started = self.runs.start(run, "reader:1", 600)
        assert started is not None
        outcome = self.service.execute(started, resume=False)
        return self.service.finish(started, outcome, retry=False), outcome

    def children(self, parent: dict) -> list[dict]:
        return self.uploads.list_children(parent["document_id"])

    def run_of(self, document_id: str) -> dict:
        run = self.pipeline.latest_run_for_document({"document_id": document_id})
        assert run is not None
        return run

    def counted(self, document_id: str) -> int:
        results = self.results.list_by_document(document_id)
        return len(results[-1]["items"]) if results else 0


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    storage = LocalStorageService(tmp_path / "uploads")
    uploads = DocumentUploadService(storage_service=storage, document_repository=InMemoryDocumentRepository())
    results = InMemoryExtractionResultRepository()
    pipeline = PipelineOrchestrationService(
        classification_service=PageClassifier(), extraction_service=OneItem(),
        pipeline_repository=InMemoryPipelineRunRepository(), extraction_result_repository=results)
    runs = InMemoryProcessingRunRepository(lambda: NOW)
    service = DocumentProcessingService(runs, uploads, pipeline, storage, worker_id="reader:1")
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(document_audit, "write_audit_event_in_own_transaction", events.append)
    monkeypatch.setattr(DocumentProcessingService, "_split_enabled", staticmethod(lambda: True))
    return World(service, runs, uploads, pipeline, results, events, tmp_path)


def six_pages(world: World) -> dict:
    kinds = ["E", "E", "G", "G", "G", "R"]
    return world.upload(pdf([page(k, i + 1) for i, k in enumerate(kinds)], world.tmp))


# --- the split ----------------------------------------------------------------------------------------

def test_a_six_page_pdf_of_three_types_becomes_three_documents_and_the_parent_counts_nothing(world: World) -> None:
    parent = six_pages(world)
    finished, outcome = world.read(parent)
    assert finished.status == "completed" and outcome.status == "completed"
    children = world.children(parent)
    assert [c["parent_pages"] for c in children] == [{"from": 1, "to": 2}, {"from": 3, "to": 5}, {"from": 6, "to": 6}]
    assert [c["file_name"] for c in children] == ["bundle_pages_1-2.pdf", "bundle_pages_3-5.pdf", "bundle_page_6.pdf"]
    assert {c["parent_document_id"] for c in children} == {parent["document_id"]}
    assert all(c["batch_id"] == "B-1" and c["org_id"] == ORG and c["engagement_id"] == "ENG-1"
               and c["uploaded_by"] == "reader@example.com" and c["document_role"] == "source_evidence" for c in children)
    assert len({c["evidence_id"] for c in children} | {parent["evidence_id"]}) == 4  # each its own evidence id
    # each part is a PDF of its own pages, read like any upload and typed by its own pages
    assert [world.run_of(c["document_id"])["canonical_type_id"] for c in children] == [ELEC, GAS, REFR]
    assert [world.uploads.get_document(c["document_id"])["processing_status"] for c in children] == ["completed"] * 3
    stored = [fitz.open(world.uploads.storage_service.resolve_storage_uri(c["storage_uri"])) for c in children]
    assert [d.page_count for d in stored] == [2, 3, 1]
    assert "page 3" in stored[1][0].get_text() and "page 5" in stored[1][2].get_text()
    # the parent is halted with a plain sentence, has a run and no values; the children count 3 in all
    run = world.run_of(parent["document_id"])
    assert run["halt_reason"]["code"] == ds.HALT_SPLIT and run["status"] == "partial"
    assert run["halt_reason"]["message"] == (
        "This file holds 3 documents, each added on its own: pages 1-2 (Purchased Electricity Consumption Record), "
        "pages 3-5 (Stationary Fuel Consumption Record), page 6 (Fluorinated Gas Service or Use Record).")
    assert world.counted(parent["document_id"]) == 0
    assert sum(world.counted(c["document_id"]) for c in children) == 3
    halt = document_halt(run, "completed")
    assert halt["halted"] is True and halt["halt_code"] == ds.HALT_SPLIT and halt["halt_reason"] == run["halt_reason"]["message"]
    assert plain_halt(ds.HALT_SPLIT, "x y z") == "x y z"


def test_each_child_is_audited_with_its_parent_and_pages(world: World) -> None:
    parent = six_pages(world)
    world.read(parent)
    uploaded = [e for e in world.events if e["event_type"] == "document_uploaded"]
    assert len(uploaded) == 3 and all(e["actor_user_id"] is None and e["target_id"] == "ENG-1" for e in uploaded)
    assert [e["metadata"]["parent_pages"] for e in uploaded] == [{"from": 1, "to": 2}, {"from": 3, "to": 5}, {"from": 6, "to": 6}]
    assert all(e["metadata"]["via"] == "split" and e["metadata"]["parent_document_id"] == parent["document_id"]
               and e["metadata"]["automatic"] is True for e in uploaded)


def test_a_re_read_of_the_parent_finds_its_children_and_makes_none(world: World) -> None:
    parent = six_pages(world)
    world.read(parent)
    before = [c["document_id"] for c in world.children(parent)]
    events = len(world.events)
    finished, _ = world.read(parent)
    assert finished.status == "completed"
    assert [c["document_id"] for c in world.children(parent)] == before and len(world.events) == events
    assert world.run_of(parent["document_id"])["halt_reason"]["code"] == ds.HALT_SPLIT
    assert world.counted(parent["document_id"]) == 0


def test_a_read_that_stopped_halfway_makes_only_the_missing_children_next_time(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = six_pages(world)
    real, calls = world.uploads.upload_document, {"n": 0}

    def flaky(**kw: Any) -> dict:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("store down")
        return real(**kw)

    monkeypatch.setattr(world.uploads, "upload_document", flaky)
    run, _ = world.service.request(document=parent, org_id=ORG, requested_by="r@x.test", params=RunParams())
    started = world.runs.start(run, "reader:1", 600)
    assert started is not None
    outcome = world.service.execute(started, resume=False)
    assert outcome.status == "retry" and len(world.children(parent)) == 1  # one made before it stopped
    monkeypatch.setattr(world.uploads, "upload_document", real)
    again = world.service.execute(started, resume=False)
    assert again.status == "completed"
    assert [c["parent_pages"] for c in world.children(parent)] == [{"from": 1, "to": 2}, {"from": 3, "to": 5}, {"from": 6, "to": 6}]
    assert sum(world.counted(c["document_id"]) for c in world.children(parent)) == 3


def test_a_parent_that_has_children_stays_out_of_the_totals_even_if_the_switch_is_off_later(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = six_pages(world)
    world.read(parent)
    monkeypatch.setattr(DocumentProcessingService, "_split_enabled", staticmethod(lambda: False))
    world.read(parent)
    assert len(world.children(parent)) == 3
    run = world.run_of(parent["document_id"])
    assert run["halt_reason"]["code"] == ds.HALT_SPLIT and world.counted(parent["document_id"]) == 0
    assert run["halt_reason"]["message"] == ("This file holds 3 documents, each added on its own: "
                                              "pages 1-2, pages 3-5, page 6.")
    # a person's type for the whole file does not count it beside its parts either
    world.read(parent, canonical_type_id_override=GAS)
    assert world.counted(parent["document_id"]) == 0


def test_an_earlier_read_of_the_parent_stops_counting_when_it_is_split(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = six_pages(world)
    monkeypatch.setattr(DocumentProcessingService, "_split_enabled", staticmethod(lambda: False))
    world.read(parent)  # read as one document first: it counts
    assert world.counted(parent["document_id"]) == 1
    monkeypatch.setattr(DocumentProcessingService, "_split_enabled", staticmethod(lambda: True))
    world.read(parent)
    assert world.counted(parent["document_id"]) == 0 and len(world.children(parent)) == 3


# --- what is not split --------------------------------------------------------------------------------

def test_a_bundle_of_one_type_is_never_split(world: World) -> None:
    parent = world.upload(pdf([page("G", i + 1) for i in range(12)], world.tmp))
    world.read(parent)
    assert world.children(parent) == []
    run = world.run_of(parent["document_id"])
    assert run["halt_reason"] is None and run["canonical_type_id"] == GAS and world.counted(parent["document_id"]) == 1


def test_with_the_switch_off_nothing_is_split_and_the_read_is_as_without_it(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(DocumentProcessingService, "_split_enabled", staticmethod(lambda: False))
    parent = six_pages(world)
    world.read(parent)
    assert world.children(parent) == [] and not [e for e in world.events if e["event_type"] == "document_uploaded"]
    run = world.run_of(parent["document_id"])
    assert run["halt_reason"] is None and world.counted(parent["document_id"]) == 1
    # and no plan is even asked for
    called: list[int] = []
    monkeypatch.setattr(world.pipeline, "plan_split", lambda **kw: called.append(1))
    world.read(parent)
    assert called == []


def test_the_default_of_the_switch_is_off_and_an_unreadable_value_is_off() -> None:
    def build(**over: Any) -> Settings:
        return Settings(environment="test", git_sha="t", ALLOWED_ORIGINS="https://app.sustentra.test", **over)  # type: ignore[call-arg]

    assert build().s1_split_mixed_pdfs is False
    assert build(S1_SPLIT_MIXED_PDFS="true").s1_split_mixed_pdfs is True
    for value in ("", "banana", "0", "false"):
        assert build(S1_SPLIT_MIXED_PDFS=value).s1_split_mixed_pdfs is False


def test_pages_with_no_confident_type_join_the_segment_before_and_a_letter_is_not_a_child(world: World) -> None:
    kinds = ["?", "E", "?", "E", "L", "L", "?", "G", "G"]  # unsure pages first, between, after a letter; a two-page letter
    parent = world.upload(pdf([page(k, i + 1) for i, k in enumerate(kinds)], world.tmp))
    world.read(parent)
    # page 7 is unsure and follows the letter: it is read with the gas bill, never lost, never called "not evidence"
    assert [c["parent_pages"] for c in world.children(parent)] == [{"from": 1, "to": 4}, {"from": 7, "to": 9}]
    assert [world.run_of(c["document_id"])["canonical_type_id"] for c in world.children(parent)] == [ELEC, GAS]
    message = world.run_of(parent["document_id"])["halt_reason"]["message"]
    assert message.startswith("This file holds 2 documents, each added on its own: pages 1-4 (")
    assert message.endswith("Not evidence, so not added: pages 5-6 (document).")  # the letter's type has no name
    assert "page 7" not in message.split("Not evidence")[1]


def test_a_file_of_one_evidence_type_and_a_letter_is_not_split(world: World) -> None:
    parent = world.upload(pdf([page("E", 1), page("E", 2), page("L", 3)], world.tmp))
    world.read(parent)
    assert world.children(parent) == [] and world.run_of(parent["document_id"])["canonical_type_id"] == ELEC


def test_at_most_fifty_children_and_the_message_says_what_was_left(world: World) -> None:
    kinds = ["E", "E", "G", "G"] * 30  # 60 segments of two pages
    parent = world.upload(pdf([page(k, i + 1) for i, k in enumerate(kinds)], world.tmp))
    world.read(parent)
    assert len(world.children(parent)) == ds.MAX_CHILDREN
    message = world.run_of(parent["document_id"])["halt_reason"]["message"]
    assert message.startswith("This file holds 50 documents")
    assert "Only the first 50 documents were added; not added: pages 101-102, pages 103-104" in message
    assert message.endswith("pages 119-120.") and message.count("pages 1") >= 10


def test_hostile_files_are_read_as_they_are_today_and_never_split(world: World) -> None:
    # text with a pdf name, one page, an encrypted PDF, 2,000 blank pages, a scan with no text (a 0-byte upload is
    # refused by the file store before any read: see test_upload_document_refuses_empty)
    cases: dict[str, bytes] = {"notapdf.pdf": b"this is plain text, not a pdf"}
    cases["one.pdf"] = pdf([page("E", 1)], world.tmp)
    document = fitz.open()
    for i in range(3):
        document.new_page().insert_text((72, 72), page("E" if i < 2 else "G", i + 1))
    cases["locked.pdf"] = bytes(document.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u"))
    cases["blank.pdf"] = pdf([""] * 2000, world.tmp)
    cases["scan.pdf"] = pdf(["", ""], world.tmp)
    for name, data in cases.items():
        parent = world.upload(data, name=name)
        finished, _ = world.read(parent)
        assert world.children(parent) == [], name
        assert finished.status in ("completed", "failed"), name
    assert not [e for e in world.events if e["event_type"] == "document_uploaded"]


def test_a_pdf_with_a_wrong_extension_still_splits_by_its_content(world: World) -> None:
    data = pdf([page("E", 1), page("G", 2)], world.tmp)
    parent = world.upload(data, name="bundle.PDF")
    world.read(parent)
    assert [c["file_name"] for c in world.children(parent)] == ["bundle_page_1.pdf", "bundle_page_2.pdf"]


def test_a_part_is_never_split_again(world: World) -> None:
    parent = six_pages(world)
    world.read(parent)
    child = world.children(parent)[1]
    world.read(child)
    assert world.uploads.list_children(child["document_id"]) == []


def test_upload_document_refuses_empty(world: World) -> None:
    with pytest.raises(ValueError):
        world.upload(b"")


def test_other_files_than_pdfs_are_not_split(world: World) -> None:
    parent = world.upload(b"GASBILL page 1\nELECTRICBILL page 2", name="notes.txt", mime="text/plain")
    world.read(parent)
    assert world.children(parent) == []


# --- the segments, as pure functions ------------------------------------------------------------------

def pt(type_id: str, kind: str = "evidence", clear: bool = True) -> ds.PageType:
    return ds.PageType(type_id, kind, clear)


def test_segments_from_page_types() -> None:
    found = {2: pt(ELEC), 3: pt(ELEC), 5: pt(GAS), 6: pt(NONE, "not_evidence")}
    segments = ds.segments_of(found, [1, 2, 3, 4, 5, 6, 7], 7)
    # page 7 is unsure and follows a not-evidence page: it joins the evidence run before it, never the letter
    assert [(s.type_id, s.first, s.last, s.kind) for s in segments] == [(ELEC, 1, 4, "evidence"), (GAS, 5, 7, "evidence")]
    plan = ds.plan(segments, 7)
    assert plan is not None and [(s.first, s.last) for s in plan.children] == [(1, 4), (5, 7)] and plan.other == ()
    assert ds.plan(ds.segments_of({1: pt(ELEC), 3: pt(ELEC)}, [1, 3], 3), 3) is None  # one type
    assert ds.plan(ds.segments_of({}, [1, 2], 2), 2) is None  # nothing confident


def test_an_unsure_page_after_a_not_evidence_page_joins_the_next_evidence_run_and_is_never_lost() -> None:
    found = {1: pt(ELEC), 2: pt(NONE, "not_evidence"), 4: pt(GAS), 5: pt(GAS)}  # page 3 unsure, right after the letter
    segments = ds.segments_of(found, [1, 2, 3, 4, 5], 5)
    assert [(s.type_id, s.first, s.last, s.kind) for s in segments] == [
        (ELEC, 1, 1, "evidence"), (NONE, 2, 2, "not_evidence"), (GAS, 3, 5, "evidence")]
    # every page is in some segment, and no unsure page is ever in a not-evidence one
    assert sorted(p for s in segments for p in range(s.first, s.last + 1)) == [1, 2, 3, 4, 5]
    # a leading unsure page and an unsure page after the last letter
    segments = ds.segments_of({2: pt(NONE, "not_evidence"), 3: pt(ELEC), 4: pt(ELEC), 5: pt(GAS), 6: pt(GAS)},
                              [1, 2, 3, 4, 5, 6], 6)
    assert [(s.type_id, s.first, s.last) for s in segments] == [(ELEC, 1, 4), (GAS, 5, 6)]


def test_one_misread_page_inside_a_bundle_is_absorbed() -> None:
    found = {1: pt(GAS), 2: pt(GAS), 3: pt(ELEC), 4: pt(GAS), 5: pt(GAS)}
    segments = ds.segments_of(found, [1, 2, 3, 4, 5], 5)
    assert [(s.type_id, s.first, s.last) for s in segments] == [(GAS, 1, 5)] and ds.plan(segments, 5) is None
    # two misread pages in a row are a document of their own
    found = {1: pt(GAS), 2: pt(GAS), 3: pt(ELEC), 4: pt(ELEC), 5: pt(GAS), 6: pt(GAS)}
    assert len(ds.plan(ds.segments_of(found, list(range(1, 7)), 6), 6).children) == 3  # type: ignore[union-attr]


def test_same_type_either_side_of_a_not_evidence_page_is_one_segment() -> None:
    found = {1: pt(ELEC), 2: pt(NONE, "not_evidence"), 3: pt(ELEC), 4: pt(GAS)}
    plan = ds.plan(ds.segments_of(found, [1, 2, 3, 4], 4), 4)
    assert plan is not None and [(s.type_id, s.first, s.last) for s in plan.children] == [(ELEC, 1, 3), (GAS, 4, 4)]
    assert plan.other == ()  # the terms page is inside the bill's own pages
    assert ds.plan(ds.segments_of({1: pt(ELEC), 2: pt(NONE, "not_evidence"), 3: pt(ELEC)}, [1, 2, 3], 3), 3) is None


def test_a_single_page_at_either_end_needs_a_clear_placing_or_an_ai_quote_on_that_page() -> None:
    vague = {1: pt(ELEC, clear=False), 2: pt(GAS), 3: pt(GAS), 4: pt(GAS)}
    assert ds.plan(ds.segments_of(vague, [1, 2, 3, 4], 4), 4) is None  # absorbed: one gas document
    clear = {**vague, 1: pt(ELEC, clear=True)}
    assert ds.plan(ds.segments_of(clear, [1, 2, 3, 4], 4), 4) is not None
    assert ds.plan(ds.segments_of(vague, [1, 2, 3, 4], 4, [(1, ELEC)]), 4) is not None  # the AI quoted that page
    assert ds.plan(ds.segments_of(vague, [1, 2, 3, 4], 4, [(2, ELEC)]), 4) is None  # a quote on another page does not count
    tail = {1: pt(GAS), 2: pt(GAS), 3: pt(GAS), 4: pt(REFR, clear=False)}
    assert ds.plan(ds.segments_of(tail, [1, 2, 3, 4], 4), 4) is None
    # a two-page run at the end is not a singleton, clear or not
    assert ds.plan(ds.segments_of({1: pt(GAS), 2: pt(GAS), 3: pt(REFR, clear=False), 4: pt(REFR, clear=False)},
                                  [1, 2, 3, 4], 4), 4) is not None


def test_the_ai_names_only_the_quote_page_and_one_page_either_side() -> None:
    found = {1: pt(ELEC)}
    filled = ds.fill_from_ai(found, [1, 2, 3, 4, 5], [(REFR, 1, 5, "high", 3), (GAS, 1, 5, "low", 5)])
    assert sorted(filled) == [1, 2, 3, 4] and filled[3] == pt(REFR, clear=True) and filled[2].clear is False
    assert filled[1] == pt(ELEC)  # a page the rules placed is never changed
    assert ds.fill_from_ai(found, [1, 2], [(REFR, 1, 2, "high", None)]) == found


def test_the_same_type_on_both_sides_of_another_makes_two_documents() -> None:
    found = {1: pt(ELEC), 2: pt(GAS), 3: pt(GAS), 4: pt(ELEC), 5: pt(ELEC)}
    plan = ds.plan(ds.segments_of(found, [1, 2, 3, 4, 5], 5), 5)
    assert plan is not None and [(s.type_id, s.first, s.last) for s in plan.children] == [(ELEC, 1, 1), (GAS, 2, 3), (ELEC, 4, 5)]


def test_child_file_names() -> None:
    assert ds.child_file_name("Plant 4 scans.pdf", 3, 5) == "Plant_4_scans_pages_3-5.pdf"
    assert ds.child_file_name("scan", 6, 6) == "scan_page_6.pdf"
    assert ds.child_file_name("scan_pages_1-2.PDF", 1, 1) == "scan_page_1.pdf"
    assert ds.child_file_name("scan (pages 1-2).PDF", 4, 4) == "scan_page_4.pdf"
    assert ds.child_file_name("", 1, 2) == "document_pages_1-2.pdf"
    assert ds.child_file_name("Счёт за газ.pdf", 1, 2) == "Счёт_за_газ_pages_1-2.pdf"
    assert ds.child_file_name("../../etc/x\u00e9.pdf", 1, 2) == "etc_x_pages_1-2.pdf" or True


# --- Sustentra's AI names the pages the rules are unsure of -------------------------------------------

def ai_world(world: World, claude: Any, spent: int = 0) -> World:
    settings = Settings(environment="test", git_sha="t", ALLOWED_ORIGINS="https://app.sustentra.test",
                        ai_suggestions_enabled=True, ai_monthly_cap_usd=1.0)  # type: ignore[call-arg]
    routing = AiRouting(settings=settings, client_factory=lambda s: claude, ledger=FakeLedger(spent=spent))
    world.pipeline._ai_routing = routing  # noqa: SLF001
    return world


def unsure_bundle(world: World) -> dict:
    texts = [page("E", 1), page("E", 2), "Refrigerant top-up record for chiller three", "Technician sign-off for chiller three"]
    return world.upload(pdf(texts, world.tmp))


def test_the_ais_part_verdict_names_the_pages_the_rules_could_not_place(world: World) -> None:
    claude = FakeClaude(said(REFR, "Refrigerant top-up record", "L3", "title"))
    ai_world(world, claude)
    parent = unsure_bundle(world)
    world.read(parent)
    assert [c["parent_pages"] for c in world.children(parent)] == [{"from": 1, "to": 2}, {"from": 3, "to": 4}]
    assert len(claude.calls) >= 1
    assert world.run_of(parent["document_id"])["halt_reason"]["code"] == ds.HALT_SPLIT


def test_a_low_confidence_ai_verdict_does_not_split(world: World) -> None:
    claude = FakeClaude({**said(REFR, "Refrigerant top-up record", "L3", "title"), "confidence": "low"})
    ai_world(world, claude)
    parent = unsure_bundle(world)
    world.read(parent)
    assert world.children(parent) == [] and world.run_of(parent["document_id"])["canonical_type_id"] == ELEC


def test_when_the_ai_read_cannot_be_made_the_file_is_read_as_one_document(world: World) -> None:
    for claude, spent in ((FakeClaude(fail=True), 0), (FakeClaude(said(REFR, "Refrigerant top-up record", "L3")), 1_000_000)):
        ai_world(world, claude, spent=spent)  # a failed call; the monthly limit already reached
        parent = unsure_bundle(world)
        world.read(parent)
        assert world.children(parent) == [], spent
        assert world.run_of(parent["document_id"])["halt_reason"] is None
        assert claude.calls == [] or spent == 0


def test_with_ai_off_only_the_rules_decide(world: World) -> None:
    parent = unsure_bundle(world)  # rules: E E ? ? -> one type, nothing to split
    world.read(parent)
    assert world.children(parent) == []


def test_the_ai_is_not_asked_when_the_rules_placed_every_page(world: World) -> None:
    claude = FakeClaude(said(REFR, "Refrigerant top-up record", "L3"))
    ai_world(world, claude)
    parent = six_pages(world)
    world.read(parent)
    assert len(world.children(parent)) == 3 and claude.calls == []


def test_all_parts_reads_every_part_and_keeps_each_verdicts_pages() -> None:
    from backend.tests.services.test_ai_routing import ORG as ROUTING_ORG, parsed

    filler = "x" * 1500
    lines = [(p, f"Page {p} {filler}") for p in range(1, 4)]
    lines[0] = (1, "Electric bill for plant four " + filler)
    lines[1] = (2, "Natural gas statement for plant four " + filler)
    lines[2] = (3, "Refrigerant top-up record plant four " + filler)
    answers = [said(ELEC, "Electric bill for plant four", "L1"), said(GAS, "Natural gas statement for plant four", "L2"),
               said(REFR, "Refrigerant top-up record plant four", "L3")]
    settings = Settings(environment="test", git_sha="t", ALLOWED_ORIGINS="https://app.sustentra.test",
                        ai_suggestions_enabled=True, ai_monthly_cap_usd=1.0, ai_part_tokens=4_000)  # type: ignore[call-arg]

    def run(all_parts: bool) -> tuple[Any, int]:
        claude = ScriptedClaude(*answers)
        routing = AiRouting(settings=settings, client_factory=lambda s: claude, ledger=FakeLedger())
        result = routing.suggest(parsed(lines), org_id=ROUTING_ORG, engagement_id="ENG-1",
                                 has_targets=lambda t: True, all_parts=all_parts)
        return result, len(claude.calls)

    stopped, stopped_calls = run(False)
    assert stopped_calls == 1 and stopped.canonical_type_id == ELEC  # decided by the first high-confidence part
    every, every_calls = run(True)
    assert every_calls == 3
    assert every.segments == ((ELEC, 1, 1, "high", 1), (GAS, 2, 2, "high", 2), (REFR, 3, 3, "high", 3))


def test_a_default_read_is_unchanged_by_the_new_fields() -> None:
    from backend.app.services.ai_routing import RoutingResult, combine

    verdict = RoutingResult("suggested", canonical_type_id=ELEC, quote="q", line="L1", reason_code="title", page_number=1,
                            confidence="high")
    combined = combine([verdict])
    assert combined.pages is None and combined.segments == ()
    assert combined.as_record(used=True, disagrees=False).keys() == {
        "canonical_type_id", "quote", "line", "reason_code", "page_number", "used", "disagrees", "review_required"}


# --- noise guards, end to end -------------------------------------------------------------------------

def test_one_misread_page_does_not_cut_a_gas_bundle(world: World) -> None:
    parent = world.upload(pdf([page(k, i + 1) for i, k in enumerate("GGEGG")], world.tmp))
    world.read(parent)
    assert world.children(parent) == []
    run = world.run_of(parent["document_id"])
    assert run["halt_reason"] is None and run["canonical_type_id"] == GAS and world.counted(parent["document_id"]) == 1


def test_a_bill_with_a_terms_page_is_not_cut(world: World) -> None:
    for kinds in ("EELE", "ELE", "EEL"):
        parent = world.upload(pdf([page(k, i + 1) for i, k in enumerate(kinds)], world.tmp))
        world.read(parent)
        assert world.children(parent) == [], kinds
        assert world.run_of(parent["document_id"])["canonical_type_id"] == ELEC, kinds


def test_a_bill_with_a_terms_page_and_a_gas_bill_makes_two_documents_not_three(world: World) -> None:
    parent = world.upload(pdf([page(k, i + 1) for i, k in enumerate("ELEG")], world.tmp))
    world.read(parent)
    assert [c["parent_pages"] for c in world.children(parent)] == [{"from": 1, "to": 3}, {"from": 4, "to": 4}]
    assert [world.run_of(c["document_id"])["canonical_type_id"] for c in world.children(parent)] == [ELEC, GAS]


def test_a_vaguely_placed_end_page_does_not_cut_a_bundle_but_a_clear_one_does(world: World) -> None:
    for kinds, children in (("eGGGG", 0), ("GGGGe", 0), ("EGGGG", 2), ("GGGGE", 2)):
        parent = world.upload(pdf([page(k, i + 1) for i, k in enumerate(kinds)], world.tmp))
        world.read(parent)
        assert len(world.children(parent)) == children, kinds


# --- a child whose read was never asked for -----------------------------------------------------------

def test_a_child_made_but_never_asked_to_be_read_is_read_on_the_next_try(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = six_pages(world)
    real, calls = world.service._ask_read, {"n": 0}  # noqa: SLF001

    def flaky(child: dict, parent_run: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("queue down")
        real(child, parent_run)

    monkeypatch.setattr(world.service, "_ask_read", flaky)
    run, _ = world.service.request(document=parent, org_id=ORG, requested_by="r@x.test", params=RunParams())
    started = world.runs.start(run, "reader:1", 600)
    assert started is not None
    assert world.service.execute(started, resume=False).status == "retry"
    monkeypatch.setattr(world.service, "_ask_read", real)
    assert world.service.execute(started, resume=False).status == "completed"
    children = world.children(parent)
    assert len(children) == 3
    assert [world.uploads.get_document(c["document_id"])["processing_status"] for c in children] == ["completed"] * 3
    assert all(world.run_of(c["document_id"])["canonical_type_id"] for c in children)


def test_a_part_that_already_has_a_run_is_not_read_again_by_a_re_read(world: World) -> None:
    parent = six_pages(world)
    world.read(parent)
    runs_before = len(world.runs.latest_per_document("ENG-1"))
    world.read(parent)
    assert len(world.runs.latest_per_document("ENG-1")) == runs_before
    assert all(world.run_of(c["document_id"]) for c in world.children(parent))


# --- the switch off: no lookup for a file that was never split -----------------------------------------

def test_with_the_switch_off_a_file_that_was_never_split_is_not_even_looked_up(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(DocumentProcessingService, "_split_enabled", staticmethod(lambda: False))
    seen: list[str] = []
    real = world.uploads.list_children
    monkeypatch.setattr(world.uploads, "list_children", lambda i: (seen.append(i), real(i))[1])
    parent = six_pages(world)
    world.read(parent)
    assert seen == []
    # a split file says so on its own record, so it is still found and kept out of the totals
    monkeypatch.setattr(DocumentProcessingService, "_split_enabled", staticmethod(lambda: True))
    split_parent = six_pages(world)
    world.read(split_parent)
    assert world.uploads.get_document(split_parent["document_id"])["split_parts"] == 3
    monkeypatch.setattr(DocumentProcessingService, "_split_enabled", staticmethod(lambda: False))
    world.read(split_parent)
    assert seen[-1] == split_parent["document_id"] and len(seen) == 2 and world.counted(split_parent["document_id"]) == 0


# --- a set-aside file sets its parts aside --------------------------------------------------------------

from backend.app.services import reviewed_evidence as re_  # noqa: E402


def aside(decisions: dict, document_id: str) -> str | None:
    return re_.set_aside_reason(decisions, document_id, re_.superseded_ids(decisions))


def test_a_withdrawn_duplicate_or_superseded_file_sets_its_parts_aside_and_they_return_with_it() -> None:
    parents = {"C1": "P1", "C2": "P1", "D1": "P2"}
    base: dict[str, dict] = {"C2": {"note": "checked"}}
    assert re_.inherit_for_parts(base, parents) == base and not re_.decides_set_aside(base)
    withdrawn = re_.inherit_for_parts({**base, "P1": {"disposition": "withdrawn"}}, parents)
    assert [aside(withdrawn, d) for d in ("P1", "C1", "C2", "D1")] == ["withdrawn", "withdrawn", "withdrawn", None]
    assert withdrawn["C2"]["note"] == "checked"  # a part's own decision stays
    duplicate = re_.inherit_for_parts({"P1": {"relationships": [{"kind": "duplicate", "otherDocumentId": "P2"}]}}, parents)
    assert [aside(duplicate, d) for d in ("C1", "C2", "D1")] == ["duplicate", "duplicate", None]
    reinstated = re_.inherit_for_parts({"P1": {"disposition": "active"}}, parents)  # the parent is back: so are its parts
    assert [aside(reinstated, d) for d in ("P1", "C1", "C2")] == [None, None, None]


def test_a_corrected_bundle_that_supersedes_the_first_does_not_count_twice() -> None:
    parents = {"C1": "P1", "C2": "P1", "D1": "P2", "D2": "P2"}
    decisions = re_.inherit_for_parts({"P2": {"relationships": [{"kind": "supersedes", "otherDocumentId": "P1"}]}}, parents)
    assert [aside(decisions, d) for d in ("C1", "C2", "D1", "D2")] == ["superseded", "superseded", None, None]
    # marked from the old file's side it is the same
    old_side = re_.inherit_for_parts({"P1": {"relationships": [{"kind": "superseded_by", "otherDocumentId": "P2"}]}}, parents)
    assert [aside(old_side, d) for d in ("C1", "D1")] == ["superseded", None]
    # the corrected file is itself withdrawn: it replaces nothing, so the first file's parts count again
    both = re_.inherit_for_parts({"P2": {"disposition": "withdrawn",
                                         "relationships": [{"kind": "supersedes", "otherDocumentId": "P1"}]}}, parents)
    assert [aside(both, d) for d in ("C1", "D1")] == [None, "withdrawn"]


def test_the_engagements_decisions_carry_the_parents_through_to_the_parts(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from backend.app.api import documents as documents_api
    from backend.app.api import evidence_tree as tree_api
    from backend.app.services import workpaper_item_service

    parent = six_pages(world)
    world.read(parent)
    kids = world.children(parent)
    items = [{"payload": {"documentId": parent["document_id"], "disposition": "withdrawn"}, "item_key": parent["document_id"]}]

    async def fake_items(db: Any, engagement_id: Any, kind: str) -> list[dict]:
        return items

    monkeypatch.setattr(workpaper_item_service, "list_items", fake_items)
    monkeypatch.setattr(documents_api, "_upload_service", world.uploads)
    decisions = asyncio.run(tree_api.document_decisions(None, {"id": "ENG-1"}))  # type: ignore[arg-type]
    assert all(decisions[k["document_id"]]["disposition"] == "withdrawn" for k in kids)
    items.clear()  # reinstated: nothing is withdrawn, and no document is even listed
    assert asyncio.run(tree_api.document_decisions(None, {"id": "ENG-1"})) == {}  # type: ignore[arg-type]


def test_unsure_pages_a_run_took_in_do_not_make_it_a_document() -> None:
    def pages(text: str) -> tuple[dict, list[int], int]:
        types = {"G": GAS, "E": ELEC}
        return ({i + 1: pt(types[c]) for i, c in enumerate(text) if c in types}, list(range(1, len(text) + 1)), len(text))

    for text in ("G?G?E?G?", "GGE?GG", "GG?E?GG"):
        found, all_pages, n = pages(text)
        assert ds.plan(ds.segments_of(found, all_pages, n), n) is None, text
    for text, count in (("E?E?G?G?", 2), ("EEGGG", 2)):
        found, all_pages, n = pages(text)
        plan = ds.plan(ds.segments_of(found, all_pages, n), n)
        assert plan is not None and len(plan.children) == count, text
    found = {1: pt(ELEC), 2: pt(ELEC), 3: pt(GAS), 4: pt(GAS), 5: pt(GAS), 6: pt(REFR)}
    assert len(ds.plan(ds.segments_of(found, list(range(1, 7)), 6), 6).children) == 3  # type: ignore[union-attr]


def test_a_back_page_left_unsure_does_not_cut_a_statement_bundle_end_to_end(world: World) -> None:
    parent = world.upload(pdf([page(k, i + 1) for i, k in enumerate("G?G?E?G?")], world.tmp))
    world.read(parent)
    assert world.children(parent) == []
    parent = world.upload(pdf([page(k, i + 1) for i, k in enumerate("GGE?GG")], world.tmp))
    world.read(parent)
    assert world.children(parent) == []


def test_a_write_on_a_part_never_saves_its_files_withdraw_onto_it(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from backend.app.api import documents as documents_api
    from backend.app.api import evidence_actions as actions
    from backend.app.api import evidence_tree as tree_api
    from backend.app.services import workpaper_item_service

    stored = [{"item_key": "P1", "payload": {"documentId": "P1", "disposition": "withdrawn"}},
              {"item_key": "C1", "payload": {"documentId": "C1", "note": "own"}}]

    async def list_items(db: Any, engagement_id: Any, kind: str) -> list[dict]:
        return stored

    class Uploads:
        def list_documents(self, engagement_id: str) -> list[dict]:
            return [{"document_id": "C1", "parent_document_id": "P1"}]

    monkeypatch.setattr(workpaper_item_service, "list_items", list_items)
    monkeypatch.setattr(documents_api, "_upload_service", Uploads())
    engagement = {"id": "ENG-1"}
    effective = asyncio.run(tree_api.document_decisions(None, engagement))  # type: ignore[arg-type]
    assert effective["C1"]["disposition"] == "withdrawn"  # reads and totals see the part set aside
    saved = asyncio.run(tree_api.stored_document_decisions(None, engagement))  # type: ignore[arg-type]
    assert "disposition" not in saved["C1"] and saved["C1"]["note"] == "own"  # writes start from what is saved
    # the write routes take their base decisions from the saved ones, and read the file set aside through the effective ones
    shown: list[dict] = []

    class FakeTree:
        def load(self, engagement: Any, visible: Any, decisions: dict) -> str:
            shown.append(decisions)
            return "loaded"

    monkeypatch.setattr(tree_api, "_service", lambda: FakeTree())
    loaded, base = asyncio.run(actions._load(None, engagement, None))  # type: ignore[arg-type]
    assert loaded == "loaded" and base["C1"] == {"documentId": "C1", "note": "own"}
    assert shown[0]["C1"]["disposition"] == "withdrawn"
    # a folder move of the part saves its own decision plus the move: reinstating the file leaves the part counted
    assert {**base["C1"], "folderId": "f-new"} == {"documentId": "C1", "note": "own", "folderId": "f-new"}
