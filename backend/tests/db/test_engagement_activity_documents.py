"""BE-12: what happens to a document is in the engagement's activity log (real stores, real app, as app_user).

Uploading a file, downloading the original and asking for a read each write one audit event for the engagement; the
log shows the file's name (resolved when read, so a name with unicode survives) and another org sees none of it.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.tests.db.test_identical_upload_isolation import (  # noqa: F401 - stores is a fixture
    NON_ASCII_NAME,
    _admin,
    call,
    engagement,
    pytestmark as _needs_db,
    stores,
    upload,
)

pytestmark = [_needs_db, pytest.mark.usefixtures("stores")]


def feed(eng: str, token: str = "a_member") -> Any:
    return call("GET", f"/api/v1/engagements/{eng}/activity?limit=200", token)


def test_upload_download_and_read_are_logged_with_the_file_name() -> None:
    eng = engagement("a_member", "Docs log")
    document = upload("a_member", eng, NON_ASCII_NAME)
    ident, stored_name = document["document_id"], document["file_name"]  # the store tidies the name
    assert call("GET", f"/api/v1/documents/{ident}/download").status_code == 200
    read = call("POST", f"/api/v1/documents/{ident}/processing-runs", json={})
    assert read.status_code in (202, 200), read.text

    items = feed(eng).json()["items"]
    kinds = [i["event_type"] for i in items]
    assert kinds.count("document_uploaded") == 1 and kinds.count("document_downloaded") == 1
    assert kinds.count("document_read_requested") == 1
    uploaded = next(i for i in items if i["event_type"] == "document_uploaded")
    assert uploaded["summary"].endswith(f"uploaded {stored_name}")
    assert uploaded["target"] == {"type": "document", "id": ident, "name": stored_name}
    # filtered to the document: its three events and nothing else
    only = call("GET", f"/api/v1/engagements/{eng}/activity?target_type=document&target_id={ident}").json()["items"]
    assert sorted(i["event_type"] for i in only) == ["document_downloaded", "document_read_requested",
                                                     "document_uploaded"]
    # the stored event holds the id, never the file name
    stored = asyncio.run(_admin("SELECT metadata::text AS m FROM audit_logs WHERE event_type = 'document_uploaded' "
                                  "AND metadata ->> 'document_id' = $1", ident))
    assert len(stored) == 1 and stored_name not in stored[0]["m"] and "file_name" not in stored[0]["m"]


def test_a_retried_upload_is_one_event_and_another_org_sees_nothing() -> None:
    eng = engagement("a_member", "Retry log")
    sent = {"data": {"client_upload_id": "8c1e2f4a-6b7d-4e90-a1b2-3c4d5e6f7a80"},
            "files": {"file": ("a.txt", b"x", "text/plain")}}
    first = call("POST", f"/api/v1/engagements/{eng}/documents/upload", "a_member", **sent)
    again = call("POST", f"/api/v1/engagements/{eng}/documents/upload", "a_member", **sent)
    assert first.json()["document_id"] == again.json()["document_id"]
    kinds = [i["event_type"] for i in feed(eng).json()["items"]]
    assert kinds.count("document_uploaded") == 1
    assert feed(eng, "b_member").status_code == 404


def test_a_deleted_documents_events_show_deleted() -> None:
    eng = engagement("a_member", "Deleted doc")
    ident = upload("a_member", eng, "gone.txt")["document_id"]
    asyncio.run(_admin("DELETE FROM s1_documents WHERE document_id = $1", ident))
    uploaded = next(i for i in feed(eng).json()["items"] if i["event_type"] == "document_uploaded")
    assert uploaded["summary"].endswith("uploaded (deleted)") and uploaded["target"]["name"] == "(deleted)"
