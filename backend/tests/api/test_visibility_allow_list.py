"""The engagement visibility wall is an allow-list: only org_admin and provider staff see every engagement,
an org_member sees their team memberships, a client their client memberships, and any other (new or unknown) role
sees nothing. No database: the membership lookups are faked."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.api import engagement_access as access
from backend.app.services import engagement_member_service as members
from backend.tests.api.conftest import ORG_A, make_user


class FakeDb:
    info: dict[str, Any]

    def __init__(self) -> None:
        self.info = {}


@pytest.fixture(autouse=True)
def memberships(monkeypatch: pytest.MonkeyPatch) -> None:
    async def own(db: Any, user_id: Any, ids: list[str]) -> set[str]:
        return set(ids)  # every lookup says "yes": only the role decides in these tests

    monkeypatch.setattr(members, "member_engagement_ids", own)
    monkeypatch.setattr(members, "client_engagement_ids", own)


def can_see(role: str) -> bool:
    user = make_user(role, ORG_A)
    return asyncio.run(access.accessible_ids(FakeDb(), user, {"ENG-1"}))  # type: ignore[arg-type]


def test_admins_and_provider_staff_see_all_and_the_membership_roles_see_their_own() -> None:
    assert not access.restricted(make_user("org_admin", ORG_A))
    assert not access.restricted(make_user("provider_admin"))
    assert access.restricted(make_user("org_member", ORG_A)) and access.restricted(make_user("client", ORG_A))
    assert can_see("org_admin") and can_see("provider_admin") and can_see("org_member") and can_see("client")


@pytest.mark.parametrize("role", ["auditor_reviewer", "viewer", "", "ORG_ADMIN", "superuser"])
def test_an_unknown_or_new_role_sees_no_engagement_even_with_a_membership_row(role: str) -> None:
    user = make_user(role, ORG_A)
    assert access.restricted(user)
    assert can_see(role) is False
    with pytest.raises(Exception) as caught:
        asyncio.run(access.require_engagement_access(FakeDb(), user, "ENG-1"))  # type: ignore[arg-type]
    assert getattr(caught.value, "status_code", None) == 404
    with pytest.raises(Exception) as record:  # a document / evidence id fails closed as well
        asyncio.run(access.enforce(FakeDb(), user, "document_id", "DOC-1"))  # type: ignore[arg-type]
    assert getattr(record.value, "status_code", None) == 404
