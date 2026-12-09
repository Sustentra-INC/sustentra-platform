"""B7 review fixes: an attachment's identity, signature images, body quantities, limits, .msg, inline and queued reads."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from email.message import EmailMessage
from typing import Any

import pytest

from backend.app.core.config import get_settings
from backend.app.repositories.document_repository import AttachmentAlreadyAdded
from backend.app.services import document_processing_service as dps
from backend.app.services import document_split as ds
from backend.app.services import email_attachments as ea
from backend.app.services.document_processing_service import RunParams
from backend.tests.adapters.parsers._msg_builder import Attachment as MsgAttachment
from backend.tests.adapters.parsers._msg_builder import Message as MsgMessage
from backend.tests.adapters.parsers._msg_builder import msg_bytes
from backend.tests.services.test_email_attachments import CSV, ORG, World, eml
from backend.tests.services.test_email_attachments import world as base_world


@pytest.fixture(name="world")
def world_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return base_world.__wrapped__(tmp_path, monkeypatch)  # type: ignore[no-any-return]


SPACED = "Fresno DC Propane (2025) été.csv"
HTML_LOGO = '<html><body><p>Bill attached.</p><img src="cid:logo1@x.example"></body></html>'
PNG_BIG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 60_000


def test_a_name_the_store_rewrites_still_makes_one_child_however_often_the_email_is_read(world: World) -> None:
    parent = world.upload(eml([(SPACED, "text", "csv", CSV)]))
    for _ in range(3):
        world.read(parent)
    children = world.children(parent)
    assert len(children) == 1 and children[0]["parent_attachment_key"].startswith("0:")


def test_two_attachments_with_one_name_are_two_children_and_stay_two(world: World) -> None:
    other = CSV.replace(b"612", b"999")
    parent = world.upload(eml([("a b.csv", "text", "csv", CSV), ("a b.csv", "text", "csv", other)]))
    world.read(parent)
    world.read(parent)
    assert len(world.children(parent)) == 2


def test_the_store_refuses_a_second_child_for_the_same_attachment(world: World) -> None:
    parent = world.upload(eml([("a.csv", "text", "csv", CSV)]))
    world.read(parent)
    key = world.children(parent)[0]["parent_attachment_key"]
    with pytest.raises(AttachmentAlreadyAdded):
        world.uploads.upload_document(
            engagement_id="ENG-1", file_name="a.csv", content=CSV, mime_type="text/csv", document_role="source_evidence",
            uploaded_by="u@x.test", org_id=ORG, parent_document_id=parent["document_id"], parent_attachment_key=key)
    assert len(world.children(parent)) == 1


def test_a_read_that_loses_the_race_for_an_attachment_adds_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = world.upload(eml([("a.csv", "text", "csv", CSV)]))
    world.read(parent)
    key = world.children(parent)[0]["parent_attachment_key"]
    real = world.uploads.list_children
    monkeypatch.setattr(world.uploads, "list_children", lambda pid: [])  # this read sees none, and loses on save
    world.read(parent)
    monkeypatch.setattr(world.uploads, "list_children", real)
    assert [c["parent_attachment_key"] for c in world.children(parent)] == [key]


def test_a_signature_logo_is_not_evidence_but_the_bill_is(world: World) -> None:
    message = EmailMessage()
    message["Subject"] = "Bill"
    message.set_content("Bill attached.")
    message.add_alternative(HTML_LOGO, subtype="html")
    message.get_payload()[1].add_related(PNG_BIG, "image", "png", cid="<logo1@x.example>", filename="logo.png",
                                         disposition="attachment")
    message.add_attachment(CSV, maintype="text", subtype="csv", filename="a.csv")
    parent = world.upload(message.as_bytes())
    world.read(parent)
    assert [c["file_name"] for c in world.children(parent)] == ["a.csv"]


def test_a_small_image_typical_of_a_signature_is_not_evidence_but_a_photo_is(world: World) -> None:
    small = b"\x89PNG\r\n\x1a\n" + b"\x00" * 2000
    parent = world.upload(eml([("image001.png", "image", "png", small), ("badge.png", "image", "png", small),
                               ("bill_photo.png", "image", "png", PNG_BIG)]))
    world.read(parent)
    assert [c["file_name"] for c in world.children(parent)] == ["bill_photo.png"]


def test_a_body_with_quantities_is_noted_on_the_email_and_one_without_is_not(world: World) -> None:
    with_quantities = world.upload(eml([("a.csv", "text", "csv", CSV)], body="The year comes to 7,503 gallons."))
    world.read(with_quantities)
    assert ea.BODY_QUANTITIES_NOTE in world.run_of(with_quantities["document_id"])["halt_reason"]["message"]
    without = world.upload(eml([("a.csv", "text", "csv", CSV)], body="Please find the file attached."))
    world.read(without)
    assert ea.BODY_QUANTITIES_NOTE not in world.run_of(without["document_id"])["halt_reason"]["message"]
    assert world.items(without["document_id"]) == []


def test_attachments_past_the_limit_are_not_added_and_the_email_says_how_many(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ea, "MAX_ATTACHMENTS", 2)
    parent = world.upload(eml([(f"f{i}.csv", "text", "csv", CSV + bytes([65 + i])) for i in range(5)]))
    world.read(parent)
    assert len(world.children(parent)) == 2
    assert "3 more attachments were not added" in world.run_of(parent["document_id"])["halt_reason"]["message"]


def test_a_macro_file_and_a_file_over_the_upload_limit_are_not_added(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("xl/vbaProject.bin", b"x")
    parent = world.upload(eml([("sheet.xlsx", "application", "octet-stream", buffer.getvalue()),
                               ("a.csv", "text", "csv", CSV)]))
    world.read(parent)
    assert [c["file_name"] for c in world.children(parent)] == ["a.csv"]
    small = get_settings().model_copy(update={"max_upload_mb": 1})
    monkeypatch.setattr(ea, "get_settings", lambda: small)
    big = world.upload(eml([("big.csv", "text", "csv", b"a,b\n" + b"1,2\n" * 400_000), ("a.csv", "text", "csv", CSV)]))
    world.read(big)
    assert [c["file_name"] for c in world.children(big)] == ["a.csv"]


def test_a_msg_with_a_csv_attachment_makes_a_child_too(world: World) -> None:
    message = MsgMessage(subject="Fresno DC propane", sender_name="Dana", sender_smtp="dana@example.com",
                         body="Attached is our propane use.",
                         attachments=[MsgAttachment("FresnoDC_Propane_2025.csv", CSV, mime="text/csv")])
    parent = world.upload(msg_bytes(message), name="Email_FresnoDC.msg", mime="application/vnd.ms-outlook")
    world.read(parent)
    world.read(parent)
    assert [c["file_name"] for c in world.children(parent)] == ["FresnoDC_Propane_2025.csv"]
    assert world.run_of(parent["document_id"])["halt_reason"]["code"] == ds.HALT_SPLIT
    assert world.items(parent["document_id"]) == []


def _mode(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    changed = get_settings().model_copy(update={"s1_processing": mode})
    monkeypatch.setattr(dps, "get_settings", lambda: changed)


def test_inline_the_children_are_read_after_the_emails_own_run_has_ended(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _mode(monkeypatch, "inline")
    parent = world.upload(eml([("a.csv", "text", "csv", CSV)]))
    order: list[bool] = []
    real_finish = world.service.finish

    def finish(run: Any, outcome: Any, *, retry: bool) -> Any:
        order.append(run.document_id == parent["document_id"])
        return real_finish(run, outcome, retry=retry)

    monkeypatch.setattr(world.service, "finish", finish)
    run, _ = world.service.request(document=parent, org_id=ORG, requested_by="reader@example.com", params=RunParams())
    world.service.run_inline(run)
    assert order == [True, False]  # the email's run ended before the child's read began
    child = world.children(parent)[0]
    assert world.uploads.get_document(child["document_id"])["processing_status"] == "completed"


def test_queued_the_children_wait_for_the_reader_as_runs_of_their_own(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _mode(monkeypatch, "queued")
    parent = world.upload(eml([("a.csv", "text", "csv", CSV)]))
    world.read(parent)
    child = world.children(parent)[0]
    assert world.uploads.get_document(child["document_id"])["processing_status"] == "queued"


def test_images_left_out_as_signatures_are_named_on_the_email(world: World) -> None:
    small = b"\x89PNG\r\n\x1a\n" + b"\x00" * 2000
    names = [f"image00{i}.png" for i in range(1, 8)]
    parent = world.upload(eml([("a.csv", "text", "csv", CSV), *[(n, "image", "png", small + bytes([i])) for i, n in enumerate(names)]]))
    world.read(parent)
    message = world.run_of(parent["document_id"])["halt_reason"]["message"]
    assert "7 images were not added (they look like signature or inline images): " in message
    assert "image001.png, image002.png, image003.png, image004.png, image005.png +2." in message
    assert [c["file_name"] for c in world.children(parent)] == ["a.csv"]
    clean = world.upload(eml([("a.csv", "text", "csv", CSV)], body="Attached."))
    world.read(clean)
    assert "not added" not in world.run_of(clean["document_id"])["halt_reason"]["message"]
