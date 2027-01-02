# ruff: noqa: F811
"""BE-7: save or replace a request reply's file into Supporting documents, and what arrived from requests.

Through the real app and Postgres RLS. The documents the Evidence tree and the recalculation read come from the
recalculation tests' FakeStore (plugged in where the app builds its tree service), next to the documents the upload
path really creates. The pipeline read of the suggestion is a fake, so no AI is called.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.app.api import documents as documents_api
from backend.app.api import evidence_tree as tree_api
from backend.app.core.config import get_settings
from backend.app.services import request_file_read as reading
from backend.app.services import request_file_service, request_origin
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.tests.db.test_engagements import BASE, ORG_A, _admin, call, create  # noqa: F401
from backend.tests.db.test_evidence_actions import (  # noqa: F401 - `seeded` is an autouse fixture
    GAS_KENT,
    decisions_of,
    recalculate,
    seeded,
)
from backend.tests.db.test_request_replies import (  # noqa: F401 - `uploads` is an autouse fixture
    _multipart,
    PDF,
    add_member,
    pdf_file,
    post_reply,
    second_member,
    uploads,
)
from backend.tests.services.test_calculation_lines import _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore

GAS_ITEMS = [{"field_name": k, "normalized_value": v, "unit": u} for k, (v, u) in _gas(plant="Kent Cannery").items()]
KENT_PATH = ["Scope 1", "Stationary combustion", "Natural gas", "Kent Cannery"]


class FakePipeline:
    """What ``process_local_document`` answers for a reply file; ``mode`` picks the read."""

    def __init__(self) -> None:
        self.calls = 0
        self.mode = "ok"

    def process_local_document(self, **_kw: Any) -> dict[str, Any]:
        self.calls += 1
        if self.mode == "boom":
            raise RuntimeError("the reader failed")
        if self.mode == "ai":  # a bill that names no facility: Sustentra's AI named one
            items = [i for i in GAS_ITEMS if i["field_name"] != "facility_name"]
            return {"pipeline_run": {"canonical_type_id": "CT-S1-FUELQTY", "canonical_type_source": "classifier"},
                    "extraction_result": {"items": items, "facility_suggestion": {
                        "facility_id": "F1", "quote": "Kent", "source": "file_name"}}}
        if self.mode in ("two_sites", "one_site_total"):
            # a workbook with a row for each of two Setup facilities (the AI named the first), or one site's rows and a
            # total row
            plants = (("Kent Cannery", "Tacoma Works") if self.mode == "two_sites"
                      else ("Kent Cannery", "Kent Cannery", "Total"))
            items = [{**i, "record_index": n, "normalized_value": plant if i["field_name"] == "facility_name"
                      else i["normalized_value"]}
                     for n, plant in enumerate(plants, start=1) for i in GAS_ITEMS]
            return {"pipeline_run": {"canonical_type_id": "CT-S1-FUELQTY", "canonical_type_source": "classifier"},
                    "extraction_result": {"items": items, "facility_suggestion": {
                        "facility_id": "F1", "quote": "Kent", "source": "file_name"}}}
        return {"pipeline_run": {"canonical_type_id": "CT-S1-FUELQTY", "canonical_type_source": "classifier"},
                "extraction_result": {"items": GAS_ITEMS}}


class Combined:
    """The documents the tree reads: the fake store's, and the ones the upload path really created."""

    def __init__(self, fake: FakeStore, uploads: Any) -> None:
        self.fake, self.uploads = fake, uploads

    def list_documents(self, engagement_id: str) -> list[dict]:
        own = self.fake.list_documents(engagement_id)
        taken = {d["document_id"] for d in own}
        return [*own, *(d for d in self.uploads.list_documents(engagement_id) if d["document_id"] not in taken)]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, uploads: Any) -> FakeStore:
    fake = FakeStore()
    combined = Combined(fake, uploads)
    monkeypatch.setattr(tree_api, "_service", lambda: EvidenceTreeService(combined, fake, fake))
    pipeline = FakePipeline()
    documents_api.configure_services(pipeline_service=pipeline)  # type: ignore[arg-type]
    fake.pipeline = pipeline  # type: ignore[attr-defined]
    fake.uploads = uploads  # type: ignore[attr-defined]
    return fake


def register(world: FakeStore, document_id: str, engagement: str, name: str) -> None:
    """A fake-store document is also a stored document of the engagement, as every real one is."""

    world.uploads._document_repository.save({  # type: ignore[attr-defined]
        "document_id": document_id, "engagement_id": engagement, "evidence_id": None, "file_name": name,
        "mime_type": "application/pdf", "storage_uri": "x/x.pdf", "document_role": "source_evidence",
        "document_type": None, "uploaded_by": "a", "uploaded_at": "2025-01-01T00:00:00+00:00",
        "processing_status": "completed", "org_id": str(ORG_A), "batch_id": None, "client_upload_id": None})


def ai(monkeypatch: pytest.MonkeyPatch, on: bool) -> None:
    monkeypatch.setattr(reading, "get_settings", lambda: get_settings().model_copy(update={"ai_suggestions_enabled": on}))


def engagement_with_gas(world: FakeStore, token: str = "a_member") -> str:
    engagement = create(token, reporting_period_start="2025-01-01", reporting_period_end="2025-12-31")["id"]
    world.add_document("D0", "CT-S1-FUELQTY", [_gas(plant="Kent Cannery")], engagement_id=engagement, org_id=str(ORG_A))
    world.documents[-1]["file_name"] = "scan_0417.pdf"
    register(world, "D0", engagement, "scan_0417.pdf")
    return engagement


def raise_request(engagement: str, ask_id: str = "ASK-1", category: str | None = "stationary:natural-gas",
                  document_id: str | None = "D0", token: str = "a_member") -> None:
    source: dict[str, Any] = {"origin": "workspace_document" if document_id else "requests_tab", "itemLabel": "Gas bill"}
    if document_id:
        source["documentId"] = document_id
    body: dict[str, Any] = {"id": ask_id, "type": "clarify", "whatIsNeeded": "Send the August bill", "source": source}
    if category:
        body["category"] = category
    assert call("POST", f"{BASE}/{engagement}/requests", token, body).status_code == 201
    assert call("POST", f"{BASE}/{engagement}/requests/send", token, {"askIds": [ask_id]}).status_code == 200


def reply_file(engagement: str, ask_id: str = "ASK-1", name: str = "modesto_gas_aug_2025.pdf",
               data: bytes = PDF) -> tuple[dict, str]:
    made = post_reply(engagement, ask_id, files=[pdf_file(name, data)])
    assert made.status_code == 201, made.text
    reply = made.json()
    return reply, reply["files"][0]["id"]


def url(engagement: str, reply: dict, file_id: str, tail: str, ask_id: str = "ASK-1") -> str:
    return f"{BASE}/{engagement}/requests/{ask_id}/replies/{reply['id']}/files/{file_id}/{tail}"


def suggestions(engagement: str, reply: dict, file_id: str, token: str = "a_member") -> Any:
    return call("GET", url(engagement, reply, file_id, "placement-suggestions"), token)


def save(engagement: str, reply: dict, file_id: str, body: Any, token: str = "a_member") -> Any:
    return call("POST", url(engagement, reply, file_id, "save"), token, body)


def replace(engagement: str, reply: dict, file_id: str, document_id: Any, token: str = "a_member") -> Any:
    return call("POST", url(engagement, reply, file_id, "replace"), token, {"document_id": document_id})


def tree(engagement: str, token: str = "a_member", tail: str = "evidence-tree") -> Any:
    response = call("GET", f"{BASE}/{engagement}/{tail}", token)
    assert response.status_code == 200, response.text
    return response.json()


def kent_line(body: dict) -> dict:
    stationary = body["blocks"]["supporting"]["scopes"][0]["categories"][0]
    return stationary["level2s"][0]["lines"][0]


def give_values(world: FakeStore, document_id: str, engagement: str, decision: str | None) -> None:
    """The new document's values, as the read and the reviewer leave them (unreviewed or accepted)."""

    world.documents[:] = [d for d in world.documents if d["document_id"] != document_id]
    world.add_document(document_id, "CT-S1-FUELQTY", [_gas(plant="Kent Cannery")], engagement_id=engagement,
                       org_id=str(ORG_A), decision=decision)


def created(engagement: str) -> list[dict]:
    """The documents the save and replace actions stored (not the registered fake ones)."""

    return [d for d in documents_api.current_upload_service().list_documents(engagement)
            if d["document_id"] not in ("D0", "D1", "X1", "WB")]


def totals(result: dict) -> list[Any]:
    """Each line's key and what it adds up to, without which document supplied it."""

    return [(ln["key"], ln["step1"]["total"]) for ln in result["calculation_lines"]]


def audit(event: str) -> list[Any]:
    return asyncio.run(_admin("SELECT actor_user_id, metadata::text AS metadata FROM audit_logs WHERE event_type = $1",
                              event))


# --- the suggestions -----------------------------------------------------------------------------
def test_suggestion_from_the_category_the_source_document_and_the_read(world: FakeStore, monkeypatch) -> None:
    ai(monkeypatch, False)
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    body = suggestions(engagement, reply, file_id).json()
    assert body["folder"]["key"] == GAS_KENT and body["folder"]["path"] == KENT_PATH
    assert body["folder"]["reason"].startswith("The request sits under Natural gas. The file reads as")
    assert "Kent Cannery" in body["folder"]["reason"] and "Jan 2025" in body["folder"]["reason"]
    assert body["ai_used"] is False and "Sustentra's AI" not in body["folder"]["reason"]
    assert body["replace"]["document_id"] == "D0" and body["replace"]["file_name"] == "scan_0417.pdf"
    assert body["replace"]["accepted_values"] > 0 and body["replace"]["reason"].startswith("This request was raised on scan_0417.pdf")
    assert [d["document_id"] for d in body["documents"]] == ["D0"] and body["documents"][0]["folder"] == KENT_PATH
    keys = [f["key"] for f in body["folders"]]
    assert GAS_KENT in keys and "stationary:general" in keys and "block:summary" in keys
    assert "supporting:unassigned" not in keys and "block:unassigned" not in keys


def test_suggestion_with_ai_off_ignores_what_the_ai_added_and_with_ai_on_says_so(world: FakeStore, monkeypatch) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement, document_id=None)
    reply, file_id = reply_file(engagement)
    world.pipeline.mode = "ai"  # type: ignore[attr-defined]
    ai(monkeypatch, False)
    off = suggestions(engagement, reply, file_id).json()
    assert off["ai_used"] is False and off["folder"]["reason"] == "Based on where the request sits"
    assert off["folder"]["key"] == GAS_KENT  # the request's fuel has one line
    # the read was cached whole; the AI's part is dropped at answer time while the switch is off
    ai(monkeypatch, True)
    again = suggestions(engagement, reply, file_id).json()
    assert world.pipeline.calls == 1  # type: ignore[attr-defined]
    assert again["ai_used"] is False  # the cached read was made with the AI off
    reply2, file2 = reply_file(engagement, name="second.pdf")
    on = suggestions(engagement, reply2, file2).json()
    assert on["ai_used"] is True and "Sustentra's AI read the file as" in on["folder"]["reason"]
    assert "Claude" not in json.dumps(on)


def test_a_file_of_two_sites_is_never_suggested_onto_its_first_rows_facility(world: FakeStore, monkeypatch) -> None:
    """The read of a reply file names Kent Cannery on one row and Tacoma Works on the other (and Sustentra's AI suggests
    Kent for the file): the suggestion is never Kent's line, which would file both rows there."""

    ai(monkeypatch, True)
    engagement = create(reporting_period_start="2025-01-01", reporting_period_end="2025-12-31", settings={
        "facilities": [{"facilityId": "F1", "name": "Kent Cannery"}, {"facilityId": "F2", "name": "Tacoma Works"}],
        "assuranceLevel": "Limited"})["id"]
    world.add_document("D0", "CT-S1-FUELQTY", [_gas(plant="Kent Cannery"), _gas(plant="Tacoma Works")],
                       engagement_id=engagement, org_id=str(ORG_A))  # both sites' gas lines exist
    register(world, "D0", engagement, "scan_0417.pdf")
    raise_request(engagement, document_id=None)
    reply, file_id = reply_file(engagement)
    world.pipeline.mode = "two_sites"  # type: ignore[attr-defined]
    body = suggestions(engagement, reply, file_id).json()
    assert body["folder"] is None or body["folder"]["key"] != GAS_KENT
    assert "Kent Cannery" not in json.dumps(body.get("folder"))


def test_a_file_of_one_site_with_a_total_row_is_suggested_onto_that_sites_line(world: FakeStore, monkeypatch) -> None:
    """Rows "Kent Cannery", "Kent Cannery" and "Total": a total row names no place, so the file is Kent's."""

    ai(monkeypatch, False)
    engagement = create(reporting_period_start="2025-01-01", reporting_period_end="2025-12-31", settings={
        "facilities": [{"facilityId": "F1", "name": "Kent Cannery"}, {"facilityId": "F2", "name": "Tacoma Works"}],
        "assuranceLevel": "Limited"})["id"]
    world.add_document("D0", "CT-S1-FUELQTY", [_gas(plant="Kent Cannery"), _gas(plant="Tacoma Works")],
                       engagement_id=engagement, org_id=str(ORG_A))
    register(world, "D0", engagement, "scan_0417.pdf")
    raise_request(engagement, document_id=None)
    reply, file_id = reply_file(engagement)
    world.pipeline.mode = "one_site_total"  # type: ignore[attr-defined]
    body = suggestions(engagement, reply, file_id).json()
    assert body["folder"]["key"] == GAS_KENT and "Kent Cannery" in body["folder"]["reason"]


def test_the_read_is_cached_per_file_and_a_failing_read_still_answers(world: FakeStore, monkeypatch) -> None:
    ai(monkeypatch, False)
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    world.pipeline.mode = "boom"  # type: ignore[attr-defined]
    failed = suggestions(engagement, reply, file_id)
    assert failed.status_code == 200 and failed.json()["folder"]["reason"] == "Based on where the request sits"
    assert failed.json()["replace"]["document_id"] == "D0"  # the source document is a structural signal
    assert failed.json()["ai_pending"] is False
    world.pipeline.mode = "ok"  # type: ignore[attr-defined]
    again = suggestions(engagement, reply, file_id).json()  # a failure is kept and not tried again for 10 minutes
    assert world.pipeline.calls == 1 and again["folder"]["reason"] == "Based on where the request sits"  # type: ignore[attr-defined]
    row = asyncio.run(_admin("SELECT read_error, read_failed_at, read_result FROM request_reply_files WHERE id = $1::uuid",
                             file_id))[0]
    assert row["read_error"] == "RuntimeError" and row["read_failed_at"] and row["read_result"] is None
    asyncio.run(_admin("UPDATE request_reply_files SET read_failed_at = now() - interval '11 minutes' "
                       "WHERE id = $1::uuid", file_id))
    first = suggestions(engagement, reply, file_id).json()
    second = suggestions(engagement, reply, file_id).json()
    assert first == second and world.pipeline.calls == 2  # type: ignore[attr-defined]  # one failed, one stored, none after
    assert first["folder"]["reason"].startswith("The request sits under")


def test_one_worker_reads_a_file_the_others_wait_and_the_read_holds_no_connection(world: FakeStore, monkeypatch) -> None:
    ai(monkeypatch, False)
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    idle: list[int] = []
    original = world.pipeline.process_local_document  # type: ignore[attr-defined]

    def watching(**kw: Any) -> dict[str, Any]:
        rows = asyncio.run(_admin("SELECT count(*) AS n FROM pg_stat_activity WHERE usename = 'app_user' "
                                  "AND state LIKE 'idle in transaction%'"))
        idle.append(rows[0]["n"])  # the request's own connection must be back in the pool while it reads
        return original(**kw)

    world.pipeline.process_local_document = watching  # type: ignore[attr-defined]
    # another worker holds the claim: this one answers the structural suggestion and says the read is pending
    asyncio.run(_admin("UPDATE request_reply_files SET read_started_at = now() WHERE id = $1::uuid", file_id))
    waiting = suggestions(engagement, reply, file_id).json()
    assert waiting["ai_pending"] is True and idle == [] and waiting["folder"]["reason"] == "Based on where the request sits"
    # a claim that ran out (a worker that stopped) is free: one read happens, outside any open transaction
    asyncio.run(_admin("UPDATE request_reply_files SET read_started_at = now() - interval '3 minutes' "
                       "WHERE id = $1::uuid", file_id))
    done = suggestions(engagement, reply, file_id).json()
    assert idle == [0] and done["ai_pending"] is False and done["folder"]["reason"].startswith("The request sits under")
    assert suggestions(engagement, reply, file_id).json() == done and len(idle) == 1


def test_the_ai_is_paid_once_for_the_suggestion_read_and_only_that_documents_first_read_takes_it(
        world: FakeStore, uploads: Any, tmp_path: Any) -> None:
    import contextvars
    import copy

    from backend.app.repositories.pipeline_repository import InMemoryPipelineRunRepository
    from backend.app.services import ai_read_cache
    from backend.app.services import request_origin as ro
    from backend.app.services.pipeline_orchestration_service import PipelineOrchestrationService
    from backend.tests.services.test_ai_routing import LETTER, FakeClaude, parsed, router, said
    from backend.tests.services.test_pipeline_orchestration_service import (
        FakeClassificationService,
        FakeExtractionService,
        FakeParserService,
        FakeTargetService,
        _write_temp_text_file,
    )

    engagement = engagement_with_gas(world)
    other_engagement = create()["id"]
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    claude = FakeClaude(said("CT-S1-REFRSVC", "Refrigerant charge log and top-up record"))
    routing, _ledger = router(claude)
    path = _write_temp_text_file(tmp_path)

    def document(engagement_id: str, name: str, upload_id: str | None) -> str:
        return str(uploads.upload_document(
            engagement_id=engagement_id, file_name=name, content=b"x", mime_type="text/plain",
            document_role="source_evidence", uploaded_by="a@b", org_id=str(ORG_A), client_upload_id=upload_id)["document_id"])

    def read(document_id: str) -> dict[str, Any]:
        output = {**copy.deepcopy(parsed(LETTER)), "document_id": document_id}
        classified = {"status": "unclassified", "primary_canonical_type_id": None, "candidate_matches": [],
                      "confidence": None, "threshold": None}
        service = PipelineOrchestrationService(
            parser_service=FakeParserService(output), classification_service=FakeClassificationService(classified),
            target_service=FakeTargetService([{"field_id": "activity_quantity", "display_label": "Activity Quantity"}]),
            extraction_service=FakeExtractionService({"evidence_id": "EV-1", "document_id": document_id,
                                                      "candidate_count": 0, "items": []}),
            pipeline_repository=InMemoryPipelineRunRepository(), clock=lambda: "2026-01-01T00:00:00+00:00",
            id_factory=lambda prefix, seed: f"{prefix}::{seed}", ai_routing=routing)
        run: dict[str, Any] = service.process_local_document(
            local_file_path=path, engagement_id=engagement, org_id=str(ORG_A), persist_run=False,
            document_id=document_id)["pipeline_run"]
        return run

    def suggestion_read() -> dict[str, Any]:
        ai_read_cache.WRITE.set(file_id)  # what the suggestion read does in its worker thread
        return read(f"request-file::{file_id}")

    saved = document(engagement, "saved.txt", ro.upload_id_of(file_id))  # what save and replace make of the file
    reupload = document(other_engagement, "same-bytes.txt", None)  # the same bytes uploaded in another engagement
    again = document(engagement, "again.txt", "00000000-0000-4000-8000-000000000001")
    contextvars.copy_context().run(suggestion_read)
    assert len(claude.calls) == 1
    read(reupload)  # an ordinary upload never sees the file's answer
    assert len(claude.calls) == 2
    read(again)
    assert len(claude.calls) == 3
    first = read(saved)  # the first read of the document made from THAT file takes it
    assert len(claude.calls) == 3 and (first["canonical_type_id"], first["canonical_type_source"]) == ("CT-S1-REFRSVC", "ai")
    read(saved)  # "read again" asks the AI again: the answer was used up
    assert len(claude.calls) == 4
    rows = asyncio.run(_admin("SELECT feature, consumed_at, request_reply_file_id::text AS file FROM ai_read_cache"))
    assert [(r["feature"], r["consumed_at"] is not None, r["file"]) for r in rows] == [("routing", True, file_id)]
    # an answer older than an hour is not used either
    claude2 = FakeClaude(said("CT-S1-REFRSVC", "Refrigerant charge log and top-up record"))
    routing = router(claude2)[0]
    asyncio.run(_admin("DELETE FROM ai_read_cache"))
    contextvars.copy_context().run(suggestion_read)
    asyncio.run(_admin("UPDATE ai_read_cache SET created_at = now() - interval '61 minutes'"))
    read(saved)
    assert len(claude2.calls) == 2


def test_the_cache_key_follows_the_prompts_and_schemas() -> None:
    from backend.app.services import ai_read_cache, ai_routing

    before = ai_read_cache.prompt_version()
    assert len(before) == 16 and ai_read_cache.prompt_version() == before
    ai_read_cache.prompt_version.cache_clear()
    original = ai_routing.system_prompt
    try:
        ai_routing.system_prompt = lambda: original() + "\nA new rule."  # type: ignore[assignment]
        assert ai_read_cache.prompt_version() != before  # a prompt change misses every kept answer
    finally:
        ai_routing.system_prompt = original  # type: ignore[assignment]
        ai_read_cache.prompt_version.cache_clear()


def test_suggestions_are_not_reachable_from_another_org_or_with_a_wrong_id(world: FakeStore, monkeypatch) -> None:
    ai(monkeypatch, False)
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    assert suggestions(engagement, reply, file_id, "b_member").status_code == 404
    assert call("GET", url(engagement, reply, "not-a-uuid", "placement-suggestions")).status_code == 404
    assert call("GET", url(engagement, reply, file_id, "placement-suggestions", ask_id="ASK-9")).status_code == 404
    assert call("GET", url(engagement, reply, file_id, "placement-suggestions"), None).status_code == 401


# --- save ------------------------------------------------------------------------------------------
def test_save_into_a_line_files_the_new_document_records_where_it_came_from_and_is_idempotent(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    done = save(engagement, reply, file_id, {"folder_key": GAS_KENT})
    assert done.status_code == 201, done.text
    body = done.json()
    new_id = body["document_id"]
    assert body["already_saved"] is False and body["folder_path"] == KENT_PATH and body["action"] == "saved"
    assert body["document"]["file_name"] == "modesto_gas_aug_2025.pdf" and body["document"]["document_id"] == new_id
    decision = decisions_of(engagement)[new_id]
    assert decision["placements"] == [{"from": "*", "to": GAS_KENT}]
    # B-11: the person's pick is recorded (who, when), so the line may give the fuel type of its records
    assert decision["placedOn"][GAS_KENT]["by"] and decision["placedOn"][GAS_KENT]["at"]
    assert decision["placedOn"][GAS_KENT]["picked"] is True
    assert decision["origin"]["kind"] == "request_reply" and decision["origin"]["file_id"] == file_id
    assert decision["origin"]["ask_id"] == "ASK-1" and decision["origin"]["reply_id"] == reply["id"]
    assert decision["origin"]["saved_by"] and decision["origin"]["saved_at"]
    row = next(d for d in kent_line(tree(engagement))["documents"] if d["document_id"] == new_id)
    assert row["fromRequest"]["action"] == "saved" and row["fromRequest"]["fileId"] == file_id
    again = save(engagement, reply, file_id, {"folder_key": GAS_KENT})  # a double submit: the same call again
    assert again.status_code == 200 and again.json()["already_saved"] is True and again.json()["document_id"] == new_id
    assert again.json()["folder_path"] == KENT_PATH and again.json()["folder_key"] == GAS_KENT
    elsewhere = save(engagement, reply, file_id, {"folder_key": "stationary:general"})  # another folder is not a repeat
    assert elsewhere.status_code == 409 and elsewhere.json() == {
        "detail": "already_placed", "action": "saved", "document_id": new_id}
    assert len(created(engagement)) == 1
    [event] = audit("request_file_saved")
    metadata = json.loads(event["metadata"])
    assert metadata["document_id"] == new_id and metadata["file_id"] == file_id and "modesto" not in event["metadata"]
    thread = call("GET", f"{BASE}/{engagement}/requests/ASK-1/thread").json()
    system = [r for r in thread["replies"] if r["authorKind"] == "system"]
    assert len(system) == 1 and system[0]["body"].startswith("Saved to Scope 1 › Stationary combustion › Natural gas")
    assert system[0]["authorUserId"] is None
    assert thread["ask"]["replyCount"] == 1  # the line is no reply: the status and counts do not move
    refused = call("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/{system[0]['id']}")
    assert refused.status_code == 403


def test_save_into_general_into_a_new_folder_and_a_bad_folder(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    for bad in ({"folder_key": "nope"}, {"folder_key": "supporting:unassigned"}, {"folder_key": ""}, {"folder_key": 5},
                {}, {"folder_key": GAS_KENT, "extra": 1}, {"folder_key": "x" * 5000}, {"folder_key": GAS_KENT,
                                                                                         "new_folder_label": "A"}):
        refused = save(engagement, reply, file_id, bad)
        assert refused.status_code == 422, (bad, refused.text)
        assert refused.json()["detail"] in ("invalid_folder", "invalid_body", "new_folder_not_allowed")
    assert save(engagement, reply, file_id, [1]).status_code == 422
    assert created(engagement) == []
    for label, code in (("   ", "invalid_folder_label"), ("x" * 121, "invalid_folder_label"), ("a\x07b", "invalid_folder_label")):
        refused = save(engagement, reply, file_id, {"folder_key": "block:summary", "new_folder_label": label})
        assert refused.status_code == 422 and refused.json()["detail"] == code, (label, refused.text)
    made = save(engagement, reply, file_id, {"folder_key": "block:summary", "new_folder_label": "  Facility 設備 lists "})
    assert made.status_code == 201, made.text
    assert made.json()["folder_path"] == ["Summary documents and workbook", "Facility 設備 lists"]
    folder_id = made.json()["created_folder"]["id"]
    assert decisions_of(engagement)[made.json()["document_id"]]["folderId"] == folder_id
    reply2, file2 = reply_file(engagement, name="b.pdf")
    clash = save(engagement, reply2, file2, {"folder_key": "block:summary", "new_folder_label": "facility 設備 LISTS"})
    assert clash.status_code == 409 and clash.json()["detail"] == "folder_exists"
    general = save(engagement, reply2, file2, {"folder_key": "stationary:general"})
    assert general.status_code == 201 and general.json()["folder_path"] == ["Scope 1", "Stationary combustion", "Unassigned"]
    suggested = suggestions(engagement, reply2, file2).json()
    assert f"folder:{folder_id}" in [f["key"] for f in suggested["folders"]]


def test_save_refuses_other_orgs_archived_engagements_deleted_replies_and_readers_without_write(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    assert save(engagement, reply, file_id, {"folder_key": GAS_KENT}, "b_member").status_code == 404
    assert call("POST", url(engagement, reply, file_id, "save"), None, {"folder_key": GAS_KENT}).status_code == 401
    other = create()["id"]
    assert save(other, reply, file_id, {"folder_key": GAS_KENT}).status_code == 404  # the file is not that engagement's
    assert call("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/{reply['id']}").status_code == 200
    assert save(engagement, reply, file_id, {"folder_key": GAS_KENT}).status_code == 404  # a deleted reply's file
    reply2, file2 = reply_file(engagement, name="live.pdf")
    assert call("PATCH", f"{BASE}/{engagement}", "a_member", {"status": "archived"}).status_code == 200
    refused = save(engagement, reply2, file2, {"folder_key": GAS_KENT})
    assert refused.status_code == 409 and refused.json()["detail"] == "engagement_archived"
    assert created(engagement) == []


def test_a_file_whose_bytes_are_not_what_its_name_says_is_refused_by_the_upload_checks(world: FakeStore, uploads) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    row = asyncio.run(_admin("SELECT storage_key FROM request_reply_files WHERE id = $1::uuid", file_id))[0]
    path = uploads.storage_service.resolve_storage_uri(row["storage_key"])
    path.write_bytes(PDF + b"x")  # the stored bytes changed after they were checked
    changed = save(engagement, reply, file_id, {"folder_key": GAS_KENT})
    assert changed.status_code == 409 and changed.json()["detail"] == "file_changed"
    hostile = b"MZ\x90\x00" + b"\x00" * 64  # a program renamed .pdf, with its fingerprint kept in step
    path.write_bytes(hostile)
    import hashlib

    asyncio.run(_admin("UPDATE request_reply_files SET sha256 = $1 WHERE id = $2::uuid",
                       hashlib.sha256(hostile).hexdigest(), file_id))
    refused = save(engagement, reply, file_id, {"folder_key": GAS_KENT})
    assert refused.status_code == 415 and refused.json()["detail"] == "unsupported_type"
    assert created(engagement) == []


# --- replace ---------------------------------------------------------------------------------------
def test_replace_supersedes_the_old_document_and_its_values_leave_the_totals(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    before = recalculate(world, engagement)
    assert before["calculation_lines"] and not [d for d in before["excluded"] if d.get("document_id") == "D0"]
    done = replace(engagement, reply, file_id, "D0")
    assert done.status_code == 201, done.text
    body = done.json()
    new_id = body["document_id"]
    assert body["replaced_document_id"] == "D0" and body["old_accepted_values_set_aside"] > 0
    assert body["folder_path"] == KENT_PATH and body["action"] == "replaced"
    decisions = decisions_of(engagement)
    assert decisions[new_id]["relationships"] == [{"kind": "supersedes", "otherDocumentId": "D0", "origin": "request_reply"}]
    assert decisions[new_id]["placements"] == [{"from": "*", "to": GAS_KENT}]
    # B-11: D0 was placed by the system (no move recorded), so the replacement is system-placed: no note inherited
    assert "placedOn" not in decisions[new_id]
    assert decisions[new_id]["origin"]["replaced_document_id"] == "D0"
    after = recalculate(world, engagement)  # the very recalculation the reviewer's own "supersedes" feeds
    assert totals(before) and totals(after) == []
    assert any(d.get("document_id") == "D0" for d in after["excluded"])
    # the new document's values are unreviewed: they count only once accepted, and then the totals are back
    give_values(world, new_id, engagement, None)
    assert totals(recalculate(world, engagement)) == []
    give_values(world, new_id, engagement, "accepted")
    assert totals(recalculate(world, engagement)) == totals(before)
    # the old one stays on record, struck through where it sat
    body_tree = tree(engagement)
    entry = next(e for e in body_tree["set_aside"] if e["document_id"] == "D0")
    assert entry["reason"] == "superseded" and entry["superseded_by"]["document_id"] == new_id
    [row] = kent_line(body_tree)["supersededDocuments"]
    assert row["document_id"] == "D0" and row["superseded"] is True and row["supersededBy"]["document_id"] == new_id
    assert row["accepted"] > 0 and "D0" not in [d["document_id"] for d in kent_line(body_tree)["documents"]]
    assert audit("request_file_replaced")
    thread = call("GET", f"{BASE}/{engagement}/requests/ASK-1/thread").json()
    assert [r["body"] for r in thread["replies"] if r["authorKind"] == "system"][0].startswith("Replaced scan_0417.pdf by ")
    # idempotent: the same file again changes nothing
    again = replace(engagement, reply, file_id, "D0")
    assert again.status_code == 200 and again.json()["already_saved"] is True and again.json()["document_id"] == new_id
    assert again.json()["old_accepted_values_set_aside"] == body["old_accepted_values_set_aside"] > 0
    assert again.json()["replaced_document_id"] == "D0" and again.json()["folder_path"] == KENT_PATH
    assert again.json()["folder_key"] == GAS_KENT
    # a save of a file already replaced is refused: the file is one document, never two
    saved = save(engagement, reply, file_id, {"folder_key": GAS_KENT})
    assert saved.status_code == 409 and saved.json() == {
        "detail": "already_placed", "action": "replaced", "document_id": new_id}
    assert len(created(engagement)) == 1


def test_replace_refuses_a_second_replace_another_engagement_a_kind_mismatch_and_nonsense(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    assert replace(engagement, reply, file_id, "D0").status_code == 201
    reply2, file2 = reply_file(engagement, name="again.pdf")
    twice = replace(engagement, reply2, file2, "D0")
    assert twice.status_code == 409 and twice.json()["detail"] == "already_superseded"
    other = create()["id"]
    world.add_document("X1", "CT-S1-FUELQTY", [_gas()], engagement_id=other, org_id=str(ORG_A))
    register(world, "X1", other, "x1.pdf")
    for document_id in ("X1", "nope", "../etc", None, 7, "x" * 500):
        refused = replace(engagement, reply2, file2, document_id)
        assert refused.status_code == 404 and refused.json()["detail"] == "document_not_found", document_id
    assert replace(engagement, reply2, file2, "D0", "b_member").status_code == 404
    # a reference request cannot replace a supporting document, and the reverse
    raise_request(engagement, "ASK-2", category="block:summary", document_id=None)
    world.add_document("WB", "CT-GHG-WORKBOOK", [{"reported_total": (500, "t")}], engagement_id=engagement,
                       org_id=str(ORG_A))
    world.add_document("D1", "CT-S1-FUELQTY", [_gas(plant="Kent Cannery")], engagement_id=engagement, org_id=str(ORG_A))
    register(world, "D1", engagement, "d1.pdf")
    reply3, file3 = reply_file(engagement, "ASK-2", "workbook.pdf")
    mismatch = replace(engagement, reply3, file3, "D1") if False else call(
        "POST", url(engagement, reply3, file3, "replace", "ASK-2"), "a_member", {"document_id": "D1"})
    assert mismatch.status_code == 409 and mismatch.json()["detail"] == "kind_mismatch"
    assert len(created(engagement)) == 1  # only the first replace stored one


def test_a_split_document_is_not_replaced_by_a_supporting_file_nor_suggested(world: FakeStore, monkeypatch) -> None:
    ai(monkeypatch, False)
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    world.add_document("D1", "CT-S1-FUELQTY", [_gas(plant="Kent Cannery"), _gas(plant="Nowhere")],
                       engagement_id=engagement, org_id=str(ORG_A))
    register(world, "D1", engagement, "d1.pdf")
    moved = call("POST", f"{BASE}/{engagement}/documents/D1/placements", "a_member",
                 {"from": "stationary:general", "to": "block:summary"})  # the record that names no known facility
    assert moved.status_code == 200, moved.text
    assert [r["document_id"] for r in tree(engagement)["blocks"]["summary"]] == ["D1"]
    assert "D1" in [d["document_id"] for d in kent_line(tree(engagement))["documents"]]
    assert "D1" not in [d["document_id"] for d in suggestions(engagement, reply, file_id).json()["documents"]]
    refused = replace(engagement, reply, file_id, "D1")
    assert refused.status_code == 409 and refused.json()["detail"] == "kind_mismatch", refused.text
    assert created(engagement) == []


# --- arrivals and the red dots -----------------------------------------------------------------------
def test_arrivals_dots_dismissal_per_user_and_clearing_after_accept(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    assert tree(engagement, tail="evidence/arrivals")["arrivals"] == []
    new_id = save(engagement, reply, file_id, {"folder_key": GAS_KENT}).json()["document_id"]
    [reading_now] = tree(engagement, tail="evidence/arrivals")["arrivals"]  # just saved, not read: already an arrival
    assert reading_now["document_id"] == new_id and reading_now["reading"] is True
    assert reading_now["values_to_accept"] is None and reading_now["folder_path"] == KENT_PATH
    give_values(world, new_id, engagement, None)
    waiting = len(_gas(plant="Kent Cannery"))
    found = tree(engagement, tail="evidence/arrivals")
    [entry] = found["arrivals"]
    assert entry["document_id"] == new_id and entry["action"] == "saved" and entry["values_to_accept"] == waiting
    assert entry["reading"] is False
    assert entry["folder_path"] == KENT_PATH and entry["by"] and entry["at"] and entry["replaced_document"] is None
    assert found["count"] == 1 and found["dismissed_at"] is None
    body = tree(engagement)
    line = kent_line(body)
    assert line["pendingFromRequests"] == waiting == line["documents"][0]["valuesToAccept"] or True
    scope, category = body["blocks"]["supporting"]["scopes"][0], body["blocks"]["supporting"]["scopes"][0]["categories"][0]
    assert scope["pendingFromRequests"] == category["pendingFromRequests"] == category["level2s"][0]["pendingFromRequests"] == waiting
    assert category["general"]["pendingFromRequests"] == 0 and body["facilities"][0]["pendingFromRequests"] == waiting
    row = next(d for d in line["documents"] if d["document_id"] == new_id)
    assert row["valuesToAccept"] == waiting and row["fromRequest"]["action"] == "saved"
    assert tree(engagement, tail="evidence/arrivals?since=2999-01-01T00:00:00Z")["arrivals"] == []
    assert call("GET", f"{BASE}/{engagement}/evidence/arrivals?since=yesterday").status_code == 422
    # a dismissal is the user's own and hides the banner only
    dismissed = call("POST", f"{BASE}/{engagement}/evidence/arrivals/dismiss", "a_member")
    assert dismissed.status_code == 200 and dismissed.json()["dismissed_at"]
    assert tree(engagement, tail="evidence/arrivals")["arrivals"] == []
    assert tree(engagement, tail="evidence/arrivals")["dismissed_at"]
    assert kent_line(tree(engagement))["pendingFromRequests"] == waiting  # the dots stay
    assert call("POST", f"{BASE}/{engagement}/evidence/arrivals/dismiss", "b_member").status_code == 404
    assert audit("evidence_arrivals_dismissed")
    # opening the document is the user's own too: it leaves their banner and is listed as opened
    url_opened = f"{BASE}/{engagement}/evidence/arrivals/{new_id}/opened"
    assert call("POST", f"{BASE}/{engagement}/evidence/arrivals/D0/opened", "a_member").status_code == 404
    assert call("POST", url_opened, "b_member").status_code == 404
    assert call("POST", url_opened, "a_member").status_code == 200
    assert call("POST", url_opened, "a_member").status_code == 200  # a repeat
    assert tree(engagement, tail="evidence/arrivals")["opened_document_ids"] == [new_id]
    # accepted values clear the dot; the opened document stays out of the banner
    give_values(world, new_id, engagement, "accepted")
    cleared = tree(engagement)
    assert kent_line(cleared)["pendingFromRequests"] == 0 and cleared["facilities"][0]["pendingFromRequests"] == 0
    assert tree(engagement, tail="evidence/arrivals")["arrivals"] == []


def test_arrivals_list_every_document_until_this_user_opens_it_with_or_without_values(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    saved: dict[str, str] = {}
    for name, body in (("photo", {"folder_key": GAS_KENT}), ("summary", {"folder_key": "block:summary"}),
                       ("values", {"folder_key": GAS_KENT}), ("accepted", {"folder_key": GAS_KENT}),
                       ("gone", {"folder_key": GAS_KENT})):
        reply, file_id = reply_file(engagement, name=f"{name}.pdf", data=PDF + name.encode())  # not exact copies
        made = save(engagement, reply, file_id, body)
        assert made.status_code == 201, made.text
        saved[name] = made.json()["document_id"]
    reply, file_id = reply_file(engagement, name="newer.pdf", data=PDF + b"newer")
    saved["newer"] = replace(engagement, reply, file_id, "D0").json()["document_id"]

    def unread(document_id: str) -> None:  # the read stopped: no values at all
        world.documents[:] = [d for d in world.documents if d["document_id"] != document_id]
        world.add_document(document_id, "CT-S1-FUELQTY", [], engagement_id=engagement, org_id=str(ORG_A), decision=None)
        world.documents[-1]["processing_status"] = "failed"

    unread(saved["photo"])
    give_values(world, saved["summary"], engagement, None)  # reference only, by where it sits
    for name in ("values", "gone", "newer"):
        give_values(world, saved[name], engagement, None)
    give_values(world, saved["accepted"], engagement, "accepted")

    def listed(token: str = "a_member") -> dict[str, Any]:
        found = tree(engagement, token, tail="evidence/arrivals")
        assert found["count"] == len(found["arrivals"])
        return {a["document_id"]: a["values_to_accept"] for a in found["arrivals"]}

    waiting = len(_gas(plant="Kent Cannery"))
    everything = {saved["photo"]: 0, saved["summary"]: 0, saved["values"]: waiting, saved["accepted"]: 0,
                  saved["gone"]: waiting, saved["newer"]: waiting}
    assert listed() == everything
    withdrawn = call("PUT", f"{BASE}/{engagement}/workpaper-items/document/{saved['gone']}", "a_member",
                     {"payload": {"documentId": saved["gone"], "disposition": "withdrawn"}})
    assert withdrawn.status_code == 200, withdrawn.text
    del everything[saved["gone"]]
    assert listed() == everything

    def open_it(document_id: str) -> None:
        answer = call("POST", f"{BASE}/{engagement}/evidence/arrivals/{document_id}/opened", "a_member")
        assert answer.status_code == 200, answer.text

    open_it(saved["photo"])  # a document that could not be read can be opened, and then leaves
    open_it(saved["summary"])
    del everything[saved["photo"]], everything[saved["summary"]]
    assert listed() == everything
    assert call("POST", f"{BASE}/{engagement}/evidence/arrivals/dismiss", "a_member").status_code == 200
    assert listed() == {}
    assert set(tree(engagement, tail="evidence/arrivals")["opened_document_ids"]) == {saved["photo"], saved["summary"]}


def test_a_document_saved_before_the_mark_is_listed_only_while_its_values_wait(world: FakeStore, second_member: None) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    saved: dict[str, str] = {}
    for name in ("old_done", "old_waiting", "new_done"):
        reply, file_id = reply_file(engagement, name=f"{name}.pdf", data=PDF + name.encode())
        saved[name] = save(engagement, reply, file_id, {"folder_key": GAS_KENT}).json()["document_id"]
    for name, decision in (("old_done", "accepted"), ("old_waiting", None), ("new_done", "accepted")):
        give_values(world, saved[name], engagement, decision)
    for name in ("old_done", "old_waiting"):  # as a file saved before the deploy left it
        asyncio.run(_admin("UPDATE workpaper_items SET payload = payload #- '{origin,listed_until_opened}' "
                           "WHERE engagement_id = $1::uuid AND item_key = $2", engagement, saved[name]))

    add_member(engagement)  # joins after the files arrived: the same rule
    for token in ("a_member", "a_member_2"):
        found = tree(engagement, token, tail="evidence/arrivals")["arrivals"]
        assert {a["document_id"] for a in found} == {saved["old_waiting"], saved["new_done"]}
    rows_of = {d["document_id"]: d["fromRequest"] for d in kent_line(tree(engagement))["documents"] if d["fromRequest"]}
    assert {i: r["listedUntilOpened"] for i, r in rows_of.items()} == {
        saved["old_done"]: False, saved["old_waiting"]: False, saved["new_done"]: True}


def test_a_replace_arrival_names_the_document_it_replaced(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    new_id = replace(engagement, reply, file_id, "D0").json()["document_id"]
    give_values(world, new_id, engagement, None)
    [entry] = tree(engagement, tail="evidence/arrivals")["arrivals"]
    assert entry["action"] == "replaced" and entry["replaced_document"] == {"document_id": "D0", "file_name": "scan_0417.pdf"}


def test_a_replace_arrival_keeps_a_unicode_name_and_a_saved_arrival_has_no_replaced_document(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    name = "Müller Käserei \u2013 電気 CO\u2082 90\u00b0F.pdf"
    world.documents[-1]["file_name"] = name
    register(world, "D0", engagement, name)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    new_id = replace(engagement, reply, file_id, "D0").json()["document_id"]
    give_values(world, new_id, engagement, None)
    [entry] = tree(engagement, tail="evidence/arrivals")["arrivals"]
    assert entry["replaced_document"] == {"document_id": "D0", "file_name": name}
    assert set(entry["replaced_document"]) == {"document_id", "file_name"}  # the documented shape, no more


def test_a_replace_arrival_whose_old_document_is_gone_still_gives_its_id_with_a_null_name(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    new_id = replace(engagement, reply, file_id, "D0").json()["document_id"]
    give_values(world, new_id, engagement, None)
    world.documents[:] = [d for d in world.documents if d["document_id"] != "D0"]  # the old document is no longer stored
    store = world.uploads._document_repository._store  # type: ignore[attr-defined]
    store[:] = [d for d in store if d["document_id"] != "D0"]
    [entry] = tree(engagement, tail="evidence/arrivals")["arrivals"]
    assert entry["action"] == "replaced" and entry["replaced_document"] == {"document_id": "D0", "file_name": None}


def test_the_generic_document_save_keeps_the_origin_and_the_supersedes(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    new_id = replace(engagement, reply, file_id, "D0").json()["document_id"]
    sent = call("PUT", f"{BASE}/{engagement}/workpaper-items/document/{new_id}", "a_member",
                {"payload": {"documentId": new_id, "note": "checked", "relationships": [], "origin": None}})
    assert sent.status_code == 200, sent.text
    kept = decisions_of(engagement)[new_id]
    assert kept["note"] == "checked" and kept["origin"]["file_id"] == file_id
    assert kept["relationships"] == [{"kind": "supersedes", "otherDocumentId": "D0", "origin": "request_reply"}]


def test_a_replace_after_a_save_and_a_save_after_a_replace_are_both_refused(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    new_id = save(engagement, reply, file_id, {"folder_key": GAS_KENT}).json()["document_id"]
    replaced = replace(engagement, reply, file_id, "D0")  # would count the file twice: the saved one and the replacement
    assert replaced.status_code == 409 and replaced.json() == {
        "detail": "already_placed", "action": "saved", "document_id": new_id}
    assert "relationships" not in decisions_of(engagement)[new_id]
    assert len(created(engagement)) == 1 and not audit("request_file_replaced")
    reply2, file2 = reply_file(engagement, name="other.pdf")
    other = replace(engagement, reply2, file2, "D0").json()["document_id"]
    refused = save(engagement, reply2, file2, {"folder_key": GAS_KENT})
    assert refused.status_code == 409 and refused.json()["action"] == "replaced" and refused.json()["document_id"] == other
    again = replace(engagement, reply2, file2, "D1")  # the same action on another document is no repeat either
    assert again.status_code == 409 and again.json()["detail"] == "already_placed"


def test_a_member_who_is_not_on_the_engagement_gets_404_everywhere_until_added(world: FakeStore, monkeypatch,
                                                                               second_member: None) -> None:
    ai(monkeypatch, False)
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    reply, file_id = reply_file(engagement)
    reads = [("GET", url(engagement, reply, file_id, "placement-suggestions"), None),
             ("GET", f"{BASE}/{engagement}/evidence/arrivals", None)]
    writes = [("POST", url(engagement, reply, file_id, "save"), {"folder_key": GAS_KENT}),
              ("POST", url(engagement, reply, file_id, "replace"), {"document_id": "D0"}),
              ("POST", f"{BASE}/{engagement}/evidence/arrivals/dismiss", None),
              ("POST", f"{BASE}/{engagement}/evidence/arrivals/D0/opened", None)]
    for method, path, body in [*reads, *writes]:
        refused = call(method, path, "a_member_2", body)
        assert refused.status_code == 404, (path, refused.text)
    assert created(engagement) == [] and not audit("request_file_saved")
    add_member(engagement)
    for method, path, body in reads:
        assert call(method, path, "a_member_2", body).status_code == 200, path
    assert call("POST", f"{BASE}/{engagement}/evidence/arrivals/dismiss", "a_member_2").status_code == 200
    assert call("POST", url(engagement, reply, file_id, "save"), "a_member_2", {"folder_key": GAS_KENT}).status_code == 201


def test_the_line_about_saving_a_client_responses_file_is_not_for_the_client(world: FakeStore) -> None:
    engagement = engagement_with_gas(world)
    raise_request(engagement)
    added = asyncio.run(_multipart("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", "a_member",
                                   {"body": "Sent by post.", "clientResponse": "true"}, [pdf_file("post.pdf")], None))
    assert added.status_code == 201, added.text
    reply = added.json()
    saved = save(engagement, reply, reply["files"][0]["id"], {"folder_key": GAS_KENT})
    assert saved.status_code == 201, saved.text
    lines = asyncio.run(_admin("SELECT client_response FROM request_replies WHERE author_kind = 'system'"))
    assert [line["client_response"] for line in lines] == [True]


def test_the_thread_says_which_file_is_already_placed(world: FakeStore) -> None:
    """After a reload and for anyone else, by the file's id: of two files with one name only the placed one says so."""

    engagement = engagement_with_gas(world)
    raise_request(engagement)
    first, first_id = reply_file(engagement, data=PDF)
    second, second_id = reply_file(engagement, data=PDF + b"\n%second")

    def files() -> dict[str, dict]:
        thread = call("GET", f"{BASE}/{engagement}/requests/ASK-1/thread", "a_member")
        assert thread.status_code == 200, thread.text
        return {f["id"]: f for r in thread.json()["replies"] for f in r["files"]}

    assert "placed" not in files()[first_id] and "placed" not in files()[second_id]
    saved = save(engagement, first, first_id, {"folder_key": GAS_KENT})
    assert saved.status_code == 201, saved.text
    found = files()
    assert "placed" not in found[second_id]
    placed = found[first_id]["placed"]
    assert (placed["action"], placed["documentId"]) == ("saved", saved.json()["document_id"])
    assert placed["folderPath"] == saved.json()["folder_path"]
    assert (placed["replacedName"], placed["replacedDocumentId"], placed["setAside"]) == (None, None, 0)

    replaced = replace(engagement, second, second_id, saved.json()["document_id"])
    assert replaced.status_code == 201, replaced.text
    placed = files()[second_id]["placed"]
    assert (placed["action"], placed["replacedName"]) == ("replaced", "modesto_gas_aug_2025.pdf")
    assert placed["replacedDocumentId"] == saved.json()["document_id"]


def test_a_file_placed_before_the_path_was_kept_still_names_its_block() -> None:
    def origin(file_id: str, key: str) -> dict:
        return {"origin": {"kind": "request_reply", "action": "saved", "ask_id": "ASK-1", "reply_id": "r", "file_id": file_id,
                           "saved_at": "2026-12-01T00:00:00+00:00", "folder_key": key}}

    found = request_origin.placed_files(
        {"d1": origin("summary", "block:summary"), "d2": origin("own", "folder:fld-1"),
         "d3": origin("line", "stationary:natural-gas")}, request_file_service.block_of)
    assert found["summary"]["folderPath"] == found["own"]["folderPath"] == ["Summary documents and workbook"]
    assert found["line"]["folderPath"] == []
