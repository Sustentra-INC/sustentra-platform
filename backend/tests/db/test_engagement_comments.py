"""BE-2: engagement comments through the real app and Postgres RLS: CRUD, add-only versions, tombstones,
roles, org isolation, hostile input, the double submit and the summary, the audit trail, and the table's
privileges.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from backend.app.api import documents as documents_api
from backend.app.core.security_primitives import hash_token
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_MEMBER,
    APP_URL,
    BASE,
    ORG_A,
    _admin,
    asyncpg,
    call,
    create as _create,
    pytestmark,
    seeded,
)

A_MEMBER_2 = uuid.UUID("aaaaaaaa-4444-0000-0000-0000000000e1")


def create(token: str = "a_member", **fields: Any) -> dict:
    """An engagement, with the second org-A member on it too (BE-9: members see only what they are added to)."""

    made = _create(token, **fields)
    if token != "b_member":
        asyncio.run(_admin("INSERT INTO engagement_members (org_id, engagement_id, user_id) VALUES ($1, $2, $3)",
                           ORG_A, uuid.UUID(made["id"]), A_MEMBER_2))
    return made


@pytest.fixture(autouse=True)
def second_member(seeded: None) -> None:  # noqa: F811
    """A second org-A member (not an admin), with a session."""

    async def seed() -> None:
        await _admin("INSERT INTO users (id, org_id, email, role) VALUES ($1, $2, 'two@acme.test', 'org_member')",
                     A_MEMBER_2, ORG_A)
        now = datetime.now(UTC)
        await _admin("INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
                     "VALUES ($1, $2, $3, $4, $5, $4)", A_MEMBER_2, ORG_A, hash_token("a_member_2"), now,
                     now + timedelta(days=1))

    asyncio.run(seed())


@pytest.fixture
def documents(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    store: dict[str, dict[str, Any]] = {}

    class Stub:
        def get_document(self, document_id: str) -> dict[str, Any] | None:
            return store.get(document_id)

    monkeypatch.setattr(documents_api, "current_upload_service", lambda: Stub())
    return store


def url(engagement_id: str, *rest: str) -> str:
    return "/".join([f"{BASE}/{engagement_id}/comments", *rest])


def add(engagement_id: str, body: str = "Check the boundary", target_type: str = "methodology_field",
        target_key: str = "boundary:approach", token: str = "a_member") -> Any:
    return call("POST", url(engagement_id), token,
                {"target_type": target_type, "target_key": target_key, "body": body})


def comment(engagement_id: str, **kw: Any) -> dict[str, Any]:
    response = add(engagement_id, **kw)
    assert response.status_code == 201, response.text
    return response.json()


def audit(event: str) -> list[Any]:
    return asyncio.run(_admin("SELECT actor_user_id, target_id, metadata::text AS metadata FROM audit_logs "
                              "WHERE event_type = $1 ORDER BY created_at, id", event))


# --- CRUD ---------------------------------------------------------------------------

def test_create_list_edit_delete_keeps_versions_and_the_tombstone_hides_the_body() -> None:
    engagement = create()["id"]
    made = comment(engagement, body="  Why is the boundary operational?  ")
    assert made["body"] == "Why is the boundary operational?"  # trimmed
    assert made["author_user_id"] == str(A_MEMBER) and made["author_name"] == "member@acme.test"
    assert made["edited"] is False and made["deleted"] is False and made["edited_at"] is None

    listed = call("GET", url(engagement), "a_member").json()["items"]
    assert [c["id"] for c in listed] == [made["id"]]

    edited = call("PATCH", url(engagement, made["id"]), "a_member", {"body": "Operational control: confirmed"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["edited"] is True and edited.json()["body"] == "Operational control: confirmed"
    versions = call("GET", url(engagement, made["id"], "versions"), "a_member").json()
    assert [(v["version"], v["body"]) for v in versions["items"]] == [
        (1, "Why is the boundary operational?"), (2, "Operational control: confirmed")]
    assert versions["deleted"] is False

    # an unchanged body is not a new version
    same = call("PATCH", url(engagement, made["id"]), "a_member", {"body": "Operational control: confirmed"})
    assert same.status_code == 200
    assert len(call("GET", url(engagement, made["id"], "versions"), "a_member").json()["items"]) == 2

    deleted = call("DELETE", url(engagement, made["id"]), "a_member")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True and deleted.json()["body"] is None
    assert deleted.json()["deleted_by"] == str(A_MEMBER)
    row = call("GET", url(engagement), "a_member").json()["items"][0]
    assert row["id"] == made["id"] and row["body"] is None and row["deleted"] is True
    gone = call("GET", url(engagement, made["id"], "versions"), "a_member").json()
    assert gone["deleted"] is True and [v["body"] for v in gone["items"]] == [None, None]

    # the row and its text are still on record
    stored = asyncio.run(_admin("SELECT body, deleted_at FROM engagement_comments WHERE id = $1::uuid", made["id"]))
    assert stored[0]["body"] == "Operational control: confirmed" and stored[0]["deleted_at"] is not None
    # a deleted comment cannot be edited; deleting again changes nothing
    assert call("PATCH", url(engagement, made["id"]), "a_member", {"body": "x"}).json() == {"detail": "comment_deleted"}
    assert call("DELETE", url(engagement, made["id"]), "a_member").status_code == 200
    assert len(audit("comment_deleted")) == 1


def test_list_is_oldest_first_and_filters_by_target() -> None:
    engagement = create()["id"]
    first = comment(engagement, body="one", target_key="a")
    second = comment(engagement, body="two", target_type="calc_line", target_key="s1:stationary:F1")
    third = comment(engagement, body="three", target_key="a")
    everything = call("GET", url(engagement), "a_member").json()["items"]
    assert [c["id"] for c in everything] == [first["id"], second["id"], third["id"]]
    only = call("GET", f"{url(engagement)}?target_type=methodology_field&target_key=a", "a_member").json()["items"]
    assert [c["id"] for c in only] == [first["id"], third["id"]]
    assert call("GET", f"{url(engagement)}?target_type=nope", "a_member").json() == {"detail": "invalid_target_type"}
    assert call("GET", f"{url(engagement)}?target_key=../x", "a_member").json() == {"detail": "invalid_target_key"}
    assert call("GET", f"{url(engagement)}?limit=0", "a_member").status_code == 422
    assert len(call("GET", f"{url(engagement)}?limit=2", "a_member").json()["items"]) == 2


def test_provider_admin_reads_but_cannot_write() -> None:
    engagement = create()["id"]
    made = comment(engagement)
    assert call("GET", url(engagement), "provider").json()["items"][0]["id"] == made["id"]
    assert call("GET", url(engagement, "summary"), "provider").status_code == 200
    assert add(engagement, token="provider").status_code == 403
    assert call("PATCH", url(engagement, made["id"]), "provider", {"body": "x"}).status_code == 403
    assert call("DELETE", url(engagement, made["id"]), "provider").status_code == 403


def test_signed_out_is_401() -> None:
    engagement = create()["id"]
    assert call("GET", url(engagement), None).status_code == 401
    assert call("POST", url(engagement), None, {"target_type": "page", "target_key": "verification", "body": "x"}
                ).status_code == 401


# --- who may change a comment ---------------------------------------------------------

def test_only_the_author_edits() -> None:
    engagement = create()["id"]
    made = comment(engagement)
    for token in ("a_admin", "a_member_2"):
        refused = call("PATCH", url(engagement, made["id"]), token, {"body": "hijack"})
        assert refused.status_code == 403 and refused.json() == {"detail": "not_author"}
    assert call("GET", url(engagement), "a_member").json()["items"][0]["body"] == made["body"]
    assert audit("comment_edited") == []


def test_delete_is_for_the_author_or_an_org_admin() -> None:
    engagement = create()["id"]
    mine = comment(engagement)
    refused = call("DELETE", url(engagement, mine["id"]), "a_member_2")
    assert refused.status_code == 403 and refused.json() == {"detail": "not_author_or_admin"}
    by_admin = call("DELETE", url(engagement, mine["id"]), "a_admin")
    assert by_admin.status_code == 200 and by_admin.json()["deleted"] is True
    assert by_admin.json()["author_user_id"] == str(A_MEMBER)  # whose comment it was is kept
    assert audit("comment_deleted")[0]["actor_user_id"] != A_MEMBER


# --- org isolation --------------------------------------------------------------------

def test_another_orgs_engagement_or_comment_is_404() -> None:
    engagement = create()["id"]
    made = comment(engagement)
    other = create("b_member")["id"]
    other_comment = comment(other, body="theirs", token="b_member")

    # org B on org A's engagement
    for method, path, body in (
        ("GET", url(engagement), None),
        ("GET", url(engagement, "summary"), None),
        ("POST", url(engagement), {"target_type": "page", "target_key": "verification", "body": "x"}),
        ("PATCH", url(engagement, made["id"]), {"body": "x"}),
        ("DELETE", url(engagement, made["id"]), None),
        ("GET", url(engagement, made["id"], "versions"), None),
    ):
        response = call(method, path, "b_member", body)
        assert response.status_code == 404, (method, path, response.text)
        assert response.json() == {"detail": "engagement_not_found"}
    # org A's comment id through org B's own engagement
    for method, path, body in (
        ("PATCH", url(other, made["id"]), {"body": "x"}),
        ("DELETE", url(other, made["id"]), None),
        ("GET", url(other, made["id"], "versions"), None),
    ):
        response = call(method, path, "b_member", body)
        assert response.status_code == 404 and response.json() == {"detail": "comment_not_found"}, (method, path)
    # and org A's comment through org A's own other engagement
    second = create()["id"]
    assert call("DELETE", url(second, made["id"]), "a_member").json() == {"detail": "comment_not_found"}
    assert call("GET", url(other), "b_member").json()["items"][0]["id"] == other_comment["id"]
    assert call("GET", url(engagement), "a_member").json()["items"][0]["id"] == made["id"]
    assert call("GET", url("not-a-uuid"), "a_member").status_code == 404
    assert call("PATCH", url(engagement, "not-a-uuid"), "a_member", {"body": "x"}).json() == {
        "detail": "comment_not_found"}


# --- hostile input --------------------------------------------------------------------

def test_target_type_must_be_allow_listed() -> None:
    engagement = create()["id"]
    for bad in ("nope", "", "METHODOLOGY_FIELD", "page; DROP TABLE x"):
        response = add(engagement, target_type=bad, target_key="k")
        assert response.status_code == 422 and response.json() == {"detail": "invalid_target_type"}, bad
    for good in ("methodology_field", "methodology_section", "calc_line", "verification_block", "data_point", "page"):
        assert add(engagement, target_type=good, target_key="k").status_code == 201, good


@pytest.mark.parametrize("key", ["../etc/passwd", "a/../b", "..", "a b", "a\nb", "k\n", "é", "a;b", "x" * 201, "",
                                 "a\x00b", "<script>"])
def test_target_key_is_a_safe_charset_without_dotdot(key: str) -> None:
    response = add(create()["id"], target_key=key)
    assert response.status_code == 422 and response.json() == {"detail": "invalid_target_key"}


def test_target_key_good_shapes_and_the_length_limit() -> None:
    engagement = create()["id"]
    for key in ("scope1", "scope1:stationary_combustion", "s1:stationary:F-1/line.2", "a" * 200,
                "methodology_review"):
        assert add(engagement, target_type="verification_block", target_key=key).status_code == 201, key


def test_body_limits_whitespace_unicode_and_emoji() -> None:
    engagement = create()["id"]
    assert add(engagement, body="x" * 5000).status_code == 201
    for bad in ("x" * 5001, "", "   ", "\n\t  ", "bad \x00 byte", "  " + "x" * 5001 + "  "):
        response = add(engagement, body=bad)
        assert response.status_code == 422 and response.json() == {"detail": "invalid_body"}, repr(bad[:20])
    assert add(engagement, body="  " + "x" * 4999 + "  ", target_key="trim").status_code == 201  # 5000 after the trim
    text = "Émissions 排放 🌍🔥 \U0001f468‍\U0001f469‍\U0001f467 ✓"
    made = comment(engagement, body=text, target_key="uni")
    assert made["body"] == text
    assert call("GET", url(engagement) + "?target_key=uni", "a_member").json()["items"][0]["body"] == text
    # 5000 emoji (code points) is within the limit, 5001 is not
    assert add(engagement, body="🌍" * 5000, target_key="emoji").status_code == 201
    assert add(engagement, body="🌍" * 5001, target_key="emoji").status_code == 422
    # markup is stored as text, never interpreted
    html = comment(engagement, body="<img src=x onerror=alert(1)>", target_key="html")
    assert html["body"] == "<img src=x onerror=alert(1)>"
    # an edit is held to the same limits
    for bad in ("", "  ", "x" * 5001):
        assert call("PATCH", url(engagement, html["id"]), "a_member", {"body": bad}).json() == {
            "detail": "invalid_body"}


def test_missing_wrong_typed_and_extra_fields_are_422() -> None:
    engagement = create()["id"]
    good = {"target_type": "page", "target_key": "verification", "body": "x"}
    for field in good:
        body = {k: v for k, v in good.items() if k != field}
        assert call("POST", url(engagement), "a_member", body).status_code == 422, field
    assert call("POST", url(engagement), "a_member", {**good, "body": 5}).status_code == 422
    assert call("POST", url(engagement), "a_member", {**good, "body": None}).status_code == 422
    assert call("POST", url(engagement), "a_member", {**good, "author_name": "Mallory"}).status_code == 422
    assert call("POST", url(engagement), "a_member", {**good, "author_user_id": str(uuid.uuid4())}
                ).status_code == 422
    assert call("POST", url(engagement), "a_member", []).status_code == 422
    assert call("PATCH", url(engagement, str(uuid.uuid4())), "a_member", {}).status_code == 422


# --- documents ------------------------------------------------------------------------

def test_a_document_key_must_belong_to_the_engagement(documents: dict[str, dict[str, Any]]) -> None:
    engagement = create()["id"]
    other = create()["id"]
    documents["doc-mine"] = {"document_id": "doc-mine", "engagement_id": engagement, "org_id": str(ORG_A)}
    documents["doc-elsewhere"] = {"document_id": "doc-elsewhere", "engagement_id": other, "org_id": str(ORG_A)}
    documents["doc-foreign-org"] = {"document_id": "doc-foreign-org", "engagement_id": engagement,
                                    "org_id": "bbbbbbbb-0000-0000-0000-0000000000e1"}
    assert add(engagement, target_type="document", target_key="doc-mine").status_code == 201
    for key in ("doc-elsewhere", "doc-foreign-org", "doc-missing"):
        response = add(engagement, target_type="document", target_key=key)
        assert response.status_code == 404 and response.json() == {"detail": "document_not_found"}, key
    assert call("GET", url(engagement), "a_member").json()["items"][0]["target_key"] == "doc-mine"
    assert len(call("GET", url(engagement), "a_member").json()["items"]) == 1


# --- double submit --------------------------------------------------------------------

def test_a_double_submit_returns_the_same_comment() -> None:
    engagement = create()["id"]
    first = add(engagement, body="Same note")
    again = add(engagement, body="  Same note ")  # the same text once trimmed
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert len(call("GET", url(engagement), "a_member").json()["items"]) == 1
    assert len(audit("comment_added")) == 1
    # a different author, a different target or a different text is a new comment
    assert add(engagement, body="Same note", token="a_member_2").status_code == 201
    assert add(engagement, body="Same note", target_key="other").status_code == 201
    assert add(engagement, body="Another note").status_code == 201


def test_the_double_submit_window_is_ten_seconds_and_ignores_deleted_comments() -> None:
    engagement = create()["id"]
    first = comment(engagement, body="Note")
    asyncio.run(_admin("UPDATE engagement_comments SET created_at = now() - interval '11 seconds'"))
    assert add(engagement, body="Note").status_code == 201  # past the window: a new comment
    newest = call("GET", url(engagement), "a_member").json()["items"][-1]
    assert newest["id"] != first["id"]
    call("DELETE", url(engagement, newest["id"]), "a_member")
    assert add(engagement, body="Note").status_code == 201  # the one that was there is deleted


def test_two_submits_at_once_make_one_comment() -> None:
    engagement = create()["id"]

    async def both() -> list[Any]:
        from backend.tests.db.test_engagements import _call

        body = {"target_type": "page", "target_key": "verification", "body": "Racing"}
        return list(await asyncio.gather(*[_call("POST", url(engagement), "a_member", body) for _ in range(4)]))

    results = asyncio.run(both())
    assert sorted(r.status_code for r in results) == [200, 200, 200, 201]
    assert len({r.json()["id"] for r in results}) == 1
    assert len(call("GET", url(engagement), "a_member").json()["items"]) == 1


# --- summary --------------------------------------------------------------------------

def test_summary_counts_live_comments_per_target() -> None:
    engagement = create()["id"]
    one = comment(engagement, body="one", target_key="a")
    comment(engagement, body="two", target_key="a")
    gone = comment(engagement, body="three", target_key="b")
    comment(engagement, body="four", target_type="calc_line", target_key="a")
    call("DELETE", url(engagement, gone["id"]), "a_member")

    items = call("GET", url(engagement, "summary"), "a_member").json()["items"]
    by_target = {(i["target_type"], i["target_key"]): i for i in items}
    assert set(by_target) == {("methodology_field", "a"), ("calc_line", "a")}  # "b" has only a deleted comment
    assert by_target[("methodology_field", "a")]["count"] == 2
    assert by_target[("calc_line", "a")]["count"] == 1
    assert all(i["latest_created_at"] for i in items)
    assert one["id"]  # the first of the two
    # another engagement has its own counts
    assert call("GET", url(create()["id"], "summary"), "a_member").json() == {"items": []}


# --- archived engagement --------------------------------------------------------------

def test_an_archived_engagement_is_read_only() -> None:
    engagement = create()["id"]
    made = comment(engagement)
    assert call("PATCH", f"{BASE}/{engagement}", "a_member", {"status": "archived"}).status_code == 200
    for method, path, body in (
        ("POST", url(engagement), {"target_type": "page", "target_key": "verification", "body": "x"}),
        ("PATCH", url(engagement, made["id"]), {"body": "edited"}),
        ("DELETE", url(engagement, made["id"]), None),
    ):
        response = call(method, path, "a_member", body)
        assert response.status_code == 409 and response.json() == {"detail": "engagement_archived"}, method
    # reading still works, and nothing changed
    listed = call("GET", url(engagement), "a_member").json()["items"]
    assert listed[0]["body"] == made["body"] and listed[0]["deleted"] is False
    assert call("GET", url(engagement, "summary"), "a_member").status_code == 200
    assert call("GET", url(engagement, made["id"], "versions"), "a_member").status_code == 200


# --- audit ----------------------------------------------------------------------------

def test_audit_events_carry_ids_and_the_target_never_the_body() -> None:
    engagement = create()["id"]
    secret = "the secret reasoning behind it"
    made = comment(engagement, body=secret, target_type="calc_line", target_key="s1:stationary:F1")
    call("PATCH", url(engagement, made["id"]), "a_member", {"body": secret + " (edited)"})
    call("DELETE", url(engagement, made["id"]), "a_member")
    for event in ("comment_added", "comment_edited", "comment_deleted"):
        rows = audit(event)
        assert len(rows) == 1, event
        assert rows[0]["actor_user_id"] == A_MEMBER and rows[0]["target_id"] == made["id"]
        metadata = json.loads(rows[0]["metadata"])
        assert metadata == {"engagement_id": engagement, "comment_id": made["id"], "target_type": "calc_line",
                            "target_key": "s1:stationary:F1"}
        assert "secret" not in rows[0]["metadata"]


def test_a_refused_write_leaves_no_audit_event_and_no_row() -> None:
    engagement = create()["id"]
    add(engagement, body="   ")
    add(engagement, target_type="nope")
    call("PATCH", url(engagement, str(uuid.uuid4())), "a_member", {"body": "x"})
    assert audit("comment_added") == [] and audit("comment_edited") == []
    assert asyncio.run(_admin("SELECT count(*) AS n FROM engagement_comments"))[0]["n"] == 0


# --- the table ------------------------------------------------------------------------

def test_the_app_role_cannot_delete_comments_or_rewrite_versions() -> None:
    engagement = create()["id"]
    made = comment(engagement)

    async def as_app(sql: str) -> None:
        conn = await asyncpg.connect(APP_URL)
        try:
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.is_provider', 'true', true)")
                await conn.execute(sql)
        finally:
            await conn.close()

    for sql in (f"DELETE FROM engagement_comments WHERE id = '{made['id']}'",
                "UPDATE engagement_comment_versions SET body = 'rewritten'",
                "DELETE FROM engagement_comment_versions",
                "TRUNCATE engagement_comments CASCADE"):
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            asyncio.run(as_app(sql))
    stored = asyncio.run(_admin("SELECT body FROM engagement_comment_versions"))
    assert [r["body"] for r in stored] == [made["body"]]


def test_rls_hides_another_orgs_comments_from_the_app_role() -> None:
    engagement = create()["id"]
    comment(engagement)

    async def count(org: uuid.UUID) -> int:
        conn = await asyncpg.connect(APP_URL)
        try:
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.tenant_id', $1, true)", str(org))
                return int(await conn.fetchval("SELECT count(*) FROM engagement_comments"))
        finally:
            await conn.close()

    assert asyncio.run(count(ORG_A)) == 1
    assert asyncio.run(count(uuid.UUID("bbbbbbbb-0000-0000-0000-0000000000e1"))) == 0
    assert asyncio.run(count(uuid.uuid4())) == 0


# --- review follow-ups ------------------------------------------------------------------

def raw(method: str, path: str, token: str, body: str) -> Any:
    """A request with the JSON text exactly as given (httpx's json= cannot encode a lone surrogate)."""

    from backend.app.core import db
    from backend.app.services.sessions import SESSION_COOKIE
    from backend.tests.db.test_engagements import ORIGIN, _app, httpx

    async def go() -> Any:
        engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
        try:
            transport = httpx.ASGITransport(app=_app(engine))
            async with httpx.AsyncClient(transport=transport, base_url="https://testserver",
                                         cookies={SESSION_COOKIE: token}) as client:
                return await client.request(method, path, content=body.encode(),
                                            headers={"Origin": ORIGIN, "Content-Type": "application/json"})
        finally:
            await engine.dispose()

    return asyncio.run(go())


def test_a_lone_surrogate_is_422_not_500() -> None:
    engagement = create()["id"]
    bad_body = raw("POST", url(engagement), "a_member",
                   '{"target_type": "page", "target_key": "k", "body": "a\\ud800b"}')
    assert bad_body.status_code == 422 and bad_body.json() == {"detail": "invalid_body"}
    bad_key = raw("POST", url(engagement), "a_member",
                  '{"target_type": "page", "target_key": "a\\ud800b", "body": "x"}')
    assert bad_key.status_code == 422 and bad_key.json() == {"detail": "invalid_target_key"}
    made = comment(engagement)
    edited = raw("PATCH", url(engagement, made["id"]), "a_member", '{"body": "x\\udfffy"}')
    assert edited.status_code == 422 and edited.json() == {"detail": "invalid_body"}
    assert asyncio.run(_admin("SELECT count(*) AS n FROM engagement_comments"))[0]["n"] == 1


def test_whitespace_around_a_full_body_is_fine_but_the_raw_size_is_bounded() -> None:
    engagement = create()["id"]
    assert add(engagement, body=" " * 6000 + "x" * 5000 + " " * 6000).status_code == 201
    huge = add(engagement, body="x" * 70000, target_key="huge")
    assert huge.status_code == 422 and huge.json() == {"detail": "invalid_body"}


def test_the_list_limit_drops_the_oldest_never_the_newest() -> None:
    engagement = create()["id"]
    made = [comment(engagement, body=f"note {i}", target_key="k")["id"] for i in range(5)]
    call("DELETE", url(engagement, made[0]), "a_member")
    full = call("GET", url(engagement), "a_member").json()
    assert full["truncated"] is False and full["total"] == 4 and len(full["items"]) == 5
    cut = call("GET", f"{url(engagement)}?limit=3", "a_member").json()
    assert cut["truncated"] is True and cut["total"] == 4
    assert [c["id"] for c in cut["items"]] == made[2:]  # the latest three, still oldest first
    exact = call("GET", f"{url(engagement)}?limit=5", "a_member").json()
    assert exact["truncated"] is False


def test_the_workpaper_export_lists_live_notes_in_a_notes_sheet() -> None:
    """B-10 through the real app: a note and its reply on one place, a note on another, a deleted note left out."""

    import io

    from openpyxl import load_workbook

    engagement = create()["id"]
    first = comment(engagement, body="[Moved from the examination note]\n\nFirst", target_type="calc_line",
                    target_key="s1:stationary:natural-gas:fac-1")
    comment(engagement, body="Reply to it", target_type="calc_line", target_key="s1:stationary:natural-gas:fac-1")
    gone = comment(engagement, body="Gone soon", target_type="methodology_field", target_key="boundary:approach")
    comment(engagement, body="Stays", target_type="page", target_key="results")
    assert call("DELETE", url(engagement, gone["id"]), "a_member").status_code == 200
    response = call("GET", f"{BASE}/{engagement}/export", "a_member")
    assert response.status_code == 200, response.text
    sheet = load_workbook(io.BytesIO(response.content))["Notes"]
    rows = [[c.value for c in r] for r in sheet.iter_rows(min_row=3)]
    assert [(r[1], r[2], r[6]) for r in rows] == [
        (1, "Note", first["body"]), (1, "Reply 1", "Reply to it"), (2, "Note", "Stays")]
    assert all(r[3] for r in rows)  # the author's name
