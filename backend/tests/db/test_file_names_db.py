# ruff: noqa: F811  (the `stores` fixture is imported)
"""PRO-136 through the real upload, read, preview and download, on Postgres as ``app_user``: a file keeps the name the
client gave in any script, a long name can still be opened, and what a name must never carry is still taken out."""

from __future__ import annotations

from email.message import EmailMessage
from typing import Any
from urllib.parse import unquote

import fitz
import pytest

from backend.tests.db.test_identical_upload_isolation import (  # noqa: F401
    BILL, call, engagement, pytestmark, read, stores, upload,
)


def pdf() -> bytes:
    with fitz.open() as book:
        book.new_page().insert_text((72, 72), "Total Usage: 120 therms")
        return bytes(book.tobytes())


def downloaded_as(response: Any) -> str:
    header = response.headers["content-disposition"]
    assert "\r" not in header and "\n" not in header and header.isascii(), header
    if "filename*=utf-8''" in header:  # RFC 5987
        return unquote(header.split("filename*=utf-8''", 1)[1])
    return header.split('filename="', 1)[1].rsplit('"', 1)[0]


def uploaded(name: str, content: bytes, media: str = "application/pdf") -> dict:
    project = engagement("a_member", "Names")
    response = call("POST", f"/api/v1/engagements/{project}/documents/upload",
                    files={"file": (name, content, media)})
    assert response.status_code == 200, response.text
    return response.json()


def opens_everywhere(document: dict) -> None:
    """Every route that needs the file on disk, and the download's name."""

    base = f"/api/v1/documents/{document['document_id']}"
    for path in ("/content", "/preview", "/pages", "/pages/1/image", "/download", "/rendered"):
        response = call("GET", base + path)
        assert response.status_code in ((200, 415) if path in ("/content", "/rendered") else (200,)), (path, response.text[:200])
    assert downloaded_as(call("GET", base + "/download")) == document["file_name"]
    run = call("POST", f"{base}/processing-runs", json={"canonical_type_id_override": "CT-S1-FUELQTY"})
    assert run.status_code in (200, 202) and run.json()["status"] == "completed", run.text[:300]


NAMES = [  # (as the client sends it, as it is stored and shown)
    ("Счёт.pdf", "Счёт.pdf"),
    ("فاتورة.pdf", "فاتورة.pdf"),
    ("燃气账单-一月.pdf", "燃气账单-一月.pdf"),
    ("Facture_été.pdf", "Facture_été.pdf"),
    ("Facture_e\u0301te\u0301.pdf", "Facture_été.pdf"),  # as a Mac sends an accent
    ("हिन्दी.pdf", "हिन्दी.pdf"),  # its vowel marks stay
    ("Müller gas (Jan).pdf", "Müller_gas_Jan_.pdf"),  # spaces and brackets as for any name
]


@pytest.mark.parametrize(("sent", "kept"), NAMES)
def test_a_name_in_any_script_is_kept_and_the_file_opens(stores: Any, sent: str, kept: str) -> None:
    document = uploaded(sent, pdf())
    assert document["file_name"] == kept and document["storage_uri"].endswith("/" + kept)
    listed = call("GET", f"/api/v1/engagements/{document['engagement_id']}/documents").json()["items"]
    assert [d["file_name"] for d in listed] == [kept]
    opens_everywhere(document)


LONG = [("a" * 300 + ".pdf", "a" * 300 + ".pdf"), ('"' * 220 + ".pdf", "_22" * 220 + ".pdf"),
        ("账" * 200 + ".pdf", "账" * 200 + ".pdf")]


@pytest.mark.parametrize(("sent", "kept"), LONG, ids=["latin", "quotes", "chinese"])
def test_a_name_longer_than_a_disk_takes_can_still_be_opened(stores: Any, sent: str, kept: str) -> None:
    document = uploaded(sent, pdf())
    assert document["file_name"] == kept
    opens_everywhere(document)


HOSTILE = [
    ("../../etc/passwd.pdf", "passwd.pdf"),
    ("..\\..\\windows\\счёт.pdf", "счёт.pdf"),
    ("a\r\nX-Injected: 1.pdf", "a_0D_0AX-Injected_1.pdf"),
    ("tab\there.pdf", "tab_09here.pdf"),
    ("report\u202efdp\u2066.pdf", "reportfdp.pdf"),  # no overrides of the reading direction
    ("=HYPERLINK(1).pdf", "_HYPERLINK_1_.pdf"),  # never a formula in an export
    ("x\u2215y\uff0fz\uff0e\uff0e.pdf", "x_y_z_.pdf"),  # look-alikes of a slash and a dot
    ('say "hi";.pdf', "say_22hi_22_.pdf"),
]


@pytest.mark.parametrize(("sent", "kept"), HOSTILE)
def test_what_a_name_must_not_carry_is_still_taken_out(stores: Any, sent: str, kept: str) -> None:
    document = uploaded(sent, pdf())
    assert document["file_name"] == kept and document["storage_uri"].endswith("/" + kept)
    response = call("GET", f"/api/v1/documents/{document['document_id']}/download")
    assert "x-injected" not in response.headers and downloaded_as(response) == kept


def test_an_email_attachment_keeps_its_name(stores: Any) -> None:
    mail = EmailMessage()
    mail["Subject"], mail["From"], mail["To"] = "Bill", "a@supplier.test", "b@acme.test"
    mail.set_content("The bill is attached.")
    mail.add_attachment(pdf(), maintype="application", subtype="pdf", filename="Счёт за газ.pdf")
    document = uploaded("письмо.eml", bytes(mail), "message/rfc822")
    assert document["file_name"] == "письмо.eml"
    read("a_member", document["document_id"])
    listed = call("GET", f"/api/v1/engagements/{document['engagement_id']}/documents").json()["items"]
    assert sorted(d["file_name"] for d in listed) == sorted(["письмо.eml", "Счёт_за_газ.pdf"])
