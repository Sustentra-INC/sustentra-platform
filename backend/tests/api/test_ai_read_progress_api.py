"""RD-1 over the API: the live "read in part" state (``ai_read``) on the processing-run and document responses.
Additive fields: a run or document whose AI reads kept no progress looks exactly as before."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from backend.app.api import documents as documents_api
from backend.app.repositories.ai_read_repository import InMemoryAiReadRepository
from backend.app.services import ai_read_progress as arp
from backend.tests.api.conftest import ORG_A, ORG_B
from backend.tests.api.test_processing_runs import assert_contract, env, queued, runs_url  # noqa: F401  (fixtures)


@pytest.fixture
def store(env: dict) -> InMemoryAiReadRepository:  # noqa: F811
    kept = InMemoryAiReadRepository()
    documents_api.current_pipeline_service()._ai_progress_store = kept
    return kept


def open_read(store: InMemoryAiReadRepository, run: dict, feature: str, total: int, done: int = 0) -> Any:
    state = store.open(org_id=str(ORG_A), engagement_id="ENG-1", run_id=run["run_id"], document_id=run["document_id"],
                       feature=feature, digest="d", parts_total=total, header=None)
    for index in range(1, done + 1):
        assert store.claim_part(state, index, "w", 60)
        assert store.commit_part(state, index, "w", {"found": [], "dropped": {}}, 4_000)
    return state


def test_a_run_and_its_document_say_how_far_the_read_is(env: dict, store: InMemoryAiReadRepository) -> None:  # noqa: F811
    doc = env["upload"]()
    run = env["client"].post(runs_url(doc), json={}).json()
    assert "ai_read" not in run  # nothing kept progress: the response is as before
    assert "ai_read" not in env["client"].get(f"/v1/documents/{doc['document_id']}").json()

    open_read(store, run, arp.EXTRACTION, total=40, done=12)
    open_read(store, run, arp.ROUTING, total=3, done=3)
    expected = {"state": "reading", "parts_done": 12, "parts_total": 40, "stop_reason": None, "stop_reason_text": None,
                "features": [
                    {"feature": "routing", "state": "complete", "parts_done": 3, "parts_total": 3,
                     "stop_reason": None, "stop_reason_text": None},
                    {"feature": "extraction", "state": "reading", "parts_done": 12, "parts_total": 40,
                     "stop_reason": None, "stop_reason_text": None}]}
    got = assert_contract(env["client"].get(f"/v1/processing-runs/{run['run_id']}").json())
    assert got["ai_read"] == expected
    listed = env["client"].get("/v1/engagements/ENG-1/processing-runs").json()["items"]
    assert [assert_contract(i)["ai_read"] for i in listed] == [expected]
    assert env["client"].get(f"/v1/documents/{doc['document_id']}").json()["ai_read"] == expected
    in_list = env["client"].get("/v1/engagements/ENG-1/documents").json()["items"]
    assert [d["ai_read"] for d in in_list if d["document_id"] == doc["document_id"]] == [expected]


def test_a_read_stopped_by_the_limit_is_final_and_says_why(env: dict, store: InMemoryAiReadRepository) -> None:  # noqa: F811
    doc = env["upload"]()
    run = env["client"].post(runs_url(doc), json={}).json()
    state = open_read(store, run, arp.EXTRACTION, total=40, done=5)
    assert store.finish(state, "w", "stopped", arp.LIMIT)
    view = assert_contract(env["client"].get(f"/v1/processing-runs/{run['run_id']}").json())["ai_read"]
    assert (view["state"], view["stop_reason"], view["parts_done"], view["parts_total"]) == ("stopped", "limit", 5, 40)
    assert view["stop_reason_text"] == "this month's limit on Sustentra's AI and scans is reached"


def test_a_read_stopped_by_the_documents_own_limit_says_so_and_matches_the_schema(env: dict, store: InMemoryAiReadRepository) -> None:  # noqa: F811
    doc = env["upload"]()
    run = env["client"].post(runs_url(doc), json={}).json()
    state = open_read(store, run, arp.EXTRACTION, total=40, done=5)
    assert store.finish(state, "w", "stopped", arp.DOCUMENT_LIMIT)
    got = assert_contract(env["client"].get(f"/v1/processing-runs/{run['run_id']}").json())["ai_read"]
    assert (got["state"], got["stop_reason"]) == ("stopped", "document_limit")
    assert got["stop_reason_text"] == "the limit on Sustentra's AI for one document is reached"
    assert got["features"][0]["stop_reason"] == "document_limit"  # the per-feature enum accepts it too


def test_another_orgs_run_and_document_are_404_not_the_progress(env: dict, store: InMemoryAiReadRepository) -> None:  # noqa: F811
    doc = env["upload"]()
    run = env["client"].post(runs_url(doc), json={}).json()
    open_read(store, run, arp.EXTRACTION, total=40, done=12)
    client, act_as = env["client"], env["act_as"]
    act_as("org_member", ORG_B)
    assert client.get(f"/v1/processing-runs/{run['run_id']}").status_code == 404
    assert client.get(f"/v1/documents/{doc['document_id']}").status_code == 404
    assert client.get("/v1/engagements/ENG-1/processing-runs").json()["items"] == []
    assert client.get("/v1/engagements/ENG-1/documents").json()["items"] == []


def test_a_progress_store_that_cannot_be_read_never_fails_the_response(env: dict) -> None:  # noqa: F811
    class Broken:
        def summaries_by_runs(self, ids: list[str]) -> Any:
            raise RuntimeError("database went away")

        summaries_by_documents = summaries_by_runs

    doc = env["upload"]()
    run = env["client"].post(runs_url(doc), json={}).json()
    documents_api.current_pipeline_service()._ai_progress_store = Broken()
    got = env["client"].get(f"/v1/processing-runs/{run['run_id']}")
    assert got.status_code == 200 and "ai_read" not in got.json()
    shown = env["client"].get(f"/v1/documents/{doc['document_id']}")
    assert shown.status_code == 200 and "ai_read" not in shown.json()
    assert env["client"].get("/v1/engagements/ENG-1/documents").status_code == 200


def outcomes(env: dict, doc: dict, run: dict) -> list[str]:  # noqa: F811
    client = env["client"]
    listed = client.get("/v1/engagements/ENG-1/processing-runs").json()["items"]
    in_list = client.get("/v1/engagements/ENG-1/documents").json()["items"]
    return [client.get(f"/v1/processing-runs/{run['run_id']}").json()["read_outcome"],
            [i["read_outcome"] for i in listed if i["run_id"] == run["run_id"]][0],
            client.get(f"/v1/documents/{doc['document_id']}").json()["read_outcome"],
            [d["read_outcome"] for d in in_list if d["document_id"] == doc["document_id"]][0]]


def test_a_run_queued_between_passes_with_saved_progress_says_reading(env: dict, queued: None, store: InMemoryAiReadRepository) -> None:  # noqa: F811
    doc = env["upload"]()
    run = env["client"].post(runs_url(doc), json={}).json()
    assert run["status"] == "queued"
    assert outcomes(env, doc, run) == ["queued"] * 4  # fresh: no progress yet
    open_read(store, run, arp.EXTRACTION, total=40, done=12)
    assert outcomes(env, doc, run) == ["reading"] * 4  # status is still queued, the read is partway
    assert env["client"].get(f"/v1/processing-runs/{run['run_id']}").json()["status"] == "queued"


def test_finished_progress_leaves_a_queued_run_queued(env: dict, queued: None, store: InMemoryAiReadRepository) -> None:  # noqa: F811
    doc = env["upload"]()
    run = env["client"].post(runs_url(doc), json={}).json()
    open_read(store, run, arp.EXTRACTION, total=2, done=2)  # the last part committed completes the read
    assert outcomes(env, doc, run) == ["queued"] * 4


def test_a_halted_or_finished_run_is_unchanged_by_saved_progress(env: dict, queued: None, store: InMemoryAiReadRepository) -> None:  # noqa: F811
    from backend.app.api.processing_runs import run_view

    doc = env["upload"]()
    run = env["client"].post(runs_url(doc), json={}).json()
    state = open_read(store, run, arp.EXTRACTION, total=40, done=12)
    mid = arp.summary([state])
    assert mid is not None and mid["state"] == "reading"
    stored = documents_api.current_run_repository().get(run["run_id"])
    ocr = {"status": "partial", "halt_reason": {"code": "ocr_required", "message": "Raw parser text."}}
    for status, code, pipeline, expected in (
            ("completed", None, None, "read"), ("completed", None, ocr, "halted"), ("failed", "ocr_required", ocr, "halted"),
            ("failed", "file_missing", None, "failed"), ("in_progress", None, None, "reading")):
        view = run_view(replace(stored, status=status, error_code=code), None, mid, pipeline)
        assert view["read_outcome"] == expected, (status, code)
