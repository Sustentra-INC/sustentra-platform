# ruff: noqa: F811
"""An engagement with no Inquiry and no conclusion keeps the activity rows and the workbook staging gives it. Only
routes staging already has are used; ``old_engagement_staging.json`` was captured by running this same
scenario on staging's code (d295e450). Invented data.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook
from sqlalchemy import create_engine

from backend.app.api import documents as documents_api
from backend.app.core.db import to_sync_url
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.local_storage_service import LocalStorageService
from backend.tests.db.test_client_portal import (  # noqa: F401 - `clear_mail` and `seeded` are autouse fixtures
    APP_URL,
    BASE,
    DANA,
    PORTAL,
    _send,
    clear_mail,
    engagement_with_contacts,
    invited_client,
    pytestmark,
    req,
    seeded,
)
from backend.tests.db.test_request_replies import pdf_file


STAGING = Path(__file__).with_name("old_engagement_staging.json")


@pytest.fixture(autouse=True)
def stores(tmp_path: Any) -> Iterator[None]:
    engine = create_engine(to_sync_url(APP_URL or ""), pool_size=2, max_overflow=0)
    original = (documents_api._upload_service, documents_api._storage_service)
    documents_api.configure_services(upload_service=DocumentUploadService(
        storage_service=LocalStorageService(tmp_path / "uploads"), document_repository=PostgresDocumentRepository(engine)))
    yield
    documents_api.configure_services(upload_service=original[0], storage_service=original[1])
    engine.dispose()


def old_engagement() -> str:
    engagement, ids = engagement_with_contacts(reporting_period_start="2025-01-01", reporting_period_end="2025-12-31")
    token = invited_client(engagement, ids[DANA["email"]])
    ask = f"{BASE}/{engagement}/requests/ASK-1"

    def done(response: Any) -> None:
        assert response.status_code in (200, 201), response.text

    done(req("POST", f"{BASE}/{engagement}/requests", body={
        "id": "ASK-1", "type": "clarify", "whatIsNeeded": "Please explain the August gap",
        "source": {"origin": "requests_tab", "itemLabel": "August gap", "period": "Aug 2025"},
        "client_contacts": [ids[DANA["email"]]]}))
    done(req("POST", f"{BASE}/{engagement}/requests/send", body={"askIds": ["ASK-1"]}))
    done(req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token,
             data={"body": "Attached"}, multipart=True, files=[pdf_file("august.pdf")]))
    done(req("POST", f"{ask}/replies", data={"body": "Thanks"}))
    done(req("POST", f"{ask}/follow-up", body={}))
    done(req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file("gas.pdf")], multipart=True))
    done(req("POST", f"{ask}/resolve", body={"note": "Explained"}))
    return engagement


def _plain(value: Any) -> Any:
    """Without what differs from run to run: times and ids."""

    if value is None or isinstance(value, int | float):
        return value
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|DOC-[0-9a-zA-Z]+", "<id>", str(value))
    return re.sub(r"\d{4}-\d\d-\d\d[T ][\d:.]+(?:Z|\+00:00| UTC)?|\b\d{1,2}:\d\d\b", "<time>", text)


def shown(engagement: str) -> dict[str, Any]:
    feed = req("GET", f"{BASE}/{engagement}/activity?limit=200")
    assert feed.status_code == 200, feed.text
    activity = sorted([i["event_type"], i["label"], i["actor"]["name"], i["actor"]["kind"], i["summary"]]
                      for i in feed.json()["items"])
    got = asyncio.run(_send("GET", f"{BASE}/{engagement}/export", "a_member"))
    assert got.status_code == 200, got.text
    book = load_workbook(BytesIO(got.content))
    sheets = {s.title: [[_plain(c.value) for c in row] for row in s.iter_rows()] for s in book.worksheets}
    return json.loads(json.dumps({"activity": activity, "workbook": sheets}))


def test_an_old_engagements_activity_and_workbook_are_as_staging_gives_them() -> None:
    assert shown(old_engagement()) == json.loads(STAGING.read_text(encoding="utf-8"))
