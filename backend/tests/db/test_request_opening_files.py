# ruff: noqa: F811
"""DA-2: a request created with files (multipart), through the real app and Postgres RLS.

The files are the request's opening message (``request_replies.opening``): the reply routes serve them, the thread lists
them first, a client sees them only once the request is sent, and they are never a reply (no count, no status change).

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.tests.db.test_client_portal import (  # noqa: F401 - the autouse fixtures
    DANA,
    PORTAL,
    all_asks,
    clear_mail,
    engagement_with_contacts,
    invited_client,
    portal_requests,
    req,
    rows,
)
from backend.tests.db.test_engagements import BASE, call, create, pytestmark, seeded  # noqa: F401
from backend.tests.db.test_request_replies import (  # noqa: F401
    MAX,
    PDF,
    PNG,
    _multipart,
    audit,
    pdf_file,
    second_member,
    stored_files,
    thread,
    uploads,
)


def payload(ask_id: str = "ASK-1", **extra: Any) -> dict[str, Any]:
    return {"id": ask_id, "type": "clarify", "whatIsNeeded": "Please explain the August gap",
            "source": {"origin": "requests_tab", "itemLabel": "August gap"}, **extra}


def create_with_files(engagement: str, files: list[tuple[str, bytes, str]] | None = None, token: str = "a_member",
                      key: str | None = None, body: Any = None, data: dict[str, str] | None = None) -> Any:
    fields = data if data is not None else {"payload": json.dumps(body if body is not None else payload())}
    return asyncio.run(_multipart("POST", f"{BASE}/{engagement}/requests", token, fields, files,
                                  {"Idempotency-Key": key} if key else None))


def made_ok(engagement: str, **kw: Any) -> dict[str, Any]:
    response = create_with_files(engagement, **kw)
    assert response.status_code == 201, response.text
    return response.json()


def asks_in(engagement: str) -> int:
    return rows("SELECT count(*) AS n FROM workpaper_items WHERE engagement_id = $1 AND kind = 'ask'",
                __import__("uuid").UUID(engagement))[0]["n"]


def file_url(engagement: str, opening: dict[str, Any], tail: str = "download", ask: str = "ASK-1") -> str:
    return f"{BASE}/{engagement}/requests/{ask}/replies/{opening['id']}/files/{opening['files'][0]['id']}/{tail}"


# --- the happy path -----------------------------------------------------------------------------

def test_json_create_is_unchanged() -> None:
    engagement = create()["id"]
    made = call("POST", f"{BASE}/{engagement}/requests", "a_member", payload())
    assert made.status_code == 201 and "openingReply" not in made.json()
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 0
    # JSON validation answers as before: FastAPI's 422 with the field's place under "body"
    bad = call("POST", f"{BASE}/{engagement}/requests", "a_member", {**payload("ASK-2"), "whatIsNeeded": "  "})
    assert bad.status_code == 422 and bad.json()["detail"][0]["loc"] == ["body", "whatIsNeeded"]
    extra = call("POST", f"{BASE}/{engagement}/requests", "a_member", {**payload("ASK-3"), "state": "sent"})
    assert extra.status_code == 422 and extra.json()["detail"][0]["loc"] == ["body", "state"]


def test_a_request_created_with_files_keeps_them_as_its_opening_message() -> None:
    engagement = create()["id"]
    made = made_ok(engagement, files=[pdf_file(), ("scan.png", PNG, "image/png")])
    opening = made["openingReply"]
    assert made["id"] == "ASK-1" and made["state"] == "not_yet_sent"
    assert opening["opening"] is True and opening["authorKind"] == "team" and opening["body"] == ""
    assert [(f["name"], f["type"], f["pageCount"]) for f in opening["files"]] == [
        ("modesto_gas_aug_2025.pdf", "application/pdf", 2), ("scan.png", "image/png", 1)]

    found = thread(engagement).json()
    assert found["ask"]["status"] == "draft" and found["ask"]["replyCount"] == 0 and found["ask"]["fileCount"] == 0
    assert [(r["id"], r["opening"]) for r in found["replies"]] == [(opening["id"], True)]

    # the existing reply-file routes serve it, while the request is still a draft
    assert call("GET", file_url(engagement, opening), "a_member").content == PDF
    assert call("GET", file_url(engagement, opening, "preview"), "a_member").status_code == 200
    assert call("GET", file_url(engagement, opening, "pages/2/image"), "a_member").status_code == 200

    # audited as part of the create, with a count and no name; it is not a reply
    (event,) = audit("request_created")
    assert json.loads(event["metadata"])["has_files"] is True
    assert "modesto" not in event["metadata"]
    assert audit("request_reply_added") == []
    assert audit("request_file_downloaded") != []


def test_the_opening_message_is_not_a_reply_and_comes_first_after_the_request_is_sent() -> None:
    engagement = create()["id"]
    made_ok(engagement, files=[pdf_file()])
    assert call("POST", f"{BASE}/{engagement}/requests/send", "a_member", {"askIds": ["ASK-1"]}).status_code == 200
    reply = asyncio.run(_multipart("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", "a_member",
                                   {"body": "Second thought"}, None, None))
    assert reply.status_code == 201
    found = thread(engagement).json()
    assert [r["opening"] for r in found["replies"]] == [True, False]
    assert found["ask"]["replyCount"] == 1 and found["ask"]["fileCount"] == 0  # only the real reply counts
    assert found["ask"]["status"] == "awaiting_client"
    # the tree's activity agrees
    assert rows("SELECT count(*) AS n FROM request_replies WHERE opening")[0]["n"] == 1


def test_the_opening_files_cannot_be_deleted() -> None:
    engagement = create()["id"]
    opening = made_ok(engagement, files=[pdf_file()])["openingReply"]
    gone = call("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/{opening['id']}", "a_member")
    assert (gone.status_code, gone.json()) == (409, {"detail": "opening_files_locked"})
    assert call("GET", file_url(engagement, opening), "a_member").status_code == 200


def test_multipart_without_files_is_a_plain_create() -> None:
    engagement = create()["id"]
    plain = made_ok(engagement)
    assert "openingReply" not in plain
    empty_part = made_ok(engagement, body=payload("ASK-2"), files=[("", b"", "application/octet-stream")])
    assert "openingReply" not in empty_part
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 0


# --- clients ------------------------------------------------------------------------------------

def test_a_client_sees_the_file_only_once_the_request_is_sent() -> None:
    engagement, ids = engagement_with_contacts()
    opening = made_ok(engagement, files=[pdf_file()], body=payload(client_contacts=[ids[DANA["email"]]]))["openingReply"]
    token = invited_client(engagement, ids[DANA["email"]])
    base = f"{PORTAL}/engagements/{engagement}/requests/ASK-1"
    url = f"{base}/replies/{opening['id']}/files/{opening['files'][0]['id']}"

    # a draft: not in the list, no thread, no file, in any form
    assert all_asks(portal_requests(engagement, token)) == []
    for path in ("thread",):
        assert req("GET", f"{base}/{path}", token).json() == {"detail": "request_not_found"}
    for tail in ("download", "preview", "pages/1/image"):
        shown = req("GET", f"{url}/{tail}", token)
        assert (shown.status_code, shown.json()) == (404, {"detail": "request_not_found"}), tail

    # withdrawn before it was sent: still hidden
    assert req("POST", f"{BASE}/{engagement}/requests/ASK-1/withdraw", body={"reason": "Not needed"}).status_code == 200
    assert req("GET", f"{url}/download", token).status_code == 404

    # a second request, sent: the client sees the opening message and downloads the file
    second = made_ok(engagement, files=[pdf_file("bill.pdf")], body=payload("ASK-2", client_contacts=[ids[DANA["email"]]])
                     )["openingReply"]
    assert req("POST", f"{BASE}/{engagement}/requests/send", body={"askIds": ["ASK-2"]}).status_code == 200
    (ask,) = all_asks(portal_requests(engagement, token))
    assert ask["id"] == "ASK-2" and ask["replyCount"] == 0 and ask["fileCount"] == 0
    thread_ = req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-2/thread", token).json()
    assert [r["files"][0]["name"] for r in thread_["replies"]] == ["bill.pdf"]
    assert thread_["replies"][0]["kind"] == "team" and thread_["replies"][0]["id"] == second["id"]
    served = req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-2/replies/{second['id']}/files/"
                        f"{second['files'][0]['id']}/download", token)
    assert served.status_code == 200 and served.content == PDF


def test_a_client_and_a_viewer_get_the_same_denial_on_multipart_as_on_json_create() -> None:
    engagement, ids = engagement_with_contacts()
    client = invited_client(engagement, ids[DANA["email"]])
    url = f"{BASE}/{engagement}/requests"
    for token, status in ((client, 404), ("provider", 403)):  # provider_admin reads, never writes
        as_json = call("POST", url, token, payload())
        multipart = asyncio.run(_multipart("POST", url, token, {"payload": json.dumps(payload())}, [pdf_file()], None))
        assert (as_json.status_code, multipart.status_code) == (status, status), token
        assert multipart.json() == as_json.json(), token
    assert asks_in(engagement) == 0 and rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 0


# --- hostile input: nothing is written, no bytes are left ---------------------------------------

def test_hostile_files_create_nothing(tmp_path: Any) -> None:
    engagement = create()["id"]

    def refused(status: int, detail: str, **kw: Any) -> None:
        response = create_with_files(engagement, **kw)
        assert (response.status_code, response.json()) == (status, {"detail": detail}), response.text
        assert asks_in(engagement) == 0 and stored_files(tmp_path) == []

    refused(422, "too_many_files", files=[pdf_file(f"b{n}.pdf") for n in range(11)])
    refused(422, "empty_file", files=[pdf_file("empty.pdf", b"")])
    refused(415, "unsupported_type", files=[("virus.pdf", b"MZ\x90\x00" + b"\x00" * 100, "application/pdf")])
    refused(415, "unsupported_type", files=[("virus.exe", PDF, "application/pdf")])
    refused(415, "unsupported_type", files=[pdf_file(), ("virus.pdf", b"MZ" + b"\x00" * 50, "application/pdf")])
    refused(413, "file_too_large", files=[pdf_file("big.pdf", PDF + b"\x00" * MAX)])
    refused(422, "invalid_file_name", files=[("..", PDF, "application/pdf")])
    # ten files are fine
    assert create_with_files(engagement, files=[pdf_file(f"b{n}.pdf") for n in range(10)]).status_code == 201


def test_hostile_payloads_create_nothing(tmp_path: Any) -> None:
    engagement = create()["id"]
    cases: list[tuple[dict[str, str], int, Any]] = [
        ({}, 422, {"detail": "payload_required"}),
        ({"payload": "  "}, 422, {"detail": "payload_required"}),
        ({"payload": "{not json"}, 422, None),
        ({"payload": "[]"}, 422, None),
        ({"payload": json.dumps({**payload(), "state": "sent"})}, 422, None),
        ({"payload": json.dumps(payload(whatIsNeeded="x" * 2001))}, 422, None),
        ({"payload": json.dumps(payload()), "other": "x"}, 422, {"detail": "unknown_form_field"}),
        ({"payload": json.dumps(payload(category="nope"))}, 422, {"detail": "invalid_category"}),
        ({"payload": json.dumps(payload(whatIsNeeded="日本語 \U0001f600 ‮")).replace("\\u", "\\ud800\\u", 1)}, 422, None),
    ]
    for data, status, detail in cases:
        response = create_with_files(engagement, files=[pdf_file()], data=data or {"note": "x"})
        assert response.status_code == status, (data, response.text)
        if detail is not None:
            assert response.json() == detail, data
        assert asks_in(engagement) == 0 and stored_files(tmp_path) == []
    # unicode text is fine
    assert create_with_files(engagement, files=[pdf_file("日本語 — ✓.pdf")],
                             body=payload(whatIsNeeded="日本語 \U0001f600")).status_code == 201


def test_a_text_part_named_files_is_refused() -> None:
    engagement = create()["id"]
    response = create_with_files(engagement, data={"payload": json.dumps(payload()), "files": "not a file"})
    assert (response.status_code, response.json()) == (422, {"detail": "invalid_files"})
    assert asks_in(engagement) == 0


def test_a_duplicate_id_is_409_and_its_bytes_are_removed(tmp_path: Any) -> None:
    engagement = create()["id"]
    made_ok(engagement, files=[pdf_file()])
    assert len(stored_files(tmp_path)) == 1
    again = create_with_files(engagement, files=[pdf_file("two.pdf")])
    assert (again.status_code, again.json()) == (409, {"detail": "A request with this id already exists."})
    assert len(stored_files(tmp_path)) == 1 and asks_in(engagement) == 1
    assert rows("SELECT count(*) AS n FROM request_replies WHERE opening")[0]["n"] == 1


def test_bytes_are_removed_when_the_opening_message_is_not_written(monkeypatch: pytest.MonkeyPatch, tmp_path: Any
                                                                   ) -> None:
    from backend.app.services import request_reply_service as replies

    engagement = create()["id"]

    async def refuse(*args: Any, **kwargs: Any) -> Any:
        raise replies.ReplyError(409, "boom")

    monkeypatch.setattr(replies, "add_reply", refuse)
    response = create_with_files(engagement, files=[pdf_file(), pdf_file("two.pdf")])
    assert (response.status_code, response.json()) == (409, {"detail": "boom"})
    assert stored_files(tmp_path) == []
    assert asks_in(engagement) == 0  # the request itself rolled back with it


# --- who, which engagement, which state ---------------------------------------------------------

def test_another_org_a_provider_admin_and_an_archived_engagement() -> None:
    engagement = create()["id"]
    assert create_with_files(engagement, files=[pdf_file()], token="b_member").status_code == 404
    assert create_with_files(engagement, files=[pdf_file()], token="provider").status_code == 403
    assert create_with_files(engagement, files=[pdf_file()], token="").status_code == 401
    assert asks_in(engagement) == 0
    mine = made_ok(engagement, files=[pdf_file()])["openingReply"]
    # another org cannot reach the file through its own engagement or this one
    theirs = create("b_member")["id"]
    assert call("GET", file_url(engagement, mine), "b_member").status_code == 404
    url = f"{BASE}/{theirs}/requests/ASK-1/replies/{mine['id']}/files/{mine['files'][0]['id']}/download"
    assert call("GET", url, "b_member").status_code == 404
    assert call("PATCH", f"{BASE}/{engagement}", "a_member", {"status": "archived"}).status_code == 200
    archived = create_with_files(engagement, body=payload("ASK-9"), files=[pdf_file()])
    assert archived.status_code == 409 and asks_in(engagement) == 1


# --- idempotency --------------------------------------------------------------------------------

def test_the_same_idempotency_key_returns_the_same_request() -> None:
    engagement = create()["id"]
    first = create_with_files(engagement, files=[pdf_file()], key="open-1")
    again = create_with_files(engagement, files=[pdf_file()], key="open-1")
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["id"] == "ASK-1"
    assert again.json()["openingReply"]["id"] == first.json()["openingReply"]["id"]
    assert asks_in(engagement) == 1
    assert rows("SELECT count(*) AS n FROM request_replies WHERE opening")[0]["n"] == 1
    assert len(audit("request_created")) == 1

    other = create_with_files(engagement, files=[pdf_file()], key="open-1", body=payload("ASK-2"))
    assert (other.status_code, other.json()) == (409, {"detail": "idempotency_key_reused"})
    assert asks_in(engagement) == 1

    bad = create_with_files(engagement, files=[pdf_file()], key="no spaces allowed", body=payload("ASK-3"))
    assert (bad.status_code, bad.json()) == (422, {"detail": "invalid_idempotency_key"})

    # the key of a reply is not reusable here
    call("POST", f"{BASE}/{engagement}/requests/send", "a_member", {"askIds": ["ASK-1"]})
    asyncio.run(_multipart("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", "a_member", {"body": "hi"}, None,
                           {"Idempotency-Key": "reply-key"}))
    clash = create_with_files(engagement, files=[pdf_file()], key="reply-key", body=payload("ASK-4"))
    assert (clash.status_code, clash.json()) == (409, {"detail": "idempotency_key_reused"})


def test_two_submits_at_once_make_one_request() -> None:
    engagement = create()["id"]

    async def both() -> list[Any]:
        return await asyncio.gather(*(
            _multipart("POST", f"{BASE}/{engagement}/requests", "a_member", {"payload": json.dumps(payload())},
                       [pdf_file()], {"Idempotency-Key": "race-1"}) for _ in range(2)))

    first, second = asyncio.run(both())
    assert sorted([first.status_code, second.status_code]) == [200, 201]
    assert first.json()["openingReply"]["id"] == second.json()["openingReply"]["id"]
    assert asks_in(engagement) == 1


def test_the_migration_check_refuses_a_second_opening_message() -> None:
    engagement = create()["id"]
    opening = made_ok(engagement, files=[pdf_file()])["openingReply"]
    with pytest.raises(Exception):  # noqa: B017 - the partial unique index, asyncpg's UniqueViolationError
        rows("INSERT INTO request_replies (org_id, engagement_id, ask_id, author_name, author_kind, opening) "
             "SELECT org_id, engagement_id, ask_id, 'x', 'team', true FROM request_replies WHERE id = $1",
             __import__("uuid").UUID(opening["id"]))
    with pytest.raises(Exception):  # noqa: B017 - a client cannot hold an opening message
        rows("INSERT INTO request_replies (org_id, engagement_id, ask_id, author_name, author_kind, opening) "
             "SELECT org_id, engagement_id, 'ASK-X', 'x', 'client', true FROM request_replies WHERE id = $1",
             __import__("uuid").UUID(opening["id"]))


def test_a_methodology_follow_up_takes_files_once_and_refuses_them_on_the_open_request(tmp_path: Any) -> None:
    engagement = create()["id"]
    body = payload("ASK-x", source={"origin": "methodology_row", "fieldKey": "consolidation_approach",
                                    "itemLabel": "Consolidation approach"})
    first = made_ok(engagement, files=[pdf_file()], body=body)
    ask_id = first["id"]
    assert first["source"]["origin"] == "methodology_row" and first["openingReply"]["files"][0]["name"]
    # asking again with a file would answer the open request and lose the file: refused, nothing stored
    again = create_with_files(engagement, files=[pdf_file("two.pdf")], body=body)
    assert (again.status_code, again.json()) == (409, {"detail": "request_already_open"})
    assert len(stored_files(tmp_path)) == 1 and asks_in(engagement) == 1
    # without a file it is the usual 200
    plain = create_with_files(engagement, body=body)
    assert plain.status_code == 200 and plain.json()["id"] == ask_id
    # a replay of the first submit (same key) is answered from the first
    keyed = made_ok(engagement, files=[pdf_file()], body=payload("ASK-k"), key="k-1")
    replay = create_with_files(engagement, files=[pdf_file()], body=payload("ASK-k"), key="k-1")
    assert replay.status_code == 200 and replay.json()["openingReply"]["id"] == keyed["openingReply"]["id"]


def test_json_create_errors_are_exactly_fastapis_for_an_empty_or_malformed_body() -> None:
    engagement = create()["id"]
    url = f"{BASE}/{engagement}/requests"
    empty = call("POST", url, "a_member", None)  # no body at all
    assert empty.status_code == 422
    assert empty.json() == {"detail": [{"type": "missing", "loc": ["body"], "msg": "Field required", "input": None}]}

    async def raw(content: bytes) -> Any:
        from backend.tests.db.test_engagements import APP_URL, ORIGIN, _app, db, httpx
        from backend.app.services.sessions import SESSION_COOKIE

        engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
        try:
            transport = httpx.ASGITransport(app=_app(engine))
            async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
                return await client.post(url, content=content, cookies={SESSION_COOKIE: "a_member"},
                                         headers={"Origin": ORIGIN, "Content-Type": "application/json"})
        finally:
            await engine.dispose()

    bad = asyncio.run(raw(b'{"id": "A", '))
    assert bad.status_code == 422
    (error,) = bad.json()["detail"]
    assert error["type"] == "json_invalid" and error["msg"] == "JSON decode error" and error["input"] == {}
    assert error["loc"][0] == "body" and isinstance(error["loc"][1], int) and "error" in error["ctx"]
    assert asks_in(engagement) == 0


def test_a_methodology_row_create_with_files_records_has_files_and_its_replay_is_checked() -> None:
    engagement = create()["id"]

    def body(field: str, ask: str = "ASK-m") -> dict[str, Any]:
        return payload(ask, source={"origin": "methodology_row", "fieldKey": field, "itemLabel": "Row"})

    first = create_with_files(engagement, files=[pdf_file()], key="m-1", body=body("consolidation_approach"))
    assert first.status_code == 201
    assert json.loads(audit("request_created")[-1]["metadata"])["has_files"] is True
    replay = create_with_files(engagement, files=[pdf_file()], key="m-1", body=body("consolidation_approach"))
    assert replay.status_code == 200 and replay.json()["id"] == first.json()["id"]
    other_row = create_with_files(engagement, files=[pdf_file()], key="m-1", body=body("gwp"))
    assert (other_row.status_code, other_row.json()) == (409, {"detail": "idempotency_key_reused"})
    as_plain = create_with_files(engagement, files=[pdf_file()], key="m-1", body=payload("ASK-p"))
    assert (as_plain.status_code, as_plain.json()) == (409, {"detail": "idempotency_key_reused"})
    assert asks_in(engagement) == 1


def test_a_create_key_is_not_a_reply_key() -> None:
    engagement = create()["id"]
    made_ok(engagement, files=[pdf_file()], key="shared-1")
    assert call("POST", f"{BASE}/{engagement}/requests/send", "a_member", {"askIds": ["ASK-1"]}).status_code == 200
    reply = asyncio.run(_multipart("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", "a_member", {"body": "hi"},
                                   [pdf_file()], {"Idempotency-Key": "shared-1"}))
    assert (reply.status_code, reply.json()) == (409, {"detail": "idempotency_key_reused"})
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 1


def test_opening_files_are_not_placeable_and_never_an_arrival() -> None:
    engagement = create()["id"]
    opening = made_ok(engagement, files=[pdf_file()])["openingReply"]
    assert call("POST", f"{BASE}/{engagement}/requests/send", "a_member", {"askIds": ["ASK-1"]}).status_code == 200
    base = f"{BASE}/{engagement}/requests/ASK-1/replies/{opening['id']}/files/{opening['files'][0]['id']}"
    for method, tail, data in (("GET", "placement-suggestions", None), ("POST", "save", {"folder_key": "x"}),
                               ("POST", "replace", {"document_id": "document::x"})):
        got = call(method, f"{base}/{tail}", "a_member", data)
        assert (got.status_code, got.json()) == (409, {"detail": "opening_file_not_placeable"}), tail
    arrivals = call("GET", f"{BASE}/{engagement}/evidence/arrivals", "a_member")
    assert arrivals.status_code == 200 and arrivals.json()["arrivals"] == [] and arrivals.json()["count"] == 0
    assert "modesto" not in arrivals.text


def test_a_methodology_replay_is_decided_by_the_stored_row_not_by_the_id() -> None:
    engagement = create()["id"]

    def body(field: str) -> dict[str, Any]:
        return payload("ASK-m", source={"origin": "methodology_row", "fieldKey": field, "itemLabel": "Row"})

    # row "gwp"'s second request is stored as ASK-METH-gwp-2: a prefix match would let row "gwp" claim it for a key
    # that row "gwp-2" made. Seed that ask (as the second request of gwp) and a key made by another row's create.
    first = made_ok(engagement, files=[pdf_file()], key="r-1", body=body("gwp"))
    assert first["id"] == "ASK-METH-gwp"
    rows("UPDATE request_replies SET ask_id = 'ASK-METH-gwp-2' WHERE opening")
    rows("UPDATE workpaper_items SET item_key = 'ASK-METH-gwp-2' WHERE kind = 'ask' AND item_key = 'ASK-METH-gwp'")
    rows("UPDATE workpaper_items SET payload = jsonb_set(payload, '{id}', '\"ASK-METH-gwp-2\"') "
         "WHERE item_key = 'ASK-METH-gwp-2'")
    # the stored ask says it follows up row gwp: row gwp-2 replaying that key is refused, row gwp is answered
    claimed = create_with_files(engagement, files=[pdf_file()], key="r-1", body=body("gwp-2"))
    assert (claimed.status_code, claimed.json()) == (409, {"detail": "idempotency_key_reused"})
    own = create_with_files(engagement, files=[pdf_file()], key="r-1", body=body("gwp"))
    assert own.status_code == 200 and own.json()["id"] == "ASK-METH-gwp-2"
