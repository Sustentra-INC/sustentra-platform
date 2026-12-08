"""R-6: the Scope 3 data-scope refusal (M8), the uploader's display name (L9) and the organisation name on
/auth/me, against real Postgres + RLS."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import text

from backend.app.core import db
from backend.app.services.uploader_names import with_uploader_names
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is the autouse seeding fixture
    APP_URL,
    BASE,
    ORG_A,
    ORG_B,
    _admin,
    call,
    create,
    seeded,
)

pytestmark = pytest.mark.skipif(not APP_URL, reason="TEST_APP_DATABASE_URL not set")


# --- M8 ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("value", ["Scope 1, 2, and 3", "Scope 3", "scope 1-3", "Scope three", "Scopes I, II and III",
                                   "Scope 1 & 2 (3 sites)", "Scope 1, 2, and \uff13", "Scope 1 & 2 & THREE"])
def test_create_refuses_a_data_scope_that_names_scope_3(value: str) -> None:
    response = call("POST", BASE, "a_member", {"name": "X", "client_name": "Acme", "settings": {"dataScope": value}})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "scope3_not_available"
    assert "Scope 3 is not available yet" in detail["message"]


@pytest.mark.parametrize("value", [["Scope 1 & 2"], {"scope": "Scope 1 & 2"}, "", "scope 1 & 2", "Scope 1 & 2 ",
                                   "Scope 1 only", "Everything", 12, None, True])
def test_create_refuses_any_other_data_scope(value: Any) -> None:
    response = call("POST", BASE, "a_member", {"name": "X", "client_name": "Acme", "settings": {"dataScope": value}})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "data_scope_invalid"


def test_update_refuses_a_new_scope_3_data_scope_and_keeps_the_stored_one() -> None:
    created = create(settings={"dataScope": "Scope 1 & 2"})
    response = call("PATCH", f"{BASE}/{created['id']}", body={"settings": {"dataScope": "Scope 1, 2, and 3"}})
    assert response.status_code == 422 and response.json()["detail"]["code"] == "scope3_not_available"
    assert call("GET", f"{BASE}/{created['id']}").json()["settings"]["dataScope"] == "Scope 1 & 2"


def test_scope_1_and_2_is_accepted() -> None:
    created = create(settings={"dataScope": "Scope 1 & 2"})
    assert created["settings"]["dataScope"] == "Scope 1 & 2"


def test_an_engagement_that_already_stored_scope_3_keeps_saving() -> None:
    created = create(settings={"dataScope": "Scope 1 & 2"})
    asyncio.run(_admin("UPDATE engagements SET settings = jsonb_set(settings, '{dataScope}', '\"Scope 1, 2, and 3\"') "
                       "WHERE id = $1::uuid", created["id"]))
    same = call("PATCH", f"{BASE}/{created['id']}", body={"settings": {"dataScope": "Scope 1, 2, and 3",
                                                                       "assuranceLevel": "Limited"}})
    assert same.status_code == 200, same.text
    assert same.json()["settings"]["dataScope"] == "Scope 1, 2, and 3"
    other = call("PATCH", f"{BASE}/{created['id']}", body={"settings": {"dataScope": "Scope 3 only"}})
    assert other.status_code == 422  # a different value naming Scope 3 is still refused
    back = call("PATCH", f"{BASE}/{created['id']}", body={"settings": {"dataScope": "Scope 1 & 2"}})
    assert back.status_code == 200 and back.json()["settings"]["dataScope"] == "Scope 1 & 2"  # and the allowed one is fine
    nothing = call("PATCH", f"{BASE}/{created['id']}", body={"settings": {"assuranceLevel": "Limited"}})
    assert nothing.status_code == 200  # no dataScope sent: nothing to check


# --- /auth/me org_name -----------------------------------------------------------------------
def test_me_returns_the_organisation_name() -> None:
    body = call("GET", "/api/v1/auth/me", "a_member").json()
    assert body["org_name"] == "Acme" and body["org_slug"] == "acme"
    assert call("GET", "/api/v1/auth/me", "b_member").json()["org_name"] == "Beta"
    provider = call("GET", "/api/v1/auth/me", "provider").json()
    assert provider["org_id"] is None and provider["org_name"] is None


# --- L9 ---------------------------------------------------------------------------------------
async def _names(tenant: str | None, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
    try:
        async with db.build_sessionmaker(engine)() as session, session.begin():
            if tenant is None:
                await session.execute(text("SELECT set_config('app.is_provider', 'true', true), "
                                           "set_config('app.tenant_id', '', true)"))
            else:
                await session.execute(text("SELECT set_config('app.tenant_id', :t, true), "
                                           "set_config('app.is_provider', 'false', true)"), {"t": tenant})
            return await with_uploader_names(session, documents)
    finally:
        await engine.dispose()


def _docs() -> list[dict[str, Any]]:
    return [
        {"document_id": "d1", "org_id": str(ORG_A), "uploaded_by": "Member@Acme.test"},      # named, any case
        {"document_id": "d2", "org_id": str(ORG_A), "uploaded_by": "admin@acme.test"},       # no name on file
        {"document_id": "d3", "org_id": str(ORG_A), "uploaded_by": "gone@acme.test"},        # no such user
        {"document_id": "d4", "org_id": str(ORG_B), "uploaded_by": "member@beta.test"},      # another org
        {"document_id": "d5", "org_id": None, "uploaded_by": "member@acme.test"},            # no org recorded
    ]


def test_uploader_name_is_added_and_never_crosses_organizations() -> None:
    asyncio.run(_admin("UPDATE users SET first_name='Maya', last_name='Okafor' WHERE email='member@acme.test'"))
    asyncio.run(_admin("UPDATE users SET full_name='Ben Beta' WHERE email='member@beta.test'"))
    seen = {d["document_id"]: d for d in asyncio.run(_names(str(ORG_A), _docs()))}
    assert seen["d1"]["uploaded_by_name"] == "Maya Okafor" and seen["d1"]["uploaded_by"] == "Member@Acme.test"
    assert seen["d2"]["uploaded_by_name"] is None
    assert seen["d3"]["uploaded_by_name"] is None
    assert seen["d4"]["uploaded_by_name"] is None  # org A's session cannot read org B's users (RLS)
    assert seen["d5"]["uploaded_by_name"] is None
    as_provider = {d["document_id"]: d for d in asyncio.run(_names(None, _docs()))}
    assert as_provider["d4"]["uploaded_by_name"] == "Ben Beta"  # a provider sees every org
    assert as_provider["d1"]["uploaded_by_name"] == "Maya Okafor"


def test_a_failed_name_lookup_leaves_names_null_without_breaking_the_session() -> None:
    class Broken:
        def begin_nested(self) -> Any:
            raise RuntimeError("boom")

    out = asyncio.run(with_uploader_names(Broken(), _docs()))  # type: ignore[arg-type]
    assert all(d["uploaded_by_name"] is None for d in out) and len(out) == 5
