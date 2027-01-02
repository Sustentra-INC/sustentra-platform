"""BE-9: people see only the engagements they are assigned to - through the real app and Postgres (RLS on).

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user). The route-table coverage
(every route with an engagement or record id runs the guard) is in tests/api/test_engagement_access.py.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.core import db
from backend.app.core.config import Settings
from backend.app.core.rate_limit import limiter
from backend.app.core.security_primitives import hash_token
from backend.app.main import create_app
from backend.app.services.otp_delivery import get_invite_sender, get_task_email_sender
from backend.app.services.sessions import SESSION_COOKIE
from backend.tests.api.conftest import owned_upload_service, seeded_document

asyncpg = pytest.importorskip("asyncpg")
httpx = pytest.importorskip("httpx")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
APP_URL = os.environ.get("TEST_APP_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not (ADMIN_URL and APP_URL), reason="TEST_DATABASE_URL / TEST_APP_DATABASE_URL not set"
)

ORIGIN = "https://app.sustentra.test"
ORG_A = uuid.UUID("aaaaaaaa-0000-0000-0000-0000000000b9")
ORG_B = uuid.UUID("bbbbbbbb-0000-0000-0000-0000000000b9")
A_ADMIN = uuid.UUID("aaaaaaaa-1111-0000-0000-0000000000b9")
M1 = uuid.UUID("aaaaaaaa-2222-0000-0000-0000000000b9")
M2 = uuid.UUID("aaaaaaaa-3333-0000-0000-0000000000b9")
M_SUSPENDED = uuid.UUID("aaaaaaaa-4444-0000-0000-0000000000b9")
M_INVITED = uuid.UUID("aaaaaaaa-5555-0000-0000-0000000000b9")
M_DELETED = uuid.UUID("aaaaaaaa-6666-0000-0000-0000000000b9")
B_ADMIN = uuid.UUID("bbbbbbbb-1111-0000-0000-0000000000b9")
B_MEMBER = uuid.UUID("bbbbbbbb-2222-0000-0000-0000000000b9")
PROVIDER = uuid.UUID("cccccccc-3333-0000-0000-0000000000b9")
TOKENS = {"a_admin": (A_ADMIN, ORG_A), "m1": (M1, ORG_A), "m2": (M2, ORG_A), "b_admin": (B_ADMIN, ORG_B),
          "b_member": (B_MEMBER, ORG_B), "provider": (PROVIDER, None)}
BASE = "/api/v1/engagements"


async def _admin(sql: str, *args: Any) -> Any:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def _seed() -> None:
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        await conn.execute("TRUNCATE sessions, auth_tokens, engagements, users, organizations CASCADE")
        await conn.execute("TRUNCATE audit_logs")
        await conn.execute("INSERT INTO organizations (id, name, slug) VALUES ($1, 'Acme', 'acme'), ($2, 'Beta', 'beta')",
                           ORG_A, ORG_B)
        await conn.execute(
            """
            INSERT INTO users (id, org_id, email, role, status, first_name, last_name) VALUES
              ($1, $2, 'admin@acme.test', 'org_admin', 'active', 'Ada', 'Admin'),
              ($3, $2, 'm1@acme.test', 'org_member', 'active', 'Mia', 'One'),
              ($4, $2, 'm2@acme.test', 'org_member', 'active', NULL, NULL),
              ($5, $2, 'susp@acme.test', 'org_member', 'suspended', NULL, NULL),
              ($6, $2, 'inv@acme.test', 'org_member', 'invited', NULL, NULL),
              ($7, $2, 'del@acme.test', 'org_member', 'deleted', NULL, NULL),
              ($8, $9, 'admin@beta.test', 'org_admin', 'active', NULL, NULL),
              ($10, $9, 'member@beta.test', 'org_member', 'active', NULL, NULL),
              ($11, NULL, 'ops@sustentra.test', 'provider_admin', 'active', NULL, NULL)
            """,
            A_ADMIN, ORG_A, M1, M2, M_SUSPENDED, M_INVITED, M_DELETED, B_ADMIN, ORG_B, B_MEMBER, PROVIDER)
        now = datetime.now(UTC)
        for token, (user_id, org_id) in TOKENS.items():
            await conn.execute(
                "INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
                "VALUES ($1, $2, $3, $4, $5, $4)", user_id, org_id, hash_token(token), now, now + timedelta(days=1))
    finally:
        await conn.close()


@pytest.fixture(autouse=True)
def seeded(tmp_path: Path) -> Iterator[None]:
    limiter.reset()
    asyncio.run(_seed())
    original = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service)
    yield
    documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                     storage_service=original[2])


def _app(engine: Any) -> Any:
    app = create_app(Settings(environment="test", git_sha="t", ALLOWED_ORIGINS=ORIGIN))  # type: ignore[call-arg]
    sessionmaker = db.build_sessionmaker(engine)

    async def session_dep() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session, session.begin():
            yield session

    app.dependency_overrides[db.get_db_session] = session_dep
    app.dependency_overrides[db.get_sessionmaker_dependency] = lambda: sessionmaker
    app.dependency_overrides[get_invite_sender] = lambda: (lambda to, link: None)
    app.dependency_overrides[get_task_email_sender] = lambda: (lambda template, to, variables: True)
    return app


async def _call(method: str, path: str, token: str | None, body: Any = None) -> Any:
    engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
    try:
        transport = httpx.ASGITransport(app=_app(engine))
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
            cookies = {SESSION_COOKIE: token} if token else None
            return await client.request(method, path, cookies=cookies, json=body, headers={"Origin": ORIGIN})
    finally:
        await engine.dispose()


def call(method: str, path: str, token: str | None = "m1", body: Any = None) -> Any:
    return asyncio.run(_call(method, path, token, body))


def create(token: str = "m1", name: str = "FY2024") -> dict:
    response = call("POST", BASE, token, {"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def seed_engagement(org: uuid.UUID = ORG_A, name: str = "Seeded", status: str = "active") -> uuid.UUID:
    return asyncio.run(_admin("INSERT INTO engagements (org_id, name, status) VALUES ($1, $2, $3) RETURNING id",
                              org, name, status))[0]["id"]


def members_of(engagement_id: Any, live_only: bool = True) -> list[Any]:
    sql = "SELECT * FROM engagement_members WHERE engagement_id = $1" + (" AND removed_at IS NULL" if live_only else "")
    return asyncio.run(_admin(sql + " ORDER BY added_at", uuid.UUID(str(engagement_id))))


def add(engagement_id: Any, user_id: uuid.UUID) -> None:
    asyncio.run(_admin("INSERT INTO engagement_members (org_id, engagement_id, user_id) VALUES ($1, $2, $3)",
                       ORG_A, uuid.UUID(str(engagement_id)), user_id))


def use_documents(engagement_id: Any, tmp_path: Path) -> None:
    doc = {**seeded_document("EV-B9", ORG_A, "DOC-B9"), "engagement_id": str(engagement_id)}
    documents_api.configure_services(upload_service=owned_upload_service(tmp_path, [doc]))


# --- the rule ------------------------------------------------------------------------------------

def test_a_member_sees_their_engagement_and_a_non_member_gets_404(tmp_path: Path) -> None:
    mine = create("m1", "Mine")
    use_documents(mine["id"], tmp_path)
    assert [e["id"] for e in call("GET", BASE, "m1").json()["items"]] == [mine["id"]]
    assert call("GET", f"{BASE}/{mine['id']}", "m1").status_code == 200
    assert call("GET", "/api/v1/documents/DOC-B9", "m1").status_code == 200

    # m2 is in the same org but not on it: the list, the detail, the documents, evidence and reviews all say 404
    assert call("GET", BASE, "m2").json()["items"] == []
    for url in (f"{BASE}/{mine['id']}", f"{BASE}/{mine['id']}/documents", f"{BASE}/{mine['id']}/evidence-tree",
                f"{BASE}/{mine['id']}/recalculation", f"{BASE}/{mine['id']}/methodology-review",
                f"{BASE}/{mine['id']}/members", "/api/v1/documents/DOC-B9", "/api/v1/documents/DOC-B9/reviews",
                "/api/v1/documents/DOC-B9/download", "/api/v1/evidence/EV-B9", "/api/v1/evidence/EV-B9/reviews",
                "/api/v1/pipeline/evidence/EV-B9/status"):
        response = call("GET", url, "m2")
        assert response.status_code == 404, (url, response.status_code)
    for method, url, body in (("PATCH", f"{BASE}/{mine['id']}", {"name": "x"}),
                              ("POST", f"{BASE}/{mine['id']}/requests", {}),
                              ("PUT", "/api/v1/evidence/EV-B9/fields/f/review", {"candidate": {}, "decision": "approved"}),
                              ("POST", "/api/v1/documents/DOC-B9/processing-runs", {})):
        assert call(method, url, "m2", body).status_code == 404, url
    assert call("GET", f"{BASE}/{mine['id']}", "m1").json()["name"] == "Mine"  # nothing changed


def test_admins_see_everything_in_their_org_and_provider_reads() -> None:
    first = create("m1", "First")
    second = create("m2", "Second")
    seeded_id = seed_engagement(name="No members at all")
    ids = {e["id"] for e in call("GET", BASE, "a_admin").json()["items"]}
    assert ids == {first["id"], second["id"], str(seeded_id)}
    assert call("GET", f"{BASE}/{first['id']}", "a_admin").status_code == 200
    assert call("PATCH", f"{BASE}/{str(seeded_id)}", "a_admin", {"name": "Renamed"}).status_code == 200
    assert {e["id"] for e in call("GET", BASE, "provider").json()["items"]} == ids
    assert call("GET", f"{BASE}/{first['id']}/members", "provider").status_code == 200
    assert call("POST", f"{BASE}/{first['id']}/members", "provider", {"user_id": str(M2)}).status_code == 403


def test_the_list_follows_membership_in_one_query_shape() -> None:
    engagements = [create("m1", f"E{i}") for i in range(5)]
    assert len(call("GET", BASE, "m1").json()["items"]) == 5
    call("DELETE", f"{BASE}/{engagements[0]['id']}/members/{M1}", "a_admin")
    assert {e["id"] for e in call("GET", BASE, "m1").json()["items"]} == {e["id"] for e in engagements[1:]}


def test_archived_engagements_keep_their_members() -> None:
    mine = create("m1")
    call("PATCH", f"{BASE}/{mine['id']}", "m1", {"status": "archived"})
    assert call("GET", f"{BASE}/{mine['id']}", "m1").status_code == 200
    assert call("GET", f"{BASE}/{mine['id']}", "m2").status_code == 404
    assert [e["id"] for e in call("GET", f"{BASE}?include_archived=true", "m1").json()["items"]] == [mine["id"]]


def test_another_orgs_engagement_is_404_for_every_role() -> None:
    mine = create("m1")
    for token in ("b_admin", "b_member"):
        assert call("GET", f"{BASE}/{mine['id']}", token).status_code == 404
        assert call("GET", f"{BASE}/{mine['id']}/members", token).status_code == 404
        assert call("POST", f"{BASE}/{mine['id']}/members", token, {"user_id": str(B_MEMBER)}).status_code == 404
        assert call("DELETE", f"{BASE}/{mine['id']}/members/{M1}", token).status_code == 404
    assert len(members_of(mine["id"])) == 1


# --- creating ------------------------------------------------------------------------------------

def test_the_creator_becomes_a_member_but_an_admin_does_not() -> None:
    by_member = create("m1")
    by_admin = create("a_admin")
    assert [r["user_id"] for r in members_of(by_member["id"])] == [M1]
    assert members_of(by_member["id"])[0]["added_by"] == M1 and members_of(by_member["id"])[0]["access"] == "member"
    assert members_of(by_admin["id"]) == []  # admins see all: no row needed
    events = asyncio.run(_admin("SELECT event_type, actor_user_id, target_id, metadata FROM audit_logs "
                                "WHERE event_type = 'engagement_member_added'"))
    assert [(e["actor_user_id"], e["target_id"]) for e in events] == [(M1, by_member["id"])]


# --- the member routes ---------------------------------------------------------------------------

def test_list_add_and_remove_members() -> None:
    eng = create("m1")
    path = f"{BASE}/{eng['id']}/members"
    listed = call("GET", path, "m1").json()["items"]
    assert [(m["user_id"], m["name"], m["email"], m["role"]) for m in listed] == [
        (str(M1), "Mia One", "m1@acme.test", "org_member")]

    added = call("POST", path, "m1", {"user_id": str(M2)})
    assert added.status_code == 201, added.text
    assert added.json()["name"] == "m2@acme.test"  # no name: the email stands in
    assert call("GET", f"{BASE}/{eng['id']}", "m2").status_code == 200  # m2 can now see it
    assert {m["email"] for m in call("GET", path, "a_admin").json()["items"]} == {"m1@acme.test", "m2@acme.test"}

    removed = call("DELETE", f"{path}/{M2}", "m1")
    assert removed.status_code == 204 and removed.content == b""
    assert call("GET", f"{BASE}/{eng['id']}", "m2").status_code == 404
    assert [m["email"] for m in call("GET", path, "m1").json()["items"]] == ["m1@acme.test"]


def test_adding_twice_is_idempotent_and_re_adding_inserts_a_new_row() -> None:
    eng = create("m1")
    path = f"{BASE}/{eng['id']}/members"
    assert call("POST", path, "m1", {"user_id": str(M2)}).status_code == 201
    again = call("POST", path, "m1", {"user_id": str(M2)})
    assert again.status_code == 200 and again.json()["user_id"] == str(M2)
    assert len(members_of(eng["id"])) == 2

    call("DELETE", f"{path}/{M2}", "m1")
    assert call("POST", path, "m1", {"user_id": str(M2)}).status_code == 201  # back on: a second row for m2
    rows = [r for r in members_of(eng["id"], live_only=False) if r["user_id"] == M2]
    assert len(rows) == 2 and sum(r["removed_at"] is None for r in rows) == 1
    removed = [r for r in rows if r["removed_at"] is not None][0]
    assert removed["removed_by"] == M1  # who removed it is kept


def test_double_submit_races_leave_one_live_row() -> None:
    eng = create("m1")

    async def race() -> list[int]:
        results = await asyncio.gather(*[_call("POST", f"{BASE}/{eng['id']}/members", "m1", {"user_id": str(M2)})
                                         for _ in range(5)])
        return sorted(r.status_code for r in results)

    codes = asyncio.run(race())
    assert codes.count(201) == 1 and codes.count(200) == 4
    assert len([r for r in members_of(eng["id"]) if r["user_id"] == M2]) == 1


@pytest.mark.parametrize("user_id", [B_MEMBER, M_SUSPENDED, M_DELETED, PROVIDER, uuid.uuid4()])
def test_a_user_who_is_not_active_or_invited_in_the_org_is_422(user_id: uuid.UUID) -> None:
    eng = create("m1")
    response = call("POST", f"{BASE}/{eng['id']}/members", "m1", {"user_id": str(user_id)})
    assert response.status_code == 422 and response.json()["detail"] == "user_not_in_org"
    assert len(members_of(eng["id"])) == 1


def test_an_invited_user_can_be_added() -> None:
    eng = create("m1")
    assert call("POST", f"{BASE}/{eng['id']}/members", "m1", {"user_id": str(M_INVITED)}).status_code == 201


@pytest.mark.parametrize("body", [None, {}, {"user_id": None}, {"user_id": "not-a-uuid"}, {"user_id": ""},
                                  {"user_id": "x" * 10_000}, {"user_id": "é😀"}, {"user_id": 5}, []])
def test_member_add_validation_is_422_never_500(body: Any) -> None:
    eng = create("m1")
    assert call("POST", f"{BASE}/{eng['id']}/members", "m1", body).status_code == 422


def test_removing_someone_who_is_not_a_member_is_404() -> None:
    eng = create("m1")
    path = f"{BASE}/{eng['id']}/members"
    for who in (str(M2), "not-a-uuid", str(uuid.uuid4()), "é😀", "x" * 5000):
        assert call("DELETE", f"{path}/{who}", "m1").status_code == 404, who
    call("POST", path, "m1", {"user_id": str(M2)})
    call("DELETE", f"{path}/{M2}", "m1")
    assert call("DELETE", f"{path}/{M2}", "m1").status_code == 404  # a second remove: nothing to remove


def test_the_last_member_cannot_be_removed_when_no_admin_exists() -> None:
    eng = create("m1")
    path = f"{BASE}/{eng['id']}/members"
    # an admin exists: the last member can go (admins still see the engagement)
    assert call("DELETE", f"{path}/{M1}", "a_admin").status_code == 204

    other = create("m1", "Other")
    asyncio.run(_admin("UPDATE users SET status = 'suspended' WHERE id = $1", A_ADMIN))  # no active admin left
    blocked = call("DELETE", f"{BASE}/{other['id']}/members/{M1}", "m1")
    assert blocked.status_code == 409 and blocked.json()["detail"] == "last_member"
    assert len(members_of(other["id"])) == 1
    # with two members, one may leave
    call("POST", f"{BASE}/{other['id']}/members", "m1", {"user_id": str(M2)})
    assert call("DELETE", f"{BASE}/{other['id']}/members/{M1}", "m1").status_code == 204
    assert call("DELETE", f"{BASE}/{other['id']}/members/{M2}", "m2").status_code == 409  # now m2 is the last


def test_a_non_member_cannot_manage_members() -> None:
    eng = create("m1")
    path = f"{BASE}/{eng['id']}/members"
    assert call("POST", path, "m2", {"user_id": str(M2)}).status_code == 404  # cannot add themselves
    assert call("DELETE", f"{path}/{M1}", "m2").status_code == 404
    assert len(members_of(eng["id"])) == 1


def test_signed_out_is_401_and_unknown_engagements_are_404() -> None:
    eng = create("m1")
    assert call("GET", f"{BASE}/{eng['id']}/members", None).status_code == 401
    for token in ("m1", "a_admin"):
        for eid in (str(uuid.uuid4()), "not-a-uuid", "é😀"):
            assert call("GET", f"{BASE}/{eid}/members", token).status_code == 404
            assert call("POST", f"{BASE}/{eid}/members", token, {"user_id": str(M2)}).status_code == 404


def test_member_changes_are_audited_with_ids_only() -> None:
    eng = create("m1")
    call("POST", f"{BASE}/{eng['id']}/members", "a_admin", {"user_id": str(M2)})
    call("POST", f"{BASE}/{eng['id']}/members", "a_admin", {"user_id": str(M2)})  # idempotent: no second event
    call("DELETE", f"{BASE}/{eng['id']}/members/{M2}", "a_admin")
    rows = asyncio.run(_admin("SELECT event_type, org_id, actor_user_id, target_type, target_id, metadata "
                              "FROM audit_logs WHERE event_type LIKE 'engagement_member_%' ORDER BY created_at, id"))
    by_actor = [(r["event_type"], r["actor_user_id"]) for r in rows if r["actor_user_id"] == A_ADMIN]
    assert by_actor == [("engagement_member_added", A_ADMIN), ("engagement_member_removed", A_ADMIN)]
    for row in rows:
        assert row["org_id"] == ORG_A and row["target_type"] == "engagement" and row["target_id"] == eng["id"]
        assert "@" not in str(row["metadata"])  # ids only, never an email


# --- the table -----------------------------------------------------------------------------------

def test_the_table_is_add_only_and_isolated_by_org() -> None:
    eng = create("m1")

    async def as_app(tenant: uuid.UUID | None, sql: str, *args: Any) -> Any:
        conn = await asyncpg.connect(APP_URL)
        try:
            async with conn.transaction():
                if tenant is not None:
                    await conn.execute("SELECT set_config('app.tenant_id', $1, true)", str(tenant))
                return await conn.fetch(sql, *args)
        finally:
            await conn.close()

    assert len(asyncio.run(as_app(ORG_A, "SELECT * FROM engagement_members"))) == 1
    assert asyncio.run(as_app(ORG_B, "SELECT * FROM engagement_members")) == []
    assert asyncio.run(as_app(None, "SELECT * FROM engagement_members")) == []
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
        asyncio.run(as_app(ORG_A, "DELETE FROM engagement_members"))
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):  # only the removal columns may change
        asyncio.run(as_app(ORG_A, "UPDATE engagement_members SET user_id = $1", M2))
    with pytest.raises(asyncpg.exceptions.UniqueViolationError):
        add(eng["id"], M1)  # a second live row for the same person
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        asyncio.run(_admin("INSERT INTO engagement_members (org_id, engagement_id, user_id, access) "
                           "VALUES ($1, $2, $3, 'owner')", ORG_A, uuid.UUID(eng["id"]), M2))


def test_tasks_cannot_name_an_engagement_the_member_cannot_see() -> None:
    eng = create("m1")
    body = {"title": "Chase the bill", "assignee_user_id": str(A_ADMIN), "engagement_id": eng["id"]}
    tasks = f"/api/v1/orgs/{ORG_A}/tasks"
    refused = call("POST", tasks, "m2", body)
    assert refused.status_code == 422, refused.text
    assert call("POST", tasks, "m1", body).status_code == 201

# --- the last member counts only people who can still use the engagement -----------------------------

def test_a_suspended_members_row_does_not_keep_the_engagement_reachable() -> None:
    eng = create("m1")
    path = f"{BASE}/{eng['id']}/members"
    add(eng["id"], M_SUSPENDED)
    asyncio.run(_admin("UPDATE users SET status = 'suspended' WHERE id = $1", A_ADMIN))  # no active admin
    blocked = call("DELETE", f"{path}/{M1}", "m1")  # the only active member: the suspended row does not count
    assert blocked.status_code == 409 and blocked.json()["detail"] == "last_member"
    # removing the suspended person leaves the active one: allowed
    assert call("DELETE", f"{path}/{M_SUSPENDED}", "m1").status_code == 204


def test_an_active_admin_lets_the_last_member_go_and_an_invited_member_counts() -> None:
    eng = create("m1")
    path = f"{BASE}/{eng['id']}/members"
    call("POST", path, "m1", {"user_id": str(M_INVITED)})
    asyncio.run(_admin("UPDATE users SET status = 'suspended' WHERE id = $1", A_ADMIN))
    assert call("DELETE", f"{path}/{M1}", "m1").status_code == 204  # the invited person is still a live member
    assert call("DELETE", f"{path}/{M_INVITED}", "m1").status_code == 404  # m1 is off the engagement now


# --- tasks ---------------------------------------------------------------------------------------

def test_a_task_cannot_be_assigned_to_a_member_who_is_not_on_the_engagement() -> None:
    eng = create("m1")
    tasks = f"/api/v1/orgs/{ORG_A}/tasks"
    body = {"title": "Chase the bill", "assignee_user_id": str(M2), "engagement_id": eng["id"]}
    refused = call("POST", tasks, "m1", body)
    assert refused.status_code == 422 and refused.json()["detail"] == "assignee_not_member"
    admin_assignee = call("POST", tasks, "m1", {**body, "assignee_user_id": str(A_ADMIN)})
    assert admin_assignee.status_code == 201  # org admins see every engagement
    call("POST", f"{BASE}/{eng['id']}/members", "m1", {"user_id": str(M2)})
    assert call("POST", tasks, "m1", body).status_code == 201
    no_engagement = {"title": "General", "assignee_user_id": str(M2)}
    assert call("POST", tasks, "m1", no_engagement).status_code == 201


# --- invites -------------------------------------------------------------------------------------

def _invite(body: dict, token: str = "a_admin", bulk: bool = False) -> Any:
    return call("POST", f"/api/v1/orgs/{ORG_A}/invites" + ("/bulk" if bulk else ""), token, body)


def test_an_invite_adds_the_person_to_the_named_engagements() -> None:
    first, second = create("m1", "One"), create("m1", "Two")
    response = _invite({"email": "new@acme.test", "role": "org_member", "first_name": "Nia", "last_name": "New",
                        "engagement_ids": [first["id"], second["id"], first["id"]]})
    assert response.status_code == 201, response.text
    invited = uuid.UUID(response.json()["user_id"])
    assert {r["engagement_id"] for r in asyncio.run(_admin(
        "SELECT engagement_id FROM engagement_members WHERE user_id = $1 AND removed_at IS NULL", invited))} == {
        uuid.UUID(first["id"]), uuid.UUID(second["id"])}
    events = asyncio.run(_admin("SELECT count(*) AS n FROM audit_logs WHERE event_type = 'engagement_member_added' "
                                "AND metadata->>'user_id' = $1", str(invited)))
    assert events[0]["n"] == 2


def test_an_invite_without_engagements_adds_nobody_and_an_admin_gets_no_rows() -> None:
    eng = create("m1")
    plain = _invite({"email": "plain@acme.test", "role": "org_member", "first_name": "P", "last_name": "L"})
    assert plain.status_code == 201
    admin = _invite({"email": "boss@acme.test", "role": "org_admin", "first_name": "B", "last_name": "L",
                     "engagement_ids": [eng["id"]]})
    assert admin.status_code == 201
    rows = asyncio.run(_admin("SELECT user_id FROM engagement_members WHERE engagement_id = $1",
                              uuid.UUID(eng["id"])))
    assert [r["user_id"] for r in rows] == [M1]


@pytest.mark.parametrize("ids", [["not-a-uuid"], [str(uuid.uuid4())], 5, [None]])
def test_an_invite_with_unknown_or_malformed_engagements_is_refused_and_writes_nothing(ids: Any) -> None:
    response = _invite({"email": "bad@acme.test", "role": "org_member", "first_name": "B", "last_name": "L",
                        "engagement_ids": ids})
    assert response.status_code == 422
    assert asyncio.run(_admin("SELECT 1 FROM users WHERE email = 'bad@acme.test'")) == []


def test_another_orgs_engagement_cannot_be_named_in_an_invite() -> None:
    theirs = create("b_member", "Beta's")
    for bulk, body in ((False, {"email": "x@acme.test", "role": "org_member", "first_name": "X", "last_name": "Y"}),
                       (True, {"emails": ["x@acme.test"], "role": "org_member"})):
        response = _invite({**body, "engagement_ids": [theirs["id"]]}, bulk=bulk)
        assert response.status_code == 422 and response.json()["detail"] == "engagement_not_in_org"
    assert asyncio.run(_admin("SELECT 1 FROM users WHERE email = 'x@acme.test'")) == []


def test_a_bulk_invite_adds_every_new_person_to_the_engagements() -> None:
    eng = create("m1")
    response = _invite({"emails": ["a1@acme.test", "a2@acme.test", "bad-email"], "role": "org_member",
                        "engagement_ids": [eng["id"]]}, bulk=True)
    assert response.status_code == 201, response.text
    assert response.json()["invited"] == 2
    rows = asyncio.run(_admin("SELECT count(*) AS n FROM engagement_members WHERE engagement_id = $1 "
                              "AND removed_at IS NULL", uuid.UUID(eng["id"])))
    assert rows[0]["n"] == 3  # m1 and the two new people


def test_member_changes_show_in_the_activity_feed() -> None:
    """DA-4: add and remove write events the Activity log shows, naming the member; a no-op add writes none."""

    eng = create("m1")
    path = f"{BASE}/{eng['id']}/members"
    assert call("POST", path, "m1", {"user_id": str(M2)}).status_code == 201
    assert call("POST", path, "m1", {"user_id": str(M2)}).status_code == 200  # already a member: no event
    assert call("DELETE", f"{path}/{M2}", "m1").status_code == 204
    feed = call("GET", f"{BASE}/{eng['id']}/activity?types=engagement_member_added,engagement_member_removed", "a_admin")
    assert feed.status_code == 200, feed.text
    got = feed.json()["items"]
    assert [i["event_type"] for i in got] == ["engagement_member_removed", "engagement_member_added",
                                              "engagement_member_added"]  # removed, m2 added, the creator
    assert got[0]["summary"].endswith("removed m2@acme.test from the engagement")
    assert got[1]["summary"].endswith("added m2@acme.test to the engagement")
    assert got[0]["target"] == {"type": "user", "id": str(M2), "name": "m2@acme.test"}
    assert call("GET", f"{BASE}/{eng['id']}/activity", "b_member").status_code == 404
