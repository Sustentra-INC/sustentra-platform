"""DB-5: when Sustentra's AI double-check reads another type than the rules did, every value of that read carries
``type_unconfirmed`` (bulk accept leaves them) until a person confirms the type. Fake client, fake ledger, in memory:
no network, no database, no paid call."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from backend.app.repositories.extraction_result_repository import InMemoryExtractionResultRepository
from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
from backend.app.repositories.type_confirmation_repository import (
    InMemoryTypeConfirmationRepository,
    JsonlTypeConfirmationRepository,
)
from backend.app.services import review_bulk_service as bulk
from backend.app.services.ai_routing import AiRouting, RoutingResult
from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
from backend.app.services.type_confirmation import TYPE_UNCONFIRMED, hold_values, lift_confirmed
from backend.tests.services.test_ai_routing import (
    LETTER,
    ORG,
    TARGETS,
    FakeClaude,
    FakeLedger,
    parsed,
    said,
    settings,
)
from backend.tests.services.test_pipeline_orchestration_service import (
    FakeClassificationService,
    FakeExtractionService,
    FakeParserService,
    FakeTargetService,
    _write_temp_text_file,
)

FUEL, REFR, ELEC = "CT-S1-FUELQTY", "CT-S1-REFRSVC", "CT-S2-ELEC"
OTHER_ORG = "bbbbbbbb-0000-0000-0000-0000000000c4"


def _items(doc: str = "DOC-1") -> list[dict[str, Any]]:
    return [
        {"candidate_id": f"candidate::EV-1::{doc}::activity_quantity", "evidence_id": "EV-1", "document_id": doc,
         "field_name": "activity_quantity", "display_label": "Activity Quantity", "raw_value": "100",
         "normalized_value": 100.0, "unit": "gal", "validation_flags": ["unit_converted"],
         "source_reference": {"document_id": doc, "page_number": 1, "text_snippet": "100 gal"}},
        {"candidate_id": f"candidate::EV-1::{doc}::fuel_type", "evidence_id": "EV-1", "document_id": doc,
         "field_name": "fuel_type", "display_label": "Fuel Type", "raw_value": "diesel",
         "normalized_value": "diesel", "unit": None, "validation_flags": [],
         "source_reference": {"document_id": doc, "page_number": 1, "text_snippet": "diesel"}},
        *({"candidate_id": f"candidate::EV-1::{doc}::{name}", "evidence_id": "EV-1", "document_id": doc,
           "field_name": name, "display_label": name, "raw_value": day, "normalized_value": day, "unit": None,
           "validation_flags": [], "source_reference": {"document_id": doc, "page_number": 1, "text_snippet": day}}
          for name, day in (("service_period_start", "2025-01-01"), ("service_period_end", "2025-01-31")))]


def _service(router: Any, *, store: Any | None = None, items: list[dict[str, Any]] | None = None,
             primary: str = FUEL) -> PipelineOrchestrationService:
    classified = {"status": "classified", "primary_canonical_type_id": primary, "candidate_matches": [],
                  "confidence": 0.9, "threshold": 0.5}
    result = {"evidence_id": "EV-1", "document_id": "DOC-1", "candidate_count": len(items or _items()),
              "items": items if items is not None else _items()}
    return PipelineOrchestrationService(
        parser_service=FakeParserService(parsed(LETTER)), classification_service=FakeClassificationService(classified),
        target_service=FakeTargetService(TARGETS), extraction_service=FakeExtractionService(result),
        pipeline_repository=InMemoryPipelineRunRepository(),
        extraction_result_repository=InMemoryExtractionResultRepository(),
        type_confirmation_store=store, clock=lambda: "2026-01-01T00:00:00+00:00",
        id_factory=lambda prefix, seed: f"{prefix}::{seed}", ai_routing=router)


def _router(claude: FakeClaude | None, **over: Any) -> AiRouting:
    return AiRouting(settings=settings(s1_ai_routing_shadow=True, **over), client_factory=lambda s: claude,
                     ledger=FakeLedger())


def _read(service: PipelineOrchestrationService, tmp_path: Any, **kw: Any) -> dict[str, Any]:
    return service.process_local_document(
        local_file_path=_write_temp_text_file(tmp_path), engagement_id="ENG-1", org_id=ORG, document_id="DOC-1",
        evidence_id="EV-1", persist_run=True, **kw)


def _flags(result: dict[str, Any]) -> list[list[str]]:
    return [list(i["validation_flags"]) for i in result["extraction_result"]["items"]]


DISAGREES = said(REFR, "Refrigerant charge log and top-up record")
AGREES = said(FUEL, "Refrigerant charge log and top-up record")


def test_a_disagreement_holds_every_value_and_keeps_the_warning_and_the_record(tmp_path: Any) -> None:
    out = _read(_service(_router(FakeClaude(DISAGREES))), tmp_path)
    run = out["pipeline_run"]
    assert (run["canonical_type_id"], run["canonical_type_source"]) == (FUEL, "classifier")  # the type never changes
    assert _flags(out) == [["unit_converted", TYPE_UNCONFIRMED], [TYPE_UNCONFIRMED], [TYPE_UNCONFIRMED], [TYPE_UNCONFIRMED]]
    (warning,) = [w for w in run["warnings"] if w.startswith("ai_type_disagrees")]
    assert warning == (f"ai_type_disagrees: the rules chose {FUEL}, Sustentra's AI read the document as {REFR}. "
                       "The type was not changed.")
    assert run["ai_routing"]["disagrees"] is True and run["ai_routing"]["used"] is False


def test_the_stored_result_carries_the_flag(tmp_path: Any) -> None:
    service = _service(_router(FakeClaude(DISAGREES)))
    _read(service, tmp_path)
    (stored,) = service._extraction_result_repository.list_by_document("DOC-1")
    assert all(TYPE_UNCONFIRMED in i["validation_flags"] for i in stored["items"])


def test_the_flag_is_not_informational_so_bulk_accept_leaves_the_values_then_takes_them_once_confirmed(
        tmp_path: Any) -> None:
    store = InMemoryTypeConfirmationRepository()
    service = _service(_router(FakeClaude(DISAGREES)), store=store)
    _read(service, tmp_path)
    assert TYPE_UNCONFIRMED not in bulk.INFORMATIONAL_FLAGS
    held = service.list_extraction_results_by_document("DOC-1")
    plan = bulk.plan_accept_all(held, [], document_id="DOC-1", evidence_id="EV-1")
    assert plan.count == 0 and [s["reason"] for s in plan.skipped] == ["flagged"] * 4
    assert plan.skipped[0]["warning_codes"] == [TYPE_UNCONFIRMED]  # the informational flag is not listed
    # a person confirms the type: the same stored results are served without the hold
    store.confirm(org_id=ORG, engagement_id="ENG-1", document_id="DOC-1", canonical_type_id=FUEL, confirmed_by="a@x.test")
    lifted = service.list_extraction_results_by_document("DOC-1")
    plan = bulk.plan_accept_all(lifted, [], document_id="DOC-1", evidence_id="EV-1")
    assert plan.count == 4 and plan.skipped == []
    assert [i["validation_flags"] for i in lifted[-1]["items"]] == [["unit_converted"], [], [], []]
    # the stored record is untouched (add-only)
    (stored,) = service._extraction_result_repository.list_by_document("DOC-1")
    assert all(TYPE_UNCONFIRMED in i["validation_flags"] for i in stored["items"])


def test_agreement_adds_no_flag(tmp_path: Any) -> None:
    out = _read(_service(_router(FakeClaude(AGREES))), tmp_path)
    assert _flags(out) == [["unit_converted"], [], [], []] and "ai_routing" not in out["pipeline_run"]


def test_a_double_check_that_stopped_in_the_document_is_not_a_disagreement(tmp_path: Any) -> None:
    class PartialRouting(AiRouting):
        def suggest(self, *a: Any, **k: Any) -> RoutingResult:
            return RoutingResult("suggested", canonical_type_id=REFR, quote="q", line="L2", reason_code="title",
                                 page_number=1, not_read="pages 5 to 9", parts_read=1)

    routing = PartialRouting(settings=settings(s1_ai_routing_shadow=True), client_factory=lambda s: None,
                             ledger=FakeLedger())
    out = _read(_service(routing), tmp_path)
    assert _flags(out) == [["unit_converted"], [], [], []]  # no flag for a read in part
    record = out["pipeline_run"]["ai_routing"]  # recorded as incomplete, never as a disagreement
    assert record["incomplete"] is True and record["disagrees"] is False
    assert not any(w.startswith("ai_type_disagrees") for w in out["pipeline_run"]["warnings"])

    class StillReading(PartialRouting):
        def suggest(self, *a: Any, **k: Any) -> RoutingResult:
            return RoutingResult("suggested", canonical_type_id=REFR, quote="q", line="L2", reason_code="title",
                                 not_read="pages 5 to 9", reading=True)

    out = _read(_service(StillReading(settings=settings(s1_ai_routing_shadow=True), client_factory=lambda s: None,
                                      ledger=FakeLedger())), tmp_path)
    assert _flags(out) == [["unit_converted"], [], [], []]


def test_a_failed_or_skipped_double_check_adds_no_flag_and_keeps_the_note(tmp_path: Any) -> None:
    for routing in (_router(FakeClaude(fail=True)), _router(FakeClaude(DISAGREES), ai_monthly_cap_usd=0.0)):
        out = _read(_service(routing), tmp_path)
        assert _flags(out) == [["unit_converted"], [], [], []]
        assert any(w.startswith("ai_double_check_skipped") for w in out["pipeline_run"]["warnings"])


def test_with_the_setting_off_no_call_is_made_and_the_run_is_unchanged(tmp_path: Any) -> None:
    class MustNotBeAsked:
        def __call__(self, s: Any) -> Any:
            raise AssertionError("the client must not be built when the double-check is off")

    off = AiRouting(settings=settings(s1_ai_routing_shadow=False), client_factory=MustNotBeAsked(), ledger=FakeLedger())
    with_router = _read(_service(off), tmp_path)
    default = _read(_service(None), tmp_path)
    assert _flags(with_router) == _flags(default) == [["unit_converted"], [], [], []]
    assert with_router["pipeline_run"]["warnings"] == default["pipeline_run"]["warnings"]


def test_a_person_choosing_another_type_never_runs_the_check_so_no_flag(tmp_path: Any) -> None:
    claude = FakeClaude(DISAGREES)
    out = _read(_service(_router(claude)), tmp_path, canonical_type_id_override=ELEC)
    assert claude.calls == [] and _flags(out) == [["unit_converted"], [], [], []]


def test_a_re_read_as_the_same_type_stays_confirmed_and_another_type_does_not(tmp_path: Any) -> None:
    store = InMemoryTypeConfirmationRepository()
    store.confirm(org_id=ORG, engagement_id="ENG-1", document_id="DOC-1", canonical_type_id=FUEL, confirmed_by="a@x.test")
    service = _service(_router(FakeClaude(DISAGREES)), store=store)
    out = _read(service, tmp_path)  # a re-read as FUEL: confirmed, no flag stored
    assert _flags(out) == [["unit_converted"], [], [], []]
    (stored,) = service._extraction_result_repository.list_by_document("DOC-1")
    assert not any(TYPE_UNCONFIRMED in i["validation_flags"] for i in stored["items"])
    # another type (the rules now say the other one): not confirmed
    other = _service(_router(FakeClaude(said(FUEL, "Refrigerant charge log and top-up record"))), store=store,
                     primary=REFR)
    out = _read(other, tmp_path)
    assert _flags(out) == [["unit_converted", TYPE_UNCONFIRMED], [TYPE_UNCONFIRMED], [TYPE_UNCONFIRMED], [TYPE_UNCONFIRMED]]


def test_a_confirmation_of_another_organization_never_lifts_the_hold() -> None:
    store = InMemoryTypeConfirmationRepository()
    store.confirm(org_id=OTHER_ORG, engagement_id="ENG-9", document_id="DOC-1", canonical_type_id=FUEL, confirmed_by="b@x.test")
    record = {"document_id": "DOC-1", "org_id": ORG, "canonical_type_id": FUEL,
              "items": hold_values({"items": _items()})["items"]}
    (out,) = lift_confirmed([record], store)
    assert all(TYPE_UNCONFIRMED in i["validation_flags"] for i in out["items"])


def test_a_lookup_that_fails_leaves_the_hold_on() -> None:
    class Broken:
        def confirmed_pairs(self, *a: Any) -> Any:
            raise RuntimeError("database down")

    record = {"document_id": "DOC-1", "org_id": ORG, "canonical_type_id": FUEL,
              "items": hold_values({"items": _items()})["items"]}
    (out,) = lift_confirmed([record], Broken())
    assert all(TYPE_UNCONFIRMED in i["validation_flags"] for i in out["items"])


def test_hold_values_never_changes_its_input_and_is_idempotent() -> None:
    result = {"items": _items(), "candidate_count": 2}
    before = copy.deepcopy(result)
    once = hold_values(result)
    assert result == before
    assert hold_values(once) == once and _count(once) == 4
    assert hold_values({"items": []}) == {"items": []}
    odd = hold_values({"items": [{"candidate_id": "x", "validation_flags": None}, "not a dict"]})
    assert odd["items"] == [{"candidate_id": "x", "validation_flags": [TYPE_UNCONFIRMED]}, "not a dict"]


def _count(result: dict[str, Any]) -> int:
    return sum(i["validation_flags"].count(TYPE_UNCONFIRMED) for i in result["items"])


@pytest.mark.parametrize("kind", ["memory", "jsonl"])
def test_the_store_keeps_the_first_confirmation_and_never_a_second(tmp_path: Any, kind: str) -> None:
    store: Any = InMemoryTypeConfirmationRepository() if kind == "memory" else JsonlTypeConfirmationRepository(
        tmp_path / "t.jsonl")
    row, created = store.confirm(org_id=ORG, engagement_id="ENG-1", document_id="D", canonical_type_id=FUEL,
                                 confirmed_by="first@x.test")
    again, created_again = store.confirm(org_id=ORG, engagement_id="ENG-1", document_id="D", canonical_type_id=FUEL,
                                         confirmed_by="second@x.test")
    assert created is True and created_again is False and again["confirmed_by"] == "first@x.test"
    assert again["confirmed_at"] == row["confirmed_at"]
    store.confirm(org_id=ORG, engagement_id="ENG-1", document_id="D", canonical_type_id=ELEC, confirmed_by="a@x.test")
    assert store.confirmed_pairs(ORG, ["D", "E"]) == {("D", FUEL), ("D", ELEC)}
    assert store.confirmed_pairs(OTHER_ORG, ["D"]) == set() and store.get(OTHER_ORG, "D", FUEL) is None
    assert store.get(ORG, "D", FUEL)["confirmed_by"] == "first@x.test"  # type: ignore[index]
    assert store.confirmed_pairs(ORG, []) == set()


def test_include_flagged_never_lifts_the_hold_only_a_confirmation_does(tmp_path: Any) -> None:
    store = InMemoryTypeConfirmationRepository()
    service = _service(_router(FakeClaude(DISAGREES)), store=store)
    _read(service, tmp_path)
    for include in (False, True):
        plan = bulk.plan_accept_all(service.list_extraction_results_by_document("DOC-1"), [], include_flagged=include,
                                    document_id="DOC-1", evidence_id="EV-1")
        assert plan.count == 0 and all(s["reason"] == "flagged" for s in plan.skipped)
        assert plan.skipped[0]["warning_codes"] == [TYPE_UNCONFIRMED]
    store.confirm(org_id=ORG, engagement_id="ENG-1", document_id="DOC-1", canonical_type_id=FUEL, confirmed_by="a@x.test")
    plan = bulk.plan_accept_all(service.list_extraction_results_by_document("DOC-1"), [], include_flagged=True,
                                document_id="DOC-1", evidence_id="EV-1")
    assert plan.count == 4


def test_the_double_check_is_compared_with_the_type_the_read_ends_as(tmp_path: Any) -> None:
    class Narrowing(FakeTargetService):
        def get_targets_for_classification_result(self, *a: Any, **k: Any) -> Any:
            return [{"field_id": "activity_quantity", "display_label": "Activity Quantity", "canonical_type_id": ELEC}]

    def run(ai_type: str) -> dict[str, Any]:
        classified = {"status": "classified", "primary_canonical_type_id": "CT-X-A", "candidate_matches": [],
                      "confidence": 0.9, "threshold": 0.5}
        service = PipelineOrchestrationService(
            parser_service=FakeParserService(parsed(LETTER)), classification_service=FakeClassificationService(classified),
            target_service=Narrowing(TARGETS), extraction_service=FakeExtractionService(
                {"evidence_id": "EV-1", "document_id": "DOC-1", "candidate_count": 1, "items": _items()}),
            pipeline_repository=InMemoryPipelineRunRepository(),
            extraction_result_repository=InMemoryExtractionResultRepository(),
            clock=lambda: "2026-01-01T00:00:00+00:00", id_factory=lambda p, s: f"{p}::{s}",
            ai_routing=_router(FakeClaude(said(ai_type, "Refrigerant charge log and top-up record"))))
        return _read(service, tmp_path)

    agrees = run(ELEC)  # the run reads as ELEC, and the AI says ELEC: no disagreement, no hold
    assert agrees["pipeline_run"]["canonical_type_id"] == ELEC and "ai_routing" not in agrees["pipeline_run"]
    assert _flags(agrees) == [["unit_converted"], [], [], []]
    differs = run(REFR)  # the AI differs from the final type, not from the first match
    assert differs["pipeline_run"]["canonical_type_id"] == ELEC
    assert _flags(differs)[0] == ["unit_converted", TYPE_UNCONFIRMED]
    assert any(f"the rules chose {ELEC}," in w for w in differs["pipeline_run"]["warnings"])
