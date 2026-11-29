"""BE-9: engagement access. No database here: the membership lookup is faked, the guard is real.

* the route-table coverage test: every route that names an engagement (or a record that belongs to one)
  runs ``engagement_guard`` / a body guard, found from the OpenAPI schema, so a route added later (comments,
  accept-all, request categories ...) is checked without being listed here;
* the resolution of document / evidence ids to their engagement, with a member and a non-member;
* the same rule against Postgres is in tests/db/test_engagement_members.py.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.api import documents as documents_api
from backend.app.api import engagement_access
from backend.app.api.engagement_access import BODY_GUARDED_ROUTES, GUARDED_PARAMS
from backend.app.core.db import get_db_session
from backend.app.main import app
from backend.app.services import engagement_member_service
from backend.tests.api.conftest import ORG_A, ORG_B, owned_upload_service, seeded_document

ORIGIN = {"Origin": "http://localhost:3000"}
PARAM = re.compile(r"\{(\w+)(?::\w+)?\}")
# After these path segments, the parameter names a record that belongs to an engagement.
RECORD_PREFIXES = ("/engagements/", "/documents/", "/evidence/", "/candidates/", "/processing-runs/",
                   "/approved-evidence/", "/pipeline/runs/")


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


def _operations() -> list[tuple[str, str, dict[str, Any]]]:
    paths = app.openapi()["paths"]
    return [(method.upper(), path, op) for path, ops in paths.items() for method, op in ops.items()
            if method in {"get", "post", "put", "patch", "delete"}]


def _s1_operations() -> list[tuple[str, str, dict[str, Any]]]:
    """Every S1 workpaper route, mounted at /v1 and /api/v1 (not the org, provider and auth routes)."""
    return [(m, p, o) for m, p, o in _operations()
            if re.match(r"^(/api)?/v1/(?!auth|provider|admin|orgs)", p)]


def _guarded_by_path(path: str) -> bool:
    return any(name in GUARDED_PARAMS for name in PARAM.findall(path))


def _names_a_record(path: str) -> bool:
    return any(prefix in path and re.search(re.escape(prefix) + r"\{", path) for prefix in RECORD_PREFIXES)


def _body_properties(op: dict[str, Any]) -> set[str]:
    schema = (((op.get("requestBody") or {}).get("content") or {}).get("application/json") or {}).get("schema") or {}
    if "$ref" in schema:
        schema = app.openapi()["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
    return set((schema.get("properties") or {}).keys())


def test_the_route_table_has_the_routes_this_test_is_about() -> None:
    guarded = [(m, p) for m, p, _ in _s1_operations() if _guarded_by_path(p)]
    assert len(guarded) > 60
    for needle in ("/v1/engagements/{engagement_id}", "/v1/documents/{document_id}", "/v1/evidence/{evidence_id}/reviews",
                   "/v1/candidates/{candidate_id}/reviews/latest", "/v1/processing-runs/{run_id}",
                   "/v1/engagements/{engagement_id}/members"):
        assert any(p == needle for _, p in guarded), needle


def test_a_path_parameter_under_engagements_is_always_named_engagement_id() -> None:
    """``/engagements/{eid}`` or ``/engagements/{id}`` would slip past the guard: the name is the contract."""
    wrong = [(m, p) for m, p, _ in _s1_operations() if re.search(r"/engagements/\{(?!engagement_id\})", p)]
    assert wrong == []


def test_every_record_route_uses_a_name_the_guard_resolves() -> None:
    """A route under /documents/, /evidence/, /candidates/ ... must use a parameter the guard knows."""
    unknown = [(m, p) for m, p, _ in _s1_operations() if _names_a_record(p) and not _guarded_by_path(p)]
    assert unknown == []


def test_every_route_with_an_id_in_its_path_runs_the_guard(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the check with a sentinel that always refuses: every guarded route must hit it, and say which
    parameter it was asked about. Nothing here lists the routes: they come from the route table."""

    asked: list[str] = []

    async def sentinel(db: Any, user: Any, param: str, value: str) -> None:
        asked.append(param)
        raise HTTPException(status_code=404, detail="guard-sentinel")

    monkeypatch.setattr(engagement_access, "enforce", sentinel)
    missed = []
    for method, path, _ in _s1_operations():
        if not _guarded_by_path(path):
            continue
        url = PARAM.sub("x", path)
        asked.clear()
        response = client.request(method, url, json={}, headers=ORIGIN)
        names = [n for n in PARAM.findall(path) if n in GUARDED_PARAMS]
        if response.status_code != 404 or response.json().get("detail") != "guard-sentinel" or not set(names) & set(asked):
            missed.append((method, path, response.status_code))
    assert missed == []


def test_routes_that_name_an_engagement_in_the_body_are_all_guarded(client: TestClient,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """A JSON body that carries ``engagement_id`` (or an approved_evidence.evidence_id) is not in the path, so
    the route declares a body guard and is listed in BODY_GUARDED_ROUTES. Any other S1 route whose body has an
    ``engagement_id`` fails here until it is guarded and listed."""

    listed = {(m, p) for m, p in BODY_GUARDED_ROUTES}
    found = {(m, re.sub(r"^/api", "", p)) for m, p, op in _s1_operations()
             if not _guarded_by_path(p) and _body_properties(op) & {"engagement_id", "approved_evidence"}}
    assert found <= listed, sorted(found - listed)
    asked: list[str] = []

    async def sentinel(db: Any, user: Any, param: str, value: str) -> None:
        asked.append(param)
        raise HTTPException(status_code=404, detail="guard-sentinel")

    monkeypatch.setattr(engagement_access, "enforce", sentinel)
    bodies = {"/v1/evidence/{evidence_id}/approved-evidence/project": {"engagement_id": "E", "evidence_type": "t"},
              "/v1/methodology/s2/run": {"approved_evidence": {"evidence_id": "EV-1"}},
              "/v1/assistant/chat": {"engagement_id": "E", "message": "hi"},
              "/v1/pipeline/local/process-document": {"local_file_path": "/x", "engagement_id": "E"}}
    for method, path in listed:
        asked.clear()
        response = client.request(method, PARAM.sub("x", path), json=bodies[path], headers=ORIGIN)
        assert response.status_code == 404 and response.json()["detail"] == "guard-sentinel", (path, response.text)
        assert asked, path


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
    assert client.get("/v1/documents/DOC-1/reviews").status_code == 200
    assert client.get("/v1/evidence/EV-1/reviews").status_code == 200


@pytest.mark.parametrize("url", [
    "/v1/engagements/ENG-2/documents",
    "/v1/engagements/ENG-2/processing-runs",
    "/v1/engagements/ENG-2/evidence",
    "/v1/engagements/ENG-2/approved-evidence",
    "/v1/documents/DOC-2",
    "/v1/documents/DOC-2/content",
    "/v1/documents/DOC-2/reviews",
    "/v1/documents/DOC-2/extraction-result/latest",
    "/v1/evidence/EV-2",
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
    assert response.json()["detail"] in {"Not found.", "Engagement not found."}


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


def test_a_document_that_does_not_exist_is_left_to_the_route(client: TestClient, world: set[str]) -> None:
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


def test_a_hostile_id_is_a_404_not_a_500(client: TestClient, world: set[str]) -> None:
    for value in ("x" * 5000, "%E2%82%AC%F0%9F%98%80", "..%2F..%2Fetc", "00000000-0000-0000-0000-000000000000"):
        for url in (f"/v1/engagements/{value}/documents", f"/v1/documents/{value}"):
            assert client.get(url).status_code == 404, url
        # the review list of an evidence id nobody has is the empty list it always was: no data, no error
        reviews = client.get(f"/v1/evidence/{value}/reviews")
        assert reviews.status_code in (200, 404)  # 404: an encoded slash is no route at all
        assert reviews.status_code == 404 or reviews.json() == []
