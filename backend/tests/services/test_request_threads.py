"""BE-6: the pure rules of request threads: the derived status, the activity summary, file names and file bytes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from backend.app.services import request_service as rs
from backend.app.services import request_tree_service as rts
from backend.app.services.upload_validation import UploadRejected, check_file, safe_file_name, sniff_content_type

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def reply(minutes: int, kind: str, files: int = 0) -> dict:
    return {"author_kind": kind, "created_at": T0 + timedelta(minutes=minutes), "file_count": files}


# --- the status derivation table ----------------------------------------------------------------
@pytest.mark.parametrize(
    ("state", "last", "status"),
    [
        ("not_yet_sent", None, "draft"),
        ("not_yet_sent", "team", "draft"),
        ("not_yet_sent", "client", "draft"),
        ("requested", None, "awaiting_client"),
        ("requested", "team", "awaiting_client"),
        ("requested", "client", "awaiting_review"),
        ("resolved", None, "closed"),
        ("resolved", "team", "closed"),
        ("resolved", "client", "closed"),  # a client reply on a resolved request reopens nothing
        ("withdrawn", None, "withdrawn"),
        ("withdrawn", "client", "withdrawn"),
        ("some_legacy_state", "client", "closed"),
        (None, None, "closed"),
    ],
)
def test_status_table(state: object, last: str | None, status: str) -> None:
    assert rs.derive_status(state, last) == status


def test_the_status_follows_the_latest_reply_that_is_not_deleted() -> None:
    both = rs.summarize_replies([reply(1, "client"), reply(2, "team")])
    assert rs.derive_status("requested", both.last_reply_kind) == "awaiting_client"
    only_client = rs.summarize_replies([reply(1, "client")])  # the team reply was deleted: not passed in
    assert rs.derive_status("requested", only_client.last_reply_kind) == "awaiting_review"


# --- the activity summary -----------------------------------------------------------------------
def test_no_replies_is_no_activity() -> None:
    assert rs.summarize_replies([]) == rs.NO_ACTIVITY


def test_counts_and_last_reply() -> None:
    found = rs.summarize_replies([reply(5, "team", 2), reply(1, "client", 1), reply(3, "client")])
    assert (found.reply_count, found.file_count, found.last_reply_kind) == (3, 3, "team")
    assert found.last_reply_at == rs.stamp(T0 + timedelta(minutes=5))


def test_new_client_file_needs_the_latest_client_reply_to_have_a_file_and_no_team_reply_after_it() -> None:
    assert rs.summarize_replies([reply(1, "client", 1)]).has_new_client_file is True
    assert rs.summarize_replies([reply(1, "client", 1), reply(2, "team")]).has_new_client_file is False
    assert rs.summarize_replies([reply(1, "team"), reply(2, "client", 1)]).has_new_client_file is True
    # the latest client reply has no file (an earlier one did): nothing new to look at
    assert rs.summarize_replies([reply(1, "client", 1), reply(2, "client", 0)]).has_new_client_file is False
    assert rs.summarize_replies([reply(1, "team", 3)]).has_new_client_file is False  # a team file is not new for the team


def test_last_activity_is_the_latest_of_history_and_replies() -> None:
    ask = {"raisedAt": "2026-11-01T10:00:00.000Z",
           "history": [{"at": "2026-11-01T10:00:00.000Z"}, {"at": "2026-11-02T10:00:00.000Z"}]}
    assert rs.last_activity_at(ask, rs.NO_ACTIVITY) == "2026-11-02T10:00:00.000Z"
    later = rs.summarize_replies([{"author_kind": "team", "created_at": datetime(2026, 11, 20, tzinfo=UTC),
                                   "file_count": 0}])
    assert rs.last_activity_at(ask, later) == "2026-11-20T00:00:00.000Z"
    assert rs.last_activity_at({}, rs.NO_ACTIVITY) is None
    assert rs.last_activity_at({"history": "junk", "raisedAt": 5}, rs.NO_ACTIVITY) is None  # hostile stored data


def test_the_tree_counts_each_status_per_node_and_per_tab() -> None:
    def ask(ask_id: str, state: str, origin: str = "requests_tab") -> dict:
        return {"id": ask_id, "state": state, "raisedAt": "2026-11-01T10:00:00.000Z", "history": [],
                "source": {"origin": origin, "itemLabel": ask_id}}

    asks = [ask("a", "requested"), ask("b", "requested"), ask("c", "resolved"), ask("d", "not_yet_sent"),
            ask("m", "requested", "methodology_row")]
    activity = {"b": rs.summarize_replies([reply(1, "client", 1)])}
    tree = rts.build_tree("documents", None, asks, None, activity)
    assert tree["statusCounts"] == {"all": 4, "draft": 1, "awaiting_client": 1, "awaiting_review": 1, "closed": 1,
                                    "withdrawn": 0}
    assert tree["uncategorised"]["requests"] == []  # no Uncategorised group on Supporting documents
    unassigned = next(n for n in tree["nodes"] if n["key"] == "supporting:unassigned")
    assert unassigned["statusCounts"] == tree["statusCounts"]
    by_id = {r["id"]: r for r in unassigned["requests"]}
    assert by_id["b"]["status"] == "awaiting_review" and by_id["b"]["hasNewClientFile"] is True
    assert by_id["b"]["replyCount"] == 1 and by_id["b"]["fileCount"] == 1 and by_id["a"]["replyCount"] == 0
    assert tree["tabCounts"]["documents"]["openCount"] == 3 and tree["tabCounts"]["methodology"]["openCount"] == 1
    assert tree["tabCounts"]["verification"]["statusCounts"]["all"] == 0


# --- file names ---------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "safe"),
    [
        ("modesto_gas_aug_2025.pdf", "modesto_gas_aug_2025.pdf"),
        ("../../etc/passwd.pdf", "passwd.pdf"),
        ("..\\..\\win\\bill.pdf", "bill.pdf"),
        ("/abs/path/bill.pdf", "bill.pdf"),
        ("relevé août 2025 – 水道.pdf", "relevé août 2025 – 水道.pdf"),
        ("é.pdf", "é.pdf"),  # NFC
        ('a"b;c<d>e|f?.pdf', "a_b;c_d_e_f_.pdf"),
        ("bill\r\nSet-Cookie: x=1.pdf", "bill Set-Cookie_ x=1.pdf"),
        ("  spaced   out .pdf ", "spaced out .pdf"),
        ("evil‮gnp.exe", "evilgnp.exe"),  # bidi override removed
        ("", None),
        ("..", None),
        ("...", None),
        ("////", None),
        ("\x00\x01", None),
        ("\ud800.pdf", None),
    ],
)
def test_safe_file_name(raw: str, safe: str | None) -> None:
    assert safe_file_name(raw) == safe


def test_a_long_name_is_cut_and_keeps_its_extension() -> None:
    name = safe_file_name("x" * 500 + ".pdf")
    assert name is not None and len(name) == 200 and name.endswith(".pdf")
    assert safe_file_name(None) is None


# --- file bytes ---------------------------------------------------------------------------------
PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
ZIP = b"PK\x03\x04" + b"\x00" * 16
EXE = b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 64


def readable(name: str, mime: str | None) -> bool:
    from backend.app.api.documents import is_readable_upload

    return is_readable_upload(name, mime)


@pytest.mark.parametrize(
    ("name", "content", "content_type"),
    [
        ("a.pdf", PDF, "application/pdf"),
        ("junk-before.pdf", b"\n\n\n" + PDF, "application/pdf"),
        ("a.png", PNG, "image/png"),
        ("a.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 8, "image/jpeg"),
        ("a.jpeg", b"\xff\xd8\xff\xe0" + b"\x00" * 8, "image/jpeg"),
        ("a.tif", b"II*\x00" + b"\x00" * 8, "image/tiff"),
        ("a.heic", b"\x00\x00\x00\x18ftypheic" + b"\x00" * 8, "image/heic"),
        ("a.heif", b"\x00\x00\x00\x18ftypmif1" + b"\x00" * 8, "image/heic"),
        ("a.png", b"\xff\xd8\xff\xe0" + b"\x00" * 8, "image/jpeg"),  # the bytes decide, not the name
        ("a.xlsx", ZIP, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("a.docx", ZIP, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("a.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 8, "application/vnd.ms-excel"),
        ("a.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 8, "application/msword"),
        ("a.csv", b"a,b\n1,2\n", "text/csv"),
        ("a.txt", "relevé\n".encode(), "text/plain"),
        ("a.eml", b"From: a@b.c\n\nhi", "message/rfc822"),
        ("a.msg", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 8, "application/vnd.ms-outlook"),
    ],
)
def test_the_content_type_comes_from_the_bytes(name: str, content: bytes, content_type: str) -> None:
    checked = check_file(name, "application/x-whatever", content, 1024, readable)
    assert checked.content_type == content_type and checked.size_bytes == len(content) and checked.file_name == name


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("renamed.pdf", EXE),  # an executable renamed .pdf
        ("renamed.png", PDF),
        ("renamed.pdf", PNG),
        ("renamed.docx", PDF),
        ("renamed.xlsx", EXE),
        ("renamed.xls", ZIP),
        ("renamed.doc", PDF),
        ("renamed.heic", PDF),
        ("renamed.csv", EXE),
        ("renamed.txt", b"abc\x00def"),
        ("script.exe", EXE),
        ("page.html", b"<script>alert(1)</script>"),
        ("a.svg", b"<svg onload=alert(1)/>"),
        ("a.msg", b"From: a@b.c\n\nhi"),  # an Outlook message is a compound file, not text
        ("a.gif", b"GIF89a" + b"\x00" * 8),  # an image the readers cannot open
        ("virus.exe", PDF),  # PDF bytes, a client type of pdf, but a name that says program
        ("no-extension", PDF),
        ("bill.pdf.exe", PDF),
    ],
)
def test_a_file_that_is_not_what_its_name_says_is_unsupported(name: str, content: bytes) -> None:
    with pytest.raises(UploadRejected) as raised:
        check_file(name, "application/pdf", content, 1024, readable)
    assert (raised.value.status, raised.value.code) == (415, "unsupported_type")


def test_empty_big_and_unnamed_files() -> None:
    with pytest.raises(UploadRejected) as empty:
        check_file("a.pdf", "application/pdf", b"", 1024, readable)
    assert (empty.value.status, empty.value.code) == (422, "empty_file")
    with pytest.raises(UploadRejected) as big:
        check_file("a.pdf", "application/pdf", PDF + b"x" * 2000, 1024, readable)
    assert (big.value.status, big.value.code) == (413, "file_too_large")
    with pytest.raises(UploadRejected) as unnamed:
        check_file("..", "application/pdf", PDF, 1024, readable)
    assert (unnamed.value.status, unnamed.value.code) == (422, "invalid_file_name")
    assert sniff_content_type("nonsense", PDF) is None


@pytest.mark.parametrize("start", [b"MZ\x90\x00", b"MZ", b"\x7fELF\x02\x01", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe",
                                   b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"#!/bin/sh\n"])
@pytest.mark.parametrize("name", ["a.pdf", "a.png", "a.docx", "a.xlsx", "a.xls", "a.csv", "a.txt", "a.eml"])
def test_a_program_is_refused_for_every_kind_even_with_a_signature_inside(start: bytes, name: str) -> None:
    embedded = start + b"\x00" * 16 + PDF + PNG + ZIP  # a "%PDF-" in the first KB, PNG and ZIP signatures further on
    for content in (start + b"junk", embedded, start + PDF):
        with pytest.raises(UploadRejected) as raised:
            check_file(name, "application/pdf", content, 1 << 20, readable)
        assert (raised.value.status, raised.value.code) == (415, "unsupported_type")
