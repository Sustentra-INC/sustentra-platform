"""BE-9: every input that names engagement-scoped data runs the engagement guard.

The check reads the OpenAPI schema of the app: every path parameter, query parameter and JSON body field.
Nothing is listed route by route, so a route added later (comments, accept-all, request categories ...) is
covered; one that takes an id and forgets the guard fails here. The check itself is proven not to be
vacuous: three deliberately unguarded probe routes (a body ``document_id``, a ``?document_id=`` query, a
top-level ``/workpaper-copies/{copy_id}``) are run through the same function and each must be flagged.

How "guarded" is decided, per route and per input, without trusting the route's own code: the membership
check (``engagement_access.enforce``) is replaced by a sentinel that always refuses, a request carrying the
input is sent, and the route must answer with the sentinel.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import BaseModel
from fastapi.testclient import TestClient

from backend.app.api import engagement_access
from backend.app.api.engagement_access import BODY_GUARDED_ROUTES, GUARDED_PARAMS
from backend.app.core.db import get_db_session
from backend.app.main import app
from backend.tests.api.conftest import ORG_A

ORIGIN = {"Origin": "http://localhost:3000"}
PARAM = re.compile(r"\{(\w+)(?::\w+)?\}")
# Ids of data that belongs to an engagement, which a route may reach only through the guard or an engagement
# path (``/engagements/{engagement_id}/...``, which the guard checks first).
CHILD_IDS = frozenset({"copy_id", "ask_id", "batch_id"})
# Body fields that carry an engagement-scoped id nested inside (the guard reads them in a body guard).
NESTED_BODY_FIELDS = frozenset({"approved_evidence"})
# Inputs that are not guarded, each with the reason. (method, path regex, input name) -> why.
ALLOWED: dict[tuple[str, str, str], str] = {
    ("DELETE", r"^/(api/)?v1/documents/\{document_id\}/added-values/\{review_decision_id\}$", "review_decision_id"):
        "B-1: found only among the decisions of the document in the path (guarded); another document's id is a 404",
    ("POST", r"^/(api/)?v1/orgs/\{org_id\}/tasks$", "engagement_id"):
        "org-scoped route; create_task refuses an engagement the caller cannot see (require_engagement_access)",
    ("GET", r"^/(api/)?v1/orgs/\{org_id\}/tasks/assignees$", "engagement_id"):
        "org-scoped route; the list_assignees route refuses an engagement the caller cannot see "
        "(require_engagement_access) or that is not this organization's, as create_task does",
    ("GET", r"^/(api/)?v1/orgs/\{org_id\}/tasks(/mine)?$", "engagement_id"):
        "org_admin-only list: an admin sees every engagement of the org",
    ("POST", r"^/(api/)?v1/engagements/\{engagement_id\}/documents$", "evidence_id"):
        "under an engagement path (guarded); evidence_owned_by_caller(evidence_id, user, engagement_id) in the route",
    ("GET", r"^/(api/)?v1/engagements$", "org_id"): "provider_admin only filter; ignored for org users",
    ("POST", r"^/(api/)?v1/pipeline/local/process-document$", "document_id"):
        "local development tool: 404 on staging and production; engagement_id is guarded",
    ("POST", r"^/(api/)?v1/pipeline/local/process-document$", "evidence_id"):
        "local development tool: 404 on staging and production; engagement_id is guarded",
    ("POST", r"^/(api/)?v1/pipeline/local/process-document$", "processing_run_id"):
        "local development tool: 404 on staging and production; engagement_id is guarded",
    ("POST", r"^/(api/)?v1/portal/notifications/\{notification_id\}/read$", "notification_id"):
        "a client's own notification: the update is filtered on the caller's user id, org and live client memberships",
    ("PUT", r"^/(api/)?v1/evidence/\{evidence_id\}/fields/\{field_name\}/review$", "reviewer_id"):
        "ignored by the route (the reviewer is the signed-in user); evidence_id in the path is guarded",
}
# Whole route families that take no engagement-scoped data (names that end in _id but are about people/orgs).
ALLOWED_PATHS = re.compile(r"^/(api/)?v1/(auth|provider|admin|orgs)/")


def inputs(op: dict[str, Any], schemas: dict[str, Any]) -> list[tuple[str, str]]:
    """(where, name) for every path / query parameter and top-level JSON body field of an operation."""

    found = [(p["in"], p["name"]) for p in op.get("parameters", []) if p["in"] in ("path", "query")]
    schema = (((op.get("requestBody") or {}).get("content") or {}).get("application/json") or {}).get("schema") or {}
    if "$ref" in schema:
        schema = schema_of(schema["$ref"], schemas)
    found += [("body", name) for name in (schema.get("properties") or {})]
    return found


def schema_of(ref: str, schemas: dict[str, Any]) -> dict[str, Any]:
    return schemas[ref.rsplit("/", 1)[-1]]


def needs_guard(name: str) -> bool:
    return name in GUARDED_PARAMS or name in NESTED_BODY_FIELDS


def allowed(method: str, path: str, name: str) -> bool:
    return any(m == method and re.match(rx, path) and n == name for (m, rx, n) in ALLOWED)


def audit(application: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Everything wrong with how this app's routes take ids: an empty list means the app is covered."""

    problems: list[str] = []
    asked: list[str] = []

    expected = [0]

    async def sentinel(db: Any, user: Any, param: str, value: str) -> None:
        from fastapi import HTTPException

        asked.append(param)
        if len(asked) >= expected[0]:  # the last input a route takes ends the request; earlier ones pass
            raise HTTPException(status_code=404, detail="guard-sentinel")

    monkeypatch.setattr(engagement_access, "enforce", sentinel)
    spec = application.openapi()
    schemas = spec.get("components", {}).get("schemas", {})
    for path, operations in spec["paths"].items():
        for method, op in operations.items():
            method = method.upper()
            if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            found = inputs(op, schemas)
            names = {n for _, n in found}
            has_engagement_path = ("path", "engagement_id") in found
            for where, name in found:
                if needs_guard(name) or name in CHILD_IDS:
                    continue
                # any other *_id: fine under an engagement path (checked first) or when listed with a reason
                if name.endswith("_id") and not has_engagement_path and not ALLOWED_PATHS.match(path) \
                        and not allowed(method, path, name):
                    problems.append(f"{method} {path}: {where} '{name}' ends in _id and is neither guarded nor allowed")
            for where, name in found:
                if name in CHILD_IDS and not has_engagement_path and not allowed(method, path, name):
                    problems.append(f"{method} {path}: {where} '{name}' is engagement data outside an engagement path")
            guarded = [(w, n) for w, n in found if needs_guard(n) and not allowed(method, path, n)]
            if not guarded:
                continue
            # Send a request carrying every such input; the route must hit the sentinel.
            url = PARAM.sub("x", path)
            query = {n: "x" for w, n in guarded if w == "query"}
            body: dict[str, Any] = {n: "x" for w, n in guarded if w == "body" and n not in NESTED_BODY_FIELDS}
            if "approved_evidence" in names:
                body["approved_evidence"] = {"evidence_id": "x"}
            asked.clear()
            expected[0] = len(guarded)
            response = client.request(method, url, params=query, json=body or {}, headers=ORIGIN)
            fired = set(asked)
            for where, name in guarded:
                kind = "evidence_id" if name in NESTED_BODY_FIELDS else name
                if kind not in fired:
                    problems.append(f"{method} {path}: {where} '{name}' never reached the engagement guard "
                                    f"(status {response.status_code})")
    return problems


@pytest.fixture
def client(act_as: Callable[..., Any]) -> Iterator[TestClient]:
    async def no_db() -> Any:
        yield None

    app.dependency_overrides[get_db_session] = no_db
    act_as("org_member", ORG_A)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db_session, None)


def test_every_route_of_the_app_is_guarded_for_every_id_it_takes(client: TestClient,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    problems = audit(app, client, monkeypatch)
    assert problems == [], "\n".join(problems)


def test_the_audit_sees_the_routes_it_is_about() -> None:
    paths = set(app.openapi()["paths"])
    for needle in ("/v1/engagements/{engagement_id}", "/v1/documents/{document_id}", "/v1/candidates/{candidate_id}"
                   "/reviews/latest", "/v1/processing-runs/{run_id}", "/v1/engagements/{engagement_id}/members",
                   "/v1/engagements/{engagement_id}/comments"):
        assert needs_path(paths, needle), needle
    assert len([p for p in paths if "{engagement_id}" in p]) > 40


def needs_path(paths: set[str], needle: str) -> bool:
    return any(p == needle or p.startswith(needle) for p in paths)


def test_a_path_parameter_under_engagements_is_always_named_engagement_id() -> None:
    wrong = [p for p in app.openapi()["paths"] if re.search(r"/engagements/\{(?!engagement_id\})", p)]
    assert wrong == []


def test_the_body_guarded_routes_are_the_ones_the_audit_found(client: TestClient,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    listed = {(m, p) for m, p in BODY_GUARDED_ROUTES}
    spec = app.openapi()
    schemas = spec.get("components", {}).get("schemas", {})
    found = {(method.upper(), re.sub(r"^/api", "", path)) for path, ops in spec["paths"].items()
             for method, op in ops.items()
             if any(w == "body" and needs_guard(n) and not allowed(method.upper(), path, n)
                    for w, n in inputs(op, schemas))}
    assert found == listed


# A client-supplied storage address names a file, and a file's address must never be enough to read it from another
# engagement. Every route that takes one lists here how it checks the address belongs to the engagement in its path.
STORAGE_FIELDS = frozenset({"storage_uri", "storage_key"})
STORAGE_FIELD_ROUTES: dict[tuple[str, str, str], str] = {
    ("POST", "/v1/engagements/{engagement_id}/documents", "storage_uri"):
        "documents._require_attachable_file: the file must sit under <org>/<engagement_id of the path>/",
}


def test_every_body_field_that_names_a_stored_file_is_checked_against_the_engagement() -> None:
    spec = app.openapi()
    schemas = spec.get("components", {}).get("schemas", {})
    found = {(method.upper(), re.sub(r"^/api", "", path), name)
             for path, ops in spec["paths"].items() for method, op in ops.items()
             for where, name in inputs(op, schemas) if where in ("body", "query") and name in STORAGE_FIELDS}
    assert found == set(STORAGE_FIELD_ROUTES)


# --- the check is not vacuous: three routes that forget the guard are flagged ----------------------------

class WithDocument(BaseModel):
    document_id: str


def probe_app() -> FastAPI:
    probe = FastAPI()

    @probe.post("/probe/body-model")
    def body_model_route(payload: WithDocument) -> dict[str, str]:
        return {"document_id": payload.document_id}

    @probe.get("/probe/query")
    def query_route(document_id: str) -> dict[str, str]:
        return {"document_id": document_id}

    @probe.get("/workpaper-copies/{copy_id}")
    def copy_route(copy_id: str) -> dict[str, str]:
        return {"copy_id": copy_id}

    return probe


def test_a_body_document_id_without_a_guard_is_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    problems = audit(probe_app(), TestClient(probe_app()), monkeypatch)
    assert any("/probe/body-model" in p and "body 'document_id'" in p and "never reached" in p for p in problems)


def test_a_query_document_id_without_a_guard_is_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    problems = audit(probe_app(), TestClient(probe_app()), monkeypatch)
    assert any("/probe/query" in p and "query 'document_id'" in p and "never reached" in p for p in problems)


def test_a_top_level_copy_id_route_is_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    problems = audit(probe_app(), TestClient(probe_app()), monkeypatch)
    assert any("/workpaper-copies/{copy_id}" in p and "outside an engagement path" in p for p in problems)


def test_the_probes_pass_once_they_are_guarded(monkeypatch: pytest.MonkeyPatch) -> None:
    """The same probes, with the guard on the router and the copy id under an engagement path: no findings."""

    from fastapi import Depends

    body_guard = engagement_access.body_guard("document_id", lambda b: b.get("document_id"))
    guarded = FastAPI()

    @guarded.post("/probe/body-model", dependencies=[Depends(body_guard)])
    def body_model(payload: WithDocument) -> dict[str, str]:
        return {}

    @guarded.get("/probe/query", dependencies=[Depends(engagement_access.engagement_guard)])
    def query(document_id: str) -> dict[str, str]:
        return {}

    @guarded.get("/engagements/{engagement_id}/workpaper-copies/{copy_id}",
                 dependencies=[Depends(engagement_access.engagement_guard)])
    def copy(engagement_id: str, copy_id: str) -> dict[str, str]:
        return {}

    from backend.app.core.auth import get_current_user
    from backend.tests.api.conftest import make_user

    async def no_db() -> Any:
        yield None

    guarded.dependency_overrides[get_current_user] = lambda: make_user("org_member", ORG_A)
    guarded.dependency_overrides[get_db_session] = no_db
    assert audit(guarded, TestClient(guarded), monkeypatch) == []
