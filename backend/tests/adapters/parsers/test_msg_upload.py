"""Outlook messages (.msg) as uploads: the same text as the .eml of the message, halts for the unreadable."""

from __future__ import annotations

from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path

import pytest

from backend.app.adapters.parsers.email_parser import EmailParser, email_text, read_email_file
from backend.app.adapters.parsers.email_reader import ENCRYPTED_EMAIL
from backend.app.services.document_content_service import UnreadableContent, document_content
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.app.services.upload_validation import UploadRejected, check_file
from backend.tests.adapters.parsers._msg_builder import (
    OID_ENVELOPED_DATA,
    Attachment,
    Message,
    Recipient,
    cms,
    msg_bytes,
)
from backend.tests.adapters.parsers._ole_builder import ole_tree
from backend.tests.adapters.parsers._parser_output_asserts import assert_parser_output_shape

BODY = "Facility Name: Eastside Bakery\r\nService Period: 03/01/2024 to 03/31/2024\r\nTotal Usage: 312 therms"
SENT = datetime(2025, 2, 10, 14, 15, 0, tzinfo=UTC)
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _msg(**fields: object) -> bytes:
    message = Message(subject="Your February bill", sender_name="Acme Gas", sender_smtp="billing@acme.example",
                      recipients=[Recipient("AP", "ap@client.example")], body=BODY, submit_time=SENT,
                      attachments=[Attachment("bill.pdf", b"%PDF-1.4 fictional")], **fields)  # type: ignore[arg-type]
    return msg_bytes(message)


def _eml(tmp_path: Path) -> Path:
    message = EmailMessage()
    message["From"] = "Acme Gas <billing@acme.example>"
    message["To"] = "AP <ap@client.example>"
    message["Date"] = "Mon, 10 Feb 2025 14:15:00 +0000"
    message["Subject"] = "Your February bill"
    message.set_content(BODY.replace("\r\n", "\n"))
    message.add_attachment(b"%PDF-1.4 fictional", maintype="application", subtype="pdf", filename="bill.pdf")
    path = tmp_path / "bill.eml"
    path.write_bytes(message.as_bytes())
    return path


def _write(tmp_path: Path, data: bytes, name: str = "bill.msg") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _fields(output: dict) -> dict:
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
    return {c["field_name"]: c for c in StationaryCombustionExtractor().extract(output, targets, "EV-1").candidates}


def test_the_body_of_a_msg_equals_the_eml_rendering_of_the_same_message(tmp_path: Path) -> None:
    msg = read_email_file(_write(tmp_path, _msg()))
    eml = read_email_file(_eml(tmp_path))
    assert email_text(msg).split("\n")[-4:] == email_text(eml).split("\n")[-4:]
    assert msg.body_text == eml.body_text
    assert [a.name for a in msg.attachments] == [a.name for a in eml.attachments] == ["bill.pdf"]


def test_a_msg_is_parsed_as_an_email_with_its_attachments_listed(tmp_path: Path) -> None:
    path = _write(tmp_path, _msg())
    output = ParserService().parse_document(path, "DOC-1", "RUN-1", mime_type="message/rfc822")
    assert_parser_output_shape(output)
    assert (output["status"], output["parser_name"]) == ("parsed", "email_parser")
    assert [b["text"] for b in output["text_blocks"]][-4:] == [
        "Facility Name: Eastside Bakery", "Service Period: 03/01/2024 to 03/31/2024", "Total Usage: 312 therms",
        "Attachments: bill.pdf"]
    assert [w["code"] for w in output["warnings"]] == ["attachments_not_read"]
    fields = _fields(output)
    assert fields["activity_quantity"]["normalized_value"] == 31.2  # 312 therms, hand-worked as in the .docx test
    assert fields["facility_name"]["normalized_value"] == "Eastside Bakery"


def test_the_extension_decides_not_the_media_type(tmp_path: Path) -> None:
    path = _write(tmp_path, _msg(), name="Fwd bill.MSG")
    for mime in ("application/vnd.ms-outlook", "message/rfc822", "application/octet-stream"):
        output = ParserService().parse_document(path, "DOC-1", "RUN-1", mime_type=mime)
        assert output["status"] == "parsed" and output["parser_name"] == "email_parser"
    no_name = _write(tmp_path, _msg(), name="message")
    output = ParserService().parse_document(no_name, "DOC-1", "RUN-1", mime_type="application/vnd.ms-outlook")
    assert output["status"] == "failed"  # no extension: read as .eml text, which an OLE file is not


def test_an_encrypted_msg_halts_as_password_protected(tmp_path: Path) -> None:
    data = msg_bytes(Message(
        subject="Secret", body="x", message_class="IPM.Note.SMIME",
        attachments=[Attachment("smime.p7m", cms(OID_ENVELOPED_DATA), mime="application/pkcs7-mime")]))
    output = EmailParser().parse(_write(tmp_path, data), "DOC-1", "RUN-1")
    assert output["status"] == "failed"
    (warning,) = output["warnings"]
    assert (warning["code"], warning["message"], warning["severity"]) == ("password_protected", ENCRYPTED_EMAIL, "error")
    with pytest.raises(UnreadableContent) as caught:
        document_content(_write(tmp_path, data, name="locked.msg"), None)
    assert str(caught.value) == ENCRYPTED_EMAIL


@pytest.mark.parametrize(("data", "code"), [
    (b"", "email_load_failed"),
    (b"just some text, not a compound file", "email_load_failed"),
    (ole_tree({"WordDocument": bytes(600)}), "not_an_email"),  # a .doc named .msg
    (OLE + bytes(600), "email_load_failed"),
])
def test_a_file_that_is_not_an_outlook_message_halts_with_a_plain_sentence(tmp_path: Path, data: bytes, code: str) -> None:
    output = EmailParser().parse(_write(tmp_path, data), "DOC-1", "RUN-1")
    assert output["status"] == "failed" and output["text_blocks"] == []
    (warning,) = output["warnings"]
    assert warning["code"] == code and warning["message"].strip()


def test_a_msg_over_the_size_guard_is_refused_before_it_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.adapters.parsers import email_parser

    path = _write(tmp_path, _msg())
    monkeypatch.setattr(email_parser, "MAX_EMAIL_BYTES", 100)
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(AssertionError("read")))
    output = EmailParser().parse(path, "DOC-1", "RUN-1")
    assert [w["code"] for w in output["warnings"]] == ["file_too_large"]


def test_an_attachment_name_with_folders_is_listed_by_its_safe_name(tmp_path: Path) -> None:
    data = msg_bytes(Message(subject="s", body="hello", attachments=[Attachment("../../x.pdf", b"%PDF-1.4")]))
    package = read_email_file(_write(tmp_path, data))
    assert [a.name for a in package.attachments] == ["x.pdf"]


def test_the_source_pane_shows_the_same_lines_as_the_parser(tmp_path: Path) -> None:
    path = _write(tmp_path, _msg())
    content = document_content(path, "application/vnd.ms-outlook")
    output = EmailParser().parse(path, "DOC-1", "RUN-1")
    assert content["lines"] == [b["text"] for b in output["text_blocks"]]


def test_reply_files_named_msg_must_be_compound_files() -> None:
    def readable(name: str, mime: str | None) -> bool:
        return True

    checked = check_file("Fwd bill.msg", "message/rfc822", _msg(), 1 << 20, readable)
    assert checked.content_type == "application/vnd.ms-outlook"
    for content in (b"From: a@b.c\n\nhi", b"%PDF-1.4"):
        with pytest.raises(UploadRejected) as raised:
            check_file("bill.msg", "application/vnd.ms-outlook", content, 1 << 20, readable)
        assert (raised.value.status, raised.value.code) == (415, "unsupported_type")
