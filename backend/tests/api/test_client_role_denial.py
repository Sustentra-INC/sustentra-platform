"""BE-8: the client role is refused by every route that is not the portal's - proven from the route table.

The refusal is ``404 {"detail": "not_found"}``: a code the role denial alone uses (Starlette's own no-route 404 says
``Not Found``, a lookup that finds nothing says ``engagement_not_found``, ``request_not_found`` ...), so the walk
below cannot pass because a route was missing or an id unknown: it demands that exact answer.

The sign-in of a real client, with real ids, is in tests/db/test_client_portal.py. Here the user is injected
(``act_as("client")``), so ``get_current_user``'s own refusal is bypassed and the second layer carries it:
``engagement_guard`` for every S1 route and ``require_role`` for the admin routes. A new route that a client could
reach fails here: the walk reads the OpenAPI schema, nothing is listed route by route. The walk itself is proven
not to be vacuous: run on a probe app with a route that forgets the denial, it flags that route.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend.app.api import portal as portal_api
from backend.app.api import portal_inquiry as portal_inquiry_api
from backend.app.api.v1 import auth as auth_api
from backend.app.api.v1 import router as v1_router
from backend.app.core.auth import CurrentUser, get_current_user, require_role
from backend.app.core.db import get_db_session
from backend.app.main import LEGACY_ROUTERS, S1_ROUTERS, app
from backend.tests.api.conftest import ORG_A

ORIGIN = {"Origin": "http://localhost:3000"}
PARAM = re.compile(r"\{(\w+)(?::\w+)?\}")
DENIED = {"detail": "not_found"}
# Routes that take no session at all (sign-in, invite, password reset): a client uses them like anyone.
PUBLIC = re.compile(r"^/api/v1/auth/(login|login/verify|login/resend|invite/validate|invite/accept|"
                    r"password-reset/request|password-reset/confirm)$")
SESSION_ROUTES = ("/api/v1/auth/me", "/api/v1/auth/logout")
# Real-looking values for the ids a URL takes (the guard refuses before any lookup, so they are never looked up).
REAL = {"org_id": str(ORG_A), "engagement_id": "ENG-1", "document_id": "DOC-1", "evidence_id": "EV-1",
        "ask_id": "ASK-1", "run_id": "RUN-1", "user_id": "00000000-0000-4000-8000-000000000001"}


async def _no_db() -> Any:
    yield None


@pytest.fixture
def client(act_as: Callable[..., Any]) -> Iterator[TestClient]:
    app.dependency_overrides[get_db_session] = _no_db
    act_as("client", ORG_A)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db_session, None)


def _portal(path: str) -> bool:
    return path.startswith(("/api/v1/portal", "/v1/portal"))


def walk(application: FastAPI, test_client: TestClient, *, skip: Callable[[str], bool]) -> tuple[int, list[str]]:
    """(routes called, the ones that did not answer the client with exactly the denial)."""

    called = 0
    problems: list[str] = []
    for path, operations in application.openapi()["paths"].items():
        if skip(path):
            continue
        url = PARAM.sub(lambda m: REAL.get(m.group(1), "x"), path)
        for method in operations:
            if method.upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                continue
            response = test_client.request(method.upper(), url, json={}, headers=ORIGIN)
            called += 1
            if (response.status_code, response.json() if response.headers.get(
                    "content-type", "").startswith("application/json") else None) != (404, DENIED):
                problems.append(f"{method.upper()} {path}: {response.status_code} {response.text[:80]}")
    return called, problems


def test_every_route_that_is_not_the_portals_is_the_client_denial(client: TestClient) -> None:
    called, problems = walk(app, client, skip=lambda p: bool(PUBLIC.match(p)) or _portal(p) or p in SESSION_ROUTES)
    assert problems == [], "\n".join(problems)
    assert called > 150  # the walk saw the app


def test_the_multipart_request_create_is_the_client_denial_too(client: TestClient) -> None:
    """DA-2: the multipart create is a second route on POST .../requests that the OpenAPI walk does not list."""

    url = "/api/v1/engagements/ENG-1/requests"
    files = {"files": ("a.pdf", b"%PDF-1.4", "application/pdf")}
    multipart = client.post(url, data={"payload": "{}"}, files=files, headers=ORIGIN)
    as_json = client.post(url, json={}, headers=ORIGIN)
    assert (multipart.status_code, multipart.json()) == (404, DENIED) == (as_json.status_code, as_json.json())


def test_the_walk_flags_a_route_that_forgets_the_denial(act_as: Callable[..., Any]) -> None:
    """Run the same walk on a probe app: a route on the bare session dependency lets the injected client in and
    is flagged; one behind ``require_role`` answers the denial and is not. So the walk above passes only because
    the real routes refuse."""

    user = act_as("client", ORG_A)
    probe = FastAPI()

    @probe.get("/probe/leaky")
    def leaky(who: CurrentUser = Depends(get_current_user)) -> dict[str, str]:
        return {"role": who.role}

    @probe.get("/probe/{org_id}/guarded")
    def guarded(org_id: str, who: CurrentUser = Depends(require_role("org_admin"))) -> dict[str, str]:
        return {"role": who.role}

    probe.dependency_overrides[get_current_user] = lambda: user
    called, problems = walk(probe, TestClient(probe), skip=lambda p: False)
    assert called == 2
    assert len(problems) == 1 and problems[0].startswith("GET /probe/leaky: 200")


def _endpoints(router: Any) -> Iterator[Any]:
    """Every route with an endpoint, through the routers included into this one."""

    for route in router.routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _endpoints(inner)
        elif getattr(route, "endpoint", None) is not None:
            yield route


def test_only_the_portal_and_the_session_routes_are_marked_allows_client() -> None:
    marked = {r.endpoint for router in (portal_api.router, portal_inquiry_api.router) for r in router.routes}  # type: ignore[attr-defined]
    assert marked and all(getattr(e, "allows_client", False) for e in marked)
    assert getattr(auth_api.me, "allows_client", False) and getattr(auth_api.logout, "allows_client", False)
    others: list[str] = []
    scanned = 0
    for router in (*S1_ROUTERS, *LEGACY_ROUTERS, v1_router):
        for route in _endpoints(router):
            scanned += 1
            endpoint = route.endpoint
            if endpoint in marked or endpoint in (auth_api.me, auth_api.logout):
                continue
            if getattr(endpoint, "allows_client", False):
                others.append(f"{route.path} ({endpoint.__module__}.{endpoint.__name__})")
    assert others == []
    assert scanned > 200  # the nested routers were walked: this is not vacuous


def test_a_client_gets_no_record_id_through_the_guard(client: TestClient) -> None:
    """Even where a route is reached with a record id (a document, evidence, a run), the guard refuses a client."""

    for url in ("/v1/documents/DOC-1", "/v1/evidence/EV-1/reviews", "/v1/processing-runs/RUN-1",
                "/v1/documents/DOC-1/content", "/v1/documents/DOC-1/content?sheet=Sheet1&cell=B2",
                "/v1/engagements/ENG-1/documents"):
        response = client.get(url)
        assert (response.status_code, response.json()) == (404, DENIED), url


def test_a_non_client_role_cannot_use_the_portal(act_as: Callable[..., Any], client: TestClient) -> None:
    for role in ("org_member", "org_admin", "provider_admin"):
        act_as(role, ORG_A)
        for url in ("/v1/portal/engagements", "/v1/portal/engagements/ENG-1/requests"):
            assert client.get(url).status_code == 404, (role, url)
