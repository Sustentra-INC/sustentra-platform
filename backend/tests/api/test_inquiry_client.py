"""The team's Inquiry routes refuse a client, who has one read of their own (``tests/db/test_inquiry_portal_db.py``)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.api import inquiry as inquiry_api
from backend.app.core.db import get_db_session
from backend.app.main import app
from backend.tests.api.conftest import ORG_A


def test_the_portal_has_one_inquiry_route_and_it_is_the_clients_own() -> None:
    paths = [p for p in app.openapi()["paths"] if "portal" in p and "inquiry" in p]
    assert paths and {p.split("/portal/", 1)[1] for p in paths} == {"engagements/{engagement_id}/inquiry"}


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
