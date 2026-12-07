"""C-1: accept all (the preview and the POST) skips the values of a document Sustentra's AI read only in part, even with
``include_flagged``, until a person resolves it (a re-read in full, "reviewed as is" for that read, or withdrawing the
document); values accepted one by one still count; the Evidence tree, the documents list and a document say it.

Stores in memory (the Postgres side, the export, the sign-off and the new route are in tests/db/test_partly_read_db.py)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.api import documents as documents_api
from backend.app.services import partly_read
from backend.app.services.document_parts import LIMIT_REASON, read_in_part
from backend.tests.api.test_review_bulk import (
    ENG,
    _bill,
    _item,
    _post,
)
from backend.tests.api.test_recalculation import wired as recalculation_wired  # noqa: F401 - the recalculation fixture
from backend.tests.api.test_review_bulk import env as bulk_env  # noqa: F401 - the accept-all fixture, under another name


@pytest.fixture(name="env")
def accept_all_env(request: pytest.FixtureRequest) -> dict[str, Any]:
    return request.getfixturevalue("bulk_env")  # type: ignore[no-any-return]


CUT = read_in_part("pages 12-40", LIMIT_REASON)
SENTENCE = "Read in part: pages 12-40 not read because this month's limit on Sustentra's AI and scans is reached."
PREVIEW = "/v1/engagements/ENG-1/documents/{doc}/accept-all/preview"


def run(doc: str, run_id: str, *warnings: str) -> None:
    documents_api.current_pipeline_service()._pipeline_repository.save({
        "pipeline_run_id": run_id, "engagement_id": ENG, "evidence_id": "EV-1", "document_id": doc,
        "status": "partial" if warnings else "completed", "warnings": list(warnings), "org_id": str(_org())})


def _org() -> Any:
    from backend.tests.api.conftest import ORG_A

    return ORG_A


def mark(env: dict[str, Any], doc: str, run_id: str) -> None:
    env["decisions"][doc] = {partly_read.DECISION_KEY: {"pipeline_run_id": run_id, "by": "ann@example.com",
                                                          "at": "2026-12-06T10:00:00+00:00", "note": "cover pages"}}


def test_accept_all_skips_every_value_of_a_partly_read_document_with_the_reason(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    run("D", "RUN-D", CUT)
    body = _post(env, "D").json()
    assert body["accepted"] == 0 and body["accepted_fields"] == []
    assert len(body["skipped"]) == 6 and {s["reason"] for s in body["skipped"]} == {"partly_read"}
    assert body["held"] == {"partly_read": 6}
    assert env["repository"].list_all() == [] and env["audit"].events == []


def test_include_flagged_does_not_lift_it_and_the_preview_says_the_same(env: dict[str, Any]) -> None:
    items = [_item("D", "activity_quantity", 5, flags=["estimated_read"]), _item("D", "fuel_type", "natural_gas"),
             _item("D", "meter_number", "M", flags=["possible_double_count"]), _item("D", "facility_name", None)]
    env["add"]("D", items)
    run("D", "RUN-D", CUT)
    for flagged in (False, True):
        body = _post(env, "D", {"include_flagged": flagged}).json()
        assert body["accepted"] == 0 and {s["reason"] for s in body["skipped"]} == {"partly_read"} and len(body["skipped"]) == 4
    preview = env["client"].get(PREVIEW.format(doc="D"), params={"include_flagged": "true"}).json()
    assert preview["would_accept"] == 0 and preview["held"] == {"partly_read": 4}
    assert env["repository"].list_all() == []


def test_a_value_decided_earlier_stays_decided_and_a_fully_read_document_is_untouched(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    env["add"]("W", _bill("W"))
    run("D", "RUN-D", CUT)
    run("W", "RUN-W")
    env["decide"]("D", "candidate::EV-1::D::fuel_type::r1")
    reasons = {s["field"].split("::")[-2]: s["reason"] for s in _post(env, "D").json()["skipped"]}
    assert reasons["fuel_type"] == "already_decided" and set(reasons.values()) == {"already_decided", "partly_read"}
    assert _post(env, "W").json()["accepted"] == 6            # read whole: as before


def test_a_single_accept_still_counts_a_value_of_a_partly_read_document(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    run("D", "RUN-D", CUT)
    item = _bill("D")[0]
    candidate = {k: item[k] for k in ("candidate_id", "evidence_id", "document_id", "field_name", "display_label",
                                       "normalized_value", "unit", "confidence", "source_reference", "validation_flags")}
    candidate["raw_value"] = item["normalized_value"]
    response = env["client"].put(f"/v1/evidence/EV-1/fields/{item['field_name']}/review",
                                 json={"candidate": candidate, "decision": "accepted"})
    assert response.status_code == 200, response.text       # one by one: unchanged
    assert [r["field_name"] for r in env["repository"].list_all()] == [item["field_name"]]


def test_reviewed_as_is_a_full_re_read_and_withdrawal_each_lift_it(env: dict[str, Any]) -> None:
    for doc in ("A", "B", "C"):
        env["add"](doc, _bill(doc))
        run(doc, f"RUN-{doc}", CUT)
        assert _post(env, doc, {"field_keys": []}).json()["accepted"] == 0
    # A: a person reviewed the read as is
    mark(env, "A", "RUN-A")
    assert _post(env, "A").json()["accepted"] == 6
    # B: read again in full (the latest run has no stop)
    assert _post(env, "B").json()["accepted"] == 0
    run("B", "RUN-B2")
    assert _post(env, "B").json()["accepted"] == 6
    # C: withdrawn: a document set aside is refused outright, as it always was
    env["decisions"]["C"] = {"disposition": "withdrawn"}
    assert _post(env, "C").status_code == 409


def test_a_reviewed_as_is_covers_that_read_only(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    run("D", "RUN-1", CUT)
    mark(env, "D", "RUN-1")
    run("D", "RUN-2", CUT)             # read again: it stopped again
    body = _post(env, "D").json()
    assert body["accepted"] == 0 and {s["reason"] for s in body["skipped"]} == {"partly_read"}


def load(env: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The Evidence tree's own load: the fields every document row of the tree carries (``DocState.halt``)."""

    from backend.app.api import evidence_tree as tree_api

    loaded = tree_api._service().load({"id": ENG, "settings": {}}, lambda record: True, env["decisions"])
    return {d.document_id: d.halt for d in loaded.docs}


def test_the_evidence_tree_the_documents_list_and_a_document_say_it(env: dict[str, Any]) -> None:
    env["add"]("D", _bill("D"))
    env["add"]("W", _bill("W"))
    run("D", "RUN-D", CUT)
    run("W", "RUN-W")
    rows = load(env)
    assert rows["D"]["partly_read"] is True and rows["D"]["partly_read_reason"] == [SENTENCE]
    assert rows["D"]["partly_read_resolved"] is None
    assert rows["W"]["partly_read"] is False and rows["W"]["partly_read_reason"] == []
    mark(env, "D", "RUN-D")
    assert load(env)["D"]["partly_read"] is True and load(env)["D"]["partly_read_resolved"] == {
        "by": "ann@example.com", "at": "2026-12-06T10:00:00+00:00", "note": "cover pages"}
    document = env["client"].get("/v1/documents/D").json()
    assert document["partly_read"] is True and document["partly_read_reason"] == [SENTENCE]
    assert env["client"].get("/v1/documents/W").json()["partly_read"] is False
    response = env["client"].get("/v1/engagements/ENG-1/documents")
    assert response.status_code == 200, response.text
    listed = {d["document_id"]: d for d in response.json()["items"]}
    assert listed["D"]["partly_read"] is True and listed["W"]["partly_read"] is False


def test_the_line_trace_carries_the_mark_of_its_line(act_as: Any, request: pytest.FixtureRequest) -> None:
    wired = request.getfixturevalue("recalculation_wired")
    from fastapi.testclient import TestClient

    from backend.app.main import app
    from backend.tests.api.conftest import ORG_A

    act_as("org_member", ORG_A)
    key = "s2:purchased_energy:electricity:fac-facility-a"
    with TestClient(app) as client:
        plain = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()
        wired.runs = {"BILL-A": {"pipeline_run_id": "R1", "warnings": [CUT]}}
        marked = client.get(f"/v1/engagements/ENG-1/recalculation/lines/{key}/trace").json()
        body = client.get("/v1/engagements/ENG-1/recalculation").json()
    assert "incomplete" not in plain
    assert marked["incomplete"] is True and marked["incomplete_documents"] == ["BILL-A.pdf"]
    assert marked["trace"] == plain["trace"]            # the working itself is the same
    assert body["partly_read_documents"][0]["document_id"] == "BILL-A"


def test_accept_all_never_reads_the_state_from_the_cached_tree(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """A tree that was built when the runs could not be read says "not partly read" (``_latest_runs`` answers {}); accept
    all asks the run again, so a stale tree cannot let values through."""

    from backend.app.services.evidence_tree_service import EvidenceTreeService

    env["add"]("D", _bill("D"))
    run("D", "RUN-D", CUT)
    monkeypatch.setattr(EvidenceTreeService, "_latest_runs", lambda self, engagement_id: {})
    assert load(env)["D"]["partly_read"] is False                      # the stale tree
    body = _post(env, "D").json()
    assert body["accepted"] == 0 and {s["reason"] for s in body["skipped"]} == {"partly_read"}


def test_accept_all_refuses_when_the_runs_cannot_be_read(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    env["add"]("D", _bill("D"))
    run("D", "RUN-D", CUT)

    def down(document: Any) -> None:
        raise RuntimeError("store down")

    monkeypatch.setattr(documents_api.current_pipeline_service(), "latest_run_for_document", down)
    response = _post(env, "D")
    assert response.status_code == 503 and response.json() == {"detail": "runs_unavailable"}
    assert env["client"].get(PREVIEW.format(doc="D")).status_code == 503
    assert env["repository"].list_all() == [] and env["audit"].events == []


def test_the_200_line_cut_the_real_producer_writes_makes_accept_all_skip(env: dict[str, Any]) -> None:
    from backend.tests.services.test_ai_record_fill import BILL_TARGETS, _csv_log
    from backend.tests.services.test_ai_record_fill import run as fill_run
    from backend.tests.services.test_ai_extraction import FakeClaude

    parser_output, long_items = _csv_log(3000)
    outcome, _ = fill_run(FakeClaude([]), parser_output, long_items, targets=BILL_TARGETS)
    assert outcome.warnings
    env["add"]("D", _bill("D"))
    run("D", "RUN-D", *outcome.warnings)                      # the run as the pipeline would store those warnings
    body = _post(env, "D").json()
    assert body["accepted"] == 0 and body["held"] == {"partly_read": 6}
