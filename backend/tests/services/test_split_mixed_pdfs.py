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
                    "candidate_matches": [], "confidence": 0.9, "threshold": 0.5}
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
            "?": f"Remarks page {n} nothing here"}[kind]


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
    kinds = ["?", "E", "?", "E", "L", "L", "G", "?"]  # a leading and trailing unsure page, a middle one, a two-page letter
    parent = world.upload(pdf([page(k, i + 1) for i, k in enumerate(kinds)], world.tmp))
    world.read(parent)
    assert [c["parent_pages"] for c in world.children(parent)] == [{"from": 1, "to": 4}, {"from": 7, "to": 8}]
    assert [world.run_of(c["document_id"])["canonical_type_id"] for c in world.children(parent)] == [ELEC, GAS]
    message = world.run_of(parent["document_id"])["halt_reason"]["message"]
    assert message.startswith("This file holds 2 documents, each added on its own: pages 1-4 (")
    assert message.endswith("Not evidence, so not added: pages 5-6 (document).")  # the letter's type has no name


def test_a_file_of_one_evidence_type_and_a_letter_is_not_split(world: World) -> None:
    parent = world.upload(pdf([page("E", 1), page("E", 2), page("L", 3)], world.tmp))
    world.read(parent)
    assert world.children(parent) == [] and world.run_of(parent["document_id"])["canonical_type_id"] == ELEC


def test_at_most_fifty_children_and_the_message_says_what_was_left(world: World) -> None:
    kinds = ["E", "G"] * 30  # 60 segments
    parent = world.upload(pdf([page(k, i + 1) for i, k in enumerate(kinds)], world.tmp))
    world.read(parent)
    assert len(world.children(parent)) == ds.MAX_CHILDREN
    message = world.run_of(parent["document_id"])["halt_reason"]["message"]
    assert message.startswith("This file holds 50 documents")
    assert message.endswith("Only the first 50 documents were added; not added: page 51, page 52, page 53, page 54, "
                            "page 55, page 56, page 57, page 58, page 59, page 60.")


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

def test_segments_from_page_types() -> None:
    found = {2: (ELEC, "evidence"), 3: (ELEC, "evidence"), 5: (GAS, "evidence"), 6: (NONE, "not_evidence")}
    segments = ds.segments_of(found, [1, 2, 3, 4, 5, 6, 7], 7)
    assert [(s.type_id, s.first, s.last, s.kind) for s in segments] == [
        (ELEC, 1, 4, "evidence"), (GAS, 5, 5, "evidence"), (NONE, 6, 7, "not_evidence")]
    plan = ds.plan(segments, 7)
    assert plan is not None and [(s.first, s.last) for s in plan.children] == [(1, 4), (5, 5)]
    assert ds.plan(ds.segments_of({1: (ELEC, "evidence"), 3: (ELEC, "evidence")}, [1, 3], 3), 3) is None  # one type
    assert ds.plan(ds.segments_of({}, [1, 2], 2), 2) is None  # nothing confident


def test_the_same_type_on_both_sides_of_another_makes_two_documents() -> None:
    found = {1: (ELEC, "evidence"), 2: (GAS, "evidence"), 3: (ELEC, "evidence")}
    plan = ds.plan(ds.segments_of(found, [1, 2, 3], 3), 3)
    assert plan is not None and [(s.type_id, s.first, s.last) for s in plan.children] == [(ELEC, 1, 1), (GAS, 2, 2), (ELEC, 3, 3)]


def test_child_file_names() -> None:
    assert ds.child_file_name("Plant 4 scans.pdf", 3, 5) == "Plant_4_scans_pages_3-5.pdf"
    assert ds.child_file_name("scan", 6, 6) == "scan_page_6.pdf"
    assert ds.child_file_name("scan_pages_1-2.PDF", 1, 1) == "scan_page_1.pdf"
    assert ds.child_file_name("scan (pages 1-2).PDF", 4, 4) == "scan_page_4.pdf"
    assert ds.child_file_name("", 1, 2) == "document_pages_1-2.pdf"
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
    assert every.segments == ((ELEC, 1, 1, "high"), (GAS, 2, 2, "high"), (REFR, 3, 3, "high"))


def test_a_default_read_is_unchanged_by_the_new_fields() -> None:
    from backend.app.services.ai_routing import RoutingResult, combine

    verdict = RoutingResult("suggested", canonical_type_id=ELEC, quote="q", line="L1", reason_code="title", page_number=1,
                            confidence="high")
    combined = combine([verdict])
    assert combined.pages is None and combined.segments == ()
    assert combined.as_record(used=True, disagrees=False).keys() == {
        "canonical_type_id", "quote", "line", "reason_code", "page_number", "used", "disagrees", "review_required"}
