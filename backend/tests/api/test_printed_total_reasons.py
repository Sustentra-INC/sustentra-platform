"""PRO-161: every way of showing no printed total writes one log line that says why, so it can be seen where the files
cannot be looked at. It holds ids and counts: no file name and no text of the document. Fictional data only."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from backend.app.api import documents as documents_api
from backend.app.services import kept_totals
from backend.app.services.parser_service import ParserService
from backend.tests.api.test_as_printed_record import HEAD, ROWS, one, page, sheet  # noqa: F401, F811 - a fixture
from backend.tests.api.test_document_total_sequences import MemoryDriver
from backend.tests.api.test_printed_total_older_documents import Older, fresh  # noqa: F401 - a fixture
from backend.tests.document_total_model import DOC

SECRETS = ("secret-supplier-name", "Harbor Gas", "550-1200-7710", "4010", "4,010")


def said(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == "printed_total"]


# What Python itself puts on every record. Its clock, thread and task number ("Task-4010") hold a short figure by chance.
PYTHONS_OWN = (set(logging.makeLogRecord({}).__dict__) | {"taskName"}) - {"msg", "args", "exc_info", "exc_text", "stack_info"}


def reasons(caplog: pytest.LogCaptureFixture, page: MemoryDriver) -> list[str]:  # noqa: F811
    caplog.clear()
    page.show()
    lines = said(caplog)
    for line in lines:
        assert line.document_id == DOC
        written = {key: value for key, value in line.__dict__.items() if key not in PYTHONS_OWN}
        assert not any(word in repr(written) for word in SECRETS), written
    return [part for line in lines for part in line.reason.split(",")]


@pytest.fixture
def older(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> Older:  # noqa: F811
    caplog.set_level(logging.INFO, logger="backend.app")
    return Older(page, tmp_path, monkeypatch, name="secret-supplier-name.xlsx")


def test_a_total_found_says_where_its_text_came_from(older: Older, caplog: pytest.LogCaptureFixture) -> None:
    assert "found_read_file" in reasons(caplog, older.page)
    assert "found_read_file" in reasons(caplog, older.page) and said(caplog)[0].remembered
    kept_totals.forget()  # another process: the text is kept now
    assert "found_kept_text" in reasons(caplog, older.page)


def test_one_record(older: Older, caplog: pytest.LogCaptureFixture) -> None:
    older.page.store.results[DOC][0]["items"] = [i for i in older.page.store.results[DOC][0]["items"] if i["record_index"] == 0]
    assert reasons(caplog, older.page) == ["one_record"]


def test_a_total_already_on_the_read(older: Older, caplog: pytest.LogCaptureFixture) -> None:
    item = next(i for i in older.page.store.results[DOC][0]["items"] if i["field_name"] == "activity_quantity")
    item["source_reference"]["printed_total"] = {"number": "1", "cell_or_range": "A1"}
    assert "already_on_the_read" in reasons(caplog, older.page)


@pytest.mark.parametrize(("state", "reason"), [("owner", "file_not_owned"), ("gone", "file_missing"), ("large", "file_too_large"),
                                               ("kind", "file_kind"), ("changed", "file_differs"), ("damaged", "not_readable"),
                                               ("breaks", "read_failed"), ("busy", "reader_busy"), ("lookup", "lookup_failed")])
def test_each_reason_for_no_total(older: Older, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, state: str, reason: str) -> None:
    storage = documents_api.current_upload_service().storage_service
    path = storage.resolve_storage_uri(older.document["storage_uri"])
    if state == "owner":
        monkeypatch.setattr(storage, "is_owned_by", lambda *a: False)
    elif state == "gone":
        path.unlink()
    elif state == "large":
        monkeypatch.setattr(kept_totals, "MAX_FILE_BYTES", 10)
    elif state == "kind":
        monkeypatch.setattr(ParserService, "parser_kind", staticmethod(lambda *a: None))
    elif state == "changed":
        older.document["content_sha256"] = "0" * 64
    elif state == "damaged":
        path.write_bytes(b"secret-supplier-name is no workbook")
        del older.document["content_sha256"]
    elif state == "breaks":
        monkeypatch.setattr(ParserService, "_read_document", lambda *a: {}["Harbor Gas"])
    elif state == "busy":
        monkeypatch.setattr(kept_totals, "MAX_WAITING", 0)
    else:
        monkeypatch.setattr(kept_totals, "parsed_texts", lambda: None)
        kept_totals.forget()
    assert reasons(caplog, older.page) == [reason]


def test_a_total_the_record_does_not_show_says_so(older: Older, caplog: pytest.LogCaptureFixture) -> None:
    item = next(i for i in older.page.store.results[DOC][0]["items"] if i["field_name"] == "activity_quantity")
    item["source_reference"]["printed_total"] = {"number": "999999", "cell_or_range": "A1"}
    assert "quantity:sum_is_not_the_total" in reasons(caplog, older.page)


@pytest.mark.parametrize(("state", "reason"), [("unplaced", "value_not_located"), ("no row", "no_total_row")])
def test_the_finder_says_why_it_found_none(page: MemoryDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
                                           caplog: pytest.LogCaptureFixture, state: str, reason: str) -> None:
    caplog.set_level(logging.INFO, logger="backend.app")
    older = Older(page, tmp_path, monkeypatch)
    if state == "unplaced":
        for item in page.store.results[DOC][0]["items"]:
            item["source_reference"]["parser_block_ids"] = []
    else:
        sheet([HEAD, *ROWS], tmp_path)
        content = (tmp_path / "gas.xlsx").read_bytes()
        documents_api.current_upload_service().storage_service.resolve_storage_uri(older.document["storage_uri"]).write_bytes(content)
        del older.document["content_sha256"]
    assert reasons(caplog, page) == [reason]
