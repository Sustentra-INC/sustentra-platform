"""BE-9: engagement access. No database here: the membership lookup is faked, the guard is real.

* the route-table coverage is in test_engagement_guard_coverage.py;
* the resolution of document / evidence ids to their engagement, with a member and a non-member;
* the same rule against Postgres is in tests/db/test_engagement_members.py.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import documents as documents_api
from backend.app.api import engagement_access
from backend.app.core.db import get_db_session
from backend.app.main import app
from backend.app.services import engagement_member_service
from backend.tests.api.conftest import ORG_A, ORG_B, owned_upload_service, seeded_document

ORIGIN = {"Origin": "http://localhost:3000"}


async def _no_db() -> Any:
    yield None


@pytest.fixture
def client(act_as: Callable[..., Any]) -> Iterator[TestClient]:
    app.dependency_overrides[get_db_session] = _no_db
    act_as("org_member", ORG_A)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db_session, None)


# --- the real guard, with a fake membership lookup ----------------------------------------------------

@pytest.fixture
def world(tmp_path: Any, monkeypatch: pytest.MonkeyPatch, client: TestClient) -> Iterator[set[str]]:
    """Two engagements, ENG-1 and ENG-2, with a document each (DOC-1/EV-1, DOC-2/EV-2). The returned set is
    the engagements the signed-in user is a member of."""

    mine: set[str] = {"ENG-1"}
    docs = [{**seeded_document("EV-1", ORG_A, "DOC-1"), "engagement_id": "ENG-1"},
            {**seeded_document("EV-2", ORG_A, "DOC-2"), "engagement_id": "ENG-2"}]
    original = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service)
    documents_api.configure_services(upload_service=owned_upload_service(tmp_path, docs))

    async def member_ids(db: Any, user_id: Any, engagement_ids: list[str]) -> set[str]:
        return {e for e in engagement_ids if e in mine}

    monkeypatch.setattr(engagement_member_service, "member_engagement_ids", member_ids)
    try:
        yield mine
    finally:
        documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                         storage_service=original[2])


def test_a_member_reaches_their_engagement_and_documents(client: TestClient, world: set[str]) -> None:
    assert client.get("/v1/documents/DOC-1").status_code == 200
    assert client.get("/v1/engagements/ENG-1/documents").status_code == 200
    assert client.get("/v1/engagements/ENG-1/documents/review-state").status_code == 200
    assert client.get("/v1/documents/DOC-1/reviews").status_code == 200
    assert client.get("/v1/evidence/EV-1/reviews").status_code == 200


@pytest.mark.parametrize("url", [
    "/v1/engagements/ENG-2/documents",
    "/v1/engagements/ENG-2/documents/review-state",
    "/v1/engagements/ENG-2/processing-runs",
    "/v1/engagements/ENG-2/approved-evidence",
    "/v1/documents/DOC-2",
    "/v1/documents/DOC-2/content",
    "/v1/documents/DOC-2/content?sheet=Sheet1&cell=B12",
    "/v1/documents/DOC-2/reviews",
    "/v1/documents/DOC-2/extraction-result/latest",
    "/v1/evidence/EV-2/reviews",
    "/v1/evidence/EV-2/documents",
    "/v1/evidence/EV-2/approved-evidence/latest",
    "/v1/pipeline/evidence/EV-2/status",
    "/v1/pipeline/evidence/EV-2/latest-run",
])
def test_a_non_member_gets_404_not_403(client: TestClient, world: set[str], url: str) -> None:
    response = client.get(url)
    assert response.status_code == 404, url
    # the same answer as for something that does not exist: nothing says the engagement is there
    assert response.json()["detail"].endswith("not found.") or response.json()["detail"].startswith("No review")


def test_a_non_member_cannot_write_to_a_foreign_document(client: TestClient, world: set[str]) -> None:
    assert client.post("/v1/documents/DOC-2/processing-runs", json={}, headers=ORIGIN).status_code == 404
    assert client.post("/v1/documents/DOC-2/pipeline/process", json={}, headers=ORIGIN).status_code == 404
    put = client.put("/v1/evidence/EV-2/fields/f/review", json={"candidate": {}, "decision": "approved"},
                     headers=ORIGIN)
    assert put.status_code == 404


def test_a_non_member_is_refused_before_the_body_is_read(client: TestClient, world: set[str]) -> None:
    """The guard answers 404 even for a body the route would reject with 422: the order of checks cannot be used
    to learn whether an engagement exists."""

    response = client.post("/v1/engagements/ENG-2/requests", content=b"{not json", headers={
        **ORIGIN, "Content-Type": "application/json"})
    assert response.status_code in (404, 422)  # 422 only if the JSON itself is refused by the framework first
    assert client.post("/v1/engagements/ENG-2/requests", json={"nonsense": 1}, headers=ORIGIN).status_code == 404


def test_a_document_that_does_not_exist_is_refused_like_a_foreign_one(client: TestClient, world: set[str]) -> None:
    response = client.get("/v1/documents/NOPE")
    assert response.status_code == 404 and response.json()["detail"] == "Document not found."


def test_adding_the_membership_opens_it(client: TestClient, world: set[str]) -> None:
    assert client.get("/v1/documents/DOC-2").status_code == 404
    world.add("ENG-2")
    assert client.get("/v1/documents/DOC-2").status_code == 200


@pytest.mark.parametrize("role", ["org_admin", "provider_admin"])
def test_admins_need_no_membership(act_as: Callable[..., Any], client: TestClient, world: set[str], role: str) -> None:
    act_as(role, ORG_A)
    assert client.get("/v1/documents/DOC-2").status_code == 200
    assert client.get("/v1/engagements/ENG-2/documents").status_code == 200


def test_another_orgs_admin_is_not_helped(act_as: Callable[..., Any], client: TestClient, world: set[str]) -> None:
    """The org check is the existing one: org B's admin gets 404 for org A's document."""
    act_as("org_admin", ORG_B)
    assert client.get("/v1/documents/DOC-2").status_code == 404


def test_a_client_user_is_refused_the_review_state(act_as: Callable[..., Any], client: TestClient, world: set[str]) -> None:
    """BE-8: the portal's client role reaches no S1 route, this one included, even on an engagement it is in."""
    act_as("client", ORG_A)
    response = client.get("/v1/engagements/ENG-1/documents/review-state")
    assert (response.status_code, response.json()) == (404, {"detail": "not_found"})


def test_a_hostile_id_is_a_404_not_a_500(client: TestClient, world: set[str]) -> None:
    for value in ("x" * 5000, "%E2%82%AC%F0%9F%98%80", "..%2F..%2Fetc", "00000000-0000-0000-0000-000000000000"):
        for url in (f"/v1/engagements/{value}/documents", f"/v1/documents/{value}"):
            assert client.get(url).status_code == 404, url
        # the review list of an evidence id nobody has is the empty list it always was: no data, no error
        reviews = client.get(f"/v1/evidence/{value}/reviews")
        assert reviews.status_code in (200, 404)  # 404: an encoded slash is no route at all
        assert reviews.status_code == 404 or reviews.json() == []


# --- a refusal says what the route says for an id that does not exist ---------------------------------------

@pytest.mark.parametrize("template", [
    "/v1/engagements/{}/documents",
    "/v1/engagements/{}/documents/review-state",
    "/v1/engagements/{}",
    "/v1/documents/{}",
    "/v1/documents/{}/content",
    "/v1/documents/{}/reviews",
    "/v1/evidence/{}/reviews",
    "/v1/evidence/{}/documents",
    "/v1/pipeline/evidence/{}/status",
    "/v1/pipeline/evidence/{}/latest-run",
    "/v1/pipeline/runs/{}",
    "/v1/processing-runs/{}",
    "/v1/approved-evidence/{}",
    "/v1/candidates/{}/reviews/latest",
])
def test_someone_elses_record_and_a_random_id_get_the_identical_answer(client: TestClient, world: set[str],
                                                                       template: str) -> None:
    foreign = {"engagements": "ENG-2", "documents": "DOC-2", "evidence": "EV-2"}
    key = template.split("/")[2] if "pipeline" not in template else "evidence"
    existing = foreign.get(key, "DOC-2")
    mine = client.get(template.format(existing))
    random = client.get(template.format(uuid.uuid4()))
    assert (mine.status_code, mine.json()) == (random.status_code, random.json()), template
    assert mine.status_code == 404


def test_the_wording_is_the_routes_own(client: TestClient, world: set[str]) -> None:
    assert client.get("/v1/documents/DOC-2").json()["detail"] == "Document not found."
    assert client.get("/v1/engagements/ENG-2/documents").json()["detail"] == "Engagement not found."
    assert client.get("/v1/evidence/EV-2/documents").json()["detail"] == "Evidence not found."


# --- fail closed ----------------------------------------------------------------------------------------

def test_a_document_with_no_engagement_id_is_refused_to_a_member_and_open_to_an_admin(
        act_as: Callable[..., Any], client: TestClient, world: set[str], tmp_path: Any) -> None:
    orphan = {**seeded_document("EV-O", ORG_A, "DOC-O"), "engagement_id": None}
    documents_api.configure_services(upload_service=owned_upload_service(tmp_path, [orphan]))
    assert client.get("/v1/documents/DOC-O").status_code == 404
    assert client.get("/v1/evidence/EV-O/documents").status_code == 404
    act_as("org_admin", ORG_A)
    assert client.get("/v1/documents/DOC-O").status_code == 200


def test_a_candidate_with_no_decisions_or_no_document_is_refused(client: TestClient, world: set[str]) -> None:
    response = client.get("/v1/candidates/candidate::EV-1::DOC-1::f/reviews/latest")
    assert response.status_code == 404 and response.json()["detail"] == "No review decision found for candidate."


@pytest.mark.parametrize("failure", [RuntimeError("store down"), OSError("disk"), KeyError("x")])
def test_a_store_error_is_the_same_404_and_is_logged(client: TestClient, world: set[str], monkeypatch:
                                                      pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
                                                      failure: Exception) -> None:
    def boom(document_id: str) -> set[str]:
        raise failure

    monkeypatch.setitem(engagement_access._RESOLVERS, "document_id", boom)
    with caplog.at_level("ERROR", logger="sustentra.access"):
        response = client.get("/v1/documents/DOC-1")  # even a document the member could open
    assert response.status_code == 404 and response.json()["detail"] == "Document not found."
    assert any("could not place" in r.message for r in caplog.records)


def test_a_query_string_id_is_checked_too(client: TestClient, world: set[str]) -> None:
    """The guard reads ids from the query string as well as the path (a route taking ?document_id= is guarded)."""

    seen: list[tuple[str, str]] = []

    async def spy(db: Any, user: Any, param: str, value: str) -> None:
        seen.append((param, value))

    original = engagement_access.enforce
    engagement_access.enforce = spy  # type: ignore[assignment]
    try:
        client.get("/v1/documents/DOC-1?document_id=DOC-2&engagement_id=ENG-2")
    finally:
        engagement_access.enforce = original  # type: ignore[assignment]
    assert ("document_id", "DOC-2") in seen and ("engagement_id", "ENG-2") in seen


def test_routers_with_coded_errors_get_the_coded_engagement_refusal(client: TestClient, world: set[str]) -> None:
    """Comments and accept-all promise ``engagement_not_found``; the older routes keep their sentence."""

    for url in ("/v1/engagements/ENG-2/comments", "/v1/engagements/ENG-2/documents/DOC-2/accept-all/preview"):
        response = client.get(url)
        assert response.status_code == 404 and response.json() == {"detail": "engagement_not_found"}, url
    assert client.get("/v1/engagements/ENG-2/documents").json() == {"detail": "Engagement not found."}
    random = client.get(f"/v1/engagements/{uuid.uuid4()}/comments")
    assert random.json() == {"detail": "engagement_not_found"}  # the same for an id that does not exist


def test_the_demo_evidence_routes_are_gone(client: TestClient, world: set[str]) -> None:
    """R-2: the two placeholder GETs that returned a fixed demo payload no longer exist, for a member or anyone."""

    for url in ("/v1/engagements/ENG-1/evidence", "/v1/evidence/EV-1"):
        response = client.get(url)
        assert response.status_code == 404, url
        assert "demo" not in response.text
