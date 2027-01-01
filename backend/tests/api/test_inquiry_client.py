"""Inquiry is the audit team's: no portal route and no portal answer holds any of it, and a client is refused."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import inquiry as inquiry_api
from backend.app.api import portal as portal_api
from backend.app.core.db import get_db_session
from backend.app.main import app
from backend.app.services import client_portal_service
from backend.tests.api.conftest import ORG_A


def test_the_client_portal_holds_nothing_of_inquiry() -> None:
    assert not [p for p in app.openapi()["paths"] if "portal" in p and "inquiry" in p]
    for module in (portal_api, client_portal_service):
        assert "inquiry" not in inspect.getsource(module).lower()


@pytest.mark.parametrize(("method", "path"), sorted(
    (method, "/api" + route.path) for route in inquiry_api.router.routes for method in route.methods))
def test_a_client_is_refused_on_every_inquiry_route(act_as: Callable[..., Any], method: str, path: str) -> None:
    async def no_db() -> Any:
        yield None

    app.dependency_overrides[get_db_session] = no_db
    act_as("client", ORG_A)
    try:
        url = path.replace("{engagement_id}", "ENG-1").replace("{line_id}", "x")
        response = TestClient(app).request(method, url, json={}, headers={"Origin": "http://localhost:3000"})
    finally:
        app.dependency_overrides.pop(get_db_session, None)
    assert (response.status_code, response.json()) == (404, {"detail": "not_found"})
