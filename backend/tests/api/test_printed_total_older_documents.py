"""PRO-161: a document read before today's reader has no kept text to find its printed total in. Its stored file is
read once, without OCR or AI, when the record is opened; nothing stored about the document changes. Fictional data
only."""

from __future__ import annotations

import copy
import hashlib
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from backend.app.adapters.parsers.aws_textract_parser import AwsTextractParser
from backend.app.api import documents as documents_api
from backend.app.repositories.parsed_text_repository import InMemoryParsedTextRepository
from backend.app.services import kept_totals, printed_total
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.services.parser_service import ParserService
from backend.tests.api.test_as_printed_record import HEAD, ROWS, answer_of, one, page, sheet  # noqa: F401, F811 - a fixture
from backend.tests.api.test_document_total_sequences import ORG, MemoryDriver
from backend.tests.document_total_model import DOC

MIME = "application/octet-stream"
TOTAL: list[Any] = ["Total", None, 4010, 202]


class Older:
    """A document as it is stored after a read that kept no printed total, with its file and no kept text."""

    def __init__(self, driver: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, name: str = "gas.xlsx",
                 content: bytes | None = None, owner: str = str(ORG)) -> None:
        answer_of(driver, sheet([HEAD, *ROWS, TOTAL], tmp_path))
        for item in driver.store.results[DOC][0]["items"]:
            item["source_reference"].pop(printed_total.KEY, None)
        self.content = (tmp_path / "gas.xlsx").read_bytes() if content is None else content
        storage = LocalStorageService(tmp_path / "uploads")
        saved = storage.save_upload(file_name=name, content=self.content, engagement_id="E", evidence_id="V",
                                    document_id="D", owner=owner)
        documents_api.current_upload_service().storage_service = storage
        self.page, self.document = driver, driver.store.documents[0]
        self.document.update(storage_uri=saved["storage_uri"], mime_type=MIME,
                             content_sha256=hashlib.sha256(self.content).hexdigest())
        self.kept = InMemoryParsedTextRepository()
        monkeypatch.setattr(kept_totals, "parsed_texts", lambda: self.kept)
        self.reads: list[str] = []
        read = ParserService._read_document

        def counted(reader: ParserService, path: Path, *args: Any) -> dict[str, Any]:
            self.reads.append(path.name)
            return read(reader, path, *args)

        monkeypatch.setattr(ParserService, "_read_document", counted)
        kept_totals.forget()

    def totals(self) -> list[dict[str, Any]]:
        return self.page.show()["printed_totals"]

    def stored(self) -> str:
        return repr((self.page.store.results[DOC], self.page.store.documents, getattr(self.page.store, "decisions", None)))

    def row(self) -> dict[str, Any] | None:
        return self.kept.get(str(ORG), hashlib.sha256(self.content).hexdigest(), ParserService().reader_version(), 0, 0,
                             Path(self.document["storage_uri"]).suffix + "|" + MIME, cells=True)


@pytest.fixture(autouse=True)
def fresh() -> Any:
    kept_totals.forget()
    yield
    kept_totals.forget()


@pytest.mark.parametrize("state", ["older reader", "no content hash", "nothing kept"])
def test_an_older_document_is_read_once_and_nothing_stored_changes(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str) -> None:  # noqa: F811
    older = Older(page, tmp_path, monkeypatch)
    if state == "older reader":
        with monkeypatch.context() as before:
            before.setattr(ParserService, "READER_VERSION", "v0-000000000000")
            ParserService(parsed_texts=older.kept).parse_document(tmp_path / "gas.xlsx", DOC, "R", mime_type=MIME, org_id=str(ORG))
        older.reads.clear()
    if state == "no content hash":  # uploaded before migration 0059, or a part cut from a file
        del older.document["content_sha256"]
    before_show = older.stored()
    for _ in range(3):
        found = older.totals()
        assert [(t["number"], t["matches"], t["place"]["cell_or_range"]) for t in found] == [("4,010", True, "C9")]
    assert len(older.reads) == 1 and older.stored() == before_show
    assert older.row() is not None  # kept the normal way: the next process reads no file
    kept_totals.forget()
    assert one(page.show())["matches"] and len(older.reads) == 1
    assert page.accept()[0] == 200 and one(page.show())["matches"]
    assert sum(page.lines().values()) == pytest.approx(401) and len(older.reads) == 1


def test_two_people_opening_it_at_once_read_the_file_once(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    older = Older(page, tmp_path, monkeypatch)
    read = ParserService._read_document
    monkeypatch.setattr(ParserService, "_read_document", lambda *a: time.sleep(0.2) or read(*a))
    document, result = older.document, page.store.results[DOC][0]
    path = documents_api.current_upload_service().storage_service.resolve_storage_uri(document["storage_uri"])
    found: list[dict[str, Any]] = []
    people = [threading.Thread(target=lambda: found.append(kept_totals.notes_of(document, result, lambda: path))) for _ in range(4)]
    for person in people:
        person.start()
    for person in people:
        person.join()
    assert len(older.reads) == 1 and len(found) == 4 and all(found) and all(f == found[0] for f in found)


def test_a_slow_read_does_not_hold_up_the_record_and_is_there_next_time(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    older = Older(page, tmp_path, monkeypatch)
    go, read = threading.Event(), ParserService._read_document
    monkeypatch.setattr(ParserService, "_read_document", lambda *a: go.wait(10) and read(*a))
    monkeypatch.setattr(kept_totals, "WAIT_SECONDS", 0.05)
    assert older.totals() == []
    go.set()
    for _ in range(100):
        if older.row() is not None:
            break
        time.sleep(0.05)
    assert one(page.show())["matches"] and len(older.reads) == 1


def pdf(tmp_path: Path, *, scanned: bool) -> bytes:
    import fitz

    with fitz.open() as book:
        sheet_ = book.new_page()
        if scanned:
            picture = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 100, 130))
            picture.clear_with(120)
            sheet_.insert_image(sheet_.rect, pixmap=picture)
        else:
            sheet_.insert_text((72, 72), "Harbor Gas monthly statement for account 550-1200-7710")
        return book.tobytes()


@pytest.mark.parametrize(("name", "scanned"), [("scan.pdf", True), ("photo.png", True), ("text.pdf", False)])
def test_ocr_is_never_called(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, scanned: bool) -> None:  # noqa: F811
    monkeypatch.setenv("TEXTRACT_ENABLED", "true")
    called: list[str] = []
    for method in ("parse", "parse_bytes"):
        monkeypatch.setattr(AwsTextractParser, method, lambda *a, **k: called.append("ocr"))
    older = Older(page, tmp_path, monkeypatch, name=name, content=pdf(tmp_path, scanned=scanned))
    assert older.totals() == [] and older.totals() == [] and called == []
    assert (older.row() is None) == scanned  # a scan is left as it is; a text PDF is kept as a read with OCR on keeps it


@pytest.mark.parametrize("limit", ["MAX_FILE_BYTES", "owner", "damaged", "changed"])
def test_a_file_that_cannot_be_read_leaves_the_record_as_before(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str) -> None:  # noqa: F811
    older = Older(page, tmp_path, monkeypatch, content=b"not a workbook" if limit == "damaged" else None,
                  owner="00000000-0000-0000-0000-0000000000ff" if limit == "owner" else str(ORG))
    if limit == "MAX_FILE_BYTES":
        monkeypatch.setattr(kept_totals, "MAX_FILE_BYTES", 10)
    if limit == "changed":
        older.document["content_sha256"] = "0" * 64
    before = copy.deepcopy(page.store.results[DOC])
    assert older.totals() == [] and page.accept()[0] == 200 and older.totals() == []
    assert len(older.reads) <= (1 if limit == "damaged" else 0) and page.store.results[DOC] == before


def test_one_figure_opens_no_file(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    older = Older(page, tmp_path, monkeypatch)
    page.store.results[DOC][0]["items"] = [i for i in page.store.results[DOC][0]["items"] if i["record_index"] == 0]
    assert older.totals() == [] and older.reads == []


def _lookup(older: Older) -> Any:
    path = documents_api.current_upload_service().storage_service.resolve_storage_uri(older.document["storage_uri"])
    return lambda: kept_totals.notes_of(older.document, older.page.store.results[DOC][0], lambda: path)


@pytest.mark.parametrize("fault", ["database", "disk", "parser"])
def test_a_read_that_failed_once_is_tried_again_a_little_later(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:  # noqa: F811
    older = Older(page, tmp_path, monkeypatch)
    look, clock = _lookup(older), [1000.0]
    monkeypatch.setattr(kept_totals, "monotonic", lambda: clock[0])
    with monkeypatch.context() as broken:
        if fault == "database":  # the first look answers, the one before the file is read does not
            seen: list[int] = []

            def get(*a: Any, **k: Any) -> None:
                if seen:
                    raise ConnectionError("down")
                seen.append(1)

            broken.setattr(older.kept, "get", get)
        elif fault == "disk":
            broken.setattr(kept_totals, "_sha256_of", lambda path: None)
        else:
            broken.setattr(ParserService, "_read_document", lambda *a: {"status": "failed"})
        assert look() == {}
    assert look() == {}  # not asked again at once: a damaged file is not read on every open
    clock[0] += kept_totals.RETRY_AFTER_SECONDS + 1
    assert look()


def test_a_text_too_large_to_keep_is_read_once(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    older = Older(page, tmp_path, monkeypatch)
    monkeypatch.setattr(older.kept, "put", lambda *a, **k: None)  # what the stores do past their size cap
    look = _lookup(older)
    assert look() and look() == look() and len(older.reads) == 1


def test_a_read_that_is_late_is_not_waited_for_again(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    older = Older(page, tmp_path, monkeypatch)
    go, read = threading.Event(), ParserService._read_document
    monkeypatch.setattr(ParserService, "_read_document", lambda *a: go.wait(10) and read(*a))
    monkeypatch.setattr(kept_totals, "WAIT_SECONDS", 0.4)
    look = _lookup(older)
    assert look() == {}
    started = time.monotonic()
    assert look() == {} and look() == {} and time.monotonic() - started < 0.3
    go.set()
    for _ in range(100):
        if look():
            break
        time.sleep(0.05)
    assert look() and len(older.reads) == 1


def test_one_hung_file_does_not_stop_the_lookup_for_the_others(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    older = Older(page, tmp_path, monkeypatch)
    hung, read = threading.Event(), ParserService._read_document
    monkeypatch.setattr(ParserService, "_read_document",
                        lambda reader, path, *a: (hung.wait(20) if not older.reads and not older.reads.append("hung") else None) or read(reader, path, *a))
    monkeypatch.setattr(kept_totals, "WAIT_SECONDS", 0.1)
    monkeypatch.setattr(kept_totals, "STUCK_SECONDS", 0.2)
    look = _lookup(older)
    assert look() == {}
    time.sleep(0.3)
    monkeypatch.setattr(kept_totals, "WAIT_SECONDS", 5.0)
    other = dict(older.document, document_id="another")  # the same file kept for another document: its own read
    other["mime_type"] = "application/x-other"
    path = documents_api.current_upload_service().storage_service.resolve_storage_uri(older.document["storage_uri"])
    try:
        assert kept_totals.notes_of(other, older.page.store.results[DOC][0], lambda: path)
    finally:
        hung.set()
