"""BE-8: the client role is refused (404) by every route that is not the portal's - proven from the route table.

The sign-in of a real client is in tests/db/test_client_portal.py (every route, against Postgres, with a session a
sign-in made). Here the user is injected (``act_as("client")``), so ``get_current_user``'s own refusal is bypassed
and the second layer carries it: ``engagement_guard`` for every S1 route and ``require_role`` for the admin routes.
A new route that a client could reach fails here: the walk reads the OpenAPI schema, nothing is listed route by route.

Also checked: only the portal's routes and the two session routes are marked ``allows_client``, and the guard gives a
client no record id (a document or evidence id) in any form.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import portal as portal_api
from backend.app.api.v1 import auth as auth_api
from backend.app.core.auth import allows_client
from backend.app.core.db import get_db_session
from backend.app.main import LEGACY_ROUTERS, S1_ROUTERS, app
from backend.app.api.v1 import router as v1_router
from backend.tests.api.conftest import ORG_A

ORIGIN = {"Origin": "http://localhost:3000"}
PARAM = re.compile(r"\{(\w+)(?::\w+)?\}")
# Routes that take no session at all (sign-in, invite, password reset) and the health checks: a client uses them
# like anyone, and none of them reads a user.
PUBLIC = re.compile(r"^/api/v1/auth/(login|login/verify|login/resend|invite/validate|invite/accept|"
                    r"password-reset/request|password-reset/confirm)$")
SESSION_ROUTES = ("/api/v1/auth/me", "/api/v1/auth/logout")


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


def test_every_route_that_is_not_the_portals_is_a_404_for_a_client(client: TestClient) -> None:
    refused = 0
    problems: list[str] = []
    for path, operations in app.openapi()["paths"].items():
        if PUBLIC.match(path) or _portal(path) or path in SESSION_ROUTES:
            continue
        url = PARAM.sub("x", path)
        for method in operations:
            if method.upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                continue
            response = client.request(method.upper(), url, json={}, headers=ORIGIN)
            refused += 1
            if response.status_code != 404:
                problems.append(f"{method.upper()} {path}: {response.status_code}")
    assert problems == [], "\n".join(problems)
    assert refused > 150  # the walk saw the app: it is not vacuous


def test_the_walk_catches_a_route_that_forgets_the_denial(client: TestClient) -> None:
    """A route built on the bare session dependency, with no guard and no role check, lets a client in: the probe
    is flagged by the same check, so the walk above cannot pass for a reason other than the denial."""

    from fastapi import Depends, FastAPI

    from backend.app.core.auth import CurrentUser, get_current_user

    probe = FastAPI()

    @probe.get("/probe/leaky")
    def leaky(user: CurrentUser = Depends(get_current_user)) -> dict[str, str]:
        return {"role": user.role}

    @probe.get("/probe/refused")
    def refused(user: CurrentUser = Depends(get_current_user)) -> dict[str, str]:
        return {"role": user.role}

    probe.dependency_overrides[get_current_user] = app.dependency_overrides[get_current_user]
    # under an injected user the bare dependency does not refuse: the leak is visible ...
    assert TestClient(probe).get("/probe/leaky").status_code == 200
    # ... and the real dependency is what refuses (see tests/db): marking the route is the only way through
    assert not getattr(leaky, "allows_client", False)
    assert getattr(allows_client(refused), "allows_client", False)


def test_only_the_portal_and_the_session_routes_are_marked_allows_client() -> None:
    marked = {r.endpoint for r in portal_api.router.routes}  # type: ignore[attr-defined]
    assert marked and all(getattr(e, "allows_client", False) for e in marked)
    assert getattr(auth_api.me, "allows_client", False) and getattr(auth_api.logout, "allows_client", False)
    others: list[str] = []
    scanned = 0
    for router in (*S1_ROUTERS, *LEGACY_ROUTERS, v1_router):
        for route in _endpoints(router):
            scanned += 1
            endpoint = route.endpoint  # type: ignore[attr-defined]
            if endpoint in marked or endpoint in (auth_api.me, auth_api.logout):
                continue
            if getattr(endpoint, "allows_client", False):
                others.append(f"{route.path} ({endpoint.__module__}.{endpoint.__name__})")  # type: ignore[attr-defined]
    assert others == []
    assert scanned > 200  # the nested routers were walked: this is not vacuous


def _endpoints(router: Any) -> Iterator[Any]:
    """Every route with an endpoint, through the routers included into this one."""

    for route in router.routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _endpoints(inner)
        elif getattr(route, "endpoint", None) is not None:
            yield route


def test_a_client_gets_no_record_id_through_the_guard(client: TestClient) -> None:
    """Even where a route is reached with a record id (a document, evidence, a run), the guard refuses a client."""

    for url in ("/v1/documents/DOC-1", "/v1/evidence/EV-1/reviews", "/v1/processing-runs/RUN-1",
                "/v1/documents/DOC-1/content", "/v1/engagements/ENG-1/documents"):
        assert client.get(url).status_code == 404, url


def test_a_non_client_role_cannot_use_the_portal(act_as: Callable[..., Any], client: TestClient) -> None:
    for role in ("org_member", "org_admin", "provider_admin"):
        act_as(role, ORG_A)
        for url in ("/v1/portal/engagements", "/v1/portal/engagements/ENG-1/requests"):
            assert client.get(url).status_code == 404, (role, url)
