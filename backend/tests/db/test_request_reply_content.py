# ruff: noqa: F811
"""B-5: the content of CSV, Excel, Word and email reply files (``…/files/{file_id}/content``), through the real app.

Fictional files only. Needs TEST_DATABASE_URL and TEST_APP_DATABASE_URL (see test_request_replies.py)."""

from __future__ import annotations

import io
from typing import Any

from backend.app.services import document_content_service as content_service
from backend.tests.db.test_request_replies import (  # noqa: F401 - autouse fixtures and helpers
    BASE,
    PDF,
    PNG,
    call,
    engagement_with_request,
    file_url,
    pdf_file,
    post_reply,
    pytestmark,
    reply_ok,
    seeded,
    uploads,
)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_xlsx(rows_a: int = 3) -> bytes:
    import openpyxl

    book = openpyxl.Workbook()
    first = book.active
    first.title = "Gas"
    first.append(["Month", "Therms"])
    for n in range(1, rows_a):
        first.append([f"2025-{n:02d}", 100 * n])
    second = book.create_sheet("Notes")
    second["B2"] = "meter swapped"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def make_docx() -> bytes:
    import docx

    document = docx.Document()
    document.add_paragraph("Invoice for fictional gas")
    document.add_paragraph("Total 42 therms")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


EML = (b"From: a@client.test\r\nTo: b@firm.test\r\nSubject: August gas\r\nMIME-Version: 1.0\r\n"
       b"Content-Type: text/plain; charset=utf-8\r\n\r\nPlease find the 42 therms figure.\r\n")


def _reply(files: list[tuple[str, bytes, str]]) -> tuple[str, dict[str, Any]]:
    engagement = engagement_with_request()
    return engagement, reply_ok(engagement, files=files)


def test_a_csv_reply_returns_its_rows() -> None:
    engagement, reply = _reply([("books.csv", b"a,b\n1,2\n3,4\n", "text/csv")])
    response = call("GET", file_url(engagement, reply, tail="content"), "a_member")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kind"] == "sheets" and body["truncated"] is False
    assert [r["cells"] for r in body["sheets"][0]["rows"]] == [["a", "b"], ["1", "2"], ["3", "4"]]
    assert response.headers["cache-control"] == "private, no-store"


def test_an_xlsx_reply_returns_sheets_and_a_window_around_a_cell() -> None:
    engagement, reply = _reply([("gas.xlsx", make_xlsx(), XLSX)])
    whole = call("GET", file_url(engagement, reply, tail="content"), "a_member").json()
    assert whole["kind"] == "sheets" and [s["name"] for s in whole["sheets"]] == ["Gas", "Notes"]
    focused = call("GET", file_url(engagement, reply, tail="content") + "?sheet=Notes&cell=B2", "a_member")
    assert focused.status_code == 200, focused.text
    body = focused.json()
    assert [s["name"] for s in body["sheets"]] == ["Notes"] and body["focus"]["cell"] == "B2"
    missing = call("GET", file_url(engagement, reply, tail="content") + "?sheet=Nope", "a_member")
    assert (missing.status_code, missing.json()) == (404, {"detail": "sheet_not_found"})
    assert call("GET", file_url(engagement, reply, tail="content") + "?cell=B2", "a_member").status_code == 422


def test_a_docx_and_an_eml_reply_return_lines() -> None:
    engagement, reply = _reply([("invoice.docx", make_docx(), DOCX), ("note.eml", EML, "message/rfc822")])
    for index, needle in ((0, "Total 42 therms"), (1, "42 therms figure")):
        response = call("GET", file_url(engagement, reply, index, "content"), "a_member")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["kind"] == "lines" and needle in str(body["lines"])


def test_a_pdf_or_an_image_reply_is_415() -> None:
    engagement, reply = _reply([pdf_file(), ("scan.png", PNG, "image/png")])
    for index in (0, 1):
        response = call("GET", file_url(engagement, reply, index, "content"), "a_member")
        assert response.status_code == 415, response.text


def test_another_requests_file_or_a_deleted_replys_file_is_404() -> None:
    engagement, reply = _reply([("books.csv", b"a,b\n1,2\n", "text/csv")])
    wrong_ask = call("GET", file_url(engagement, reply, tail="content", ask_id="ASK-OTHER"), "a_member")
    assert (wrong_ask.status_code, wrong_ask.json()) == (404, {"detail": "file_not_found"})
    assert call("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/{reply['id']}", "a_member").status_code == 200
    gone = call("GET", file_url(engagement, reply, tail="content"), "a_member")
    assert (gone.status_code, gone.json()) == (404, {"detail": "file_not_found"})


def test_another_orgs_engagement_is_404() -> None:
    engagement, reply = _reply([("books.csv", b"a,b\n1,2\n", "text/csv")])
    response = call("GET", file_url(engagement, reply, tail="content"), "b_member")
    assert (response.status_code, response.json()) == (404, {"detail": "engagement_not_found"})
    theirs = engagement_with_request("b_member")
    url = f"{BASE}/{theirs}/requests/ASK-1/replies/{reply['id']}/files/{reply['files'][0]['id']}/content"
    assert call("GET", url, "b_member").json() == {"detail": "file_not_found"}


def test_an_oversized_workbook_is_truncated_or_422_never_500(monkeypatch: Any) -> None:
    monkeypatch.setattr(content_service, "MAX_CELLS", 4)
    engagement, reply = _reply([("big.xlsx", make_xlsx(rows_a=50), XLSX)])
    response = call("GET", file_url(engagement, reply, tail="content"), "a_member")
    assert response.status_code in (200, 422), response.text
    if response.status_code == 200:
        assert response.json()["truncated"] is True


def test_a_viewing_is_not_audited() -> None:
    from backend.tests.db.test_request_replies import audit

    engagement, reply = _reply([("books.csv", b"a,b\n1,2\n", "text/csv")])
    call("GET", file_url(engagement, reply, tail="content"), "a_member")
    assert audit("request_file_downloaded") == []


def test_a_csv_reply_with_an_over_long_field_is_422_not_500() -> None:
    engagement, reply = _reply([("long.csv", b"a,b\n1," + b"x" * 140_000 + b"\n", "text/csv")])
    response = call("GET", file_url(engagement, reply, tail="content"), "a_member")
    assert response.status_code == 422, response.text
